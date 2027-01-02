import ast
import asyncio
import functools
import http.server
import importlib.util
import logging
import os
import subprocess
import sys
import threading
import traceback
import urllib.request
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import huggingface_hub
import pytest

from legacy_html_testutil import PACKAGE, load_functions
from test_invalid_installation import BAR_URL, FOO_URL, NODE_LIST, cannot_delete, core, custom_nodes, pack, registry_api  # noqa: F401 -- fixtures

pytestmark = pytest.mark.parametrize('core', ['legacy'], indirect=True)


def server(names, **namespace):
    path = PACKAGE / 'legacy/manager_server.py'
    nodes = [node for node in ast.parse(path.read_text(encoding='utf-8')).body if getattr(node, 'name', None) in names]
    assert {node.name for node in nodes} == set(names)
    for node in nodes:
        node.decorator_list = []
    exec(compile(ast.Module(nodes, []), str(path), 'exec'), namespace)
    return namespace


def request(query=None, body=None):
    async def json_body():
        return body
    return SimpleNamespace(rel_url=SimpleNamespace(query=query), json=json_body)


class Fetched(list):
    answers: dict
    during_a_fetch: list


@pytest.fixture
def fetched(core, custom_nodes, monkeypatch):  # noqa: F811
    names = Fetched()
    names.answers = answers = {}
    names.during_a_fetch = during_a_fetch = []

    def fetch(path):
        name = Path(path).name
        names.append(name)
        if during_a_fetch:
            during_a_fetch.pop()()
        if isinstance(answers.get(name), Exception):
            raise answers[name]
        return answers.get(name, (False, True))

    monkeypatch.setattr(core, 'git_repo_update_check_with', fetch)
    return names


@pytest.fixture
def listed(core, custom_nodes, monkeypatch):  # noqa: F811
    node_list = [dict(item) for item in NODE_LIST]

    async def get_data_by_mode(mode, filename, channel_url=None):
        shown = add.others.get('the local mode' if mode == 'local' else channel_url, node_list)
        return {'custom-node-list.json': {'custom_nodes': [dict(item) for item in shown]},
                'extras.json': {'favorites': []}}.get(filename, {})

    monkeypatch.setattr(core, 'get_data_by_mode', get_data_by_mode)

    def add(name):
        url = f'https://github.com/example/{name}'
        node_list.append({'author': 'example', 'title': name, 'reference': url, 'files': [url],
                          'install_type': 'git-clone', 'description': ''})
        return url

    add.others = {}
    return add


class Lock:
    def __init__(self, update_check_done):
        self.held = threading.Lock()
        self.update_check_done = update_check_done
        self.after_the_end = []

    def __enter__(self):
        self.held.acquire()

    def __exit__(self, *error):
        self.held.release()
        if self.after_the_end and self.update_check_done.is_set():
            self.after_the_end.pop()()


class Checks:
    def __init__(self, core):  # noqa: F811
        self.events = []
        self.started = []
        self.update_check_done = threading.Event()
        self.update_check_done.set()
        self.update_check_lock = Lock(self.update_check_done)
        self.update_check_paths = {}
        self.thread = lambda target: SimpleNamespace(start=lambda: self.started.append(target))
        self.ask = server(
            {'check_update'}, core=core, update_check_done=self.update_check_done, update_check_lock=self.update_check_lock,
            update_check_paths=self.update_check_paths, update_check_ui_ids=set(), traceback=traceback,
            threading=SimpleNamespace(Thread=lambda target: self.thread(target)),
            manager_security=SimpleNamespace(reject_non_json_post=lambda request: None),
            web=SimpleNamespace(json_response=lambda data: data),
            PromptServer=SimpleNamespace(instance=SimpleNamespace(send_sync=self.sent)))['check_update']

    def sent(self, name, data):
        self.events.append((name, {key: sorted(value) if isinstance(value, list) else value for key, value in data.items()}))

    def ask_for_a_check(self, mode='cache', ui_id='the page'):
        return asyncio.run(self.ask(request(body={'mode': mode, 'ui_id': ui_id})))

    def ended(self):
        return [event for name, event in self.events if event['status'] == 'done']


def check_for_updates(core, fetched, mode='cache'):  # noqa: F811
    checks = Checks(core)
    answer = checks.ask_for_a_check(mode)
    fetched_by_the_request = list(fetched)
    checks.started.pop()()
    return {'answer': answer, 'fetched by the request': fetched_by_the_request, 'fetched': sorted(fetched),
            'check': [event for name, event in checks.events if name == 'cm-check-update']}


class EndMark(threading.Event):
    def __init__(self):
        super().__init__()
        self.queue_waits = threading.Event()

    def wait(self):
        self.queue_waits.set()
        super().wait()


DISABLE = ('disable', ('a-row', 'ComfyUI-Foo', False))


def run_the_queue(core, monkeypatch, update_check_done, *tasks):  # noqa: F811
    order = []
    scratch = Path(core.get_default_custom_nodes_path()).parent
    core.get_config()['model_download_by_agent'] = True
    monkeypatch.setattr(core, 'update_path', lambda path: order.append('ComfyUI is updated') or 'skipped')
    monkeypatch.setattr(core.unified_manager, 'unified_disable', lambda node_name, is_unknown: order.append('the task') or core.ManagedResult('disable'))
    monkeypatch.setattr(core.unified_manager, 'unified_enable', lambda cnr_id: order.append('the task') or core.ManagedResult('enable'))
    monkeypatch.setattr(core.unified_manager, 'unified_update', lambda node_name, node_ver: order.append('the task') or SimpleNamespace(
        ver='unknown', result=True, action='skip'))
    namespace = server({'task_worker', 'TaskBatch'}, core=core, logging=logging, traceback=traceback, os=os,
                       folder_paths=SimpleNamespace(__file__=str(scratch / 'folder_paths.py')),
                       get_model_path=lambda data: str(scratch / data['filename']),
                       download_url_with_agent=lambda url, path: order.append('the model is downloaded') or True,
                       manager_util=SimpleNamespace(clear_pip_cache=lambda: None), replaces_cnr_with_nightly=lambda node_id: False,
                       update_check_done=update_check_done, tasks_in_progress=set(), task_worker_lock=threading.Lock(),
                       PromptServer=SimpleNamespace(instance=SimpleNamespace(send_sync=lambda name, data: None)))
    namespace['task_batch_queue'] = deque([namespace['TaskBatch'](None, list(tasks), None)])
    queue_run = threading.Thread(target=lambda: asyncio.run(namespace['task_worker']()), daemon=True)
    queue_run.start()
    return order, queue_run


