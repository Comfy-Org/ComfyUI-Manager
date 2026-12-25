import ast
import asyncio
import copy
import heapq
import importlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import threading
import types
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from aiohttp import web

from _install_flags_testutil import import_glob_security_utils, import_reader
from legacy_html_testutil import PACKAGE, generated_models, load_functions
from test_check_update_server import ended, listed, reports  # noqa: F401 -- fixture
from test_nightly_install_address import queue, registry  # noqa: F401 -- fixtures
from test_pip_blacklist_matching import set_lists  # noqa: F401 -- fixture
from test_url_requirements import startup_runs
from test_invalid_installation import (BAR_URL, FOO_URL, apply_reserved, core, custom_nodes, git_clone_stand_in, listing,  # noqa: F401 -- fixtures
                                       pack, registry_api, reload, reservations, run_glob_worker, update_all, update_all_queue)

PRESTARTUP = PACKAGE / 'prestartup_script.py'


def files(custom_nodes):  # noqa: F811
    return sorted(path.relative_to(custom_nodes).as_posix() for path in custom_nodes.rglob('*'))


def reserved_file(reservations):  # noqa: F811
    path = Path(reservations.file_path())
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else None


def glob_task(monkeypatch, kind, params):
    return generated_models(monkeypatch).QueueTaskItem.model_validate({'ui_id': 'row', 'client_id': 'client', 'kind': kind, 'params': params})


GLOB = {
    'install': {'id': 'comfyui-foo', 'version': '1.0.1', 'selected_version': '1.0.1', 'mode': 'cache', 'channel': 'default'},
    'install-nightly': {'id': 'comfyui-foo', 'version': '1.0.1', 'selected_version': 'nightly', 'mode': 'cache', 'channel': 'default'},
    'install-1.0.0': {'id': 'comfyui-foo', 'version': '1.0.0', 'selected_version': '1.0.0', 'mode': 'cache', 'channel': 'default'},
    'reinstall': {'id': 'comfyui-foo', 'version': '1.0.1', 'selected_version': '1.0.1', 'mode': 'cache', 'channel': 'default'},
    'uninstall': {'node_name': 'comfyui-foo', 'is_unknown': False},
    'update': {'node_name': 'comfyui-foo', 'node_ver': '1.0.0'},
    'fix': {'node_name': 'comfyui-foo', 'node_ver': '1.0.0'},
    'enable': {'cnr_id': 'comfyui-foo'},
    'disable': {'node_name': 'comfyui-foo', 'is_unknown': False},
}
LEGACY = {
    'install': ('row', 'comfyui-foo@1.0.1', 'default', 'cache', False, None),
    'install-nightly': ('row', 'comfyui-foo@nightly', 'default', 'cache', False, FOO_URL),
    'install-1.0.0': ('row', 'comfyui-foo@1.0.0', 'default', 'cache', False, None),
    'reinstall': ('row', 'comfyui-foo@1.0.1', 'default', 'cache', False, None),
    'uninstall': ('row', 'comfyui-foo', False),
    'update': ('row', 'comfyui-foo', '1.0.0'),
    'fix': ('row', 'comfyui-foo', '1.0.0'),
    'enable': ('row', 'comfyui-foo'),
    'disable': ('row', 'comfyui-foo', False),
}
INSTALLED = {
    'install': [], 'install-nightly': [], 'reinstall': ['comfyui-foo'], 'uninstall': ['comfyui-foo'], 'update': ['comfyui-foo'],
    'fix': ['comfyui-foo'], 'enable': ['.disabled/comfyui-foo@1_0_0'], 'disable': ['comfyui-foo'],
}
INSTALL = {'id': 'comfyui-foo', 'channel': 'default', 'mode': 'cache'}
RESERVED = {
    'install': ('install', {**INSTALL, 'version': '1.0.1', 'repo_url': None, 'skip_post_install': False}),
    'install-nightly': ('install', {**INSTALL, 'version': 'nightly', 'repo_url': FOO_URL, 'skip_post_install': False}),
    'reinstall': ('reinstall', {**INSTALL, 'version': '1.0.1', 'repo_url': None}),
    'uninstall': ('uninstall', {'id': 'comfyui-foo', 'is_unknown': False}),
    'update': ('update', {'id': 'comfyui-foo', 'version': '1.0.0'}),
    'fix': ('fix', {'id': 'comfyui-foo', 'version': '1.0.0'}),
    'enable': ('enable', {'id': 'comfyui-foo', 'version': '1.0.0'}),
    'disable': ('disable', {'id': 'comfyui-foo', 'is_unknown': False}),
}
SHOWN = {'install': '1.0.1', 'install-nightly': 'nightly', 'reinstall': '1.0.1', 'enable': '1.0.0'}
APPLIED = {
    'install': ['comfyui-foo'], 'install-nightly': ['comfyui-foo'], 'reinstall': ['comfyui-foo'], 'uninstall': [], 'update': ['comfyui-foo'],
    'fix': ['comfyui-foo'], 'enable': ['comfyui-foo'], 'disable': ['.disabled/comfyui-foo@1_0_0'],
}
PRINTED = {'install': 'INSTALLED', 'install-nightly': 'INSTALLED', 'reinstall': 'REINSTALLED', 'uninstall': 'UNINSTALLED', 'update': 'UPDATED',
           'fix': 'FIXED', 'enable': 'ENABLED', 'disable': 'DISABLED'}


def registry_versions(monkeypatch, core, latest='1.0.1'):  # noqa: F811
    def version(url, **kwargs):
        asked = url.split('version=')[1] if 'version=' in url else 'latest'
        asked = latest if asked == 'latest' else asked
        return SimpleNamespace(status_code=200, json=lambda: {
            'id': 'version-id', 'node_id': 'comfyui-foo', 'version': asked, 'status': 'NodeVersionStatusActive',
            'downloadUrl': f'https://example.invalid/comfyui-foo-{asked}.zip'})

    def archive(url, directory, name):
        asked = url.rsplit('-', 1)[1][:-len('.zip')]
        with zipfile.ZipFile(Path(directory) / name, 'w') as archive:
            archive.writestr('__init__.py', 'NODE_CLASS_MAPPINGS = {}\n')
            archive.writestr('pyproject.toml', f'[project]\nname = "comfyui-foo"\nversion = "{asked}"\n')

    monkeypatch.setattr(core.cnr_utils.requests, 'get', Mock(side_effect=version))
    monkeypatch.setattr(core.manager_funcs, 'is_flagged_install_allowed', lambda node_id: False)
    for name in ('download_url', 'basic_download_url'):
        monkeypatch.setattr(core.manager_downloader, name, Mock(side_effect=archive))


def nodepack_for(kind, custom_nodes, monkeypatch, core):  # noqa: F811
    for folder in INSTALLED[kind]:
        pack(custom_nodes / folder, 'comfyui-foo', version='1.0.0', tracking=True)
    registry_versions(monkeypatch, core)
    for tree in (core, import_reader('legacy')):
        git_clone_stand_in(monkeypatch, tree)
    reload(core)


def reserve(core, monkeypatch, kind):  # noqa: F811
    operation = kind.split('-')[0]
    if core.__name__.endswith('glob.manager_core'):
        (_, answer, status), = run_glob_worker(monkeypatch, core, glob_task(monkeypatch, operation, GLOB[kind]), allowed_levels=('middle', 'middle+', 'high+'))
        return answer, status
    return ended(core, monkeypatch, (operation, LEGACY[kind]))['row']


@pytest.mark.parametrize('kind', list(INSTALLED))
def test_a_nodepack_task_is_reserved_and_changes_nothing_on_disk(core, custom_nodes, reservations, monkeypatch, kind):  # noqa: F811
    nodepack_for(kind, custom_nodes, monkeypatch, core)
    before = files(custom_nodes)

    answer = reserve(core, monkeypatch, kind)

    assert answer == (['success', True] if core.__name__.endswith('legacy.manager_core') else ('success', 'success'))
    assert files(custom_nodes) == before
    kind_reserved, params = RESERVED[kind]
    assert reserved_file(reservations) == {'version': 1, 'actions': [{'key': 'comfyui-foo', 'kind': kind_reserved, 'params': params}]}
    assert reservations.view() == {'comfyui-foo': {'kind': kind_reserved, 'version': SHOWN.get(kind)}}
    assert not core.manager_downloader.download_url.called
    assert not core.unified_manager.execute_install_script.called


@pytest.mark.parametrize('kind', list(INSTALLED))
def test_the_start_carries_out_the_reserved_action_and_reports_it(core, custom_nodes, reservations, monkeypatch, kind):  # noqa: F811
    nodepack_for(kind, custom_nodes, monkeypatch, core)
    reserve(core, monkeypatch, kind)

    code, said, results = apply_reserved(core, monkeypatch)

    assert (code, said) == (0, [' '.join(f'1/1 [{PRINTED[kind]:^11}] comfyui-foo'.split())])
    assert results == {'comfyui-foo': {'kind': RESERVED[kind][0], 'status': 'success', 'msg': ''}}
    assert [x for x in listing(custom_nodes) if x != '.disabled/.trash'] == APPLIED[kind]
    if kind == 'install-nightly':
        assert (custom_nodes / 'comfyui-foo/.git/config').read_text() == f'[remote "origin"]\n\turl = {FOO_URL}\n'
    elif kind in ('install', 'reinstall', 'update'):
        assert 'version = "1.0.1"' in (custom_nodes / 'comfyui-foo/pyproject.toml').read_text()


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_an_action_that_fails_at_the_start_does_not_stop_the_ones_after_it(core, custom_nodes, reservations, monkeypatch):  # noqa: F811
    for name in ('comfyui-a', 'comfyui-b', 'comfyui-c'):
        pack(custom_nodes / name, name, tracking=True)
    reload(core)
    for name in ('comfyui-a', 'comfyui-b', 'comfyui-c'):
        reservations.request(name, reservations.Plan('disable', {'id': name, 'is_unknown': False}))
    (custom_nodes / '.disabled/comfyui-b@1_0_1').mkdir(parents=True)

    code, said, results = apply_reserved(core, monkeypatch)

    assert code == 1
    assert said == ['1/3 [ DISABLED ] comfyui-a',
                    f"2/3 [ FAILED ] comfyui-b => disable: Destination already exists: {custom_nodes / '.disabled/comfyui-b@1_0_1'}",
                    '3/3 [ DISABLED ] comfyui-c']
    assert [result['status'] for result in results.values()] == ['success', 'error', 'success']
    assert listing(custom_nodes) == ['comfyui-b', '.disabled/comfyui-a@1_0_1', '.disabled/comfyui-b@1_0_1', '.disabled/comfyui-c@1_0_1']


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_an_action_that_the_start_finds_done_is_skipped(core, custom_nodes, reservations, monkeypatch):  # noqa: F811
    pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    reservations.request('comfyui-foo', reservations.Plan('enable', {'id': 'comfyui-foo', 'version': '1.0.1'}))

    assert apply_reserved(core, monkeypatch) == (0, ['1/1 [ SKIPPED ] comfyui-foo => Already enabled'],
                                                 {'comfyui-foo': {'kind': 'enable', 'status': 'skip', 'msg': 'Already enabled'}})


@pytest.mark.parametrize('kind, params, msg', [
    ('install', {**GLOB['install'], 'id': 'comfyui-manager'}, "ignored: installing 'comfyui-manager'"),
    ('install', {**GLOB['install'], 'id': 'zz-nowhere', 'selected_version': 'nightly'},
     "Node 'zz-nowhere@nightly' not found in [ManagerChannel.default, ManagerDatabaseSource.cache]"),
    ('install', {**GLOB['install'], 'selected_version': '9.9.9'}, 'not available node: comfyui-foo@9.9.9'),
    ('uninstall', {'node_name': 'comfyui-manager', 'is_unknown': False}, "An error occurred while uninstalling 'comfyui-manager'."),
    ('fix', {'node_name': 'comfyui-baz', 'node_ver': '2.0.0'}, "An error occurred while fixing 'comfyui-baz@2.0.0'."),
], ids=['the manager itself', 'no repository for the nightly', 'a version the registry does not have', 'uninstall of the manager',
        'fix of a nodepack that is not installed'])
@pytest.mark.parametrize('core', ['glob'], indirect=True)
def test_a_task_that_the_checks_refuse_answers_as_before_and_reserves_nothing(core, custom_nodes, reservations, monkeypatch,  # noqa: F811
                                                                             kind, params, msg):
    monkeypatch.setattr(core.cnr_utils.requests, 'get', Mock(return_value=SimpleNamespace(status_code=404)))
    reload(core)

    assert run_glob_worker(monkeypatch, core, glob_task(monkeypatch, kind, params), allowed_levels=('middle', 'middle+', 'high+')) == [
        (kind, msg, 'error')]
    assert (reservations.view(), reserved_file(reservations)) == ({}, None)


UPDATE = {'comfyui-foo': {'kind': 'update', 'version': None}}
INSTALL_RESERVED = {'comfyui-foo': {'kind': 'install', 'version': '1.0.1'}}


@pytest.mark.parametrize('first, then, setup, answer, left', [
    ('install', 'uninstall', [], 'skip', {}),
    ('uninstall', 'install', [('comfyui-foo', '1.0.1')], 'skip', {}),
    ('disable', 'enable', [('comfyui-foo', '1.0.1')], 'skip', {}),
    ('enable', 'disable', [('.disabled/comfyui-foo@1_0_1', '1.0.1')], 'skip', {}),
    ('install', 'disable', [], 'skip', {}),
    ('update', 'install-1.0.0', [('comfyui-foo', '1.0.0')], 'skip', {}),
    ('disable', 'update', [('comfyui-foo', '1.0.1')], 'skip', {}),
    ('uninstall', 'update', [('comfyui-foo', '1.0.0')], 'success', UPDATE),
    ('install', 'install', [], 'success', INSTALL_RESERVED),
    ('install', 'fix', [], "An error occurred while fixing 'comfyui-foo@1.0.0'.", INSTALL_RESERVED),
], ids=['an uninstall of what is not installed cancels an install', 'an install of what is installed cancels an uninstall',
        'an enable of what is enabled cancels a disable', 'a disable of what is disabled cancels an enable',
        'a disable of what is not installed cancels an install', 'an install of the installed version cancels an update',
        'an update of what is up to date cancels a disable', 'another action replaces the reserved one',
        'the same task again', 'a refused task leaves the reservation'])
def test_a_later_task_on_the_nodepack_cancels_or_replaces_its_reserved_action(core, custom_nodes, reservations, monkeypatch,  # noqa: F811
                                                                             first, then, setup, answer, left):
    for folder, version in setup:
        pack(custom_nodes / folder, 'comfyui-foo', version=version, tracking=True)
    registry_versions(monkeypatch, core)
    reload(core)

    assert reserve(core, monkeypatch, first)[0] == 'success'
    assert list(reservations.view()) == ['comfyui-foo']
    assert reserve(core, monkeypatch, then)[0] == answer

    assert reservations.view() == left
    assert reserved_file(reservations) == ({'version': 1, 'actions': [{'key': 'comfyui-foo', **reservations.reserved['comfyui-foo']}]} if left else None)


