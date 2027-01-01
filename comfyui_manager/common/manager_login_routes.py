import inspect
import logging
import os
import platform
import re
import shlex
import sys

from aiohttp import web
from comfy.cli_args import args
from server import PromptServer

from . import context, manager_security
from .config_writer import add_login_lines
from .manager_login import ACCOUNTS_FILE, Login, NoList, Refused, SESSION_SECONDS, SessionRule, is_network_off, read_allowed_accounts, read_login_session, session_rule

COOKIE = 'cm_session'
BODY_MAX = 4096
JS_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'js')

PAGE_FILES = {
    'login-dialog.js': 'text/javascript',
    'login-client.js': 'text/javascript',
    'comfyui-gui-builder.js': 'text/javascript',
    'css-loader.js': 'text/javascript',
    'comfyui-gui-builder.css': 'text/css',
}

# Windows has no openssl, and its PowerShell 5.1 has no command that writes a PEM file.
CERTIFICATE_LINE_WINDOWS = (
    '$key = New-Object System.Security.Cryptography.RSACng 2048; '
    '$req = New-Object System.Security.Cryptography.X509Certificates.CertificateRequest("CN=ComfyUI", $key, '
    '[System.Security.Cryptography.HashAlgorithmName]::SHA256, [System.Security.Cryptography.RSASignaturePadding]::Pkcs1); '
    '$cert = $req.CreateSelfSigned([DateTimeOffset]::Now.AddMinutes(-5), [DateTimeOffset]::Now.AddYears(1)); '
    '$pem = { param($label, $bytes) "-----BEGIN $label-----`n" + [Convert]::ToBase64String($bytes, "InsertLineBreaks") + "`n-----END $label-----" }; '
    '& $pem "CERTIFICATE" $cert.RawData | Set-Content -Encoding ascii cert.pem; '
    '& $pem "PRIVATE KEY" $key.Key.Export([System.Security.Cryptography.CngKeyBlobFormat]::Pkcs8PrivateBlob) | Set-Content -Encoding ascii key.pem'
)
CERTIFICATE_LINE = 'openssl req -x509 -newkey rsa:2048 -nodes -keyout key.pem -out cert.pem -days 365 -subj "/CN=ComfyUI"'


def _system():
    if platform.system() == 'Windows':
        return 'winportable' if args.windows_standalone_build else 'windows'
    return 'macos' if platform.system() == 'Darwin' else 'linux'


def _quoted(path, windows):
    if windows:
        # PowerShell takes the curly quotes for quotes as well
        return f'"{path}"' if not re.search('[$`\u201c-\u201e]', path) else "'" + re.sub("(['\u2018-\u201b])", r'\1\1', path) + "'"
    return f'"{path}"' if not re.search(r'["$`\\!]', path) else shlex.quote(path)


def lines_for_this_machine(wrong_value=None):
    system = _system()
    windows = system in ('winportable', 'windows')
    folder = os.path.dirname(context.comfy_path) if system == 'winportable' else context.comfy_path

    def quoted(path):
        return _quoted(path, windows)

    def cm_cli(command):
        start = f'$env:COMFYUI_PATH = {quoted(context.comfy_path)}; & ' if windows else f'COMFYUI_PATH={quoted(context.comfy_path)} '
        return f'{start}{quoted(sys.executable)} -m cm_cli {command}'

    not_default_user_folder = context.manager_files_path != os.path.join(context.comfy_path, 'user', '__manager')
    pem = [os.path.join(folder, name) for name in ('key.pem', 'cert.pem')]
    if windows:
        key, certificate = (f'"{path}"' for path in pem)  # for cmd too, which knows no other quotes
    else:
        key, certificate = map(quoted, pem)
    lines = {
        'system': system,
        'config_path': context.manager_config_path,
        'make_cert': cm_cli(f'make-cert --out {quoted(folder)}'),
        'certificate': f'Set-Location {quoted(folder)}; {CERTIFICATE_LINE_WINDOWS}' if windows else f'cd {quoted(folder)} && {CERTIFICATE_LINE}',
        'tls_options': f'--tls-keyfile {key} --tls-certfile {certificate}',
        'reset_login': cm_cli('reset-login' + (f' --user-directory {quoted(context.manager_files_path)}' if not_default_user_folder else '')),
    }
    if wrong_value is not None:
        lines['wrong_value'] = wrong_value
    return lines


def lines_about_accounts(login):
    if not login.is_by_account:
        return {}
    lines = {'accounts_path': login.accounts_path, 'accounts_writable': login.is_accounts_file_writable()}
    if platform.system() != 'Windows':
        lines['lock_accounts'] = f'chmod a-w {_quoted(login.accounts_path, windows=False)}'
    return lines


def _is_from_proxy(request):
    return any(name in request.headers for name in ('Forwarded', 'X-Forwarded-For', 'X-Real-IP', 'Via'))


def is_on_loopback(request):
    return manager_security.is_loopback(request.remote) and not _is_from_proxy(request)


