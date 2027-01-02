"""`cm-cli deps-in-workflow --install-missing` installs the nodepacks of a workflow that are not installed (#2256).

The install of a git URL and the registry are stood in for; the state of a nodepack is read from the folders.
"""
import asyncio
import io
import json
import os
import sys
import traceback
from types import SimpleNamespace
from typing import Optional
from unittest.mock import Mock

import pytest
import rich
import typer
import typer.testing
from rich.console import Console
from typing_extensions import Annotated, List

from test_invalid_installation import (BAR_URL, FOO_URL, NODE_LIST, REGISTRY, cm_cli_function, core, custom_nodes,  # noqa: F401 -- fixtures
                                       listing, pack, registry_api, reload)

QUX_URL = 'https://github.com/example/ComfyUI-Qux'
ZED_URL = 'https://github.com/example/ComfyUI-Zed'
SINGLE_FILE_URL = 'https://github.com/example/nodes/raw/main/single_node.py'
SINGLE_FILE_URLS = [SINGLE_FILE_URL, SINGLE_FILE_URL + '?raw=true', SINGLE_FILE_URL + '#L1', SINGLE_FILE_URL + '/']
NODE_OF = {FOO_URL: 'FooNode', BAR_URL: 'BarNode', QUX_URL: 'QuxNode', ZED_URL: 'ZedNode',
           **{url: f'SingleNode{i}' for i, url in enumerate(SINGLE_FILE_URLS)}}
# what the install of a git URL fails with, and whether the folder of the nodepack is there afterwards
NO_CLONE = ('Install(git-clone)[1] error: the remote end hung up unexpectedly', False)
NO_DEPENDENCIES = ("Install(git-clone)[1] error: Command 'pip install no-such-package' returned non-zero exit status 1.", True)

pytestmark = pytest.mark.parametrize('core', ['legacy'], indirect=True)


class NodeInstallError(Exception):
    pass


@pytest.fixture
def cm_cli(request, core, custom_nodes, monkeypatch, tmp_path):  # noqa: F811
    """The commands of cm-cli. `failing[url]` is what the install of that git URL fails with, a pair as NO_CLONE; an exception is raised."""
    async def get_data_by_mode(mode, filename, channel_url=None):
        if filename == 'extension-node-map.json':
            return {url: [[node], {}] for url, node in NODE_OF.items()}
        return {'custom_nodes': [dict(item) for item in NODE_LIST]}

    failing, cloned, fixed = {}, [], []

    async def gitclone_install(url, no_deps=False):
        cloned.append(url)
        failure, folder_is_there = failing.get(url, (None, True))
        if folder_is_there:
            pack(custom_nodes / os.path.basename(url), git_url=url)
        if isinstance(failure, Exception):
            raise failure
        return core.ManagedResult('install-git').fail(failure) if failure else core.ManagedResult('install-git')

    monkeypatch.setattr(core, 'get_data_by_mode', get_data_by_mode)
    monkeypatch.setattr(core.cnr_utils, 'all_versions_of_node', lambda node_id: [
        {'createdAt': '2026-01-01T00:00:00Z', 'version': '1.0.1', 'changelog': 'the first one'}])
    out = io.StringIO()
    console = Console(file=out, width=1000, color_system=getattr(request, 'param', None), no_color=False)
    monkeypatch.setattr(rich, 'get_console', lambda: console)
    namespace = {
        'asyncio': asyncio, 'os': os, 'json': json, 'sys': sys, 'traceback': traceback, 'typer': typer, 'Annotated': Annotated,
        'List': List, 'Optional': Optional, 'app': typer.Typer(), 'print': core.print, 'NodeInstallError': NodeInstallError,
        'core': core, 'unified_manager': core.unified_manager, 'git_utils': core.git_utils, 'cnr_utils': core.cnr_utils,
        'glob_core': SimpleNamespace(is_valid_url=core.is_valid_url, gitclone_install=gitclone_install),
        'comfy_path': str(tmp_path), 'context': SimpleNamespace(manager_files_path=str(tmp_path)),
        'manager_util': SimpleNamespace(get_installed_packages=dict, PIPFixer=lambda *args: SimpleNamespace(
            fix_broken=lambda: fixed.append(listing(custom_nodes)))),
        'cmd_ctx': SimpleNamespace(set_user_directory=lambda path: None, set_channel_mode=lambda channel, mode: reload(core),
                                   set_no_deps=lambda no_deps: None, mode='cache', channel='default', no_deps=False),
        'failing': failing, 'cloned': cloned, 'fixed': fixed}
    for name in ('show_versions', 'install_node', 'for_each_nodes', '_finalize_resolve', 'install', 'missing_workflow_specs',
                 'install_missing_workflow_packs', 'deps_in_workflow'):
        cm_cli_function(name, namespace)

    def run(*args):
        result = typer.testing.CliRunner().invoke(namespace['app'], list(args), catch_exceptions=False)
        return result.exit_code, [' '.join(line.split()) for line in out.getvalue().splitlines() if line.strip()]

    namespace['run'] = run
    return namespace


