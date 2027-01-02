import asyncio
import ssl
import sys
import threading
from types import SimpleNamespace

import pytest
from aiohttp import web

import test_manager_login_routes
from login_testutil import certificate as self_signed
from test_manager_login_routes import ELSEWHERE, MANAGER, ON, OTHERS, TOKEN, WRONG_SESSION
from test_update_all_result import ANSWERS, JS, STAND_INS

core = test_manager_login_routes.core
routes_module = test_manager_login_routes.routes_module
start = test_manager_login_routes.start

BOX = '#cm-message-dialog'
MENU = '#cm-manager-dialog'
PASSWORD = 'open sesame'
PAGE = '/api/manager/auth/page'
NO_TOKEN = '[default]\nlogin_session = always\n'
SNAPSHOTS = '/snapshot/getlist'
UPDATE_ALL = '/manager/queue/update_all'
TASKS_IN_PROGRESS = 401
OF_THE_MANAGER = ['/manager/', '/customnode/', '/snapshot/', '/externalmodel/', '/comfyui_manager/']
ANSWERED = {**ANSWERS, SNAPSHOTS: {'items': ['the snapshot']}, '/manager/version': 'V3.47', '/manager/share_option': 'youml',
            '/manager/policy/component': 'higher', '/manager/policy/update': 'stable-comfyui', '/manager/policy/dependency': 'none',
            '/manager/preview_method': 'auto', '/manager/channel_url_list': {'list': ['default::https://a.invalid', 'dev::https://b.invalid'], 'selected': 'default'},
            '/manager/startup_alerts': [{'message': 'an alert', 'level': 'info'}],
            '/customnode/getlist': {'channel': 'default', 'node_packs': {}}, '/externalmodel/getlist': {'models': []},
            '/customnode/installed': {'my-pack': {'cnr_id': 'my-pack', 'ver': '1.2.3', 'enabled': True}},
            '/manager/component/loads': {'a component': {'packname': 'a pack', 'nodes': [], 'links': [], 'external': []}}}

API = """
    class Api extends EventTarget {
        fetchApi(path, options) { return fetch('/api' + path, options); }
        FEATURES
        async getNodeDefs() { return {}; }
        async getSystemStats() { return {system: {comfyui_version: '0.50.0'}}; }
    }
    export const api = new Api();
"""
FEATURES = "getServerFeature(name) { return name == 'extension.manager.requires_login' ? LOGIN : undefined; }"
GROUP_NODE = """
    export class GroupNodeConfig {
        constructor(name) { this.name = name; }
        async registerType() { (window.registered ??= []).push(this.name); }
    }
    export class GroupNodeHandler {}
"""


@pytest.fixture(scope='module')
def certificate(tmp_path_factory):
    folder = tmp_path_factory.mktemp('cert')
    self_signed.make_cert(str(folder))
    tls = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    tls.load_cert_chain(folder / 'cert.pem', folder / 'key.pem')
    return tls


def of_comfyui(handler):
    handler.__code__ = handler.__code__.replace(co_filename='/ComfyUI/server.py')
    return handler


