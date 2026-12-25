import os
import pathlib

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
    core.check_update_comfyui = lambda stable: core.Plan('update-comfyui', {'stable': stable})
    core.request_reserved_action = lambda key, outcome, keep_scheduled=False: order.append('the task') or ({'scheduled': outcome.kind} if isinstance(outcome, core.Plan) else {})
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
    queue_run.join(5)
    order.append('the check ends')
    update_check_done.set()
    return order
'''


def run(body, tmp=None):
    return _run_child(PRELUDE + CHECK + body, tmp)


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


@pytest.mark.parametrize('task, work', [
    (('disable', ('a-row', 'ComfyUI-Foo', False)), ['the task']),
    (('update-main', ('ComfyUI-Bar', 'ComfyUI-Bar', 'unknown')), ['the task']),
    (('install-model', ('a-model', {'name': 'a', 'url': 'https://example.invalid/a.safetensors', 'filename': 'a.safetensors'})),
     ['the model is downloaded']),
    (('update-comfyui', ('comfyui', False)), ['the task']),
], ids=['disable', 'Update-All', 'a-model-download', 'an-update-of-ComfyUI'])
def test_no_task_of_the_queue_waits_for_the_check_that_runs(task, work):
    assert run(f'pack("ComfyUI-Bar", git_url=BAR_URL)\nreload()\nemit(run_the_queue_during_a_check({task!r}, DISABLE))') == work + ['the task', 'the check ends']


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
    return {event['target']: {**done['nodepack_result'], **done['model_result']}.get(event['target'])
            for event in events if event['status'] == 'in_progress'}

def on_disk():
    return sorted(path.name for path in nodes.iterdir())

def under(name):
    return sorted(path.relative_to(nodes).as_posix() for path in nodes.glob(f'**/{name}*'))
'''

MODEL = ('install-model', ('a-model', {'name': 'a', 'url': 'https://example.invalid/a.safetensors', 'filename': 'a.safetensors'}))


def reserved_file():
    return '(lambda path: json.loads(path.read_text()) if path.exists() else None)(pathlib.Path(core.manager_startup_script_path) / core.RESERVED_ACTIONS_FILE)'


def test_the_queue_reports_the_result_of_each_task():
    data = run(ON_DISK + '''
origin('zz-ok')
core.comfy_path = str(nodes.parent)
emit({'ended': ended(install('ok', 'zz-ok'), install('nowhere', 'zz-nowhere'), MODEL, ('update-comfyui', ('comfyui', False))),
      'on disk': on_disk(), 'comfyui': core.comfy_path})
'''.replace('MODEL', repr(MODEL)))
    assert data == {'ended': {'ok': 'success',
                              'nowhere': "Node 'zz-nowhere@unknown' not found in [default, cache]",
                              'a-model': '[Errno 111] Connection refused',
                              'comfyui': f"ComfyUI is not a git repository: {data['comfyui']}"},
                    'on disk': [], 'comfyui': data['comfyui']}


@pytest.mark.parametrize('tasks, restart', [("install('ok', 'zz-ok'), install('nowhere', 'zz-nowhere')", True),
                                            ("install('nowhere', 'zz-nowhere'), MODEL", False)],
                         ids=['one-task-asks', 'no-task-asks'])
def test_the_end_of_the_queue_asks_for_a_restart_when_one_of_its_tasks_does(tasks, restart):
    data = run(ON_DISK + f'''
origin('zz-ok')
emit(reports({tasks})[-1])
'''.replace('MODEL', repr(MODEL)))
    assert (data['status'], data['restart_required']) == ('done', restart)


def test_the_end_of_the_queue_asks_for_a_restart_for_what_an_earlier_queue_reserved():
    data = run(ON_DISK + '''
origin('zz-ok')
ended(install('ok', 'zz-ok'))
emit(reports(MODEL)[-1])
'''.replace('MODEL', repr(MODEL)))
    assert (data['status'], data['restart_required']) == ('done', True)


def test_an_update_of_a_git_nodepack_is_reserved_without_fetching_it():
    data = run(ON_DISK + f'''
a_clone_one_commit_behind('zz-upd')
subprocess.run(['git', 'clone', '-q', origin('zz-tip'), str(nodes / 'zz-tip')], check=True)
reload()
before = [core.git_utils.get_commit_hash(str(nodes / name)) for name in ('zz-upd', 'zz-tip')]
emit({{'ended': ended(('update', ('upd', 'zz-upd', 'unknown')), ('update', ('tip', 'zz-tip', 'unknown'))),
       'moved': [core.git_utils.get_commit_hash(str(nodes / name)) for name in ('zz-upd', 'zz-tip')] != before,
       'reserved': {reserved_file()}}})
''')
    assert data['ended'] == {'upd': 'success', 'tip': 'success'}
    assert data['moved'] is False
    assert data['reserved']['actions'] == [
        {'key': 'zz-upd', 'kind': 'update', 'params': {'id': 'zz-upd', 'version': 'unknown'}},
        {'key': 'zz-tip', 'kind': 'update', 'params': {'id': 'zz-tip', 'version': 'unknown'}}]