def test_a_replaced_action_moves_to_the_end_and_an_empty_registry_removes_its_file(reservations):  # noqa: F811
    reservations.request('a', reservations.Plan('install', {'id': 'a', 'version': '1.0.0'}))
    reservations.request('b', reservations.Plan('uninstall', {'id': 'b', 'is_unknown': False}))
    reservations.request('a', reservations.Plan('update', {'id': 'a', 'version': None}))

    assert [action['key'] for action in reserved_file(reservations)['actions']] == ['b', 'a']
    assert reservations.view() == {'b': {'kind': 'uninstall', 'version': None}, 'a': {'kind': 'update', 'version': None}}
    assert sorted(os.listdir(os.path.dirname(reservations.file_path()))) == ['reserved-actions.json']

    uninstall_of_b = reservations.scheduled('b')
    assert reservations.cancel('b', uninstall_of_b) is True
    assert reservations.cancel('b', uninstall_of_b) is False
    assert reservations.cancel('a', reservations.scheduled('a')) is True
    assert reserved_file(reservations) is None


def test_a_cancel_leaves_an_action_that_replaced_the_one_it_was_asked_for(reservations):  # noqa: F811
    reservations.request('a', reservations.Plan('install', {'id': 'a', 'version': '1.0.0'}))
    install_of_a = reservations.scheduled('a')
    reservations.request('a', reservations.Plan('uninstall', {'id': 'a', 'is_unknown': False}))

    assert reservations.cancel('a', install_of_a) is False
    assert reservations.view() == {'a': {'kind': 'uninstall', 'version': None}}


def test_a_request_tells_whether_it_scheduled_an_action_canceled_the_scheduled_one_or_changed_nothing(reservations):  # noqa: F811
    install = reservations.Plan('install', {'id': 'a', 'version': '1.0.0'})
    found_as_asked = SimpleNamespace(result=True)

    assert reservations.request('a', install) == {'scheduled': 'install'}
    assert reservations.request('a', SimpleNamespace(result=False)) == {}
    assert reservations.request('a', found_as_asked) == {'canceled': 'install'}
    assert reservations.request('a', found_as_asked) == {}
    assert reservations.view() == {}


def legacy_routes(core, **names):  # noqa: F811
    return load_functions(PACKAGE / 'legacy/manager_server.py',
                          {'get_reserved', 'cancel_reserved', 'is_allowed_security_level', 'schedule_allowed', '_dedicated_install_allowed'}, {
        'routes': web.RouteTableDef(), 'web': web, 'logging': __import__('logging'), 'core': core,
        'reserved_actions': importlib.import_module('comfyui_manager.common.reserved_actions'),
        'manager_security': importlib.import_module('comfyui_manager.common.manager_security'),
        'args': SimpleNamespace(listen='127.0.0.1'),
        'is_local_mode': True, 'SECURITY_MESSAGE_MIDDLE': '', **names})


def glob_routes(core, monkeypatch, allowed=True, **names):  # noqa: F811
    models = generated_models(monkeypatch)
    return load_functions(PACKAGE / 'glob/manager_server.py', {'get_reserved', 'cancel_reserved', 'schedule_allowed', 'replaces_cnr_with_nightly'}, {
        'routes': web.RouteTableDef(), 'web': web, 'json': json, 'logging': __import__('logging'), 'core': core,
        'reserved_actions': importlib.import_module('comfyui_manager.common.reserved_actions'),
        'security_utils': SimpleNamespace(reject_non_json_post=importlib.import_module('comfyui_manager.common.manager_security').reject_non_json_post,
                                          is_allowed_security_level=lambda level: allowed),
        'ReservedCancelRequest': models.ReservedCancelRequest, 'ValidationError': __import__('pydantic').ValidationError,
        'SECURITY_MESSAGE_MIDDLE': '', **names})


def routes_of(core, monkeypatch, allowed=True):  # noqa: F811
    if core.__name__.endswith('glob.manager_core'):
        return glob_routes(core, monkeypatch, allowed)
    core.get_config()['security_level'] = 'normal' if allowed else 'strong'
    return legacy_routes(core)


def post(handler, body, content_type='application/json'):
    async def read_json():
        return json.loads(body)

    response = asyncio.run(handler(SimpleNamespace(content_type=content_type, json=read_json)))
    return response.status, json.loads(response.text) if response.content_type == 'application/json' else response.text


def test_the_reserved_route_tells_the_reserved_actions_and_what_the_last_start_reported(core, custom_nodes, reservations, monkeypatch):  # noqa: F811
    routes = routes_of(core, monkeypatch)
    assert json.loads(asyncio.run(routes['get_reserved'](None)).text) == {'reserved': {}, 'last_result': {}, 'last_applied_at': None, 'last_unreadable': None}

    reservations.request('comfyui-foo', reservations.Plan('install', {'id': 'comfyui-foo', 'version': '1.0.1'}))
    report = {'comfyui-baz': {'kind': 'uninstall', 'status': 'error', 'msg': 'Removal has not completed.'}}
    reservations.write_results(report)
    applied_at = json.loads(Path(reservations.result_path()).read_text(encoding='utf-8'))['applied_at']

    assert datetime.fromisoformat(applied_at).utcoffset() == timedelta(0)
    assert json.loads(asyncio.run(routes['get_reserved'](None)).text) == {
        'reserved': {'comfyui-foo': {'kind': 'install', 'version': '1.0.1'}}, 'last_result': report, 'last_applied_at': applied_at, 'last_unreadable': None}


GIT_URL_INSTALL = ('install', {'id': 'ComfyUI-Other', 'version': 'unknown', 'url': 'https://github.com/someone/ComfyUI-Other'})
COMFYUI_UPDATE = ('update-comfyui', {'stable': True})
COMFYUI_SWITCH = ('switch-comfyui', {'version': 'v0.3.60'})
EVERY_KIND = ['install', 'install of the nightly', 'reinstall', 'uninstall', 'update', 'fix', 'enable', 'disable',
              'install by git url', 'update of comfyui', 'switch of comfyui']


def scheduled_action(kind):
    return {'install by git url': GIT_URL_INSTALL, 'update of comfyui': COMFYUI_UPDATE, 'switch of comfyui': COMFYUI_SWITCH}.get(
        kind, RESERVED.get(kind.replace('install of the nightly', 'install-nightly')))


def cancel_of(reservations, cancel, action):  # noqa: F811
    reservations.request('a-key', reservations.Plan(*action))
    status, _ = post(cancel, '{"id": "a-key"}')
    return status, list(reservations.view())


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
@pytest.mark.parametrize('kind, on_loopback, on_a_public_listener', [
    ('install', 403, 403), ('install of the nightly', 403, 403), ('reinstall', 403, 403), ('uninstall', 403, 403),
    ('update', 403, 403), ('fix', 403, 403), ('enable', 403, 403), ('disable', 200, 200),
    ('install by git url', 200, 403), ('update of comfyui', 200, 200), ('switch of comfyui', 403, 403),
], ids=EVERY_KIND)
def test_a_scheduled_action_of_the_legacy_server_is_canceled_wherever_it_could_be_scheduled(core, custom_nodes, reservations,  # noqa: F811
                                                                                           kind, on_loopback, on_a_public_listener):
    core.get_config().update({'security_level': 'strong', 'allow_git_url_install': True})
    action = scheduled_action(kind)

    for listen, status in (('127.0.0.1', on_loopback), ('0.0.0.0', on_a_public_listener)):
        routes = legacy_routes(core, args=SimpleNamespace(listen=listen), is_local_mode=listen == '127.0.0.1')

        assert cancel_of(reservations, routes['cancel_reserved'], action) == (status, [] if status == 200 else ['a-key']), listen


@pytest.mark.parametrize('core', ['glob'], indirect=True)
@pytest.mark.parametrize('kind, status', [
    ('install', 403), ('install of the nightly', 403), ('reinstall', 403), ('uninstall', 403),
    ('update', 200), ('fix', 403), ('enable', 200), ('disable', 200),
    ('install by git url', 403), ('update of comfyui', 200), ('switch of comfyui', 403),
], ids=EVERY_KIND)
def test_a_scheduled_action_of_the_glob_server_is_canceled_wherever_it_could_be_scheduled(core, custom_nodes, reservations,  # noqa: F811
                                                                                         monkeypatch, kind, status):
    core.get_config()['security_level'] = 'strong'
    monkeypatch.setattr(core, 'is_comfyui_downgrade', lambda version: True)
    routes = glob_routes(core, monkeypatch, security_utils=import_glob_security_utils())

    assert cancel_of(reservations, routes['cancel_reserved'], scheduled_action(kind)) == (status, [] if status == 200 else ['a-key'])


@pytest.mark.parametrize('core', ['glob'], indirect=True)
def test_the_glob_cancel_of_an_enable_that_replaces_the_registry_version_with_the_nightly_asks_for_its_level(
        core, custom_nodes, reservations, monkeypatch):  # noqa: F811
    pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    pack(custom_nodes / '.disabled/comfyui-foo', 'comfyui-foo')
    reload(core)
    core.get_config()['security_level'] = 'strong'
    routes = glob_routes(core, monkeypatch, security_utils=import_glob_security_utils())

    assert cancel_of(reservations, routes['cancel_reserved'], ('enable', {'id': 'comfyui-foo', 'version': 'nightly'})) == (403, ['a-key'])


VERSION = {'project_name': 'comfyui-foo', 'tracking': True}
NIGHTLY = {'project_name': 'comfyui-foo', 'git_url': FOO_URL}
VERSION_ENABLED_NIGHTLY_DISABLED = {'comfyui-foo': VERSION, '.disabled/comfyui-foo@nightly': NIGHTLY}


def enable_below_the_level_of_a_nightly_install(core, monkeypatch, node_id):  # noqa: F811
    if core.__name__.endswith('glob.manager_core'):
        (_, answer, _), = run_glob_worker(monkeypatch, core, glob_task(monkeypatch, 'enable', {'cnr_id': node_id}), allowed_levels=('middle',))
        return answer
    return ended(core, monkeypatch, ('enable', ('row', node_id)), is_allowed_security_level=lambda level: level == 'middle')['row'][0]


@pytest.mark.parametrize('folders, node_id, answer', [
    (VERSION_ENABLED_NIGHTLY_DISABLED, 'comfyui-foo', 'failed'),
    ({'comfyui-foo': VERSION}, 'comfyui-foo', 'skip'),
    ({'comfyui-foo': NIGHTLY}, 'comfyui-foo', 'skip'),
    ({}, 'comfyui-foo', "Failed to enable: 'comfyui-foo'"),
    (VERSION_ENABLED_NIGHTLY_DISABLED, 'other', "Failed to enable: 'other'"),
    (VERSION_ENABLED_NIGHTLY_DISABLED, 'comfyui-foo@nightly', "Failed to enable: 'comfyui-foo@nightly'"),
    (VERSION_ENABLED_NIGHTLY_DISABLED, 'comfyui-foo2', "Failed to enable: 'comfyui-foo2'"),
    (VERSION_ENABLED_NIGHTLY_DISABLED, '', "Failed to enable: ''"),
], ids=['the nightly in the place of a registry version', 'a registry version enabled, nothing disabled', 'a nightly enabled, nothing disabled',
        'a pack that is not installed', 'another pack', 'with a version', 'a longer name', 'empty'])
def test_only_an_enable_that_would_schedule_the_nightly_is_held_to_its_level(core, custom_nodes, reservations, monkeypatch,  # noqa: F811
                                                                            folders, node_id, answer):
    for folder, made_with in folders.items():
        pack(custom_nodes / folder, **made_with)
    reload(core)

    assert enable_below_the_level_of_a_nightly_install(core, monkeypatch, node_id) == answer
    assert reservations.view() == {}


def test_the_cancel_route_leaves_an_action_that_replaced_the_one_it_was_let_through_for(core, custom_nodes, reservations, monkeypatch):  # noqa: F811
    reservations.request('comfyui-foo', reservations.Plan('install', {'id': 'comfyui-foo', 'version': '1.0.1'}))
    scheduled = reservations.scheduled

    def replaced_while_it_was_read(key):
        action = scheduled(key)
        reservations.request(key, reservations.Plan('uninstall', {'id': 'comfyui-foo', 'is_unknown': False}))
        return action

    monkeypatch.setattr(reservations, 'scheduled', replaced_while_it_was_read)

    assert post(routes_of(core, monkeypatch)['cancel_reserved'], '{"id": "comfyui-foo"}') == (
        409, "The action scheduled for 'comfyui-foo' changed while it was canceled. Look at it again.")
    assert reservations.view() == {'comfyui-foo': {'kind': 'uninstall', 'version': None}}


def test_the_cancel_route_removes_a_reservation_and_answers_the_rest(core, custom_nodes, reservations, monkeypatch):  # noqa: F811
    reservations.request('comfyui-foo', reservations.Plan('install', {'id': 'comfyui-foo', 'version': '1.0.1'}))
    reservations.request('comfyui-baz', reservations.Plan('disable', {'id': 'comfyui-baz', 'is_unknown': False}))
    cancel = routes_of(core, monkeypatch)['cancel_reserved']

    assert post(cancel, '{"id": "comfyui-foo"}') == (200, {'reserved': {'comfyui-baz': {'kind': 'disable', 'version': None}}})
    assert post(cancel, '{"id": "comfyui-foo"}') == (404, "No action is scheduled for 'comfyui-foo'")
    assert [action['key'] for action in reserved_file(reservations)['actions']] == ['comfyui-baz']


@pytest.mark.parametrize('body, content_type', [
    ('{"id": "comfyui-foo"}', 'text/plain'),
    ('{"id": 5}', 'application/json'),
    ('["comfyui-foo"]', 'application/json'),
], ids=['not json', 'no string id', 'not an object'])
def test_the_cancel_route_refuses_what_its_neighbours_refuse_and_keeps_the_reservation(core, custom_nodes, reservations, monkeypatch,  # noqa: F811
                                                                                      body, content_type):
    reservations.request('comfyui-foo', reservations.Plan('install', {'id': 'comfyui-foo', 'version': '1.0.1'}))

    assert post(routes_of(core, monkeypatch)['cancel_reserved'], body, content_type)[0] == 400
    assert list(reservations.view()) == ['comfyui-foo']


@pytest.mark.parametrize('core', ['glob'], indirect=True)
def test_the_websocket_state_carries_the_reserved_packs(core, custom_nodes, reservations, monkeypatch):  # noqa: F811
    models = generated_models(monkeypatch)
    path = PACKAGE / 'glob/manager_server.py'
    found = [node for node in ast.parse(path.read_text(encoding='utf-8')).body if getattr(node, 'name', None) == 'TaskQueue']
    namespace = {name: getattr(models, name) for name in dir(models) if not name.startswith('_')}
    namespace.update(core=core, reserved_actions=reservations, threading=threading, heapq=heapq, copy=copy, Optional=__import__('typing').Optional,
                     Any=__import__('typing').Any)
    exec(compile(ast.Module(found, []), str(path), 'exec'), namespace)
    reservations.request('comfyui-foo', reservations.Plan('uninstall', {'id': 'comfyui-foo', 'is_unknown': False}))

    state = namespace['TaskQueue']().get_current_state().model_dump(mode='json')

    assert state['reserved_packs'] == {'comfyui-foo': {'kind': 'uninstall', 'version': None}}
    assert state['installed_packs'] == {}


def test_the_server_tells_the_new_ui_that_it_reserves_actions(monkeypatch):
    flags = types.ModuleType('comfy_api.feature_flags')
    flags.SERVER_FEATURE_FLAGS = {}
    monkeypatch.setitem(sys.modules, 'comfy_api', types.ModuleType('comfy_api'))
    monkeypatch.setitem(sys.modules, 'comfy_api.feature_flags', flags)
    block = [node for node in ast.parse((PACKAGE / '__init__.py').read_text(encoding='utf-8')).body if isinstance(node, ast.Try)][0]

    exec(compile(ast.Module([block], []), '__init__.py', 'exec'), {})

    assert flags.SERVER_FEATURE_FLAGS['extension']['manager'] == {'supports_csrf_post': True, 'supports_reserved_actions': True}