def run_the_queue_during_a_check(core, monkeypatch, *tasks):  # noqa: F811
    update_check_done = EndMark()
    order, queue_run = run_the_queue(core, monkeypatch, update_check_done, *tasks)
    update_check_done.queue_waits.wait(5)
    order.append('the check ends')
    update_check_done.set()
    queue_run.join()
    return order


def progress(total):
    return [{'status': 'in_progress', 'done_count': done, 'total_count': total} for done in range(1, total + 1)]


def done(updatable, *ui_ids):
    return {'status': 'done', 'updatable': sorted(updatable), 'ui_ids': sorted(ui_ids or ['the page'])}


@pytest.mark.parametrize('query', [{'mode': 'cache'}, {'mode': 'cache', 'skip_update': 'true'}],
                         ids=['without-skip_update', 'with-skip_update'])
def test_the_request_for_the_node_list_fetches_no_repository(core, custom_nodes, listed, fetched, query):  # noqa: F811
    pack(custom_nodes / 'ComfyUI-Foo', git_url=FOO_URL)
    pack(custom_nodes / 'ComfyUI-Bar', git_url=BAR_URL)
    handler = server({'fetch_customnode_list'}, core=core, populate_markdown=lambda row: None,
                     web=SimpleNamespace(json_response=lambda result, content_type: result))['fetch_customnode_list']

    rows = asyncio.run(handler(request(query=query)))['node_packs']

    assert {key: row['active_version'] for key, row in rows.items() if row['state'] == 'enabled'} == {
        'comfyui-foo': 'nightly', 'ComfyUI-Bar': 'unknown'}
    assert fetched == []


def test_a_check_fetches_the_enabled_git_nodepacks_of_the_list_once_its_request_is_answered(
        core, custom_nodes, listed, fetched):  # noqa: F811
    pack(custom_nodes / 'ComfyUI-Foo', git_url=FOO_URL)
    pack(custom_nodes / 'bar-clone', git_url=BAR_URL)
    pack(custom_nodes / '.disabled/ComfyUI-Bar')
    pack(custom_nodes / 'comfyui-baz', 'comfyui-baz', version='2.0.0', tracking=True)
    pack(custom_nodes / '.disabled/ComfyUI-Disabled', git_url=listed('ComfyUI-Disabled'))
    listed('ComfyUI-Invalid')
    pack(custom_nodes / 'ComfyUI-Invalid')
    pack(custom_nodes / 'ComfyUI-NotListed', git_url='https://github.com/example/ComfyUI-NotListed')
    fetched.answers.update({'ComfyUI-Foo': (True, True), 'bar-clone': (True, True)})

    data = check_for_updates(core, fetched)

    assert data['answer'] == {}
    assert data['fetched by the request'] == []
    assert data['fetched'] == ['ComfyUI-Foo', 'bar-clone']
    assert data['check'] == progress(2) + [done(['ComfyUI-Bar', 'comfyui-foo'])]


def test_check_update_keeps_paths_when_remote_reload_is_scheduled_during_listing(core, custom_nodes, listed, fetched):  # noqa: F811
    pack(custom_nodes / 'ComfyUI-Foo', git_url=FOO_URL)
    pack(custom_nodes / 'bar-clone', git_url=BAR_URL)
    fetched.answers.update({'ComfyUI-Foo': (True, True), 'bar-clone': (True, True)})
    manager = core.unified_manager
    checks = Checks(core)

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
        original_data = core.cnr_utils.get_cnr_data
        original_flag = core.flag_invalid_installation
        original_read = core.manager_util.creation_times

        async def data(*args, **kwargs):
            nonlocal cleared_during_remote
            if kwargs.get('cache_mode') is False:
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
            if threading.get_ident() != caller:
                assert thread_reached.wait(2), 'remote reload did not reach registry await'
            return original_read(paths)

        with patch.object(core.cnr_utils, 'get_cnr_data', side_effect=data), \
             patch.object(core, 'flag_invalid_installation', side_effect=flag), \
             patch.object(core.manager_util, 'creation_times', side_effect=read):
            try:
                answer = await checks.ask(request(body={'mode': 'cache', 'ui_id': 'race-page'}))
                error = None
            except KeyError as exc:
                answer = None
                error = str(exc)
            before_return = remote_reached.is_set()
            queued = sorted(checks.update_check_paths)
            await asyncio.wait_for(remote_reached.wait(), timeout=2)
            release_reload.set()
            await reload_task
        if checks.started:
            checks.started.pop()()
        return {'answer': answer, 'error': error, 'reload_cleared_maps': cleared_during_remote,
                'remote_reached_before_handler_return': before_return, 'date_reads': reads,
                'queued': queued, 'fetched': sorted(fetched), 'final_event': checks.events[-1][1] if checks.events else None}

    data = asyncio.run(scenario())

    assert data['error'] is None
    assert data['answer'] == {}
    assert data['reload_cleared_maps']
    assert not data['remote_reached_before_handler_return']
    assert data['date_reads'] == 0
    assert data['queued'] == ['ComfyUI-Bar', 'comfyui-foo']
    assert data['fetched'] == ['ComfyUI-Foo', 'bar-clone']
    assert data['final_event'] == done(['ComfyUI-Bar', 'comfyui-foo'], 'race-page')


def test_the_node_list_still_collects_installed_dates(core, custom_nodes, listed, fetched):  # noqa: F811
    pack(custom_nodes / 'ComfyUI-Foo', git_url=FOO_URL)
    pack(custom_nodes / 'bar-clone', git_url=BAR_URL)
    handler = server({'fetch_customnode_list'}, core=core, populate_markdown=lambda row: None,
                     web=SimpleNamespace(json_response=lambda result, content_type: result))['fetch_customnode_list']

    dates = Mock(side_effect=lambda paths: dict.fromkeys(paths, '2025-05-03T10:00:00+02:00'))
    with patch.object(core.manager_util, 'creation_times', dates):
        rows = asyncio.run(handler(request(query={'mode': 'cache'})))['node_packs']

    assert {key: row.get('installed_at') for key, row in rows.items() if row['state'] == 'enabled'} == {
        'comfyui-foo': '2025-05-03T10:00:00+02:00', 'ComfyUI-Bar': '2025-05-03T10:00:00+02:00'}
    assert dates.call_count == 1


@pytest.mark.parametrize('shown', ['the local mode', 'https://example.invalid/a-channel'],
                         ids=['the-local-list', 'the-list-of-another-channel'])
