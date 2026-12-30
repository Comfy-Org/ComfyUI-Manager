import asyncio
import itertools
import json
import logging
import ntpath
import os
import shlex
import subprocess
import sys
from types import ModuleType, SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from login_testutil import CLIENT_FIRST, ROUNDS, answer_to, config_writer, load, manager_login, signed_setup
from manager_test_utils import GLOB_DIR
from test_cm_cli_login import make_comfyui

MANAGER = GLOB_DIR.parent
TOKEN = 'a-token-of-mine'
PASSWORD = 'open sesame'
ELSEWHERE = {'X-Forwarded-For': '192.0.2.7'}
ON = f'[default]\nlogin_session = always\nlogin_reset_token = {TOKEN}\n'
OTHERS = ON.replace('always', 'non-loopback')
WRONG_SESSION = '[default]\nlogin_session = alwyas\n'
BOOT_ID = '0' * 31 + '1'
AUTH = '/manager/auth/'
LIST = '/customnode/installed'
POSTS = ['challenge', 'login', 'logout', 'setup/begin', 'setup/finish']
BROKEN = 'use_uv True\n'


def handler_of(file, text='served'):
    has = {'web': web, 'text': text}
    exec(compile('async def handler(request):\n    return web.Response(text=text)\n', str(file), 'exec'), has)
    return has['handler']


installed = handler_of(GLOB_DIR / 'manager_server.py', 'the list')
queue = handler_of('/ComfyUI/server.py', 'the queue')


@pytest.fixture
def core(tmp_path):
    folder = tmp_path / 'user' / '__manager'
    folder.mkdir(parents=True)
    return SimpleNamespace(comfy_path=str(tmp_path), manager_files_path=str(folder), manager_config_path=str(folder / 'config.ini'))


@pytest.fixture
def routes_module(core, monkeypatch):
    server, cli_args, feature_flags = ModuleType('server'), ModuleType('comfy.cli_args'), ModuleType('comfy_api.feature_flags')
    server.PromptServer = SimpleNamespace(instance=None)
    cli_args.args = SimpleNamespace(tls_keyfile='key.pem', tls_certfile='cert.pem', windows_standalone_build=False)
    feature_flags.SERVER_FEATURE_FLAGS = {'extension': {'manager': {'supports_v4': True}}}
    comfy_api = ModuleType('comfy_api')
    comfy_api.feature_flags = feature_flags
    module = load('manager_login_routes', server=server, comfy=ModuleType('comfy'), manager_core=core, manager_login=manager_login,
                  manager_config_writer=config_writer, manager_util=SimpleNamespace(comfyui_manager_path=str(MANAGER)),
                  manager_migration=SimpleNamespace(has_system_user_api=lambda: module.has_system_user_api), **{'comfy.cli_args': cli_args})
    module.has_system_user_api = True
    module.server_features = feature_flags.SERVER_FEATURE_FLAGS
    monkeypatch.setitem(sys.modules, 'comfy_api', comfy_api)
    monkeypatch.setattr(manager_login, 'ROUNDS', ROUNDS)
    return module


@pytest.fixture
def start(routes_module, core):
    def start(config=ON, https=True, routes=None):
        if config is not None:
            with open(core.manager_config_path, 'wb') as file:
                file.write(config if isinstance(config, bytes) else config.encode())
        routes_module.args.tls_certfile = 'cert.pem' if https else None
        started = SimpleNamespace(routes=web.RouteTableDef() if routes is None else routes, app=SimpleNamespace(middlewares=[]))
        routes_module.PromptServer.instance = started
        routes_module.start(BOOT_ID)
        return started

    return start


def talk(started, conversation):
    async def run():
        app = web.Application(middlewares=started.app.middlewares)
        app.add_routes(started.routes)
        app.router.add_get(LIST, installed)
        app.router.add_get('/queue', queue)
        async with TestClient(TestServer(app)) as client:
            return await conversation(client)

    return asyncio.run(run())


async def answer(response):
    text = await response.text()
    return response.status, json.loads(text) if response.content_type == 'application/json' else text


async def post(client, path, body=None, **kwargs):
    return await answer(await client.post(AUTH + path, json=body or {}, **kwargs))


async def set_password(client, typed=PASSWORD):
    _, begun = await post(client, 'setup/begin')
    response = await client.post(AUTH + 'setup/finish', json=signed_setup(begun, TOKEN, typed))
    assert response.status == 200
    return response.cookies['cm_session']


async def log_in(client, typed=PASSWORD):
    _, challenge = await post(client, 'challenge', {'client_first_bare': CLIENT_FIRST})
    sent, server_final = answer_to(challenge['server_first'], typed)
    response = await client.post(AUTH + 'login', json=sent)
    if response.status == 200:
        assert await response.json() == {'server_final': server_final}
    return response


def with_session(cookie):
    return {'Cookie': f'cm_session={cookie.value}'}


