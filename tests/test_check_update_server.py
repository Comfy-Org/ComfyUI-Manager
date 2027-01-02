import os
import pathlib
import sys

import pytest

from test_invalid_installation import PRELUDE
from test_install_flags_config import _run_child

CHECK = '''
import queue, threading, traceback

fetched = []
answers = {}
during_a_fetch = []

def fetch(path):
    name = pathlib.Path(path).name
    fetched.append(name)
    if during_a_fetch:
        during_a_fetch.pop()()
    if isinstance(answers.get(name), Exception):
        raise answers[name]
    return answers.get(name, (False, True))

core.git_repo_update_check_with = fetch
core.get_channel_dict = lambda: {'default': core.DEFAULT_CHANNEL}

other_lists = {}

async def get_data_by_mode(mode, filename, channel_url=None):
    node_list = other_lists.get('the local mode' if mode == 'local' else channel_url, NODE_LIST)
    return {'custom-node-list.json': {'custom_nodes': [dict(item) for item in node_list]},
            'extras.json': {'favorites': []}}.get(filename, {})

core.get_data_by_mode = get_data_by_mode

def listed(name):
    url = f'https://github.com/example/{name}'
    NODE_LIST.append({'author': 'example', 'title': name, 'reference': url, 'files': [url],
                      'install_type': 'git-clone', 'description': ''})
    return url

def request(query=None, body=None):
    async def json_body():
        return body
    return SimpleNamespace(rel_url=SimpleNamespace(query=query), json=json_body)

def node_list(query):
    handler = server_function('fetch_customnode_list', core=core, populate_markdown=lambda row: None,
                              web=SimpleNamespace(json_response=lambda result, content_type: result))
    return asyncio.run(handler(request(query=query)))['node_packs']

class Lock:
    def __init__(self):
        self.held = threading.Lock()
        self.after_the_end = []

    def __enter__(self):
        self.held.acquire()

    def __exit__(self, *error):
        self.held.release()
        if self.after_the_end and update_check_done.is_set():
            self.after_the_end.pop()()

class EndMark(threading.Event):
    def __init__(self):
        super().__init__()
        self.queue_waits = threading.Event()

    def wait(self):
        self.queue_waits.set()
        super().wait()

events = []
update_check_done = EndMark()
update_check_done.set()
update_check_lock = Lock()
update_check_paths = {}
update_check_ui_ids = set()
started = []

def sent(name, data):
    events.append([name, {key: sorted(value) if isinstance(value, list) else value for key, value in data.items()}])

def started_later(target):
    return SimpleNamespace(start=lambda: started.append(target))

def ask_for_a_check(mode='cache', ui_id='the page', thread=started_later):
    ask = server_function(
        'check_update', core=core, update_check_done=update_check_done, update_check_lock=update_check_lock,
        update_check_paths=update_check_paths, update_check_ui_ids=update_check_ui_ids, traceback=traceback,
        threading=SimpleNamespace(Thread=lambda target: thread(target)),
        _reject_non_json_content_type=lambda request: None, web=SimpleNamespace(json_response=lambda data: data),
        PromptServer=SimpleNamespace(instance=SimpleNamespace(send_sync=sent)))
    return asyncio.run(ask(request(body={'mode': mode, 'ui_id': ui_id})))

def check_for_updates(mode='cache', ui_id='the page'):
    answer = ask_for_a_check(mode, ui_id)
    fetched_by_the_request = list(fetched)
    started.pop()()
    return {'answer': answer, 'fetched by the request': fetched_by_the_request, 'fetched': sorted(fetched),
            'check': [event for name, event in events if name == 'cm-check-update']}

DISABLE = ('disable', ('a-row', 'ComfyUI-Foo', False))

def run_the_queue(*tasks):
    order = []
    config['model_download_by_agent'] = True
    core.update_path = lambda path: order.append('ComfyUI is updated') or 'skipped'
    manager.unified_disable = lambda node_name, is_unknown: order.append('the task') or core.ManagedResult('disable')
    manager.unified_update = lambda node_name, node_ver: order.append('the task') or SimpleNamespace(ver='unknown', result=True, action='skip')
    task_queue = queue.Queue()
    for task in tasks:
        task_queue.put(task)
    worker = server_function(
        'task_worker', core=core, logging=logging, traceback=traceback, queue=queue, task_queue=task_queue,
        update_check_done=update_check_done, nodepack_result={}, model_result={}, tasks_in_progress=set(),
        task_worker_lock=threading.Lock(), os=os, folder_paths=SimpleNamespace(__file__=str(nodes.parent / 'folder_paths.py')),
        get_model_path=lambda data: str(nodes.parent / data['filename']),
        download_url_with_agent=lambda url, path: order.append('the model is downloaded') or True,
        manager_util=SimpleNamespace(clear_pip_cache=lambda: None),
        PromptServer=SimpleNamespace(instance=SimpleNamespace(send_sync=lambda name, data: None)))
    queue_run = threading.Thread(target=lambda: asyncio.run(worker()), daemon=True)
    queue_run.start()
    return order, queue_run

def run_the_queue_during_a_check(*tasks):
    update_check_done.clear()
    order, queue_run = run_the_queue(*tasks)
    update_check_done.queue_waits.wait(5)
    order.append('the check ends')
    update_check_done.set()
    queue_run.join()
    return order
'''


def run(body):
    return _run_child(PRELUDE + CHECK + body)


def progress(total):
    return [{'status': 'in_progress', 'done_count': done, 'total_count': total} for done in range(1, total + 1)]


def done(updatable, *ui_ids):
    return {'status': 'done', 'updatable': sorted(updatable), 'ui_ids': sorted(ui_ids or ['the page'])}


@pytest.mark.parametrize('query', [{'mode': 'cache'}, {'mode': 'cache', 'skip_update': 'true'}],
                         ids=['without-skip_update', 'with-skip_update'])
