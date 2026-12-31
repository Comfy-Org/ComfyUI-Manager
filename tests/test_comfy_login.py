import base64
import importlib
import json
import logging
import os
import ssl
import subprocess
import sys
import textwrap
import time
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.asymmetric import ec

import test_allowed_comfy_accounts
import test_manager_login_routes
from comfy_cloud_testutil import JWKS_ROUTE, ComfyCloudStandIn
from legacy_html_testutil import PACKAGE
from login_testutil import self_signed_cert
from test_allowed_comfy_accounts import LATIN_1, LET_IN, NEEDS_LOGIN, OFF, SHARED, listed, said
from test_manager_login_routes import AUTH, ELSEWHERE, ON, OTHERS, WRONG_SESSION, answer, post, set_password, talk, with_session

context = test_manager_login_routes.context
routes_module = test_manager_login_routes.routes_module
start_password_login = test_manager_login_routes.start
start = test_allowed_comfy_accounts.start
accounts = test_allowed_comfy_accounts.accounts

OFFLINE = ON + 'network_mode = offline\n'
COMFY_POSTS = ['comfy/nonce', 'comfy/login']


@pytest.fixture
def stand_in(start, accounts, monkeypatch):
    stand_ins = []

    def stand_in(**options):
        accounts(SHARED)
        stand_ins.append(ComfyCloudStandIn(**options))
        monkeypatch.setattr(importlib.import_module('comfyui_manager.common.comfy_login'), 'ISSUER', stand_ins[-1].issuer)
        return stand_ins[-1]

    yield stand_in
    for started in stand_ins:
        started.stop()


@pytest.fixture
def cloud(stand_in):
    return stand_in()


async def ask_nonce(client, headers=None):
    response = await client.post(AUTH + 'comfy/nonce', json={}, headers=headers)
    assert response.status == 200, await response.text()
    return (await response.json())['nonce']


async def finish(client, token, headers=None):
    return await client.post(AUTH + 'comfy/login', json={'token': token}, headers=headers)


async def log_in(client, cloud, account='alice@example.com', headers=None, **token):
    return await finish(client, cloud.token(await ask_nonce(client, headers), account, **token), headers)


def log_in_with(start, cloud, account='alice@example.com', config=ON, **token):
    async def conversation(client):
        response = await log_in(client, cloud, account, **token)
        assert ('cm_session' in response.cookies) is (response.status == 200)
        return await answer(response)

    return talk(start(config), conversation)


@pytest.mark.parametrize('headers', [{}, ELSEWHERE], ids=['here', 'elsewhere'])
def test_a_person_with_an_account_of_the_list_logs_in(start, cloud, headers):
    async def conversation(client):
        before = await listed(client, headers)
        response = await log_in(client, cloud, headers=headers)
        session = response.cookies['cm_session']
        client.session.cookie_jar.clear()
        return before, await answer(response), session, await listed(client, {**with_session(session), **headers})

    before, answered, session, after = talk(start(ON), conversation)
    assert (before, answered, after) == (NEEDS_LOGIN, (200, {}), LET_IN)
    assert (session['secure'], session['httponly'], session['samesite'], session['path'], session['max-age']) == (True, True, 'Strict', '/', '604800')


def test_upper_and_lower_case_of_the_account_count_as_the_same(start, cloud):
    assert log_in_with(start, cloud, 'Alice@Example.com') == (200, {})


@pytest.mark.parametrize('verified', [False, None], ids=['no', 'not said'])
def test_an_account_of_the_list_logs_in_whether_or_not_its_address_is_verified(start, cloud, verified):
    assert log_in_with(start, cloud, email_verified=verified) == (200, {})


def test_a_claim_that_the_manager_does_not_use_changes_nothing(start, cloud):
    assert log_in_with(start, cloud, instance_origin='https://nas:8188') == (200, {})


def test_an_account_that_is_not_in_the_list_is_refused_by_its_name(start, cloud):
    assert log_in_with(start, cloud, 'Mallory@example.com') == (403, {'error': 'account_not_allowed', 'account': 'Mallory@example.com'})