@pytest.fixture
def deps_in_workflow(cm_cli, tmp_path):
    """deps-in-workflow for a workflow with these nodes: the exit code and the lines after the one that names the file."""
    def deps_in_workflow(*nodes, flags=('--install-missing',)):
        workflow = tmp_path / 'workflow.json'
        workflow.write_text(json.dumps({'nodes': [{'id': i, 'type': node} for i, node in enumerate(nodes, 1)]}))
        deps = tmp_path / 'deps.json'
        code, lines = cm_cli['run']('deps-in-workflow', '--workflow', str(workflow), '--output', str(deps), *flags)
        assert lines[0].startswith('Workflow dependencies are being saved into ')
        return code, lines[1:]

    return deps_in_workflow


def states(tmp_path):
    return {url: nodepack['state'] for url, nodepack in json.loads((tmp_path / 'deps.json').read_text())['custom_nodes'].items()}


@pytest.fixture
def asked(core, monkeypatch):  # noqa: F811
    """Where the registry list was taken from, in order: asked of the registry itself, or read from the cache an earlier run left."""
    asked = []

    async def get_cnr_data(cache_mode=True, dont_wait=True):
        asked.append('cache' if cache_mode else 'registry')
        return REGISTRY

    monkeypatch.setattr(core.cnr_utils, 'get_cnr_data', get_cnr_data)
    return asked


def test_nodepacks_that_are_not_installed_are_installed_and_the_others_are_left_alone(
        core, custom_nodes, cm_cli, deps_in_workflow, monkeypatch, tmp_path):  # noqa: F811
    pack(custom_nodes / 'ComfyUI-Qux', git_url=QUX_URL)
    pack(custom_nodes / '.disabled/ComfyUI-Zed', git_url=ZED_URL)
    registry_api(monkeypatch, core)

    code, lines = deps_in_workflow('FooNode', 'BarNode', 'QuxNode', 'ZedNode', 'NodeOfNoNodepack')

    assert code == 0
    assert lines == ['[1/2] [INSTALLED] comfyui-foo [1.0.1]', f'[2/2] [INSTALLED] {BAR_URL}']
    assert listing(custom_nodes) == ['ComfyUI-Bar', 'ComfyUI-Qux', 'comfyui-foo', '.disabled/ComfyUI-Zed']
    assert cm_cli['cloned'] == [BAR_URL]
    assert states(tmp_path) == {FOO_URL: 'not-installed', BAR_URL: 'not-installed', QUX_URL: 'installed', ZED_URL: 'disabled'}
    assert cm_cli['fixed'] == [listing(custom_nodes)]


def test_second_run_finds_nothing_to_install(custom_nodes, cm_cli, deps_in_workflow):  # noqa: F811
    deps_in_workflow('BarNode', 'QuxNode')

    code, lines = deps_in_workflow('BarNode', 'QuxNode')

    assert code == 0
    assert lines[-1] == 'No missing nodepacks to install.'
    assert cm_cli['cloned'] == [BAR_URL, QUX_URL]


def test_without_the_flag_nothing_is_installed(custom_nodes, cm_cli, deps_in_workflow, tmp_path):  # noqa: F811
    code, lines = deps_in_workflow('BarNode', 'SingleNode0', flags=())

    assert (code, lines) == (0, [])
    assert listing(custom_nodes) == [] and cm_cli['cloned'] == [] and cm_cli['fixed'] == []
    assert states(tmp_path) == {BAR_URL: 'not-installed', SINGLE_FILE_URL: 'not-installed'}


@pytest.mark.parametrize('url, attempts', [
    (BAR_URL, [NO_DEPENDENCIES[0], f"ERROR: An error occurred while installing '{BAR_URL}'.", f'[2/2] [INSTALLED] {QUX_URL}']),
    (QUX_URL, [f'[1/2] [INSTALLED] {BAR_URL}', NO_DEPENDENCIES[0], f"ERROR: An error occurred while installing '{QUX_URL}'."]),
], ids=['the first one attempted', 'the last one attempted'])
def test_nodepack_whose_dependencies_fail_counts_as_installed_and_the_run_ends_with_minus_2(
        custom_nodes, cm_cli, deps_in_workflow, url, attempts):  # noqa: F811
    cm_cli['failing'][url] = NO_DEPENDENCIES

    code, lines = deps_in_workflow('BarNode', 'QuxNode')

    assert code == -2
    assert lines == attempts + [f"WARN: 1 nodepack(s) are installed, but a step of their install failed: ['{url}']"]
    assert listing(custom_nodes) == ['ComfyUI-Bar', 'ComfyUI-Qux']
    assert cm_cli['fixed'] == [['ComfyUI-Bar', 'ComfyUI-Qux']]