def may_see_paths(request):
    here = request.transport.get_extra_info('sockname')[0]
    return is_on_loopback(request) or request.remote == here and not _is_from_proxy(request)


def startup_lines(login, comfy=None):
    if login.rule is SessionRule.INVALID:
        return ["login_session in config.ini of the Manager has a value the Manager does not know, so the Manager is off.",
                "Set it to disable, always or non-loopback, then restart ComfyUI."]
    if login.rule is SessionRule.DISABLE:
        return [f"The login cannot be disabled while {ACCOUNTS_FILE} exists, so the Manager is off.",
                f"Set login_session to always or non-loopback in config.ini of the Manager, or take {ACCOUNTS_FILE} away. Then restart ComfyUI."]
    if login.accounts is NoList.UNREADABLE:
        return [f"{ACCOUNTS_FILE} cannot be read, so the Manager is off.",
                "Make it a text file in UTF-8 that the account that runs ComfyUI can read, then restart ComfyUI."]

    others, where = "", "the Manager"
    if login.rule is SessionRule.NON_LOOPBACK:
        others, where = " for other machines", "/api/v2/manager/auth/page of ComfyUI"
    if not login.https:
        lines = [f"The Manager login is on{others} (login_session = {login.rule.value}), but ComfyUI was started over HTTP.",
                 f"The login works only over HTTPS, so the Manager is off{others} until ComfyUI is started over HTTPS.",
                 f"Open {where} in a browser on this machine: it shows the lines to paste.",
                 f"To use the Manager without a login: {f'take {ACCOUNTS_FILE} away, and ' if login.is_by_account else ''}login_session = disable in config.ini of the Manager."]
        if not login.is_by_account and login.rule is SessionRule.NON_LOOPBACK and login.record() is None:
            lines.append("No password is set yet. It can be set on the same page.")
        return lines
    if login.is_by_account:
        return [f"The Manager login is on{others}. {ACCOUNTS_FILE} names {len(login.accounts)} Comfy account(s).", *why_nobody_logs_in(comfy)]
    if login.record() is not None:
        return [f"The Manager login is on{others}."]
    if login.read_reset_token() is None:
        return [f"The Manager login is on{others} (login_session = {login.rule.value}), but no password is set yet.",
                "To set the first password: in config.ini of the Manager, take the # away from the line # login_reset_token = and type a token after the =.",
                f"Then open {where}. The Manager is off{others} until then. No restart is needed."]
    lines = [f"The Manager login is on{others}. No password is set yet: open {where} and set one with your reset token."]
    if not os.access(login.config_path, os.W_OK):
        lines.append("config.ini of the Manager is read-only: a password can be used, but not set.")
    return lines


def why_nobody_logs_in(comfy):
    reasons = []
    if not comfy.accounts:
        reasons.append(f"Nobody can log in yet: write the e-mail address of a Comfy account into {ACCOUNTS_FILE}, then restart ComfyUI.")
    if comfy.offline:
        reasons.append("Nobody can log in with network_mode = offline, because the Manager needs the public keys of Comfy Cloud.")
    if not args.enable_manager_legacy_ui:
        reasons.append("Nobody can log in with the new UI of the Manager, which has no login with a Comfy account yet. Start ComfyUI with --enable-manager-legacy-ui.")
    return reasons


def lock_advice(login):
    if not login.is_accounts_file_writable():
        return []
    return [f"Recommended: lock the permissions of {ACCOUNTS_FILE}, so that the account that runs ComfyUI can read it and cannot change it."]


def say(lines):
    for line in lines:
        logging.info(f'[ComfyUI-Manager] {line}')