def legacy_rows(core, reservations):  # noqa: F811
    handler = load_functions(PACKAGE / 'legacy/manager_server.py', {'fetch_customnode_list', 'reservation_key'}, {
        'routes': web.RouteTableDef(), 'web': web, 'core': core, 'reserved_actions': reservations, 'populate_markdown': lambda row: None,
        'logging': __import__('logging')})['fetch_customnode_list']
    return json.loads(asyncio.run(handler(SimpleNamespace(rel_url=SimpleNamespace(query={'mode': 'cache'})))).text)['node_packs']


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_a_reserved_row_of_the_legacy_list_tells_its_action(core, custom_nodes, reservations, listed):  # noqa: F811
    pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=True)
    reload(core)
    reservations.request('comfyui-foo', reservations.Plan('install', {'id': 'comfyui-foo', 'version': '1.0.1'}))
    rows = legacy_rows(core, reservations)

    assert rows['comfyui-foo']['reserved'] == {'kind': 'install', 'version': '1.0.1'}
    assert [key for key, row in rows.items() if 'reserved' in row] == ['comfyui-foo']


def git_url_route(core, allowed=True):  # noqa: F811
    return load_functions(PACKAGE / 'legacy/manager_server.py', {'install_custom_node_git_url', 'reservation_key'}, {
        'routes': web.RouteTableDef(), 'web': web, 'logging': __import__('logging'), 'core': core, 'git_utils': core.git_utils,
        'reserved_actions': importlib.import_module('comfyui_manager.common.reserved_actions'),
        'manager_security': importlib.import_module('comfyui_manager.common.manager_security'),
        '_dedicated_install_allowed': lambda flag: allowed, 'args': SimpleNamespace(listen='0.0.0.0'),
        'SECURITY_MESSAGE_FLAG_GIT_URL': '{listen}{network_mode}'})['install_custom_node_git_url']


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
@pytest.mark.parametrize('url, key, version', [
    ('https://github.com/someone/ComfyUI-Other', 'ComfyUI-Other', 'unknown'),
    (FOO_URL, 'comfyui-foo', 'nightly'),
], ids=['a repository the registry does not know', 'the repository of a registry nodepack'])
def test_an_install_by_git_url_is_reserved_and_the_start_clones_it(core, custom_nodes, reservations, monkeypatch, url, key, version):  # noqa: F811
    assert post(git_url_route(core), json.dumps({'url': url})) == (200, {'changed': True, 'scheduled': 'install'})
    assert reservations.view() == {key: {'kind': 'install', 'version': version}}
    assert list(custom_nodes.iterdir()) == []

    glob = importlib.import_module('comfyui_manager.glob.manager_core')
    for name in ('get_default_custom_nodes_path', 'get_config', 'get_data_by_mode'):
        monkeypatch.setattr(glob, name, getattr(core, name))
    glob_manager = glob.UnifiedManager()
    glob_manager.execute_install_script = Mock(return_value=True)
    monkeypatch.setattr(glob, 'unified_manager', glob_manager)
    monkeypatch.setattr(glob, 'execute_install_script', Mock(return_value=True))
    git_clone_stand_in(monkeypatch, glob)
    git_clone_stand_in(monkeypatch, core)

    code, said, results = apply_reserved(core, monkeypatch)

    assert (code, results[key]['status']) == (0, 'success')
    assert (custom_nodes / ('comfyui-foo' if version == 'nightly' else key) / '.git/config').read_text() == f'[remote "origin"]\n\turl = {url}\n'


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_a_clone_by_git_url_that_fails_at_the_start_is_reported_with_the_line_where_git_says_why(core, custom_nodes, reservations,  # noqa: F811
                                                                                                    monkeypatch):
    assert post(git_url_route(core), json.dumps({'url': 'https://github.com/someone/ComfyUI-Other'}))[0] == 200
    glob = importlib.import_module('comfyui_manager.glob.manager_core')
    for name in ('get_default_custom_nodes_path', 'get_config', 'get_data_by_mode'):
        monkeypatch.setattr(glob, name, getattr(core, name))
    monkeypatch.setattr(glob, 'unified_manager', glob.UnifiedManager())
    monkeypatch.setattr(glob, 'clone_repo', Mock(side_effect=glob.GitCommandError(['git', 'clone'], 128, stderr=(
        "Cloning into 'ComfyUI-Other'...\nfatal: repository 'https://github.com/someone/ComfyUI-Other/' not found\n"))))

    code, said, results = apply_reserved(core, monkeypatch)

    assert (code, results) == (1, {'ComfyUI-Other': {'kind': 'install', 'status': 'error', 'git_url': True,
                                                     'msg': "fatal: repository 'https://github.com/someone/ComfyUI-Other/' not found"}})


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_the_actions_that_the_start_did_not_reach_are_reported_as_failed_with_the_reason(core, custom_nodes, reservations, monkeypatch):  # noqa: F811
    reservations.request('comfyui-foo', reservations.Plan('uninstall', {'id': 'comfyui-foo', 'is_unknown': False}))
    reservations.request('zz-new', reservations.Plan('install', {'id': 'zz-new', 'version': 'unknown', 'url': 'https://github.com/example/zz-new'}))

    code, said, results = apply_reserved(core, monkeypatch, setup_fails=json.JSONDecodeError('Expecting value', '', 0))

    reason = 'Expecting value: line 1 column 1 (char 0)'
    assert (code, results) == ('raised', {'comfyui-foo': {'kind': 'uninstall', 'status': 'error', 'msg': reason},
                                          'zz-new': {'kind': 'install', 'status': 'error', 'msg': reason, 'git_url': True}})


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_an_action_that_ends_in_an_error_at_the_start_is_reported_with_the_line_that_says_why(core, custom_nodes, reservations, monkeypatch):  # noqa: F811
    pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    reload(core)
    reservations.request('comfyui-foo', reservations.Plan('disable', {'id': 'comfyui-foo', 'is_unknown': False}))
    monkeypatch.setattr(core.unified_manager, 'unified_disable', Mock(side_effect=PermissionError(13, 'Permission denied')))

    assert apply_reserved(core, monkeypatch)[2] == {'comfyui-foo': {'kind': 'disable', 'status': 'error', 'msg': '[Errno 13] Permission denied'}}


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_an_install_by_git_url_at_a_commit_is_scheduled_with_the_address_and_the_commit_as_asked(core, custom_nodes, reservations):  # noqa: F811
    url = 'https://github.com/someone/ComfyUI-Other@0123456789abcdef0123456789abcdef01234567'

    assert post(git_url_route(core), json.dumps({'url': url})) == (200, {'changed': True, 'scheduled': 'install'})
    assert reservations.reserved['ComfyUI-Other']['params']['url'] == url


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_an_install_by_git_url_that_its_checks_refuse_answers_as_before(core, custom_nodes, reservations):  # noqa: F811
    pack(custom_nodes / 'ComfyUI-Other')
    url = 'https://github.com/someone/ComfyUI-Other'

    assert post(git_url_route(core), json.dumps({'url': url})) == (400, f"Already exists: '{custom_nodes / 'ComfyUI-Other'}'")
    assert post(git_url_route(core), json.dumps({'url': 'not a url'})) == (400, "Invalid git url: 'not a url'")
    assert post(git_url_route(core, allowed=False), json.dumps({'url': 'https://github.com/someone/b'})) == (403, {'reason': 'allow_git_url_install'})
    assert reservations.view() == {}


def prestartup_block(test):
    body = ast.parse(PRESTARTUP.read_text(encoding='utf-8')).body
    blocks = [index for index, node in enumerate(body) if isinstance(node, ast.If) and ast.unparse(node.test) == test]
    assert len(blocks) == 1, test
    return blocks[0], body


def run_the_start(monkeypatch, tmp_path, ran, resolver_on=True, resolved=True, apply=None, result_path=None, failing=()):
    from test_version_switch_old_files import startup_functions
    resolver = types.ModuleType('comfyui_manager.common.unified_dep_resolver')

    class UvNotAvailableError(Exception):
        pass

    class UnifiedDepResolver:
        def __init__(self, **kwargs):
            pass

        def resolve_and_install(self):
            ran.append('the dependency resolver')
            if resolved is None:
                raise UvNotAvailableError()
            return SimpleNamespace(success=resolved, error='a conflict')

    resolver.UvNotAvailableError, resolver.UnifiedDepResolver = UvNotAvailableError, UnifiedDepResolver
    resolver.collect_base_requirements = resolver.collect_node_pack_paths = lambda path: []

    result_path = result_path or str(tmp_path / 'reserved-actions-result.json')

    def run_scheduled_cm_cli(command, path, *options):
        ran.append(command)
        if command != 'apply-reserved':
            return 0
        if apply is None:
            Path(result_path).write_text('{"applied_at": "now", "results": {}}')
            return 0
        exit_code = apply('--resolver-runs-next' in options)
        monkeypatch.setitem(sys.modules, resolver.__name__, resolver)
        return exit_code

    scripts = tmp_path / 'startup-scripts'
    scope = startup_functions(lambda name, module: monkeypatch.setitem(sys.modules, name, module), restore_snapshot_path=str(scripts / 'restore-snapshot.json'),
                              reserved_actions_path=str(scripts / 'reserved-actions.json'), script_list_path=str(scripts / 'install-scripts.txt'),
                              reserved_actions_result_path=result_path,
                              run_scheduled_cm_cli=run_scheduled_cm_cli, custom_nodes_base_path=str(tmp_path / 'custom_nodes'), comfy_path='',
                              folder_paths=SimpleNamespace(get_folder_paths=lambda name: []), processed_install=set(), _unified_resolver_succeeded=False,
                              is_installed=lambda *args: False, cm_global=SimpleNamespace(pip_overrides={}), print=lambda *args, **kwargs: None,
                              process_wrap=lambda cmd, cwd, env=None: ran.append(cmd[-1:]) or int(cmd[-1] in failing), __package__='comfyui_manager')
    monkeypatch.setitem(sys.modules, resolver.__name__, resolver)
    monkeypatch.setattr(scope['manager_util'], 'use_unified_resolver', resolver_on)
    monkeypatch.setattr(scope['manager_util'], 'unified_resolver_configured', resolver_on)
    monkeypatch.setattr(scope['manager_util'], 'dependency_management_enabled', True)
    first, body = prestartup_block('os.path.exists(restore_snapshot_path)')
    last, _ = prestartup_block('os.path.exists(script_list_path)')
    exec(compile(ast.Module(body[first:last + 1], []), str(PRESTARTUP), 'exec'), scope)
    return json.loads(Path(result_path).read_text())['results']


def test_the_start_carries_out_the_reservations_after_a_snapshot_restore_and_before_the_dependency_resolver_and_the_scripts(monkeypatch, tmp_path):
    scripts, nodepack = tmp_path / 'startup-scripts', tmp_path / 'nodepack'
    for folder in (scripts, nodepack):
        folder.mkdir()
    (nodepack / 'install.py').write_text('')
    (scripts / 'restore-snapshot.json').write_text('{}')
    (scripts / 'reserved-actions.json').write_text('{}')
    (scripts / 'install-scripts.txt').write_text(repr([str(nodepack), '#LAZY-INSTALL-SCRIPT', sys.executable]) + '\n')
    ran = []

    run_the_start(monkeypatch, tmp_path, ran)

    assert ran == ['restore-snapshot', 'apply-reserved', 'the dependency resolver', ['install.py']]


@pytest.fixture
def start(tmp_path, monkeypatch):
    scheduled = tmp_path / 'startup-scripts' / 'reserved-actions.json'
    scheduled.parent.mkdir()
    scheduled.write_text('{"version": 1, "actions": []}')
    index, body = prestartup_block('os.path.exists(reserved_actions_path)')
    function = [node for node in body if isinstance(node, ast.FunctionDef) and node.name == 'run_scheduled_cm_cli']
    cli_args = types.ModuleType('comfy.cli_args')
    cli_args.args = SimpleNamespace(listen='0.0.0.0')
    monkeypatch.setitem(sys.modules, 'comfy', types.ModuleType('comfy'))
    monkeypatch.setitem(sys.modules, 'comfy.cli_args', cli_args)
    monkeypatch.setenv('COMFYUI_PATH', str(tmp_path / 'ComfyUI'))

    def run(exit_code=0, resolver=False, dependency_management=True, reports=True, before_report=lambda: None):
        started = []
        manager_util = import_reader('glob').manager_util
        monkeypatch.setattr(manager_util, 'unified_resolver_configured', resolver)
        monkeypatch.setattr(manager_util, 'dependency_management_enabled', dependency_management)

        def process_wrap(cmd, cwd=None, handler=None, env=None):
            started.append((cmd, cwd, env))
            if isinstance(exit_code, Exception):
                raise exit_code
            before_report()
            if reports:
                (tmp_path / 'reserved-actions-result.json').write_text('{"applied_at": "now", "results": {}}')
            return exit_code

        namespace = {'os': os, 'sys': sys, 'print': lambda *args, **kwargs: run.said.append(' '.join(map(str, args))), 'reserved_actions_path': str(scheduled),
                     'reserved_actions_result_path': str(tmp_path / 'reserved-actions-result.json'),
                     'comfy_path': str(tmp_path / 'ComfyUI'), 'custom_nodes_base_path': str(tmp_path / 'custom_nodes'),
                     'manager_files_path': str(tmp_path), 'folder_paths': SimpleNamespace(
                         __file__=str(tmp_path / 'ComfyUI/folder_paths.py'),
                         get_folder_paths=lambda name: [str(tmp_path / 'custom_nodes'), str(tmp_path / 'more_custom_nodes')]),
                     'default_conf': {'allow_flagged_nodepack_install': 'True'}, 'process_wrap': process_wrap, 'script_executed': False,
                     'manager_security': SimpleNamespace(is_loopback_listener=lambda listen: False),
                     'manager_util': manager_util}
        exec(compile(ast.Module(function + [body[index]], []), str(PRESTARTUP), 'exec'), namespace)
        return started, namespace['script_executed'], scheduled.exists()

    run.said = []
    return run


def test_the_start_runs_cm_cli_with_the_environment_of_a_snapshot_restore_and_restarts(start, tmp_path):
    started, restarts, left = start()

    (cmd, cwd, env), = started
    assert cmd[1:] == ['-m', 'cm_cli', 'apply-reserved', str(tmp_path / 'startup-scripts' / 'reserved-actions.json'),
                       '--user-directory', str(tmp_path), '--custom-nodes-path', str(tmp_path / 'custom_nodes'),
                       '--custom-nodes-path', str(tmp_path / 'more_custom_nodes')]
    assert cwd == str(tmp_path / 'custom_nodes')
    assert (env['_COMFYUI_MANAGER_CNR_ALLOW_FLAGGED'], env['_COMFYUI_MANAGER_CNR_WHITELIST_DIR']) == ('true', str(tmp_path))
    assert (restarts, left) == (True, False)


def test_the_start_removes_the_reservations_and_restarts_when_cm_cli_reported_a_failed_action(start):
    started, restarts, left = start(1)

    assert (len(started), restarts, left) == (1, True, False)


@pytest.mark.parametrize('exit_code', [1, OSError('no python')], ids=['cm-cli ended before it reported', 'cm-cli did not run'])
def test_the_reservations_stay_and_the_start_does_not_restart_when_cm_cli_reported_nothing(start, tmp_path, exit_code):
    (tmp_path / 'reserved-actions-result.json').write_text('{"applied_at": "an earlier start", "results": {}}')

    started, restarts, left = start(exit_code, reports=False)

    assert (len(started), restarts, left) == (1, False, True)
    assert not (tmp_path / 'reserved-actions-result.json').exists()


