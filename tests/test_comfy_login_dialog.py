import json
from types import SimpleNamespace

import pytest

import test_allowed_comfy_accounts
import test_comfy_login
import test_login_dialog
from comfy_cloud_testutil import TOKEN_ROUTE
from login_testutil import manager_login
from test_allowed_comfy_accounts import LATIN_1, LOCK, OFF, PERMISSIONS, SHARED
from test_login_dialog import (
    ANSWERED, BOX, MENU, NO_TOKEN, PAGE, SETTINGS, SHARE_IS_HIDDEN, SNAPSHOTS, STOP, STOPS, add_the_buttons, end_the_session_with_the_menu_open, fill,
    legacy_ui, load_legacy_ui, message, press, setting, stop_the_queue, title, toggle_manager, with_password,
)
from test_manager_login_routes import ON, OTHERS, WRONG_SESSION, login_gate

context = test_login_dialog.context
routes_module = test_login_dialog.routes_module
start_password_login = test_allowed_comfy_accounts.start_password_login
start = test_allowed_comfy_accounts.start
accounts = test_allowed_comfy_accounts.accounts
certificate = test_login_dialog.certificate
comfyui = test_login_dialog.comfyui
stand_in = test_comfy_login.stand_in
cloud = test_comfy_login.cloud


STAND_IN_FOR_THE_FRONTEND = """async ({ issuer, route, account, api_key }) => {
    const { app } = await import('/scripts/app.js');
    const { api } = await import('/scripts/api.js');
    api.getServerFeature = (name) => ['extension.manager.requires_login', 'extension.manager.login_is_by_comfy_account'].includes(name);
    window.frontend = { account, api_key, opened: [] };
    window.signIn = (account) => { frontend.account = account; frontend.close(); };
    const extensionManager = {
        ...app.extensionManager,
        user: {
            get isLoggedIn() { return Boolean(frontend.account || frontend.api_key); },
            async requestInstanceToken(nonce) {
                if(frontend.result) {
                    return frontend.result;
                }
                if(!frontend.account) {
                    return { status: 'sign_in_required' };
                }
                const response = await fetch(issuer + route, { method: 'POST', credentials: 'omit', body: JSON.stringify({ nonce }),
                    headers: { Authorization: `Bearer ${frontend.account}`, 'Content-Type': 'application/json' } });
                const body = await response.json();
                return response.ok ? { status: 'ok', token: body.token } : { status: 'refused', httpStatus: response.status, code: body.code };
            }
        },
        command: { execute(id) { frontend.opened.push(id); return new Promise((resolve) => frontend.close = resolve); } }
    };
    Object.defineProperty(app, 'extensionManager', { configurable: true, get: () => extensionManager, set: (parts) => Object.assign(extensionManager, parts) });
}"""

SIGN_IN = 'Comfy.User.OpenSignInDialog'
NOT_ALLOWED = 'This Comfy account may not use the Manager'


@pytest.fixture
def manager(comfyui, cloud):
    def manager(config=ON, account='alice@example.com', api_key=False, opens=True, **options):
        it = comfyui(config, **options)
        it.load = lambda: load_legacy_ui(it).page.evaluate(STAND_IN_FOR_THE_FRONTEND, {'issuer': cloud.issuer, 'route': TOKEN_ROUTE, 'account': account, 'api_key': api_key})
        it.load()
        if opens:
            toggle_manager(it)
        return it

    return manager


def posts(it):
    return [path.rpartition('/auth/')[2] for _, path in it.seen if '/auth/' in path and not path.endswith('/status')]


def cookies(it):
    return [cookie['name'] for cookie in it.browsing.cookies() if cookie['name'].startswith('cm_')]


def count_dialogs(it):
    it.page.evaluate("""() => {
        window.dialogs = 0;
        new MutationObserver(() => dialogs += document.querySelectorAll('#cm-message-dialog').length).observe(document.body, { childList: true, subtree: true });
    }""")


def dialogs(it):
    return it.page.evaluate('dialogs + frontend.opened.length + window.length')


def opened(it):
    it.page.wait_for_function('frontend.opened.length > 0')
    return it.page.evaluate('frontend.opened')