def add_routes(routes, login, login_session, boot_id, comfy=None):
    def with_session(response, account=None):
        response.set_cookie(COOKIE, login.sessions.issue(account), max_age=SESSION_SECONDS, path='/', secure=True, httponly=True, samesite='Strict')
        return response

    async def answer(request, refused, act, *names):
        rejected = manager_security.reject_non_json_post(request)
        if rejected is not None:
            return rejected
        try:
            if refused is not None:
                raise refused
            if request.content_length is None or request.content_length > BODY_MAX:
                raise ValueError('the body is too large')
            body = await request.json()
            if not isinstance(body, dict) or not all(isinstance(body.get(name), str) for name in names):
                raise ValueError('not the body of this request')
            response = act(*(body[name] for name in names))
            return await response if inspect.isawaitable(response) else response
        except Refused as e:
            return web.json_response(e.answer, status=e.status)
        except (KeyError, ValueError):
            return web.Response(status=400, text='Invalid request.')

    async def answer_password_login(request, act, *names):
        return await answer(request, login.refusal_of_password(is_on_loopback(request)), act, *names)

    def page_file(name, content_type):
        return web.FileResponse(os.path.join(JS_PATH, name), headers={'Content-Type': content_type, 'Cache-Control': 'no-cache'})

    @routes.get('/v2/manager/auth/status')
    async def get_status(request):
        shows_paths = may_see_paths(request)
        loopback = is_on_loopback(request)
        has_session = login.sessions.is_valid(request.cookies.get(COOKIE))
        status = {
            'login_session': login.rule.value,
            'https': login.https,
            'password_set': login.record() is not None,
            'reset_token_set': login.read_reset_token() is not None,
            'session_required': login.refusal(loopback, logged_in=False) is not None,
            'logged_in': has_session and login.refusal(loopback, logged_in=True) is None,
            'on_this_machine': shows_paths,
            'boot_id': boot_id,
        }
        if login.is_by_account:
            status['allowed_accounts'] = login.allowed_accounts()
        if shows_paths:
            wrong_value = login_session if login.rule in (SessionRule.INVALID, SessionRule.DISABLE) else None
            status['server'] = {**lines_for_this_machine(wrong_value), **lines_about_accounts(login)}
        return web.json_response(status, headers={'Cache-Control': 'no-store'})

    @routes.post('/v2/manager/auth/challenge')
    async def post_challenge(request):
        return await answer_password_login(request, lambda client_first_bare: web.json_response({'server_first': login.challenge(client_first_bare)}), 'client_first_bare')

    @routes.post('/v2/manager/auth/login')
    async def post_login(request):
        def log_in(client_final_no_proof, proof):
            return with_session(web.json_response({'server_final': login.log_in(client_final_no_proof, proof)}))

        return await answer_password_login(request, log_in, 'client_final_no_proof', 'proof')

    @routes.post('/v2/manager/auth/logout')
    async def post_logout(request):
        def log_out():
            login.sessions.log_out(request.cookies.get(COOKIE))
            response = web.json_response({})
            response.del_cookie(COOKIE)
            return response

        return await answer(request, login.refusal(is_on_loopback(request), logged_in=True), log_out)

    @routes.post('/v2/manager/auth/setup/begin')
    async def post_setup_begin(request):
        return await answer_password_login(request, lambda: web.json_response(login.begin_setup()))

    @routes.post('/v2/manager/auth/setup/finish')
    async def post_setup_finish(request):
        def finish(*record):
            login.finish_setup(*record)
            say(["The Manager password is set. login_reset_token in config.ini is empty and a comment again."])
            return with_session(web.json_response({}))

        return await answer_password_login(request, finish, 'hash_key', 'stored_key', 'server_key', 'signature')

    if comfy is not None:
        def refusal_of_account():
            return login.refusal(loopback=False, logged_in=True)

        @routes.post('/v2/manager/auth/comfy/nonce')
        async def post_comfy_nonce(request):
            return await answer(request, refusal_of_account(), lambda: web.json_response({'nonce': comfy.begin()}))

        @routes.post('/v2/manager/auth/comfy/login')
        async def post_comfy_login(request):
            async def finish(token):
                return with_session(web.json_response({}), await comfy.finish(token))

            return await answer(request, refusal_of_account(), finish, 'token')

    @routes.get('/v2/manager/auth/page')
    async def get_page(_):
        return page_file('login-page.html', 'text/html; charset=utf-8')

    # The files of the page are in the folders that an extension has. ../../scripts/ui.js, which an extension gets
    # from the frontend, is therefore next to them.
    @routes.get('/v2/manager/auth/page/js/{name}')
    async def get_page_script(request):
        name = request.match_info['name']
        if name not in PAGE_FILES:
            return web.Response(status=404)
        return page_file(name, PAGE_FILES[name])

    @routes.get('/v2/manager/auth/scripts/ui.js')
    async def get_page_ui(_):
        return page_file('login-page-el.js', 'text/javascript')


class Gate:
    package = __name__.partition('.')[0] + '.'

    def __init__(self, login):
        self.login = login

    def __call__(self, request):
        module = request.match_info.handler.__module__
        if not module.startswith(self.package) or module == __name__:
            return None
        refused = self.login.refusal(is_on_loopback(request), self.login.sessions.is_valid(request.cookies.get(COOKIE)))
        return refused and web.json_response(refused.answer, status=refused.status)


def start(boot_id):
    add_login_lines(context.manager_config_path)
    login_session = read_login_session(context.manager_config_path)
    rule = session_rule(login_session)
    accounts = read_allowed_accounts(os.path.join(context.manager_files_path, ACCOUNTS_FILE))
    if rule is SessionRule.DISABLE and accounts is NoList.ABSENT:
        return None

    # the condition under which the server.py of ComfyUI serves https
    https = bool(args.tls_keyfile and args.tls_certfile)
    login = Login(rule, https, context.manager_config_path, context.manager_files_path, accounts)
    comfy = None
    if login.is_by_account:
        from .comfy_login import ComfyLogin
        comfy = ComfyLogin(accounts, is_network_off(context.manager_config_path))
    add_routes(PromptServer.instance.routes, login, login_session, boot_id, comfy)
    say(startup_lines(login, comfy) + lock_advice(login))
    return Gate(login)
