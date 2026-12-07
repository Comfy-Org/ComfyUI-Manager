import asyncio
import io
import json
import os
from types import SimpleNamespace
from typing import Optional

import pytest
import rich.console
import typer
from typing_extensions import Annotated

from test_invalid_installation import (BAR_URL, FOO_URL, NODE_LIST, cm_cli_function, core, custom_nodes,  # noqa: F401 -- fixtures
                                       listing, pack, reload)


@pytest.fixture
def cm_cli(core, custom_nodes, monkeypatch, tmp_path):  # noqa: F811
    async def get_data_by_mode(mode, filename, channel_url=None):
        if filename == 'extension-node-map.json':
            return {FOO_URL: [['FooNode'], {}], BAR_URL: [['BarNode'], {}]}
        return {'custom_nodes': [dict(item) for item in NODE_LIST]}

    async def auto_save_snapshot():
        pass

    monkeypatch.setattr(core, 'get_data_by_mode', get_data_by_mode)
    out = io.StringIO()
    namespace = {
        'asyncio': asyncio, 'os': os, 'json': json, 'core': core, 'unified_manager': core.unified_manager, 'typer': typer,
        'Annotated': Annotated, 'Optional': Optional, 'app': SimpleNamespace(command=lambda *args, **kwargs: lambda f: f),
        'print': rich.console.Console(file=out, width=1000, color_system=None).print,
        'auto_save_snapshot': auto_save_snapshot, 'comfy_path': str(tmp_path),
        'context': SimpleNamespace(manager_files_path=str(tmp_path)),
        'manager_util': SimpleNamespace(get_installed_packages=dict,
                                        PIPFixer=lambda *args: SimpleNamespace(fix_broken=lambda: None)),
        'cmd_ctx': SimpleNamespace(set_user_directory=lambda path: None, set_channel_mode=lambda channel, mode: reload(core),
                                   set_no_deps=lambda no_deps: None, mode='cache', channel='default'),
        'out': out}
    for name in ('enable_node', '_finalize_resolve', 'deps_in_workflow', 'install_deps'):
        cm_cli_function(name, namespace)
    return namespace


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
@pytest.mark.parametrize('folder, kwargs, foo, bar', [
    ('comfyui-foo', {'project_name': 'comfyui-foo', 'tracking': True}, 'installed', 'not-installed'),
    ('.disabled/comfyui-foo@1_0_1', {'project_name': 'comfyui-foo', 'tracking': True}, 'disabled', 'not-installed'),
    ('.disabled/comfyui-foo@nightly', {'git_url': FOO_URL}, 'disabled', 'not-installed'),
    ('ComfyUI-Bar', {'git_url': BAR_URL}, 'not-installed', 'installed'),
    ('.disabled/ComfyUI-Bar', {'git_url': BAR_URL}, 'not-installed', 'disabled'),
    ('ComfyUI-Bar.disabled', {'git_url': BAR_URL}, 'not-installed', 'disabled'),
], ids=['registry', 'registry-disabled', 'nightly-disabled', 'git', 'git-disabled', 'git-disabled-old-style'])
def test_deps_in_workflow_writes_the_state_of_each_nodepack(core, custom_nodes, cm_cli, tmp_path, folder, kwargs, foo, bar):  # noqa: F811
    pack(custom_nodes / folder, **kwargs)
    workflow = tmp_path / 'workflow.json'
    workflow.write_text(json.dumps({'nodes': [{'id': 1, 'type': 'FooNode'}, {'id': 2, 'type': 'BarNode'}]}))

    cm_cli['deps_in_workflow'](workflow=str(workflow), output=str(tmp_path / 'deps.json'), channel=None, mode=None,
                               user_directory=None)

    assert json.loads((tmp_path / 'deps.json').read_text()) == {
        'custom_nodes': {FOO_URL: {'state': foo, 'hash': '-'}, BAR_URL: {'state': bar, 'hash': '-'}}, 'unknown_nodes': []}


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
@pytest.mark.parametrize('folder, kwargs, url, enabled', [
    ('.disabled/comfyui-foo@1_0_1', {'project_name': 'comfyui-foo', 'tracking': True}, FOO_URL, 'comfyui-foo'),
    ('.disabled/ComfyUI-Bar', {'git_url': BAR_URL}, BAR_URL, 'ComfyUI-Bar'),
    ('ComfyUI-Bar.disabled', {'git_url': BAR_URL}, BAR_URL, 'ComfyUI-Bar'),
], ids=['registry', 'git', 'git-old-style'])
def test_install_deps_enables_a_disabled_nodepack(core, custom_nodes, cm_cli, tmp_path, folder, kwargs, url, enabled):  # noqa: F811
    pack(custom_nodes / folder, **kwargs)
    deps = tmp_path / 'deps.json'
    deps.write_text(json.dumps({'custom_nodes': {url: {'state': 'disabled', 'hash': '-'}}, 'unknown_nodes': []}))

    cm_cli['install_deps'](deps=str(deps), channel=None, mode=None, user_directory=None, uv_compile=False)

    assert listing(custom_nodes) == [enabled]
    assert cm_cli['out'].getvalue().splitlines()[-1] == 'Dependency installation and activation complete.'