@pytest.mark.parametrize('config', [ON, OTHERS], ids=['always', 'non-loopback'])
def test_a_person_who_is_signed_in_to_comfyui_gets_the_manager_with_no_dialog(manager, config):
    it = manager(config, opens=False)
    count_dialogs(it)
    toggle_manager(it)

    it.page.wait_for_selector(MENU)
    assert dialogs(it) == 0
    assert (posts(it), cookies(it)) == ((['comfy/nonce', 'comfy/login'], ['cm_session']) if config is ON else ([], []))
    assert it.page.locator(MENU + ' h2').inner_text().strip() == 'ComfyUI Manager V4.4.3'


def test_a_session_that_is_there_asks_for_no_other_token(manager, cloud):
    it = manager()
    it.page.wait_for_selector(MENU)
    toggle_manager(it)
    toggle_manager(it)

    it.page.wait_for_selector(MENU)
    assert posts(it) == ['comfy/nonce', 'comfy/login']


def test_an_address_that_is_not_verified_is_no_obstacle(manager, cloud):
    cloud.verified['alice@example.com'] = False

    manager().page.wait_for_selector(MENU)


def test_a_person_who_is_signed_out_signs_in_to_comfyui_and_the_manager_opens_by_itself(manager):
    it = manager(account=None)

    assert opened(it) == [SIGN_IN]
    assert it.page.locator(BOX).count() == 0
    it.page.evaluate("signIn('alice@example.com')")
    it.page.wait_for_selector(MENU)
    assert it.page.locator(BOX).count() == 0
    assert it.page.evaluate('frontend.opened') == [SIGN_IN]


def test_a_person_who_closes_the_sign_in_dialog_is_left_alone_and_can_try_again(manager):
    it = manager(account=None)
    opened(it)
    it.page.evaluate('frontend.close()')
    it.page.wait_for_timeout(300)

    assert it.page.locator(f'{BOX}, {MENU}').count() == 0
    toggle_manager(it)
    it.page.wait_for_function('frontend.opened.length == 2')
    it.page.evaluate("signIn('alice@example.com')")
    it.page.wait_for_selector(MENU)


def test_an_api_key_is_told_that_it_is_no_account(manager):
    it = manager(account=None, api_key=True)
    opened(it)
    it.page.evaluate('frontend.close()')

    title(it, 'An API key cannot log in to the Manager')
    assert 'Sign in to ComfyUI with your Comfy account instead. Then open the Manager again.' in message(it)


@pytest.mark.parametrize('frontend', ['delete app.extensionManager.user.requestInstanceToken', 'delete app.extensionManager.user', 'delete app.extensionManager'], ids=['no function', 'no user', 'no manager'])
@pytest.mark.parametrize('elsewhere', [False, True], ids=['here', 'elsewhere'])
def test_a_frontend_that_is_too_old_is_said(manager, accounts, frontend, elsewhere):
    it = manager(opens=False, elsewhere=elsewhere)
    it.page.evaluate("async (code) => { const { app } = await import('/scripts/app.js'); new Function('app', code)(app); }", frontend)
    toggle_manager(it)

    title(it, 'The ComfyUI frontend is too old for this login')
    said = message(it)
    assert 'Update ComfyUI together with its requirements, which include the frontend. Restart it, then reload this page.' in said
    assert f'To log in with the password instead, take {"allowed_comfy_accounts.list" if elsewhere else accounts.path} away and restart ComfyUI.' in said
    press(it, 'Close')
    assert it.page.locator(MENU).count() == 0
    assert posts(it) == []


@pytest.mark.parametrize('status, code, words', [
    (401, 'UNAUTHORIZED', 'Comfy Cloud no longer accepts the sign-in of this page. Sign out in ComfyUI and sign in again. Then open the Manager again.'),
    (401, 'TOKEN_REVOKED', 'Comfy Cloud no longer accepts the sign-in of this page. Sign out in ComfyUI and sign in again. Then open the Manager again.'),
    (429, 'rate_limited', 'Your account has logged in too many times within an hour. Try again later.'),
    (403, 'something_new', 'Comfy Cloud did not confirm your Comfy account (something_new).'),
    (502, None, 'Comfy Cloud did not confirm your Comfy account (HTTP 502).'),
])
def test_a_refusal_of_comfy_cloud_is_said(manager, cloud, status, code, words):
    cloud.refusal = status, {'code': code} if code else {}
    it = manager()

    title(it, 'Comfy Cloud refused the login')
    assert words in message(it)
    assert (posts(it), cookies(it)) == (['comfy/nonce'], [])


