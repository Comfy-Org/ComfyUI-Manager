import importlib.metadata
import json
import logging
import shlex
import subprocess
import sys

import pytest
from packaging.requirements import Requirement

import test_allowed_comfy_accounts
import test_login_dialog
import test_manager_login_routes
from test_allowed_comfy_accounts import LATIN_1, LET_IN, LOCK, OFF, PASSWORD_POSTS, SHARED, listed, said
from test_comfy_login import COMFY_POSTS
from test_login_dialog import BOX, MENU, PAGE, manager_ui, message, press, title, with_password
from test_manager_login_routes import AUTH, ELSEWHERE, MANAGER, NEWER, ON, OTHERS, POSTS, WRONG_SESSION, answer, lines_on, post, status_of, talk

core = test_manager_login_routes.core
routes_module = test_manager_login_routes.routes_module
start_password_login = test_allowed_comfy_accounts.start_password_login
start = test_allowed_comfy_accounts.start
certificate = test_login_dialog.certificate
comfyui = test_login_dialog.comfyui
accounts = test_allowed_comfy_accounts.accounts

PYJWT = 'PyJWT>=2.10.1'
NEEDS_PACKAGES = (403, {'error': 'login_requires_packages'})
TITLE, OLD_COMFYUI = 'The Manager login needs a Python package', 'The Manager login needs a newer ComfyUI'
WITHOUT_A_LOGIN = 'take allowed_comfy_accounts.list away and set login_session = disable in config.ini of the Manager.'


@pytest.fixture
def site_packages(tmp_path, monkeypatch):
    folder = tmp_path / 'site-packages'
    folder.mkdir()

    def version(name):
        found = [distribution.version for distribution in importlib.metadata.distributions(name=name, path=[str(folder)])]
        if not found:
            raise importlib.metadata.PackageNotFoundError(name)
        return found[0]

    monkeypatch.setattr(importlib.metadata, 'version', version)
    monkeypatch.syspath_prepend(folder)
    return folder


@pytest.fixture
def installed(site_packages, monkeypatch):
    for installer in ('pip', 'uv'):
        monkeypatch.setitem(sys.modules, installer, None)

    def installed(*distributions, modules=()):
        for name, version in distributions:
            info = site_packages / f'{name.lower()}-{version}.dist-info'
            info.mkdir()
            (info / 'METADATA').write_text(f'Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n')
        for name in modules:
            monkeypatch.delitem(sys.modules, name)
            (site_packages / name).mkdir()
            (site_packages / name / '__init__.py').touch()
            (site_packages / name / '__main__.py').write_text("import sys\nprint('installed', sys.argv[1:])\n")

    return installed


@pytest.fixture
def nothing_installed(start, accounts, installed, monkeypatch):
    accounts(SHARED)
    installed()
    for name in ('manager_comfy_login', 'jwt'):
        monkeypatch.setitem(sys.modules, name, None)


@pytest.mark.parametrize('distributions, missing', [
    ([], [PYJWT]), ([('PyJWT', '2.10.0')], [PYJWT]), ([('PyJWT', '2.10.1')], None), ([('PyJWT', '3.0.0b1')], None),
], ids=['none', 'old', 'the oldest that does', 'a newer one'])
def test_a_package_that_is_not_there_or_too_old_is_named(start, accounts, installed, distributions, missing):
    accounts(SHARED)
    installed(*distributions)

    assert status_of(start(ON), ELSEWHERE).get('missing_packages') == missing


def test_another_machine_gets_the_names_of_the_packages_and_no_line(start, nothing_installed):
    started = start(ON)

    assert 'server' not in status_of(started, ELSEWHERE)
    assert sys.executable in status_of(started)['server']['install_packages']


def test_the_packages_are_those_that_an_install_of_the_manager_brings(routes_module):
    lines = (MANAGER / 'requirements.txt').read_text().splitlines()
    project = (MANAGER / 'pyproject.toml').read_text()

    assert [needed for needed in routes_module.COMFY_LOGIN_NEEDS if needed not in lines or f'"{needed}"' not in project] == []
    assert not [name for name in map(Requirement, routes_module.COMFY_LOGIN_NEEDS) if importlib.metadata.version(name.name) not in name.specifier]


