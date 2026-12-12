import json

import pytest

from test_check_update_server import ON_DISK, run

RESERVED = '''
from aiohttp import web

def reserved_file():
    path = pathlib.Path(core.manager_startup_script_path) / 'reserved-actions.json'
    return json.loads(path.read_text()) if path.exists() else None

def everything():
    return sorted(path.relative_to(nodes).as_posix() for path in nodes.rglob('*'))

def server_sync(name):
    path = pathlib.Path(core.__file__).with_name('manager_server.py')
    found = [node for node in ast.parse(path.read_text(encoding='utf-8')).body if isinstance(node, ast.FunctionDef) and node.name == name]
    namespace = {'web': web}
    exec(compile(ast.Module(found, []), str(path), 'exec'), namespace)
    return namespace[name]

levels = []

def route(name, body=None, content_type='application/json', allowed=True, **namespace):
    async def read():
        return body

    handler = server_function(
        name, core=core, web=web, json=json, _reject_non_json_content_type=server_sync('_reject_non_json_content_type'),
        is_allowed_security_level=lambda level: levels.append(level) or allowed,
        security_403_response=lambda: web.json_response({'error': 'security_level'}, status=403),
        SECURITY_MESSAGE_MIDDLE_OR_BELOW='', **namespace)
    response = asyncio.run(handler(SimpleNamespace(json=read, content_type=content_type)))
    return [response.status, json.loads(response.text) if response.content_type == 'application/json' else response.text]

def a_queue(*tasks):
    before = everything()
    events = reports(*tasks)
    done = events[-1]
    return {'answers': {event['target']: done['nodepack_result'][event['target']]
                        for event in events if event['status'] == 'in_progress'},
            'restart': done['restart_required'], 'reserved': reserved_file(), 'unchanged': everything() == before}

def actions():
    return [[x['key'], x['kind']] for x in (reserved_file() or {'actions': []})['actions']]
'''


def reserve(body):
    return run(ON_DISK + RESERVED + body)


def one(key, kind, params):
    return {'version': 1, 'actions': [{'key': key, 'kind': kind, 'params': params}]}


ROW = 'default', 'cache'
CHANNEL = {'channel': 'default', 'mode': 'cache'}

KINDS = {
    'install of a registry version': (
        "registry_api()",
        ('install', ('row', 'comfyui-foo@1.0.1', *ROW, False, None)),
        one('comfyui-foo', 'install', {'id': 'comfyui-foo', 'version': '1.0.1', **CHANNEL, 'repo_url': None, 'skip_post_install': False})),
    'install of the nightly': (
        "",
        ('install', ('row', 'comfyui-foo@nightly', *ROW, False, 'https://github.com/example/ComfyUI-Foo')),
        one('comfyui-foo', 'install', {'id': 'comfyui-foo', 'version': 'nightly', **CHANNEL, 'repo_url': 'https://github.com/example/ComfyUI-Foo',
                                       'skip_post_install': False})),
    'install of an unknown nodepack': (
        "",
        ('install', ('row', 'ComfyUI-Bar@unknown', *ROW, False, None)),
        one('ComfyUI-Bar', 'install', {'id': 'ComfyUI-Bar', 'version': 'unknown', **CHANNEL, 'repo_url': 'https://github.com/example/ComfyUI-Bar',
                                       'skip_post_install': False})),
    'reinstall': (
        "registry_api(); pack('comfyui-foo', 'comfyui-foo', tracking=True)",
        ('reinstall', ('row', 'comfyui-foo@1.0.1', *ROW, False, None)),
        one('comfyui-foo', 'reinstall', {'id': 'comfyui-foo', 'version': '1.0.1', **CHANNEL, 'repo_url': None})),
    'uninstall': (
        "pack('comfyui-foo', 'comfyui-foo', tracking=True)",
        ('uninstall', ('row', 'comfyui-foo', False)),
        one('comfyui-foo', 'uninstall', {'id': 'comfyui-foo', 'is_unknown': False})),
    'update of a registry version': (
        "registry_api(); pack('comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=True)",
        ('update', ('row', 'comfyui-foo', '1.0.0')),
        one('comfyui-foo', 'update', {'id': 'comfyui-foo', 'version': '1.0.0'})),
    'update of the nightly': (
        "pack('comfyui-foo', git_url=FOO_URL)",
        ('update', ('row', 'comfyui-foo', 'nightly')),
        one('comfyui-foo', 'update', {'id': 'comfyui-foo', 'version': 'nightly'})),
    'fix': (
        "pack('ComfyUI-Bar', git_url=BAR_URL)",
        ('fix', ('row', 'ComfyUI-Bar', 'unknown')),
        one('ComfyUI-Bar', 'fix', {'id': 'ComfyUI-Bar', 'version': 'unknown'})),
    'disable': (
        "pack('comfyui-foo', 'comfyui-foo', tracking=True)",
        ('disable', ('row', 'comfyui-foo', False)),
        one('comfyui-foo', 'disable', {'id': 'comfyui-foo', 'is_unknown': False})),
    'enable of an unknown nodepack': (
        "pack('.disabled/ComfyUI-Bar', git_url=BAR_URL)",
        ('install', ('row', 'ComfyUI-Bar@unknown', *ROW, True, None)),
        one('ComfyUI-Bar', 'enable', {'id': 'ComfyUI-Bar', 'version': 'unknown'})),
}