def test_a_comfy_cloud_that_does_not_answer_the_browser_is_said(manager):
    it = manager(opens=False)
    it.page.evaluate("() => { frontend.result = { status: 'unavailable' }; }")
    toggle_manager(it)

    title(it, 'Comfy Cloud does not answer')
    assert 'this browser got no answer from it' in message(it)
    press(it, 'Close')
    it.page.evaluate('() => { delete frontend.result; }')
    toggle_manager(it)
    it.page.wait_for_selector(MENU)


def test_a_comfy_cloud_that_does_not_answer_the_manager_is_said(manager, cloud):
    cloud.jwks_instead = {'status': 500}
    it = manager()

    title(it, 'The Manager cannot reach Comfy Cloud')


def test_with_network_mode_offline_nobody_is_asked(manager, cloud):
    it = manager(test_comfy_login.OFFLINE)

    title(it, 'No login with network_mode = offline')
    assert cloud.seen == []


def test_a_token_that_the_manager_does_not_accept_is_said(manager):
    it = manager(opens=False)
    it.page.evaluate("() => { frontend.result = { status: 'ok', token: 'a.b.c' }; }")
    toggle_manager(it)

    title(it, 'The login did not work')
    assert 'The Manager did not accept the login (token_invalid). The terminal of ComfyUI says more.' in message(it)


def test_a_login_that_took_too_long_is_said(manager, cloud):
    it = manager(opens=False)
    it.page.evaluate("(token) => { frontend.result = { status: 'ok', token }; }", cloud.token('n' * 43))
    toggle_manager(it)

    title(it, 'The login took too long')
    assert 'This login was not finished in time. Open the Manager again.' in message(it)
    press(it, 'Close')
    it.page.evaluate('() => { delete frontend.result; }')
    toggle_manager(it)
    it.page.wait_for_selector(MENU)


@pytest.mark.parametrize('elsewhere', [False, True], ids=['here', 'elsewhere'])
def test_an_account_that_may_not_log_in_is_named_and_shown_the_ways_on(manager, accounts, elsewhere, tmp_path):
    accounts(SHARED)
    it = manager(account='mallory@example.com', opens=False, elsewhere=elsewhere)
    if elsewhere:
        it.page.route('**/v2/manager/auth/comfy/login', lambda route: route.fulfill(status=403, content_type='application/json', body=json.dumps({'error': 'account_not_allowed', 'account': 'mallory@example.com'})))
    toggle_manager(it)

    title(it, NOT_ALLOWED)
    said = message(it)
    assert 'You are signed in to ComfyUI as mallory@example.com, and allowed_comfy_accounts.list of this ComfyUI does not name this account.' in said
    assert 'Sign out in ComfyUI and sign in with an account that may use the Manager.' in said
    assert (f'Add it to {accounts.path} and restart ComfyUI.' in said, str(tmp_path) in said) == (not elsewhere, not elsewhere)
    assert not [name for name in ('alice', 'bob') if name in said]
    press(it, 'Close')
    assert it.page.locator(MENU).count() == 0


@pytest.mark.parametrize('change', ['manager.onAuthUserLogout()', "manager.onAuthUserResolved({ id: 'bob' })"], ids=['signs out', 'changes the account'])
def test_the_session_ends_when_the_person_leaves_the_account_in_comfyui(manager, change):
    it = manager(opens=False)
    it.page.evaluate("manager.onAuthUserResolved({ id: 'alice' })")
    toggle_manager(it)
    it.page.wait_for_selector(MENU)
    assert it.page.locator(MENU).get_by_role('button', name='Log out').count() == 0
    it.page.evaluate("manager.onAuthUserResolved({ id: 'alice' })")
    it.page.wait_for_timeout(200)
    assert cookies(it) == ['cm_session']

    with it.page.expect_response('**/auth/logout'):
        it.page.evaluate(change)
    assert cookies(it) == []
    assert posts(it) == ['comfy/nonce', 'comfy/login', 'logout']


