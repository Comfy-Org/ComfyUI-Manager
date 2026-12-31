import asyncio
import io
import re
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from rich.console import Console

import test_invalid_installation
from legacy_html_testutil import ROOT, generated_models, load_functions
from test_invalid_installation import REGISTRY, core, custom_nodes, git_clone_stand_in, listing, pack, reload, run_glob_worker  # noqa: F401 -- fixtures
from test_nightly_install_address import LEGACY, a_request, press_install, queue, registered, registry, run_the_queue  # noqa: F401 -- fixtures

GLOB = pytest.mark.parametrize('core', ['glob'], indirect=True)
FORK_URL = 'https://github.com/somebody/ComfyUI-Foo'
COMMANDS = ('install', 'reinstall', 'fix', 'update', 'enable', 'disable', 'uninstall')


@pytest.fixture
def asked(core, custom_nodes, monkeypatch):  # noqa: F811
    asked = []

    def install_info(url, **kwargs):
        node_id, version = re.fullmatch(r'.*/nodes/([^/]+)/install(?:\?version=(.*))?', url).groups()
        asked.append(node_id)
        listed = [x for x in test_invalid_installation.REGISTRY if x['id'] == node_id]
        if not listed:
            return SimpleNamespace(status_code=404, json=lambda: {'message': 'Node not found'})
        version = version or listed[0]['latest_version']['version']
        return SimpleNamespace(status_code=200, json=lambda: {
            'id': 'version-id', 'node_id': node_id, 'version': version, 'status': 'NodeVersionStatusActive',
            'downloadUrl': f'https://example.invalid/{node_id}/{version}.zip'})

    def archive(url, directory, name):
        node_id, version = url[len('https://example.invalid/'):-len('.zip')].split('/')
        with zipfile.ZipFile(Path(directory) / name, 'w') as archive:
            archive.writestr('__init__.py', 'NODE_CLASS_MAPPINGS = {}\n')
            archive.writestr('pyproject.toml', f'[project]\nname = "{node_id}"\nversion = "{version}"\n')

    monkeypatch.setattr(core.cnr_utils.requests, 'get', install_info)
    monkeypatch.setattr(core.manager_funcs, 'is_flagged_install_allowed', lambda node_id: False)
    monkeypatch.setattr(core.manager_downloader, 'download_url', archive)
    return asked


@pytest.fixture
def cm_cli(core, custom_nodes, asked, monkeypatch):  # noqa: F811
    git_clone_stand_in(monkeypatch, core)
    out = io.StringIO()
    scope = load_functions(ROOT / 'cm_cli/__main__.py', {f'{command}_node' for command in COMMANDS}, {
        'asyncio': asyncio, 'core': core, 'glob_core': core, 'git_utils': core.git_utils, 'show_versions': lambda node_name: None,
        'print': Console(file=out, width=1000, color_system=None).print, 'NodeInstallError': type('NodeInstallError', (Exception,), {}),
        'cmd_ctx': SimpleNamespace(no_deps=False, channel='default', mode='cache')})

    def cm_cli(command, *specs):
        scope['unified_manager'] = reload(core)
        out.seek(0)
        out.truncate()
        for spec in specs:
            scope[f'{command}_node'](spec)
        return [' '.join(line.split()) for line in out.getvalue().splitlines() if '[' in line]

    return cm_cli


@LEGACY
@pytest.mark.parametrize('typed, version', [('ComfyUI-Foo', '1.0.1'), ('COMFYUI-FOO@latest', '1.0.1'), ('ComfyUI-Foo@1.0.0', '1.0.0')])
def test_install_of_a_registry_name_in_another_letter_case_installs_the_registered_nodepack(cm_cli, custom_nodes, asked, typed, version):  # noqa: F811
    assert cm_cli('install', typed) == [f'[INSTALLED] comfyui-foo [{version}]']
    assert (listing(custom_nodes), asked) == (['comfyui-foo'], ['comfyui-foo'])


@LEGACY
def test_install_of_a_registered_id_of_mixed_case_typed_in_lower_case_keeps_the_registered_case(cm_cli, custom_nodes, asked, monkeypatch):  # noqa: F811
    monkeypatch.setattr(test_invalid_installation, 'REGISTRY', REGISTRY + [registered('Mixed-Pack', 'https://github.com/example/mixed-pack')])

    assert cm_cli('install', 'mixed-pack') == ['[INSTALLED] Mixed-Pack [1.0.0]']
    assert (listing(custom_nodes), asked) == (['Mixed-Pack'], ['Mixed-Pack'])


