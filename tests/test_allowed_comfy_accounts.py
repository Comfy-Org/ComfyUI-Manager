import json
import logging
import os
import sys
import time
from types import SimpleNamespace

import pytest

import test_cm_cli_login
import test_cm_cli_output
import test_manager_login_routes
from login_testutil import manager_login
from test_manager_login_routes import AUTH, BROKEN, ELSEWHERE, ON, OTHERS, POSTS, WRONG_SESSION, answer, login_gate, post, set_password, status_of, talk, with_session

context = test_manager_login_routes.context
routes_module = test_manager_login_routes.routes_module
start_password_login = test_manager_login_routes.start
manager = test_cm_cli_output.manager
core = test_cm_cli_output.core
cm_cli = test_cm_cli_output.cm_cli
ini = test_cm_cli_login.ini
reset = test_cm_cli_login.reset

NoList = manager_login.NoList
SHARED = 'alice@example.com\nbob@example.com\n'
OFF = '[default]\nlogin_session = disable\n'
LOCK = 'Recommended: lock the permissions of allowed_comfy_accounts.list, so that the account that runs ComfyUI can read it and cannot change it.'
PASSWORD_POSTS = [path for path in POSTS if path != 'logout']
PERMISSIONS = pytest.mark.skipif(sys.platform == 'win32' or os.geteuid() == 0, reason='needs permissions that stop this user')

LATIN_1 = 'alice@example.com\ncafé@example.com\n'.encode('latin-1')
UNREADABLE = {'Latin-1': LATIN_1, 'UTF-16': SHARED.encode('utf-16'), 'UTF-16 without its mark': SHARED.encode('utf-16-le')}
NAMES_NOBODY = {'an empty file': '', 'empty lines': '\n  \n\t\r\n', 'only comments': '# alice@example.com\n  # bob@example.com', 'only a mark of UTF-8': '\ufeff'}


@pytest.fixture
def start(start_password_login, routes_module):
    routes_module.args.enable_manager_legacy_ui = True
    return start_password_login


@pytest.fixture
def accounts(start_password_login, tmp_path):
    path = tmp_path / 'user/__manager/allowed_comfy_accounts.list'

    def write(content):
        path.write_bytes(content if isinstance(content, bytes) else content.encode())

    write.path = path
    return write


def said(caplog):
    return [record.getMessage().removeprefix('[ComfyUI-Manager] ') for record in caplog.records if record.name == 'root']


async def listed(client, headers=None):
    return await answer(await client.get('/v2/customnode/installed', headers=headers))


async def answers_here_and_elsewhere(client):
    return [await listed(client, headers) for headers in ({}, ELSEWHERE)] + [await post(client, path, headers=headers) for headers in ({}, ELSEWHERE) for path in POSTS]


def read(tmp_path, content):
    path = tmp_path / 'accounts-under-test.list'
    path.write_bytes(content if isinstance(content, bytes) else content.encode())
    return manager_login.read_allowed_accounts(str(path))


def test_the_file_is_read_like_the_other_list_of_the_manager(tmp_path):
    allowed = read(tmp_path, '\ufeffAlice@Example.com\r\n\r\n# carol@example.com\r\n  bob@example.com # the second one\r\ndave@example.com')

    assert allowed == {'alice@example.com', 'bob@example.com', 'dave@example.com'}


@pytest.mark.parametrize('content', UNREADABLE.values(), ids=UNREADABLE)
def test_a_file_that_is_not_text_in_utf_8_is_unreadable(tmp_path, content):
    assert read(tmp_path, content) is NoList.UNREADABLE


@pytest.mark.parametrize('content', NAMES_NOBODY.values(), ids=NAMES_NOBODY)
def test_a_file_that_names_nobody_is_readable(tmp_path, content):
    assert read(tmp_path, content) == frozenset()


def test_only_a_file_that_is_not_there_is_absent(tmp_path):
    def state_of(name):
        return manager_login.read_allowed_accounts(str(tmp_path / name))

    (tmp_path / 'folder').mkdir()
    assert (state_of('none'), state_of('folder')) == (NoList.ABSENT, NoList.UNREADABLE)
    if sys.platform != 'win32':
        (tmp_path / 'link').symlink_to(tmp_path / 'gone')
        assert state_of('link') is NoList.UNREADABLE


@PERMISSIONS
def test_a_file_that_may_not_be_read_turns_the_manager_off(start, accounts):
    accounts(SHARED)
    accounts.path.chmod(0)

    assert talk(start(OFF), listed) == (403, {'error': 'login_cannot_be_disabled'})
    assert talk(start(ON), listed) == (403, {'error': 'allowed_accounts_unreadable'})