def test_without_the_list_a_sign_out_of_comfyui_sends_the_manager_nothing(comfyui):
    it = load_legacy_ui(comfyui())
    it.page.wait_for_timeout(300)
    before = list(it.seen)
    it.page.evaluate("() => { manager.onAuthUserResolved({ id: 'alice' }); manager.onAuthUserResolved({ id: 'bob' }); manager.onAuthUserLogout(); }")
    it.page.wait_for_timeout(300)

    assert it.seen == before


def restart(it):
    login_gate().login.sessions = manager_login.Sessions()
    it.page.route('**/v2/manager/auth/status', lambda route: route.fulfill(json={**route.fetch().json(), 'boot_id': '0' * 31 + '2'}))
    it.seen.clear()


LOGIN_AGAIN = ['comfy/nonce', 'comfy/login']


def test_after_a_restart_the_next_click_opens_the_manager_with_no_dialog(manager):
    it = manager()
    it.page.wait_for_selector(MENU)
    toggle_manager(it)
    count_dialogs(it)
    restart(it)
    toggle_manager(it)

    it.page.wait_for_selector(MENU)
    assert (dialogs(it), posts(it)) == (0, LOGIN_AGAIN)


def test_after_a_restart_an_action_of_the_open_menu_goes_on_with_no_dialog(manager):
    it = manager()
    it.page.wait_for_selector(MENU)
    count_dialogs(it)
    restart(it)
    it.page.locator(MENU).get_by_role('button', name='Snapshot Manager').click()

    it.page.wait_for_selector('text=the snapshot')
    assert [status for status, path in it.seen if path == SNAPSHOTS] == [401, 200]
    assert (dialogs(it), posts(it)) == (0, LOGIN_AGAIN)


def test_an_install_leads_over_the_restart_and_the_reload_back_to_the_manager(manager):
    it = manager()
    it.page.wait_for_selector(MENU)
    it.page.evaluate("import('/extensions/comfyui-manager-legacy/common.js').then(({ askAfterRestart }) => askAfterRestart())")
    restart(it)
    it.page.evaluate("import('/scripts/api.js').then(({ api }) => api.dispatchEvent(new CustomEvent('reconnected')))")
    it.page.get_by_text('you need to refresh the browser').wait_for()
    assert (posts(it), it.page.evaluate('frontend.opened')) == ([], [])

    with it.page.expect_navigation():
        it.page.get_by_role('button', name='Confirm').click()
    it.load()
    count_dialogs(it)
    toggle_manager(it)
    it.page.wait_for_selector(MENU)
    assert (dialogs(it), posts(it)) == (0, LOGIN_AGAIN)


def close_the_sign_in_dialog(it):
    opened(it)
    it.page.evaluate('frontend.close()')


def close_the_reason(it):
    title(it, NOT_ALLOWED)
    press(it, 'Close')


NOT_MADE = pytest.mark.parametrize('account, leave', [(None, close_the_sign_in_dialog), ('mallory@example.com', close_the_reason)], ids=['cancelled', 'refused'])


def become(it, account):
    it.page.evaluate('(account) => { frontend.account = account; }', account)


@NOT_MADE
@SETTINGS
def test_a_setting_goes_back_when_its_login_is_not_made(manager, name, before, chosen, account, leave):
    it = manager()
    add_the_buttons(it)
    errors = []
    it.page.on('pageerror', lambda error: errors.append(str(error)))
    end_the_session_with_the_menu_open(it)
    become(it, account)
    setting(it, name).select_option(chosen)
    leave(it)

    title(it, 'Setting not saved')
    assert 'This browser is not logged in to the Manager.' in message(it)
    assert setting(it, name).input_value() == before
    assert not it.page.evaluate(SHARE_IS_HIDDEN)
    assert errors == []


@SETTINGS
def test_a_setting_is_saved_with_no_dialog_when_the_session_has_ended(manager, name, before, chosen):
    it = manager()
    add_the_buttons(it)
    end_the_session_with_the_menu_open(it)
    count_dialogs(it)
    setting(it, name).select_option(chosen)
    it.page.wait_for_timeout(500)

    assert setting(it, name).input_value() == chosen
    assert it.page.evaluate(SHARE_IS_HIDDEN) == (name == 'Share')
    assert (dialogs(it), [status for status, _ in it.seen if status != 200]) == (0, [401])