def test_the_request_for_the_node_list_fetches_no_repository(query):
    data = run(f'''
pack('ComfyUI-Foo', git_url=FOO_URL)
pack('ComfyUI-Bar', git_url=BAR_URL)
rows = node_list({query!r})
emit({{'installed': {{key: row['active_version'] for key, row in rows.items() if row['state'] == 'enabled'}}, 'fetched': fetched}})
''')
    assert data == {'installed': {'comfyui-foo': 'nightly', 'ComfyUI-Bar': 'unknown'}, 'fetched': []}


def test_a_check_fetches_the_enabled_git_nodepacks_of_the_list_once_its_request_is_answered():
    data = run('''
pack('ComfyUI-Foo', git_url=FOO_URL)
pack('bar-clone', git_url=BAR_URL)
pack('.disabled/ComfyUI-Bar')
pack('comfyui-baz', 'comfyui-baz', version='2.0.0', tracking=True)
pack('.disabled/ComfyUI-Disabled', git_url=listed('ComfyUI-Disabled'))
listed('ComfyUI-Invalid')
pack('ComfyUI-Invalid')
pack('ComfyUI-NotListed', git_url='https://github.com/example/ComfyUI-NotListed')
answers.update({'ComfyUI-Foo': (True, True), 'bar-clone': (True, True)})
emit(check_for_updates())
''')
    assert data['answer'] == {}
    assert data['fetched by the request'] == []
    assert data['fetched'] == ['ComfyUI-Foo', 'bar-clone']
    assert data['check'] == progress(2) + [done(['ComfyUI-Bar', 'comfyui-foo'])]


def test_check_update_keeps_paths_when_remote_reload_is_scheduled_during_listing():
    data = run('''
from unittest import mock
pack('ComfyUI-Foo', git_url=FOO_URL)
pack('bar-clone', git_url=BAR_URL)
answers.update({'ComfyUI-Foo': (True, True), 'bar-clone': (True, True)})

async def scenario():
    loop = asyncio.get_running_loop()
    caller = threading.get_ident()
    remote_reached = asyncio.Event()
    release_reload = asyncio.Event()
    thread_reached = threading.Event()
    scheduled = False
    reload_task = None
    cleared_during_remote = None
    reads = 0
    original_data = cnr_utils.get_cnr_data
    original_flag = core.flag_invalid_installation
    original_read = core.manager_util.creation_times

    async def data(*args, **kwargs):
        nonlocal cleared_during_remote
        if kwargs.get('cache_mode') is False:
            # This is the actual UnifiedManager.reload's registry await,
            # reached only after it has cleared its active maps.
            cleared_during_remote = not manager.active_nodes and not manager.unknown_active_nodes
            thread_reached.set()
            remote_reached.set()
            await release_reload.wait()
        return await original_data(*args, **kwargs)

    def kick():
        nonlocal reload_task
        reload_task = asyncio.create_task(manager.reload('remote', dont_wait=False))

    def flag(row, node_id):
        nonlocal scheduled
        if not scheduled:
            scheduled = True
            loop.call_soon(kick)
        return original_flag(row, node_id)

    def read(paths):
        nonlocal reads
        reads += 1
        # When offloaded, hold the real read until the concurrent reload
        # reaches its actual registry await. Inline predecessor never yields.
        if threading.get_ident() != caller:
            assert thread_reached.wait(2), 'remote reload did not reach registry await'
        return original_read(paths)

    ask = server_function('check_update', core=core, update_check_done=update_check_done,
        update_check_lock=update_check_lock, update_check_paths=update_check_paths,
        update_check_ui_ids=update_check_ui_ids, traceback=traceback,
        threading=SimpleNamespace(Thread=lambda target: started_later(target)),
        _reject_non_json_content_type=lambda request: None, web=SimpleNamespace(json_response=lambda data: data),
        PromptServer=SimpleNamespace(instance=SimpleNamespace(send_sync=sent)))
    with mock.patch.object(cnr_utils, 'get_cnr_data', side_effect=data), \
         mock.patch.object(core, 'flag_invalid_installation', side_effect=flag), \
         mock.patch.object(core.manager_util, 'creation_times', side_effect=read):
        try:
            answer = await ask(request(body={'mode':'cache','ui_id':'race-page'}))
            error = None
        except KeyError as exc:
            answer = None
            error = str(exc)
        before_return = remote_reached.is_set()
        queued = sorted(update_check_paths)
        await asyncio.wait_for(remote_reached.wait(), timeout=2)
        release_reload.set()
        await reload_task
    if started:
        started.pop()()
    emit({'answer':answer, 'error':error, 'reload_cleared_maps':cleared_during_remote,
        'remote_reached_before_handler_return':before_return, 'date_reads':reads,
        'queued':queued, 'fetched':sorted(fetched), 'final_event':events[-1][1] if events else None})
asyncio.run(scenario())
''')
    assert data['error'] is None
    assert data['answer'] == {}
    assert data['reload_cleared_maps']
    assert not data['remote_reached_before_handler_return']
    assert data['date_reads'] == 0
    assert data['queued'] == ['ComfyUI-Bar', 'comfyui-foo']
    assert data['fetched'] == ['ComfyUI-Foo', 'bar-clone']
    assert data['final_event'] == done(['ComfyUI-Bar', 'comfyui-foo'], 'race-page')


def test_the_node_list_still_collects_installed_dates():
    data = run('''
from unittest import mock
pack('ComfyUI-Foo', git_url=FOO_URL)
pack('bar-clone', git_url=BAR_URL)
dates = mock.Mock(side_effect=lambda paths: dict.fromkeys(paths, '2025-05-03T10:00:00+02:00'))
with mock.patch.object(core.manager_util, 'creation_times', dates):
    rows = node_list({'mode': 'cache'})
    emit({'stamps': {key: row.get('installed_at') for key, row in rows.items() if row['state'] == 'enabled'},
          'calls': dates.call_count})
''')
    assert data == {'stamps': {'comfyui-foo': '2025-05-03T10:00:00+02:00',
                               'ComfyUI-Bar': '2025-05-03T10:00:00+02:00'}, 'calls': 1}