@pytest.fixture
def comfyui(start, browser, certificate, tmp_path):
    stops = []

    def comfyui(config=ON, https=True, elsewhere=False, path='/', host='127.0.0.1', feature_flags=True):
        started = start(config, https)
        seen = []
        features = FEATURES.replace('LOGIN', 'true' if started.app.middlewares else 'undefined') if feature_flags else ''
        scripts = {**STAND_INS, 'scripts/api.js': API.replace('FEATURES', features), 'extensions/core/groupNode.js': GROUP_NODE}

        async def index(_):
            return web.Response(text='<body></body>', content_type='text/html')

        async def frontend(request):
            return web.Response(text=scripts[request.path[1:]], content_type='text/javascript')

        async def manager(request):
            path = request.path.removeprefix('/api')
            if path == UPDATE_ALL:
                return web.Response(status=TASKS_IN_PROGRESS)
            answer = ANSWERED.get(path, {})
            return web.Response(text=answer) if isinstance(answer, str) else web.json_response(answer)

        @web.middleware
        async def note(request, handler):
            response = await handler(request)
            if any(prefix in request.path for prefix in OF_THE_MANAGER):
                seen.append((response.status, request.path.removeprefix('/api')))
            return response

        app = web.Application(middlewares=[note, *started.app.middlewares])
        for route in started.routes:
            for prefix in ('/api', ''):
                app.router.add_route(route.method, prefix + route.path, route.handler, **route.kwargs)
        app.router.add_get('/', of_comfyui(index))
        for script in scripts:
            app.router.add_get('/' + script, of_comfyui(frontend))
        app.router.add_static('/extensions/comfyui-manager', JS)
        for prefix in OF_THE_MANAGER:
            app.router.add_route('*', '/api' + prefix + '{path:.*}', manager)
            app.router.add_route('*', prefix + '{path:.*}', manager)

        # Playwright has a loop in this thread already
        loop = asyncio.new_event_loop()
        thread = threading.Thread(target=loop.run_forever)
        thread.start()
        runner = web.AppRunner(app)

        async def serve():
            await runner.setup()
            site = web.TCPSite(runner, '127.0.0.1', 0, ssl_context=certificate if https else None)
            await site.start()
            return runner.addresses[0][1]

        def stop():
            asyncio.run_coroutine_threadsafe(runner.cleanup(), loop).result()
            loop.call_soon_threadsafe(loop.stop)
            thread.join()
            loop.close()

        address = ('https' if https else 'http') + '://%s:%d' % (host, asyncio.run_coroutine_threadsafe(serve(), loop).result())
        stops.append(stop)
        browsing = browser.new_context(ignore_https_errors=True, extra_http_headers=ELSEWHERE if elsewhere else {})
        stops.insert(0, browsing.close)
        page = browsing.new_page()
        requested = []
        page.on('request', lambda request: requested.append(request.url))
        page.goto(address + path)
        return SimpleNamespace(page=page, seen=seen, address=address, requested=requested, browsing=browsing,
                               config=lambda: (tmp_path / 'user/__manager/config.ini').read_text())

    yield comfyui
    for stop in stops:
        stop()


def toggle_manager(it):
    it.page.evaluate("window.menu.function()")


def load_manager_ui(it):
    it.page.evaluate("""async () => {
        await import('/extensions/comfyui-manager/comfyui-manager.js');
        window.manager = window.extension;
        window.menu = window.manager.commands.find((command) => command.id == 'Comfy.Manager.Menu.ToggleVisibility');
        await import('/extensions/comfyui-manager/workflow-metadata.js');
        await window.extension.init();
    }""")
    return it


def manager_ui(it):
    toggle_manager(load_manager_ui(it))
    return it


def message(it):
    it.page.wait_for_selector(BOX)
    return ' '.join(it.page.locator(BOX).inner_text().split())


def title(it, name):
    it.page.wait_for_function("([box, name]) => document.querySelector(box + ' h2')?.innerText.trim() == name", arg=[BOX, name], timeout=10000)


def press(it, name):
    it.page.locator(BOX + ' .cm-message-footer').get_by_role('button', name=name, exact=True).click()


def fill(it, *texts):
    for index, text in enumerate(texts):
        it.page.locator(BOX + ' input').nth(index).fill(text)


def set_password(it, token=TOKEN):
    fill(it, token, PASSWORD, PASSWORD)
    press(it, 'Set password')


def with_password(it):
    set_password(it)
    title(it, 'The password is set')
    press(it, 'Close')
    it.browsing.clear_cookies()
    return it


def test_with_the_login_off_the_menu_is_the_one_of_before(comfyui):
    it = manager_ui(comfyui('[default]\n'))

    it.page.wait_for_selector(MENU)
    assert it.page.locator(BOX).count() == 0
    assert it.page.locator(MENU).get_by_role('button', name='Log out').count() == 0
    assert not [path for _, path in it.seen if '/auth/' in path]


@pytest.mark.parametrize('https', [True, False], ids=['https', 'http'])
def test_a_browser_that_needs_no_login_gets_the_menu_at_once(comfyui, https):
    it = manager_ui(comfyui(OTHERS, https))

    it.page.wait_for_selector(MENU)
    assert it.page.locator(BOX).count() == 0
    assert it.page.locator(MENU).get_by_role('button', name='Log out').count() == 0
    assert {status for status, _ in it.seen} == {200}


def test_with_non_loopback_another_machine_logs_in_and_can_log_out(comfyui):
    it = manager_ui(comfyui(OTHERS, elsewhere=True))

    title(it, 'Set the Manager password')
    assert 'The Manager of this ComfyUI asks for a password, and none is set yet.' in message(it)
    set_password(it)
    title(it, 'The password is set')
    assert 'You are logged in.' in message(it)
    press(it, 'Close')
    it.page.wait_for_selector(MENU)
    assert it.page.locator(MENU).get_by_role('button', name='Log out').count() == 1