@NOT_MADE
@STOPS
def test_a_stop_without_a_login_is_not_said_to_be_done(manager, window, button, account, leave):
    it = manager()
    it.page.wait_for_selector(MENU)
    become(it, account)
    stop_the_queue(it, window, button)
    leave(it)

    title(it, 'Tasks not stopped')
    assert 'This browser is not logged in to the Manager.' in message(it)
    assert it.page.evaluate('window.toasts') == []


@STOPS
def test_a_stop_goes_on_with_no_dialog_when_the_session_has_ended(manager, window, button):
    it = manager()
    it.page.wait_for_selector(MENU)
    count_dialogs(it)
    stop_the_queue(it, window, button)

    it.page.wait_for_function('window.toasts.length')
    assert (it.page.evaluate('window.toasts'), dialogs(it)) == ([STOP], 0)
    assert [status for status, path in it.seen if path == '/v2/manager/queue/reset'] == [401, 200]


@NOT_MADE
@pytest.mark.parametrize('action, said', [('Restore', 'Snapshot not restored'), ('Remove', 'Snapshot not removed'), ('Save snapshot', 'Snapshot not saved')])
def test_an_action_on_a_snapshot_asks_for_the_login_once(manager, action, said, account, leave):
    it = manager()
    it.page.wait_for_selector(MENU)
    it.page.locator(MENU).get_by_role('button', name='Snapshot Manager').click()
    it.page.wait_for_selector('text=the snapshot')
    buttons = it.page.locator('.snapshot-manager button')
    it.browsing.clear_cookies()
    it.seen.clear()
    become(it, account)
    buttons.get_by_text(action, exact=True).click()
    leave(it)

    title(it, said)
    it.page.wait_for_timeout(500)
    assert (it.page.locator(BOX).count(), len(it.page.evaluate('frontend.opened'))) == (1, 1 if account is None else 0)
    assert 'This browser is not logged in to the Manager.' in message(it)
    press(it, 'Close')
    assert it.page.locator(BOX).count() == 0
    assert 'the snapshot' in it.page.locator('.snapshot-manager').inner_text()
    assert buttons.evaluate_all('(buttons) => buttons.every((button) => !button.disabled)')


@pytest.mark.parametrize('option, hidden', [('youml', False), ('none', True)])
def test_the_share_option_that_could_not_be_read_before_the_login_is_read_after_it(manager, monkeypatch, option, hidden):
    monkeypatch.setitem(ANSWERED, '/v2/manager/share_option', option)
    it = manager(opens=False)
    add_the_buttons(it)
    it.page.locator('#shareButton').click()

    it.page.wait_for_selector('h3:text("Share your workflow to YouML.com")' if option == 'youml' else '#shareButton', state='attached', timeout=5000)
    it.page.wait_for_timeout(500)
    assert it.page.evaluate(SHARE_IS_HIDDEN) == hidden


def test_the_nodes_that_were_made_before_the_login_get_their_nodepack(manager):
    it = manager(opens=False)
    it.page.evaluate("""async () => {
        const { app } = await import('/scripts/app.js');
        class Mine { static nodeData = { python_module: 'custom_nodes.my-pack' }; properties = {}; }
        window.made = new Mine();
        window.extension.nodeCreated(made);
        app.graph = { _nodes: [made], extra: {} };
    }""")
    assert it.page.evaluate('made.properties.cnr_id') is None

    toggle_manager(it)
    it.page.wait_for_function('made.properties.cnr_id', timeout=5000)
    assert it.page.evaluate('[made.properties.cnr_id, made.properties.ver]') == ['my-pack', '1.2.3']


DISABLED, UNREADABLE = 'The Manager is off: the login cannot be disabled', 'The Manager is off: allowed_comfy_accounts.list cannot be read'
NOBODY, WRONG, HTTPS = 'Allow a Comfy account first', 'The Manager is off: wrong login_session value', 'The Manager needs HTTPS'