def test_the_reservations_stay_and_cm_cli_does_not_run_when_the_report_of_an_earlier_start_cannot_be_removed(start, tmp_path, monkeypatch):
    earlier = tmp_path / 'reserved-actions-result.json'
    earlier.write_text('{"applied_at": "an earlier start", "results": {}}')
    remove = os.remove

    def held(path, *args, **kwargs):
        if str(path) == str(earlier):
            raise PermissionError(13, 'The process cannot access the file because it is being used by another process', str(path))
        return remove(path, *args, **kwargs)
    monkeypatch.setattr(os, 'remove', held)

    started, restarts, left = start()

    assert (started, restarts, left) == ([], False, True)
    assert earlier.read_text() == '{"applied_at": "an earlier start", "results": {}}'


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
@pytest.mark.parametrize('content, reason', [('{"version": 2, "actions": []}', 'unknown version 2'),
                                             ('not json', 'Expecting value: line 1 column 1 (char 0)')], ids=['an unknown version', 'not json'])
def test_a_reservation_file_that_cannot_be_read_is_set_aside_by_the_apply_and_reported_once(core, custom_nodes, reservations, monkeypatch,  # noqa: F811
                                                                                            content, reason):
    path = Path(reservations.file_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding='utf-8')

    code, said, results = apply_reserved(core, monkeypatch)

    aside = path.with_name('reserved-actions.unreadable.json')
    assert (code, results, path.exists(), aside.read_text(encoding='utf-8')) == (1, {}, False, content)
    assert json.loads(asyncio.run(routes_of(core, monkeypatch)['get_reserved'](None)).text)['last_unreadable'] == {
        'file': 'reserved-actions.unreadable.json', 'reason': reason}


NOT_JSON = '{"version": 1, "actions": ['


def a_reservation_file_that_can_be_neither_read_nor_set_aside(reservations, monkeypatch):  # noqa: F811
    path = Path(reservations.file_path())
    path.write_text(NOT_JSON, encoding='utf-8')
    replace = os.replace

    def held(source, target, **kwargs):
        if str(source) == str(path):
            raise PermissionError(13, 'The process cannot access the file because it is being used by another process', str(source))
        return replace(source, target, **kwargs)
    monkeypatch.setattr(os, 'replace', held)
    return path


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_a_reservation_file_that_can_be_neither_read_nor_set_aside_stays_and_the_apply_writes_no_report(core, custom_nodes, reservations,  # noqa: F811
                                                                                                        monkeypatch):
    path = a_reservation_file_that_can_be_neither_read_nor_set_aside(reservations, monkeypatch)

    with pytest.raises(PermissionError):
        apply_reserved(core, monkeypatch)

    assert (os.path.exists(reservations.result_path()), sorted(x.name for x in path.parent.iterdir()), path.read_text(encoding='utf-8')) == (
        False, ['reserved-actions.json'], NOT_JSON)


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_a_start_whose_reservation_file_can_be_neither_read_nor_set_aside_keeps_it_and_does_not_restart(start, core, custom_nodes, reservations,  # noqa: F811
                                                                                                        monkeypatch, tmp_path):
    monkeypatch.setattr(reservations.context, 'manager_files_path', str(tmp_path))
    path = a_reservation_file_that_can_be_neither_read_nor_set_aside(reservations, monkeypatch)

    def cm_cli_apply_reserved():
        with pytest.raises(PermissionError):
            apply_reserved(core, monkeypatch)

    started, restarts, left = start(exit_code=1, reports=False, before_report=cm_cli_apply_reserved)

    assert (len(started), restarts, left) == (1, False, True)
    assert (os.path.exists(reservations.result_path()), sorted(x.name for x in path.parent.iterdir()), path.read_text(encoding='utf-8')) == (
        False, ['reserved-actions.json'], NOT_JSON)
    assert "[ComfyUI-Manager] The reserved actions were not carried out, so they stay reserved." in start.said


def test_the_start_goes_on_when_the_apply_set_the_reservations_aside(start, tmp_path):
    scheduled = tmp_path / 'startup-scripts' / 'reserved-actions.json'

    def apply_that_sets_them_aside():
        os.replace(scheduled, scheduled.with_name('reserved-actions.unreadable.json'))

    started, restarts, left = start(exit_code=1, before_report=apply_that_sets_them_aside)

    assert (len(started), left) == (1, False)


@pytest.mark.parametrize('content', ['{"version": 2, "actions": []}', 'not json'], ids=['an unknown version', 'not json'])
def test_the_server_neither_schedules_nor_cancels_over_a_reservation_file_it_cannot_read(reservations, content):  # noqa: F811
    path = Path(reservations.file_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding='utf-8')
    reservations.synced_file_state = None

    with pytest.raises(ValueError, match="The scheduled actions in 'reserved-actions.json' cannot be read"):
        reservations.request('comfyui-foo', reservations.Plan('uninstall', {'id': 'comfyui-foo', 'is_unknown': False}))
    with pytest.raises(ValueError, match="The scheduled actions in 'reserved-actions.json' cannot be read"):
        reservations.cancel('comfyui-foo', {'kind': 'uninstall', 'params': {}})
    assert (reservations.view(), path.read_text(encoding='utf-8')) == ({}, content)


@pytest.mark.parametrize('kind, folder', [('install', 'comfyui-foo'), ('enable', 'comfyui-foo'), ('disable', '.disabled/comfyui-foo@1_0_1'),
                                          ('update', 'comfyui-foo')])
def test_a_queue_task_that_finds_the_nodepack_as_it_asks_says_that_it_canceled_what_was_scheduled(core, custom_nodes, reservations,  # noqa: F811
                                                                                                   monkeypatch, kind, folder):
    pack(custom_nodes / folder, 'comfyui-foo', version='1.0.1', tracking=True)
    registry_versions(monkeypatch, core)
    reload(core)
    reservations.request('comfyui-foo', reservations.Plan('uninstall', {'id': 'comfyui-foo', 'is_unknown': False}))

    if core.__name__.endswith('glob.manager_core'):
        (_, answer, _), = run_glob_worker(monkeypatch, core, glob_task(monkeypatch, kind.split('-')[0], GLOB[kind]), allowed_levels=('middle', 'middle+', 'high+'))
        said = run_glob_worker.messages
    else:
        done = next(event for event in reports(core, monkeypatch, (kind, LEGACY[kind])) if event['status'] == 'batch-done')
        answer, said = done['nodepack_result']['row'], done['canceled']

    assert answer == 'skip'
    assert said == ([['Its scheduled uninstall was canceled.']] if core.__name__.endswith('glob.manager_core') else {'row': 'uninstall'})
    assert reservations.view() == {}


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_cm_cli_clear_removes_the_reservations(core, custom_nodes, reservations):  # noqa: F811
    reservations.request('comfyui-foo', reservations.Plan('install', {'id': 'comfyui-foo', 'version': '1.0.1'}))
    cancel = load_functions(PACKAGE.parent / 'cm_cli/__main__.py', {'cancel'}, {
        'os': os, 'reserved_actions': reservations,
        'cmd_ctx': SimpleNamespace(get_startup_scripts_path=lambda: 'none', get_restore_snapshot_path=lambda: 'none')})['cancel']

    cancel()

    assert not os.path.exists(reservations.file_path())


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_a_pip_install_that_the_page_asks_for_is_left_to_the_start_which_runs_it(core, custom_nodes, monkeypatch, tmp_path):  # noqa: F811
    run = Mock(return_value=0)
    monkeypatch.setattr(core.manager_funcs, 'run_script', run)
    script = tmp_path / 'startup-scripts' / 'install-scripts.txt'
    pip = core.manager_util.make_pip_cmd(['install', '-U'])

    core.pip_install(['zz-package'])

    lines = [ast.literal_eval(line) for line in script.read_text(encoding='utf-8').splitlines()]
    assert lines == [['..', '#FORCE', *pip, 'zz-package']]
    assert run.call_count == 0
    assert startup_runs(tmp_path, lines) == [[*pip, 'zz-package']]


@pytest.mark.parametrize('core', ['glob'], indirect=True)
@pytest.mark.parametrize('kind, params, left', [
    ('uninstall', {'node_name': 'ComfyUI-Foo', 'is_unknown': False}, []),
    ('disable', {'node_name': 'ComfyUI-Foo', 'is_unknown': False}, ['.disabled/ComfyUI-Foo@1_0_1']),
], ids=['uninstall', 'disable'])
def test_cm_cli_finds_a_registry_nodepack_that_the_new_ui_named_in_other_letters(core, custom_nodes, reservations, monkeypatch,  # noqa: F811
                                                                                 kind, params, left):
    pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    reload(core)

    assert run_glob_worker(monkeypatch, core, glob_task(monkeypatch, kind, params)) == [(kind, 'success', 'success')]
    code, said, results = apply_reserved(core, monkeypatch)

    assert (code, results['comfyui-foo']['status']) == (0, 'success')
    assert listing(custom_nodes) == left


@pytest.mark.parametrize('kind', ['install', 'install-1.0.0'], ids=['the newest disabled version', 'the version asked for'])
def test_an_install_that_finds_the_version_disabled_is_reserved_as_its_enable(core, custom_nodes, reservations, monkeypatch, kind):  # noqa: F811
    pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', version='0.9.0', tracking=True)
    asked = '1.0.1' if kind == 'install' else '1.0.0'
    for version in ('1.0.0', '1.0.1'):
        pack(custom_nodes / f'.disabled/comfyui-foo@{version.replace(".", "_")}', 'comfyui-foo', version=version, tracking=True)
    registry_versions(monkeypatch, core)
    reload(core)

    assert reserve(core, monkeypatch, kind)[0] == 'success'
    assert reservations.view() == {'comfyui-foo': {'kind': 'enable', 'version': asked}}
    assert not core.cnr_utils.requests.get.called

    assert apply_reserved(core, monkeypatch)[0] == 0
    assert (custom_nodes / 'comfyui-foo/pyproject.toml').read_text().endswith(f'version = "{asked}"\n')


def test_update_all_leaves_a_nodepack_that_has_a_reserved_action(core, custom_nodes, reservations, monkeypatch):  # noqa: F811
    pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    pack(custom_nodes / 'comfyui-baz', 'comfyui-baz', version='2.0.0', tracking=True)
    pack(custom_nodes / 'ComfyUI-Bar', git_url='https://github.com/example/ComfyUI-Bar')
    reload(core)
    assert sorted(update_all(monkeypatch, core)) == ['ComfyUI-Bar', 'comfyui-baz', 'comfyui-foo']

    reservations.request('comfyui-foo', reservations.Plan('uninstall', {'id': 'comfyui-foo', 'is_unknown': False}))
    reservations.request('ComfyUI-Bar', reservations.Plan('disable', {'id': 'ComfyUI-Bar', 'is_unknown': True}))

    assert sorted(update_all(monkeypatch, core)) == ['comfyui-baz']
    assert [action['kind'] for action in reservations.reserved.values()] == ['uninstall', 'disable']


@pytest.mark.parametrize('installed', ['1.0.0', '1.0.1'], ids=['an update is available', 'up to date'])
def test_update_all_leaves_an_action_scheduled_while_it_runs_as_it_is(core, custom_nodes, reservations, monkeypatch, installed):  # noqa: F811
    pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', version=installed, tracking=True)
    registry_versions(monkeypatch, core)
    reload(core)
    queued = update_all_queue(monkeypatch, core)

    if core.__name__.endswith('glob.manager_core'):
        done = run_glob_worker(monkeypatch, core, glob_task(monkeypatch, 'disable', {'node_name': 'comfyui-foo', 'is_unknown': False}),
                               *queued, allowed_levels=('middle', 'middle+', 'high+'))
        answers = [result for _, result, _ in done]
    else:
        done = ended(core, monkeypatch, ('disable', ('a-row', 'comfyui-foo', False)), *queued)
        answers = [result['msg'] if isinstance(result, dict) else result for result, _ in done.values()]

    assert answers == ['success', 'skip']
    assert reservations.view() == {'comfyui-foo': {'kind': 'disable', 'version': None}}


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_a_legacy_task_asks_for_a_restart_while_its_nodepack_has_a_reserved_action(core, custom_nodes, reservations, monkeypatch):  # noqa: F811
    pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    pack(custom_nodes / 'comfyui-baz', 'comfyui-baz', version='2.0.0', tracking=True)
    reload(core)
    reservations.request('comfyui-baz', reservations.Plan('uninstall', {'id': 'comfyui-baz', 'is_unknown': False}))
    reservations.request('comfyui-foo', reservations.Plan('disable', {'id': 'comfyui-foo', 'is_unknown': False}))

    events = reports(core, monkeypatch, ('enable', ('enable', 'comfyui-foo')), ('disable', ('disable', 'comfyui-baz', False)))

    assert {event['target']: event['restart_required'] for event in events if event['status'] == 'in_progress'} == {
        'enable': False, 'disable': True}
    assert next(event for event in events if event['status'] == 'batch-done')['restart_required'] is True
    assert reservations.view() == {'comfyui-baz': {'kind': 'disable', 'version': None}}


def legacy_enable_button(queue, reservations, body):  # noqa: F811
    response = asyncio.run(queue['_queue_node_install'](body, 'install'))
    queue['finalize_temp_queue_batch']()
    asyncio.run(queue['task_worker']())
    done = [event['nodepack_result'] for event in queue['events'] if event['status'] == 'batch-done']
    return response.status, response.text, done


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
@pytest.mark.parametrize('installed, before, answer, after', [
    ('comfyui-foo', {}, (200, None, [{'the row': 'skip'}]), {}),
    ('comfyui-foo', {'comfyui-foo': 'disable'}, (200, None, [{'the row': 'skip'}]), {}),
    ('.disabled/comfyui-foo@1_0_1', {}, (200, None, [{'the row': 'success'}]), {'comfyui-foo': 'enable'}),
    (None, {}, (400, 'Specified inactive node not exists: comfyui-foo', []), {}),
], ids=['enabled', 'enabled with a disable reserved', 'disabled', 'not installed'])
def test_the_legacy_enable_button_without_a_version_enables_the_installed_nodepack(core, custom_nodes, reservations, queue, monkeypatch,  # noqa: F811
                                                                                   installed, before, answer, after):
    if installed:
        pack(custom_nodes / installed, 'comfyui-foo', tracking=True)
    reload(core)
    for key, kind in before.items():
        reservations.request(key, reservations.Plan(kind, {'id': key, 'is_unknown': False}))
    monkeypatch.setattr(core.cnr_utils.requests, 'get', Mock(side_effect=AssertionError('the registry is not asked')))

    status, text, done = legacy_enable_button(queue, reservations, {'id': 'comfyui-foo', 'version': '1.0.1', 'channel': 'default', 'mode': 'cache',
                                                                    'ui_id': 'the row', 'skip_post_install': True})

    assert (status, text if status != 200 else None, done) == answer
    assert {key: action['kind'] for key, action in reservations.view().items()} == after


REFUSED_ADDRESS = "An address with a user or a password is not installed from the page: let a credential helper of git give the login for its host, or install it with cm-cli."


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
@pytest.mark.parametrize('url', ['https://someone:pass-1@git.example.invalid/someone/ComfyUI-Other', 'https://someone:pass-1@github.com/someone/ComfyUI-Other',
                                 'https://pass-1@git.example.invalid/someone/ComfyUI-Other'], ids=['a user and a password', 'on GitHub', 'a token alone'])