@pytest.mark.parametrize('config', [
    '[default]\nuse_uv = True\n', '[default]\nlogin_session = disable\n', '[default]\n# login_session = always\n',
    '[default]\n' + BROKEN, '[default]\nlogin_session = disable\n' + BROKEN, '[default]\n# login_session = always\n  ;login_session = always\n' + BROKEN,
], ids=['no line', 'disable', 'comment', 'broken file, no line', 'broken file, disable', 'broken file, comment'])
def test_without_the_login_there_is_no_route_no_check_and_no_word(start, routes_module, config, caplog):
    with caplog.at_level(logging.DEBUG):
        started = start(config)

    assert list(started.routes) == []
    assert started.app.middlewares == []
    assert routes_module.server_features == {'extension': {'manager': {'supports_v4': True}}}
    assert caplog.records == []

    async def conversation(client):
        return [await answer(await client.get(path)) for path in (LIST, '/queue')] + [(await client.get(AUTH + 'status')).status]

    assert talk(started, conversation) == [(200, 'the list'), (200, 'the queue'), 404]


@pytest.mark.parametrize('config, error', [
    (ON + BROKEN, 'login_required'),
    ('login_session = always\n', 'login_required'),
    ('\ufeff' + ON, 'login_required'),
    (ON.encode() + b'# caf\xe9\n' + BROKEN.encode(), 'login_required'),
    (ON.encode('utf-16'), 'login_required'),
    ('[default]\r\n  LOGIN_Session: Non-Loopback \r\n' + BROKEN, 'login_required'),
    ('[default]\nlogin_session = disable\n# login_session = disable\nlogin_session = always\n# login_session = disable\n' + BROKEN, 'login_required'),
    (WRONG_SESSION + BROKEN, 'login_session_invalid'),
    ('[default]\nlogin_session =\n' + BROKEN, 'login_session_invalid'),
    ('[default]\nlogin_session always\n', 'login_required'),
    ('[default]\nlogin_session\n', 'login_session_invalid'),
    ('[defualt]\nlogin_session = always\n', 'login_required'),
    ('[DEFAULT]\nlogin_session = always\n', 'login_required'),
], ids=['broken line', 'no section', 'BOM', 'not UTF-8', 'UTF-16', 'other spelling', 'last line', 'unknown value', 'no value',
        'no =', 'the key alone', 'misspelled section', 'the section of configparser'])
def test_a_mistake_in_config_ini_keeps_the_manager_behind_the_login(start, config, error):
    async def conversation(client):
        return (await answer(await client.get(LIST, headers=ELSEWHERE)))[1]

    assert talk(start(config), conversation) == {'error': error}


def test_a_config_ini_that_cannot_be_parsed_has_no_token_until_it_is_put_right(start, core):
    async def conversation(client):
        before = await post(client, 'setup/begin')
        with open(core.manager_config_path, 'w') as file:
            file.write(ON)
        await set_password(client)
        return before

    assert talk(start(ON + BROKEN), conversation) == (409, {'error': 'no_reset_token'})


def test_no_config_ini_is_no_login(start, core):
    assert start(None).app.middlewares == []
    assert not os.path.exists(core.manager_config_path)


@pytest.mark.skipif(sys.platform == 'win32' or os.geteuid() == 0, reason='needs a file that this user cannot read')
def test_a_config_ini_that_cannot_be_opened_is_no_login(start, core):
    start()
    os.chmod(core.manager_config_path, 0)

    assert start(None).app.middlewares == []


@pytest.mark.parametrize('path', ['logout', 'setup/begin'])
def test_the_body_of_the_specification_is_the_one_that_a_request_needs(start, path):
    yaml = pytest.importorskip('yaml')
    body = yaml.safe_load((MANAGER / 'openapi.yaml').read_text(encoding='utf-8'))['paths'][AUTH + path]['post']['requestBody']

    async def conversation(client):
        return [(await client.post(AUTH + path, headers={'Content-Type': 'application/json'}, data=data)).status
                for data in (None, json.dumps(body['content']['application/json']['example']))]

    assert body['required']
    assert talk(start(), conversation) == [400, 200]


@pytest.mark.parametrize('config, https, refusal', [
    (ON, True, (401, {'error': 'login_required'})),
    (ON, False, (403, {'error': 'login_requires_https'})),
    (WRONG_SESSION, True, (403, {'error': 'login_session_invalid'})),
    ('[default]\nlogin_session = password\n', False, (403, {'error': 'login_session_invalid'})),
], ids=['no session', 'http', 'a typing mistake', 'a value of another item'])
def test_the_manager_is_refused_and_the_rest_of_comfyui_is_not(start, config, https, refusal):
    async def conversation(client):
        return [await answer(await client.get(path, headers={'X-Forwarded-Proto': 'https'})) for path in (LIST, '/queue')]

    assert talk(start(config, https), conversation) == [refusal, (200, 'the queue')]