WHY_NOT = pytest.mark.parametrize('config, https, content, name', [
    (OFF, True, SHARED, DISABLED), ('[default]\n', False, LATIN_1, DISABLED), (ON, True, LATIN_1, UNREADABLE), (ON, False, LATIN_1, UNREADABLE),
    (NO_TOKEN, True, '', NOBODY), (ON, False, SHARED, HTTPS), (WRONG_SESSION, True, SHARED, WRONG),
], ids=['disable', 'no line, http', 'unreadable', 'unreadable, http', 'nobody', 'http', 'wrong value'])


def lines(it):
    return it.page.locator(BOX + ' pre').all_inner_texts()


@WHY_NOT
def test_the_legacy_ui_and_the_page_say_why_the_manager_is_off(comfyui, accounts, config, https, content, name):
    accounts(content)

    for it in (legacy_ui(comfyui(config, https)), comfyui(config, https, path=PAGE)):
        title(it, name)
        assert LOCK in message(it)
        assert lines(it)[-1] == f'chmod a-w "{accounts.path}"'
        assert it.page.locator(BOX + '.cm-message-wide').count() == 1
        assert it.page.locator(BOX + ' input').count() == 0
        press(it, 'Close')
        assert it.page.locator(MENU + ':visible').count() == 0


@WHY_NOT
def test_another_machine_is_shown_no_path_no_account_and_no_line_to_lock_the_file(comfyui, accounts, tmp_path, config, https, content, name):
    accounts(content)
    it = legacy_ui(comfyui(config, https, elsewhere=True))

    title(it, name)
    assert not [secret for secret in (str(tmp_path), 'alice', 'chmod', 'Recommended', 'alwyas') if secret in message(it)]
    assert 'on the machine that runs comfyui' in message(it).lower()


@pytest.mark.parametrize('config, reads', [(OFF, 'login_session = disable is in {}.'), ('[default]\n', 'login_session is not set, which means disable, in {}.')], ids=['disable', 'no line'])
def test_a_login_that_cannot_be_disabled_has_two_ways_out(comfyui, accounts, context, config, reads):
    accounts(SHARED)
    it = legacy_ui(comfyui(config))

    title(it, DISABLED)
    said = message(it)
    assert 'The login cannot be disabled while allowed_comfy_accounts.list exists. The Manager is off until this is put right. The rest of ComfyUI works.' in said
    assert reads.format(context.manager_config_path) + f' The allowed accounts are in {accounts.path}.' in said
    assert it.page.locator(BOX + ' li').all_inner_texts() == [
        'Keep the login\nIn config.ini of the Manager, set login_session to always or non-loopback.', 'Use the Manager with no login\nTake allowed_comfy_accounts.list away.']


@pytest.mark.parametrize('elsewhere', [False, True], ids=['here', 'elsewhere'])
def test_a_file_that_names_nobody_is_told_apart_and_shown_how_to_fill(comfyui, accounts, elsewhere):
    accounts('# nobody yet\n')
    it = legacy_ui(comfyui(ON, elsewhere=elsewhere))

    title(it, NOBODY)
    assert 'it names no account yet. So the Manager is off. The rest of ComfyUI works.' in message(it)
    assert lines(it)[0] == 'you@example.com'
    assert f'To log in with the password, take {"allowed_comfy_accounts.list" if elsewhere else accounts.path} away and restart ComfyUI.' in message(it)


@pytest.mark.parametrize('content, reason', [(None, 'No login. The Manager works as it always did.'), (SHARED, 'No login. Possible only when there is no allowed_comfy_accounts.list.')],
                         ids=['no file', 'file'])
def test_the_value_that_disables_the_login_is_offered_only_without_the_file(comfyui, accounts, content, reason):
    if content is not None:
        accounts(content)
    it = legacy_ui(comfyui(WRONG_SESSION))

    title(it, WRONG)
    assert it.page.locator(BOX + ' li').first.inner_text() == 'disable\n' + reason


def test_over_http_the_dialog_leads_to_a_certificate_and_past_the_file(comfyui, accounts):
    accounts(SHARED)
    it = legacy_ui(comfyui(ON, https=False))

    title(it, HTTPS)
    said = message(it)
    assert 'To use the Manager without a login instead, take allowed_comfy_accounts.list away and set login_session = disable in config.ini of the Manager.' in said
    assert ' -m cm_cli make-cert --out ' in lines(it)[0]