@pytest.mark.parametrize('shown', [
    "mode = 'local'; listed_under = 'the local mode'",
    "config['channel_url'] = listed_under = 'https://example.invalid/a-channel'; core.valid_channels.add(listed_under)",
], ids=['the-local-list', 'the-list-of-another-channel'])
def test_a_check_is_of_the_list_that_the_page_shows(shown):
    data = run(f'''
mode = 'cache'
{shown}
other_lists[listed_under] = [item for item in NODE_LIST if item['title'] == 'ComfyUI-Foo']
pack('ComfyUI-Foo', git_url=FOO_URL)
pack('ComfyUI-Bar', git_url=BAR_URL)
emit(check_for_updates(mode=mode))
''')
    assert data['fetched'] == ['ComfyUI-Foo']


def test_a_nodepack_that_cannot_be_fetched_does_not_end_the_check():
    data = run('''
pack('ComfyUI-Foo', git_url=FOO_URL)
pack('ComfyUI-Bar', git_url=BAR_URL)
pack('ComfyUI-Qux', git_url=listed('ComfyUI-Qux'))
answers.update({'ComfyUI-Foo': (True, True), 'ComfyUI-Bar': OSError('no route to the remote')})
emit(check_for_updates())
''')
    assert data['fetched'] == ['ComfyUI-Bar', 'ComfyUI-Foo', 'ComfyUI-Qux']
    assert data['check'] == progress(3) + [done(['comfyui-foo'])]


def test_a_check_of_no_nodepack_ends_with_an_empty_result():
    data = run('''
pack('comfyui-baz', 'comfyui-baz', version='2.0.0', tracking=True)
emit(check_for_updates())
''')
    assert data['answer'] == {}
    assert data['check'] == [done([])]


def test_a_check_that_is_asked_for_while_one_runs_starts_no_second_one():
    data = run('''
pack('ComfyUI-Foo', git_url=FOO_URL)
answers['ComfyUI-Foo'] = (True, True)
answered = [ask_for_a_check(ui_id='a page'), ask_for_a_check(ui_id='another page')]
running = len(started)
started.pop()()
ended = [event for name, event in events if event['status'] == 'done']
ask_for_a_check()
emit({'answered': answered, 'running': running, 'ended': ended, 'started after the end': len(started)})
''')
    assert data == {'answered': [{}, {}], 'running': 1, 'ended': [done(['comfyui-foo'], 'a page', 'another page')],
                    'started after the end': 1}


def test_a_check_that_is_asked_for_while_one_runs_adds_the_nodepacks_that_one_does_not_have():
    data = run('''
pack('ComfyUI-Foo', git_url=FOO_URL)
pack('ComfyUI-Bar', git_url=BAR_URL)
other_lists['the local mode'] = [item for item in NODE_LIST if item['title'] == 'ComfyUI-Foo']
answers.update({'ComfyUI-Foo': (True, True), 'ComfyUI-Bar': (True, True)})
ask_for_a_check('local', ui_id='a page')
during_a_fetch.append(lambda: ask_for_a_check(ui_id='another page'))
started.pop()()
emit({'fetched': fetched, 'started': len(started), 'check': [event for name, event in events]})
''')
    assert data == {'fetched': ['ComfyUI-Foo', 'ComfyUI-Bar'], 'started': 0, 'check': [
        {'status': 'in_progress', 'done_count': 1, 'total_count': 2},
        {'status': 'in_progress', 'done_count': 2, 'total_count': 2},
        done(['comfyui-foo', 'ComfyUI-Bar'], 'a page', 'another page')]}


def test_a_request_that_comes_when_the_check_has_had_its_last_look_is_answered_by_the_next_check():
    data = run('''
pack('ComfyUI-Foo', git_url=FOO_URL)
pack('ComfyUI-Bar', git_url=BAR_URL)
other_lists['the local mode'] = [item for item in NODE_LIST if item['title'] == 'ComfyUI-Foo']
answers.update({'ComfyUI-Foo': (True, True), 'ComfyUI-Bar': (True, True)})
ask_for_a_check('local', ui_id='a page')
update_check_lock.after_the_end.append(lambda: ask_for_a_check(ui_id='another page'))
started.pop()()
first = [event for name, event in events]
checks_started, a_check_runs = len(started), not update_check_done.is_set()
del fetched[:]
if started:
    started.pop()()
emit({'first': first, 'checks started': checks_started, 'a check runs': a_check_runs, 'next': [event for name, event in events[len(first):]],
      'fetched by the next': sorted(fetched)})
''')
    assert data == {'first': progress(1) + [done(['comfyui-foo'], 'a page')], 'checks started': 1, 'a check runs': True,
                    'next': progress(2) + [done(['comfyui-foo', 'ComfyUI-Bar'], 'another page')],
                    'fetched by the next': ['ComfyUI-Bar', 'ComfyUI-Foo']}


def test_a_check_is_not_of_the_requests_of_the_check_before():
    data = run('''
pack('ComfyUI-Foo', git_url=FOO_URL)
pack('ComfyUI-Bar', git_url=BAR_URL)
other_lists['the local mode'] = [item for item in NODE_LIST if item['title'] == 'ComfyUI-Foo']
check_for_updates(ui_id='a page')
del fetched[:]
emit(check_for_updates('local', ui_id='another page'))
''')
    assert data['fetched'] == ['ComfyUI-Foo']
    assert data['check'][-1] == done([], 'another page')


def test_a_check_whose_thread_cannot_start_does_not_stand_in_the_way_of_the_next():
    data = run('''
pack('ComfyUI-Foo', git_url=FOO_URL)

def no_thread(target):
    raise RuntimeError("can't start new thread")

try:
    ask_for_a_check(thread=no_thread)
except RuntimeError:
    pass
ask_for_a_check()
emit(len(started))
''')
    assert data == 1