@pytest.mark.parametrize('config, https, error', [
    (ON, False, 'login_requires_https'), (OTHERS, False, 'login_requires_https'), (WRONG_SESSION, True, 'login_session_invalid'),
])
def test_a_login_that_cannot_be_used_says_why(start, config, https, error):
    async def conversation(client):
        return [await post(client, path, headers=ELSEWHERE) for path in POSTS]

    assert talk(start(config, https), conversation) == [(403, {'error': error})] * len(POSTS)


PROXIES = [ELSEWHERE, {'Forwarded': 'for=192.0.2.7'}, {'X-Real-IP': '192.0.2.7'}, {'Via': '1.1 proxy'}]


@pytest.mark.parametrize('https, refusal', [(True, (401, {'error': 'login_required'})), (False, (403, {'error': 'login_requires_https'}))], ids=['https', 'http'])
def test_with_non_loopback_only_a_browser_on_this_machine_needs_no_session(start, https, refusal):
    async def conversation(client):
        return [await answer(await client.get(LIST, headers=headers)) for headers in [{}, *PROXIES]]

    assert talk(start(OTHERS, https), conversation) == [(200, 'the list')] + [refusal] * len(PROXIES)


def ask(started, handler, remote='192.168.0.11'):
    async def served(request):
        return web.Response(status=200)

    request = SimpleNamespace(match_info=SimpleNamespace(handler=handler), cookies={}, headers={}, remote=remote,
                              transport=SimpleNamespace(get_extra_info=lambda name: ('192.168.0.10', 8188)))
    [require_login] = started.app.middlewares
    return asyncio.run(require_login(request, served)).status


def test_with_non_loopback_a_browser_at_the_network_address_of_this_machine_needs_a_session(start):
    assert ask(start(OTHERS), installed, remote='192.168.0.10') == 401


def test_the_handlers_of_every_file_of_the_manager_are_checked_and_no_others(start, monkeypatch, tmp_path):
    started = start()

    for file, status in [(GLOB_DIR / 'share_3rdparty.py', 401), (GLOB_DIR / 'a_file_of_a_later_version.py', 401), (GLOB_DIR / 'a_folder' / 'routes.py', 401),
                         (MANAGER / '__init__.py', 401), (tmp_path / 'manager_server.py', 200), (f'{MANAGER}-of-mine/glob/manager_server.py', 200)]:
        assert ask(started, handler_of(file)) == status, file
        monkeypatch.setitem(sys.modules, 'the_module', SimpleNamespace(__file__=str(file)))
        assert ask(started, type('View', (web.View,), {'__module__': 'the_module'})) == status, file


@pytest.fixture
def routes_of_others(tmp_path):
    routes = web.RouteTableDef()
    routes.get('/queue')(queue)
    routes.static('/a_pack', tmp_path)
    return routes


def test_the_login_starts_after_the_routes_of_others(start, routes_of_others):
    assert ask(start(routes=routes_of_others), installed) == 401


def test_a_start_after_a_route_of_the_manager_fails_and_leaves_that_route_refused(start, routes_module, routes_of_others):
    routes_of_others.get(LIST)(installed)

    with pytest.raises(RuntimeError, match=LIST):
        start(routes=routes_of_others)
    assert ask(routes_module.PromptServer.instance, installed) == 401


def test_without_the_login_a_start_after_a_route_of_the_manager_is_no_error(start, routes_of_others):
    routes_of_others.get(LIST)(installed)

    assert start('[default]\n', routes=routes_of_others).app.middlewares == []


def test_with_non_loopback_another_machine_uses_the_manager_after_a_login(start):
    async def conversation(client):
        cookie = await set_password(client)
        return await answer(await client.get(LIST, headers={**ELSEWHERE, **with_session(cookie)}))

    assert talk(start(OTHERS), conversation) == (200, 'the list')


def test_a_browser_that_needs_no_session_sets_the_password_over_http(start, core):
    async def conversation(client):
        await set_password(client)
        return await post(client, 'setup/begin')

    routes = start(OTHERS, https=False)
    assert talk(routes, conversation) == (409, {'error': 'no_reset_token'})
    assert status_of(routes, ELSEWHERE)['password_set'] is True
    with open(core.manager_config_path) as file:
        assert file.read() == '[default]\nlogin_session = non-loopback\n# login_reset_token =\n'


def test_a_wrong_token_of_a_browser_that_needs_no_session_sets_nothing(start):
    async def conversation(client):
        _, begun = await post(client, 'setup/begin')
        return await post(client, 'setup/finish', signed_setup(begun, 'some-other-token', PASSWORD))

    routes = start(OTHERS, https=False)
    assert talk(routes, conversation) == (401, {'error': 'wrong_reset_token'})
    assert status_of(routes)['password_set'] is False


