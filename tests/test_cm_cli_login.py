import datetime
import json
import os
import ssl
import stat
import sys

import pytest
from cryptography import x509

import warm_python
from manager_test_utils import GLOB_DIR

CM_CLI = GLOB_DIR.parent / 'cm-cli.py'
TOKEN = 'a-token-of-mine'

FOLDER_PATHS = '''
import os
base = os.path.dirname(os.path.abspath(__file__))
folder_names_and_paths = {'custom_nodes': ([os.path.join(base, 'custom_nodes')], set())}

def get_user_directory():
    return os.path.join(base, 'user')

def get_folder_paths(name):
    return folder_names_and_paths[name][0]
'''
PROTECTED = '''
def get_system_user_directory(name='system'):
    return os.path.join(get_user_directory(), '__' + name)
'''
RUN = '''
import getpass, json, runpy, sys
cm_cli, around, *arguments = sys.argv[1:]
around = json.loads(around)
sys.modules.update(dict.fromkeys(around['missing_packages']))
getpass.getpass = (lambda prompt: around['typed'].pop(0)) if around['terminal_hides_typing'] else getpass.fallback_getpass
sys.argv = [cm_cli, *arguments]
runpy.run_path(cm_cli, run_name='__main__')
'''


def make_comfyui(folder, protected=True):
    (folder / 'utils').mkdir(parents=True)
    (folder / 'utils' / 'extra_config.py').write_text('def load_extra_path_config(path):\n    pass\n')
    (folder / 'folder_paths.py').write_text(FOLDER_PATHS + (PROTECTED if protected else ''))
    (folder / 'custom_nodes').mkdir()
    files = folder / 'user' / ('__manager' if protected else 'default/ComfyUI-Manager')
    files.mkdir(parents=True)
    return files


@pytest.fixture
def ini(tmp_path):
    return make_comfyui(tmp_path / 'ComfyUI') / 'config.ini'


@pytest.fixture
def cm_cli(tmp_path):
    def cm_cli(*arguments, typed=(), terminal_hides_typing=True, missing_packages=()):
        env = {**os.environ, 'COMFYUI_PATH': str(tmp_path / 'ComfyUI')}
        around = {'typed': typed, 'terminal_hides_typing': terminal_hides_typing, 'missing_packages': missing_packages}
        done = warm_python.run(RUN, str(CM_CLI), json.dumps(around), *arguments, cwd=tmp_path, env=env, timeout=180)
        assert 'Traceback' not in done.stderr, done.stderr[-3000:]
        cm_cli.printed = done.stdout + done.stderr
        return done.returncode, [line for line in done.stdout.splitlines() if line.strip()][-2:]

    return cm_cli


def test_the_login_is_turned_on_with_the_token(cm_cli, ini):
    ini.write_text('[default]\n# mine\nuse_uv = True\n# login_session = always\n# login_reset_token =\n')

    code, said = cm_cli('reset-login', typed=[TOKEN, TOKEN])

    assert code == 0
    assert ini.read_text() == f'[default]\n# mine\nuse_uv = True\nlogin_session = always\nlogin_reset_token = {TOKEN}\n'
    assert said == ['Wrote login_session = always and login_reset_token to config.ini. Open the Manager and set a password with this token.',
                    'The login was off until now: if ComfyUI is running, restart it first.']
    assert TOKEN not in cm_cli.printed


@pytest.mark.parametrize('session, where', [('always', 'the Manager'), ('Non-Loopback', '/api/manager/auth/page of ComfyUI')])
def test_a_login_that_is_on_stays_as_it_is_and_needs_no_restart(cm_cli, ini, session, where):
    ini.write_text(f'[default]\nlogin_session = {session}\n# login_reset_token =\n')

    code, said = cm_cli('reset-login', typed=[TOKEN, TOKEN])

    assert code == 0
    assert ini.read_text() == f'[default]\nlogin_session = {session}\nlogin_reset_token = {TOKEN}\n'
    assert said[-1] == f'Wrote login_reset_token to config.ini. Open {where} and set a password with this token.'


@pytest.mark.parametrize('session', ['disable', 'alwyas'])
def test_a_login_that_is_not_on_is_turned_on(cm_cli, ini, session):
    ini.write_text(f'[default]\nlogin_session = {session}\n# login_reset_token =\n')

    assert cm_cli('reset-login', typed=[TOKEN, TOKEN])[0] == 0
    assert ini.read_text() == f'[default]\nlogin_session = always\nlogin_reset_token = {TOKEN}\n'


def test_before_the_first_start_the_file_gets_the_settings_of_that_start(cm_cli, ini):
    assert cm_cli('reset-login', typed=[TOKEN, TOKEN])[0] == 0

    lines = ini.read_text().splitlines()
    assert lines[0] == '[default]' and 'security_level = normal' in lines and 'file_logging = True' in lines
    assert lines[-2:] == ['login_session = always', f'login_reset_token = {TOKEN}']