def test_a_page_that_loads_asks_nothing(comfyui):
    it = load_manager_ui(comfyui())
    it.page.wait_for_timeout(300)

    assert it.page.locator(BOX).count() == 0
    assert it.seen and {status for status, _ in it.seen} == {401}


def test_the_first_password_opens_the_manager(comfyui):
    it = manager_ui(comfyui())

    title(it, 'Set the Manager password')
    assert 'The Manager of this ComfyUI asks for a password, and none is set yet. Set it here.' in message(it)
    set_password(it)
    title(it, 'The password is set')
    assert it.config() == '[default]\nlogin_session = always\n# login_reset_token =\n'
    assert it.page.locator(MENU).count() == 0
    press(it, 'Close')
    it.page.wait_for_selector(MENU)
    assert it.page.locator(MENU + ' h2').inner_text().strip() == 'ComfyUI Manager V3.47'
    assert it.page.locator(BOX).count() == 0


def test_a_form_that_is_not_right_is_not_sent(comfyui):
    it = manager_ui(comfyui())
    title(it, 'Set the Manager password')

    press(it, 'Set password')
    assert 'Fill in the three fields.' in message(it)
    fill(it, TOKEN, PASSWORD, PASSWORD + '!')
    press(it, 'Set password')
    assert 'The two passwords differ.' in message(it)
    assert not [path for _, path in it.seen if path.endswith('/setup/begin')]


def test_a_wrong_password_is_said_and_three_of_them_lock_the_form(comfyui):
    it = with_password(manager_ui(comfyui()))
    toggle_manager(it)
    toggle_manager(it)
    title(it, 'Log in to the Manager')

    for _ in range(2):
        fill(it, 'not it')
        it.page.keyboard.press('Enter')
        it.page.wait_for_selector('text=The password is wrong.')
        it.page.wait_for_selector(BOX + ' .cm-message-primary:enabled')
        assert it.page.locator(BOX + ' input').input_value() == ''
    fill(it, 'not it')
    it.page.keyboard.press('Enter')
    it.page.wait_for_selector('text=Too many wrong tries. Try again in 1 second.')
    assert it.page.locator(BOX + ' .cm-message-primary').is_disabled()
    it.page.wait_for_selector(BOX + ' .cm-message-primary:enabled')
    assert 'The password is wrong.' in message(it)

    fill(it, PASSWORD)
    it.page.keyboard.press('Enter')
    it.page.wait_for_selector(BOX, state='detached')
    assert it.page.locator(MENU).is_visible()


def test_what_was_waiting_goes_on_after_the_login(comfyui):
    it = with_password(manager_ui(comfyui()))
    it.page.wait_for_selector(MENU)
    it.page.locator(MENU).get_by_role('button', name='Snapshot Manager').click()

    title(it, 'Log in to the Manager')
    assert 'The session has ended. Log in again to go on: Snapshot Manager' in message(it)
    fill(it, PASSWORD)
    press(it, 'Log in')
    it.page.wait_for_selector('text=the snapshot')
    assert [status for status, path in it.seen if path == SNAPSHOTS] == [401, 200]


def test_a_login_that_is_not_made_opens_nothing_and_the_request_says_why_it_failed(comfyui):
    it = with_password(manager_ui(comfyui()))
    it.page.wait_for_selector(MENU)
    it.page.locator(MENU).get_by_role('button', name='Snapshot Manager').click()
    title(it, 'Log in to the Manager')
    press(it, 'Cancel')
    it.page.wait_for_selector('text=This browser is not logged in to the Manager.')
    assert 'Error' not in message(it)
    press(it, 'Close')

    toggle_manager(it)
    toggle_manager(it)
    title(it, 'Log in to the Manager')
    it.page.keyboard.press('Escape')
    it.page.wait_for_selector(BOX, state='detached')
    assert not it.page.locator(MENU).is_visible()


def log_in(it):
    fill(it, PASSWORD)
    press(it, 'Log in')
    it.page.wait_for_selector(BOX, state='detached')


def setting(it, name):
    return it.page.locator(f'{MENU} .setting-item:has(span:text-is("{name}")) select')