def test_without_the_packages_who_needs_a_session_is_refused_and_the_rest_of_comfyui_works(start, nothing_installed):
    async def conversation(client):
        return [await listed(client, headers) for headers in ({}, ELSEWHERE)], [(await client.post(AUTH + path, json={'token': 'a'})).status for path in COMFY_POSTS], \
            await post(client, 'logout', headers=ELSEWHERE), {(await post(client, path))[1]['error'] for path in PASSWORD_POSTS}, \
            [(await client.get(path)).status for path in ('/queue', AUTH + 'page')]

    always, others = talk(start(ON), conversation), talk(start(OTHERS), conversation)
    assert always == ([NEEDS_PACKAGES] * 2, [404, 404], NEEDS_PACKAGES, {'password_login_off'}, [200, 200])
    assert others == ([LET_IN, NEEDS_PACKAGES], *always[1:])


def test_without_the_packages_a_session_of_before_does_not_count(start, routes_module, nothing_installed, accounts):
    allowed = routes_module.read_allowed_accounts(str(accounts.path))
    login = routes_module.Login(routes_module.SessionRule.ALWAYS, True, True, '', str(accounts.path.parent), allowed)
    session = {'Cookie': 'cm_session=' + login.sessions.issue('alice@example.com')}

    async def conversation(client):
        return await listed(client, session), (await answer(await client.get(AUTH + 'status', headers=session)))[1]['logged_in']

    assert talk(start(ON), conversation) == (NEEDS_PACKAGES, False)


def refused_with(error):
    return 403, {'error': error}


@pytest.mark.parametrize('config, files_protected, https, content, refusal', [
    (WRONG_SESSION, False, False, SHARED, refused_with('login_session_invalid')),
    (OFF, False, False, SHARED, refused_with('login_cannot_be_disabled')),
    (ON, False, False, LATIN_1, refused_with('allowed_accounts_unreadable')),
    (ON, False, False, SHARED, NEWER),
    (ON, True, False, SHARED, NEEDS_PACKAGES),
    (ON, True, True, '', NEEDS_PACKAGES),
], ids=['wrong value', 'disable', 'unreadable', 'old ComfyUI', 'http', 'nobody'])
def test_which_of_several_reasons_is_said(start, routes_module, nothing_installed, accounts, caplog, config, files_protected, https, content, refusal):
    accounts(content)
    routes_module.has_system_user_api = files_protected
    with caplog.at_level(logging.INFO, logger='root'):
        started = start(config, https)

    assert talk(started, listed) == refusal
    assert ('pip install' in ' '.join(said(caplog))) is (refusal == NEEDS_PACKAGES)


@pytest.mark.parametrize('content, says', [(SHARED, 'some'), ('', 'none')], ids=['accounts', 'nobody'])
@pytest.mark.parametrize('https', [True, False], ids=['https', 'http'])
def test_beside_an_older_comfyui_the_list_lets_nobody_in(start, routes_module, accounts, caplog, content, says, https):
    accounts(content)
    routes_module.has_system_user_api = False

    async def conversation(client):
        return [await listed(client, headers) for headers in ({}, ELSEWHERE)], [await post(client, path, {'token': 'a'}) for path in COMFY_POSTS], \
            {(await post(client, path))[1]['error'] for path in POSTS}

    with caplog.at_level(logging.INFO, logger='root'):
        others = start(OTHERS, https)
    assert said(caplog) == [
        'The Manager login is on for other machines (login_session = non-loopback), but it needs a newer ComfyUI: this one lets every browser read the files of the login.',
        'The Manager is off for other machines until ComfyUI is updated.',
        'To use the Manager without a login: take allowed_comfy_accounts.list away, and login_session = disable in config.ini of the Manager.', LOCK]
    assert talk(others, conversation) == ([LET_IN, NEWER], [NEWER] * 2, {'login_requires_newer_comfyui'})
    assert talk(start(ON, https), conversation) == ([NEWER] * 2, [NEWER] * 2, {'login_requires_newer_comfyui'})
    status = status_of(others, ELSEWHERE)
    assert (status['protected'], status['allowed_accounts'], status['session_required']) == (False, says, True)