def test_a_check_is_of_the_list_that_the_page_shows(core, custom_nodes, listed, fetched, monkeypatch, shown):  # noqa: F811
    mode = 'cache'
    if shown == 'the local mode':
        mode = 'local'
    else:
        core.get_config()['channel_url'] = shown
        monkeypatch.setattr(core, 'valid_channels', core.valid_channels | {shown})
    listed.others[shown] = [item for item in NODE_LIST if item['title'] == 'ComfyUI-Foo']
    pack(custom_nodes / 'ComfyUI-Foo', git_url=FOO_URL)
    pack(custom_nodes / 'ComfyUI-Bar', git_url=BAR_URL)

    assert check_for_updates(core, fetched, mode=mode)['fetched'] == ['ComfyUI-Foo']


def test_a_nodepack_that_cannot_be_fetched_does_not_end_the_check(core, custom_nodes, listed, fetched):  # noqa: F811
    pack(custom_nodes / 'ComfyUI-Foo', git_url=FOO_URL)
    pack(custom_nodes / 'ComfyUI-Bar', git_url=BAR_URL)
    pack(custom_nodes / 'ComfyUI-Qux', git_url=listed('ComfyUI-Qux'))
    fetched.answers.update({'ComfyUI-Foo': (True, True), 'ComfyUI-Bar': OSError('no route to the remote')})

    data = check_for_updates(core, fetched)

    assert data['fetched'] == ['ComfyUI-Bar', 'ComfyUI-Foo', 'ComfyUI-Qux']
    assert data['check'] == progress(3) + [done(['comfyui-foo'])]


def test_a_check_of_no_nodepack_ends_with_an_empty_result(core, custom_nodes, listed, fetched):  # noqa: F811
    pack(custom_nodes / 'comfyui-baz', 'comfyui-baz', version='2.0.0', tracking=True)

    data = check_for_updates(core, fetched)

    assert data['answer'] == {}
    assert data['check'] == [done([])]


def test_a_check_that_is_asked_for_while_one_runs_starts_no_second_one(core, custom_nodes, listed, fetched):  # noqa: F811
    pack(custom_nodes / 'ComfyUI-Foo', git_url=FOO_URL)
    fetched.answers['ComfyUI-Foo'] = (True, True)
    checks = Checks(core)

    assert [checks.ask_for_a_check(ui_id='a page'), checks.ask_for_a_check(ui_id='another page')] == [{}, {}]
    assert len(checks.started) == 1
    checks.started.pop()()
    assert checks.ended() == [done(['comfyui-foo'], 'a page', 'another page')]
    checks.ask_for_a_check()
    assert len(checks.started) == 1


def test_a_check_that_is_asked_for_while_one_runs_adds_the_nodepacks_that_one_does_not_have(
        core, custom_nodes, listed, fetched):  # noqa: F811
    pack(custom_nodes / 'ComfyUI-Foo', git_url=FOO_URL)
    pack(custom_nodes / 'ComfyUI-Bar', git_url=BAR_URL)
    listed.others['the local mode'] = [item for item in NODE_LIST if item['title'] == 'ComfyUI-Foo']
    fetched.answers.update({'ComfyUI-Foo': (True, True), 'ComfyUI-Bar': (True, True)})
    checks = Checks(core)

    checks.ask_for_a_check('local', ui_id='a page')
    fetched.during_a_fetch.append(lambda: checks.ask_for_a_check(ui_id='another page'))
    checks.started.pop()()

    assert fetched == ['ComfyUI-Foo', 'ComfyUI-Bar']
    assert checks.started == []
    assert [event for name, event in checks.events] == [
        {'status': 'in_progress', 'done_count': 1, 'total_count': 2},
        {'status': 'in_progress', 'done_count': 2, 'total_count': 2},
        done(['comfyui-foo', 'ComfyUI-Bar'], 'a page', 'another page')]


def test_a_request_that_comes_when_the_check_has_had_its_last_look_is_answered_by_the_next_check(
        core, custom_nodes, listed, fetched):  # noqa: F811
    pack(custom_nodes / 'ComfyUI-Foo', git_url=FOO_URL)
    pack(custom_nodes / 'ComfyUI-Bar', git_url=BAR_URL)
    listed.others['the local mode'] = [item for item in NODE_LIST if item['title'] == 'ComfyUI-Foo']
    fetched.answers.update({'ComfyUI-Foo': (True, True), 'ComfyUI-Bar': (True, True)})
    checks = Checks(core)

    checks.ask_for_a_check('local', ui_id='a page')
    checks.update_check_lock.after_the_end.append(lambda: checks.ask_for_a_check(ui_id='another page'))
    checks.started.pop()()

    first = [event for name, event in checks.events]
    assert first == progress(1) + [done(['comfyui-foo'], 'a page')]
    assert len(checks.started) == 1
    assert not checks.update_check_done.is_set()

    del fetched[:]
    checks.started.pop()()

    assert [event for name, event in checks.events[len(first):]] == progress(2) + [
        done(['comfyui-foo', 'ComfyUI-Bar'], 'another page')]
    assert sorted(fetched) == ['ComfyUI-Bar', 'ComfyUI-Foo']


def test_a_check_is_not_of_the_requests_of_the_check_before(core, custom_nodes, listed, fetched):  # noqa: F811
    pack(custom_nodes / 'ComfyUI-Foo', git_url=FOO_URL)
    pack(custom_nodes / 'ComfyUI-Bar', git_url=BAR_URL)
    listed.others['the local mode'] = [item for item in NODE_LIST if item['title'] == 'ComfyUI-Foo']
    checks = Checks(core)

    checks.ask_for_a_check(ui_id='a page')
    checks.started.pop()()
    del fetched[:]
    checks.ask_for_a_check('local', ui_id='another page')
    checks.started.pop()()

    assert fetched == ['ComfyUI-Foo']
    assert checks.ended()[-1] == done([], 'another page')


def test_a_check_whose_thread_cannot_start_does_not_stand_in_the_way_of_the_next(core, custom_nodes, listed):  # noqa: F811
    pack(custom_nodes / 'ComfyUI-Foo', git_url=FOO_URL)
    checks = Checks(core)
    started_later = checks.thread

    def no_thread(target):
        raise RuntimeError("can't start new thread")

    checks.thread = no_thread
    with pytest.raises(RuntimeError):
        checks.ask_for_a_check()
    checks.thread = started_later
    checks.ask_for_a_check()

    assert len(checks.started) == 1