def test_nodepack_that_is_still_not_installed_ends_the_run_with_1(custom_nodes, cm_cli, deps_in_workflow):  # noqa: F811
    cm_cli['failing'][BAR_URL] = NO_CLONE

    code, lines = deps_in_workflow('BarNode', 'QuxNode')

    assert code == 1
    assert lines == [NO_CLONE[0], f"ERROR: An error occurred while installing '{BAR_URL}'.", f'[2/2] [INSTALLED] {QUX_URL}',
                     f"ERROR: could not install 1 nodepack(s): ['{BAR_URL}']"]
    assert listing(custom_nodes) == ['ComfyUI-Qux']
    assert cm_cli['fixed'] == [['ComfyUI-Qux']]


def test_both_kinds_of_failure_are_named_and_the_run_ends_with_1(custom_nodes, cm_cli, deps_in_workflow):  # noqa: F811
    cm_cli['failing'].update({BAR_URL: NO_CLONE, QUX_URL: NO_DEPENDENCIES})

    code, lines = deps_in_workflow('BarNode', 'QuxNode', 'ZedNode')

    assert code == 1
    assert lines[-3:] == [f'[3/3] [INSTALLED] {ZED_URL}',
                          f"WARN: 1 nodepack(s) are installed, but a step of their install failed: ['{QUX_URL}']",
                          f"ERROR: could not install 1 nodepack(s): ['{BAR_URL}']"]
    assert listing(custom_nodes) == ['ComfyUI-Qux', 'ComfyUI-Zed']


@pytest.mark.parametrize('cm_cli', ['standard'], indirect=True)
def test_warnings_are_yellow_and_errors_are_red(cm_cli, deps_in_workflow):
    cm_cli['failing'].update({BAR_URL: NO_DEPENDENCIES, QUX_URL: (OSError('network down'), False)})

    code, lines = deps_in_workflow('BarNode', 'QuxNode', 'SingleNode0')

    assert lines[1:] == [
        f"\x1b[1;31mERROR: An error occurred while installing '{BAR_URL}'.\x1b[0m",
        f"\x1b[1;31mERROR: installing '{QUX_URL}' failed: network down\x1b[0m",
        f"\x1b[1;33mSKIP single-file nodepack, install it manually: {SINGLE_FILE_URL}\x1b[0m",
        f"\x1b[1;33mWARN: 1 nodepack(s) are installed, but a step of their install failed: ['{BAR_URL}']\x1b[0m",
        f"\x1b[1;31mERROR: could not install 2 nodepack(s): ['{QUX_URL}', '{SINGLE_FILE_URL}']\x1b[0m"]


@pytest.mark.parametrize('folder_is_there, code, last', [
    (False, 1, f"ERROR: could not install 1 nodepack(s): ['{BAR_URL}']"),
    (True, -2, f"WARN: 1 nodepack(s) are installed, but a step of their install failed: ['{BAR_URL}']"),
], ids=['before the clone', 'after the clone'])
def test_install_that_raises_is_reported_and_the_rest_is_installed(custom_nodes, cm_cli, deps_in_workflow,  # noqa: F811
                                                                   folder_is_there, code, last):
    cm_cli['failing'][BAR_URL] = (OSError('network down'), folder_is_there)

    assert deps_in_workflow('BarNode', 'QuxNode') == (code, [
        f"ERROR: installing '{BAR_URL}' failed: network down", f'[2/2] [INSTALLED] {QUX_URL}', last])


@pytest.mark.parametrize('number, url', enumerate(SINGLE_FILE_URLS), ids=['plain', 'with a query', 'with a fragment', 'with a slash'])
def test_single_file_nodepack_is_skipped_and_counts_as_not_installed(custom_nodes, cm_cli, deps_in_workflow, number, url):  # noqa: F811
    code, lines = deps_in_workflow('BarNode', f'SingleNode{number}')

    assert code == 1
    assert lines == [f'[1/2] [INSTALLED] {BAR_URL}', f'SKIP single-file nodepack, install it manually: {url}',
                     f"ERROR: could not install 1 nodepack(s): ['{url}']"]
    assert cm_cli['cloned'] == [BAR_URL]


