import asyncio
import subprocess
from unittest.mock import AsyncMock, Mock

import pytest

from _install_flags_testutil import GIT_LOCATION, import_reader

URL = 'https://git.example.invalid/grp/zz-pack'
ANOTHER_URL = 'https://git.example.invalid/other/zz-pack'


def git(path, *args):
    return subprocess.run(['git', '-c', 'user.name=test', '-c', 'user.email=test@example.invalid', *args],
                          cwd=path, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture(params=['glob', 'legacy'])
def core(request):
    return import_reader(request.param)


@pytest.fixture
def origin(tmp_path, monkeypatch):
    for name in GIT_LOCATION:
        monkeypatch.delenv(name, raising=False)
    origin = tmp_path / 'grp' / 'zz-pack'
    origin.mkdir(parents=True)
    git(origin, 'init', '-q')
    for version in (1, 2):
        (origin / '__init__.py').write_text(f'VERSION = {version}')
        git(origin, 'add', '.')
        git(origin, 'commit', '-q', '-m', f'version {version}')
    another = tmp_path / 'other' / 'zz-pack'
    another.mkdir(parents=True)
    git(another, 'init', '-q')
    (another / '__init__.py').write_text('ANOTHER = 1')
    git(another, 'add', '.')
    git(another, 'commit', '-q', '-m', 'another repository of the same name')
    monkeypatch.setenv('GIT_CONFIG_COUNT', '2')
    monkeypatch.setenv('GIT_CONFIG_KEY_0', f'url.{tmp_path}/gone/.insteadOf')
    monkeypatch.setenv('GIT_CONFIG_VALUE_0', 'https://git.example.invalid/grp/')
    monkeypatch.setenv('GIT_CONFIG_KEY_1', f'url.{tmp_path}/other/.insteadOf')
    monkeypatch.setenv('GIT_CONFIG_VALUE_1', 'https://git.example.invalid/other/')
    return origin


@pytest.fixture
def git_reads_the_origin_for_the_url(origin, monkeypatch):
    monkeypatch.setenv('GIT_CONFIG_KEY_0', f'url.{origin.parent}/.insteadOf')


@pytest.fixture
def install_by_url(core, origin, monkeypatch, tmp_path):
    nodes = tmp_path / 'custom_nodes'
    nodes.mkdir()
    listed = {'id': 'zz-pack', 'repository': URL, 'latest_version': {'version': '1.0.0'}}
    asked_for_a_version = Mock(return_value=None)
    scripts_of_the_clone = Mock(return_value=True)
    monkeypatch.setattr(core, 'get_default_custom_nodes_path', lambda: str(nodes))
    monkeypatch.setattr(core, 'get_custom_nodes_paths', lambda: [str(nodes)])
    monkeypatch.setattr(core.unified_manager, 'reload', AsyncMock())
    for installed in ('active_nodes', 'cnr_inactive_nodes', 'nightly_inactive_nodes'):
        monkeypatch.setattr(core.unified_manager, installed, type(getattr(core.unified_manager, installed))())
    channel = {}
    monkeypatch.setattr(core.unified_manager, 'get_custom_nodes', AsyncMock(return_value=channel))
    monkeypatch.setattr(core.unified_manager, 'get_cnr_by_repo', lambda repo: listed)
    monkeypatch.setitem(core.unified_manager.cnr_map, 'zz-pack', listed)
    monkeypatch.setattr(core.unified_manager, 'execute_install_script', scripts_of_the_clone)
    monkeypatch.setattr(core.cnr_utils, 'install_node', asked_for_a_version)
    tip = git(origin, 'rev-parse', 'HEAD')

    def run(version_is_enabled=False, channel_lists_another_repository_of_that_name=False):
        if channel_lists_another_repository_of_that_name:
            channel['zz-pack'] = {'repository': ANOTHER_URL, 'files': [ANOTHER_URL]}
        if version_is_enabled:
            (nodes / 'zz-pack').mkdir()
            (nodes / 'zz-pack' / 'pyproject.toml').write_text('[project]\nname = "zz-pack"\nversion = "1.0.0"\n')
            (nodes / 'zz-pack' / '.tracking').write_text('pyproject.toml')
            monkeypatch.setitem(core.unified_manager.active_nodes, 'zz-pack', ('1.0.0', str(nodes / 'zz-pack')))
        result = asyncio.run(core.gitclone_install(URL, instant_execution=True, no_deps=True))
        left = {str(path.relative_to(nodes)): 'the tip' if git(path, 'rev-parse', 'HEAD') == tip else 'a clone' for path in nodes.rglob('*') if (path / '.git').is_dir()}
        left.update({str(path.relative_to(nodes)): 'version 1.0.0' for path in nodes.rglob('*') if (path / '.tracking').is_file()})
        asked_for_a_version.assert_not_called()
        return result.result, left, [call.kwargs for call in scripts_of_the_clone.call_args_list]

    return run


FLAGS = [{'instant_execution': True, 'no_deps': True}]


def test_url_of_a_repository_that_the_registry_lists_is_cloned(install_by_url, git_reads_the_origin_for_the_url):
    assert install_by_url() == (True, {'zz-pack': 'the tip'}, FLAGS)


def test_url_is_what_is_cloned_when_the_channel_lists_another_repository_of_that_name(install_by_url, git_reads_the_origin_for_the_url):
    assert install_by_url(channel_lists_another_repository_of_that_name=True) == (True, {'zz-pack': 'the tip'}, FLAGS)


def test_url_of_a_nodepack_whose_version_is_enabled_is_cloned_and_the_version_is_disabled(install_by_url, git_reads_the_origin_for_the_url):
    assert install_by_url(version_is_enabled=True) == (True, {'zz-pack': 'the tip', '.disabled/zz-pack@1_0_0': 'version 1.0.0'}, FLAGS)


def test_enabled_version_is_enabled_again_when_the_clone_in_its_place_fails(install_by_url):
    assert install_by_url(version_is_enabled=True) == (False, {'zz-pack': 'version 1.0.0'}, [])
