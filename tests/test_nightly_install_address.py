import pytest

import test_invalid_installation
from test_flagged_nodepack_policy import run
from test_install_flags_config import _run_child

LISTED = 'https://github.com/owner/zz-listed'
OF_THE_REGISTRY = 'https://git.example.invalid/grp/zz-reg'
ZZ_TAKEN_OF_THE_REGISTRY = 'https://github.com/zz-owner/zz-taken'
ZZ_TAKEN_OF_ANOTHER_OWNER = 'https://github.com/zz-other/zz-taken'
ZZ_NOREPO_TAKEN_OF_ANOTHER_OWNER = 'https://github.com/zz-other/zz-norepo-taken'
ZZ_BOTH = 'https://github.com/zz-owner/zz-both'
ZZ_TAKEN_FORK = 'https://github.com/zz-fork/zz-taken'
ALL = ('zz-listed', 'zz-reg', 'zz-norepo', 'zz-nowhere')


def nightly_addresses(list_first, packs=ALL, version_spec='nightly', channel_name='default', mode='cache'):
    return run('''
manager.reload = AsyncMock()
core.flag_invalid_installation = lambda *a, **k: None

async def channel(mode, filename, channel_url=None):
    urls = (%(fork)r,) if channel_url == core.get_channel_dict()['forked'] else (%(listed)r, %(taken)r, %(norepo_taken)r, %(both)r)
    return {'custom_nodes': [{'id': url.split('/')[-1], 'title': url.split('/')[-1], 'author': 'a', 'install_type': 'git-clone', 'description': '',
                              'reference': url, 'files': [url]} for url in urls]}

core.get_data_by_mode = channel
core.refresh_channel_dict()
for pack, repository in (('zz-norepo', ''), ('zz-reg', %(of_the_registry)r), ('zz-taken', %(of_zz_taken)r), ('zz-norepo-taken', ''), ('zz-both', %(both)r)):
    manager.cnr_map[pack] = {'id': pack, 'name': pack, 'repository': repository, 'publisher': {'name': 'p'}, 'description': '', 'latest_version': {'version': '1.0.0'}}
    if repository:
        manager.repo_cnr_map[core.git_utils.normalize_url(repository)] = manager.cnr_map[pack]

async def addresses():
    if %(list_first)r:
        await core.get_unified_total_nodes(%(channel_name)r, 'cache')
    found = {}
    for pack in %(packs)r:
        try:
            found[pack] = await manager.get_git_install_url(pack, %(version_spec)r, %(channel_name)r, %(mode)r)
        except LookupError as e:
            found[pack] = 'LookupError: ' + str(e)
    return found

print(json.dumps(asyncio.run(addresses())))
''' % {'listed': LISTED, 'of_the_registry': OF_THE_REGISTRY, 'of_zz_taken': ZZ_TAKEN_OF_THE_REGISTRY, 'taken': ZZ_TAKEN_OF_ANOTHER_OWNER, 'norepo_taken': ZZ_NOREPO_TAKEN_OF_ANOTHER_OWNER,
       'both': ZZ_BOTH, 'fork': ZZ_TAKEN_FORK, 'list_first': list_first, 'packs': packs, 'version_spec': version_spec, 'channel_name': channel_name, 'mode': mode})


FOUND = {'zz-listed': LISTED, 'zz-reg': OF_THE_REGISTRY,
         'zz-norepo': "LookupError: Node 'zz-norepo@nightly' not found in [default, cache]",
         'zz-nowhere': "LookupError: Node 'zz-nowhere@nightly' not found in [default, cache]"}


def test_nightly_of_a_nodepack_without_a_repository_has_no_address():
    assert nightly_addresses(list_first=False) == FOUND


def test_nightly_addresses_are_the_same_after_the_list_of_the_page_is_made():
    assert nightly_addresses(list_first=True) == FOUND


@pytest.mark.parametrize('list_first', [False, True], ids=['before the list of the page', 'after the list of the page'])
def test_nightly_of_a_registry_id_comes_from_the_registry_and_not_from_a_channel_entry_of_its_name(list_first):
    found = nightly_addresses(list_first, ('zz-taken', 'ZZ-Taken', 'zz-both', 'zz-norepo-taken'))

    assert found == {'zz-taken': ZZ_TAKEN_OF_THE_REGISTRY, 'ZZ-Taken': ZZ_TAKEN_OF_THE_REGISTRY, 'zz-both': ZZ_BOTH,
                     'zz-norepo-taken': "LookupError: Node 'zz-norepo-taken@nightly' not found in [default, cache]"}