def test_registry_nodepack_whose_version_is_not_there_counts_as_not_installed(
        core, custom_nodes, cm_cli, deps_in_workflow, monkeypatch):  # noqa: F811
    monkeypatch.setattr(core.cnr_utils.requests, 'get', Mock(return_value=SimpleNamespace(status_code=404)))

    code, lines = deps_in_workflow('FooNode', 'BarNode')

    assert code == 1
    assert lines == ["Available version of 'comfyui-foo'", '[2026-01-01] 1.0.1 -- the first one', f'[2/2] [INSTALLED] {BAR_URL}',
                     "ERROR: could not install 1 nodepack(s): ['comfyui-foo']"]
    assert listing(custom_nodes) == ['ComfyUI-Bar']


@pytest.mark.parametrize('flags, code, failed', [
    (['--exit-on-fail'], 1, ['Failed nodes (1/1): comfyui-foo']),
    ([], 0, []),
], ids=['with --exit-on-fail', 'without'])
def test_install_of_a_registry_version_that_is_not_there_fails_with_exit_on_fail(
        core, custom_nodes, cm_cli, monkeypatch, flags, code, failed):  # noqa: F811
    monkeypatch.setattr(core.cnr_utils.requests, 'get', Mock(return_value=SimpleNamespace(status_code=404)))

    assert cm_cli['run']('install', 'comfyui-foo', *flags) == (
        code, ["Available version of 'comfyui-foo'", '[2026-01-01] 1.0.1 -- the first one'] + failed)


def test_failed_clone_is_told_when_the_registry_list_arrives_during_the_run(core, custom_nodes, cm_cli, deps_in_workflow,  # noqa: F811
                                                                            monkeypatch):
    """The install stands in for one that loads the registry list, as the URL install of the main line does: FOO_URL is then comfyui-foo."""
    registry = []

    async def get_cnr_data(*args, **kwargs):
        return registry

    async def gitclone_install(url, no_deps=False):
        registry.extend(REGISTRY)
        await core.unified_manager.reload('cache')
        return core.ManagedResult('install-git').fail(NO_CLONE[0])

    monkeypatch.setattr(core.cnr_utils, 'get_cnr_data', get_cnr_data)
    cm_cli['glob_core'].gitclone_install = gitclone_install

    code, lines = deps_in_workflow('FooNode')

    assert code == 1
    assert lines == [NO_CLONE[0], f"ERROR: An error occurred while installing '{FOO_URL}'.",
                     f"ERROR: could not install 1 nodepack(s): ['{FOO_URL}']"]


# without the option the command writes what it wrote: it does not read the registry list from the cache
@pytest.mark.parametrize('flags, foo, installed', [
    (('--install-missing',), 'installed', [BAR_URL]),
    ((), 'not-installed', []),
], ids=['with the option', 'without'])
def test_installed_registry_nodepack_is_left_alone_when_the_registry_does_not_answer(
        core, custom_nodes, cm_cli, deps_in_workflow, monkeypatch, tmp_path, flags, foo, installed):  # noqa: F811
    async def get_cnr_data(cache_mode=True, dont_wait=True):
        return REGISTRY if cache_mode else {}

    monkeypatch.setattr(core.cnr_utils, 'get_cnr_data', get_cnr_data)
    cm_cli['cmd_ctx'].mode = 'remote'
    cm_cli['cmd_ctx'].set_channel_mode = lambda channel, mode: asyncio.run(core.unified_manager.reload('remote', dont_wait=False))
    pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)

    code, lines = deps_in_workflow('FooNode', 'BarNode', flags=flags)

    assert (code, lines) == (0, [f'[{i}/{len(installed)}] [INSTALLED] {url}' for i, url in enumerate(installed, 1)])
    assert cm_cli['cloned'] == installed
    assert states(tmp_path) == {FOO_URL: foo, BAR_URL: 'not-installed'}
    assert listing(custom_nodes) == [os.path.basename(url) for url in installed] + ['comfyui-foo']


def test_registry_list_is_read_once_when_the_registry_answers(custom_nodes, cm_cli, deps_in_workflow, asked):  # noqa: F811
    pack(custom_nodes / 'ComfyUI-Bar', git_url=BAR_URL)

    code, lines = deps_in_workflow('BarNode')

    assert (code, lines) == (0, ['No missing nodepacks to install.'])
    assert asked == ['cache']


def test_registry_is_not_asked_after_a_failed_install(custom_nodes, cm_cli, deps_in_workflow, asked):  # noqa: F811
    cm_cli['cmd_ctx'].mode = 'remote'
    cm_cli['failing'][BAR_URL] = NO_DEPENDENCIES

    code, lines = deps_in_workflow('BarNode')

    assert code == -2
    assert 'registry' not in asked