@pytest.mark.parametrize('kind', KINDS)
def test_each_kind_of_action_is_reserved_and_changes_no_folder(kind):
    setup, task, reserved = KINDS[kind]
    data = reserve(f'''
{setup}
reload()
emit({{**a_queue({task!r}), 'downloaded': bool(getattr(core.manager_downloader.download_url, 'called', False))}})
''')
    assert data == {'answers': {'row': 'success'}, 'restart': True, 'reserved': reserved, 'unchanged': True, 'downloaded': False}


def test_an_action_that_the_present_state_makes_a_no_op_is_answered_as_a_skip_and_reserves_nothing():
    data = reserve('''
pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
emit(a_queue(('install', ('installed', 'comfyui-foo@1.0.1', *ROW, False, None)), ('uninstall', ('absent', 'ComfyUI-Bar', True)),
             ('disable', ('disabled', 'ComfyUI-Bar', True))))
'''.replace('ROW', repr(ROW)))
    assert data == {'answers': {'installed': 'skip', 'absent': 'skip', 'disabled': 'skip'},
                    'restart': False, 'reserved': None, 'unchanged': True}


@pytest.mark.parametrize('reserved, asked', [
    (('disable', ('row', 'comfyui-foo', False)), ('install', ('again', 'comfyui-foo@1.0.1', 'default', 'cache', True, None))),
    (('install', ('row', 'comfyui-foo@1.0.1', 'default', 'cache', False, None)), ('uninstall', ('again', 'comfyui-foo', False))),
    (('uninstall', ('row', 'comfyui-foo', False)), ('install', ('again', 'comfyui-foo@1.0.1', 'default', 'cache', False, None))),
], ids=['enable of a nodepack whose disable is reserved', 'uninstall of a nodepack whose install is reserved',
        'install of the installed version of a nodepack whose uninstall is reserved'])
def test_an_action_that_asks_for_the_present_state_cancels_the_reservation(reserved, asked):
    data = reserve(f'''
registry_api()
if {reserved[0]!r} != 'install':
    pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
emit(a_queue({reserved!r}, {asked!r}))
''')
    assert data['answers'] == {'row': 'success', 'again': 'skip'}
    assert (data['restart'], data['reserved']) == (False, None)


def test_a_later_action_replaces_the_reserved_one_and_is_carried_out_in_its_order():
    data = reserve('''
pack('comfyui-foo', 'comfyui-foo', tracking=True)
pack('ComfyUI-Bar', git_url=BAR_URL)
reload()
emit(a_queue(('uninstall', ('foo', 'comfyui-foo', False)), ('disable', ('bar', 'ComfyUI-Bar', True)),
             ('disable', ('foo again', 'comfyui-foo', False))))
''')
    assert data['answers'] == {'foo': 'success', 'bar': 'success', 'foo again': 'success'}
    assert [[x['key'], x['kind']] for x in data['reserved']['actions']] == [['ComfyUI-Bar', 'disable'], ['comfyui-foo', 'disable']]
    assert data['unchanged'] is True


def test_a_refused_request_keeps_the_reserved_action():
    data = reserve('''
registry_api(status='NodeVersionStatusFlagged')
pack('comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=True)
reload()
emit(a_queue(('disable', ('row', 'comfyui-foo', False)), ('install', ('again', 'comfyui-foo@1.0.1', 'default', 'cache', False, None))))
''')
    assert data['answers']['again'] == core_flagged_error()
    assert [[x['key'], x['kind']] for x in data['reserved']['actions']] == [['comfyui-foo', 'disable']]


def core_flagged_error():
    from manager_test_utils import load_manager_util
    return load_manager_util().FLAGGED_NODEPACK_INSTALL_ERROR


def test_the_reserved_actions_that_no_start_carried_out_are_loaded_with_the_core():
    data = reserve('''
startup = pathlib.Path(core.manager_startup_script_path)
(startup / 'reserved-actions.json').write_text(json.dumps({'version': 1, 'actions': [
    {'key': 'comfyui-foo', 'kind': 'update', 'params': {'id': 'comfyui-foo', 'version': '1.0.0'}},
    {'key': 'ComfyUI-Bar', 'kind': 'uninstall', 'params': {'id': 'ComfyUI-Bar', 'is_unknown': True}}]}))
core.update_user_directory(tmp)
loaded = core.reserved_actions_view()
core.cancel_reserved_action('comfyui-foo')
after_one = actions()
core.cancel_reserved_action('ComfyUI-Bar')
emit({'loaded': loaded, 'after one cancel': after_one, 'after the last': reserved_file()})
''')
    assert data == {'loaded': {'comfyui-foo': {'kind': 'update', 'version': None}, 'ComfyUI-Bar': {'kind': 'uninstall', 'version': None}},
                    'after one cancel': [['ComfyUI-Bar', 'uninstall']], 'after the last': None}


def test_a_reservation_file_that_cannot_be_read_is_dropped_with_an_error():
    data = reserve('''
(pathlib.Path(core.manager_startup_script_path) / 'reserved-actions.json').write_text('{"version": 2, "actions": []}')
errors = []
logging.error = errors.append
core.update_user_directory(tmp)
emit({'loaded': core.reserved_actions_view(), 'errors': len(errors)})
''')
    assert data == {'loaded': {}, 'errors': 1}