def test_the_logs_name_no_account_and_no_token(start, cloud, caplog, capfd):
    async def conversation(client):
        nonce = await ask_nonce(client)
        token = cloud.token(nonce)
        response = await finish(client, token)
        refused = await log_in(client, cloud, aud='another')
        return token, nonce, response.status, await response.text(), refused.status

    with caplog.at_level(logging.DEBUG):
        token, nonce, status, body, refused = talk(start(ON), conversation)

    assert (status, body, refused) == (200, '{}', 403)
    logged = caplog.text + ''.join(capfd.readouterr())
    assert not [secret for secret in ('example.com', token, nonce) if secret in logged]


@pytest.mark.parametrize('claims, error', [
    ({'iss': 'https://evil.example'}, 'token_invalid'), ({'iss': None}, 'token_invalid'),
    ({'aud': ['comfy-cloud']}, 'token_invalid'), ({'aud': None}, 'token_invalid'),
    ({'nonce': None}, 'token_invalid'), ({'email': None}, 'token_invalid'),
], ids=['issuer', 'no issuer', 'audience', 'no audience', 'no nonce', 'no email'])
def test_a_token_that_is_not_for_this_login_is_refused(start, cloud, claims, error):
    assert log_in_with(start, cloud, **claims) == (403, {'error': error})


@pytest.mark.parametrize('ahead', [-86400, 86400], ids=['behind', 'ahead'])
def test_a_login_works_however_wrong_the_clock_of_the_server_is(start, cloud, ahead):
    now_of_the_cloud = int(time.time()) - ahead

    assert log_in_with(start, cloud, iat=now_of_the_cloud, exp=now_of_the_cloud + 120) == (200, {})


@pytest.mark.parametrize('kid', ['a-key-of-comfy-cloud', 'another key'], ids=['under the name of the right key', 'under its own name'])
def test_a_token_that_another_key_signed_is_refused(start, cloud, kid):
    assert log_in_with(start, cloud, signed_by=ec.generate_private_key(ec.SECP256R1()), kid=kid) == (403, {'error': 'token_invalid'})


@pytest.mark.parametrize('algorithm', ['none', 'HS256', 'ES384'])
def test_only_the_algorithm_of_comfy_cloud_counts(start, cloud, algorithm):
    if algorithm == 'ES384':
        cloud.key = ec.generate_private_key(ec.SECP384R1())
    key = {'none': None, 'HS256': 'a secret that is long enough for HS256', 'ES384': cloud.key}[algorithm]

    async def conversation(client):
        nonce = await ask_nonce(client)
        token = cloud.token(nonce, signed_by=key, algorithm=algorithm) if key else unsigned(cloud, nonce)
        return await answer(await finish(client, token))

    assert talk(start(ON), conversation) == (403, {'error': 'token_invalid'})


def unsigned(cloud, nonce):
    header, claims, _ = cloud.token(nonce).split('.')
    header = {**json.loads(base64.urlsafe_b64decode(header + '==')), 'alg': 'none'}
    return f"{base64.urlsafe_b64encode(json.dumps(header).encode()).rstrip(b'=').decode()}.{claims}."


@pytest.mark.parametrize('token', ['', 'x', 'a.b.c', 'é.é.é'])
def test_what_is_no_token_is_refused(start, cloud, token):
    async def conversation(client):
        return (await finish(client, token)).status

    assert talk(start(ON), conversation) == 403


def test_a_nonce_counts_once(start, cloud):
    async def conversation(client):
        nonce = await ask_nonce(client)
        return [await answer(await finish(client, cloud.token(nonce))) for _ in range(2)]

    assert talk(start(ON), conversation) == [(200, {}), (409, {'error': 'no_nonce'})]


def test_a_nonce_ends_after_a_minute(start, cloud, monkeypatch):
    clock = SimpleNamespace(ahead=0)
    monkeypatch.setattr('comfyui_manager.common.manager_login.time', SimpleNamespace(time=time.time, monotonic=lambda: time.monotonic() + clock.ahead))

    async def conversation(client, ahead):
        clock.ahead = 0
        nonce = await ask_nonce(client)
        clock.ahead = ahead
        return (await finish(client, cloud.token(nonce))).status

    routes = start(ON)
    assert [talk(routes, lambda client, ahead=ahead: conversation(client, ahead)) for ahead in (50, 61)] == [200, 409]