BAZ_URL = 'https://github.com/example/comfyui-baz'
SHARED = {
    BAR_URL: [['SharedNode', 'BarNode'], {}],
    FOO_URL: [['SharedNode', 'TakenNode'], {'nodename_pattern': '^Foo'}],
    BAZ_URL: [['SharedNode'], {'preemptions': ['TakenNode']}],
}


def listed(nodepack_id, repository=None):
    nodepack = {'id': nodepack_id, 'name': nodepack_id, 'publisher': {'name': 'example'}, 'description': '',
                'latest_version': {'version': '1.0.0'}}
    return nodepack if repository is None else {**nodepack, 'repository': repository}


LISTED = [listed('comfyui-foo', FOO_URL), listed('comfyui-baz', 'https://GitHub.com/Example/ComfyUI-Baz.git'),
          listed('with-a-slash', BAZ_URL + '/'), listed('of-another-node', 'https://github.com/example/registers-another-node'),
          listed('without-a-repository')]


@pytest.fixture
def nodepacks_of(core, custom_nodes, monkeypatch, tmp_path):  # noqa: F811
    async def get_data_by_mode(mode, filename, channel_url=None):
        return SHARED if filename == 'extension-node-map.json' else {'custom_nodes': [dict(item) for item in NODE_LIST]}

    async def get_cnr_data(*args, **kwargs):
        return LISTED

    monkeypatch.setattr(core, 'get_data_by_mode', get_data_by_mode)
    monkeypatch.setattr(core.cnr_utils, 'get_cnr_data', get_cnr_data)
    reload(core)

    def nodepacks_of(workflow):
        (tmp_path / 'workflow.json').write_text(json.dumps(workflow))
        return asyncio.run(core.extract_nodes_from_workflow(str(tmp_path / 'workflow.json'), mode='cache'))

    return nodepacks_of


def shared(**properties):
    return {'type': 'SharedNode', 'properties': properties}


