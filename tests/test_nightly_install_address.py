import ast
import asyncio
import importlib
import json
import logging
import os
import threading
import traceback
from collections import deque
from types import SimpleNamespace

import pytest
from aiohttp import web

import test_invalid_installation
from legacy_html_testutil import PACKAGE
from _install_flags_testutil import _import_real
from test_invalid_installation import (BAR_URL, FOO_URL, NODE_LIST, REGISTRY, apply_reserved, core, custom_nodes,  # noqa: F401 -- fixtures
                                      git_clone_stand_in, pack, registry_api, reload)

NO_REPOSITORY = {'id': 'zz-norepo', 'name': 'ZZ Norepo', 'repository': '', 'publisher': {'name': 'example'}, 'description': '',
                 'latest_version': {'version': '1.0.0'}}
ZZ_TAKEN_OF_THE_REGISTRY = 'https://github.com/zz-owner/zz-taken'
ZZ_TAKEN_OF_ANOTHER_OWNER = 'https://github.com/zz-other/zz-taken'
ZZ_NOREPO_TAKEN_OF_ANOTHER_OWNER = 'https://github.com/zz-other/zz-norepo-taken'
ZZ_BOTH = 'https://github.com/zz-owner/zz-both'
ZZ_TAKEN_FORK = 'https://github.com/zz-fork/zz-taken'


def registered(node_id, repository):
    return {'id': node_id, 'name': node_id, 'repository': repository, 'publisher': {'name': 'example'}, 'description': '',
            'latest_version': {'version': '1.0.0'}}


def listed(url):
    return {'author': 'example', 'title': url.split('/')[-1], 'reference': url, 'files': [url], 'install_type': 'git-clone',
            'description': ''}


@pytest.fixture
def lists(core, custom_nodes, monkeypatch):  # noqa: F811
    monkeypatch.setattr(test_invalid_installation, 'REGISTRY', REGISTRY + [
        NO_REPOSITORY, registered('zz-taken', ZZ_TAKEN_OF_THE_REGISTRY), registered('zz-norepo-taken', ''), registered('zz-both', ZZ_BOTH)])
    node_list = NODE_LIST + [listed(ZZ_TAKEN_OF_ANOTHER_OWNER), listed(ZZ_NOREPO_TAKEN_OF_ANOTHER_OWNER), listed(ZZ_BOTH)]

    async def get_data_by_mode(mode, filename, channel_url=None):
        return {'custom_nodes': [listed(ZZ_TAKEN_FORK)] if channel_url == core.get_channel_dict()['forked'] else [dict(item) for item in node_list]}

    monkeypatch.setattr(core, 'get_data_by_mode', get_data_by_mode)


@pytest.fixture(params=[False, True], ids=['before the list of the page', 'after the list of the page'])
def manager(request, core, lists):  # noqa: F811
    manager = reload(core)
    if request.param:
        asyncio.run(core.get_unified_total_nodes(core.DEFAULT_CHANNEL, 'cache'))
    return manager


def git_install_url(manager, node_id, version_spec='nightly', channel='default', mode='cache'):
    find = getattr(manager, 'get_git_install_url', None) or manager._get_git_install_url
    return asyncio.run(find(node_id, version_spec, channel, mode))


@pytest.mark.parametrize('node_id, address', [
    ('comfyui-foo', FOO_URL), ('comfyui-baz', 'https://github.com/example/comfyui-baz'), ('ComfyUI-Bar', BAR_URL),
    ('zz-taken', ZZ_TAKEN_OF_THE_REGISTRY), ('ZZ-Taken', ZZ_TAKEN_OF_THE_REGISTRY), ('zz-both', ZZ_BOTH),
], ids=['of the channel', 'of the registry alone', 'of the channel alone',
        'of the registry, whose name a channel entry of another repository has', 'of the registry, in other letter case',
        'of the registry and the channel by the same repository'])
def test_nightly_of_a_nodepack_with_a_repository_is_cloned_from_it(manager, node_id, address):
    assert git_install_url(manager, node_id) == address


@pytest.mark.parametrize('node_id', ['zz-norepo', 'zz-nowhere', 'zz-norepo-taken'],
                         ids=['no repository', 'not listed', 'no repository, and a channel entry of another repository has its name'])
def test_nightly_of_a_nodepack_without_a_repository_is_not_found(manager, node_id):
    with pytest.raises(LookupError, match=f"Node '{node_id}@nightly' not found in \\[default, cache\\]"):
        git_install_url(manager, node_id)


def test_nightly_install_of_a_nodepack_without_a_repository_fails_and_clones_nothing(manager, custom_nodes):  # noqa: F811
    result = asyncio.run(manager.install_by_id('zz-norepo', 'nightly', 'default', 'cache'))

    assert (result.result, result.msg) == (False, "Node 'zz-norepo@nightly' not found in [default, cache]")
    assert list(custom_nodes.iterdir()) == []