def test_a_check_that_fails_tells_the_pages_that_wait_for_it_and_does_not_hold_the_tasks_of_the_queue():
    data = run('''
pack('ComfyUI-Foo', git_url=FOO_URL)
during_the_check = [lambda: ask_for_a_check(ui_id='a page that asks during the check')]

def fails(paths, on_fetched):
    if during_the_check:
        during_the_check.pop()()
    raise RuntimeError("can't start new thread")

core.fetch_git_node_packs = fails
ask_for_a_check()
update_check_lock.after_the_end.append(lambda: ask_for_a_check(ui_id='a page that asks after it'))
started.pop()()
failed = [event for name, event in events]
checks_started = len(started)
if started:
    started.pop()()
order, queue_run = run_the_queue(DISABLE)
queue_run.join(5)
emit({'failed': failed, 'checks started': checks_started, 'next': [event for name, event in events[len(failed):]], 'order': order})
''')
    assert data == {'failed': [{'status': 'done', 'updatable': None, 'ui_ids': ['a page that asks during the check', 'the page']}],
                    'checks started': 1,
                    'next': [{'status': 'done', 'updatable': None, 'ui_ids': ['a page that asks after it']}],
                    'order': ['the task']}


@pytest.mark.parametrize('task', [('disable', ('a-row', 'ComfyUI-Foo', False)), ('update-main', ('ComfyUI-Foo', 'ComfyUI-Foo', 'unknown'))],
                         ids=['disable', 'Update-All'])
def test_a_task_of_the_queue_waits_for_the_check_that_runs(task):
    assert run(f'emit(run_the_queue_during_a_check({task!r}))') == ['the check ends', 'the task']


@pytest.mark.parametrize('task, work', [
    (('install-model', ('a-model', {'name': 'a', 'url': 'https://example.invalid/a.safetensors', 'filename': 'a.safetensors'})),
     'the model is downloaded'),
    (('update-comfyui', ('comfyui', False)), 'ComfyUI is updated'),
], ids=['a-model-download', 'an-update-of-ComfyUI'])
def test_a_model_download_and_an_update_of_ComfyUI_do_not_wait_for_the_check(task, work):
    assert run(f'emit(run_the_queue_during_a_check({task!r}, DISABLE))') == [work, 'the check ends', 'the task']


def test_the_request_that_fetched_inside_itself_is_gone():
    data = run('''
pack('ComfyUI-Foo', git_url=FOO_URL)
handler = server_function('fetch_updates', _reject_non_json_content_type=lambda request: None,
                          web=SimpleNamespace(json_response=lambda data, status: [status, data['deprecated']]))
emit({'answer': asyncio.run(handler(request(body={'mode': 'cache'}))), 'fetched': fetched})
''')
    assert data == {'answer': [410, True], 'fetched': []}



ON_DISK = '''
import subprocess
origins = pathlib.Path(tmp) / 'origins'
os.environ['GIT_CONFIG_GLOBAL'] = str(pathlib.Path(tmp) / 'gitconfig')
pathlib.Path(os.environ['GIT_CONFIG_GLOBAL']).write_text(
    f'[url "{origins.as_posix()}/"]\\n\\tinsteadOf = https://github.com/example/\\n[user]\\n\\tname = t\\n\\temail = t@example.invalid\\n', encoding='utf-8')

def origin(name, commits=1):
    path = origins / name
    path.mkdir(parents=True)
    subprocess.run(['git', 'init', '-q', '-b', 'main'], cwd=path, check=True)
    for version in range(1, commits + 1):
        (path / '__init__.py').write_text(f'VERSION = {version}\\n')
        subprocess.run(['git', 'add', '.'], cwd=path, check=True)
        subprocess.run(['git', 'commit', '-q', '-m', f'version {version}'], cwd=path, check=True)
    return listed(name)

def a_clone_one_commit_behind(name):
    url = origin(name, commits=2)
    subprocess.run(['git', 'clone', '-q', url, str(nodes / name)], check=True)
    subprocess.run(['git', 'reset', '-q', '--hard', 'HEAD~1'], cwd=nodes / name, check=True)

def install(row, name):
    return ('install', (row, f'{name}@unknown', 'default', 'cache', False, None))

def reports(*tasks):
    events = []
    config['model_download_by_agent'] = True
    core.update_path = lambda path: 'skipped'
    task_queue = queue.Queue()
    for task in tasks:
        task_queue.put(task)
    worker = server_function(
        'task_worker', core=core, logging=logging, traceback=traceback, queue=queue, task_queue=task_queue,
        update_check_done=update_check_done, nodepack_result={}, model_result={}, tasks_in_progress=set(),
        task_worker_lock=threading.Lock(), os=os, folder_paths=SimpleNamespace(__file__=str(nodes.parent / 'folder_paths.py')),
        get_model_path=lambda data: str(nodes.parent / data['filename']), download_url_with_agent=Mock(side_effect=ConnectionRefusedError(111, 'Connection refused')),
        manager_downloader=core.manager_downloader,
        manager_util=SimpleNamespace(clear_pip_cache=lambda: None),
        PromptServer=SimpleNamespace(instance=SimpleNamespace(send_sync=lambda name, data: events.append(data))))
    asyncio.run(worker())
    return events

def ended(*tasks):
    events = reports(*tasks)
    done = events[-1]
    return {event['target']: [{**done['nodepack_result'], **done['model_result']}.get(event['target']), event['restart_required']]
            for event in events if event['status'] == 'in_progress'}

def on_disk():
    return sorted(path.name for path in nodes.iterdir())

def under(name):
    return sorted(path.relative_to(nodes).as_posix() for path in nodes.glob(f'**/{name}*'))
'''

MODEL = ('install-model', ('a-model', {'name': 'a', 'url': 'https://example.invalid/a.safetensors', 'filename': 'a.safetensors'}))


def test_an_ended_task_asks_for_a_restart_when_it_succeeded_or_changed_what_is_installed():
    data = run(ON_DISK + '''
origin('zz-ok')
listed('zz-gone')
emit({'ended': ended(install('ok', 'zz-ok'), install('gone', 'zz-gone'), MODEL, ('update-comfyui', ('comfyui', False))),
      'on disk': on_disk()})
'''.replace('MODEL', repr(MODEL)))
    assert data == {'ended': {'ok': ['success', True],
                              'gone': [data['ended']['gone'][0], False],
                              'a-model': ['[Errno 111] Connection refused', False],
                              'comfyui': ['skip', False]},
                    'on disk': ['zz-ok']}
    assert data['ended']['gone'][0].startswith('Install(git-clone) error[2]: https://github.com/example/zz-gone')


