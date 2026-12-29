import configparser
import datetime
import getpass
import os
import ssl
import stat
import sys
import warnings
from types import SimpleNamespace

import pytest
import typer
from cryptography import x509

from login_testutil import config_writer, manager_login, self_signed_cert
from test_cm_cli_output import cm_cli, core, manager  # noqa: F401

TOKEN = 'a-token-of-mine'


@pytest.fixture
def ini(tmp_path):
    return tmp_path / 'config.ini'


@pytest.fixture
def reset(cm_cli, ini, monkeypatch):  # noqa: F811
    def reset(*typed, ask=None):
        typed = list(typed)
        monkeypatch.setattr(getpass, 'getpass', ask or (lambda prompt: typed.pop(0)))
        context = SimpleNamespace(manager_config_path=str(ini), update_user_directory=reset.folders.append)
        first_start = SimpleNamespace(write_config=lambda: ini.write_text('[default]\nuse_uv = True\n'))
        scope = cm_cli('reset_login', context=context, glob_core=first_start, getpass=getpass, warnings=warnings, configparser=configparser,
                       manager_login=manager_login, set_login=config_writer.set_login)
        try:
            scope['reset_login'](user_directory=reset.folder)
        except typer.Exit as e:
            return e.exit_code
        return 0

    reset.folders, reset.folder = [], None
    return reset


def test_the_login_is_turned_on_with_the_token(reset, ini, cm_cli):  # noqa: F811
    ini.write_text('[default]\n# mine\nuse_uv = True\n# login_session = always\n# login_reset_token =\n')

    assert reset(TOKEN, TOKEN) == 0
    assert ini.read_text() == f'[default]\n# mine\nuse_uv = True\nlogin_session = always\nlogin_reset_token = {TOKEN}\n'
    assert cm_cli.said() == ['Wrote login_session = always and login_reset_token to config.ini. Open the Manager and set a password with this token.',
                             'The login was off until now: if ComfyUI is running, restart it first.']


@pytest.mark.parametrize('session, where', [('always', 'the Manager'), ('Non-Loopback', '/api/v2/manager/auth/page of ComfyUI')])
def test_a_login_that_is_on_stays_as_it_is_and_needs_no_restart(reset, ini, cm_cli, session, where):  # noqa: F811
    ini.write_text(f'[default]\nlogin_session = {session}\n# login_reset_token =\n')

    assert reset(TOKEN, TOKEN) == 0
    assert ini.read_text() == f'[default]\nlogin_session = {session}\nlogin_reset_token = {TOKEN}\n'
    assert cm_cli.said() == [f'Wrote login_reset_token to config.ini. Open {where} and set a password with this token.']


@pytest.mark.parametrize('session', ['disable', 'alwyas'])
def test_a_login_that_is_not_on_is_turned_on(reset, ini, cm_cli, session):  # noqa: F811
    ini.write_text(f'[default]\nlogin_session = {session}\n# login_reset_token =\n')

    assert reset(TOKEN, TOKEN) == 0
    assert ini.read_text() == f'[default]\nlogin_session = always\nlogin_reset_token = {TOKEN}\n'
    assert cm_cli.said()[1:] == ['The login was off until now: if ComfyUI is running, restart it first.']


def test_before_the_first_start_the_file_gets_the_settings_of_that_start(reset, ini):
    assert reset(TOKEN, TOKEN) == 0
    assert ini.read_text() == f'[default]\nuse_uv = True\nlogin_session = always\nlogin_reset_token = {TOKEN}\n'


@pytest.mark.parametrize('typed', [(TOKEN, TOKEN + '!'), ('short-7', 'short-7'), ('', ''), ('t\u00f6ken-of-mine',) * 2, (' token-of-mine',) * 2, ('token\tof-mine',) * 2],
                         ids=['two entries', 'short', 'empty', 'not ASCII', 'space at an end', 'control character'])
def test_a_token_that_config_ini_cannot_give_back_is_not_written(reset, ini, cm_cli, typed):  # noqa: F811
    ini.write_text('[default]\nuse_uv = True\n')

    assert reset(*typed) == 1
    assert ini.read_text() == '[default]\nuse_uv = True\n'
    said = ' '.join(cm_cli.said())
    assert 'Nothing was changed.' in said
    assert not [text for text in typed if text and text in said]


def test_a_file_that_cannot_be_read_is_not_changed_and_not_quoted(reset, ini, cm_cli):  # noqa: F811
    broken = f'[default]\nlogin_reset_token {TOKEN}\n'
    ini.write_text(broken)

    assert reset(TOKEN, TOKEN) == 1
    assert ini.read_text() == broken
    assert TOKEN not in ' '.join(cm_cli.said())


def test_where_what_is_typed_cannot_be_hidden_nothing_is_asked(reset, ini, cm_cli, monkeypatch):  # noqa: F811
    ini.write_text('[default]\n')
    monkeypatch.setattr(sys, 'stdin', open(os.devnull))
    without_a_terminal = getpass.fallback_getpass

    assert reset(ask=without_a_terminal) == 1
    assert ini.read_text() == '[default]\n'
    assert cm_cli.said() == ['This terminal cannot hide what is typed. Nothing was changed. Run this in a terminal window.']


def test_the_folder_of_the_server_can_be_given(reset, ini):
    reset.folder = '/data/user/__manager'
    reset(TOKEN, TOKEN)

    assert reset.folders == ['/data/user/__manager']


@pytest.fixture
def make(cm_cli):  # noqa: F811
    def make(out):
        scope = cm_cli('make_certificate', make_cert=self_signed_cert.make_cert, DAYS=self_signed_cert.DAYS)
        try:
            scope['make_certificate'](out=str(out))
        except typer.Exit as e:
            return e.exit_code
        return 0

    return make


def test_the_certificate_is_one_that_comfyui_can_serve_with(make, tmp_path, cm_cli):  # noqa: F811
    folder = tmp_path / 'new folder'

    assert make(folder) == 0
    assert cm_cli.said() == [f'Wrote key.pem and cert.pem to {folder}: a certificate of your own, good for 365 days.']
    # as the server.py of ComfyUI loads it
    tls = ssl.SSLContext(protocol=ssl.PROTOCOL_TLS_SERVER, verify_mode=ssl.CERT_NONE)
    tls.load_cert_chain(certfile=folder / 'cert.pem', keyfile=folder / 'key.pem')
    certificate = x509.load_pem_x509_certificate((folder / 'cert.pem').read_bytes())
    assert certificate.not_valid_after_utc - datetime.datetime.now(datetime.timezone.utc) > datetime.timedelta(days=364)
    assert 'localhost' in certificate.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.DNSName)


@pytest.mark.skipif(sys.platform == 'win32', reason='the files of Windows have no mode')
def test_only_the_owner_can_read_the_key(make, tmp_path):
    make(tmp_path)

    assert stat.S_IMODE((tmp_path / 'key.pem').stat().st_mode) == 0o600


@pytest.mark.parametrize('name', ['key.pem', 'cert.pem'])
def test_a_file_that_is_there_is_not_replaced(make, tmp_path, name, cm_cli):  # noqa: F811
    (tmp_path / name).write_text('mine')

    assert make(tmp_path) == 1
    assert {path.name: path.read_text() for path in tmp_path.glob('*.pem')} == {name: 'mine'}
    assert 'Nothing was changed.' in cm_cli.said()[0]