def test_the_terminal_shows_the_line_that_installs_the_package_and_no_path(start, accounts, installed, core, caplog):
    accounts(SHARED)
    installed(modules=['pip'])
    with caplog.at_level(logging.DEBUG):
        start(OTHERS)

    assert said(caplog) == [
        'The Manager login is on for other machines (login_session = non-loopback), but the login with a Comfy account needs PyJWT>=2.10.1, which this ComfyUI does not have.',
        'The Manager is off for other machines until this is installed and ComfyUI is started again. Run in the Python environment of ComfyUI: python -m pip install "PyJWT>=2.10.1"',
        'Open /api/manager/auth/page of ComfyUI in a browser on this machine: it shows this line with the path of the right Python.',
        'To use the Manager without a login: take allowed_comfy_accounts.list away, and login_session = disable in config.ini of the Manager.', LOCK]
    assert not [secret for secret in (core.comfy_path, sys.executable) if secret in ' '.join(said(caplog))]


@pytest.mark.parametrize('config', ['[default]\n', OFF, ON, OTHERS], ids=['no line', 'disable', 'always', 'non-loopback'])
def test_without_the_list_no_package_is_looked_for(start, installed, routes_module, monkeypatch, config):
    installed()
    monkeypatch.setattr(routes_module, 'packages_not_installed', lambda: pytest.fail('looked for packages'))

    started = start(config)
    assert [route.path for route in started.routes if '/comfy/' in route.path] == []
    if started.app.middlewares:
        status = status_of(started)
        assert [name for name in (*status, *status['server']) if 'packages' in name] == []


def install_line(module, monkeypatch, system, python, portable=False):
    lines_on(module, monkeypatch, system, '/ComfyUI', python, portable=portable)
    return module.lines_for_this_machine(missing_packages=[PYJWT])['install_packages']


@pytest.mark.parametrize('modules, installer', [
    (['pip', 'uv'], '"/venv/bin/python" -m pip install'), (['uv'], '"/venv/bin/python" -m uv pip install'), ([], 'uv pip install --python "/venv/bin/python"'),
], ids=['pip', 'a venv of uv', 'uv outside of the venv'])
def test_the_line_that_installs_works_with_what_there_is(routes_module, monkeypatch, installed, modules, installer):
    installed(modules=modules)

    assert install_line(routes_module, monkeypatch, 'Linux', '/venv/bin/python') == f'{installer} "PyJWT>=2.10.1"'


@pytest.mark.parametrize('modules, installer', [(['pip'], ' -s -m pip install'), (['uv'], ' -s -m uv pip install')], ids=['pip', 'uv'])
def test_the_line_that_installs_on_a_portable_windows_is_for_powershell(routes_module, monkeypatch, installed, modules, installer):
    installed(modules=modules)
    python = 'C:\\ComfyUI_windows_portable\\python_embeded\\python.exe'

    assert install_line(routes_module, monkeypatch, 'Windows', python, portable=True) == f'& "{python}"{installer} "PyJWT>=2.10.1"'


@pytest.mark.skipif(sys.platform == 'win32', reason='the line is for sh')
@pytest.mark.parametrize('module, arguments', [('pip', ['install', PYJWT]), ('uv', ['pip', 'install', PYJWT])])
def test_the_line_that_installs_runs_as_it_is_pasted(routes_module, monkeypatch, installed, site_packages, tmp_path, module, arguments):
    installed(modules=[module])
    line = install_line(routes_module, monkeypatch, 'Linux', sys.executable)
    folder = tmp_path / 'a folder'
    folder.mkdir()

    done = subprocess.run(['sh', '-c', line], cwd=folder, env={'PYTHONPATH': str(site_packages), 'PYTHONDONTWRITEBYTECODE': '1'}, capture_output=True, text=True, check=True)
    assert done.stdout == f'installed {arguments}\n'
    assert list(folder.iterdir()) == []


