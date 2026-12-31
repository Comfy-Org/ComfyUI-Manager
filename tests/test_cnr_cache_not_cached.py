import asyncio
import json
import logging
import os
import pathlib
import subprocess
import sys

import pytest

from _install_flags_testutil import import_context

ROOT = pathlib.Path(__file__).resolve().parent.parent


@pytest.fixture
def cnr_utils():
    import_context()
    from comfyui_manager.common import cnr_utils

    return cnr_utils


@pytest.fixture
def cm_cli(cnr_utils, monkeypatch):
    monkeypatch.setattr(cnr_utils, 'never_downloaded_line_is_due', True)


@pytest.fixture
def printed_by_cm_cli(caplog):
    caplog.set_level(logging.WARNING)
    return lambda: '\n'.join(record.getMessage() for record in caplog.records)


def download(cnr_utils, monkeypatch, page, cache_mode):
    from comfyui_manager.glob import manager_core

    monkeypatch.setattr(cnr_utils.manager_util, 'get_cache_state', lambda uri: 'not-cached')
    monkeypatch.setattr(cnr_utils.manager_util, 'get_data_with_cache', page)
    monkeypatch.setattr(cnr_utils.manager_util, 'save_to_cache', lambda uri, data: None)
    monkeypatch.setattr(manager_core, 'get_config', lambda: {})
    monkeypatch.setattr(cnr_utils.context, 'get_comfyui_tag', lambda: 'test')
    monkeypatch.setattr(cnr_utils.time, 'sleep', lambda seconds: None)
    monkeypatch.delenv('__COMFYUI_DESKTOP_VERSION__', raising=False)
    return asyncio.run(cnr_utils._get_cnr_data(cache_mode=cache_mode, dont_wait=False))


def test_not_cached_dont_wait_tells_the_user_the_registry_was_never_downloaded(cnr_utils, cm_cli, monkeypatch, printed_by_cm_cli):
    monkeypatch.setattr(cnr_utils.manager_util, 'get_cache_state', lambda uri: 'not-cached')

    result = asyncio.run(cnr_utils._get_cnr_data(cache_mode=True, dont_wait=True))

    assert result == {}
    assert 'not been downloaded' in printed_by_cm_cli()
    assert 'nodepacks that are only in the registry cannot be looked up' in printed_by_cm_cli()


def test_the_line_names_the_command_that_downloads_the_cache(cnr_utils, cm_cli, monkeypatch, printed_by_cm_cli):
    monkeypatch.setattr(cnr_utils.manager_util, 'get_cache_state', lambda uri: 'not-cached')

    asyncio.run(cnr_utils._get_cnr_data(cache_mode=True, dont_wait=True))

    assert 'Run `cm-cli update-cache` to download it.' in printed_by_cm_cli()


def test_not_cached_dont_wait_says_it_once_per_process(cnr_utils, cm_cli, monkeypatch, printed_by_cm_cli):
    monkeypatch.setattr(cnr_utils.manager_util, 'get_cache_state', lambda uri: 'not-cached')

    results = [asyncio.run(cnr_utils._get_cnr_data(cache_mode=True, dont_wait=True)) for _ in range(3)]

    assert results == [{}, {}, {}]
    assert printed_by_cm_cli().count('not been downloaded') == 1


def test_the_cm_cli_module_says_the_line_once(tmp_path):
    (tmp_path / 'folder_paths.py').write_text('')
    loaded = subprocess.run([sys.executable, '-c', '''
import asyncio, sys, types
sys.path.insert(0, 'tests')
from _install_flags_testutil import import_context
import_context()
utils = types.ModuleType('utils')
utils.extra_config = types.ModuleType('utils.extra_config')
sys.modules['utils'] = utils
sys.modules['utils.extra_config'] = utils.extra_config
import cm_cli.__main__
from comfyui_manager.common import cnr_utils
cnr_utils.manager_util.get_cache_state = lambda uri: 'not-cached'
for _ in range(3):
    assert asyncio.run(cnr_utils._get_cnr_data(cache_mode=True, dont_wait=True)) == {}
'''], cwd=ROOT, env={**os.environ, 'COMFYUI_PATH': str(tmp_path)}, capture_output=True, text=True, timeout=120)

    assert loaded.returncode == 0, loaded.stderr[-2000:]
    assert loaded.stderr.count('not been downloaded') == 1


def test_not_cached_dont_wait_says_nothing_outside_cm_cli(cnr_utils, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(cnr_utils.manager_util, 'get_cache_state', lambda uri: 'not-cached')

    result = asyncio.run(cnr_utils._get_cnr_data(cache_mode=True, dont_wait=True))

    assert result == {}
    assert [record.getMessage() for record in caplog.records] == []


def test_expired_cache_dont_wait_still_serves_the_stale_file(cnr_utils, cm_cli, monkeypatch, tmp_path, printed_by_cm_cli):
    cache_file = tmp_path / 'cnr.json'
    cache_file.write_text(json.dumps({'nodes': [{'id': 'fixture-node'}]}))
    monkeypatch.setattr(cnr_utils.manager_util, 'get_cache_path', lambda uri: str(cache_file))
    monkeypatch.setattr(cnr_utils.manager_util, 'get_cache_state', lambda uri: 'expired')

    result = asyncio.run(cnr_utils._get_cnr_data(cache_mode=True, dont_wait=True))

    assert result == [{'id': 'fixture-node'}]
    assert 'not been downloaded' not in printed_by_cm_cli()


def test_not_cached_dont_wait_false_still_fetches(cnr_utils, monkeypatch):
    asked = []

    async def page(uri, **kwargs):
        asked.append(uri)
        return {'totalPages': 1, 'nodes': [{'id': 'fixture-node'}]}

    result = download(cnr_utils, monkeypatch, page, cache_mode=True)

    assert [x['id'] for x in result] == ['fixture-node']
    assert len(asked) == 1