def test_an_install_by_git_url_with_a_user_or_a_password_is_refused_and_schedules_writes_and_logs_nothing(core, custom_nodes, reservations,  # noqa: F811
                                                                                                      caplog, url):
    caplog.set_level(__import__('logging').DEBUG)

    assert post(git_url_route(core), json.dumps({'url': url})) == (400, REFUSED_ADDRESS)

    assert reservations.view() == {}
    assert not Path(reservations.file_path()).exists()
    assert listing(custom_nodes) == []
    assert 'pass-1' not in caplog.text


MIXED = 'ComfyUI_Mixed'
MIXED_GLOB = {
    'uninstall': {'node_name': MIXED, 'is_unknown': False}, 'disable': {'node_name': MIXED, 'is_unknown': False},
    'enable': {'cnr_id': MIXED}, 'update': {'node_name': MIXED, 'node_ver': '1.0.0'}, 'fix': {'node_name': MIXED, 'node_ver': '1.0.0'},
    'reinstall': {'id': MIXED, 'version': '1.0.0', 'selected_version': '1.0.0', 'mode': 'cache', 'channel': 'default'},
}
MIXED_LEGACY = {
    'uninstall': (MIXED, False), 'disable': (MIXED, False), 'enable': (MIXED,), 'update': (MIXED, '1.0.0'), 'fix': (MIXED, '1.0.0'),
    'reinstall': (f'{MIXED}@1.0.0', 'default', 'cache', False, None),
}


def mixed_after(kind, sent):
    return {'uninstall': [], 'disable': [f'.disabled/{sent}@1_0_0'], 'enable': [sent], 'update': [MIXED], 'fix': [MIXED], 'reinstall': [sent]}[kind]


@pytest.fixture
def mixed_case_registry(core, custom_nodes, monkeypatch):  # noqa: F811
    import test_invalid_installation
    monkeypatch.setattr(test_invalid_installation, 'REGISTRY', test_invalid_installation.REGISTRY + [
        {'id': MIXED, 'name': 'Mixed', 'repository': 'https://github.com/example/ComfyUI_Mixed', 'publisher': {'name': 'example'},
         'description': '', 'latest_version': {'version': '1.0.1'}}])

    def version(url, **kwargs):
        if f'/nodes/{MIXED}/' not in url:
            return SimpleNamespace(status_code=404)
        asked = url.split('version=')[1] if 'version=' in url else '1.0.1'
        return SimpleNamespace(status_code=200, json=lambda: {
            'id': 'version-id', 'node_id': MIXED, 'version': asked, 'status': 'NodeVersionStatusActive',
            'downloadUrl': f'https://example.invalid/{MIXED}-{asked}.zip'})

    def archive(url, directory, name):
        asked = url.rsplit('-', 1)[1][:-len('.zip')]
        with zipfile.ZipFile(Path(directory) / name, 'w') as archive:
            archive.writestr('__init__.py', 'NODE_CLASS_MAPPINGS = {}\n')
            archive.writestr('pyproject.toml', f'[project]\nname = "{MIXED}"\nversion = "{asked}"\n')

    monkeypatch.setattr(core.cnr_utils.requests, 'get', Mock(side_effect=version))
    for name in ('download_url', 'basic_download_url'):
        monkeypatch.setattr(core.manager_downloader, name, Mock(side_effect=archive))


def reserve_and_apply_mixed(core, custom_nodes, reservations, monkeypatch, kind, sent):  # noqa: F811
    pack(custom_nodes / (f'.disabled/{MIXED}@1_0_0' if kind == 'enable' else MIXED), MIXED, version='1.0.0', tracking=True)
    reload(core)

    if core.__name__.endswith('glob.manager_core'):
        params = {key: sent if value == MIXED else value for key, value in MIXED_GLOB[kind].items()}
        (_, answer, _), = run_glob_worker(monkeypatch, core, glob_task(monkeypatch, kind, params), allowed_levels=('middle', 'middle+', 'high+'))
    else:
        item = tuple(x.replace(MIXED, sent) if isinstance(x, str) else x for x in MIXED_LEGACY[kind])
        answer = ended(core, monkeypatch, (kind, ('row', *item)))['row'][0]
    assert answer == 'success'
    assert list(reservations.view()) == [MIXED.lower()]

    code, said, results = apply_reserved(core, monkeypatch)

    assert results == {MIXED.lower(): {'kind': kind, 'status': 'success', 'msg': ''}}
    assert code == 0
    assert [x for x in listing(custom_nodes) if x != '.disabled/.trash'] == mixed_after(kind, sent)
    if kind == 'update':
        assert 'version = "1.0.1"' in (custom_nodes / MIXED / 'pyproject.toml').read_text()
    if kind == 'fix':
        assert core.unified_manager.execute_install_script.called


@pytest.mark.parametrize('kind', list(MIXED_GLOB))
def test_the_start_carries_out_the_reserved_action_of_a_registry_nodepack_whose_id_is_not_lower_case(
        core, custom_nodes, reservations, monkeypatch, mixed_case_registry, kind):  # noqa: F811
    reserve_and_apply_mixed(core, custom_nodes, reservations, monkeypatch, kind, MIXED)


@pytest.mark.parametrize('kind', list(MIXED_GLOB))
def test_the_start_carries_out_the_reserved_action_of_a_registry_nodepack_that_a_request_named_in_lower_case(
        core, custom_nodes, reservations, monkeypatch, mixed_case_registry, kind):  # noqa: F811
    reserve_and_apply_mixed(core, custom_nodes, reservations, monkeypatch, kind, MIXED.lower())


@pytest.mark.parametrize('sent', [MIXED, MIXED.lower()], ids=['as the registry spells it', 'in lower case'])
def test_a_core_finds_a_registry_nodepack_after_a_reload_whatever_the_case_it_is_named_in(core, custom_nodes, mixed_case_registry, sent):  # noqa: F811
    pack(custom_nodes / MIXED, MIXED, version='1.0.0', tracking=True)
    pack(custom_nodes / f'.disabled/{MIXED}@0_9_0', MIXED, version='0.9.0', tracking=True)
    manager = reload(core)

    assert (manager.is_enabled(sent, 'cnr'), manager.is_disabled(sent, '0.9.0')) == (True, True)


def test_an_install_beside_an_unknown_folder_whose_name_differs_only_in_letter_case_goes_to_its_own_folder(
        core, custom_nodes, reservations, monkeypatch):  # noqa: F811
    pack(custom_nodes / 'ComfyUI-FOO', git_url='https://github.com/someone/ComfyUI-FOO')
    registry_versions(monkeypatch, core)
    reload(core)

    if (custom_nodes / 'comfyui-foo').exists():  # a file system that ignores letter case, as on Windows, has no folder of its own for it
        assert reserve(core, monkeypatch, 'install')[0] == f"Install path already exists: {custom_nodes / 'comfyui-foo'}"
        assert reservations.view() == {}
        return
    assert reserve(core, monkeypatch, 'install')[0] == 'success'
    code, said, results = apply_reserved(core, monkeypatch)

    assert (code, results['comfyui-foo']['status']) == (0, 'success')
    assert listing(custom_nodes) == ['ComfyUI-FOO', 'comfyui-foo']


@pytest.mark.parametrize('core', ['glob'], indirect=True)
@pytest.mark.parametrize('sent', [MIXED, MIXED.lower()], ids=['as the registry spells it', 'in lower case'])
def test_a_request_finds_a_registry_nodepack_whose_id_is_not_lower_case_whatever_the_case_it_is_sent_in(
        core, custom_nodes, reservations, monkeypatch, mixed_case_registry, sent):  # noqa: F811
    pack(custom_nodes / MIXED, MIXED, version='1.0.0', tracking=True)
    reload(core)
    reservations.request(MIXED.lower(), reservations.Plan('uninstall', {'id': MIXED.lower(), 'is_unknown': False}))

    task = glob_task(monkeypatch, 'install', {**MIXED_GLOB['reinstall'], 'id': sent})
    assert run_glob_worker(monkeypatch, core, task) == [('install', 'skip', 'skip')]
    assert reservations.view() == {}

    task = glob_task(monkeypatch, 'disable', {'node_name': sent, 'is_unknown': False})
    assert run_glob_worker(monkeypatch, core, task) == [('disable', 'success', 'success')]
    assert reservations.view() == {MIXED.lower(): {'kind': 'disable', 'version': None}}


MANAGER_TASKS = {
    'install': ({'id': 'comfyui-manager', 'version': '1.0.0', 'selected_version': '1.0.0', 'mode': 'cache', 'channel': 'default'},
                ('comfyui-manager@1.0.0', 'default', 'cache', False, None), "ignored: installing 'comfyui-manager'"),
    'reinstall': ({'id': 'comfyui-manager', 'version': '1.0.0', 'selected_version': '1.0.0', 'mode': 'cache', 'channel': 'default'},
                  ('comfyui-manager@1.0.0', 'default', 'cache', False, None), "ignored: installing 'comfyui-manager'"),
    'uninstall': ({'node_name': 'comfyui-manager', 'is_unknown': False}, ('comfyui-manager', False), "An error occurred while uninstalling 'comfyui-manager'."),
    'disable': ({'node_name': 'comfyui-manager', 'is_unknown': False}, ('comfyui-manager', False), "Failed to disable: 'comfyui-manager'"),
    'enable': ({'cnr_id': 'comfyui-manager'}, ('comfyui-manager',), "Failed to enable: 'comfyui-manager'"),
}


@pytest.mark.parametrize('kind', list(MANAGER_TASKS))
def test_a_task_on_comfyui_manager_itself_is_refused_when_it_is_asked(core, custom_nodes, reservations, monkeypatch, kind):  # noqa: F811
    pack(custom_nodes / 'comfyui-manager', 'comfyui-manager', version='1.0.0', tracking=True)
    pack(custom_nodes / '.disabled/comfyui-manager@0_9_0', 'comfyui-manager', version='0.9.0', tracking=True)
    registry_versions(monkeypatch, core)
    reload(core)
    glob_params, legacy_item, answer = MANAGER_TASKS[kind]

    if core.__name__.endswith('glob.manager_core'):
        assert run_glob_worker(monkeypatch, core, glob_task(monkeypatch, kind, glob_params)) == [(kind, answer, 'error')]
    else:
        assert ended(core, monkeypatch, (kind, ('row', *legacy_item))) == {'row': [answer, False]}
    assert reservations.view() == {}


def test_an_uninstall_of_a_nodepack_whose_only_folder_is_an_invalid_installation_is_reserved(core, custom_nodes, reservations,  # noqa: F811
                                                                                             monkeypatch):
    pack(custom_nodes / 'ComfyUI-Foo-main', 'comfyui-foo')
    reload(core)

    assert reserve(core, monkeypatch, 'uninstall')[0] == 'success'
    assert reservations.view() == {'comfyui-foo': {'kind': 'uninstall', 'version': None}}

    assert apply_reserved(core, monkeypatch)[2] == {'comfyui-foo': {'kind': 'uninstall', 'status': 'success', 'msg': ''}}
    assert listing(custom_nodes) == []


def test_a_fix_of_a_nodepack_whose_folder_is_gone_since_the_scan_is_refused(core, custom_nodes):  # noqa: F811
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=True)
    manager = reload(core)
    shutil.rmtree(folder)

    res = manager.check_fix('comfyui-foo', '1.0.0')
    assert (res.result, res.msg) == (False, 'not found: comfyui-foo@1.0.0')


@pytest.mark.parametrize('skip_post_install', [False, True], ids=['scripts run', 'scripts skipped'])
def test_the_start_skips_the_scripts_of_an_install_that_was_asked_without_them(core, custom_nodes, reservations, monkeypatch,  # noqa: F811
                                                                               skip_post_install):
    registry_versions(monkeypatch, core)
    reload(core)
    if core.__name__.endswith('glob.manager_core'):
        task = glob_task(monkeypatch, 'install', {**GLOB['install'], 'skip_post_install': skip_post_install})
        assert run_glob_worker(monkeypatch, core, task) == [('install', 'success', 'success')]
    else:
        assert ended(core, monkeypatch, ('install', ('row', 'comfyui-foo@1.0.1', 'default', 'cache', skip_post_install, None)))['row'][0] == 'success'

    assert apply_reserved(core, monkeypatch)[0] == 0
    assert (custom_nodes / 'comfyui-foo/.tracking').exists()
    assert core.unified_manager.execute_install_script.called is not skip_post_install


@pytest.mark.parametrize('content', ['{"applied_at": "2026-12-09T10:00:00+00:00", "resu', '{"applied_at": 5, "results": {}}',
                                     '{"applied_at": "2026-12-09T10:00:00+00:00", "results": []}'],
                         ids=['cut short', 'a time that is no text', 'results that are no map'])
def test_a_results_file_that_cannot_be_read_leaves_the_reserved_actions_to_the_route(core, custom_nodes, reservations, monkeypatch, caplog,  # noqa: F811
                                                                                      content):
    reservations.request('comfyui-foo', reservations.Plan('install', {'id': 'comfyui-foo', 'version': '1.0.1'}))
    Path(reservations.result_path()).write_text(content, encoding='utf-8')

    answer = json.loads(asyncio.run(routes_of(core, monkeypatch)['get_reserved'](None)).text)

    assert answer == {'reserved': {'comfyui-foo': {'kind': 'install', 'version': '1.0.1'}}, 'last_result': {}, 'last_applied_at': None,
                      'last_unreadable': None}
    assert 'could not be read' in caplog.text


@pytest.mark.parametrize('content', ['{"version": 1, "act', '{"version": 2, "actions": []}',
                                     '{"version": 1, "actions": [{"key": "a", "kind": "explode", "params": {}}]}'],
                         ids=['cut short', 'another version', 'an unknown kind'])
def test_a_reservation_file_that_cannot_be_read_never_fails_a_route(core, custom_nodes, reservations, monkeypatch, caplog, content):  # noqa: F811
    Path(reservations.file_path()).write_text(content, encoding='utf-8')

    answer = json.loads(asyncio.run(routes_of(core, monkeypatch)['get_reserved'](None)).text)

    assert answer == {'reserved': {}, 'last_result': {}, 'last_applied_at': None, 'last_unreadable': None}
    assert 'could not be read' in caplog.text


@pytest.mark.skipif(os.name == 'nt' or (hasattr(os, 'geteuid') and os.geteuid() == 0), reason='needs a folder that its permissions keep from being written')
def test_a_reservation_that_cannot_be_written_fails_and_changes_nothing(reservations, tmp_path):  # noqa: F811
    reservations.request('comfyui-foo', reservations.Plan('install', {'id': 'comfyui-foo', 'version': '1.0.1'}))
    before = Path(reservations.file_path()).read_bytes()
    (tmp_path / 'startup-scripts').chmod(0o555)
    try:
        with pytest.raises(OSError):
            reservations.request('comfyui-baz', reservations.Plan('uninstall', {'id': 'comfyui-baz', 'is_unknown': False}))
        with pytest.raises(OSError):
            reservations.cancel('comfyui-foo', reservations.scheduled('comfyui-foo'))
    finally:
        (tmp_path / 'startup-scripts').chmod(0o755)

    assert reservations.view() == {'comfyui-foo': {'kind': 'install', 'version': '1.0.1'}}
    assert Path(reservations.file_path()).read_bytes() == before


