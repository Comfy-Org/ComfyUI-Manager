import asyncio
import json
import logging
import os
import sys
import traceback
from types import SimpleNamespace

import pytest
from aiohttp import web

from legacy_html_testutil import PACKAGE, load_functions
from test_default_channel import COMFY_ORG, answer, configure, handlers, idle, route, user, write  # noqa: F401

SHARED_URL = 'https://github.com/example/ComfyUI-Shared'
SERVERS = ['glob', 'legacy']
NETWORKS = [((), 'public'), (('network_mode = offline',), 'offline')]
UNLISTED = 'The channel is not allowed. A channel has to be in `channels.list`.'


@pytest.fixture
def share(user):  # noqa: F811
    folder = user.path / 'share'
    folder.mkdir()
    (folder / 'custom-node-list.json').write_text(json.dumps({'custom_nodes': [
        {'author': 'example', 'title': 'ComfyUI-Shared', 'reference': SHARED_URL, 'files': [SHARED_URL],
         'install_type': 'git-clone', 'description': ''}]}))
    read, cloned = [], []
    read_data = user.util.get_data

    async def recording(uri, silent=False):
        read.append(uri)
        return await read_data(uri, silent)

    user.monkeypatch.setattr(user.util, 'get_data', recording)
    custom_nodes = user.path / 'comfyui' / 'custom_nodes'
    custom_nodes.mkdir(parents=True)
    user.monkeypatch.setattr(sys.modules['folder_paths'], 'get_folder_paths', lambda name: [str(custom_nodes)], raising=False)

    def start(server):
        write(user, f'{server} start')
        core = user.cores[server]
        manager = core.UnifiedManager()

        def repo_install(url, to_path, **kwargs):
            cloned.append(url)
            return core.ManagedResult('install')

        user.monkeypatch.setattr(manager, 'repo_install', repo_install)
        user.monkeypatch.setattr(core, 'unified_manager', manager)
        read.clear()
        return core

    return SimpleNamespace(folder=str(folder), start=start, read=read, cloned=cloned)


def install(core, channel):
    result = asyncio.run(core.unified_manager.install_by_id('ComfyUI-Shared', 'unknown', channel, 'cache'))
    return result.result, result.msg


@pytest.mark.parametrize('server', SERVERS)
def test_a_folder_that_channels_list_names_is_a_channel_of_a_private_network(user, share, server):  # noqa: F811
    configure(user, share.folder, COMFY_ORG, 'network_mode = private', 'default_cache_as_channel_url = True')
    with open(user.path / 'channels.list', 'a') as f:
        f.write(f'private::{share.folder}\n')
    core = share.start(server)

    assert list(asyncio.run(core.unified_manager.get_custom_nodes(core.get_config()['channel_url'], 'cache'))) == ['ComfyUI-Shared']
    assert answer(handlers(user, server, {'channel_url_list'})['channel_url_list'])['selected'] == 'private'
    assert install(core, 'private') == (True, None)
    assert share.cloned == [SHARED_URL]


@pytest.mark.parametrize('unc', [False, True], ids=['folder', 'UNC'])
@pytest.mark.parametrize('server', SERVERS)
def test_a_request_cannot_name_a_folder_that_channels_list_does_not_have(user, share, server, unc):  # noqa: F811
    configure(user, None, COMFY_ORG, 'network_mode = private')
    core = share.start(server)
    channel = '\\\\attacker\\share' if unc else share.folder

    assert install(core, channel) == (False, UNLISTED)
    assert (share.cloned, share.read) == ([], [])


def needs(mode):
    return ("The channel 'private' is a folder, and a folder is allowed as a channel only with `network_mode = private`. "
            f'The current network_mode is `{mode}`.')


def register(user, share, *lines):  # noqa: F811
    configure(user, share.folder, COMFY_ORG, *lines)
    with open(user.path / 'channels.list', 'a') as f:
        f.write(f'private::{share.folder}\n')


@pytest.mark.parametrize('lines', [('network_mode = private',), ()], ids=['private', 'public'])
@pytest.mark.parametrize('server', SERVERS)
def test_a_folder_that_only_config_ini_names_is_refused(user, share, server, lines):  # noqa: F811
    configure(user, share.folder, COMFY_ORG, *lines)
    core = share.start(server)

    with pytest.raises(core.InvalidChannel) as refused:
        asyncio.run(core.unified_manager.get_custom_nodes(core.get_config()['channel_url'], 'cache'))
    assert refused.value.reason == UNLISTED
    assert share.read == []


@pytest.mark.parametrize('lines,mode', NETWORKS, ids=['public', 'offline'])
@pytest.mark.parametrize('server', SERVERS)
def test_a_folder_on_another_network_is_refused_with_the_setting_it_needs(user, share, server, lines, mode):  # noqa: F811
    register(user, share, *lines)
    core = share.start(server)

    with pytest.raises(core.InvalidChannel) as refused:
        asyncio.run(core.unified_manager.get_custom_nodes(core.get_config()['channel_url'], 'cache'))
    assert refused.value.reason == needs(mode)
    assert install(core, 'private') == (False, needs(mode))
    assert (share.cloned, share.read) == ([], [])


def test_the_legacy_list_answers_why_a_folder_is_refused(user, share):  # noqa: F811
    register(user, share)
    core = share.start('legacy')
    handler = load_functions(PACKAGE / 'legacy/manager_server.py', {'fetch_customnode_list'}, {
        'core': core, 'web': web, 'logging': logging, 'routes': SimpleNamespace(get=route, post=route)})['fetch_customnode_list']

    response = asyncio.run(handler(SimpleNamespace(rel_url=SimpleNamespace(query={'mode': 'cache'}))))

    assert (response.status, response.text) == (403, needs('public'))


@pytest.mark.parametrize('server', SERVERS)
def test_the_start_warns_of_a_folder_on_a_public_network_and_completes(user, share, server, caplog):  # noqa: F811
    register(user, share)
    core = share.start(server)
    user.monkeypatch.setattr(core.unified_manager, 'reload', idle)
    user.monkeypatch.setattr(core, 'check_invalid_nodes', lambda: None)
    start = load_functions(PACKAGE / server / 'manager_server.py', {'default_cache_update'}, {
        'os': os, 'logging': logging, 'traceback': traceback, 'asyncio': asyncio, 'manager_util': user.util, 'core': core,
        'ManagerDatabaseSource': SimpleNamespace(remote=SimpleNamespace(value='remote'))})['default_cache_update']

    with caplog.at_level(logging.WARNING):
        asyncio.run(start())

    assert [record.getMessage() for record in caplog.records if 'network_mode' in record.getMessage()] == [
        f'[ComfyUI-Manager] {needs("public")}']
    assert [uri for uri in share.read if uri.startswith(share.folder)] == []