SETTINGS = pytest.mark.parametrize('name, before, chosen', [
    ('DB', 'cache', 'local'), ('Channel', 'default', 'dev'), ('Preview method', 'auto', 'taesd'), ('Share', 'youml', 'none'),
    ('Component', 'higher', 'mine'), ('Update', 'stable-comfyui', 'nightly-comfyui'), ('Dependency', 'none', 'ask'),
])
SHARE_IS_HIDDEN = "document.body.classList.contains('cm-share-none')"


def logged_in(it):
    title(it, 'Set the Manager password')
    set_password(it)
    title(it, 'The password is set')
    press(it, 'Close')
    return it


def end_the_session_with_the_menu_open(it):
    it.page.wait_for_selector(MENU)
    it.page.wait_for_function("(menu) => [...document.querySelectorAll(menu + ' select')].every((select) => select.value)", arg=MENU)
    it.page.wait_for_load_state('networkidle')
    it.browsing.clear_cookies()
    it.seen.clear()


@SETTINGS
def test_a_setting_goes_back_when_its_login_is_not_made(comfyui, name, before, chosen):
    it = logged_in(manager_ui(comfyui()))
    errors = []
    it.page.on('pageerror', lambda error: errors.append(str(error)))
    end_the_session_with_the_menu_open(it)
    assert setting(it, name).input_value() == before
    setting(it, name).select_option(chosen)

    title(it, 'Log in to the Manager')
    assert f'Log in again to go on: {name}' in message(it)
    press(it, 'Cancel')
    it.page.wait_for_timeout(300)
    assert setting(it, name).input_value() == before
    assert not it.page.evaluate(SHARE_IS_HIDDEN)
    title(it, 'Not logged in')
    assert errors == []


@SETTINGS
def test_a_setting_that_was_saved_is_the_one_it_goes_back_to(comfyui, name, before, chosen):
    it = logged_in(manager_ui(comfyui()))
    end_the_session_with_the_menu_open(it)
    setting(it, name).select_option(chosen)
    title(it, 'Log in to the Manager')
    log_in(it)
    it.page.wait_for_timeout(200)
    assert setting(it, name).input_value() == chosen
    assert it.page.evaluate(SHARE_IS_HIDDEN) == (chosen == 'none' and name == 'Share')
    assert [status for status, _ in it.seen if status != 200] == [401]

    it.browsing.clear_cookies()
    setting(it, name).select_option(before)
    title(it, 'Log in to the Manager')
    press(it, 'Cancel')
    it.page.wait_for_timeout(300)
    assert setting(it, name).input_value() == chosen


def test_with_the_login_off_a_setting_stays_chosen_when_comfyui_does_not_answer(comfyui):
    it = manager_ui(comfyui('[default]\n'))
    it.page.wait_for_selector(MENU)
    it.page.wait_for_timeout(200)
    it.page.route('**/manager/share_option', lambda route: route.abort())
    setting(it, 'Share').select_option('none')

    it.page.wait_for_timeout(200)
    assert setting(it, 'Share').input_value() == 'none'
    assert it.page.evaluate(SHARE_IS_HIDDEN)
    assert it.page.locator(BOX).count() == 0


STOP = 'Remaining tasks will stop after completing the current task.'
STOPS = pytest.mark.parametrize('window, button', [
    (None, '.cm-button-red'), ('Custom Nodes Manager', '.cn-manager-stop'), ('Model Manager', '.cmm-manager-stop'), ('Node Usage Analyzer', '.nu-manager-stop'),
], ids=['menu', 'custom nodes', 'models', 'node usage'])


def stop_the_queue(it, window, button):
    it.page.evaluate("""async () => {
        const { app } = await import('/scripts/app.js');
        window.toasts = [];
        app.extensionManager = {toast: {add: ({detail}) => window.toasts.push(detail)}};
    }""")
    it.page.locator(MENU).get_by_role('button', name=window or 'Update ComfyUI', exact=True).click()
    it.page.wait_for_selector(button, state='attached')
    it.page.wait_for_timeout(300)
    it.browsing.clear_cookies()
    it.seen.clear()
    it.page.evaluate('(button) => document.querySelector(button).click()', button)


@STOPS
def test_a_stop_without_a_login_is_not_said_to_be_done(comfyui, window, button):
    it = logged_in(manager_ui(comfyui()))
    errors = []
    it.page.on('pageerror', lambda error: errors.append(str(error)))
    stop_the_queue(it, window, button)

    title(it, 'Log in to the Manager')
    assert it.page.evaluate('window.toasts') == []
    press(it, 'Cancel')
    title(it, 'Not logged in')
    assert it.page.evaluate('window.toasts') == []
    assert errors == []