ON_THE_INSTALLED = {
    'install': ('[ SKIP ] comfyui-foo => Already installed', ['comfyui-foo'], []),
    'disable': ('[DISABLED] comfyui-foo', ['.disabled/comfyui-foo@1_0_0'], []),
    'fix': ('[ FIXING ]: comfyui-foo [1.0.0]', ['comfyui-foo'], []),
    'update': ('[ UPDATED ]: comfyui-foo => (1.0.0 -> ', ['comfyui-foo'], ['comfyui-foo']),
    'reinstall': ('[REINSTALLED] comfyui-foo [1.0.0]', ['comfyui-foo'], ['comfyui-foo']),
}


@LEGACY
@pytest.mark.parametrize('command', ON_THE_INSTALLED)
def test_a_command_finds_the_installed_registry_nodepack_by_a_name_in_another_letter_case(cm_cli, custom_nodes, asked, command):  # noqa: F811
    said, folders, ids = ON_THE_INSTALLED[command]
    pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=True)

    [line] = cm_cli(command, 'ComfyUI-Foo')

    assert line.startswith(said)
    assert (listing(custom_nodes), asked) == (folders, ids)


@LEGACY
@pytest.mark.parametrize('typed', ['ComfyUI-Foo', 'COMFYUI-FOO@latest', 'ComfyUI-Foo@1.0.0'])
def test_enable_finds_the_disabled_registry_nodepack_by_a_name_in_another_letter_case(cm_cli, custom_nodes, typed):  # noqa: F811
    pack(custom_nodes / '.disabled/comfyui-foo@1_0_0', 'comfyui-foo', version='1.0.0', tracking=True)

    assert cm_cli('enable', typed) == ['[ENABLED] comfyui-foo']
    assert listing(custom_nodes) == ['comfyui-foo']


@LEGACY
@pytest.mark.parametrize('typed', ['ComfyUI-Foo', 'COMFYUI-FOO', 'ComfyUI-Foo@1.0.1'])
def test_uninstall_removes_the_registry_nodepack_named_in_another_letter_case(cm_cli, custom_nodes, typed):  # noqa: F811
    pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', version='1.0.1', tracking=True)
    pack(custom_nodes / '.disabled/comfyui-foo@1_0_0', 'comfyui-foo', version='1.0.0', tracking=True)

    assert cm_cli('uninstall', typed) == ['[UNINSTALLED] comfyui-foo']
    assert listing(custom_nodes) == []


@LEGACY
def test_uninstall_by_the_name_of_its_folder_removes_a_nodepack_that_is_not_of_the_registry(cm_cli, custom_nodes):  # noqa: F811
    pack(custom_nodes / 'ComfyUI-Foo', git_url=FORK_URL)

    assert cm_cli('uninstall', 'ComfyUI-Foo') == ['[UNINSTALLED] ComfyUI-Foo']
    assert listing(custom_nodes) == []


@LEGACY
def test_uninstall_at_unknown_leaves_the_registry_nodepack_whose_id_is_that_name_in_another_letter_case(cm_cli, custom_nodes):  # noqa: F811
    pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', version='1.0.1', tracking=True)

    assert cm_cli('uninstall', 'ComfyUI-Foo@unknown') == ['[ SKIPPED ]: ComfyUI-Foo => Not installed']
    assert listing(custom_nodes) == ['comfyui-foo']


@LEGACY
def test_uninstall_of_a_name_that_nothing_is_installed_under_says_that_it_is_not_installed(cm_cli, custom_nodes):  # noqa: F811
    assert cm_cli('uninstall', 'ComfyUI-Foo') == ['[ SKIPPED ]: comfyui-foo => Not installed']
    assert listing(custom_nodes) == []