def test_nightly_install_of_a_registry_id_clones_the_registry_repository_and_not_a_channel_entry_of_its_name(
        manager, core, custom_nodes, monkeypatch):  # noqa: F811
    git_clone_stand_in(monkeypatch, core)

    result = asyncio.run(manager.install_by_id('zz-taken', 'nightly', 'default', 'cache'))

    assert result.result is True, result.msg
    assert (custom_nodes / 'zz-taken/.git/config').read_text() == f'[remote "origin"]\n\turl = {ZZ_TAKEN_OF_THE_REGISTRY}\n'


@pytest.mark.parametrize('channel, mode', [(None, None)] + [(url, 'cache') for url in ('https://raw.githubusercontent.com/Comfy-Org/ComfyUI-Manager/main', 'https://raw.githubusercontent.com/ltdrdata/ComfyUI-Manager/main')],
                         ids=['no channel', 'the URL of the default channel', 'its other URL'])
def test_nightly_with_no_channel_or_a_url_of_the_default_channel_is_that_of_the_default_channel(core, lists, channel, mode):  # noqa: F811
    assert git_install_url(reload(core), 'zz-taken', channel=channel, mode=mode) == ZZ_TAKEN_OF_THE_REGISTRY


def test_unknown_of_a_name_that_a_registry_id_has_is_still_the_channel_entry(core, lists):  # noqa: F811
    manager = reload(core)

    assert git_install_url(manager, 'zz-taken', 'unknown') == ZZ_TAKEN_OF_ANOTHER_OWNER


@pytest.mark.parametrize('list_first', [False, True], ids=['before the list of the page', 'after the list of the page'])
@pytest.mark.parametrize('node_id, address', [('zz-taken', ZZ_TAKEN_FORK), ('comfyui-baz', 'https://github.com/example/comfyui-baz')],
                         ids=['its entry of the name', 'not listed there: of the registry'])
def test_nightly_on_another_channel_comes_from_its_entry_of_the_name_and_else_from_the_registry(core, lists, list_first,  # noqa: F811
                                                                                               node_id, address):
    manager = reload(core)
    if list_first:
        asyncio.run(core.get_unified_total_nodes('forked', 'cache'))

    assert git_install_url(manager, node_id, channel='forked') == address
    with pytest.raises(LookupError, match="Node 'zz-norepo@nightly' not found in \\[forked, cache\\]"):
        git_install_url(manager, 'zz-norepo', channel='forked')


SERVER = PACKAGE / 'legacy/manager_server.py'
QUEUE = {'TaskBatch', 'finalize_temp_queue_batch', 'get_risky_level', 'replaces_cnr_with_nightly', 'Refusal',
         '_dedicated_install_allowed', '_queue_node_install', 'asks_for_an_enable', '_install_target', 'is_install_allowed', 'task_worker', 'reservation_key'}
ZZ_MOVED_WHEN_CHECKED = 'https://github.com/zz-owner/zz-moved'
ZZ_MOVED_NAMED_LATER = 'https://github.com/zz-other/zz-moved'
LEGACY = pytest.mark.parametrize('core', ['legacy'], indirect=True)


@pytest.fixture
def registry(core, custom_nodes, monkeypatch):  # noqa: F811
    """The registry list of the fixtures, plus a nodepack whose repository the test can have the registry rename."""
    entries = REGISTRY + [registered('zz-moved', ZZ_MOVED_WHEN_CHECKED)]
    monkeypatch.setattr(test_invalid_installation, 'REGISTRY', entries)
    core.get_config()['allow_git_url_install'] = True
    return entries


@pytest.fixture
def queue(core, registry):  # noqa: F811
    update_check_done = threading.Event()
    update_check_done.set()
    events = []
    namespace = {
        'core': core, 'os': os, 'logging': logging, 'traceback': traceback, 'json': json, 'web': web,
        'args': SimpleNamespace(listen='127.0.0.1'), 'is_allowed_security_level': lambda level: True,
        'manager_security': importlib.import_module('comfyui_manager.common.manager_security'),
        'manager_util': SimpleNamespace(clear_pip_cache=lambda: None),
        'temp_queue_batch': [], 'task_batch_queue': deque(), 'tasks_in_progress': set(),
        'task_worker_lock': threading.Lock(), 'update_check_done': update_check_done, 'events': events,
        'PromptServer': SimpleNamespace(instance=SimpleNamespace(send_sync=lambda name, data: events.append(data))),
        'SECURITY_MESSAGE_MIDDLE': '', 'SECURITY_MESSAGE_MIDDLE_P': '', 'SECURITY_MESSAGE_GENERAL': '',
        'SECURITY_MESSAGE_FLAG_GIT_URL': '', 'reserved_actions': _import_real('comfyui_manager.common.reserved_actions'),
    }
    found = [node for node in ast.parse(SERVER.read_text(encoding='utf-8')).body if getattr(node, 'name', None) in QUEUE]
    assert {node.name for node in found} == QUEUE
    for node in found:
        node.decorator_list = []
    exec(compile(ast.Module(found, []), str(SERVER), 'exec'), namespace)
    return namespace