@STOPS
def test_a_stop_goes_on_after_the_login(comfyui, window, button):
    it = logged_in(manager_ui(comfyui()))
    stop_the_queue(it, window, button)

    title(it, 'Log in to the Manager')
    log_in(it)
    it.page.wait_for_function('window.toasts.length')
    assert it.page.evaluate('window.toasts') == [STOP]
    assert [status for status, path in it.seen if path == '/manager/queue/reset'] == [401, 200]


@STOPS
def test_with_the_login_off_a_stop_is_said_at_once(comfyui, window, button):
    it = manager_ui(comfyui('[default]\n'))
    it.page.wait_for_selector(MENU)
    it.page.route('**/manager/queue/reset', lambda route: None)
    stop_the_queue(it, window, button)

    assert it.page.evaluate('window.toasts') == [STOP]


def test_the_share_option_is_read_again_when_it_could_not_be_read_after_the_login(comfyui):
    it = load_manager_ui(comfyui())
    add_the_buttons(it)
    it.page.locator('#shareButton').click()
    title(it, 'Set the Manager password')
    it.page.route('**/manager/share_option', lambda route: route.abort(), times=1)
    set_password(it)
    title(it, 'The password is set')
    press(it, 'Close')
    title(it, 'No connection to ComfyUI')
    press(it, 'Close')

    it.page.locator('#shareButton').click()
    it.page.wait_for_selector('h3:text("Share your workflow to YouML.com")', state='attached', timeout=5000)


@pytest.mark.parametrize('restarted', [True, False], ids=['a restart', 'a connection that came back'])
def test_a_restart_that_a_change_waited_for_is_noticed_without_a_session(comfyui, restarted):
    it = logged_in(manager_ui(comfyui()))
    it.page.wait_for_selector(MENU)
    it.page.evaluate("""async () => {
        const { askAfterRestart } = await import('/extensions/comfyui-manager/common.js');
        await askAfterRestart();
    }""")
    it.browsing.clear_cookies()
    if restarted:
        it.page.route('**/manager/auth/status', lambda route: route.fulfill(json={**route.fetch().json(), 'boot_id': '0' * 31 + '2'}))
    it.page.evaluate("import('/scripts/api.js').then(({ api }) => api.dispatchEvent(new CustomEvent('reconnected')))")

    it.page.wait_for_timeout(500)
    assert it.page.get_by_text('you need to refresh the browser').count() == restarted
    assert it.page.locator(BOX).count() == 0


def test_a_dialog_that_was_closed_does_not_come_back(comfyui):
    it = with_password(manager_ui(comfyui()))
    toggle_manager(it)
    toggle_manager(it)
    title(it, 'Log in to the Manager')
    held = []
    it.page.route('**/manager/auth/status', lambda route: held.append(route))
    it.page.get_by_text('Set a new password').click()
    it.page.wait_for_timeout(200)
    press(it, 'Cancel')
    it.page.wait_for_selector(BOX, state='detached')
    held[0].continue_()

    it.page.wait_for_timeout(500)
    assert it.page.locator(BOX).count() == 0


@pytest.mark.parametrize('action, said', [('Restore', 'Snapshot not restored'), ('Remove', 'Snapshot not removed'), ('Save snapshot', 'Snapshot not saved')])
def test_an_action_on_a_snapshot_asks_for_the_login_once(comfyui, action, said):
    it = logged_in(manager_ui(comfyui()))
    it.page.locator(MENU).get_by_role('button', name='Snapshot Manager').click()
    it.page.wait_for_selector('text=the snapshot')
    buttons = it.page.locator('.snapshot-manager button')
    it.browsing.clear_cookies()
    buttons.get_by_text(action, exact=True).click()

    title(it, 'Log in to the Manager')
    press(it, 'Cancel')
    title(it, said)
    it.page.wait_for_timeout(500)
    assert it.page.locator(BOX).count() == 1
    assert 'This browser is not logged in to the Manager.' in message(it)
    press(it, 'Close')
    assert it.page.locator(BOX).count() == 0
    assert 'the snapshot' in it.page.locator('.snapshot-manager').inner_text()
    assert buttons.evaluate_all('(buttons) => buttons.every((button) => !button.disabled)')