@pytest.mark.parametrize('content', [SHARED, LATIN_1, ''], ids=['readable', 'unreadable', 'empty'])
@pytest.mark.parametrize('config', [OFF, '[default]\nuse_uv = True\n', '[default]\n# login_session = always\n', OFF + BROKEN], ids=['disable', 'no line', 'comment', 'broken file'])
def test_while_the_file_exists_the_login_cannot_be_disabled(start, accounts, config, content):
    accounts(content)

    async def conversation(client):
        explained = [(await client.get(AUTH + path)).status for path in ('status', 'page')]
        return await answers_here_and_elsewhere(client), explained, (await client.get('/queue')).status

    refused, explained, queue = talk(start(config, https=False), conversation)
    assert refused == [(403, {'error': 'login_cannot_be_disabled'})] * len(refused)
    assert (explained, queue) == ([200, 200], 200)


@pytest.mark.parametrize('content', [SHARED, LATIN_1], ids=['readable', 'unreadable'])
def test_a_wrong_login_session_is_said_before_the_file(start, accounts, content):
    accounts(content)
    refused = talk(start(WRONG_SESSION), answers_here_and_elsewhere)

    assert refused == [(403, {'error': 'login_session_invalid'})] * len(refused)


@pytest.mark.parametrize('config', [ON, OTHERS], ids=['always', 'non-loopback'])
@pytest.mark.parametrize('https', [True, False], ids=['https', 'http'])
def test_a_file_that_cannot_be_read_turns_the_manager_off_for_everybody(start, accounts, config, https):
    cookie = talk(start(ON), set_password)
    accounts(LATIN_1)

    async def conversation(client):
        return [*await answers_here_and_elsewhere(client), await listed(client, with_session(cookie))]

    refused = talk(start(config, https), conversation)
    assert refused == [(403, {'error': 'allowed_accounts_unreadable'})] * len(refused)


@pytest.mark.parametrize('https', [True, False], ids=['https', 'http'])
@pytest.mark.parametrize('config', [ON, OTHERS], ids=['always', 'non-loopback'])
def test_with_the_file_the_password_logs_nobody_in_and_cannot_be_set(start, accounts, config, https):
    talk(start(ON), set_password)
    accounts(SHARED)

    async def conversation(client):
        return [await post(client, path, headers=headers) for headers in ({}, ELSEWHERE) for path in PASSWORD_POSTS]

    refused = talk(start(config, https), conversation)
    assert refused == [(409, {'error': 'password_login_off'})] * len(refused)


NO_ACCOUNT = (403, {'error': 'no_allowed_account'})
NEEDS_LOGIN, NEEDS_HTTPS, LET_IN = (401, {'error': 'login_required'}), (403, {'error': 'login_requires_https'}), (200, 'the list')


@pytest.mark.parametrize('content, refusal', [(SHARED, NEEDS_LOGIN), *((content, NO_ACCOUNT) for content in NAMES_NOBODY.values())], ids=['accounts', *NAMES_NOBODY])
def test_who_needs_a_session_is_refused_and_told_whether_the_file_names_an_account(start, accounts, content, refusal):
    accounts(content)

    async def conversation(client):
        return [await listed(client), await listed(client, ELSEWHERE)]

    assert talk(start(ON), conversation) == [refusal, refusal]
    assert talk(start(OTHERS), conversation) == [LET_IN, refusal]
    assert talk(start(OTHERS, https=False), conversation) == [LET_IN, NEEDS_HTTPS]


@pytest.fixture
def login_with(tmp_path):
    def login_with(content=None):
        accounts = read(tmp_path, content) if content is not None else NoList.ABSENT
        return manager_login.Login(manager_login.SessionRule.ALWAYS, True, str(tmp_path / 'config.ini'), str(tmp_path), accounts)

    return login_with


def test_a_logout_ends_the_sessions_of_that_account_and_of_nobody_else(login_with):
    login = login_with(SHARED)
    alice, alice_elsewhere, bob = (login.sessions.issue(account) for account in ('alice@example.com', 'alice@example.com', 'bob@example.com'))

    def valid(*tokens):
        return [login.sessions.is_valid(token) for token in tokens]

    assert valid(alice, alice_elsewhere, bob) == [True, True, True]
    login.sessions.log_out(alice)
    again = login.sessions.issue('alice@example.com')
    login.sessions.log_out(alice)
    assert valid(alice, alice_elsewhere, bob, again) == [False, False, True, True]