def test_a_handler_that_is_not_async_is_checked_as_well(start):
    has = {'web': web}
    exec(compile("def restart(request):\n    return web.Response(text='restarted')\n", str(GLOB_DIR / 'manager_server.py'), 'exec'), has)
    started = start()
    with pytest.warns(DeprecationWarning, match='Bare functions'):
        served = web.Application().router.add_post('/manager/reboot', has['restart']).handler

    assert served is not has['restart']
    assert ask(started, served) == 401


def test_the_first_password_logs_its_browser_in(start):
    async def conversation(client):
        cookie = await set_password(client)
        return cookie, await answer(await client.get(LIST, headers=with_session(cookie)))

    cookie, listed = talk(start(), conversation)

    assert listed == (200, 'the list')
    assert (cookie['secure'], cookie['httponly'], cookie['samesite'], cookie['path'], cookie['max-age']) == (True, True, 'Strict', '/', '604800')


def test_a_login_opens_the_manager_and_a_logout_closes_it_for_everybody(start):
    async def conversation(client):
        await set_password(client)
        sessions = [with_session((await log_in(client)).cookies['cm_session']) for _ in range(2)]

        async def seen():
            return [(await client.get(LIST, headers=session)).status for session in sessions]

        before = await seen()
        await post(client, 'logout')
        other = await seen()
        await post(client, 'logout', headers=sessions[0])
        return before, other, await seen()

    assert talk(start(), conversation) == ([200, 200], [200, 200], [401, 401])


@pytest.mark.skipif(sys.platform == 'win32' or os.geteuid() == 0, reason='needs a folder that this user cannot write')
def test_a_login_and_a_logout_write_nothing_and_work_in_a_folder_that_is_locked(start, core):
    folder = core.manager_files_path

    def files():
        return {name: open(os.path.join(folder, name)).read() for name in os.listdir(folder)}

    async def conversation(client):
        await set_password(client)
        before = files()
        os.chmod(folder, 0o555)
        try:
            session = with_session((await log_in(client)).cookies['cm_session'])
            return before, [(await client.get(LIST, headers=session)).status, (await post(client, 'logout', headers=session))[0],
                            (await client.get(LIST, headers=session)).status]
        finally:
            os.chmod(folder, 0o755)

    before, seen = talk(start(), conversation)
    assert seen == [200, 200, 401]
    assert files() == before
    assert sorted(before) == ['config.ini', 'login.password']


def test_wrong_passwords_are_refused_and_then_have_to_wait(start):
    async def conversation(client):
        await set_password(client)
        wrong = [await answer(await log_in(client, 'wrong')) for _ in range(3)]
        return wrong, await post(client, 'challenge', {'client_first_bare': CLIENT_FIRST}), await post(client, 'setup/begin')

    wrong, *late = talk(start(), conversation)

    assert wrong == [(401, {'error': 'invalid_password'})] * 2 + [(401, {'error': 'invalid_password', 'retry_after': 1})]
    assert late == [(429, {'error': 'too_many_attempts', 'retry_after': 1})] * 2


def test_the_token_is_not_said_and_no_value_that_the_browser_sent_is(start, caplog, capfd):
    async def conversation(client):
        await set_password(client)
        return await (await client.get(AUTH + 'status')).text()

    with caplog.at_level(logging.DEBUG):
        status = talk(start(), conversation)

    said = [record.getMessage() for record in caplog.records if record.name == 'root']
    assert said == ['[ComfyUI-Manager] The Manager login is on. No password is set yet: open the Manager and set one with your reset token.',
                    '[ComfyUI-Manager] The Manager password is set. login_reset_token in config.ini is empty and a comment again.']
    assert TOKEN not in caplog.text + status + ''.join(capfd.readouterr())


@pytest.mark.parametrize('path', POSTS)
def test_a_request_that_a_page_of_another_origin_can_send_is_refused(start, path):
    async def conversation(client):
        return (await client.post(AUTH + path, data='{}', headers={'Content-Type': 'text/plain'})).status

    assert talk(start(), conversation) == 400


@pytest.mark.parametrize('body', ['', '{', '[]', '{}', '{"client_first_bare": 1}', '{"client_first_bare": "x"}', '{"client_first_bare": "n=a"}',
                                  json.dumps({'client_first_bare': 'n=a,r=' + 'x' * 5000})],
                         ids=['empty', 'not JSON', 'a list', 'no value', 'a number', 'no fields', 'no nonce', 'too large'])
def test_a_body_that_is_not_of_the_login_is_refused(start, body):
    async def conversation(client):
        await set_password(client)
        return (await client.post(AUTH + 'challenge', data=body, headers={'Content-Type': 'application/json'})).status

    assert talk(start(), conversation) == 400