def test_the_nodes_that_were_made_before_the_login_get_their_nodepack(comfyui):
    it = load_manager_ui(comfyui())
    made = it.page.evaluate("""async () => {
        const { app } = await import('/scripts/app.js');
        const nodeType = (python_module) => class { static nodeData = {python_module}; properties = {}; };
        const [Mine, Core] = [nodeType('custom_nodes.my-pack'), nodeType('nodes')];
        const [made, core, stored, inside, group] = [new Mine(), new Core(), new Mine(), new Mine(), {properties: {}}];
        stored.properties = {cnr_id: 'my-pack', ver: '0.9.0'};
        group.isSubgraphNode = () => true;
        group.subgraph = {_nodes: [inside]};
        for(const node of [made, core, inside]) window.extension.nodeCreated(node);
        app.graph = {_nodes: [made, core, stored, group], extra: {}};
        window.properties = () => [made, core, stored, inside].map(({properties}) => [properties.cnr_id, properties.ver]);
        return window.properties();
    }""")
    assert made == [[None, None], ['comfy-core', '0.50.0'], ['my-pack', '0.9.0'], [None, None]]

    toggle_manager(it)
    logged_in(it)
    it.page.wait_for_function('window.properties()[0][0]', timeout=5000)
    assert it.page.evaluate('window.properties()') == [['my-pack', '1.2.3'], ['comfy-core', '0.50.0'], ['my-pack', '0.9.0'], ['my-pack', '1.2.3']]


def test_the_frontend_without_feature_flags_learns_of_the_login_from_the_first_refusal(comfyui):
    it = manager_ui(comfyui(feature_flags=False))

    title(it, 'Set the Manager password')
    set_password(it)
    title(it, 'The password is set')
    press(it, 'Close')
    it.page.wait_for_selector(MENU)
    assert it.page.locator(MENU).get_by_role('button', name='Log out').count() == 1


def test_an_action_of_several_requests_asks_once_and_stops_when_the_login_is_not_made(comfyui):
    it = with_password(manager_ui(comfyui()))
    it.page.wait_for_selector(MENU)
    it.seen.clear()
    it.page.locator(MENU).get_by_role('button', name='Update All').click()

    title(it, 'Log in to the Manager')
    assert 'The session has ended. Log in again to go on: Update All' in message(it)
    press(it, 'Cancel')
    title(it, 'Not logged in')
    assert 'This browser is not logged in to the Manager.' in message(it)
    press(it, 'Close')
    it.page.wait_for_timeout(300)
    assert it.page.locator(BOX).count() == 0
    assert it.page.locator(MENU).get_by_role('button', name='Update All').is_enabled()
    assert [path for _, path in it.seen if '/queue/' in path] == ['/manager/queue/update_comfyui']


def test_a_401_that_is_not_of_the_login_keeps_its_meaning(comfyui):
    it = manager_ui(comfyui())
    title(it, 'Set the Manager password')
    set_password(it)
    title(it, 'The password is set')
    press(it, 'Close')
    told = []
    it.page.on('dialog', lambda dialog: (told.append(dialog.message), dialog.accept()))
    it.page.locator(MENU).get_by_role('button', name='Update All').click()

    it.page.wait_for_function("(menu) => [...document.querySelectorAll(menu + ' button')].some((button) => button.innerText.trim() == 'Update All' && !button.disabled)", arg=MENU)
    assert told == ['Another task is already in progress. Please stop the ongoing task first.']
    assert it.page.locator(BOX).count() == 0


def add_the_buttons(it):
    it.page.evaluate("""async () => {
        const { app } = await import('/scripts/app.js');
        app.graph = new (class { extra = {}; _nodes = []; clear() {} })();
        app.extensionManager = {toast: {addAlert: (text) => (window.alerts ??= []).push(text)}};
        window.app = app;
        document.body.append(Object.assign(document.createElement('div'), {className: 'comfy-menu'}));
        await window.manager.setup();
    }""")


def test_what_the_page_could_not_read_before_the_login_is_read_after_it(comfyui):
    it = load_manager_ui(comfyui())
    add_the_buttons(it)
    it.page.wait_for_timeout(300)
    assert it.page.evaluate("[window.alerts ?? [], window.registered ?? []]") == [[], []]

    it.page.locator('#shareButton').click()
    title(it, 'Set the Manager password')
    set_password(it)
    title(it, 'The password is set')
    press(it, 'Close')
    it.page.wait_for_selector('h3:text("Share your workflow to YouML.com")', state='attached')
    it.page.wait_for_function("window.alerts?.length && window.registered?.length")
    assert it.page.evaluate("[window.alerts, window.registered]") == [['an alert'], ['a component']]
    assert it.page.evaluate("window.manager.aboutPageBadges[0].label") == 'ComfyUI-Manager'