def test_the_reserved_route_answers_what_is_reserved_and_what_the_last_start_reported():
    data = reserve('''
registry_api()
pack('ComfyUI-Bar', git_url=BAR_URL)
reload()
reports(('install', ('foo', 'comfyui-foo@1.0.1', 'default', 'cache', False, None)), ('disable', ('bar', 'ComfyUI-Bar', True)))
before = route('get_reserved_actions')
(pathlib.Path(core.manager_files_path) / 'reserved-actions-result.json').write_text(json.dumps({'applied_at': '2026-12-09T10:00:00+00:00',
    'results': {'comfyui-baz': {'kind': 'install', 'status': 'error', 'msg': 'not available node: comfyui-baz@9.0.0'}}}))
emit({'before a start': before, 'after a start': route('get_reserved_actions')})
''')
    reserved = {'comfyui-foo': {'kind': 'install', 'version': '1.0.1'}, 'ComfyUI-Bar': {'kind': 'disable', 'version': None}}
    assert data == {'before a start': [200, {'reserved': reserved, 'last_result': {}, 'last_applied_at': None}],
                    'after a start': [200, {'reserved': reserved, 'last_result': {
                        'comfyui-baz': {'kind': 'install', 'status': 'error', 'msg': 'not available node: comfyui-baz@9.0.0'}},
                        'last_applied_at': '2026-12-09T10:00:00+00:00'}]}


def test_the_cancel_route_removes_one_reservation():
    data = reserve('''
pack('comfyui-foo', 'comfyui-foo', tracking=True)
pack('ComfyUI-Bar', git_url=BAR_URL)
reload()
reports(('uninstall', ('foo', 'comfyui-foo', False)), ('disable', ('bar', 'ComfyUI-Bar', True)))
emit({'cancel': route('cancel_reserved_action', {'id': 'comfyui-foo'}), 'levels': levels,
      'again': route('cancel_reserved_action', {'id': 'comfyui-foo'}), 'file': actions(), 'unchanged': everything()})
''')
    assert data['cancel'] == [200, {'reserved': {'ComfyUI-Bar': {'kind': 'disable', 'version': None}}}]
    assert data['levels'] == ['middle', 'middle']
    assert data['again'] == [404, "No action is scheduled for 'comfyui-foo'"]
    assert data['file'] == [['ComfyUI-Bar', 'disable']]


@pytest.mark.parametrize('request_args, answer', [
    ("{'id': 7}", [400, "Invalid request body: expected JSON object with an 'id' field"]),
    ("['comfyui-foo']", [400, "Invalid request body: expected JSON object with an 'id' field"]),
    ("{'id': 'comfyui-foo'}, content_type='text/plain'", [400, 'Invalid Content-Type for this endpoint. Use application/json.']),
    ("{'id': 'comfyui-foo'}, allowed=False", [403, {'error': 'security_level'}]),
], ids=['an id that is not a text', 'a body that is not an object', 'a body that is not json', 'a security level that does not allow it'])
def test_the_cancel_route_refuses_a_request_and_keeps_the_reservation(request_args, answer):
    data = reserve(f'''
pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
reports(('uninstall', ('foo', 'comfyui-foo', False)))
emit({{'answer': route('cancel_reserved_action', {request_args}), 'file': actions()}})
''')
    assert data == {'answer': answer, 'file': [['comfyui-foo', 'uninstall']]}


def test_the_rows_of_the_node_list_carry_their_reservation():
    data = reserve('''
registry_api()
pack('ComfyUI-Bar', git_url=BAR_URL)
reload()
reports(('install', ('foo', 'comfyui-foo@1.0.1', 'default', 'cache', False, None)), ('disable', ('bar', 'ComfyUI-Bar', True)))
emit({key: row.get('reserved') for key, row in node_list({'mode': 'cache'}).items()})
''')
    assert data == {'comfyui-foo': {'kind': 'install', 'version': '1.0.1'}, 'ComfyUI-Bar': {'kind': 'disable', 'version': None},
                    'comfyui-baz': None}


def test_update_all_keeps_the_action_that_is_reserved_for_a_nodepack():
    data = reserve('''
pack('comfyui-foo', 'comfyui-foo', tracking=True)
pack('ComfyUI-Bar', git_url=BAR_URL)
pack('ComfyUI-Qux', git_url=listed('ComfyUI-Qux'))
reload()
reports(('disable', ('bar', 'ComfyUI-Bar', True)), ('uninstall', ('foo', 'comfyui-foo', False)))
emit({'queued': run_update_all(), 'file': actions()})
''')
    assert data == {'queued': ['ComfyUI-Qux'], 'file': [['ComfyUI-Bar', 'disable'], ['comfyui-foo', 'uninstall']]}


def install_by_git_url(url):
    return f"route('install_custom_node_git_url', {{'url': {url!r}}}, is_dedicated_install_allowed=lambda flag, listen: True, " \
           "args=SimpleNamespace(listen='127.0.0.1'), SECURITY_MESSAGE_FLAG_GIT_URL='')"