def test_the_reserved_actions_follow_the_file_that_another_process_cleared_or_replaced(reservations):  # noqa: F811
    reservations.request('comfyui-foo', reservations.Plan('uninstall', {'id': 'comfyui-foo', 'is_unknown': False}))
    os.remove(reservations.file_path())

    assert reservations.view() == {}
    reservations.request('ComfyUI-Bar', reservations.Plan('disable', {'id': 'ComfyUI-Bar', 'is_unknown': True}))
    disable_of_bar = reservations.scheduled('ComfyUI-Bar')
    assert [action['key'] for action in reserved_file(reservations)['actions']] == ['ComfyUI-Bar']

    replaced = {'version': 1, 'actions': [{'key': 'comfyui-baz', 'kind': 'enable', 'params': {'id': 'comfyui-baz'}}]}
    Path(reservations.file_path() + '.new').write_text(json.dumps(replaced), encoding='utf-8')
    os.replace(reservations.file_path() + '.new', reservations.file_path())

    assert reservations.view() == {'comfyui-baz': {'kind': 'enable', 'version': None}}
    assert reservations.cancel('ComfyUI-Bar', disable_of_bar) is False


def ask(core, monkeypatch, kind, glob_params, legacy_item):  # noqa: F811
    if core.__name__.endswith('glob.manager_core'):
        (_, answer, _), = run_glob_worker(monkeypatch, core, glob_task(monkeypatch, kind, glob_params), allowed_levels=('middle', 'middle+', 'high+'))
        return answer
    return ended(core, monkeypatch, (kind, ('row', *legacy_item)))['row'][0]


@pytest.mark.parametrize('version, folder', [('nightly', '.disabled/comfyui-foo@nightly'), ('1.0.0', '.disabled/comfyui-foo@1_0_0')])
def test_an_update_of_a_version_that_is_not_enabled_is_not_available(core, custom_nodes, reservations, monkeypatch, version, folder):  # noqa: F811
    pack(custom_nodes / folder, 'comfyui-foo', version='1.0.0', tracking=version != 'nightly', git_url=FOO_URL if version == 'nightly' else None)
    registry_versions(monkeypatch, core)
    manager = reload(core)

    res = manager.unified_update('comfyui-foo', version)

    assert (res.result, res.msg) == (False, f'Update not available: comfyui-foo@{version}')
    ask(core, monkeypatch, 'update', {'node_name': 'comfyui-foo', 'node_ver': version}, ('comfyui-foo', version))
    assert reservations.view() == {}


def a_file_at(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('')
    return path


def test_an_install_that_would_disable_the_enabled_nightly_into_a_taken_place_is_refused_when_it_is_asked(
        core, custom_nodes, reservations, monkeypatch):  # noqa: F811
    pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', git_url=FOO_URL)
    taken = a_file_at(custom_nodes / '.disabled/comfyui-foo@nightly')
    registry_versions(monkeypatch, core)
    reload(core)

    assert ask(core, monkeypatch, 'install', GLOB['install'], LEGACY['install'][1:]) == f'Destination already exists: {taken}'
    assert reservations.view() == {}


def test_an_install_whose_disabled_registry_version_cannot_be_enabled_in_its_place_is_refused_when_it_is_asked(
        core, custom_nodes, reservations, monkeypatch):  # noqa: F811
    pack(custom_nodes / '.disabled/comfyui-foo@1_0_0', 'comfyui-foo', version='1.0.0', tracking=True)
    taken = a_file_at(custom_nodes / 'comfyui-foo')
    registry_versions(monkeypatch, core)
    reload(core)

    assert ask(core, monkeypatch, 'install', GLOB['install'], LEGACY['install'][1:]) == f'Destination already exists: {taken}'
    assert reservations.view() == {}


def test_a_git_install_into_a_folder_that_exists_is_refused_when_it_is_asked_and_by_cm_cli(core, custom_nodes, reservations, monkeypatch):  # noqa: F811
    taken = a_file_at(custom_nodes / 'comfyui-foo')
    registry_versions(monkeypatch, core)
    git_clone_stand_in(monkeypatch, core)
    manager = reload(core)

    assert ask(core, monkeypatch, 'install', GLOB['install-nightly'], LEGACY['install-nightly'][1:]) == f'Install path already exists: {taken}'
    assert reservations.view() == {}
    res = asyncio.run(manager.install_by_id('comfyui-foo', 'nightly', repo_url=FOO_URL))
    assert (res.result, res.msg) == (False, f'Install path already exists: {taken}')


@pytest.mark.parametrize('kind, folder, msg', [
    ('enable', '.disabled/comfyui-foo@1_0_0', 'Specified inactive node path not exists: {path}'),
    ('disable', 'comfyui-foo', 'Specified active node not exists: comfyui-foo'),
])
def test_a_move_of_a_folder_that_is_gone_since_the_scan_is_refused_before_anything_is_reserved(core, custom_nodes, kind, folder, msg):  # noqa: F811
    path = pack(custom_nodes / folder, 'comfyui-foo', version='1.0.0', tracking=True)
    manager = reload(core)
    shutil.rmtree(path)

    outcome = manager.check_enable('comfyui-foo') if kind == 'enable' else manager.check_disable('comfyui-foo', False)

    assert (outcome.result, outcome.msg) == (False, msg.format(path=path))


def test_an_install_of_the_enabled_version_that_the_request_spells_otherwise_is_a_no_op(core, custom_nodes, reservations, monkeypatch):  # noqa: F811
    pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=True)
    registry_versions(monkeypatch, core)
    as_the_registry_spells_it = core.cnr_utils.requests.get.side_effect
    monkeypatch.setattr(core.cnr_utils.requests, 'get', Mock(side_effect=lambda url, **kwargs: as_the_registry_spells_it(
        url + '.0' if url.endswith('version=1.0') else url, **kwargs)))
    manager = reload(core)
    reservations.request('comfyui-foo', reservations.Plan('uninstall', {'id': 'comfyui-foo', 'is_unknown': False}))

    assert ask(core, monkeypatch, 'install', {**GLOB['install'], 'selected_version': '1.0'}, ('comfyui-foo@1.0', 'default', 'cache', False, None)) == 'skip'
    assert reservations.view() == {}
    res = asyncio.run(manager.install_by_id('comfyui-foo', '1.0'))
    assert (res.result, res.action, res.msg) == (True, 'skip', 'Up to date')


def test_a_version_that_is_not_resolved_is_never_taken_for_an_installed_one(core, custom_nodes):  # noqa: F811
    pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=True)
    pack(custom_nodes / '.disabled/comfyui-foo@0_9_0', 'comfyui-foo', version='0.9.0', tracking=True)
    manager = reload(core)

    assert (manager.is_enabled('comfyui-foo', 'latest'), manager.is_disabled('comfyui-foo', 'latest')) == (False, False)


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_the_legacy_enable_button_refuses_what_the_enable_would_refuse(core, custom_nodes, reservations, queue, monkeypatch):  # noqa: F811
    pack(custom_nodes / '.disabled/comfyui-foo@1_0_1', 'comfyui-foo', tracking=True)
    taken = a_file_at(custom_nodes / 'comfyui-foo')
    reload(core)

    assert legacy_enable_button(queue, reservations, {'id': 'comfyui-foo', 'version': '1.0.1', 'channel': 'default', 'mode': 'cache',
                                                      'ui_id': 'the row', 'skip_post_install': True}) == (
        400, f'Destination already exists: {taken}', [])


MIXED_URL = 'https://github.com/example/ComfyUI_Mixed'


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_an_install_by_git_url_replaces_what_the_queue_reserved_for_a_registry_nodepack_whose_id_is_not_lower_case(
        core, custom_nodes, reservations, monkeypatch, mixed_case_registry):  # noqa: F811
    pack(custom_nodes / MIXED, MIXED, version='1.0.0', tracking=True)
    reload(core)
    assert ended(core, monkeypatch, ('uninstall', ('row', MIXED, False)))['row'][0] == 'success'

    assert post(git_url_route(core), json.dumps({'url': MIXED_URL}))[0] == 200

    assert reservations.view() == {MIXED.lower(): {'kind': 'install', 'version': 'nightly'}}
    assert [action['key'] for action in reserved_file(reservations)['actions']] == [MIXED.lower()]


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_an_install_by_git_url_of_the_enabled_nightly_cancels_what_the_queue_reserved_for_it(
        core, custom_nodes, reservations, monkeypatch, mixed_case_registry):  # noqa: F811
    pack(custom_nodes / MIXED, MIXED, git_url=MIXED_URL)
    reload(core)
    assert ended(core, monkeypatch, ('disable', ('row', MIXED, False)))['row'][0] == 'success'
    assert reservations.view() == {MIXED.lower(): {'kind': 'disable', 'version': None}}

    assert post(git_url_route(core), json.dumps({'url': MIXED_URL})) == (200, {'changed': True, 'canceled': 'disable'})
    assert reservations.view() == {}
    assert post(git_url_route(core), json.dumps({'url': MIXED_URL})) == (200, {'changed': False})


@pytest.mark.parametrize('kind, folder, left', [
    ('uninstall', 'comfyui-foo', []),
    ('disable', 'comfyui-foo', ['.disabled/comfyui-foo@1_0_0']),
    ('enable', '.disabled/comfyui-foo@1_0_0', ['comfyui-foo']),
    ('update', 'comfyui-foo', ['comfyui-foo']),
    ('fix', 'comfyui-foo', ['comfyui-foo']),
])
def test_the_start_carries_out_the_action_on_a_nodepack_in_a_second_custom_nodes_folder(core, custom_nodes, reservations, monkeypatch,  # noqa: F811
                                                                                        tmp_path, kind, folder, left):
    second = tmp_path / 'more_custom_nodes'
    pack(second / folder, 'comfyui-foo', version='1.0.0', tracking=True)
    folders = [str(custom_nodes), str(second)]
    monkeypatch.setattr(sys.modules['folder_paths'], 'get_folder_paths', lambda name: folders, raising=False)
    registry_versions(monkeypatch, core)
    reload(core)

    assert reserve(core, monkeypatch, kind)[0] == 'success'
    code, said, results = apply_reserved(core, monkeypatch, folders)

    assert (code, results['comfyui-foo']['status']) == (0, 'success')
    assert ([x for x in listing(second) if x != '.disabled/.trash'], listing(custom_nodes)) == (left, [])
    if kind == 'update':
        assert 'version = "1.0.1"' in (second / 'comfyui-foo/pyproject.toml').read_text()
    if kind == 'fix':
        assert core.unified_manager.execute_install_script.called


def test_the_start_installs_into_the_first_custom_nodes_folder(core, custom_nodes, reservations, monkeypatch, tmp_path):  # noqa: F811
    second = tmp_path / 'more_custom_nodes'
    second.mkdir()
    folders = [str(custom_nodes), str(second)]
    monkeypatch.setattr(sys.modules['folder_paths'], 'get_folder_paths', lambda name: folders, raising=False)
    registry_versions(monkeypatch, core)
    reload(core)

    assert reserve(core, monkeypatch, 'install')[0] == 'success'
    assert apply_reserved(core, monkeypatch, folders)[0] == 0

    assert (listing(custom_nodes), listing(second)) == (['comfyui-foo'], [])


@pytest.mark.skipif(os.name == 'nt', reason='a POSIX file mode')
def test_the_reservation_file_and_the_results_file_are_for_their_owner_alone(reservations):  # noqa: F811
    reservations.request('ComfyUI-Other', reservations.Plan('install', {'id': 'ComfyUI-Other', 'version': 'unknown',
                                                                        'url': 'https://git.example.invalid/someone/ComfyUI-Other'}))
    reservations.write_results({'ComfyUI-Other': {'kind': 'install', 'status': 'success', 'msg': ''}})

    assert [oct(stat.S_IMODE(os.stat(path).st_mode)) for path in (reservations.file_path(), reservations.result_path())] == ['0o600', '0o600']


@pytest.mark.parametrize('config, on', [({'use_unified_resolver': 'True'}, True), ({'use_unified_resolver': 'false'}, False), ({}, False)],
                         ids=['on', 'off', 'not in config.ini'])
def test_the_start_reads_from_config_ini_whether_a_start_runs_the_resolver(monkeypatch, config, on):
    manager_util = import_reader('glob').manager_util
    for name, value in (('unified_resolver_configured', False), ('use_unified_resolver', False), ('dependency_management_enabled', True)):
        monkeypatch.setattr(manager_util, name, value)
    function = [node for node in ast.parse(PRESTARTUP.read_text(encoding='utf-8')).body if getattr(node, 'name', None) == 'read_unified_resolver_mode']
    namespace = {'default_conf': config, 'manager_util': manager_util}
    exec(compile(ast.Module(function, []), str(PRESTARTUP), 'exec'), namespace)

    namespace['read_unified_resolver_mode']()

    assert (manager_util.a_start_runs_the_unified_resolver(), manager_util.use_unified_resolver) == (on, on)


@pytest.mark.parametrize('resolver, dependency_management, runs_next', [(False, True, False), (True, True, True), (True, False, False)],
                         ids=['no resolver', 'the resolver runs next', 'dependency management off'])