@pytest.mark.parametrize('tasks, restart', [("install('ok', 'zz-ok'), install('gone', 'zz-gone')", True),
                                            ("install('gone', 'zz-gone'), MODEL", False)],
                         ids=['one-task-asks', 'no-task-asks'])
def test_the_end_of_the_queue_asks_for_a_restart_when_one_of_its_tasks_does(tasks, restart):
    data = run(ON_DISK + f'''
origin('zz-ok')
listed('zz-gone')
emit(reports({tasks})[-1])
'''.replace('MODEL', repr(MODEL)))
    assert (data['status'], data['restart_required']) == ('done', restart)


@pytest.mark.parametrize('readable', [0, 1], ids=['before-the-task', 'after-the-task'])
def test_a_failed_install_asks_for_a_restart_when_the_installed_nodepacks_cannot_be_read(readable):
    data = run(ON_DISK + f'''
listed('zz-gone')
core.installed_pack_entries = Mock(side_effect=[list(core.installed_pack_entries())] * {readable} + [PermissionError(13, 'Permission denied')] * 2)
emit(ended(install('gone', 'zz-gone'), MODEL))
'''.replace('MODEL', repr(MODEL)))
    assert data == {'gone': [data['gone'][0], True],
                    'a-model': ['[Errno 111] Connection refused', False]}
    assert data['gone'][0].startswith('Install(git-clone) error[2]: https://github.com/example/zz-gone')


def test_a_failed_install_that_left_its_clone_asks_for_a_restart():
    data = run(ON_DISK + '''
origin('zz-deps')
manager.execute_install_script = Mock(return_value=False)
emit({'ended': ended(install('deps', 'zz-deps')), 'on disk': on_disk()})
''')
    assert data == {'ended': {'deps': ['Failed to execute install script: https://github.com/example/zz-deps', True]},
                    'on disk': ['zz-deps']}


@pytest.mark.parametrize('scripts, result', [(True, 'success'), (False, 'Failed to execute install script: https://github.com/example/zz-upd')],
                         ids=['it-succeeded', 'its-install-script-failed-after-the-pull'])
def test_an_update_that_moved_the_commit_asks_for_a_restart(scripts, result):
    data = run(ON_DISK + f'''
a_clone_one_commit_behind('zz-upd')
reload()
manager.execute_install_script = Mock(return_value={scripts!r})
before = core.git_utils.get_commit_hash(str(nodes / 'zz-upd'))
emit({{'ended': ended(('update', ('upd', 'zz-upd', 'unknown'))), 'moved': core.git_utils.get_commit_hash(str(nodes / 'zz-upd')) != before}})
''')
    assert data == {'ended': {'upd': [result, True]}, 'moved': True}


def test_an_update_with_nothing_to_do_asks_for_no_restart():
    data = run(ON_DISK + '''
subprocess.run(['git', 'clone', '-q', origin('zz-tip'), str(nodes / 'zz-tip')], check=True)
reload()
emit(ended(('update', ('tip', 'zz-tip', 'unknown'))))
''')
    assert data == {'tip': ['skip', False]}


def test_an_update_of_a_detached_clone_that_says_skip_asks_for_a_restart():
    data = run(ON_DISK + '''
subprocess.run(['git', 'clone', '-q', origin('zz-snap', commits=2), str(nodes / 'zz-snap')], check=True)
subprocess.run(['git', 'checkout', '-q', '--detach', 'HEAD~1'], cwd=nodes / 'zz-snap', check=True)
reload()
before = (nodes / 'zz-snap/__init__.py').read_text()
emit({'ended': ended(('update', ('snap', 'zz-snap', 'unknown'))), 'files': [before, (nodes / 'zz-snap/__init__.py').read_text()]})
''')
    assert data == {'ended': {'snap': ['skip', True]}, 'files': ['VERSION = 1\n', 'VERSION = 2\n']}


def test_a_failed_install_that_left_a_folder_without_git_or_tracking_asks_for_a_restart():
    data = run(ON_DISK + '''
registry_api()
reload()

def fails_midway(archive, to):
    pathlib.Path(to, 'half_written.py').write_text('')
    raise OSError(28, 'No space left on device')

core.manager_util.extract_package_as_zip = fails_midway
scheduled = cannot_delete(lambda path: path == str(nodes / 'comfyui-foo'))
emit({'ended': ended(('install', ('row', 'comfyui-foo@1.0.1', 'default', 'cache', False, None))), 'scheduled': scheduled,
      'left': sorted(path.name for path in (nodes / 'comfyui-foo').iterdir()),
      'listed': core.get_installed_node_packs().get('comfyui-foo')})
''')
    assert data['ended']['row'][0].startswith('Failed to extract archive: comfyui-foo@1.0.1: [Errno 28] No space left on device')
    assert data['ended']['row'][1] is True
    assert data['scheduled'] == [['#LAZY-DELETE-NODEPACK', data['scheduled'][0][1]]]
    assert data['left'] == ['half_written.py']
    assert data['listed'] == {'ver': 'unknown', 'cnr_id': 'comfyui-foo', 'aux_id': None, 'enabled': True, 'invalid_installation': True}


def test_the_enable_that_the_install_request_does_at_once_asks_for_a_restart():
    data = run('''
pack('.disabled/comfyui-foo@1_0_1', 'comfyui-foo', tracking=True)
reload()
events = []
enable = server_function(
    '_queue_node_install', core=core, logging=logging, _reject_non_json_content_type=lambda request: None,
    is_allowed_security_level=lambda level: True, web=SimpleNamespace(Response=lambda status=200, text=None: status),
    PromptServer=SimpleNamespace(instance=SimpleNamespace(send_sync=lambda name, data: events.append(data))))

async def row():
    return {'id': 'comfyui-foo', 'version': '1.0.1', 'selected_version': '1.0.1', 'skip_post_install': True, 'ui_id': 'the row'}

emit({'status': asyncio.run(enable(SimpleNamespace(json=row), 'install')), 'events': [[event['status'], event.get('restart_required')] for event in events],
      'enabled': (nodes / 'comfyui-foo').is_dir()})
''')
    assert data == {'status': 200, 'events': [['in_progress', True], ['done', True]], 'enabled': True}