def test_a_check_that_fails_tells_the_pages_that_wait_for_it_and_does_not_hold_the_tasks_of_the_queue(
        core, custom_nodes, listed, monkeypatch):  # noqa: F811
    pack(custom_nodes / 'ComfyUI-Foo', git_url=FOO_URL)

    checks = Checks(core)
    during_the_check = [lambda: checks.ask_for_a_check(ui_id='a page that asks during the check')]

    def fails(paths, on_fetched):
        if during_the_check:
            during_the_check.pop()()
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(core, 'fetch_git_node_packs', fails)

    checks.ask_for_a_check()
    checks.update_check_lock.after_the_end.append(lambda: checks.ask_for_a_check(ui_id='a page that asks after it'))
    checks.started.pop()()

    failed = [event for name, event in checks.events]
    assert failed == [{'status': 'done', 'updatable': None, 'ui_ids': ['a page that asks during the check', 'the page']}]
    assert len(checks.started) == 1

    checks.started.pop()()
    order, queue_run = run_the_queue(core, monkeypatch, checks.update_check_done, DISABLE)
    queue_run.join(5)

    assert [event for name, event in checks.events[len(failed):]] == [
        {'status': 'done', 'updatable': None, 'ui_ids': ['a page that asks after it']}]
    assert order == ['the task']


@pytest.mark.parametrize('task', [DISABLE, ('enable', ('a-row', 'comfyui-foo')), ('update-main', ('ComfyUI-Foo', 'ComfyUI-Foo', 'unknown'))],
                         ids=['disable', 'enable', 'Update-All'])
def test_a_task_of_the_queue_waits_for_the_check_that_runs(core, custom_nodes, monkeypatch, task):  # noqa: F811
    assert run_the_queue_during_a_check(core, monkeypatch, task) == ['the check ends', 'the task']


@pytest.mark.parametrize('task, work', [
    (('install-model', ('a-model', {'name': 'a', 'url': 'https://example.invalid/a.safetensors', 'filename': 'a.safetensors'})),
     'the model is downloaded'),
    (('update-comfyui', ('comfyui', False)), 'ComfyUI is updated'),
], ids=['a-model-download', 'an-update-of-ComfyUI'])
def test_a_model_download_and_an_update_of_ComfyUI_do_not_wait_for_the_check(core, custom_nodes, monkeypatch, task, work):  # noqa: F811
    assert run_the_queue_during_a_check(core, monkeypatch, task, DISABLE) == [work, 'the check ends', 'the task']


def test_the_request_that_fetched_inside_itself_is_gone(core, custom_nodes, fetched):  # noqa: F811
    pack(custom_nodes / 'ComfyUI-Foo', git_url=FOO_URL)
    handler = server({'fetch_updates'}, web=SimpleNamespace(
        json_response=lambda data, status: (status, data['deprecated'])))['fetch_updates']

    assert asyncio.run(handler(request(query={'mode': 'cache'}))) == (410, True)
    assert fetched == []



@pytest.fixture
def origins(tmp_path, monkeypatch, listed):
    folder = tmp_path / 'origins'
    gitconfig = tmp_path / 'gitconfig'
    gitconfig.write_text(f'[url "{folder.as_posix()}/"]\n\tinsteadOf = https://github.com/example/\n[user]\n\tname = t\n\temail = t@example.invalid\n', encoding='utf-8')
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', str(gitconfig))

    def origin(name, commits=1):
        path = folder / name
        path.mkdir(parents=True)
        subprocess.run(['git', 'init', '-q', '-b', 'main'], cwd=path, check=True)
        for version in range(1, commits + 1):
            (path / '__init__.py').write_text(f'VERSION = {version}\n')
            subprocess.run(['git', 'add', '.'], cwd=path, check=True)
            subprocess.run(['git', 'commit', '-q', '-m', f'version {version}'], cwd=path, check=True)
        return listed(name)

    return origin


def install(row, name):
    return ('install', (row, f'{name}@unknown', 'default', 'cache', False, None))


def reports(reader, monkeypatch, *tasks, by_agent=True, **server_names):
    events = []
    scratch = Path(reader.get_default_custom_nodes_path()).parent
    reader.get_config()['model_download_by_agent'] = by_agent
    monkeypatch.setattr(reader, 'update_path', lambda path: 'skipped')
    no_check = threading.Event()
    no_check.set()
    namespace = server({'task_worker', 'TaskBatch', 'is_install_allowed'}, core=reader, logging=logging, traceback=traceback, os=os,
                       folder_paths=SimpleNamespace(__file__=str(scratch / 'folder_paths.py')),
                       get_model_path=lambda data: str(scratch / data['filename']), download_url_with_agent=Mock(side_effect=ConnectionRefusedError(111, 'Connection refused')),
                       manager_downloader=SimpleNamespace(HF_ENDPOINT=None),
                       manager_util=SimpleNamespace(clear_pip_cache=lambda: None), replaces_cnr_with_nightly=lambda node_id: False,
                       is_allowed_security_level=lambda level: True, update_check_done=no_check, tasks_in_progress=set(),
                       task_worker_lock=threading.Lock(), SECURITY_MESSAGE_MIDDLE_P='',
                       PromptServer=SimpleNamespace(instance=SimpleNamespace(send_sync=lambda name, data: events.append(data))))
    namespace.update(server_names)
    namespace['task_batch_queue'] = deque([namespace['TaskBatch'](None, list(tasks), None)])
    asyncio.run(namespace['task_worker']())
    return events


def ended(reader, monkeypatch, *tasks, **server_names):
    events = reports(reader, monkeypatch, *tasks, **server_names)
    done = next(event for event in events if event['status'] == 'batch-done')
    results = {**done['nodepack_result'], **done['model_result']}
    return {event['target']: [results.get(event['target']), event['restart_required']]
            for event in events if event['status'] == 'in_progress'}


MODEL = ('install-model', ('a-model', {'name': 'a', 'url': 'https://example.invalid/a.safetensors', 'filename': 'a.safetensors'}))


def test_an_ended_task_asks_for_a_restart_when_it_succeeded_or_changed_what_is_installed(
        core, custom_nodes, origins, listed, monkeypatch):  # noqa: F811
    origins('zz-ok')
    listed('zz-gone')

    result = ended(core, monkeypatch, install('ok', 'zz-ok'), install('gone', 'zz-gone'), MODEL, ('update-comfyui', ('comfyui', False)))

    assert result['ok'] == ['success', True]
    assert result['gone'][0].startswith('Install(git-clone) error[2]: https://github.com/example/zz-gone')
    assert result['gone'][1] is False
    assert result['a-model'] == ['[Errno 111] Connection refused', False]
    assert result['comfyui'] == ['skip', False]
    assert sorted(path.name for path in custom_nodes.iterdir()) == ['zz-ok']