def test_on_windows_the_advice_names_the_place_and_has_no_line(comfyui, accounts, routes_module, monkeypatch):
    accounts(SHARED)
    monkeypatch.setattr(routes_module, 'platform', SimpleNamespace(system=lambda: 'Windows'))
    it = legacy_ui(comfyui(OFF))

    title(it, DISABLED)
    assert LOCK + ' On Windows this is done in the Properties of the file, under Security.' in message(it)
    assert lines(it) == []


@PERMISSIONS
@WHY_NOT
def test_the_advice_is_gone_once_the_file_is_locked(comfyui, accounts, config, https, content, name):
    accounts(content)
    accounts.path.chmod(0o444)
    it = legacy_ui(comfyui(config, https))

    title(it, name)
    assert 'Recommended' not in message(it)
    assert not [line for line in lines(it) if 'chmod' in line]


def test_the_page_leads_to_the_manager_in_comfyui_and_loads_nothing_from_outside(comfyui, cloud):
    it = comfyui(path=PAGE)

    title(it, 'Open the Manager in ComfyUI')
    assert 'Open ComfyUI, sign in there and open the Manager.' in message(it)
    assert not [url for url in it.requested if not url.startswith((it.address + '/', 'data:'))]
    press(it, 'Open ComfyUI')
    it.page.wait_for_url(it.address + '/')


def test_the_page_of_a_person_who_is_logged_in_says_when_the_session_ends(manager):
    it = manager()
    it.page.wait_for_selector(MENU)
    it.page.goto(it.address + PAGE)

    title(it, 'You are logged in')
    assert 'The session ends when you log out, or when ComfyUI restarts.' in message(it)


def test_with_non_loopback_the_page_of_this_machine_tells_how_others_get_in(comfyui, accounts):
    accounts(SHARED)
    it = comfyui(OTHERS, path=PAGE)

    title(it, 'You need no login here')
    assert 'Other machines log in with a Comfy account that allowed_comfy_accounts.list names.' in message(it)
    assert LOCK in message(it)
    assert it.page.locator(BOX + ' .cm-message-footer button').all_inner_texts() == ['Open ComfyUI']


def test_with_non_loopback_the_page_of_this_machine_shows_what_is_missing_for_the_others(comfyui, accounts):
    accounts('')
    it = comfyui(OTHERS, path=PAGE)

    title(it, 'You need no login here')
    it.page.get_by_text('Show what to do').click()
    title(it, NOBODY)
    assert 'So the Manager is off for other machines.' in message(it)
    press(it, 'Close')
    title(it, 'You need no login here')


def test_a_form_that_was_open_while_the_file_came_says_that_the_password_is_not_used(comfyui):
    it = with_password(legacy_ui(comfyui()))
    toggle_manager(it)
    toggle_manager(it)
    title(it, 'Log in to the Manager')
    it.page.route('**/v2/manager/auth/challenge', lambda route: route.fulfill(status=409, content_type='application/json', body=json.dumps({'error': 'password_login_off'})))
    fill(it, 'open sesame')
    press(it, 'Log in')

    it.page.wait_for_selector('text=The password is not used while allowed_comfy_accounts.list exists. Close this and open the Manager again.')


@pytest.mark.parametrize('error, changed, name', [
    ('login_cannot_be_disabled', {'login_session': 'disable', 'allowed_accounts': 'some'}, DISABLED), ('allowed_accounts_unreadable', {'allowed_accounts': 'unreadable'}, UNREADABLE),
    ('no_allowed_account', {'allowed_accounts': 'none'}, NOBODY),
], ids=['disable', 'unreadable', 'nobody'])
def test_an_action_that_is_refused_while_the_menu_is_open_says_why(comfyui, error, changed, name):
    it = with_password(legacy_ui(comfyui()))
    it.page.wait_for_selector(MENU)
    status = {'login_session': 'always', 'https': True, 'password_set': True, 'reset_token_set': False,
              'session_required': True, 'logged_in': False, 'on_this_machine': False, **changed}
    it.page.route('**/v2/snapshot/getlist', lambda route: route.fulfill(status=403, content_type='application/json', body=json.dumps({'error': error})))
    it.page.route('**/v2/manager/auth/status', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps(status)))
    it.page.locator(MENU).get_by_role('button', name='Snapshot Manager').click()

    title(it, name)