def test_the_start_tells_the_apply_whether_the_resolver_runs_next(start, resolver, dependency_management, runs_next):
    (cmd, cwd, env), = start(resolver=resolver, dependency_management=dependency_management)[0]

    assert ('--resolver-runs-next' in cmd) is runs_next


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
@pytest.mark.parametrize('resolver_on, resolved, ran', [
    (False, None, ['apply-reserved', ['some-package==1.0'], ['install.py']]),
    (True, True, ['apply-reserved', 'the dependency resolver', ['install.py']]),
    (True, False, ['apply-reserved', 'the dependency resolver', ['some-package==1.0'], ['install.py']]),
    (True, None, ['apply-reserved', 'the dependency resolver', ['some-package==1.0'], ['install.py']]),
], ids=['no resolver', 'the resolver runs next', 'the resolver fails', 'uv is missing'])
def test_the_start_installs_what_the_apply_installed_after_its_resolver_and_by_pip_when_the_resolver_fails(
        core, custom_nodes, reservations, set_lists, monkeypatch, tmp_path, resolver_on, resolved, ran):  # noqa: F811
    registry_versions(monkeypatch, core)

    def archive(url, directory, name):
        with zipfile.ZipFile(Path(directory) / name, 'w') as archive:
            archive.writestr('__init__.py', 'NODE_CLASS_MAPPINGS = {}\n')
            archive.writestr('pyproject.toml', '[project]\nname = "comfyui-foo"\nversion = "1.0.1"\n')
            archive.writestr('requirements.txt', 'some-package==1.0\n')
            archive.writestr('install.py', '')

    monkeypatch.setattr(core.manager_downloader, 'download_url', archive)
    del core.unified_manager.execute_install_script
    started = []
    monkeypatch.setattr(core.manager_funcs, 'run_script', lambda cmd, cwd='.': started.append(cmd[-1:]) or 0)
    monkeypatch.setattr(core.manager_util, 'PIPFixer', lambda *args: SimpleNamespace(fix_broken=lambda: None))
    monkeypatch.setattr(core.manager_util, 'use_unified_resolver', False)
    reload(core)
    assert reserve(core, monkeypatch, 'install')[0] == 'success'

    results = run_the_start(monkeypatch, tmp_path, started, resolver_on, resolved, apply=lambda runs_next: apply_reserved(core, monkeypatch, resolver_runs_next=runs_next)[0],
                            result_path=reservations.result_path())

    assert results == {'comfyui-foo': {'kind': 'install', 'status': 'success', 'msg': ''}}
    assert started == ran
    assert (custom_nodes / 'comfyui-foo/requirements.txt').exists()


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
@pytest.mark.parametrize('resolver_on, msg', [
    (False, 'Failed to execute install script: comfyui-foo@1.0.1'),
    (True, 'install.py failed at the start; the terminal log has the reason.'),
], ids=['no resolver', 'the resolver runs next'])
def test_a_reserved_install_whose_install_script_fails_is_reported_as_failed_also_when_the_start_runs_the_script(
        core, custom_nodes, reservations, set_lists, monkeypatch, tmp_path, resolver_on, msg):  # noqa: F811
    registry_versions(monkeypatch, core)

    def archive(url, directory, name):
        with zipfile.ZipFile(Path(directory) / name, 'w') as archive:
            archive.writestr('__init__.py', 'NODE_CLASS_MAPPINGS = {}\n')
            archive.writestr('pyproject.toml', '[project]\nname = "comfyui-foo"\nversion = "1.0.1"\n')
            archive.writestr('install.py', 'raise SystemExit(1)\n')

    monkeypatch.setattr(core.manager_downloader, 'download_url', archive)
    del core.unified_manager.execute_install_script
    monkeypatch.setattr(core.manager_funcs, 'run_script', lambda cmd, cwd='.': int(cmd[-1] == 'install.py'))
    monkeypatch.setattr(core.manager_util, 'PIPFixer', lambda *args: SimpleNamespace(fix_broken=lambda: None))
    monkeypatch.setattr(core.manager_util, 'use_unified_resolver', False)
    reload(core)
    assert reserve(core, monkeypatch, 'install')[0] == 'success'

    results = run_the_start(monkeypatch, tmp_path, [], resolver_on, apply=lambda runs_next: apply_reserved(core, monkeypatch, resolver_runs_next=runs_next)[0],
                            result_path=reservations.result_path(), failing=('install.py',))

    assert results == {'comfyui-foo': {'kind': 'install', 'status': 'error', 'msg': msg}}
    assert not (tmp_path / 'startup-scripts' / 'install-scripts.txt').exists()


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
@pytest.mark.parametrize('resolver_on, ran', [
    (False, ['apply-reserved', ['some-package==1.0'], ['install.py']]),
    (True, ['apply-reserved', 'the dependency resolver', ['install.py']]),
], ids=['no resolver', 'the resolver runs next'])
def test_a_reserved_fix_runs_the_requirements_and_the_install_script_of_the_nodepack_and_keeps_its_files(
        core, custom_nodes, reservations, set_lists, monkeypatch, tmp_path, resolver_on, ran):  # noqa: F811
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=True)
    (folder / 'requirements.txt').write_text('some-package==1.0\n')
    (folder / 'install.py').write_text('')
    before = {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob('*') if path.is_file()}
    registry_versions(monkeypatch, core)
    del core.unified_manager.execute_install_script
    started = []
    monkeypatch.setattr(core.manager_funcs, 'run_script', lambda cmd, cwd='.': started.append(cmd[-1:]) or 0)
    monkeypatch.setattr(core.manager_util, 'PIPFixer', lambda *args: SimpleNamespace(fix_broken=lambda: None))
    monkeypatch.setattr(core.manager_util, 'use_unified_resolver', False)
    reload(core)
    assert reserve(core, monkeypatch, 'fix')[0] == 'success'

    results = run_the_start(monkeypatch, tmp_path, started, resolver_on, apply=lambda runs_next: apply_reserved(core, monkeypatch, resolver_runs_next=runs_next)[0],
                            result_path=reservations.result_path())

    assert results == {'comfyui-foo': {'kind': 'fix', 'status': 'success', 'msg': ''}}
    assert started == ran
    assert {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob('*') if path.is_file()} == before


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_the_apply_leaves_a_clone_by_git_url_to_the_start_when_the_resolver_runs_next(core, custom_nodes, reservations, monkeypatch, tmp_path):  # noqa: F811
    assert post(git_url_route(core), json.dumps({'url': 'https://github.com/someone/ComfyUI-Other'}))[0] == 200
    glob = importlib.import_module('comfyui_manager.glob.manager_core')
    for name in ('get_default_custom_nodes_path', 'get_config', 'get_data_by_mode'):
        monkeypatch.setattr(glob, name, getattr(core, name))
    monkeypatch.setattr(glob, 'unified_manager', glob.UnifiedManager())
    git_clone_stand_in(monkeypatch, glob)

    assert apply_reserved(core, monkeypatch, resolver_runs_next=True)[0] == 0

    assert [ast.literal_eval(line) for line in (tmp_path / 'startup-scripts/install-scripts.txt').read_text().splitlines()] == [
        [str(custom_nodes / 'ComfyUI-Other'), '#LAZY-INSTALL-SCRIPT', sys.executable, 'ComfyUI-Other']]


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_a_reserved_row_of_the_legacy_list_whose_id_is_not_lower_case_tells_its_action(core, custom_nodes, reservations, listed,  # noqa: F811
                                                                                      mixed_case_registry):
    pack(custom_nodes / MIXED, MIXED, version='1.0.0', tracking=True)
    reload(core)
    reservations.request(MIXED.lower(), reservations.Plan('uninstall', {'id': MIXED, 'is_unknown': False}))
    rows = legacy_rows(core, reservations)

    assert {key: row['reserved'] for key, row in rows.items() if 'reserved' in row} == {MIXED: {'kind': 'uninstall', 'version': None}}


def test_a_registry_install_into_a_folder_that_exists_is_refused_when_it_is_asked_and_by_cm_cli(core, custom_nodes, reservations,  # noqa: F811
                                                                                                monkeypatch):
    taken = a_file_at(custom_nodes / 'comfyui-foo')
    registry_versions(monkeypatch, core)
    manager = reload(core)

    assert ask(core, monkeypatch, 'install', GLOB['install'], LEGACY['install'][1:]) == f'Install path already exists: {taken}'
    assert reservations.view() == {}
    res = asyncio.run(manager.install_by_id('comfyui-foo', '1.0.1'))
    assert (res.result, res.msg) == (False, f'Install path already exists: {taken}')


def test_a_flagged_version_is_refused_when_either_server_is_asked(core, custom_nodes, reservations, monkeypatch):  # noqa: F811
    registry_api(monkeypatch, core, status='NodeVersionStatusFlagged')
    reload(core)

    assert ask(core, monkeypatch, 'install', GLOB['install'], LEGACY['install'][1:]) == core.manager_security.FLAGGED_NODEPACK_INSTALL_ERROR
    assert reservations.view() == {}


def test_an_update_of_a_nodepack_that_is_up_to_date_and_has_no_reservation_is_skipped(core, custom_nodes, reservations, monkeypatch):  # noqa: F811
    pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', version='1.0.1', tracking=True)
    registry_versions(monkeypatch, core)
    reload(core)

    assert ask(core, monkeypatch, 'update', {'node_name': 'comfyui-foo', 'node_ver': '1.0.1'}, ('comfyui-foo', '1.0.1')) == 'skip'
    assert reservations.view() == {}


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_an_install_by_git_url_of_a_disabled_nightly_is_reserved_as_its_enable(core, custom_nodes, reservations, monkeypatch):  # noqa: F811
    pack(custom_nodes / '.disabled/comfyui-foo@nightly', 'comfyui-foo', git_url=FOO_URL)
    reload(core)

    assert post(git_url_route(core), json.dumps({'url': FOO_URL})) == (200, {'changed': True, 'scheduled': 'enable'})
    assert reservations.view() == {'comfyui-foo': {'kind': 'enable', 'version': 'nightly'}}

    assert apply_reserved(core, monkeypatch)[2] == {'comfyui-foo': {'kind': 'enable', 'status': 'success', 'msg': ''}}
    assert listing(custom_nodes) == ['comfyui-foo']


@pytest.mark.parametrize('enabled, asked', [('nightly', '1.0.0'), ('1.0.0', 'nightly')], ids=['registry over a nightly', 'nightly over a registry version'])
def test_an_update_of_another_kind_than_the_enabled_one_is_not_available(core, custom_nodes, reservations, monkeypatch, enabled, asked):  # noqa: F811
    pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=enabled != 'nightly', git_url=FOO_URL if enabled == 'nightly' else None)
    registry_versions(monkeypatch, core)
    manager = reload(core)
    assert manager.is_enabled('comfyui-foo', 'nightly') is (enabled == 'nightly')

    res = manager.unified_update('comfyui-foo', asked)

    assert (res.result, res.msg) == (False, f'Update not available: comfyui-foo@{asked}')
    ask(core, monkeypatch, 'update', {'node_name': 'comfyui-foo', 'node_ver': asked}, ('comfyui-foo', asked))
    assert reservations.view() == {}


ZZ_URL = 'https://github.com/example/zz.pack'


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_an_install_by_git_url_has_the_key_of_the_list_row_of_its_repository(core, custom_nodes, reservations, listed, monkeypatch):  # noqa: F811
    listed('zz.pack')
    reload(core)

    assert post(git_url_route(core), json.dumps({'url': ZZ_URL}))[0] == 200

    rows = legacy_rows(core, reservations)
    assert [key for key, row in rows.items() if 'reserved' in row] == list(reservations.view()) == ['zz.pack']
    assert asyncio.run(core.check_gitclone_install(ZZ_URL))[2].found[2] == str(custom_nodes / 'zz.pack')
    assert post(routes_of(core, monkeypatch)['cancel_reserved'], json.dumps({'id': 'zz.pack'}))[0] == 200


@pytest.mark.parametrize('core', ['glob'], indirect=True)
def test_cm_cli_enables_the_disabled_nightly_that_a_git_url_of_its_registry_nodepack_names(core, custom_nodes):  # noqa: F811
    pack(custom_nodes / '.disabled/comfyui-foo@nightly', 'comfyui-foo', git_url=FOO_URL)
    reload(core)

    res = asyncio.run(core.gitclone_install(FOO_URL))

    assert (res.result, res.action, res.msg) == (True, 'enable', None)
    assert listing(custom_nodes) == ['comfyui-foo']


@pytest.mark.parametrize('installed, action, left', [
    ([], 'install-cnr', ['comfyui-foo']),
    (['comfyui-foo'], 'switch-cnr', ['comfyui-foo']),
    (['.disabled/comfyui-foo@1_0_1'], 'enable', ['comfyui-foo']),
], ids=['not installed', 'an older version enabled', 'the newest version disabled'])
def test_an_install_of_the_latest_version_installs_what_the_registry_calls_its_latest(core, custom_nodes, monkeypatch, installed, action, left):  # noqa: F811
    for folder in installed:
        pack(custom_nodes / folder, 'comfyui-foo', version='1.0.1' if folder.startswith('.disabled') else '1.0.0', tracking=True)
    registry_versions(monkeypatch, core)
    manager = reload(core)

    res = asyncio.run(manager.install_by_id('comfyui-foo', 'latest'))

    assert (res.result, res.action) == (True, action)
    assert listing(custom_nodes) == left
    assert 'version = "1.0.1"' in (custom_nodes / 'comfyui-foo/pyproject.toml').read_text()
    res = asyncio.run(reload(core).install_by_id('comfyui-foo', 'latest'))
    assert (res.result, res.action, res.msg) == (True, 'skip', 'Up to date')


def test_a_reinstall_of_the_latest_version_reinstalls_what_the_registry_calls_its_latest(core, custom_nodes, reservations, monkeypatch):  # noqa: F811
    pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=True)
    registry_versions(monkeypatch, core)
    reload(core)

    assert ask(core, monkeypatch, 'reinstall', {**GLOB['reinstall'], 'selected_version': 'latest'}, ('comfyui-foo@latest', 'default', 'cache', False, None)) == 'success'
    assert reservations.view() == {'comfyui-foo': {'kind': 'reinstall', 'version': '1.0.1'}}

    assert apply_reserved(core, monkeypatch)[0] == 0
    assert 'version = "1.0.1"' in (custom_nodes / 'comfyui-foo/pyproject.toml').read_text()


def test_a_snapshot_that_names_the_latest_version_restores_it(core, custom_nodes, monkeypatch, tmp_path):  # noqa: F811
    registry_versions(monkeypatch, core)
    monkeypatch.setattr(core.manager_util, 'restore_pip_snapshot', Mock(return_value=[]), raising=False)
    reload(core)
    snapshot = tmp_path / 'snapshot.json'
    snapshot.write_text(json.dumps({'cnr_custom_nodes': {'comfyui-foo': 'latest'}, 'git_custom_nodes': {}, 'file_custom_nodes': []}))

    asyncio.run(core.restore_snapshot(str(snapshot)))

    assert listing(custom_nodes) == ['comfyui-foo']
    assert 'version = "1.0.1"' in (custom_nodes / 'comfyui-foo/pyproject.toml').read_text()


@pytest.mark.parametrize('enabled, asked', [('1.0.0', None), ('nightly', 'nightly')], ids=['a registry version', 'a nightly'])
def test_an_update_of_a_nodepack_whose_folder_is_gone_since_the_scan_is_not_available(core, custom_nodes, monkeypatch, enabled, asked):  # noqa: F811
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=enabled != 'nightly', git_url=FOO_URL if enabled == 'nightly' else None)
    registry_versions(monkeypatch, core)
    manager = reload(core)
    shutil.rmtree(folder)

    res = manager.unified_update('comfyui-foo', asked)

    assert (res.result, res.msg) == (False, f'Update not available: comfyui-foo@{asked or "1.0.0"}')
    assert listing(custom_nodes) == []


def test_a_switch_of_a_nodepack_whose_folder_is_gone_since_the_scan_is_refused(core, custom_nodes, monkeypatch):  # noqa: F811
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', version='1.0.1', tracking=True)
    registry_versions(monkeypatch, core)
    manager = reload(core)
    shutil.rmtree(folder)

    res = asyncio.run(manager.install_by_id('comfyui-foo', '1.0.0'))

    assert (res.result, res.msg) == (False, 'Specified active node not exists: comfyui-foo')
    assert listing(custom_nodes) == []


def test_an_unknown_nodepack_named_like_a_registry_nodepack_in_other_letters_has_a_key_of_its_own(core, custom_nodes, reservations, monkeypatch):  # noqa: F811
    pack(custom_nodes / 'ComfyUI-FOO', git_url='https://github.com/someone/ComfyUI-FOO')
    reload(core)

    assert ask(core, monkeypatch, 'disable', {'node_name': 'ComfyUI-FOO', 'is_unknown': True}, ('ComfyUI-FOO', True)) == 'success'
    assert reservations.view() == {'ComfyUI-FOO': {'kind': 'disable', 'version': None}}

    ask(core, monkeypatch, 'uninstall', GLOB['uninstall'], LEGACY['uninstall'][1:])

    assert reservations.view() == {'ComfyUI-FOO': {'kind': 'disable', 'version': None}}