@pytest.mark.parametrize('channel, mode', [(None, None)] + [(url, 'cache') for url in ('https://raw.githubusercontent.com/Comfy-Org/ComfyUI-Manager/main', 'https://raw.githubusercontent.com/ltdrdata/ComfyUI-Manager/main')],
                         ids=['no channel', 'the URL of the default channel', 'its other URL'])
def test_nightly_with_no_channel_or_a_url_of_the_default_channel_is_that_of_the_default_channel(channel, mode):
    assert nightly_addresses(False, ('zz-taken',), channel_name=channel, mode=mode) == {'zz-taken': ZZ_TAKEN_OF_THE_REGISTRY}


def test_unknown_of_a_name_that_a_registry_id_has_is_still_the_channel_entry():
    assert nightly_addresses(False, ('zz-taken', 'zz-listed'), 'unknown') == {'zz-taken': ZZ_TAKEN_OF_ANOTHER_OWNER, 'zz-listed': LISTED}


@pytest.mark.parametrize('list_first', [False, True], ids=['before the list of the page', 'after the list of the page'])
def test_nightly_on_another_channel_comes_from_its_entry_of_the_name_and_else_from_the_registry(list_first):
    found = nightly_addresses(list_first, ('zz-taken', 'zz-reg', 'zz-norepo'), channel_name='forked')

    assert found == {'zz-taken': ZZ_TAKEN_FORK, 'zz-reg': OF_THE_REGISTRY,
                     'zz-norepo': "LookupError: Node 'zz-norepo@nightly' not found in [forked, cache]"}


THROUGH_THE_QUEUE = '''
import queue, threading, traceback
from aiohttp import web

config['allow_git_url_install'] = True
task_queue = queue.Queue()
update_check_done = threading.Event()
update_check_done.set()

def registered(node_id, repository):
    REGISTRY.append({'id': node_id, 'name': node_id, 'repository': repository, 'publisher': {'name': 'example'},
                     'description': '', 'latest_version': {'version': '1.0.0'}})

def press_install(body, operation='install'):
    async def read():
        return body

    install_target = server_function(
        '_install_target', core=core, os=os, logging=logging, web=web, args=SimpleNamespace(listen='127.0.0.1'),
        is_allowed_security_level=lambda level: True, is_dedicated_install_allowed=lambda flag, listen: flag,
        get_risky_level=server_function('get_risky_level', core=core),
        SECURITY_MESSAGE_FLAG_GIT_URL='{listen}', SECURITY_MESSAGE_BLOCKED_RISK='')
    handler = server_function(
        '_queue_node_install', core=core, logging=logging, web=web, task_queue=task_queue, _install_target=install_target,
        _reject_non_json_content_type=lambda request: None, is_allowed_security_level=lambda level: True,
        SECURITY_MESSAGE_MIDDLE_OR_BELOW='',
        PromptServer=SimpleNamespace(instance=SimpleNamespace(send_sync=lambda name, data: None)))
    response = asyncio.run(handler(SimpleNamespace(json=read), operation))
    return response.status, [[kind, list(item)] for kind, item in task_queue.queue]

def run_the_queue():
    results = {}
    worker = server_function(
        'task_worker', core=core, logging=logging, traceback=traceback, queue=queue, os=os, task_queue=task_queue,
        nodepack_result=results, model_result={}, tasks_in_progress=set(), task_worker_lock=threading.Lock(),
        update_check_done=update_check_done, manager_util=SimpleNamespace(clear_pip_cache=lambda: None),
        PromptServer=SimpleNamespace(instance=SimpleNamespace(send_sync=lambda name, data: None)))
    asyncio.run(worker())
    return results

def start():
    reserved = core.read_reserved_actions(str(pathlib.Path(core.manager_startup_script_path) / core.RESERVED_ACTIONS_FILE))
    before = listing()
    reload()
    for key, kind, params in reserved:
        asyncio.run(core.apply_reserved_action(kind, params))
    return [[key, kind, params] for key, kind, params in reserved], before

def origin_of(name):
    remote = nodes / name / '.git/config'
    return remote.read_text().strip().rsplit(' = ', 1)[-1] if remote.is_file() else None
'''