@LEGACY
def test_a_nodepack_that_is_not_of_the_registry_keeps_the_name_of_its_folder_when_the_registry_has_that_name_in_another_case(
        cm_cli, custom_nodes, asked):  # noqa: F811
    pack(custom_nodes / 'ComfyUI-Foo', git_url=FORK_URL)

    said = [cm_cli(command, spec) for command, spec in (
        ('install', 'ComfyUI-Foo'), ('disable', 'ComfyUI-Foo'), ('enable', 'ComfyUI-Foo'), ('disable', 'ComfyUI-Foo@latest'),
        ('enable', 'ComfyUI-Foo@unknown'))]

    assert said == [['[ SKIP ] ComfyUI-Foo => Already installed'], ['[DISABLED] ComfyUI-Foo'], ['[ENABLED] ComfyUI-Foo'],
                    ['[DISABLED] ComfyUI-Foo'], ['[ENABLED] ComfyUI-Foo']]
    assert (listing(custom_nodes), asked) == (['ComfyUI-Foo'], [])


@LEGACY
def test_install_of_the_bare_name_after_its_nightly_in_one_command_installs_no_second_copy(cm_cli, custom_nodes, asked):  # noqa: F811
    assert cm_cli('install', 'ComfyUI-Foo@nightly', 'ComfyUI-Foo') == [
        '[INSTALLED] ComfyUI-Foo [NIGHTLY]', '[ SKIP ] ComfyUI-Foo => Already installed']
    assert (listing(custom_nodes), asked) == (['ComfyUI-Foo'], [])


@LEGACY
def test_install_of_a_version_after_its_nightly_in_one_command_disables_the_nightly(cm_cli, custom_nodes):  # noqa: F811
    assert cm_cli('install', 'ComfyUI-Foo@nightly', 'ComfyUI-Foo@1.0.1') == [
        '[INSTALLED] ComfyUI-Foo [NIGHTLY]', '[INSTALLED] comfyui-foo [1.0.1]']
    assert listing(custom_nodes) == ['comfyui-foo', '.disabled/ComfyUI-Foo@nightly']


def install_task(monkeypatch, core, version, selected_version, node_id='ComfyUI-Foo'):  # noqa: F811
    task = generated_models(monkeypatch).QueueTaskItem.model_validate({
        'ui_id': 'ui', 'client_id': 'client', 'kind': 'install',
        'params': {'mode': 'cache', 'channel': 'default', 'id': node_id, 'version': version, 'selected_version': selected_version}})
    return run_glob_worker(monkeypatch, core, task)


@GLOB
@pytest.mark.parametrize('selected_version', ['1.0.1', 'latest'])
def test_an_install_task_of_a_name_in_another_letter_case_installs_the_registered_nodepack(core, custom_nodes, asked, monkeypatch, selected_version):  # noqa: F811
    assert install_task(monkeypatch, core, '1.0.1', selected_version) == [('install', 'success', 'success')]
    assert (listing(custom_nodes), asked) == (['comfyui-foo'], ['comfyui-foo'])


@GLOB
def test_an_install_task_of_a_registered_id_of_mixed_case_typed_in_lower_case_keeps_the_registered_case(core, custom_nodes, asked, monkeypatch):  # noqa: F811
    monkeypatch.setattr(test_invalid_installation, 'REGISTRY', REGISTRY + [registered('Mixed-Pack', 'https://github.com/example/mixed-pack')])

    assert install_task(monkeypatch, core, '1.0.0', '1.0.0', node_id='mixed-pack') == [('install', 'success', 'success')]
    assert (listing(custom_nodes), asked) == (['Mixed-Pack'], ['Mixed-Pack'])


@GLOB
@pytest.mark.parametrize('version, selected_version', [('1.0.1', 'nightly'), ('unknown', 'unknown')])
def test_an_install_task_of_a_git_clone_has_the_folder_of_the_name_as_it_is_written(core, custom_nodes, asked, monkeypatch, version, selected_version):  # noqa: F811
    git_clone_stand_in(monkeypatch, core)

    assert install_task(monkeypatch, core, version, selected_version) == [('install', 'success', 'success')]
    assert (listing(custom_nodes), asked) == (['ComfyUI-Foo'], [])


@LEGACY
@pytest.mark.parametrize('selected_version', ['1.0.1', 'latest'])
def test_an_install_of_the_legacy_page_by_a_name_in_another_letter_case_installs_the_registered_nodepack(
        queue, custom_nodes, asked, selected_version):  # noqa: F811
    press_install(queue, a_request(id='ComfyUI-Foo', version='1.0.1', selected_version=selected_version))

    assert run_the_queue(queue) == {'the row': 'success'}
    assert (listing(custom_nodes), asked) == (['comfyui-foo'], ['comfyui-foo'])