def test_a_fix_that_succeeded_asks_for_a_restart_though_the_folders_did_not_change():
    data = run(ON_DISK + '''
subprocess.run(['git', 'clone', '-q', origin('zz-fix'), str(nodes / 'zz-fix')], check=True)
reload()
emit(ended(('fix', ('fix', 'zz-fix', 'unknown'))))
''')
    assert data == {'fix': ['success', True]}


@pytest.mark.parametrize('kind', ['disable', 'enable', 'uninstall'])
def test_a_disable_enable_or_uninstall_that_succeeded_asks_for_a_restart(kind):
    data = run(ON_DISK + f'''
url = origin('zz-pack')
subprocess.run(['git', 'clone', '-q', url, str(nodes / ('.disabled/zz-pack' if {kind!r} == 'enable' else 'zz-pack'))], check=True)
reload()
task = {{'disable': ('disable', ('row', 'zz-pack', True)), 'uninstall': ('uninstall', ('row', 'zz-pack', True)),
         'enable': install('row', 'zz-pack')}}[{kind!r}]
emit({{'ended': ended(task), 'on disk': under('zz-pack')}})
''')
    assert data == {'ended': {'row': ['success', True]},
                    'on disk': {'disable': ['.disabled/zz-pack'], 'enable': ['zz-pack'], 'uninstall': []}[kind]}


def test_a_failed_disable_that_moved_nothing_asks_for_no_restart():
    data = run(ON_DISK + '''
subprocess.run(['git', 'clone', '-q', origin('zz-pack'), str(nodes / 'zz-pack')], check=True)
(nodes / '.disabled/zz-pack').mkdir(parents=True)
reload()
emit({'ended': ended(('disable', ('row', 'zz-pack', True))), 'on disk': under('zz-pack')})
''')
    assert data == {'ended': {'row': ["Failed to disable: 'zz-pack'", False]}, 'on disk': ['.disabled/zz-pack', 'zz-pack']}


half_done_move = pytest.mark.skipif(os.name == 'nt' or sys.platform == 'darwin' or (hasattr(os, 'geteuid') and os.geteuid() == 0),
                                    reason='needs a folder that a move copies and then cannot delete')


@half_done_move
def test_a_failed_enable_that_moved_a_folder_asks_for_a_restart():
    data = run(ON_DISK + '''
pack('comfyui-foo', 'comfyui-foo', version='1.0.1', tracking=True)
nightly = pack('.disabled/comfyui-foo@nightly', git_url=FOO_URL)
reload()
nightly.chmod(0o555)  # its move out of .disabled is refused, and so is the deletion of its files after the copy
# the child's tmp folder is not removed after the run: a folder left read-only would keep `rm -rf` of TMPDIR from emptying it
try:
    result = ended(('install', ('row', 'comfyui-foo@nightly', 'default', 'cache', False, FOO_URL)))
finally:
    for path in nodes.rglob('*'):
        if path.is_dir():
            path.chmod(0o755)
emit({'ended': result, 'on disk': under('comfyui-foo')})
''')
    assert data['ended']['row'][1] is True
    assert data['ended']['row'][0] != 'success'
    assert data['on disk'] == ['.disabled/comfyui-foo@1_0_1', '.disabled/comfyui-foo@nightly', 'comfyui-foo']


@half_done_move
def test_a_failed_enable_that_left_the_folder_in_both_places_asks_for_a_restart():
    data = run(ON_DISK + '''
disabled = nodes / '.disabled/zz-pack'
subprocess.run(['git', 'clone', '-q', origin('zz-pack'), str(disabled)], check=True)
reload()
for folder in [disabled, *disabled.rglob('*')]:
    if folder.is_dir():
        folder.chmod(0o555)  # its move out of .disabled is refused, and after the copy none of its files can be deleted
# the copy has the modes of its source: both are put back, for the reason above
try:
    result = ended(install('row', 'zz-pack'))
finally:
    for path in nodes.rglob('*'):
        if path.is_dir():
            path.chmod(0o755)
emit({'ended': result, 'on disk': under('zz-pack')})
''')
    assert data['ended']['row'][1] is True
    assert data['ended']['row'][0] != 'success'
    assert data['on disk'] == ['.disabled/zz-pack', 'zz-pack']


def test_a_failed_fix_asks_for_a_restart():
    data = run(ON_DISK + '''
subprocess.run(['git', 'clone', '-q', origin('zz-fix'), str(nodes / 'zz-fix')], check=True)
reload()
manager.execute_install_script = Mock(return_value=False)
emit(ended(('fix', ('fix', 'zz-fix', 'unknown'))))
''')
    assert data == {'fix': ["An error occurred while fixing 'zz-fix@unknown'.", True]}


def test_a_failed_uninstall_that_deleted_nothing_asks_for_a_restart():
    data = run(ON_DISK + '''
subprocess.run(['git', 'clone', '-q', origin('zz-pack'), str(nodes / 'zz-pack')], check=True)
reload()

def locked(path):
    raise PermissionError(13, 'Permission denied', path)

core.rmtree = locked
emit({'ended': ended(('uninstall', ('row', 'zz-pack', True))), 'there': (nodes / 'zz-pack/__init__.py').exists()})
''')
    assert data == {'ended': {'row': ["An error occurred while uninstalling 'zz-pack'.", True]}, 'there': True}


def test_a_failed_update_that_changed_nothing_asks_for_no_restart():
    data = run(ON_DISK + '''
subprocess.run(['git', 'clone', '-q', origin('zz-local'), str(nodes / 'zz-local')], check=True)
subprocess.run(['git', 'checkout', '-q', '-b', 'zz-local-work'], cwd=nodes / 'zz-local', check=True)
reload()
before = core.git_utils.get_commit_hash(str(nodes / 'zz-local'))
emit({'ended': ended(('update', ('row', 'zz-local', 'unknown'))), 'same': core.git_utils.get_commit_hash(str(nodes / 'zz-local')) == before})
''')
    assert data == {'ended': {'row': ['Not updatable branch: zz-local-work', False]}, 'same': True}