@pytest.mark.parametrize('url, answer, reserved', [
    ('https://github.com/example/ComfyUI-Foo', 200,
     [['comfyui-foo', 'install', {'id': 'comfyui-foo', 'version': 'nightly', **CHANNEL, 'repo_url': 'https://github.com/example/ComfyUI-Foo',
                                  'skip_post_install': False}]]),
    ('https://github.com/example/ComfyUI-New.git', 200,
     [['ComfyUI-New', 'install', {'id': 'ComfyUI-New', 'version': 'unknown', 'url': 'https://github.com/example/ComfyUI-New.git'}]]),
    ('https://github.com/example/ComfyUI-Old', 400, []),
    ('https://github.com/example/ComfyUI-Gone', 400, []),
], ids=['a repository of the registry', 'another repository', 'a folder that is there', 'a disabled folder that is there'])
def test_an_install_by_git_url_is_reserved_and_clones_nothing(url, answer, reserved):
    data = reserve(f'''
config['allow_git_url_install'] = True
pack('ComfyUI-Old')
pack('.disabled/ComfyUI-Gone')
reload()
before = everything()
status, _ = {install_by_git_url(url)}
emit({{'status': status, 'reserved': [[x['key'], x['kind'], x['params']] for x in (reserved_file() or {{'actions': []}})['actions']],
       'unchanged': everything() == before}})
''')
    assert data == {'status': answer, 'reserved': reserved, 'unchanged': True}



def test_an_install_by_git_url_of_a_repository_that_an_earlier_install_cloned_into_a_shorter_folder_is_refused_when_it_is_asked():
    data = reserve(f'''
config['allow_git_url_install'] = True
pack('zz', git_url='https://github.com/example/zz.pack')
reload()
said = []
handler = logging.Handler()
handler.emit = lambda record: said.append(record.getMessage())
logging.getLogger().addHandler(handler)
status, _ = {install_by_git_url('https://github.com/example/zz.pack')}
emit({{'status': status, 'said': said, 'the folder': str(nodes / 'zz'), 'reserved': (reserved_file() or {{'actions': []}})['actions']}})
''')
    assert data == {'status': 400, 'said': [f"Already exists: '{data['the folder']}'"], 'the folder': data['the folder'], 'reserved': []}


MIXED = '''
MIXED_URL = 'https://github.com/example/ComfyUI_Mixed'
REGISTRY.append({'id': 'ComfyUI_Mixed', 'name': 'Mixed', 'repository': MIXED_URL, 'publisher': {'name': 'example'},
                 'description': '', 'latest_version': {'version': '1.0.0'}})
listed('ComfyUI_Mixed')
config['allow_git_url_install'] = True

def row_of_mixed():
    row = node_list({'mode': 'cache'})['ComfyUI_Mixed']
    return {'id': row['id'], 'version': row['version'], 'reserved': row.get('reserved')}
'''


@pytest.mark.parametrize('installed, asked, reserved', [
    ("pack('ComfyUI_Mixed', 'comfyui_mixed', version='1.0.0', tracking=True)", 'uninstall', [['ComfyUI_Mixed', 'install']]),
    ("pack('ComfyUI_Mixed', git_url=MIXED_URL)", 'disable', []),
], ids=['an install replaces the uninstall', 'the install of the installed nightly cancels the disable'])
def test_a_registry_id_with_capitals_has_one_key_for_the_queue_the_git_url_route_and_the_list(installed, asked, reserved):
    data = reserve(MIXED + f'''
{installed}
reload()
row = row_of_mixed()
reports(({asked!r}, ('row', row['id'], False)))
asked = actions()
status, _ = {install_by_git_url('https://github.com/example/ComfyUI_Mixed')}
emit({{'row': row, 'asked': asked, 'status': status, 'reserved': actions(), 'row after': row_of_mixed()['reserved']}})
''')
    assert data['row']['id'] == 'ComfyUI_Mixed'
    assert data['asked'] == [['ComfyUI_Mixed', asked]]
    assert (data['status'], data['reserved']) == (200, reserved)
    assert data['row after'] == ({'kind': 'install', 'version': 'nightly'} if reserved else None)


def test_a_repository_name_with_a_dot_has_one_key_for_the_git_url_route_and_the_list():
    data = reserve(f'''
config['allow_git_url_install'] = True
listed('zz.pack')
by_url, _ = {install_by_git_url('https://github.com/example/zz.pack')}
emit_later = {{'by url': [by_url, actions()], 'row': node_list({{'mode': 'cache'}})['zz.pack'].get('reserved'),
               'cancel by the row': route('cancel_reserved_action', {{'id': 'zz.pack'}})}}
{install_by_git_url('https://github.com/example/zz.pack.git')}
reports(install('row', 'zz.pack'))
emit({{**emit_later, 'after the row': [[x['key'], x['kind'], x['params']] for x in reserved_file()['actions']]}})
''')
    assert data == {'by url': [200, [['zz.pack', 'install']]], 'row': {'kind': 'install', 'version': 'unknown'},
                    'cancel by the row': [200, {'reserved': {}}],
                    'after the row': [['zz.pack', 'install', {'id': 'zz.pack', 'version': 'unknown', **CHANNEL,
                                                              'repo_url': 'https://github.com/example/zz.pack', 'skip_post_install': False}]]}