@pytest.mark.parametrize('field, value', [('proof', 'no base64!'), ('proof', 'AAAA'), ('client_final_no_proof', 'c=biws,r=other')])
def test_a_proof_that_is_none_is_refused(start, field, value):
    async def conversation(client):
        await set_password(client)
        _, challenge = await post(client, 'challenge', {'client_first_bare': CLIENT_FIRST})
        sent, _ = answer_to(challenge['server_first'], PASSWORD)
        return await client.post(AUTH + 'login', json={**sent, field: value})

    response = talk(start(), conversation)
    assert response.status in (400, 409)
    assert 'cm_session' not in response.cookies


def status_of(routes, headers=None, before=None):
    async def conversation(client):
        session = with_session(await before(client)) if before else {}
        return (await answer(await client.get(AUTH + 'status', headers={**(headers or {}), **session})))[1]

    return talk(routes, conversation)


def test_the_status_says_what_the_page_shows(start):
    nothing_yet = {'login_session': 'always', 'protected': True, 'https': True, 'password_set': False, 'reset_token_set': True,
                   'session_required': True, 'logged_in': False, 'on_this_machine': False, 'boot_id': BOOT_ID}

    assert status_of(start(), ELSEWHERE) == nothing_yet
    assert status_of(start('[default]\nlogin_session = always\nlogin_reset_token = short\n'), ELSEWHERE) == {**nothing_yet, 'reset_token_set': False}
    assert status_of(start(), ELSEWHERE, before=set_password) == {**nothing_yet, 'password_set': True, 'reset_token_set': False, 'logged_in': True}


@pytest.mark.parametrize('config, https, headers, required', [
    (ON, True, {}, True), (OTHERS, True, ELSEWHERE, True), (OTHERS, False, ELSEWHERE, True), (OTHERS, True, {}, False), (OTHERS, False, {}, False),
    (WRONG_SESSION, True, {}, True),
], ids=['always', 'another machine', 'another machine, http', 'this machine', 'this machine, http', 'wrong value'])
def test_the_status_says_whether_this_browser_needs_a_session(start, config, https, headers, required):
    status = status_of(start(config, https), headers)

    assert (status['session_required'], status['logged_in']) == (required, False)


def test_after_a_restart_the_password_is_asked_for_again(start):
    async def conversation(client):
        old = with_session(cookie)
        status = (await answer(await client.get(AUTH + 'status', headers=old)))[1]
        login = with_session((await log_in(client)).cookies['cm_session'])
        return status['logged_in'], [await answer(await client.get(LIST, headers=session)) for session in (old, login)]

    cookie = talk(start(), set_password)
    assert talk(start(), conversation) == (False, [(401, {'error': 'login_required'}), (200, 'the list')])


@pytest.mark.parametrize('config, https', [(ON, True), (ON, False), (OTHERS, False), (WRONG_SESSION, True)], ids=['on', 'http', 'non-loopback', 'wrong value'])
def test_a_browser_on_another_machine_gets_no_path_no_value_and_no_line(start, config, https, tmp_path):
    seen = json.dumps(status_of(start(config, https), ELSEWHERE))

    assert not [secret for secret in (str(tmp_path), 'cm-cli', 'alwyas', TOKEN, sys.executable, 'server') if secret in seen]


def test_a_browser_on_this_machine_gets_the_wrong_value_only_when_it_is_wrong(start, tmp_path):
    on, wrong, broken = [status_of(start(config)) for config in (ON, WRONG_SESSION, WRONG_SESSION + BROKEN)]

    assert 'wrong_value' not in on['server']
    assert wrong['login_session'] == broken['login_session'] == 'invalid'
    assert wrong['server']['wrong_value'] == broken['server']['wrong_value'] == 'alwyas'
    assert wrong['server']['config_path'] == str(tmp_path / 'user/__manager/config.ini')


@pytest.mark.parametrize('peer, own, headers, sees_paths, loopback', [
    ('127.0.0.1', '127.0.0.1', {}, True, True),
    ('::1', '::1', {}, True, True),
    ('192.168.0.10', '192.168.0.10', {}, True, False),
    ('192.168.0.11', '192.168.0.10', {}, False, False),
    ('127.0.0.1', '127.0.0.1', ELSEWHERE, False, False),
    ('192.168.0.10', '192.168.0.10', ELSEWHERE, False, False),
    ('127.0.0.1', '127.0.0.1', {'Forwarded': 'for=192.0.2.7'}, False, False),
], ids=['loopback', 'IPv6 loopback', 'by its own address', 'another machine', 'a proxy', 'a proxy at its own address', 'a proxy of RFC 7239'])
def test_which_browser_may_see_paths_and_which_one_needs_no_session(routes_module, peer, own, headers, sees_paths, loopback):
    request = SimpleNamespace(remote=peer, headers=headers, transport=SimpleNamespace(get_extra_info=lambda name: {'sockname': (own, 8188)}[name]))

    assert (routes_module.may_see_paths(request), routes_module.is_on_loopback(request)) == (sees_paths, loopback)