def test_a_logout_with_a_session_that_lasted_its_seven_days_ends_no_other(login_with, monkeypatch):
    clock = SimpleNamespace(now=1_800_000_000.0)
    monkeypatch.setattr(manager_login, 'time', SimpleNamespace(time=lambda: clock.now, monotonic=time.monotonic))
    sessions = login_with(SHARED).sessions
    old = sessions.issue('alice@example.com')
    clock.now += 7 * 24 * 60 * 60
    new = sessions.issue('alice@example.com')
    sessions.log_out(old)

    assert (sessions.is_valid(old), sessions.is_valid(new)) == (False, True)


def test_a_session_of_the_password_ends_when_the_file_comes_and_does_not_return_when_it_goes(start, accounts):
    cookie = talk(start(ON), set_password)

    async def conversation(client):
        return await listed(client, with_session(cookie))

    accounts(SHARED)
    assert talk(start(ON), conversation) == NEEDS_LOGIN
    accounts.path.unlink()
    assert talk(start(ON), conversation) == NEEDS_LOGIN


def test_the_file_is_read_when_comfyui_starts(start, accounts):
    async def conversation(client):
        accounts(SHARED)
        return await listed(client)

    assert talk(start(ON), conversation) == NEEDS_LOGIN


@pytest.mark.parametrize('content, says', [(SHARED, 'some'), ('', 'none'), (LATIN_1, 'unreadable')], ids=['accounts', 'nobody', 'unreadable'])
def test_the_status_says_whether_the_file_names_an_account(start, accounts, content, says):
    accounts(content)
    status = status_of(start(ON), ELSEWHERE)

    assert (status['allowed_accounts'], status['session_required'], status['logged_in']) == (says, True, False)


@pytest.mark.parametrize('content', [SHARED, LATIN_1], ids=['readable', 'unreadable'])
@pytest.mark.parametrize('config', [ON, OTHERS, OFF, WRONG_SESSION], ids=['always', 'non-loopback', 'disable', 'wrong value'])
def test_a_browser_on_another_machine_gets_no_path_and_no_account(start, accounts, tmp_path, config, content):
    accounts(content)
    seen = json.dumps(status_of(start(config), ELSEWHERE))

    assert not [secret for secret in (str(tmp_path), 'example.com', 'alwyas', 'chmod', 'server') if secret in seen]


def test_a_browser_on_this_machine_gets_no_account_either(start, accounts):
    accounts(SHARED)

    assert 'example.com' not in json.dumps(status_of(start(ON)))


@pytest.mark.parametrize('system, line', [('Linux', 'chmod a-w "{}"'), ('Darwin', 'chmod a-w "{}"'), ('Windows', None)])
def test_a_browser_on_this_machine_gets_the_line_that_locks_the_file(start, accounts, routes_module, monkeypatch, system, line):
    accounts(SHARED)
    monkeypatch.setattr(routes_module, 'platform', SimpleNamespace(system=lambda: system))
    server = status_of(start(ON))['server']

    assert (server['accounts_path'], server['accounts_writable']) == (str(accounts.path), True)
    assert server.get('lock_accounts') == (line and line.format(accounts.path))


@PERMISSIONS
def test_a_file_that_is_locked_while_comfyui_runs_counts_as_locked(start, accounts):
    accounts(SHARED)
    routes = start(ON)
    accounts.path.chmod(0o444)

    assert status_of(routes)['server']['accounts_writable'] is False


@pytest.mark.skipif(sys.platform == 'win32', reason='needs the modes of a file')
def test_root_is_not_told_again_to_lock_a_file_that_is_locked(login_with, tmp_path, monkeypatch):
    path = tmp_path / 'allowed_comfy_accounts.list'
    path.write_text(SHARED)
    login = login_with(SHARED)
    before = login.is_accounts_file_writable()
    path.chmod(0o444)

    def open_as_root_whatever_the_mode_of_the_file(path, _):
        return open(path, 'rb')

    monkeypatch.setattr(manager_login, 'open', open_as_root_whatever_the_mode_of_the_file, raising=False)

    assert (before, login.is_accounts_file_writable()) == (True, False)


@pytest.mark.parametrize('config, reads', [(OFF, 'disable'), ('[default]\nlogin_session = Disable\n', 'Disable'), ('[default]\n', None)], ids=['disable', 'other spelling', 'no line'])
def test_a_browser_on_this_machine_gets_what_login_session_reads(start, accounts, config, reads):
    accounts(SHARED)

    assert status_of(start(config))['server'].get('wrong_value') == reads


def test_without_the_file_the_manager_neither_makes_one_nor_speaks_of_it(start, tmp_path, caplog):
    with caplog.at_level(logging.DEBUG):
        status = status_of(start(ON))

    assert 'accounts' not in json.dumps([status, said(caplog)])
    assert not (tmp_path / 'user/__manager/allowed_comfy_accounts.list').exists()