@pytest.mark.parametrize('nodes, nodepacks', [
    ([shared()], {BAR_URL}),
    ([{'type': 'SharedNode'}], {BAR_URL}),
    ([shared(aux_id='example/ComfyUI-Foo')], {FOO_URL}),
    ([shared(aux_id='Example/comfyui-foo/')], {FOO_URL}),
    ([shared(cnr_id='comfyui-foo', ver='1.0.1')], {FOO_URL}),
    ([shared(cnr_id='ComfyUI-Foo')], {FOO_URL}),
    ([shared(cnr_id='comfyui-baz', aux_id='example/ComfyUI-Foo')], {BAZ_URL}),
    ([shared(cnr_id='with-a-slash')], {BAZ_URL}),
    ([shared(cnr_id='not-in-the-registry', aux_id='example/ComfyUI-Foo')], {FOO_URL}),
    ([shared(cnr_id='not-in-the-registry')], {BAR_URL}),
    ([shared(cnr_id='of-another-node', aux_id='example/ComfyUI-Foo')], {FOO_URL}),
    ([shared(cnr_id='without-a-repository', aux_id='example/ComfyUI-Foo')], {FOO_URL}),
    ([shared(cnr_id='without-a-repository')], {BAR_URL}),
    ([shared(aux_id='example/registers-another-node')], {BAR_URL}),
    ([shared(cnr_id=7, aux_id=['example/ComfyUI-Foo'])], {BAR_URL}),
    ([{'type': 'SharedNode', 'properties': 'none'}], {BAR_URL}),
    ([shared(aux_id='example/ComfyUI-Foo'), shared(aux_id='example/comfyui-baz')], {FOO_URL, BAZ_URL}),
    ([shared(aux_id='example/ComfyUI-Foo'), shared(aux_id='example/ComfyUI-Foo')], {FOO_URL}),
    ([shared(aux_id='example/ComfyUI-Foo'), shared()], {FOO_URL, BAR_URL}),
], ids=['no properties', 'no properties key', 'aux_id', 'aux_id in another case', 'cnr_id', 'cnr_id in another case',
        'cnr_id before aux_id, of a repository with .git and in another case', 'cnr_id of a repository with a last slash',
        'cnr_id that the registry does not list', 'unlisted cnr_id alone', 'cnr_id of a nodepack without the node',
        'cnr_id without a repository', 'cnr_id without a repository alone',
        'aux_id of a nodepack without the node', 'properties that are no text', 'properties that are no object',
        'two nodes of two nodepacks', 'two nodes of one nodepack', 'a node with and a node without'])
def test_node_that_several_nodepacks_register_is_of_the_nodepack_that_the_workflow_records(nodepacks_of, nodes, nodepacks):
    assert nodepacks_of({'nodes': nodes}) == (nodepacks, set())


def test_nodepack_that_a_workflow_records_does_not_take_a_node_from_a_preemption_or_a_pattern(nodepacks_of):
    workflow = {'nodes': [{'type': 'TakenNode', 'properties': {'aux_id': 'example/ComfyUI-Foo'}},
                          {'type': 'FooOfAPattern', 'properties': {'aux_id': 'example/ComfyUI-Bar'}},
                          {'type': 'NoSuchNode', 'properties': {'aux_id': 'example/ComfyUI-Bar'}}]}

    assert nodepacks_of(workflow) == ({BAZ_URL, FOO_URL}, {'NoSuchNode'})


def test_node_in_a_group_node_is_of_the_nodepack_that_the_workflow_records(nodepacks_of):
    workflow = {'nodes': [], 'extra': {'groupNodes': {'group': {'nodes': [shared(aux_id='example/ComfyUI-Foo')]}}}}

    assert nodepacks_of(workflow) == ({FOO_URL}, set())


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_deps_in_workflow_names_the_nodepack_that_the_workflow_records(core, custom_nodes, cm_cli, monkeypatch, tmp_path):  # noqa: F811
    async def get_data_by_mode(mode, filename, channel_url=None):
        return SHARED if filename == 'extension-node-map.json' else {'custom_nodes': [dict(item) for item in NODE_LIST]}

    monkeypatch.setattr(core, 'get_data_by_mode', get_data_by_mode)
    workflow = tmp_path / 'workflow.json'
    workflow.write_text(json.dumps({'nodes': [shared(cnr_id='comfyui-foo')]}))

    cm_cli['deps_in_workflow'](workflow=str(workflow), output=str(tmp_path / 'deps.json'), channel=None, mode=None,
                               user_directory=None)

    assert json.loads((tmp_path / 'deps.json').read_text()) == {
        'custom_nodes': {FOO_URL: {'state': 'not-installed', 'hash': '-'}}, 'unknown_nodes': []}