MOVED = '''
clone_stand_in()
registered('zz-moved', %(checked)r)
reload()
status, queued = press_install({'id': 'zz-moved', 'version': '1.0.0', 'selected_version': 'nightly', 'channel': 'default',
                                'mode': 'cache', 'ui_id': 'the row', 'pip': []}, %(operation)r)
REGISTRY[-1] = dict(REGISTRY[-1], repository=%(named_later)r)
reload()
results = run_the_queue()
reserved, before = start()
emit({'status': status, 'queued': queued, 'results': results, 'reserved': reserved, 'before': before, 'origin': origin_of('zz-moved')})
'''

UNKNOWN = '''
clone_stand_in()
reload()
status, queued = press_install({'id': None, 'version': 'unknown', 'selected_version': 'unknown', 'channel': 'default',
                                'mode': 'cache', 'ui_id': 'the row', 'files': [BAR_URL], 'pip': []})
results = run_the_queue()
reserved, before = start()
emit({'status': status, 'queued': queued, 'results': results, 'reserved': reserved, 'before': before, 'origin': origin_of('ComfyUI-Bar')})
'''

A_REGISTRY_VERSION = '''
registry_api()
reload()
status, queued = press_install({'id': 'comfyui-foo', 'version': '1.0.1', 'selected_version': '1.0.1', 'channel': 'default',
                                'mode': 'cache', 'ui_id': 'the row', 'pip': []})
results = run_the_queue()
reserved, before = start()
emit({'status': status, 'queued': queued, 'results': results, 'reserved': reserved, 'before': before, 'left': listing(),
      'installed': the_new_installation(nodes / 'comfyui-foo')})
'''

ZZ_MOVED_WHEN_CHECKED = 'https://github.com/zz-owner/zz-moved'
ZZ_MOVED_NAMED_LATER = 'https://github.com/zz-other/zz-moved'


def through_the_queue(body):
    return _run_child(test_invalid_installation.PRELUDE + THROUGH_THE_QUEUE + body)


@pytest.mark.parametrize('operation, skip_post_install', [('install', None), ('reinstall', False)])
def test_the_nightly_a_request_queued_is_cloned_from_the_address_the_request_was_checked_with(operation, skip_post_install):
    data = through_the_queue(MOVED % {'checked': ZZ_MOVED_WHEN_CHECKED, 'named_later': ZZ_MOVED_NAMED_LATER,
                                      'operation': operation})

    assert data['before'] == []
    assert [x[:2] + [x[2]['repo_url']] for x in data['reserved']] == [['zz-moved', operation, ZZ_MOVED_WHEN_CHECKED]]
    assert data['origin'] == ZZ_MOVED_WHEN_CHECKED
    assert (data['status'], data['results']) == (200, {'the row': 'success'})
    assert data['queued'] == [[operation, ['the row', 'zz-moved@nightly', 'default', 'cache', skip_post_install,
                                           ZZ_MOVED_WHEN_CHECKED]]]


def test_an_unknown_install_carries_no_address_and_the_queue_finds_the_one_of_its_entry():
    data = through_the_queue(UNKNOWN)

    assert data['before'] == []
    assert data['reserved'] == [['ComfyUI-Bar', 'install', {'id': 'ComfyUI-Bar', 'version': 'unknown', 'channel': 'default', 'mode': 'cache', 'repo_url': 'https://github.com/example/ComfyUI-Bar',
                                                            'skip_post_install': False}]]
    assert data['origin'] == 'https://github.com/example/ComfyUI-Bar'
    assert (data['status'], data['results']) == (200, {'the row': 'success'})
    assert data['queued'] == [['install', ['the row', 'ComfyUI-Bar@unknown', 'default', 'cache', None, None]]]


def test_a_registry_version_install_carries_no_address_and_is_installed_from_the_registry():
    data = through_the_queue(A_REGISTRY_VERSION)

    assert data['before'] == []
    assert data['reserved'] == [['comfyui-foo', 'install', {'id': 'comfyui-foo', 'version': '1.0.1', 'channel': 'default', 'mode': 'cache', 'repo_url': None, 'skip_post_install': False}]]
    assert (data['left'], data['installed']) == (['comfyui-foo'], True)
    assert (data['status'], data['results']) == (200, {'the row': 'success'})
    assert data['queued'] == [['install', ['the row', 'comfyui-foo@1.0.1', 'default', 'cache', None, None]]]