@pytest.mark.parametrize('typed', [(TOKEN, TOKEN + '!'), ('short-7', 'short-7'), ('', ''), ('t\u00f6ken-of-mine',) * 2, (' token-of-mine',) * 2, ('token\tof-mine',) * 2],
                         ids=['two entries', 'short', 'empty', 'not ASCII', 'space at an end', 'control character'])
def test_a_token_that_config_ini_cannot_give_back_is_not_written(cm_cli, ini, typed):
    ini.write_text('[default]\nuse_uv = True\n')

    code, said = cm_cli('reset-login', typed=typed)

    assert code == 1
    assert ini.read_text() == '[default]\nuse_uv = True\n'
    assert 'Nothing was changed.' in said[-1]
    assert not [text for text in typed if text and text in cm_cli.printed]


def test_a_file_that_cannot_be_read_is_not_changed_and_not_quoted(cm_cli, ini):
    broken = f'[default]\nlogin_reset_token {TOKEN}\n'
    ini.write_text(broken)

    assert cm_cli('reset-login', typed=[TOKEN, TOKEN])[0] == 1
    assert ini.read_text() == broken
    assert TOKEN not in cm_cli.printed


def test_where_what_is_typed_cannot_be_hidden_nothing_is_asked(cm_cli, ini):
    ini.write_text('[default]\n')

    code, said = cm_cli('reset-login', terminal_hides_typing=False)

    assert code == 1
    assert said[-1] == 'This terminal cannot hide what is typed. Nothing was changed. Run this in a terminal window.'
    assert ini.read_text() == '[default]\n'


def test_the_user_directory_of_the_server_can_be_given(cm_cli, ini, tmp_path):
    ini.write_text('[default]\n')
    other = tmp_path / 'data' / 'user' / '__manager'
    other.mkdir(parents=True)
    (other / 'config.ini').write_text('[default]\n')

    assert cm_cli('reset-login', '--user-directory', str(tmp_path / 'data' / 'user'), typed=[TOKEN, TOKEN])[0] == 0
    assert TOKEN in (other / 'config.ini').read_text()
    assert ini.read_text() == '[default]\n'


def test_beside_an_older_comfyui_no_token_is_asked_for(cm_cli, tmp_path):
    ini = make_comfyui(tmp_path / 'ComfyUI', protected=False) / 'config.ini'
    ini.write_text('[default]\n')

    code, said = cm_cli('reset-login', typed=[TOKEN, TOKEN])

    assert code == 1
    assert said[-1] == 'The login needs a newer ComfyUI: this one lets every browser read config.ini. Nothing was changed. Update ComfyUI first.'
    assert ini.read_text() == '[default]\n'


def test_the_certificate_is_one_that_comfyui_can_serve_with(cm_cli, ini, tmp_path):
    folder = tmp_path / 'new folder'

    code, said = cm_cli('make-cert', '--out', str(folder))

    assert code == 0
    assert said[-1] == f'Wrote key.pem and cert.pem to {folder}: a certificate of your own, good for 365 days.'
    # as the server.py of ComfyUI loads it
    tls = ssl.SSLContext(protocol=ssl.PROTOCOL_TLS_SERVER, verify_mode=ssl.CERT_NONE)
    tls.load_cert_chain(certfile=folder / 'cert.pem', keyfile=folder / 'key.pem')
    certificate = x509.load_pem_x509_certificate((folder / 'cert.pem').read_bytes())
    assert certificate.not_valid_after_utc - datetime.datetime.now(datetime.timezone.utc) > datetime.timedelta(days=364)
    assert 'localhost' in certificate.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.DNSName)
    if sys.platform != 'win32':
        assert stat.S_IMODE((folder / 'key.pem').stat().st_mode) == 0o600


@pytest.mark.parametrize('name', ['key.pem', 'cert.pem'])
def test_a_file_that_is_there_is_not_replaced(cm_cli, ini, tmp_path, name):
    (tmp_path / name).write_text('mine')

    code, said = cm_cli('make-cert', '--out', str(tmp_path))

    assert code == 1
    assert {path.name: path.read_text() for path in tmp_path.glob('*.pem')} == {name: 'mine'}
    assert 'Nothing was changed.' in said[-1]


def test_without_cryptography_make_cert_says_what_to_install(cm_cli, ini, tmp_path):
    code, said = cm_cli('make-cert', '--out', 'pem', missing_packages=['cryptography'])

    assert code == 1
    assert said[-1] == f'make-cert needs the Python package cryptography, which is not installed. Nothing was changed. To install it: {sys.executable} -m pip install cryptography'
    assert not (tmp_path / 'pem').exists()


def test_without_cryptography_the_rest_of_cm_cli_works(cm_cli, ini):
    assert cm_cli('--help', missing_packages=['cryptography'])[0] == 0