def test_an_install_of_a_nodepack_that_is_already_installed_asks_for_a_restart_as_before():
    data = run(ON_DISK + '''
subprocess.run(['git', 'clone', '-q', origin('zz-pack'), str(nodes / 'zz-pack')], check=True)
reload()
emit(ended(install('row', 'zz-pack')))
''')
    assert data == {'row': ['success', True]}


FAILURES = '''
import manager_downloader
os.environ['LC_ALL'] = 'C'
comfyui = pathlib.Path(tmp) / 'ComfyUI'
comfyui.mkdir()
models = pathlib.Path(tmp) / 'models'
models.mkdir(mode=0o500)

def results(*tasks):
    events = []
    task_queue = queue.Queue()
    for task in tasks:
        task_queue.put(task)
    worker = server_function(
        'task_worker', core=core, logging=logging, traceback=traceback, queue=queue, task_queue=task_queue,
        update_check_done=update_check_done, nodepack_result={}, model_result={}, tasks_in_progress=set(),
        task_worker_lock=threading.Lock(), os=os, folder_paths=SimpleNamespace(__file__=str(comfyui / 'folder_paths.py')),
        get_model_path=lambda data: str(models / 'vae_approx' / data['filename']), get_model_dir=lambda data, show_log: str(models / 'vae_approx'),
        manager_downloader=manager_downloader, download_url=manager_downloader.download_url, download_url_with_agent=manager_downloader.download_url_with_agent,
        manager_util=SimpleNamespace(clear_pip_cache=lambda: None),
        PromptServer=SimpleNamespace(instance=SimpleNamespace(send_sync=lambda name, data: events.append(data))))
    asyncio.run(worker())
    return {key: value.replace(tmp, '<tmp>') for key, value in {**events[-1]['nodepack_result'], **events[-1]['model_result']}.items()}
'''


@pytest.mark.parametrize('by_agent, url, filename, reason', [
    pytest.param(False, 'https://github.com/example/models/raw/main/a.pth', 'a.pth', "[Errno 13] Permission denied: '<tmp>/models/vae_approx'",
                 marks=pytest.mark.skipif(os.name == 'nt' or (hasattr(os, 'geteuid') and os.geteuid() == 0), reason='needs a folder that cannot be written')),
    (True, 'zz://example.invalid/a.pth', 'a.pth', '<urlopen error unknown url type: zz>'),
    (True, pathlib.Path(__file__).resolve().as_uri(), 'a.zip', 'File is not a zip file'),
], ids=['folder-not-writable', 'by-agent-download-error', 'not-a-zip'])
def test_a_model_that_is_not_installed_has_the_reason_in_its_result(by_agent, url, filename, reason):
    data = run(FAILURES + f'''
models.chmod(0o700 if {filename!r}.endswith('.zip') else 0o500)
config['model_download_by_agent'] = {by_agent}
emit(results(('install-model', ('a-model', {{'name': 'a', 'type': 'TAESD', 'url': {url!r}, 'filename': {filename!r}}}))))
''')
    assert data == {'a-model': reason}


HF_MODEL = 'https://huggingface.co/example/models/resolve/main/a.pth'


@pytest.mark.parametrize('by_agent, url, endpoint, reason', [
    (False, HF_MODEL, 'https://someone:pa55word@mirror.example.invalid', "nonnumeric port: 'mirror.example.invalid'"),
    (True, 'https://someone:pa55word@models.example.invalid/a.pth', None, "nonnumeric port: 'models.example.invalid'"),
    (False, HF_MODEL, 'https://someone:pa:55word@mirror.example.invalid', "nonnumeric port: 'mirror.example.invalid'"),
    (False, HF_MODEL, 'https://someone:o@mirror.example.invalid', "nonnumeric port: 'mirror.example.invalid'"),
    (False, HF_MODEL, 'https://someone:pa%2F55@mirror.example.invalid', "nonnumeric port: 'mirror.example.invalid'"),
    (False, HF_MODEL, f"https://someone:{'pa55word' * 400}@mirror.example.invalid", "nonnumeric port: 'mirror.example.invalid'"),
    (True, 'https://[models.example.invalid/a.pth', None, 'Invalid IPv6 URL'),
], ids=['HF_ENDPOINT', 'address-of-the-model', 'colon-in-the-password', 'one-letter-password', 'encoded-password', 'long-password',
        'address-that-is-not-an-address'])
def test_reason_of_a_failed_download_is_its_message_without_the_user_and_the_password_of_its_address(by_agent, url, endpoint, reason):
    data = run(FAILURES + f'''
models.chmod(0o700)
manager_downloader.HF_ENDPOINT = {endpoint!r}
config['model_download_by_agent'] = {by_agent}
emit(results(('install-model', ('a-model', {{'name': 'a', 'type': 'TAESD', 'url': {url!r}, 'filename': 'a.pth'}}))))
''')
    assert data == {'a-model': reason}


A_CLONE_OF_COMFYUI = '''
comfyui.rmdir()
subprocess.run(['git', 'init', '-q', '-b', 'master', str(origins / 'ComfyUI')], check=True)
subprocess.run(['git', 'commit', '-q', '--allow-empty', '-m', 'ComfyUI'], cwd=origins / 'ComfyUI', check=True)
subprocess.run(['git', 'clone', '-q', str(origins / 'ComfyUI'), str(comfyui)], check=True)
'''

ITS_ORIGIN_IS_GONE = A_CLONE_OF_COMFYUI + '''
subprocess.run(['git', 'remote', 'set-url', 'origin', 'gone'], cwd=comfyui, check=True)
'''