def lines_on(module, monkeypatch, system, comfy, python='python', portable=False, user=None, manager=None):
    path = ntpath if system == 'Windows' else os.path
    monkeypatch.setattr(module.platform, 'system', lambda: system)
    monkeypatch.setattr(module, 'sys', SimpleNamespace(executable=python))
    if system == 'Windows':
        monkeypatch.setattr(module, 'os', SimpleNamespace(path=ntpath))
    module.args.windows_standalone_build = portable
    module.manager_util.comfyui_manager_path = manager or path.join(comfy, 'custom_nodes', 'comfyui-manager')
    files = path.join(user or path.join(comfy, 'user'), '__manager')
    for name, value in (('comfy_path', comfy), ('manager_files_path', files), ('manager_config_path', path.join(files, 'config.ini'))):
        monkeypatch.setattr(module.core, name, value)
    return module.lines_for_this_machine()


def test_the_lines_of_linux(routes_module, monkeypatch):
    lines = lines_on(routes_module, monkeypatch, 'Linux', '/home/user/ComfyUI', '/home/user/ComfyUI/venv/bin/python')

    cm_cli = 'COMFYUI_PATH="/home/user/ComfyUI" "/home/user/ComfyUI/venv/bin/python" "/home/user/ComfyUI/custom_nodes/comfyui-manager/cm-cli.py" '
    assert lines == {
        'system': 'linux',
        'config_path': '/home/user/ComfyUI/user/__manager/config.ini',
        'make_cert': cm_cli + 'make-cert --out "/home/user/ComfyUI"',
        'certificate': 'cd "/home/user/ComfyUI" && openssl req -x509 -newkey rsa:2048 -nodes -keyout key.pem -out cert.pem -days 365 -subj "/CN=ComfyUI"',
        'tls_options': '--tls-keyfile "/home/user/ComfyUI/key.pem" --tls-certfile "/home/user/ComfyUI/cert.pem"',
        'reset_login': cm_cli + 'reset-login',
    }


def test_the_lines_of_a_portable_windows(routes_module, monkeypatch):
    root = 'C:\\ComfyUI_windows_portable'
    lines = lines_on(routes_module, monkeypatch, 'Windows', root + '\\ComfyUI', root + '\\python_embeded\\python.exe', portable=True)

    # -s as in the .bat files of ComfyUI, for the same packages
    cm_cli = f'$env:COMFYUI_PATH = "{root}\\ComfyUI"; & "{root}\\python_embeded\\python.exe" -s "{root}\\ComfyUI\\custom_nodes\\comfyui-manager\\cm-cli.py" '
    certificate = lines.pop('certificate')
    assert lines == {
        'system': 'winportable',
        'config_path': root + '\\ComfyUI\\user\\__manager\\config.ini',
        'make_cert': f'{cm_cli}make-cert --out "{root}"',
        'tls_options': f'--tls-keyfile "{root}\\key.pem" --tls-certfile "{root}\\cert.pem"',
        'reset_login': cm_cli + 'reset-login',
    }
    assert certificate.startswith(f'Set-Location "{root}"; $key = New-Object ')
    assert '\n' not in certificate


def test_the_line_of_a_windows_with_a_git_clone(routes_module, monkeypatch):
    comfy = 'D:\\ai\\ComfyUI'

    assert lines_on(routes_module, monkeypatch, 'Windows', comfy, comfy + '\\venv\\Scripts\\python.exe')['reset_login'] \
        == f'$env:COMFYUI_PATH = "{comfy}"; & "{comfy}\\venv\\Scripts\\python.exe" "{comfy}\\custom_nodes\\comfyui-manager\\cm-cli.py" reset-login'


@pytest.mark.parametrize('system, portable, name', [('Windows', False, 'windows'), ('Darwin', False, 'macos'), ('Linux', True, 'linux')])
def test_the_name_of_the_system(routes_module, monkeypatch, system, portable, name):
    assert lines_on(routes_module, monkeypatch, system, '/ComfyUI', portable=portable)['system'] == name


def test_cm_cli_is_told_of_a_user_directory_that_it_does_not_find(routes_module, monkeypatch):
    lines = lines_on(routes_module, monkeypatch, 'Linux', '/ComfyUI', user='/data/user')

    assert lines['reset_login'].endswith('/cm-cli.py" reset-login --user-directory "/data/user"')


@pytest.mark.skipif(sys.platform == 'win32', reason='the line is for sh')
@pytest.mark.parametrize('name', ['with space', "it's $HOME", 'a"b', 'back`tick`', 'back\\slash', 'bang!'])
def test_a_line_runs_as_it_is_pasted_whatever_the_folder_is_called(routes_module, monkeypatch, tmp_path, name):
    folder = tmp_path / name
    folder.mkdir()
    python = folder / 'python'
    python.write_text('#!/bin/sh\nprintf "%s\\n" "$COMFYUI_PATH" "$@"\n')
    python.chmod(0o755)
    lines = lines_on(routes_module, monkeypatch, 'Linux', str(folder), str(python))

    said = subprocess.run(['sh', '-c', lines['make_cert']], capture_output=True, text=True, check=True).stdout
    assert said.splitlines() == [str(folder), str(folder / 'custom_nodes/comfyui-manager/cm-cli.py'), 'make-cert', '--out', str(folder)]
    assert shlex.split(lines['tls_options']) == ['--tls-keyfile', str(folder / 'key.pem'), '--tls-certfile', str(folder / 'cert.pem')]