def test_a_token_for_a_nonce_of_another_manager_is_refused(start, cloud):
    nonce_of_another = talk(start(ON), ask_nonce)

    async def conversation(client):
        await ask_nonce(client)
        response = await finish(client, cloud.token(nonce_of_another))
        return 'cm_session' in response.cookies, await answer(response)

    assert talk(start(ON), conversation) == (False, (409, {'error': 'no_nonce'}))


@pytest.mark.parametrize('instead', [None, {'status': 500}, {'text': '<p>Log in to this hotel</p>', 'content_type': 'text/html'}], ids=['stopped', 'broken', 'another page'])
def test_a_comfy_cloud_that_gives_no_keys_is_said(start, cloud, caplog, instead):
    async def conversation(client):
        nonce = await ask_nonce(client)
        cloud.jwks_instead = instead
        if instead is None:
            cloud.stop()
        return await answer(await finish(client, cloud.token(nonce)))

    assert talk(start(ON), conversation) == (502, {'error': 'comfy_cloud_unreachable'})
    assert said(caplog)[-1].startswith('A login with a Comfy account failed (comfy_cloud_unreachable): ')


def test_bypass_ssl_does_not_let_another_server_answer_for_comfy_cloud(start, stand_in, tmp_path, monkeypatch, caplog):
    self_signed_cert.make_cert(str(tmp_path / 'pem'))
    tls = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    tls.load_cert_chain(tmp_path / 'pem/cert.pem', tmp_path / 'pem/key.pem')
    impostor = stand_in(tls=tls)
    monkeypatch.setattr(importlib.import_module('comfyui_manager.common.manager_util'), 'bypass_ssl', True, raising=False)
    monkeypatch.setattr(ssl, '_create_default_https_context', ssl._create_unverified_context)

    assert log_in_with(start, impostor, config=ON + 'bypass_ssl = True\n') == (502, {'error': 'comfy_cloud_unreachable'})
    assert 'CERTIFICATE_VERIFY_FAILED' in said(caplog)[-1]
    assert impostor.seen == []


def test_the_keys_of_comfy_cloud_are_asked_once_for_many_logins_and_not_at_the_start(start, cloud):
    async def conversation(client):
        before = list(cloud.seen)
        statuses = [(await log_in(client, cloud)).status for _ in range(3)]
        return before, statuses

    assert talk(start(ON), conversation) == ([], [200, 200, 200])
    assert cloud.seen == [('GET', JWKS_ROUTE)]


def test_with_network_mode_offline_the_login_is_refused(start, cloud):
    async def conversation(client):
        return await post(client, 'comfy/nonce')

    assert talk(start(OFFLINE), conversation) == (403, {'error': 'network_mode_offline'})
    assert cloud.seen == []


def session_of(start, cloud, account='alice@example.com'):
    async def logged_in(client):
        session = with_session((await log_in(client, cloud, account)).cookies['cm_session'])
        client.session.cookie_jar.clear()
        return session, await listed(client, session)

    return talk(start(ON), logged_in)


def after_a_restart(start, cloud, session, account='alice@example.com'):
    async def conversation(client):
        return await listed(client, session), await answer(await log_in(client, cloud, account))

    return talk(start(ON), conversation)


def test_after_a_restart_the_session_is_none_and_the_account_logs_in_again(start, cloud):
    session, before = session_of(start, cloud)

    assert (before, after_a_restart(start, cloud, session)) == (LET_IN, (NEEDS_LOGIN, (200, {})))


@pytest.mark.parametrize('content, again', [
    ('bob@example.com\n', (403, {'error': 'account_not_allowed', 'account': 'alice@example.com'})), (SHARED + 'carol@example.com\n', (200, {})),
], ids=['the account is taken out', 'another account is added'])
def test_a_change_of_the_list_and_a_restart_end_the_session(start, cloud, accounts, content, again):
    session, before = session_of(start, cloud)
    accounts(content)

    assert (before, after_a_restart(start, cloud, session)) == (LET_IN, (NEEDS_LOGIN, again))