def test_the_key_of_a_registry_nodepack_does_not_depend_on_whether_the_registry_list_is_loaded(core, custom_nodes, reservations, monkeypatch,  # noqa: F811
                                                                                                mixed_case_registry):
    import test_invalid_installation
    pack(custom_nodes / MIXED, MIXED, version='1.0.0', tracking=True)
    every_nodepack = test_invalid_installation.REGISTRY
    monkeypatch.setattr(test_invalid_installation, 'REGISTRY', [])
    reload(core)

    assert ask(core, monkeypatch, 'disable', MIXED_GLOB['disable'], MIXED_LEGACY['disable']) == 'success'
    monkeypatch.setattr(test_invalid_installation, 'REGISTRY', every_nodepack)
    assert ask(core, monkeypatch, 'uninstall', MIXED_GLOB['uninstall'], MIXED_LEGACY['uninstall']) == 'success'

    assert reservations.view() == {MIXED.lower(): {'kind': 'uninstall', 'version': None}}


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_a_reserved_row_of_the_legacy_list_is_the_unknown_nodepack_or_the_registry_nodepack_that_was_asked(core, custom_nodes, reservations,  # noqa: F811
                                                                                                          listed, monkeypatch):  # noqa: F811
    listed('ComfyUI-FOO')
    reload(core)
    reservations.request('ComfyUI-FOO', reservations.Plan('install', {'id': 'ComfyUI-FOO', 'version': 'unknown'}))
    rows = legacy_rows(core, reservations)

    assert {key: row['reserved'] for key, row in rows.items() if 'reserved' in row} == {'ComfyUI-FOO': {'kind': 'install', 'version': 'unknown'}}


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_the_actions_carried_out_before_the_apply_died_are_reported_and_the_one_it_died_in_as_failed(core, custom_nodes, reservations, monkeypatch):  # noqa: F811
    for name in ('comfyui-a', 'comfyui-b'):
        pack(custom_nodes / name, name, tracking=True)
        reservations.request(name, reservations.Plan('disable', {'id': name, 'is_unknown': False}))
    reservations.write_results({'comfyui-c': {'kind': 'install', 'status': 'error', 'msg': 'an earlier start'}})
    Path(reservations.result_path()).write_text(Path(reservations.result_path()).read_text().replace('"20', '"19'))
    disable = core.unified_manager.unified_disable
    monkeypatch.setattr(core.unified_manager, 'unified_disable', lambda node_id, is_unknown: disable(node_id, is_unknown) if node_id == 'comfyui-a' else exit(3))

    with pytest.raises(SystemExit):
        apply_reserved(core, monkeypatch)

    report = json.loads(Path(reservations.result_path()).read_text(encoding='utf-8'))
    assert report['results'] == {'comfyui-a': {'kind': 'disable', 'status': 'success', 'msg': ''},
                                 'comfyui-b': {'kind': 'disable', 'status': 'error', 'msg': '3'}}
    assert report['applied_at'].startswith('20')
    assert listing(custom_nodes) == ['comfyui-b', '.disabled/comfyui-a@1_0_1']


@pytest.mark.parametrize('core', ['glob'], indirect=True)
def test_an_enable_whose_reservation_cannot_be_written_fails_alone_and_the_queue_goes_on(core, custom_nodes, reservations, monkeypatch):  # noqa: F811
    pack(custom_nodes / '.disabled/comfyui-foo@1_0_1', 'comfyui-foo', tracking=True)
    pack(custom_nodes / 'comfyui-baz', 'comfyui-baz', version='2.0.0', tracking=True)
    reload(core)
    request = reservations.request
    monkeypatch.setattr(reservations, 'request', lambda key, outcome, keep_scheduled=False: (_ for _ in ()).throw(PermissionError(13, 'Permission denied'))
                        if key == 'comfyui-foo' else request(key, outcome))

    done = run_glob_worker(monkeypatch, core, glob_task(monkeypatch, 'enable', GLOB['enable']),
                           glob_task(monkeypatch, 'disable', {'node_name': 'comfyui-baz', 'is_unknown': False}))

    assert done == [('enable', "Failed to enable: 'comfyui-foo'", 'error'), ('disable', 'success', 'success')]
    assert reservations.view() == {'comfyui-baz': {'kind': 'disable', 'version': None}}


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_the_apply_leaves_nothing_to_the_start_for_actions_that_run_no_script(core, custom_nodes, reservations, monkeypatch, tmp_path):  # noqa: F811
    for folder in ('comfyui-a', 'comfyui-b', '.disabled/comfyui-c@1_0_1'):
        pack(custom_nodes / folder, folder.split('/')[-1].split('@')[0], tracking=True)
    del core.unified_manager.execute_install_script
    reload(core)
    reservations.request('comfyui-a', reservations.Plan('uninstall', {'id': 'comfyui-a', 'is_unknown': False}))
    reservations.request('comfyui-b', reservations.Plan('disable', {'id': 'comfyui-b', 'is_unknown': False}))
    reservations.request('comfyui-c', reservations.Plan('enable', {'id': 'comfyui-c', 'version': '1.0.1'}))

    code, said, results = apply_reserved(core, monkeypatch, resolver_runs_next=True)

    assert (code, [result['status'] for result in results.values()]) == (0, ['success', 'success', 'success'])
    assert not (tmp_path / 'startup-scripts/install-scripts.txt').exists()


BAR_RESERVED = {'kind': 'disable', 'version': None}
BAR_TASKS = {
    'enable': ({'cnr_id': 'ComfyUI-Bar'}, ('ComfyUI-Bar',), {}),
    'install': ({'id': 'ComfyUI-Bar', 'version': 'unknown', 'selected_version': 'unknown', 'mode': 'cache', 'channel': 'default'},
                ('ComfyUI-Bar@unknown', 'default', 'cache', False, None), {}),
    'update': ({'node_name': 'ComfyUI-Bar', 'node_ver': 'unknown'}, ('ComfyUI-Bar', 'unknown'), {'ComfyUI-Bar': {'kind': 'update', 'version': None}}),
    'fix': ({'node_name': 'ComfyUI-Bar', 'node_ver': 'unknown'}, ('ComfyUI-Bar', 'unknown'), {'ComfyUI-Bar': {'kind': 'fix', 'version': None}}),
    'uninstall': ({'node_name': 'ComfyUI-Bar', 'is_unknown': True}, ('ComfyUI-Bar', True), {'ComfyUI-Bar': {'kind': 'uninstall', 'version': None}}),
    'update without a version': ({'node_name': 'ComfyUI-Bar', 'node_ver': None}, ('ComfyUI-Bar', None), {'ComfyUI-Bar': {'kind': 'update', 'version': None}}),
}


@pytest.mark.parametrize('kind', list(BAR_TASKS))
def test_a_task_on_an_unknown_nodepack_whose_name_has_capitals_meets_its_reserved_action(core, custom_nodes, reservations, monkeypatch, kind):  # noqa: F811
    pack(custom_nodes / 'ComfyUI-Bar', git_url=BAR_URL)
    reload(core)
    assert ask(core, monkeypatch, 'disable', {'node_name': 'ComfyUI-Bar', 'is_unknown': True}, ('ComfyUI-Bar', True)) == 'success'
    assert reservations.view() == {'ComfyUI-Bar': BAR_RESERVED}
    glob_params, legacy_item, left = BAR_TASKS[kind]

    assert ask(core, monkeypatch, kind.split()[0], glob_params, legacy_item) == ('success' if left else 'skip')

    assert reservations.view() == left


def test_update_all_leaves_a_registry_nodepack_whose_id_is_not_lower_case_and_has_a_reserved_action(core, custom_nodes, reservations,  # noqa: F811
                                                                                                    monkeypatch, mixed_case_registry):
    pack(custom_nodes / MIXED, MIXED, version='1.0.0', tracking=True)
    reload(core)
    reservations.request(MIXED.lower(), reservations.Plan('uninstall', {'id': MIXED, 'is_unknown': False}))

    assert update_all(monkeypatch, core) == []


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_a_legacy_task_on_an_unknown_or_a_mixed_case_nodepack_asks_for_a_restart(core, custom_nodes, reservations, monkeypatch,  # noqa: F811
                                                                                mixed_case_registry):
    pack(custom_nodes / 'ComfyUI-Qux', git_url='https://github.com/example/ComfyUI-Qux')
    pack(custom_nodes / MIXED, MIXED, version='1.0.0', tracking=True)
    reload(core)

    events = reports(core, monkeypatch, ('install', ('bar-install', 'ComfyUI-Bar@unknown', 'default', 'cache', False, None)),
                     ('uninstall', ('qux-uninstall', 'ComfyUI-Qux', True)),
                     ('reinstall', ('mixed-reinstall', f'{MIXED}@1.0.0', 'default', 'cache', False, None)),
                     ('disable', ('mixed-disable', MIXED, False)))

    assert {event['target']: event['restart_required'] for event in events if event['status'] == 'in_progress'} == {
        'bar-install': True, 'qux-uninstall': True, 'mixed-reinstall': True, 'mixed-disable': True}
    assert list(reservations.view()) == ['ComfyUI-Bar', 'ComfyUI-Qux', MIXED.lower()]


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_the_apply_leaves_a_clone_by_git_url_of_a_registry_repository_to_the_start_when_the_resolver_runs_next(
        core, custom_nodes, reservations, monkeypatch, tmp_path):  # noqa: F811
    registry_versions(monkeypatch, core)
    reservations.request('comfyui-foo', reservations.Plan('install', {'id': 'comfyui-foo', 'version': 'nightly', 'url': FOO_URL}))
    glob = importlib.import_module('comfyui_manager.glob.manager_core')
    for name in ('get_default_custom_nodes_path', 'get_config', 'get_data_by_mode'):
        monkeypatch.setattr(glob, name, getattr(core, name))
    monkeypatch.setattr(glob, 'unified_manager', glob.UnifiedManager())
    git_clone_stand_in(monkeypatch, glob)
    monkeypatch.setattr(glob.manager_funcs, 'run_script', Mock(return_value=0))

    assert apply_reserved(core, monkeypatch, resolver_runs_next=True)[0] == 0

    assert listing(custom_nodes) == ['comfyui-foo']
    assert [ast.literal_eval(line) for line in (tmp_path / 'startup-scripts/install-scripts.txt').read_text().splitlines()] == [
        [str(custom_nodes / 'comfyui-foo'), '#LAZY-INSTALL-SCRIPT', sys.executable, 'comfyui-foo']]
    assert not glob.manager_funcs.run_script.called


@pytest.mark.parametrize('kind', ['install', 'reinstall', 'enable', 'update', 'fix', 'uninstall', 'disable', 'update-comfyui', 'switch-comfyui'])
def test_a_reservation_file_whose_entry_lacks_what_the_start_reads_never_fails_a_route(core, custom_nodes, reservations, monkeypatch, caplog,  # noqa: F811
                                                                                      kind):
    Path(reservations.file_path()).write_text(json.dumps({'version': 1, 'actions': [{'key': 'comfyui-foo', 'kind': kind, 'params': {'id': 'comfyui-foo'}}]}),
                                              encoding='utf-8')

    assert asyncio.run(routes_of(core, monkeypatch)['get_reserved'](None)).status == 200
    assert post(routes_of(core, monkeypatch, False)['cancel_reserved'], '{"id": "comfyui-foo"}')[0] in (200, 403)


def echoed_by_the_start(tmp_path, monkeypatch, script, stdout, stderr):
    manager_util = import_reader('glob').manager_util
    monkeypatch.setattr(manager_util, 'unified_resolver_configured', False)
    index, body = prestartup_block('os.path.exists(reserved_actions_path)')
    nodes = [node for node in ast.parse(PRESTARTUP.read_text(encoding='utf-8')).body
             if isinstance(node, ast.FunctionDef) and node.name in ('run_scheduled_cm_cli', 'process_wrap')]
    apply = tmp_path / 'apply'
    apply.write_bytes(b'#!/bin/sh\n' + f'echo "{{}}" > "{tmp_path / "reserved-actions-result.json"}"\n'.encode() + script)
    apply.chmod(0o755)
    scheduled = tmp_path / 'reserved-actions.json'
    scheduled.write_text('{"version": 1, "actions": []}')
    cli_args = types.ModuleType('comfy.cli_args')
    cli_args.args = SimpleNamespace(listen='127.0.0.1')
    monkeypatch.setitem(sys.modules, 'comfy', types.ModuleType('comfy'))
    monkeypatch.setitem(sys.modules, 'comfy.cli_args', cli_args)
    namespace = {'os': os, 'sys': SimpleNamespace(executable=str(apply), stderr=stderr, stdout=stdout), 'subprocess': subprocess,
                 'threading': threading, 'locale': __import__('locale'),
                 'print': lambda *args, file=None, **kwargs: (file or stdout).write(' '.join(map(str, args)) + kwargs.get('end', '\n')),
                 'reserved_actions_path': str(scheduled), 'reserved_actions_result_path': str(tmp_path / 'reserved-actions-result.json'),
                 'comfy_path': str(tmp_path), 'custom_nodes_base_path': str(tmp_path), 'manager_files_path': str(tmp_path),
                 'folder_paths': SimpleNamespace(__file__=str(tmp_path / 'folder_paths.py'), get_folder_paths=lambda name: [str(tmp_path)]),
                 'default_conf': {}, 'script_executed': False, 'manager_security': SimpleNamespace(is_loopback_listener=lambda listen: True),
                 'manager_util': manager_util}
    exec(compile(ast.Module(nodes + [body[index]], []), str(PRESTARTUP), 'exec'), namespace)


@pytest.mark.skipif(os.name == 'nt', reason='the stand-in of the apply is a shell script')
def test_the_start_echoes_what_the_apply_writes_to_either_stream_as_it_does_for_a_snapshot_restore(tmp_path, monkeypatch):
    out, err = io.StringIO(), io.StringIO()

    echoed_by_the_start(tmp_path, monkeypatch, b'echo "1/1 [ FAILED ] comfyui-foo"\necho "Traceback: the reason" 1>&2\nexit 1\n', out, err)

    assert '1/1 [ FAILED ] comfyui-foo' in out.getvalue()
    assert '[!] Traceback: the reason' in err.getvalue()
    assert 'A reserved action failed.' in out.getvalue() + err.getvalue()


@pytest.mark.skipif(os.name == 'nt', reason='the stand-in of the apply is a shell script')
def test_the_start_echoes_every_line_of_the_apply_also_after_a_byte_that_the_console_cannot_show(tmp_path, monkeypatch):
    # a console in a code page such as cp1252, written with strict errors, as ComfyUI's log wrapper writes it
    out = io.TextIOWrapper(io.BytesIO(), encoding='cp1252', errors='strict', write_through=True)
    err = io.TextIOWrapper(io.BytesIO(), encoding='cp1252', errors='strict', write_through=True)

    echoed_by_the_start(tmp_path, monkeypatch, b'printf "a name \\201 out\\n"\necho "after it"\nprintf "a name \\201 err\\n" 1>&2\necho "the reason" 1>&2\nexit 1\n',
                        out, err)

    out.seek(0)
    err.seek(0)
    said, complained = out.read(), err.read()
    assert 'after it' in said
    assert '[!] the reason' in complained
    assert 'A reserved action failed.' in said



@pytest.mark.parametrize('core', ['glob'], indirect=True)
def test_cm_cli_install_by_git_url_without_the_resolver_runs_the_requirements_and_the_install_script_of_the_clone(core, custom_nodes,  # noqa: F811
                                                                                                                 monkeypatch):
    def clone(url, path, **kwargs):
        pack(Path(path), git_url=url)
        Path(path, 'requirements.txt').write_text('zz-clone-requirement==1.0\n')
        Path(path, 'install.py').write_text('')
        return SimpleNamespace(clear_cache=lambda: None, close=lambda: None)
    monkeypatch.setattr(core, 'clone_repo', clone)
    ran = []
    monkeypatch.setattr(core.manager_funcs, 'run_script', lambda cmd, cwd='.', env=None: ran.append(cmd[-1]) or 0)
    monkeypatch.setattr(core.manager_util, 'use_unified_resolver', False)
    monkeypatch.setattr(core.manager_util, 'PIPFixer', lambda *args: SimpleNamespace(fix_broken=lambda: None))
    monkeypatch.setattr(core.cm_global, 'pip_overrides', {}, raising=False)
    monkeypatch.setattr(core.cm_global, 'pip_blacklist', set(), raising=False)
    monkeypatch.setattr(core.cm_global, 'pip_downgrade_blacklist', [], raising=False)

    res = asyncio.run(core.gitclone_install('https://github.com/someone/ComfyUI-Other'))

    assert res.result is True
    assert ran == ['zz-clone-requirement==1.0', 'install.py']