# in a Python of its own, because a process with threads must not fork
IN_A_TERMINAL = '''
import os, pty, select, sys
line, *typed = sys.argv[1:]
child, terminal = pty.fork()
if child == 0:
    os.execvp('sh', ['sh', '-c', line])
said = b''
while select.select([terminal], [], [], 60)[0]:
    try:
        read = os.read(terminal, 4096)
    except OSError:  # Linux answers so when the last one closed the terminal
        break
    if not read:
        break
    said += read
    if said.endswith((b'(not shown): ', b'Again: ')):
        os.write(terminal, typed.pop(0).encode() + b'\\n')
print(said.decode())
sys.exit(os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]))
'''


def in_a_terminal(line, *typed):
    done = subprocess.run([sys.executable, '-c', IN_A_TERMINAL, line, *typed], capture_output=True, text=True, timeout=120)
    return done.returncode, done.stdout + done.stderr


@pytest.mark.skipif(sys.platform == 'win32', reason='the lines are for sh')
def test_the_lines_do_what_the_dialogs_say(routes_module, monkeypatch, tmp_path):
    comfy = tmp_path / 'ComfyUI'
    ini = make_comfyui(comfy) / 'config.ini'
    ini.write_text('[default]\n')
    lines = lines_on(routes_module, monkeypatch, 'Linux', str(comfy), sys.executable, manager=str(MANAGER))

    code, said = in_a_terminal(lines['make_cert'])
    assert code == 0, said
    assert (comfy / 'key.pem').exists() and (comfy / 'cert.pem').exists()
    code, said = in_a_terminal(lines['reset_login'], TOKEN, TOKEN)
    assert code == 0, said
    assert TOKEN not in said
    assert ini.read_text() == f'[default]\nlogin_session = always\nlogin_reset_token = {TOKEN}\n'


def test_a_line_of_powershell_quotes_what_powershell_would_expand(routes_module, monkeypatch):
    lines = lines_on(routes_module, monkeypatch, 'Windows', "C:\\it's $HOME", manager='C:\\manager')

    assert lines['make_cert'] == "$env:COMFYUI_PATH = 'C:\\it''s $HOME'; & \"python\" \"C:\\manager\\cm-cli.py\" make-cert --out 'C:\\it''s $HOME'"


@pytest.mark.parametrize('config, https, said', [
    (WRONG_SESSION, True,
     ['login_session in config.ini of the Manager has a value the Manager does not know, so the Manager is off.',
      'Set it to disable, always or non-loopback, then restart ComfyUI.']),
    (ON, False,
     ['The Manager login is on (login_session = always), but ComfyUI was started over HTTP.',
      'The login works only over HTTPS, so the Manager is off until ComfyUI is started over HTTPS.',
      'Open the Manager in a browser on this machine: it shows the lines to paste.',
      'To use the Manager without a login: login_session = disable in config.ini of the Manager.']),
    (OTHERS, False,
     ['The Manager login is on for other machines (login_session = non-loopback), but ComfyUI was started over HTTP.',
      'The login works only over HTTPS, so the Manager is off for other machines until ComfyUI is started over HTTPS.',
      'Open /api/manager/auth/page of ComfyUI in a browser on this machine: it shows the lines to paste.',
      'To use the Manager without a login: login_session = disable in config.ini of the Manager.',
      'No password is set yet. It can be set on the same page.']),
    ('[default]\nlogin_session = always\n', True,
     ['The Manager login is on (login_session = always), but no password is set yet.',
      'To set the first password: in config.ini of the Manager, take the # away from the line # login_reset_token = and type a token after the =.',
      'Then open the Manager. The Manager is off until then. No restart is needed.']),
    ('[default]\nlogin_session = non-loopback\n', True,
     ['The Manager login is on for other machines (login_session = non-loopback), but no password is set yet.',
      'To set the first password: in config.ini of the Manager, take the # away from the line # login_reset_token = and type a token after the =.',
      'Then open /api/manager/auth/page of ComfyUI. The Manager is off for other machines until then. No restart is needed.']),
    (ON, True, ['The Manager login is on. No password is set yet: open the Manager and set one with your reset token.']),
    (OTHERS, True, ['The Manager login is on for other machines. No password is set yet: open /api/manager/auth/page of ComfyUI and set one with your reset token.']),
], ids=['wrong value', 'http', 'http, non-loopback', 'no token', 'no token, non-loopback', 'no password', 'no password, non-loopback'])
def test_what_the_terminal_says_at_the_start(start, config, https, said, caplog):
    with caplog.at_level(logging.DEBUG):
        start(config, https)

    assert [record.getMessage() for record in caplog.records] == ['[ComfyUI-Manager] ' + line for line in said]
    assert all(line.isascii() for line in said)