@pytest.mark.skipif(sys.platform == 'win32' or os.geteuid() == 0, reason='needs a folder that this user cannot write')
def test_a_login_and_a_logout_write_nothing_and_work_in_a_folder_that_is_locked(start, cloud, accounts):
    folder = accounts.path.parent
    routes = start(ON)

    def files():
        return {path.name: (path.read_bytes(), path.stat().st_mtime_ns) for path in folder.iterdir()}

    async def conversation(client):
        session = with_session((await log_in(client, cloud)).cookies['cm_session'])
        client.session.cookie_jar.clear()
        return [await listed(client, session), await post(client, 'logout', headers=session), await listed(client, session)]

    before = files()
    folder.chmod(0o555)
    try:
        assert talk(routes, conversation) == [LET_IN, (200, {}), NEEDS_LOGIN]
    finally:
        folder.chmod(0o755)
    assert files() == before
    assert sorted(before) == ['allowed_comfy_accounts.list', 'config.ini']


def test_a_person_who_logs_out_leaves_the_sessions_of_others_alone(start, cloud):
    async def conversation(client):
        alice, bob = [with_session((await log_in(client, cloud, account)).cookies['cm_session']) for account in ('alice@example.com', 'bob@example.com')]
        client.session.cookie_jar.clear()
        logged_out = await client.post(AUTH + 'logout', json={}, headers=alice)
        return logged_out.status, logged_out.cookies['cm_session']['max-age'], [await listed(client, session) for session in (alice, bob)]

    assert talk(start(ON), conversation) == (200, '0', [NEEDS_LOGIN, LET_IN])


@pytest.mark.parametrize('config, https, content, headers, refusal', [
    (OFF, True, SHARED, {}, (403, {'error': 'login_cannot_be_disabled'})),
    (WRONG_SESSION, True, SHARED, {}, (403, {'error': 'login_session_invalid'})),
    (ON, True, LATIN_1, {}, (403, {'error': 'allowed_accounts_unreadable'})),
    (ON, False, SHARED, ELSEWHERE, (403, {'error': 'login_requires_https'})),
    (OTHERS, False, SHARED, {}, (403, {'error': 'login_requires_https'})),
], ids=['disable', 'wrong value', 'unreadable', 'http', 'http, a browser that needs no login'])
def test_where_a_login_is_not_possible_the_routes_say_why(start, accounts, config, https, content, headers, refusal):
    accounts(content)

    async def conversation(client):
        return [await post(client, path, {'token': 'a'}, headers=headers) for path in COMFY_POSTS]

    assert talk(start(config, https), conversation) == [refusal, refusal]


def test_a_list_that_names_nobody_gives_no_nonce(start, accounts):
    accounts('')

    async def conversation(client):
        return await post(client, 'comfy/nonce')

    assert talk(start(ON), conversation) == (403, {'error': 'no_allowed_account'})


@pytest.mark.parametrize('path', COMFY_POSTS)
def test_a_request_that_a_page_of_another_origin_can_send_is_refused(start, cloud, path):
    async def conversation(client):
        return (await client.post(AUTH + path, data='{"token": "a"}', headers={'Content-Type': 'text/plain'})).status

    assert talk(start(ON), conversation) == 400


PASSWORD_LOGIN = [('GET', 'status'), ('POST', 'challenge'), ('POST', 'login'), ('POST', 'logout'), ('POST', 'setup/begin'), ('POST', 'setup/finish'),
                  ('GET', 'page'), ('GET', 'page/js/{name}'), ('GET', 'scripts/ui.js')]
STATUS = ['login_session', 'https', 'password_set', 'reset_token_set', 'session_required', 'logged_in', 'on_this_machine', 'boot_id']
LINES = ['system', 'config_path', 'make_cert', 'certificate', 'tls_options', 'reset_login']


@pytest.fixture
def start_without_the_comfy_login(start_password_login, monkeypatch):
    for name in ('comfyui_manager.common.comfy_login', 'jwt'):
        monkeypatch.setitem(sys.modules, name, None)
    return start_password_login