HTTP = ['The login works only over HTTPS, so the Manager is off until ComfyUI is started over HTTPS.', 'Open the Manager in a browser on this machine: it shows the lines to paste.']


@pytest.mark.parametrize('config, https, content, lines', [
    (OFF, True, SHARED, ['The login cannot be disabled while allowed_comfy_accounts.list exists, so the Manager is off.',
                         'Set login_session to always or non-loopback in config.ini of the Manager, or take allowed_comfy_accounts.list away. Then restart ComfyUI.']),
    (WRONG_SESSION, True, SHARED, ['login_session in config.ini of the Manager has a value the Manager does not know, so the Manager is off.',
                                   'Set it to disable, always or non-loopback, then restart ComfyUI.']),
    (OTHERS, False, LATIN_1, ['allowed_comfy_accounts.list cannot be read, so the Manager is off.',
                              'Make it a text file in UTF-8 that the account that runs ComfyUI can read, then restart ComfyUI.']),
    (ON, False, SHARED, ['The Manager login is on (login_session = always), but ComfyUI was started over HTTP.', *HTTP,
                         'To use the Manager without a login: take allowed_comfy_accounts.list away, and login_session = disable in config.ini of the Manager.']),
    (ON, True, SHARED, ['The Manager login is on. allowed_comfy_accounts.list names 2 Comfy account(s).']),
    (OTHERS, True, '', ['The Manager login is on for other machines. allowed_comfy_accounts.list names 0 Comfy account(s).',
                        'Nobody can log in yet: write the e-mail address of a Comfy account into allowed_comfy_accounts.list, then restart ComfyUI.']),
    (ON + 'network_mode = Offline\n', True, SHARED, ['The Manager login is on. allowed_comfy_accounts.list names 2 Comfy account(s).',
                                                     'Nobody can log in with network_mode = offline, because the Manager needs the public keys of Comfy Cloud.']),
], ids=['disable', 'wrong value', 'unreadable', 'http', 'accounts', 'no account, non-loopback', 'offline'])
def test_what_the_terminal_says_of_the_file(start, accounts, tmp_path, caplog, config, https, content, lines):
    accounts(content)
    with caplog.at_level(logging.DEBUG):
        start(config, https)

    assert said(caplog) == [*lines, LOCK]
    assert all(line.isascii() and str(tmp_path) not in line and 'example.com' not in line for line in said(caplog))


def test_with_the_new_ui_the_terminal_says_that_nobody_can_log_in_there(start, routes_module, accounts, caplog):
    accounts(SHARED)
    routes_module.args.enable_manager_legacy_ui = False
    with caplog.at_level(logging.DEBUG):
        start(ON)

    assert 'Nobody can log in with the new UI of the Manager, which has no login with a Comfy account yet. Start ComfyUI with --enable-manager-legacy-ui.' in said(caplog)


def test_over_http_the_terminal_does_not_ask_for_a_password_beside_the_file(start, accounts, caplog):
    accounts(SHARED)
    with caplog.at_level(logging.DEBUG):
        start(OTHERS, https=False)

    assert not [line for line in said(caplog) if 'password' in line]


@PERMISSIONS
def test_the_terminal_does_not_advise_to_lock_a_file_that_is_locked(start, accounts, caplog):
    accounts(SHARED)
    accounts.path.chmod(0o444)
    with caplog.at_level(logging.DEBUG):
        start(OFF)

    assert len(said(caplog)) == 2 and LOCK not in said(caplog)


@pytest.mark.parametrize('config, content, required', [(OTHERS, SHARED, False), (OTHERS, LATIN_1, True), (OFF, SHARED, True)], ids=['non-loopback', 'unreadable', 'disable'])
def test_the_status_says_whether_a_browser_on_this_machine_needs_a_session(start, accounts, config, content, required):
    accounts(content)

    assert status_of(start(config))['session_required'] is required
    assert login_gate() is not None


@pytest.mark.parametrize('content', [SHARED, LATIN_1, ''], ids=['readable', 'unreadable', 'empty'])
@pytest.mark.parametrize('config', [None, '[default]\nlogin_session = always\n'], ids=['before the first start', 'the login is on'])
def test_cm_cli_writes_no_token_that_would_not_be_used(reset, ini, cm_cli, config, content):
    accounts = ini.parent / 'allowed_comfy_accounts.list'
    accounts.write_bytes(content if isinstance(content, bytes) else content.encode())
    if config is not None:
        ini.write_text(config)

    assert reset(ask=lambda prompt: pytest.fail('asked for a token')) == 1
    assert cm_cli.said() == [f'The password is not used while allowed_comfy_accounts.list exists. Nothing was changed: {accounts}']
    assert (ini.read_text() if ini.exists() else None) == config