@pytest.mark.parametrize('ok, restart', [(True, True), (False, False)], ids=['one-task-asks', 'no-task-asks'])
def test_the_end_of_a_batch_asks_for_a_restart_when_one_of_its_tasks_does(core, custom_nodes, origins, listed, monkeypatch, ok, restart):  # noqa: F811
    origins('zz-ok')
    listed('zz-gone')
    tasks = [install('ok', 'zz-ok')] * ok + [install('gone', 'zz-gone'), MODEL]

    done = next(event for event in reports(core, monkeypatch, *tasks) if event['status'] == 'batch-done')

    assert done['restart_required'] is restart


@pytest.mark.parametrize('readable', [0, 1], ids=['before-the-task', 'after-the-task'])
def test_a_failed_install_asks_for_a_restart_when_the_installed_nodepacks_cannot_be_read(core, custom_nodes, listed, monkeypatch, readable):  # noqa: F811
    listed('zz-gone')
    scans = [list(core.installed_pack_entries())] * readable + [PermissionError(13, 'Permission denied')] * 2
    monkeypatch.setattr(core, 'installed_pack_entries', Mock(side_effect=scans))

    result = ended(core, monkeypatch, install('gone', 'zz-gone'), MODEL)

    assert result['gone'][0].startswith('Install(git-clone) error[2]: https://github.com/example/zz-gone')
    assert result['gone'][1] is True
    assert result['a-model'] == ['[Errno 111] Connection refused', False]


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


@pytest.mark.parametrize('filename, writable, reason, left', [
    ('gone.safetensors', True, 'HTTP Error 404: File not found', []),
    pytest.param('a.pth', False, "[Errno 13] Permission denied: '<models>/vae_approx'", [], marks=pytest.mark.skipif(
        os.name == 'nt' or (hasattr(os, 'geteuid') and os.geteuid() == 0), reason='a folder can be written here whatever its mode, as by root or on Windows')),
    ('a.zip', True, 'File is not a zip file', ['a.zip']),
], ids=['not-found', 'folder-not-writable', 'not-a-zip'])
def test_a_model_download_that_fails_ends_with_its_reason(core, custom_nodes, monkeypatch, tmp_path, filename, writable, reason, left):  # noqa: F811
    downloader = load_functions(PACKAGE / 'common/manager_downloader.py', {'download_url_with_agent'}, {'urllib': urllib, 'os': os, 'manager_util': core.manager_util})
    served = tmp_path / 'served'
    served.mkdir()
    (served / 'a.pth').write_bytes(b'weights')
    (served / 'a.zip').write_bytes(b'not an archive')
    models = tmp_path / 'models'
    models.mkdir(mode=0o700 if writable else 0o500)
    host = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Quiet, directory=str(served)))
    threading.Thread(target=host.serve_forever, daemon=True).start()
    model = ('install-model', ('a-model', {'name': 'a', 'url': f'http://127.0.0.1:{host.server_port}/{filename}', 'filename': filename}))
    try:
        result = ended(core, monkeypatch, model, download_url_with_agent=downloader['download_url_with_agent'],
                       get_model_path=lambda data: str(models / 'vae_approx' / data['filename']))
    finally:
        host.shutdown()
        models.chmod(0o700)

    assert result['a-model'] == [reason.replace('<models>', str(models)), False]
    assert sorted(path.name for path in models.glob('vae_approx/*')) == left


class Unauthorized(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(401)
        self.end_headers()

    def log_message(self, format, *args):
        pass


@pytest.mark.parametrize('by_agent, url, login, filename, reason', [
    (True, 'https://{}@mirror.example.invalid/a.pth', 'someone:made-up-pass', 'a.pth', "nonnumeric port: 'mirror.example.invalid'"),
    (True, 'https://{}@mirror.example.invalid/a.pth', 'someone:made:up-pass', 'a.pth', "nonnumeric port: 'mirror.example.invalid'"),
    (True, 'https://{}@mirror.example.invalid/a.pth', 'someone:o', 'a.pth', "nonnumeric port: 'mirror.example.invalid'"),
    (True, 'https://{}@mirror.example.invalid/a.pth', 'someone:made%2Fup', 'a.pth', "nonnumeric port: 'mirror.example.invalid'"),
    (False, 'https://huggingface.co/example/models/resolve/main/a.pth', 'someone:made-up-pass', 'a.pth', "nonnumeric port: 'mirror.example.invalid'"),
    (False, 'example/models', 'someone:made-up-pass', '<huggingface>', None),
    (True, 'https://{}@mirror.example.invalid/a.pth', 'someone:' + 'made-up-pass' * 300, 'a.pth', "nonnumeric port: 'mirror.example.invalid'"),
    (True, 'https://[models.example.invalid/a.pth', 'someone:made-up-pass', 'a.pth', 'Invalid IPv6 URL'),
], ids=['by-the-agent', 'a-password-with-a-colon', 'a-short-password', 'a-quoted-password', 'through-the-hf-endpoint',
        'a-repository-through-the-hf-endpoint', 'a-long-password', 'an-address-that-is-not-an-address'])
def test_the_reason_of_a_failed_download_is_its_message_without_the_user_and_the_password_of_its_address(
        core, custom_nodes, monkeypatch, tmp_path, by_agent, url, login, filename, reason):  # noqa: F811
    spec = importlib.util.spec_from_file_location('comfyui_manager.common._manager_downloader', PACKAGE / 'common/manager_downloader.py')
    downloader = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(downloader)
    host = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Unauthorized)
    threading.Thread(target=host.serve_forever, daemon=True).start()
    endpoint = f'http://{login}@127.0.0.1:{host.server_port}' if filename == '<huggingface>' else f'https://{login}@mirror.example.invalid'
    monkeypatch.setattr(downloader, 'aria2', None)
    monkeypatch.setattr(downloader, 'HF_ENDPOINT', endpoint)
    monkeypatch.setattr(huggingface_hub.constants, 'ENDPOINT', endpoint)
    model = ('install-model', ('a-model', {'name': 'a', 'url': url.format(login), 'filename': filename}))
    try:
        result = ended(core, monkeypatch, model, by_agent=by_agent, manager_downloader=downloader, download_url=downloader.download_url,
                       download_url_with_agent=downloader.download_url_with_agent, get_model_dir=lambda data, make: str(tmp_path / 'models'),
                       get_model_path=lambda data: str(tmp_path / 'models' / data['filename']))
    finally:
        host.shutdown()

    said = result['a-model'][0]
    assert [part for part in login.replace('%2F', '/').split(':') if len(part) > 1 and part in said] == [], said
    assert said == (reason or said)