def test_no_answer_reserved_map_list_row_or_log_shows_the_user_part_of_a_git_url():
    data = reserve(f'''
import contextlib, io
config['allow_git_url_install'] = True
pack('ComfyUI-Old')
reload()
said = io.StringIO()
handler = logging.Handler()
handler.emit = lambda record: said.write(record.getMessage() + '\\n')
logging.getLogger().addHandler(handler)
with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
    reserved = {install_by_git_url('https://someone:a-token@github.com/example/ComfyUI-New.git')}
    refused = {install_by_git_url('https://someone:a-token@github.com/example/ComfyUI-Old')}
    view = route('get_reserved_actions')
    rows = node_list({{'mode': 'cache'}})
emit({{'answers': [reserved, refused], 'view': view, 'rows': json.dumps(rows), 'said': said.getvalue()}})
''')
    assert [data['answers'][0][0], data['answers'][1][0]] == [200, 400]
    assert data['view'][1]['reserved'] == {'ComfyUI-New': {'kind': 'install', 'version': 'unknown'}}
    assert "Already exists: '" in data['said']
    assert 'a-token' not in json.dumps(data['answers']) + json.dumps(data['view']) + data['rows'] + data['said']


@pytest.mark.parametrize('setup, answer, reserved', [
    ("pack('comfyui-foo', 'comfyui-foo', tracking=True)\nreload()\nreports(('disable', ('d', 'comfyui-foo', False)))",
     [200, 'success'], {}),
    ("pack('comfyui-foo', 'comfyui-foo', tracking=True)\nreload()", [200, 'success'], {}),
    ("pack('.disabled/comfyui-foo@1_0_1', 'comfyui-foo', tracking=True)\nreload()",
     [200, 'success'], {'comfyui-foo': {'kind': 'enable', 'version': '1.0.1'}}),
    ("reload()", [400, 'Specified inactive node not exists: comfyui-foo'], {}),
], ids=['enabled, its disable reserved', 'enabled', 'disabled', 'not installed'])
def test_an_enable_without_a_version_is_an_enable_of_the_installed_nodepack(setup, answer, reserved):
    data = reserve(f'''
registry_api()
answers = cnr_utils.requests.get.return_value
cnr_utils.requests.get.side_effect = lambda url, **kwargs: SimpleNamespace(status_code=404) if 'version=None' in url else answers
{setup}
queued, sent = [], []
handler = server_function('_queue_node_install', web=web, _reject_non_json_content_type=lambda request: None,
                          is_allowed_security_level=lambda level: True, task_queue=SimpleNamespace(put=queued.append),
                          PromptServer=SimpleNamespace(instance=SimpleNamespace(send_sync=lambda name, data: sent.append(data))))

async def row():
    return {{'id': 'comfyui-foo', 'version': '1.0.1', 'state': 'enabled', 'skip_post_install': True,
            'channel': 'default', 'mode': 'cache', 'ui_id': 'row'}}

response = asyncio.run(handler(SimpleNamespace(json=row, content_type='application/json'), 'install'))
done = (reports(*queued) if queued else sent)[-1] if response.status == 200 else None
emit({{'answer': [response.status, done['nodepack_result']['row'] if done else response.text], 'reserved': core.reserved_actions_view(),
       'registry asked': cnr_utils.requests.get.called}})
''')
    assert data == {'answer': answer, 'reserved': reserved, 'registry asked': False}


def test_a_switch_to_a_disabled_version_is_reserved_as_an_enable_that_tells_the_version():
    data = reserve('''
pack('comfyui-foo', 'comfyui-foo', version='1.0.1', tracking=True)
pack('.disabled/comfyui-foo@1_0_0', 'comfyui-foo', version='1.0.0', tracking=True)
reload()
emit({**a_queue(('install', ('row', 'comfyui-foo@1.0.0', 'default', 'cache', False, None))), 'view': core.reserved_actions_view()})
''')
    assert [data['answers'], data['unchanged'], data['view']] == [{'row': 'success'}, True, {'comfyui-foo': {'kind': 'enable', 'version': '1.0.0'}}]


LOGGED = '''
logged = []
handler = logging.Handler()
handler.emit = lambda record: logged.append(record.getMessage())
logging.getLogger().addHandler(handler)
results_file = pathlib.Path(core.manager_files_path) / 'reserved-actions-result.json'
reservation_file = pathlib.Path(core.manager_startup_script_path) / 'reserved-actions.json'
'''


@pytest.mark.parametrize('content', ['{"applied_at": "2026-12-09T10:00:00+00:00", "resu', '[]', '{"applied_at": 1}'],
                         ids=['cut short', 'not an object', 'without results'])
def test_a_results_file_that_cannot_be_read_is_answered_as_no_start(content):
    data = reserve(LOGGED + f'''
pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
reports(('uninstall', ('foo', 'comfyui-foo', False)))
results_file.write_text({content!r})
emit({{'answer': route('get_reserved_actions'), 'logged': [x for x in logged if 'reserved-actions-result.json' in x]}})
''')
    assert data['answer'] == [200, {'reserved': {'comfyui-foo': {'kind': 'uninstall', 'version': None}}, 'last_result': {},
                                    'last_applied_at': None}]
    assert len(data['logged']) == 1