def test_components_that_cannot_be_saved_without_a_login_are_loaded(comfyui):
    it = with_password(manager_ui(comfyui()))
    it.page.on('dialog', lambda dialog: dialog.accept())
    it.page.evaluate("""() => {
        window.app = {extensionManager: {dialog: {confirm: async () => true}}};
        const data = new DataTransfer();
        data.setData('text/plain', JSON.stringify({kind: 'ComfyUI Components', timestamp: Date.now(),
            components: {'one': {packname: 'a pack', version: '1.0'}, 'two': {packname: 'a pack', version: '1.0'}}}));
        document.dispatchEvent(new ClipboardEvent('paste', {clipboardData: data}));
    }""")

    title(it, 'Log in to the Manager')
    press(it, 'Cancel')
    title(it, 'Components loaded')
    assert it.page.evaluate("window.registered") == ['one', 'two']
    assert not [path for _, path in it.seen if path == '/manager/component/save']


def test_beside_an_older_comfyui_the_dialog_says_what_the_login_needs(comfyui, routes_module):
    routes_module.has_system_user_api = False
    it = manager_ui(comfyui(feature_flags=False))

    title(it, 'The Manager login needs a newer ComfyUI')
    assert 'Update ComfyUI on the machine that runs it, then start it again.' in message(it)
    press(it, 'Close')
    title(comfyui(path=PAGE), 'The Manager login needs a newer ComfyUI')
    page = comfyui(OTHERS, path=PAGE)
    title(page, 'You need no login here')
    assert 'The login needs a newer ComfyUI.' in message(page)
    assert 'password' not in message(page)
    assert page.page.locator(BOX + ' .cm-message-footer').get_by_role('button').all_inner_texts() == ['Open ComfyUI']


def test_a_log_out_closes_the_manager_and_ends_the_session(comfyui):
    it = manager_ui(comfyui())
    title(it, 'Set the Manager password')
    set_password(it)
    title(it, 'The password is set')
    press(it, 'Close')

    it.page.locator(MENU).get_by_role('button', name='Log out').click()
    it.page.wait_for_function("(menu) => document.querySelector(menu).offsetParent == null", arg=MENU)
    toggle_manager(it)
    title(it, 'Log in to the Manager')
    assert 'The session has ended' not in message(it)
    assert it.browsing.cookies() == []


def test_over_http_the_lines_to_paste_are_shown_on_this_machine(comfyui, tmp_path):
    it = manager_ui(comfyui(https=False))

    title(it, 'The Manager needs HTTPS')
    assert it.page.locator(BOX + ' pre').all_inner_texts() == [
        f'COMFYUI_PATH="{tmp_path}" "{sys.executable}" "{MANAGER}/cm-cli.py" make-cert --out "{tmp_path}"',
        f'--tls-keyfile "{tmp_path}/key.pem" --tls-certfile "{tmp_path}/cert.pem"']
    it.page.get_by_text('Another way').click()
    title(it, 'Make a certificate with one line')
    assert it.page.locator(BOX + ' pre').inner_text().startswith(f'cd "{tmp_path}" && openssl req -x509 ')
    press(it, 'Back')
    title(it, 'The Manager needs HTTPS')


def test_over_http_another_machine_is_told_where_the_manager_works(comfyui):
    it = manager_ui(comfyui(OTHERS, https=False, elsewhere=True))

    title(it, 'The Manager needs HTTPS')
    said = message(it)
    assert 'for now the Manager works only in a browser on the machine that runs ComfyUI, at localhost or 127.0.0.1.' in said
    assert 'Open /api/manager/auth/page of ComfyUI in a browser on that machine: it shows the lines to paste.' in said
    assert 'set login_session = disable in config.ini' in said


def test_without_a_token_the_config_ini_is_named_on_this_machine(comfyui, core):
    it = manager_ui(comfyui(NO_TOKEN))

    title(it, 'Set a reset token first')
    assert f'Open {core.manager_config_path}. Find the line that begins with # login_reset_token =, take the # away and type a token of your own after the =' in message(it)
    it.page.get_by_text('Let cm-cli do it').click()
    title(it, 'Set a reset token with cm-cli')
    assert it.page.locator(BOX + ' pre').inner_text().endswith('/cm-cli.py" reset-login')


