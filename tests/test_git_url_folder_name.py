import asyncio
import os
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from _install_flags_testutil import GIT_LOCATION, import_reader
from legacy_html_testutil import ROOT, load_functions

URL = 'https://github.com/grp/zz.pack'
LIST = [{'author': 'grp', 'title': 'zz.pack', 'reference': URL, 'files': [URL], 'install_type': 'git-clone', 'description': ''}]


def git(path, *args):
    return subprocess.run(['git', '-c', 'user.name=test', '-c', 'user.email=test@example.invalid', *args],
                          cwd=path, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture(params=['glob'])
def core(request):
    return import_reader(request.param)


@pytest.fixture
def custom_nodes(core, monkeypatch, tmp_path):
    for name in GIT_LOCATION:
        monkeypatch.delenv(name, raising=False)
    origin = tmp_path / 'grp' / 'zz.pack'
    origin.mkdir(parents=True)
    git(origin, 'init', '-q')
    (origin / '__init__.py').write_text('NODE_CLASS_MAPPINGS = {}')
    git(origin, 'add', '.')
    git(origin, 'commit', '-q', '-m', 'one')
    (origin.parent / 'zz.pack.git').symlink_to(origin)
    monkeypatch.setenv('GIT_CONFIG_COUNT', '1')
    monkeypatch.setenv('GIT_CONFIG_KEY_0', f'url.{tmp_path}/grp/.insteadOf')
    monkeypatch.setenv('GIT_CONFIG_VALUE_0', 'https://github.com/grp/')

    custom_nodes = tmp_path / 'custom_nodes'
    custom_nodes.mkdir()
    monkeypatch.setattr(sys.modules['folder_paths'], 'get_folder_paths', lambda name: [str(custom_nodes)], raising=False)
    monkeypatch.setattr(core, 'get_default_custom_nodes_path', lambda: str(custom_nodes))
    monkeypatch.setattr(core, 'get_custom_nodes_paths', lambda: [str(custom_nodes)])
    config = {'network_mode': 'public', 'channel_url': core.DEFAULT_CHANNEL, 'http_channel_enabled': False}
    monkeypatch.setattr(core, 'get_config', lambda: config)

    async def get_cnr_data(*args, **kwargs):
        return []

    async def get_data_by_mode(mode, filename, channel_url=None):
        return {'custom_nodes': [dict(item) for item in LIST]}

    monkeypatch.setattr(core.cnr_utils, 'get_cnr_data', get_cnr_data)
    monkeypatch.setattr(core, 'get_data_by_mode', get_data_by_mode)
    monkeypatch.setattr(core, 'execute_install_script', Mock(return_value=True), raising=False)
    manager = core.UnifiedManager()
    manager.execute_install_script = Mock(return_value=True)
    monkeypatch.setattr(core, 'unified_manager', manager)
    return custom_nodes


def clones(custom_nodes):
    return sorted(path.relative_to(custom_nodes).as_posix() for path in custom_nodes.rglob('*') if (path / '.git').is_dir())


def by_url(core, custom_nodes, url):
    asyncio.run(core.unified_manager.reload('cache'))
    result = asyncio.run(core.gitclone_install(url, no_deps=True))
    return [result.result, result.msg and result.msg.replace(str(custom_nodes), '<custom_nodes>'), clones(custom_nodes)]


@pytest.mark.parametrize('url', [URL, URL + '.git', URL + '/', URL + '.git/'])
def test_url_is_cloned_into_the_folder_named_after_the_repository(core, custom_nodes, url):
    assert by_url(core, custom_nodes, url) == [True, None, ['zz.pack']]


def test_install_from_the_list_after_the_url_install_makes_no_second_clone(core, custom_nodes):
    by_url(core, custom_nodes, URL)
    res = asyncio.run(core.unified_manager.install_by_id('zz.pack', 'unknown', core.DEFAULT_CHANNEL, 'cache'))
    assert (res.result, res.msg.replace(str(custom_nodes), '<custom_nodes>')) == (False, f"Install path already exists: {os.path.join('<custom_nodes>', 'zz.pack')}")
    assert clones(custom_nodes) == ['zz.pack']


def test_url_of_the_repository_in_the_folder_of_an_earlier_url_install_is_not_cloned_again(core, custom_nodes):
    git(custom_nodes, 'clone', '-q', URL, 'zz')
    assert by_url(core, custom_nodes, URL) == [False, f"Already exists: '{os.path.join('<custom_nodes>', 'zz')}'", ['zz']]


@pytest.mark.parametrize('core', ['glob', 'legacy'], indirect=True)
def test_a_request_to_install_the_url_of_the_repository_in_the_folder_of_an_earlier_url_install_is_refused(core, custom_nodes):
    git(custom_nodes, 'clone', '-q', URL, 'zz')
    node_id, answer = asyncio.run(core.check_gitclone_install(URL))
    assert (node_id, answer.result, answer.msg.replace(str(custom_nodes), '<custom_nodes>')) == ('zz.pack', False, f"Already exists: '{os.path.join('<custom_nodes>', 'zz')}'")


@pytest.mark.parametrize('core', ['glob'], indirect=True)
def test_cm_cli_install_of_the_url_clones_into_the_folder_named_after_the_repository(core, custom_nodes):
    load_functions(ROOT / 'cm_cli/__main__.py', {'install_node'}, {
        'asyncio': asyncio, 'glob_core': core, 'git_utils': core.git_utils, 'print': lambda *objects, **kwargs: None,
        'cmd_ctx': SimpleNamespace(no_deps=True)})['install_node'](URL)
    assert clones(custom_nodes) == ['zz.pack']