@pytest.mark.parametrize('content', [
    '{"version": 1, "actions": [',
    '{"version": 1, "actions": [{"key": "comfyui-foo", "kind": "remove", "params": {"id": "comfyui-foo", "is_unknown": false}}]}',
    *[json.dumps({'version': 1, 'actions': [{'key': key, 'kind': kind, 'params': params}]}) for key, kind, params in [
        ('comfyui-foo', 'enable', {'id': 'comfyui-foo'}), ('comfyui-foo', 'install', {'id': 'comfyui-foo'}),
        ('comfyui-foo', 'uninstall', {'id': 'comfyui-foo'}), ('comfyui-foo', 'update', 'comfyui-foo'),
        ('/comfyui', 'switch-comfyui', {}), ('/comfyui', 'update-comfyui', {'version': 'nightly'})]],
], ids=['broken', 'a kind that is not one of the seven', 'an enable without a version', 'an install without a version',
        'an uninstall without its kind', 'params that are not an object', 'a switch of ComfyUI without a version',
        'an update of ComfyUI without stable'])
def test_a_reservation_file_that_cannot_be_read_does_not_fail_the_routes(content):
    data = reserve(LOGGED + f'''
pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
reports(('uninstall', ('foo', 'comfyui-foo', False)))
reservation_file.write_text({content!r})
emit({{'answer': route('get_reserved_actions'), 'logged': [x for x in logged if 'reserved-actions.json' in x]}})
''')
    assert data['answer'] == [200, {'reserved': {}, 'last_result': {}, 'last_applied_at': None}]
    assert len(data['logged']) == 1


def test_the_reservations_follow_the_file_that_another_process_changed():
    data = reserve(LOGGED + '''
pack('comfyui-foo', 'comfyui-foo', tracking=True)
pack('ComfyUI-Bar', git_url=BAR_URL)
reload()
reports(('uninstall', ('foo', 'comfyui-foo', False)))
reservation_file.unlink()
cleared = route('get_reserved_actions')[1]['reserved']
reports(('disable', ('bar', 'ComfyUI-Bar', True)))
after_clear = actions()
reservation_file.write_text(json.dumps({'version': 1, 'actions': [
    {'key': 'comfyui-foo', 'kind': 'disable', 'params': {'id': 'comfyui-foo', 'is_unknown': False}}]}))
replaced = route('get_reserved_actions')[1]['reserved']
emit({'cleared': cleared, 'after clear': after_clear, 'replaced': replaced})
''')
    assert data == {'cleared': {}, 'after clear': [['ComfyUI-Bar', 'disable']],
                    'replaced': {'comfyui-foo': {'kind': 'disable', 'version': None}}}


def test_a_reservation_that_cannot_be_written_fails_and_leaves_the_reservations_as_they_were():
    data = reserve(LOGGED + '''
pack('comfyui-foo', 'comfyui-foo', tracking=True)
pack('ComfyUI-Bar', git_url=BAR_URL)
reload()
reports(('uninstall', ('foo', 'comfyui-foo', False)))
before = reservation_file.read_bytes()

def full(*args, **kwargs):
    raise OSError(28, 'No space left on device')

core.tempfile.mkstemp = full
answers = a_queue(('disable', ('bar', 'ComfyUI-Bar', True)), ('uninstall', ('foo2', 'comfyui-foo', False)))['answers']
emit({'answers': answers, 'reserved': route('get_reserved_actions')[1]['reserved'], 'file kept': reservation_file.read_bytes() == before})
''')
    assert data['answers']['bar'] != 'success'
    assert data['reserved'] == {'comfyui-foo': {'kind': 'uninstall', 'version': None}}
    assert data['file kept'] is True


@pytest.mark.parametrize('task, refusal', [
    (('install', ('row', 'comfyui-manager@1.0.1', 'default', 'cache', False, None)), "ignored: installing 'comfyui-manager'"),
    (('reinstall', ('row', 'comfyui-manager@1.0.1', 'default', 'cache', False, None)), "ignored: installing 'comfyui-manager'"),
    (('uninstall', ('row', 'comfyui-manager', False)), "An error occurred while uninstalling 'comfyui-manager'."),
    (('disable', ('row', 'comfyui-manager', False)), "Failed to disable: 'comfyui-manager'"),
], ids=['install', 'reinstall', 'uninstall', 'disable'])
def test_the_manager_itself_is_refused_when_the_action_is_asked(task, refusal):
    data = reserve(f'''
REGISTRY.append({{'id': 'comfyui-manager', 'name': 'Manager', 'repository': 'https://github.com/example/comfyui-manager',
                 'publisher': {{'name': 'example'}}, 'description': '', 'latest_version': {{'version': '1.0.1'}}}})
registry_api()
pack('comfyui-manager', 'comfyui-manager', tracking=True)
reload()
enabled = 'comfyui-manager' in manager.active_nodes
emit({{'enabled': enabled, **a_queue({task!r})}})
''')
    assert data['enabled'] is True
    assert data['answers'] == {'row': refusal}
    assert data['reserved'] is None