@pytest.mark.parametrize('config, said', [(ON, 'The Manager login is on.'), (OTHERS, 'The Manager login is on for other machines.')], ids=['always', 'non-loopback'])
def test_what_the_terminal_says_when_a_password_is_set(start, config, said, caplog):
    talk(start(config), set_password)
    caplog.clear()
    with caplog.at_level(logging.DEBUG):
        start(config)

    assert [record.getMessage() for record in caplog.records] == ['[ComfyUI-Manager] ' + said]


@pytest.mark.skipif(sys.platform == 'win32' or os.geteuid() == 0, reason='needs a file that this user cannot write')
def test_what_the_terminal_says_of_a_config_ini_that_is_read_only(start, core, caplog):
    start()
    os.chmod(core.manager_config_path, 0o444)
    caplog.clear()
    with caplog.at_level(logging.DEBUG):
        start(None)

    assert caplog.records[-1].getMessage() == '[ComfyUI-Manager] config.ini of the Manager is read-only: a password can be used, but not set.'


@pytest.mark.parametrize('session', ['always', 'non-loopback', 'alwyas'])
def test_the_log_has_no_path_no_token_and_no_wrong_value_in_any_state_of_the_login(start, routes_module, core, monkeypatch, caplog, session):
    record = manager_login.PasswordRecord('', ROUNDS, b'salt', bytes(32), bytes(32)).line()
    for files_protected, https, password_set, token_set, writable in itertools.product((True, False), repeat=5):
        routes_module.has_system_user_api = files_protected
        with open(os.path.join(core.manager_files_path, manager_login.PASSWORD_FILE), 'w') as file:
            file.write(record if password_set else '')
        monkeypatch.setattr(os, 'access', lambda path, mode, writable=writable: writable)
        caplog.clear()
        with caplog.at_level(logging.DEBUG):
            start(f'[default]\nlogin_session = {session}\n' + (f'login_reset_token = {TOKEN}\n' if token_set else ''), https)
        said = ' '.join(record.getMessage() for record in caplog.records)

        assert 'Manager' in said
        assert not [secret for secret in (core.comfy_path, sys.executable, TOKEN, 'alwyas') if secret in said]


def test_the_page_has_every_file_it_loads_and_no_other(start, routes_module):
    async def conversation(client):
        page = await answer(await client.get(AUTH + 'page'))
        scripts = [(name, await client.get(AUTH + 'page/js/' + name)) for name in routes_module.PAGE_FILES]
        return page, [(name, response.status, response.content_type) for name, response in scripts], \
            (await client.get(AUTH + 'scripts/ui.js')).status, [(await client.get(AUTH + 'page/js/' + name)).status for name in ('common.js', '..%2f..%2fconfig.ini')]

    page, scripts, ui, others = talk(start(), conversation)

    assert page[0] == 200 and 'login-dialog.js' in page[1]
    assert scripts == [(name, 200, content_type) for name, content_type in routes_module.PAGE_FILES.items()]
    assert ui == 200
    assert others == [404, 404]


def test_the_page_of_comfyui_is_told_that_the_login_is_on(start, routes_module):
    start(OTHERS)

    assert routes_module.server_features == {'extension': {'manager': {'supports_v4': True, 'requires_login': True}}}


NEWER = (403, {'error': 'login_requires_newer_comfyui'})


def test_beside_a_comfyui_that_serves_the_files_of_the_login_nobody_can_log_in(start, routes_module, core, monkeypatch, caplog):
    routes_module.has_system_user_api = False
    monkeypatch.setitem(sys.modules, 'comfy_api', None)

    async def conversation(client):
        return [await answer(await client.get(path, headers=ELSEWHERE)) for path in (LIST, '/queue')], await answer(await client.get(LIST)), \
            [await post(client, path) for path in POSTS]

    with caplog.at_level(logging.INFO, logger='root'):
        always, others = talk(start(), conversation), talk(start(OTHERS), conversation)

    assert always == ([NEWER, (200, 'the queue')], NEWER, [NEWER] * len(POSTS))
    assert others == ([NEWER, (200, 'the queue')], (200, 'the list'), [NEWER] * len(POSTS))
    assert sorted(os.listdir(core.manager_files_path)) == ['config.ini']
    assert status_of(start(OTHERS), ELSEWHERE)['protected'] is False
    assert '[ComfyUI-Manager] The Manager is off for other machines until ComfyUI is updated.' in [record.getMessage() for record in caplog.records]