WHY_NOT = pytest.mark.parametrize('config, https, name', [
    (ON, False, 'The Manager needs HTTPS'), (NO_TOKEN, True, 'Set a reset token first'),
    (WRONG_SESSION, True, 'The Manager is off: wrong login_session value'),
], ids=['http', 'no token', 'wrong value'])


@WHY_NOT
def test_another_machine_is_shown_no_path_and_no_value(comfyui, tmp_path, config, https, name):
    it = manager_ui(comfyui(config, https, elsewhere=True))

    title(it, name)
    assert not [secret for secret in (str(tmp_path), 'cm-cli', 'alwyas', '--tls-keyfile') if secret in message(it)]


def test_a_wrong_value_is_shown_where_it_can_be_put_right(comfyui, core):
    it = manager_ui(comfyui(WRONG_SESSION))

    title(it, 'The Manager is off: wrong login_session value')
    assert f'It reads login_session = alwyas in {core.manager_config_path}.' in message(it)
    assert it.page.locator(BOX + ' li > span').all_inner_texts() == ['disable', 'always', 'non-loopback']


def test_a_token_that_was_typed_while_the_dialog_was_open_counts(comfyui, tmp_path):
    it = with_password(manager_ui(comfyui()))
    toggle_manager(it)
    toggle_manager(it)
    title(it, 'Log in to the Manager')
    it.page.get_by_text('Set a new password').click()
    title(it, 'Set a reset token first')
    press(it, 'Back')
    title(it, 'Log in to the Manager')

    (tmp_path / 'user/__manager/config.ini').write_text(ON)
    it.page.get_by_text('Set a new password').click()
    title(it, 'Set a new Manager password')


def test_the_page_logs_in_and_out_and_loads_nothing_from_outside(comfyui):
    it = comfyui(path=PAGE)

    title(it, 'Set the Manager password')
    set_password(it)
    title(it, 'The password is set')
    press(it, 'Close')
    title(it, 'You are logged in')
    press(it, 'Log out')
    title(it, 'Log in to the Manager')
    it.page.mouse.click(3, 3)
    fill(it, PASSWORD)
    press(it, 'Log in')
    title(it, 'You are logged in')
    assert not [url for url in it.requested if not url.startswith((it.address + '/', 'data:'))]
    press(it, 'Open ComfyUI')
    it.page.wait_for_url(it.address + '/')


@WHY_NOT
def test_the_page_shows_what_the_manager_shows(comfyui, config, https, name):
    title(comfyui(config, https, path=PAGE), name)


def test_the_page_sets_the_password_for_other_machines_over_http(comfyui, tmp_path):
    it = comfyui(OTHERS, https=False, path=PAGE)

    title(it, 'You need no login here')
    assert 'Other machines need a password, and none is set yet.' in message(it)
    press(it, 'Set a password')
    title(it, 'Set the Manager password')
    assert 'asks other machines for a password' in message(it)
    set_password(it)
    title(it, 'The password is set')
    assert 'Other machines log in to the Manager with it.' in message(it)
    press(it, 'Close')
    title(it, 'You need no login here')
    assert 'The password for other machines is set.' in message(it)

    press(it, 'Set a password')
    title(it, 'Set a reset token first')
    (tmp_path / 'user/__manager/config.ini').write_text(OTHERS)
    press(it, 'Close')
    title(it, 'You need no login here')
    press(it, 'Set a password')
    title(it, 'Set a new Manager password')
    press(it, 'Cancel')
    title(it, 'You need no login here')
    press(it, 'Open ComfyUI')
    it.page.wait_for_url(it.address + '/')


def test_the_page_shows_a_browser_that_needs_no_login_how_other_machines_get_in(comfyui, tmp_path):
    it = comfyui(OTHERS, https=False, path=PAGE)

    title(it, 'You need no login here')
    it.page.get_by_text('Show the lines to paste').click()
    title(it, 'The Manager needs HTTPS')
    assert 'To let other machines use the Manager:' in message(it)
    assert f'--tls-keyfile "{tmp_path}/key.pem"' in message(it)
    press(it, 'Close')
    title(it, 'You need no login here')


def test_the_page_says_so_when_the_address_has_no_cryptography(comfyui):
    it = comfyui(OTHERS, https=False, path=PAGE, host='0.0.0.0')

    title(it, 'You need no login here')
    press(it, 'Set a password')
    title(it, 'Set the Manager password')
    set_password(it)
    it.page.wait_for_selector('text=Open ComfyUI at localhost or 127.0.0.1 and set the password there.')
    assert it.config() == OTHERS