def test_the_enable_of_the_manager_itself_is_refused_when_it_is_asked():
    data = reserve('''
pack('.disabled/comfyui-manager@1_0_1', 'comfyui-manager', tracking=True)
reload()
handler = server_function('_queue_node_install', web=web, _reject_non_json_content_type=lambda request: None,
                          is_allowed_security_level=lambda level: True, task_queue=SimpleNamespace(put=lambda task: None),
                          PromptServer=SimpleNamespace(instance=SimpleNamespace(send_sync=lambda name, data: None)))

async def row():
    return {'id': 'comfyui-manager', 'version': '1.0.1', 'skip_post_install': True, 'channel': 'default', 'mode': 'cache', 'ui_id': 'row'}

response = asyncio.run(handler(SimpleNamespace(json=row, content_type='application/json'), 'install'))
emit({'answer': [response.status, response.text], 'reserved': reserved_file()})
''')
    assert data == {'answer': [400, "ignored: enabling 'comfyui-manager'"], 'reserved': None}


def test_an_uninstall_of_a_nodepack_that_has_only_a_damaged_installation_is_reserved():
    data = reserve('''
pack('comfyui-foo')
reload()
damaged = [x.fullpath for x in manager.invalid_installations_of('comfyui-foo')]
emit({'damaged': damaged, **a_queue(('uninstall', ('row', 'comfyui-foo', False)))})
''')
    assert len(data['damaged']) == 1
    assert data['answers'] == {'row': 'success'}
    assert data['reserved'] == one('comfyui-foo', 'uninstall', {'id': 'comfyui-foo', 'is_unknown': False})


@pytest.mark.parametrize('before, answer', [((), 'skip'), ((('disable', ('d', 'comfyui-foo', False)),), 'skip')],
                         ids=['nothing reserved', 'its disable reserved'])
def test_an_update_of_a_registry_version_that_is_the_latest_reserves_nothing(before, answer):
    data = reserve(f'''
registry_api()
pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
reports(*{before!r})
emit(a_queue(('update', ('row', 'comfyui-foo', '1.0.1'))))
''')
    assert data['answers'] == {'row': answer}
    assert data['reserved'] is None


def test_an_update_that_names_no_version_updates_the_enabled_version():
    data = reserve('''
registry_api()
pack('comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=True)
reload()
emit(a_queue(('update', ('row', 'comfyui-foo', None))))
''')
    assert data['answers'] == {'row': 'success'}
    assert data['reserved'] == one('comfyui-foo', 'update', {'id': 'comfyui-foo', 'version': '1.0.0'})


def test_an_uninstall_of_a_nodepack_whose_folder_is_gone_reserves_nothing():
    data = reserve('''
folder = pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
__import__("shutil").rmtree(folder)
emit(a_queue(('uninstall', ('row', 'comfyui-foo', False))))
''')
    assert data['answers'] == {'row': 'skip'}
    assert data['reserved'] is None


def test_a_fix_of_a_nodepack_whose_folder_is_gone_is_refused():
    data = reserve('''
folder = pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
__import__("shutil").rmtree(folder)
emit(a_queue(('fix', ('row', 'comfyui-foo', '1.0.1'))))
''')
    assert data['answers'] == {'row': "An error occurred while fixing 'comfyui-foo@1.0.1'."}
    assert data['reserved'] is None


def test_a_row_of_several_repositories_is_named_as_the_queue_names_it():
    data = reserve('''
NODE_LIST.append({'author': 'example', 'title': 'Multi', 'reference': 'https://github.com/example/zz-multi',
                  'files': ['https://github.com/example/zz-multi', 'https://github.com/example/zz-multi-extra'],
                  'install_type': 'git-clone', 'description': ''})
pack('zz-multi', git_url='https://github.com/example/zz-multi')
reload()
reports(('uninstall', ('row', 'zz-multi', True)))
rows = node_list({'mode': 'cache'})
emit({key: row.get('reserved') for key, row in rows.items() if 'zz-multi' in key})
''')
    assert data == {'https://github.com/example/zz-multi': {'kind': 'uninstall', 'version': None}}


FOO = 'https://github.com/example/ComfyUI-Foo'

TAKEN = {
    'a registry install whose folder is taken': (
        "(nodes / 'comfyui-foo').mkdir()\n(nodes / 'comfyui-foo' / 'mine.txt').write_text('')",
        ('install', ('row', 'comfyui-foo@1.0.1', 'default', 'cache', False, None)),
        "'Install path already exists: ' + str(nodes / 'comfyui-foo')"),
    'a nightly that replaces an enabled registry version whose disabled place is taken': (
        "pack('comfyui-foo', 'comfyui-foo', tracking=True)\npack('.disabled/comfyui-foo@1_0_1', 'comfyui-foo', tracking=True)",
        ('install', ('row', 'comfyui-foo@nightly', 'default', 'cache', False, FOO)),
        "'Destination already exists: ' + str(nodes / '.disabled' / 'comfyui-foo@1_0_1')"),
    'a registry version that replaces an enabled nightly whose disabled place is taken': (
        "pack('comfyui-foo', git_url=FOO_URL)\npack('.disabled/comfyui-foo@nightly', git_url=FOO_URL)",
        ('install', ('row', 'comfyui-foo@1.0.1', 'default', 'cache', False, None)),
        "'Destination already exists: ' + str(nodes / '.disabled' / 'comfyui-foo@nightly')"),
    'an enable then switch whose place is taken': (
        "pack('.disabled/comfyui-foo@1_0_0', 'comfyui-foo', version='1.0.0', tracking=True)\n(nodes / 'comfyui-foo').mkdir()",
        ('install', ('row', 'comfyui-foo@1.0.1', 'default', 'cache', False, None)),
        "'Destination already exists: ' + str(nodes / 'comfyui-foo')"),
    'a clone into a folder that is there': (
        "(nodes / 'comfyui-foo').mkdir()\n(nodes / 'comfyui-foo' / 'mine.txt').write_text('')",
        ('install', ('row', 'comfyui-foo@nightly', 'default', 'cache', False, FOO)),
        "'Install path already exists: ' + str(nodes / 'comfyui-foo')"),
}