def test_the_dialog_names_the_package_and_shows_the_line_that_installs_it(comfyui, accounts, installed):
    accounts(SHARED)
    installed(modules=['pip'])

    for it in (manager_ui(comfyui()), comfyui(path=PAGE)):
        title(it, TITLE)
        assert 'The Manager login is on, but the login with a Comfy account needs PyJWT>=2.10.1, which this ComfyUI does not have. ' \
               'So the Manager is off for now. The rest of ComfyUI works.' in message(it)
        assert shlex.split(it.page.locator(BOX + ' pre').first.inner_text()) == [sys.executable, '-m', 'pip', 'install', PYJWT]
        assert '2. Restart ComfyUI Then open the Manager again.' in message(it)
        assert WITHOUT_A_LOGIN in message(it) and LOCK in message(it)
        press(it, 'Close')
        assert it.page.locator(MENU + ':visible').count() == 0


@pytest.mark.parametrize('config, place', [(ON, 'the Manager'), (OTHERS, '/api/manager/auth/page of ComfyUI')], ids=['always', 'non-loopback'])
def test_another_machine_is_told_the_packages_and_where_the_line_is(comfyui, nothing_installed, tmp_path, config, place):
    it = manager_ui(comfyui(config, elsewhere=True))

    title(it, TITLE)
    assert 'needs PyJWT>=2.10.1, which this ComfyUI does not have.' in message(it)
    assert f'Open {place} in a browser on that machine: it shows the line to paste.' in message(it)
    assert not [secret for secret in (str(tmp_path), sys.executable, 'pip', 'Recommended') if secret in message(it)]


def test_with_non_loopback_the_page_of_this_machine_shows_the_line_for_the_others(comfyui, nothing_installed):
    it = manager_ui(comfyui(OTHERS))
    it.page.wait_for_selector(MENU)
    assert it.page.locator(BOX).count() == 0

    it = comfyui(OTHERS, https=False, path=PAGE)
    title(it, 'You need no login here')
    assert 'Other machines cannot use the Manager yet. The login with a Comfy account needs a Python package that this ComfyUI does not have.' in message(it)
    it.page.get_by_text('Show the line to paste').click()
    title(it, TITLE)
    assert 'So for now the Manager works only in a browser on the machine that runs ComfyUI, at localhost or 127.0.0.1.' in message(it)
    assert '"PyJWT>=2.10.1"' in it.page.locator(BOX + ' pre').first.inner_text()


def test_an_action_that_is_refused_while_the_menu_is_open_names_the_package(comfyui):
    it = with_password(manager_ui(comfyui()))
    it.page.wait_for_selector(MENU)
    status = {'login_session': 'always', 'protected': True, 'https': True, 'password_set': False, 'reset_token_set': False, 'session_required': True,
              'logged_in': False, 'on_this_machine': False, 'allowed_accounts': 'some', 'missing_packages': [PYJWT]}
    it.page.route('**/snapshot/getlist', lambda route: route.fulfill(status=403, content_type='application/json', body=json.dumps(NEEDS_PACKAGES[1])))
    it.page.route('**/manager/auth/status', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps(status)))
    it.page.locator(MENU).get_by_role('button', name='Snapshot Manager').click()

    title(it, TITLE)


@pytest.mark.parametrize('content', [None, SHARED], ids=['no file', 'file'])
def test_beside_an_older_comfyui_the_way_without_a_login_goes_past_the_file(comfyui, routes_module, accounts, content):
    routes_module.has_system_user_api = False
    if content is not None:
        accounts(content)

    it = manager_ui(comfyui())
    title(it, OLD_COMFYUI)
    assert (WITHOUT_A_LOGIN in message(it), LOCK in message(it)) == (content is not None, content is not None)
    it = comfyui(OTHERS, path=PAGE)
    title(it, 'You need no login here')
    assert 'without a login. Other machines cannot use the Manager yet. The login needs a newer ComfyUI.' in message(it)
    assert it.page.locator(BOX + ' .cm-message-footer button').all_inner_texts() == ['Open ComfyUI']