def a_clone_of_comfyui(tmp_path):
    origin, comfyui = tmp_path / 'origin', tmp_path / 'ComfyUI'
    subprocess.run(['git', 'init', '-q', '-b', 'master', str(origin)], check=True)
    subprocess.run(['git', '-c', 'user.name=test', '-c', 'user.email=test@example.invalid', 'commit', '-q', '--allow-empty', '-m', 'ComfyUI'],
                   cwd=origin, check=True)
    subprocess.run(['git', 'clone', '-q', str(origin), str(comfyui)], check=True)
    return comfyui


def a_clone_whose_origin_is_gone(tmp_path):
    comfyui = a_clone_of_comfyui(tmp_path)
    subprocess.run(['git', 'remote', 'set-url', 'origin', 'gone'], cwd=comfyui, check=True)
    return comfyui


def a_folder(tmp_path):
    (tmp_path / 'ComfyUI').mkdir()
    return tmp_path / 'ComfyUI'


@pytest.mark.parametrize('stable, comfyui, reason', [
    (True, a_clone_of_comfyui, 'No version tag of ComfyUI was found'),
    (True, a_clone_whose_origin_is_gone, "fatal: 'gone' does not appear to be a git repository"),
    (False, a_clone_whose_origin_is_gone, "fatal: 'gone' does not appear to be a git repository"),
    (False, a_clone_of_comfyui, 'skip'),
    (False, a_folder, 'Not a git repository'),
], ids=['stable-without-a-tag', 'stable-fetch-fails', 'nightly-fetch-fails', 'nightly-up-to-date', 'nightly-not-a-clone'])
def test_an_update_of_comfyui_that_fails_has_the_reason_as_its_result(core, custom_nodes, tmp_path, monkeypatch, stable, comfyui, reason):  # noqa: F811
    monkeypatch.setenv('LC_ALL', 'C')
    comfyui = comfyui(tmp_path)
    events = []
    namespace = server({'task_worker', 'TaskBatch'}, core=core, logging=logging, traceback=traceback, os=os,
                       folder_paths=SimpleNamespace(__file__=str(comfyui / 'folder_paths.py')), tasks_in_progress=set(),
                       task_worker_lock=threading.Lock(),
                       PromptServer=SimpleNamespace(instance=SimpleNamespace(send_sync=lambda name, data: events.append(data))))
    namespace['task_batch_queue'] = deque([namespace['TaskBatch'](None, [('update-comfyui', ('comfyui', stable))], None)])
    asyncio.run(namespace['task_worker']())

    assert next(event for event in events if event['status'] == 'batch-done')['nodepack_result'] == {'comfyui': reason}


def test_the_list_of_versions_of_comfyui_is_what_is_local_when_the_fetch_fails(core, custom_nodes, tmp_path, monkeypatch, caplog):  # noqa: F811
    monkeypatch.setenv('LC_ALL', 'C')
    comfyui = a_clone_whose_origin_is_gone(tmp_path)
    subprocess.run(['git', 'tag', 'v0.0.1'], cwd=comfyui, check=True)
    monkeypatch.setattr(core.context, 'comfy_path', str(comfyui))
    handler = server({'comfyui_versions'}, core=core, git=core.git, context=core.context, logging=logging,
                     web=SimpleNamespace(json_response=lambda body, status, content_type: body))['comfyui_versions']

    assert asyncio.run(handler(request())) == {'versions': ['nightly', 'v0.0.1'], 'current': 'v0.0.1'}
    assert "[ComfyUI-Manager] Failed to fetch ComfyUI: fatal: 'gone' does not appear to be a git repository" in caplog.text