@pytest.mark.parametrize('case', TAKEN)
def test_an_install_whose_place_is_taken_is_refused_when_it_is_asked(case):
    setup, task, refusal = TAKEN[case]
    data = reserve(f'''
registry_api()
{setup}
reload()
emit({{**a_queue({task!r}), 'refusal': {refusal}}})
''')
    assert data['answers'] == {'row': data['refusal']}
    assert data['reserved'] is None
    assert data['unchanged'] is True


def test_an_install_at_once_into_a_folder_that_is_there_is_refused_before_it_clones():
    data = reserve('''
clone_stand_in()
cloned = []
clone = core.git.Repo.clone_from
core.git.Repo.clone_from = staticmethod(lambda url, path, **kwargs: cloned.append(path) or clone(url, path, **kwargs))
(nodes / 'comfyui-foo').mkdir()
(nodes / 'comfyui-foo' / 'mine.txt').write_text('')
reload()
result = asyncio.run(manager.install_by_id('comfyui-foo', 'nightly', repo_url=FOO_URL))
emit({'result': [result.result, result.msg], 'cloned': cloned, 'path': str(nodes / 'comfyui-foo'), 'left': everything()})
''')
    assert data['result'] == [False, 'Install path already exists: ' + data['path']]
    assert data['cloned'] == []
    assert data['left'] == ['comfyui-foo', 'comfyui-foo/mine.txt']


def test_an_install_of_the_enabled_registry_version_spelled_otherwise_reserves_nothing():
    data = reserve('''
pack('comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=True)
pack('.disabled/comfyui-foo@0_9_0', 'comfyui-foo', version='0.9.0', tracking=True)
reload()
registry_api()
cnr_utils.requests.get.return_value.json = lambda: {'id': 'version-id', 'node_id': 'comfyui-foo', 'version': '1.0.0', 'status': 'NodeVersionStatusActive',
                                                    'downloadUrl': 'https://example.invalid/comfyui-foo.zip'}
emit(a_queue(('install', ('row', 'comfyui-foo@1.0', 'default', 'cache', False, None))))
''')
    assert data == {'answers': {'row': 'skip'}, 'restart': False, 'reserved': None, 'unchanged': True}


LATEST = {
    'not installed': ('', ['install-cnr', True, None], ['comfyui-foo']),
    'enabled': ("pack('comfyui-foo', 'comfyui-foo', version='1.0.1', tracking=True)", ['skip', True, 'Up to date'], ['comfyui-foo']),
    'disabled': ("pack('.disabled/comfyui-foo@1_0_1', 'comfyui-foo', version='1.0.1', tracking=True)", ['enable', True, None], ['comfyui-foo']),
    'disabled beside an older enabled version': (
        "pack('comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=True)\n"
        "pack('.disabled/comfyui-foo@1_0_1', 'comfyui-foo', version='1.0.1', tracking=True)",
        ['enable', True, None], ['comfyui-foo', '.disabled/comfyui-foo@1_0_0']),
}


@pytest.mark.parametrize('state', LATEST)
def test_an_install_of_latest_installs_enables_or_keeps_the_newest_version_of_the_registry(state):
    setup, answer, left = LATEST[state]
    data = reserve(f'''
{setup}
reload()
registry_api()
result = asyncio.run(manager.install_by_id('comfyui-foo', 'latest'))
emit({{'answer': [result.action, result.result, result.msg], 'left': listing(), 'enabled': manager.active_nodes['comfyui-foo'][0]}})
''')
    assert data == {'answer': answer, 'left': left, 'enabled': '1.0.1'}


def test_a_snapshot_that_names_latest_installs_the_newest_version_of_the_registry():
    data = reserve('''
import contextlib, io
reload()
registry_api()
snapshot = pathlib.Path(tmp) / 'snapshot.json'
snapshot.write_text(json.dumps({'cnr_custom_nodes': {'comfyui-foo': 'latest'}, 'git_custom_nodes': {}, 'file_custom_nodes': []}))
out = io.StringIO()
with contextlib.redirect_stdout(out):
    asyncio.run(core.restore_snapshot(str(snapshot), []))
emit({'summary': [line for line in out.getvalue().splitlines() if line.startswith('[')], 'left': listing(),
      'enabled': manager.active_nodes['comfyui-foo'][0]})
''')
    assert data == {'summary': ['[ INSTALLED ] comfyui-foo@latest'], 'left': ['comfyui-foo'], 'enabled': '1.0.1'}