def test_the_enable_that_the_install_request_does_is_reserved_and_asks_for_a_restart():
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
      'enabled': (nodes / 'comfyui-foo').is_dir(), 'reserved': core.reserved_actions_view()})
''')
    assert data == {'status': 200, 'events': [['in_progress', None], ['done', True]], 'enabled': False,
                    'reserved': {'comfyui-foo': {'kind': 'enable', 'version': '1.0.1'}}}


@pytest.mark.parametrize('kind', ['disable', 'enable', 'uninstall', 'fix'])
def test_a_disable_enable_uninstall_or_fix_is_reserved(kind):
    data = run(ON_DISK + f'''
url = origin('zz-pack')
subprocess.run(['git', 'clone', '-q', url, str(nodes / ('.disabled/zz-pack' if {kind!r} == 'enable' else 'zz-pack'))], check=True)
reload()
task = {{'disable': ('disable', ('row', 'zz-pack', True)), 'uninstall': ('uninstall', ('row', 'zz-pack', True)),
         'enable': install('row', 'zz-pack'), 'fix': ('fix', ('row', 'zz-pack', 'unknown'))}}[{kind!r}]
emit({{'ended': ended(task), 'on disk': under('zz-pack'), 'reserved': core.reserved_actions_view()}})
''')
    assert data == {'ended': {'row': 'success'},
                    'on disk': ['.disabled/zz-pack'] if kind == 'enable' else ['zz-pack'],
                    'reserved': {'zz-pack': {'kind': kind, 'version': 'unknown' if kind == 'enable' else None}}}


def test_a_fix_of_a_nodepack_that_is_not_installed_fails_and_reserves_nothing():
    data = run(ON_DISK + '''
emit({'ended': ended(('fix', ('fix', 'zz-fix', 'unknown'))), 'reserved': core.reserved_actions_view()})
''')
    assert data == {'ended': {'fix': "An error occurred while fixing 'zz-fix@unknown'."}, 'reserved': {}}


def test_an_install_of_a_nodepack_that_is_already_installed_reserves_nothing():
    data = run(ON_DISK + '''
subprocess.run(['git', 'clone', '-q', origin('zz-pack'), str(nodes / 'zz-pack')], check=True)
reload()
emit({'ended': ended(install('row', 'zz-pack')), 'reserved': core.reserved_actions_view()})
''')
    assert data == {'ended': {'row': 'skip'}, 'reserved': {}}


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


@pytest.mark.parametrize('stable, comfyui', [
    (True, A_CLONE_OF_COMFYUI),
    (True, ITS_ORIGIN_IS_GONE),
    (False, ITS_ORIGIN_IS_GONE),
    (False, A_CLONE_OF_COMFYUI),
], ids=['stable-without-a-tag', 'stable-fetch-fails', 'nightly-fetch-fails', 'nightly-up-to-date'])
def test_an_update_of_comfyui_is_scheduled_whatever_a_fetch_would_find(stable, comfyui):
    data = run(ON_DISK + FAILURES + comfyui + f'''
core.comfy_path = str(comfyui)
emit({{'results': results(('update-comfyui', ('comfyui', {stable}))), 'reserved': core.reserved_actions_view()}})
''')
    assert data == {'results': {'comfyui': 'success'}, 'reserved': {'/comfyui': {'kind': 'update-comfyui', 'version': None}}}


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


def test_an_update_of_comfyui_whose_check_fails_without_a_word_points_to_the_terminal_log():
    data = run(ON_DISK + FAILURES + '''
core.check_update_comfyui = Mock(side_effect=TimeoutError())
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
    ('update', 'success'),
    ('update-main', {'url': 'https://github.com/example/zz-gone', 'title': 'zz-gone', 'msg': 'success'}),
], ids=['update-of-a-row', 'update-all'])
def test_an_update_of_a_nodepack_whose_fetch_would_fail_is_scheduled_without_a_fetch_and_asks_for_the_restart(clone, kind, row):
    data = run(A_NODEPACK_WHOSE_ORIGIN_IS_GONE.replace('CLONE', clone) + f'''
events = reports(({kind!r}, ('row', 'zz-gone', 'unknown')))
emit({{'row': without_tmp(events[-1]['nodepack_result']['row']), 'restart': [event.get('restart_required') for event in events],
       'reserved': core.reserved_actions_view(), **nothing_moved()}})
''')
    assert data == {'row': row, 'restart': [None, True], 'reserved': {'zz-gone': {'kind': 'update', 'version': None}}, **NOTHING_MOVED}