@pytest.mark.parametrize('config, routes', [
    ('[default]\n', []), (OFF, []), (ON, PASSWORD_LOGIN), (OTHERS, PASSWORD_LOGIN), (WRONG_SESSION, PASSWORD_LOGIN),
], ids=['no line', 'disable', 'always', 'non-loopback', 'wrong value'])
@pytest.mark.parametrize('https', [True, False], ids=['https', 'http'])
def test_without_the_list_the_routes_and_the_status_are_those_of_the_password_login(start_without_the_comfy_login, config, routes, https):
    table = start_without_the_comfy_login(config, https)

    async def conversation(client):
        statuses = [await answer(await client.get(AUTH + 'status', headers=headers)) for headers in ({}, ELSEWHERE)]
        return statuses, [(await client.post(AUTH + path, json={})).status for path in COMFY_POSTS]

    (on_this_machine, elsewhere), comfy = talk(table, conversation)
    assert [(route.method, route.path.removeprefix(AUTH)) for route in table] == routes
    assert comfy == [404, 404]
    if routes:
        assert (list(on_this_machine[1]), list(elsewhere[1])) == ([*STATUS, 'server'], STATUS)
        assert list(on_this_machine[1]['server']) == LINES + (['wrong_value'] if config is WRONG_SESSION else [])


def test_without_the_list_the_password_login_needs_nothing_of_the_login_with_an_account(start_without_the_comfy_login):
    async def conversation(client):
        await set_password(client)
        session = (await test_manager_login_routes.log_in(client)).cookies['cm_session']
        return await listed(client, with_session(session))

    assert talk(start_without_the_comfy_login(ON), conversation) == LET_IN


START_OF_THE_MANAGER = """
    import json, os, sys, types
    package, folder = sys.argv[1:]
    sys.path.insert(0, os.path.dirname(package))
    options = types.SimpleNamespace(enable_manager=True, enable_manager_legacy_ui=True, listen='127.0.0.1', tls_keyfile='k', tls_certfile='c', windows_standalone_build=False)
    def module(name, **attributes):
        sys.modules[name] = types.ModuleType(name)
        vars(sys.modules[name]).update(attributes)
    from aiohttp import web
    flags = {}
    module('comfy'), module('comfy.cli_args', args=options)
    module('comfy_api', feature_flags=types.SimpleNamespace(SERVER_FEATURE_FLAGS=flags))
    module('server', PromptServer=types.SimpleNamespace(instance=types.SimpleNamespace(routes=web.RouteTableDef())))
    module('nodes', EXTENSION_WEB_DIRS={})
    import comfyui_manager
    for name in ('manager_server', 'share_3rdparty', 'manager_core'):
        module('comfyui_manager.legacy.' + name, get_config=lambda: {'network_mode': 'public'}, boot_id='0' * 32)
        setattr(__import__('comfyui_manager.legacy', fromlist=['x']), name, sys.modules['comfyui_manager.legacy.' + name])
    from comfyui_manager.common import context
    context.comfy_path, context.manager_files_path, context.manager_config_path = folder, folder, folder + '/config.ini'
    comfyui_manager.start()
    print(json.dumps([flags['extension']['manager'], [name for name in ('jwt', 'comfyui_manager.common.comfy_login') if name in sys.modules]]))
"""


@pytest.mark.parametrize('content, flags, modules', [
    (None, {'supports_csrf_post': True, 'requires_login': True}, []),
    (SHARED, {'supports_csrf_post': True, 'requires_login': True, 'login_is_by_comfy_account': True}, ['jwt', 'comfyui_manager.common.comfy_login']),
], ids=['no list', 'list'])
def test_only_with_the_list_comfyui_announces_and_loads_the_login_with_an_account(tmp_path, content, flags, modules):
    (tmp_path / 'config.ini').write_text(ON)
    if content is not None:
        (tmp_path / 'allowed_comfy_accounts.list').write_text(content)
    ran = subprocess.run([sys.executable, '-c', textwrap.dedent(START_OF_THE_MANAGER), str(PACKAGE), str(tmp_path)], capture_output=True, text=True)

    assert ran.returncode == 0, ran.stderr
    assert ran.stdout.splitlines()[-1] == str([flags, modules]).replace("'", '"').replace('True', 'true')