def press_install(queue, body, operation='install'):
    response = asyncio.run(queue['_queue_node_install'](body, operation))
    return response.status, [[kind, list(item)] for kind, item in queue['temp_queue_batch']]


def run_the_queue(queue, core):  # noqa: F811
    queue['finalize_temp_queue_batch']()
    asyncio.run(queue['task_worker']())
    code, said, results = apply_reserved(core)
    assert code == 0, results
    return {row: result for event in queue['events'] if event['status'] == 'batch-done'
            for row, result in event['nodepack_result'].items()}


def origin_of(custom_nodes, name):  # noqa: F811
    remote = custom_nodes / name / '.git/config'
    return remote.read_text().strip().rsplit(' = ', 1)[-1] if remote.is_file() else None


def a_request(**body):
    return {'channel': 'default', 'mode': 'cache', 'ui_id': 'the row', 'pip': [], **body}


@LEGACY
@pytest.mark.parametrize('operation, skip_post_install', [('install', None), ('reinstall', False)])
def test_the_nightly_a_request_queued_is_cloned_from_the_address_the_request_was_checked_with(
        core, custom_nodes, registry, queue, monkeypatch, operation, skip_post_install):  # noqa: F811
    git_clone_stand_in(monkeypatch, core)
    reload(core)
    status, queued = press_install(queue, a_request(id='zz-moved', version='1.0.0', selected_version='nightly'), operation)
    registry[-1] = registered('zz-moved', ZZ_MOVED_NAMED_LATER)

    results = run_the_queue(queue, core)

    assert origin_of(custom_nodes, 'zz-moved') == ZZ_MOVED_WHEN_CHECKED
    assert (status, results) == (200, {'the row': 'success'})
    assert queued == [[operation, ['the row', 'zz-moved@nightly', 'default', 'cache', skip_post_install,
                                   ZZ_MOVED_WHEN_CHECKED]]]


@LEGACY
def test_an_unknown_install_carries_no_address_and_the_queue_finds_the_one_of_its_entry(core, custom_nodes, queue,  # noqa: F811
                                                                                       monkeypatch):
    git_clone_stand_in(monkeypatch, core)
    status, queued = press_install(queue, a_request(id=None, version='unknown', selected_version='unknown', files=[BAR_URL]))

    results = run_the_queue(queue, core)

    assert origin_of(custom_nodes, 'ComfyUI-Bar') == BAR_URL
    assert (status, results) == (200, {'the row': 'success'})
    assert queued == [['install', ['the row', 'ComfyUI-Bar@unknown', 'default', 'cache', None, None]]]


@LEGACY
def test_a_registry_version_install_carries_no_address_and_is_installed_from_the_registry(core, custom_nodes, queue,  # noqa: F811
                                                                                         monkeypatch):
    registry_api(monkeypatch, core)
    status, queued = press_install(queue, a_request(id='comfyui-foo', version='1.0.1', selected_version='1.0.1'))

    results = run_the_queue(queue, core)

    assert [path.name for path in custom_nodes.iterdir()] == ['comfyui-foo']
    assert (custom_nodes / 'comfyui-foo/.tracking').is_file()
    assert (status, results) == (200, {'the row': 'success'})
    assert queued == [['install', ['the row', 'comfyui-foo@1.0.1', 'default', 'cache', None, None]]]


@LEGACY
def test_an_enable_carries_no_address_and_the_queue_enables_the_disabled_version(core, custom_nodes, queue):  # noqa: F811
    pack(custom_nodes / '.disabled/comfyui-foo@1_0_1', 'comfyui-foo', tracking=True)
    reload(core)
    status, queued = press_install(queue, a_request(id='comfyui-foo', version='1.0.1', selected_version='1.0.1',
                                                   skip_post_install=True))

    results = run_the_queue(queue, core)

    assert (custom_nodes / 'comfyui-foo/.tracking').is_file()
    assert not (custom_nodes / '.disabled/comfyui-foo@1_0_1').exists()
    assert (status, results) == (200, {'the row': 'success'})
    assert queued == [['enable', ['the row', 'comfyui-foo']]]