def test_an_update_of_comfyui_that_fails_without_a_word_has_the_terminal_log_as_its_reason(core, custom_nodes, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(core, 'update_path', Mock(side_effect=TimeoutError()))
    events = []
    namespace = server({'task_worker', 'TaskBatch'}, core=core, logging=logging, traceback=traceback, os=os,
                       folder_paths=SimpleNamespace(__file__=str(tmp_path / 'folder_paths.py')), tasks_in_progress=set(),
                       task_worker_lock=threading.Lock(),
                       PromptServer=SimpleNamespace(instance=SimpleNamespace(send_sync=lambda name, data: events.append(data))))
    namespace['task_batch_queue'] = deque([namespace['TaskBatch'](None, [('update-comfyui', ('comfyui', False))], None)])
    asyncio.run(namespace['task_worker']())

    assert next(event for event in events if event['status'] == 'batch-done')['nodepack_result'] == {'comfyui': 'The terminal log has the reason.'}


def test_a_failed_install_that_left_its_clone_asks_for_a_restart(core, custom_nodes, origins, monkeypatch):  # noqa: F811
    origins('zz-deps')
    core.unified_manager.execute_install_script = Mock(return_value=False)

    assert ended(core, monkeypatch, install('deps', 'zz-deps')) == {
        'deps': ['Failed to execute install script: https://github.com/example/zz-deps', True]}
    assert sorted(path.name for path in custom_nodes.iterdir()) == ['zz-deps']


@pytest.mark.parametrize('scripts, result', [(True, 'success'), (False, 'Failed to execute install script: https://github.com/example/zz-upd')],
                         ids=['it-succeeded', 'its-install-script-failed-after-the-pull'])
def test_an_update_that_moved_the_commit_asks_for_a_restart(core, custom_nodes, origins, monkeypatch, scripts, result):  # noqa: F811
    url = origins('zz-upd', commits=2)
    subprocess.run(['git', 'clone', '-q', url, str(custom_nodes / 'zz-upd')], check=True)
    subprocess.run(['git', 'reset', '-q', '--hard', 'HEAD~1'], cwd=custom_nodes / 'zz-upd', check=True)
    before = core.git_utils.get_commit_hash(str(custom_nodes / 'zz-upd'))
    core.unified_manager.execute_install_script = Mock(return_value=scripts)

    assert ended(core, monkeypatch, ('update', ('upd', 'zz-upd', 'unknown'))) == {'upd': [result, True]}
    assert core.git_utils.get_commit_hash(str(custom_nodes / 'zz-upd')) != before


def test_an_update_with_nothing_to_do_asks_for_no_restart(core, custom_nodes, origins, monkeypatch):  # noqa: F811
    subprocess.run(['git', 'clone', '-q', origins('zz-tip'), str(custom_nodes / 'zz-tip')], check=True)

    assert ended(core, monkeypatch, ('update', ('tip', 'zz-tip', 'unknown'))) == {'tip': ['skip', False]}


def test_an_update_of_a_detached_clone_that_says_skip_asks_for_a_restart(core, custom_nodes, origins, monkeypatch):  # noqa: F811
    subprocess.run(['git', 'clone', '-q', origins('zz-snap', commits=2), str(custom_nodes / 'zz-snap')], check=True)
    subprocess.run(['git', 'checkout', '-q', '--detach', 'HEAD~1'], cwd=custom_nodes / 'zz-snap', check=True)
    assert (custom_nodes / 'zz-snap/__init__.py').read_text() == 'VERSION = 1\n'

    assert ended(core, monkeypatch, ('update', ('snap', 'zz-snap', 'unknown'))) == {'snap': ['skip', True]}
    assert (custom_nodes / 'zz-snap/__init__.py').read_text() == 'VERSION = 2\n'


def test_a_failed_install_that_left_a_folder_without_git_or_tracking_asks_for_a_restart(core, custom_nodes, monkeypatch):  # noqa: F811
    registry_api(monkeypatch, core)

    def fails_midway(archive, to):
        Path(to, 'half_written.py').write_text('')
        raise OSError(28, 'No space left on device')

    monkeypatch.setattr(core.manager_util, 'extract_package_as_zip', fails_midway)
    scheduled = cannot_delete(monkeypatch, core, lambda path: path == str(custom_nodes / 'comfyui-foo'))

    result = ended(core, monkeypatch, ('install', ('row', 'comfyui-foo@1.0.1', 'default', 'cache', False, None)))

    assert result['row'][0].startswith('Failed to extract archive: comfyui-foo@1.0.1: [Errno 28] No space left on device')
    assert result['row'][1] is True
    assert [command[0] for command in scheduled] == ['#LAZY-DELETE-NODEPACK']
    assert sorted(path.name for path in (custom_nodes / 'comfyui-foo').iterdir()) == ['half_written.py']
    assert core.get_installed_node_packs()['comfyui-foo'] == {
        'ver': 'unknown', 'cnr_id': 'comfyui-foo', 'aux_id': None, 'enabled': True, 'invalid_installation': True}


def test_a_fix_that_succeeded_asks_for_a_restart_though_the_folders_did_not_change(core, custom_nodes, origins, monkeypatch):  # noqa: F811
    subprocess.run(['git', 'clone', '-q', origins('zz-fix'), str(custom_nodes / 'zz-fix')], check=True)

    assert ended(core, monkeypatch, ('fix', ('fix', 'zz-fix', 'unknown'))) == {'fix': ['success', True]}



def under(root, name):
    return sorted(path.relative_to(root).as_posix() for path in root.glob(f'**/{name}*'))


@pytest.mark.parametrize('kind', ['disable', 'enable', 'enable-by-install', 'uninstall'])
def test_a_disable_enable_or_uninstall_that_succeeded_asks_for_a_restart(core, custom_nodes, origins, monkeypatch, kind):  # noqa: F811
    folder = custom_nodes / ('.disabled/zz-pack' if kind.startswith('enable') else 'zz-pack')
    subprocess.run(['git', 'clone', '-q', origins('zz-pack'), str(folder)], check=True)
    task = {'disable': ('disable', ('row', 'zz-pack', True)), 'uninstall': ('uninstall', ('row', 'zz-pack', True)),
            'enable': ('enable', ('row', 'zz-pack')), 'enable-by-install': install('row', 'zz-pack')}[kind]

    assert ended(core, monkeypatch, task) == {'row': ['success', True]}
    assert under(custom_nodes, 'zz-pack') == {'disable': ['.disabled/zz-pack'], 'uninstall': []}.get(kind, ['zz-pack'])


def test_a_failed_disable_that_moved_nothing_asks_for_no_restart(core, custom_nodes, origins, monkeypatch):  # noqa: F811
    subprocess.run(['git', 'clone', '-q', origins('zz-pack'), str(custom_nodes / 'zz-pack')], check=True)
    (custom_nodes / '.disabled/zz-pack').mkdir(parents=True)

    assert ended(core, monkeypatch, ('disable', ('row', 'zz-pack', True))) == {'row': ["Failed to disable: 'zz-pack'", False]}
    assert under(custom_nodes, 'zz-pack') == ['.disabled/zz-pack', 'zz-pack']


def test_a_failed_enable_that_moved_nothing_asks_for_no_restart(core, custom_nodes, origins, monkeypatch):  # noqa: F811
    subprocess.run(['git', 'clone', '-q', origins('zz-pack'), str(custom_nodes / '.disabled/zz-pack')], check=True)

    assert ended(core, monkeypatch, ('enable', ('row', 'zz-pack')), replaces_cnr_with_nightly=lambda node_id: True,
                 is_allowed_security_level=lambda level: level != 'middle+') == {'row': ['failed', False]}
    assert under(custom_nodes, 'zz-pack') == ['.disabled/zz-pack']


half_done_move = pytest.mark.skipif(os.name == 'nt' or sys.platform == 'darwin' or (hasattr(os, 'geteuid') and os.geteuid() == 0),
                                    reason='needs a folder that a move copies and then cannot delete')


@half_done_move
def test_a_failed_enable_that_moved_a_folder_asks_for_a_restart(core, custom_nodes, monkeypatch):  # noqa: F811
    pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', version='1.0.1', tracking=True)
    nightly = pack(custom_nodes / '.disabled/comfyui-foo@nightly', git_url=FOO_URL)
    nightly.chmod(0o555)  # its move out of .disabled is refused, and so is the deletion of its files after the copy

    result = ended(core, monkeypatch, ('install', ('row', 'comfyui-foo@nightly', 'default', 'cache', False, FOO_URL)))

    assert result['row'][0] != 'success'
    assert result['row'][1] is True
    assert under(custom_nodes, 'comfyui-foo') == ['.disabled/comfyui-foo@1_0_1', '.disabled/comfyui-foo@nightly', 'comfyui-foo']


@half_done_move
def test_a_failed_enable_that_left_the_folder_in_both_places_asks_for_a_restart(core, custom_nodes, origins, monkeypatch):  # noqa: F811
    disabled = custom_nodes / '.disabled/zz-pack'
    subprocess.run(['git', 'clone', '-q', origins('zz-pack'), str(disabled)], check=True)
    for folder in [disabled, *disabled.rglob('*')]:
        if folder.is_dir():
            folder.chmod(0o555)  # its move out of .disabled is refused, and after the copy none of its files can be deleted

    try:
        result = ended(core, monkeypatch, ('enable', ('row', 'zz-pack')))
    finally:
        for folder in custom_nodes.rglob('*'):  # the copy has the modes of its source
            if folder.is_dir():
                folder.chmod(0o755)

    assert result['row'][0] != 'success'
    assert result['row'][1] is True
    assert under(custom_nodes, 'zz-pack') == ['.disabled/zz-pack', 'zz-pack']


def test_a_failed_fix_asks_for_a_restart(core, custom_nodes, origins, monkeypatch):  # noqa: F811
    subprocess.run(['git', 'clone', '-q', origins('zz-fix'), str(custom_nodes / 'zz-fix')], check=True)
    core.unified_manager.execute_install_script = Mock(return_value=False)

    assert ended(core, monkeypatch, ('fix', ('fix', 'zz-fix', 'unknown'))) == {'fix': ["An error occurred while fixing 'zz-fix@unknown'.", True]}


def test_a_failed_uninstall_that_deleted_nothing_asks_for_a_restart(core, custom_nodes, origins, monkeypatch):  # noqa: F811
    subprocess.run(['git', 'clone', '-q', origins('zz-pack'), str(custom_nodes / 'zz-pack')], check=True)

    def locked(path):
        raise PermissionError(13, 'Permission denied', path)

    monkeypatch.setattr(core, 'rmtree', locked)

    assert ended(core, monkeypatch, ('uninstall', ('row', 'zz-pack', True))) == {'row': ["An error occurred while uninstalling 'zz-pack'.", True]}
    assert (custom_nodes / 'zz-pack/__init__.py').exists()


def test_a_failed_update_that_changed_nothing_asks_for_no_restart(core, custom_nodes, origins, monkeypatch):  # noqa: F811
    subprocess.run(['git', 'clone', '-q', origins('zz-local'), str(custom_nodes / 'zz-local')], check=True)
    subprocess.run(['git', 'checkout', '-q', '-b', 'zz-local-work'], cwd=custom_nodes / 'zz-local', check=True)
    before = core.git_utils.get_commit_hash(str(custom_nodes / 'zz-local'))

    assert ended(core, monkeypatch, ('update', ('row', 'zz-local', 'unknown'))) == {'row': ['Not updatable branch: zz-local-work', False]}
    assert core.git_utils.get_commit_hash(str(custom_nodes / 'zz-local')) == before


def test_an_install_of_a_nodepack_that_is_already_installed_asks_for_a_restart_as_before(core, custom_nodes, origins, monkeypatch):  # noqa: F811
    subprocess.run(['git', 'clone', '-q', origins('zz-pack'), str(custom_nodes / 'zz-pack')], check=True)

    assert ended(core, monkeypatch, install('row', 'zz-pack')) == {'row': ['success', True]}


@pytest.fixture
def a_nodepack_whose_origin_is_gone(core, custom_nodes, origins, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv('LC_ALL', 'C')

    def clone(commits_the_last_fetch_is_ahead=0):
        url = origins('zz-gone', commits=1 + commits_the_last_fetch_is_ahead)
        subprocess.run(['git', 'clone', '-q', url, str(custom_nodes / 'zz-gone')], check=True)
        subprocess.run(['git', 'reset', '-q', '--hard', f'HEAD~{commits_the_last_fetch_is_ahead}'], cwd=custom_nodes / 'zz-gone', check=True)
        (tmp_path / 'origins/zz-gone').rename(tmp_path / 'origins/zz-moved')
        before = core.git_utils.get_commit_hash(str(custom_nodes / 'zz-gone'))

        def nothing_moved():
            branches = subprocess.run(['git', 'branch', '--format=%(refname:short)'], cwd=custom_nodes / 'zz-gone',
                                      capture_output=True, text=True, check=True).stdout.split()
            return core.git_utils.get_commit_hash(str(custom_nodes / 'zz-gone')) == before and branches == ['main']

        return nothing_moved

    return clone


def git_says_the_origin_is_gone(custom_nodes, tmp_path):  # noqa: F811
    return f"Failed to fetch: {custom_nodes / 'zz-gone'} / fatal: '{(tmp_path / 'origins').as_posix()}/zz-gone' does not appear to be a git repository"


@pytest.mark.parametrize('ahead', [0, 1], ids=['last-fetch-at-the-commit', 'last-fetch-ahead-of-the-commit'])
@pytest.mark.parametrize('kind', ['update', 'update-main'], ids=['update-of-a-row', 'update-all'])
def test_an_update_of_a_nodepack_whose_fetch_fails_has_the_message_of_git_as_its_result(
        core, custom_nodes, a_nodepack_whose_origin_is_gone, tmp_path, monkeypatch, ahead, kind):  # noqa: F811
    nothing_moved = a_nodepack_whose_origin_is_gone(ahead)

    row = ended(core, monkeypatch, (kind, ('row', 'zz-gone', 'unknown')))['row'][0]

    reason = git_says_the_origin_is_gone(custom_nodes, tmp_path)
    assert row == (reason if kind == 'update' else {'url': 'https://github.com/example/zz-gone', 'title': 'zz-gone', 'msg': reason})
    assert nothing_moved()
    assert core.unified_manager.execute_install_script.call_count == 0


def test_an_update_of_a_nodepack_whose_fetch_fails_again_after_safe_directory_has_the_message_of_git_of_the_second_fetch(
        core, custom_nodes, a_nodepack_whose_origin_is_gone, tmp_path, monkeypatch):  # noqa: F811
    nothing_moved = a_nodepack_whose_origin_is_gone()
    fetch = core.git.Remote.fetch

    def dubious_once(remote, *args, **kwargs):
        monkeypatch.setattr(core.git.Remote, 'fetch', fetch)
        raise core.git.GitCommandError(['git', 'fetch'], 128, "fatal: detected dubious ownership in repository at 'zz-gone'")

    monkeypatch.setattr(core.git.Remote, 'fetch', dubious_once)

    assert ended(core, monkeypatch, ('update', ('row', 'zz-gone', 'unknown'))) == {'row': [git_says_the_origin_is_gone(custom_nodes, tmp_path), False]}
    assert subprocess.run(['git', 'config', '--global', '--get-all', 'safe.directory'], capture_output=True, text=True).stdout.splitlines() == [
        (custom_nodes / 'zz-gone').as_posix()]
    assert nothing_moved()
    assert core.unified_manager.execute_install_script.call_count == 0


@pytest.mark.parametrize('ahead', [0, 1], ids=['last-fetch-at-the-commit', 'last-fetch-ahead-of-the-commit'])
def test_an_update_of_a_row_whose_fetch_fails_asks_for_no_restart(core, custom_nodes, a_nodepack_whose_origin_is_gone, monkeypatch, ahead):  # noqa: F811
    nothing_moved = a_nodepack_whose_origin_is_gone(ahead)

    events = reports(core, monkeypatch, ('update', ('row', 'zz-gone', 'unknown')))

    assert [event['restart_required'] for event in events if 'restart_required' in event] == [False, False]
    assert nothing_moved()