@pytest.mark.parametrize('stable, comfyui, reason', [
    (True, A_CLONE_OF_COMFYUI, 'No version tag of ComfyUI was found'),
    (True, ITS_ORIGIN_IS_GONE, "fatal: 'gone' does not appear to be a git repository"),
    (False, ITS_ORIGIN_IS_GONE, "fatal: 'gone' does not appear to be a git repository"),
    (False, A_CLONE_OF_COMFYUI, 'skip'),
    (False, '', 'Not a git repository'),
], ids=['stable-without-a-tag', 'stable-fetch-fails', 'nightly-fetch-fails', 'nightly-up-to-date', 'nightly-not-a-clone'])
def test_an_update_of_comfyui_that_fails_has_the_reason_as_its_result(stable, comfyui, reason):
    data = run(ON_DISK + FAILURES + comfyui + f'''
emit(results(('update-comfyui', ('comfyui', {stable}))))
''')
    assert data == {'comfyui': reason}


def test_the_list_of_versions_of_comfyui_is_what_is_local_when_the_fetch_fails():
    data = run(ON_DISK + FAILURES + ITS_ORIGIN_IS_GONE + '''
import git
subprocess.run(['git', 'tag', 'v0.0.1'], cwd=comfyui, check=True)
core.comfy_path = str(comfyui)
handler = server_function('comfyui_versions', core=core, git=git, logging=logging,
                          web=SimpleNamespace(json_response=lambda body, status, content_type: body))
emit(asyncio.run(handler(None)))
''')
    assert data == {'versions': ['nightly', 'v0.0.1'], 'current': 'v0.0.1'}


def test_an_update_of_comfyui_that_fails_without_a_word_points_to_the_terminal_log():
    data = run(ON_DISK + FAILURES + '''
core.update_path = Mock(side_effect=TimeoutError())
emit(results(('update-comfyui', ('comfyui', False))))
''')
    assert data == {'comfyui': 'The terminal log has the reason.'}



A_NODEPACK_WHOSE_ORIGIN_IS_GONE = ON_DISK + '''
os.environ['LC_ALL'] = 'C'
CLONE
reload()
subprocess.run(['git', 'remote', 'set-url', 'origin', 'gone'], cwd=nodes / 'zz-gone', check=True)
before = core.git_utils.get_commit_hash(str(nodes / 'zz-gone'))

def without_tmp(row):
    if isinstance(row, dict):
        return {**row, 'msg': without_tmp(row['msg'])}
    return row.replace(os.sep, '/').replace(tmp.replace(os.sep, '/'), '<tmp>')

def nothing_moved():
    return {'same commit': core.git_utils.get_commit_hash(str(nodes / 'zz-gone')) == before,
            'branches': subprocess.run(['git', 'branch', '--format=%(refname:short)'], cwd=nodes / 'zz-gone', capture_output=True, text=True).stdout.split(),
            'install scripts': manager.execute_install_script.call_count}
'''

CLONE_AT_THE_TIP = "subprocess.run(['git', 'clone', '-q', origin('zz-gone'), str(nodes / 'zz-gone')], check=True)"
GIT_SAYS_THE_ORIGIN_IS_GONE = "Failed to fetch: <tmp>/custom_nodes/zz-gone / fatal: 'gone' does not appear to be a git repository"
NOTHING_MOVED = {'same commit': True, 'branches': ['main'], 'install scripts': 0}


@pytest.mark.parametrize('clone', [CLONE_AT_THE_TIP, "a_clone_one_commit_behind('zz-gone')"],
                         ids=['last-fetch-at-the-commit', 'last-fetch-ahead-of-the-commit'])
@pytest.mark.parametrize('kind, row', [
    ('update', GIT_SAYS_THE_ORIGIN_IS_GONE),
    ('update-main', {'url': 'https://github.com/example/zz-gone', 'title': 'zz-gone', 'msg': GIT_SAYS_THE_ORIGIN_IS_GONE}),
], ids=['update-of-a-row', 'update-all'])
def test_an_update_of_a_nodepack_whose_fetch_fails_has_the_message_of_git_as_its_result(clone, kind, row):
    data = run(A_NODEPACK_WHOSE_ORIGIN_IS_GONE.replace('CLONE', clone) + f'''
emit({{'row': without_tmp(ended(({kind!r}, ('row', 'zz-gone', 'unknown')))['row'][0]), **nothing_moved()}})
''')
    assert data == {'row': row, **NOTHING_MOVED}


def test_an_update_of_a_nodepack_whose_fetch_fails_again_after_safe_directory_has_the_message_of_git_of_the_second_fetch():
    data = run(A_NODEPACK_WHOSE_ORIGIN_IS_GONE.replace('CLONE', CLONE_AT_THE_TIP) + '''
import git
fetch = git.Remote.fetch

def dubious_once(remote, *args, **kwargs):
    git.Remote.fetch = fetch
    raise git.GitCommandError(['git', 'fetch'], 128, "fatal: detected dubious ownership in repository at 'zz-gone'")

git.Remote.fetch = dubious_once
row = without_tmp(ended(('update', ('row', 'zz-gone', 'unknown')))['row'][0])
safe = subprocess.run(['git', 'config', '--global', '--get-all', 'safe.directory'], capture_output=True, text=True).stdout.splitlines()
emit({'row': row, 'safe.directory': [without_tmp(path) for path in safe], **nothing_moved()})
''')
    assert data == {'row': GIT_SAYS_THE_ORIGIN_IS_GONE, 'safe.directory': ['<tmp>/custom_nodes/zz-gone'], **NOTHING_MOVED}


@pytest.mark.parametrize('clone', [CLONE_AT_THE_TIP, "a_clone_one_commit_behind('zz-gone')"],
                         ids=['last-fetch-at-the-commit', 'last-fetch-ahead-of-the-commit'])
def test_an_update_of_a_row_whose_fetch_fails_asks_for_no_restart(clone):
    data = run(A_NODEPACK_WHOSE_ORIGIN_IS_GONE.replace('CLONE', clone) + '''
events = reports(('update', ('row', 'zz-gone', 'unknown')))
emit({'row': [event['restart_required'] for event in events], **nothing_moved()})
''')
    assert data == {'row': [False, False], **NOTHING_MOVED}
