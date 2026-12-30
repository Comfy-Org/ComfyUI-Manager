import configparser
import os
import stat
import subprocess
import sys
import textwrap

import pytest

import warm_python
from login_testutil import config_writer, manager_login
from manager_test_utils import GLOB_DIR
from test_config_values import read as run_core
from test_version_switch_old_files import OTHER_ENCODING

COMMENTS = '# login_session = always\n# login_reset_token =\n'
TOKEN = 'a-token-of-mine'

needs_modes = pytest.mark.skipif(sys.platform == 'win32' or os.geteuid() == 0, reason='needs a file that this user cannot write')


@pytest.fixture
def ini(tmp_path):
    return tmp_path / 'config.ini'


def write(ini, text):
    ini.write_bytes(text.encode())


def read(ini):
    return ini.read_bytes().decode()


def values_of(text):
    config = configparser.ConfigParser(strict=False, interpolation=None)
    config.read_string(text)
    return dict(config['default'])


def values(ini):
    return values_of(read(ini))


def change(ini, **settings):
    return config_writer.write_settings(str(ini), {'db_mode': 'cache', 'use_uv': True, 'channel_url': '', **settings}, settings)


WRITTEN_BY_HAND = '''; the settings of my server
[default]
# where the lists come from
db_mode = cache

  # indented by hand
use_uv: False
  True
# the last note
# login_session = always
# login_reset_token =

[mine]
# not of the Manager
db_mode = mine
'''


def test_a_changed_setting_changes_its_line_and_no_other(ini):
    write(ini, WRITTEN_BY_HAND)

    change(ini, db_mode='local')

    assert read(ini) == WRITTEN_BY_HAND.replace('db_mode = cache', 'db_mode = local')


def test_a_setting_that_the_file_says_already_keeps_its_line(ini):
    text = '[default]\ndb_mode:local\n' + COMMENTS
    write(ini, text)

    assert change(ini, db_mode='local') == ['db_mode']
    assert read(ini) == text


def test_a_value_of_more_lines_is_replaced_as_a_whole(ini):
    write(ini, WRITTEN_BY_HAND)

    change(ini, use_uv=True)

    assert read(ini) == WRITTEN_BY_HAND.replace('use_uv: False\n  True\n', 'use_uv = True\n')


def test_a_new_setting_goes_behind_the_last_one_of_the_section(ini):
    write(ini, WRITTEN_BY_HAND)

    change(ini, channel_url='https://example.test/%7Euser')

    assert read(ini) == WRITTEN_BY_HAND.replace('  True\n', '  True\nchannel_url = https://example.test/%7Euser\n')


@pytest.mark.parametrize('text', [
    '[default]\ndb_mode = cache\ndb_mode = remote\n',
    '[default]\ndb_mode = cache\n[mine]\na = 1\n[default]\nDB_Mode = remote\n',
    '[default]\n  use_uv = False\n  db_mode = cache\n  channel_url = x\n',
], ids=['key twice', 'section twice', 'indented options'])
def test_the_value_that_is_read_is_the_one_that_was_written(ini, text):
    write(ini, text)
    others = {key: value for key, value in values(ini).items() if key != 'db_mode'}

    change(ini, db_mode='local')

    assert values(ini) == {**others, 'db_mode': 'local'}


def test_a_value_cannot_add_a_line(ini):
    write(ini, '[default]\ndb_mode = cache\n')

    change(ini, db_mode='local\r\nlogin_session = disable\0')

    assert values(ini) == {'db_mode': 'locallogin_session = disable'}


def test_an_indented_option_below_the_comments_stays_an_option(ini):
    write(ini, '[default]\n' + COMMENTS + '  db_mode = cache\n')

    config_writer.set_login(str(ini), TOKEN, turn_on=True)

    assert values(ini) == {'login_session': 'always', 'login_reset_token': TOKEN, 'db_mode': 'cache'}


def test_the_line_endings_of_windows_stay(ini):
    write(ini, '[default]\r\n# note\r\ndb_mode = cache\r\n')

    change(ini, db_mode='local')

    assert read(ini) == '[default]\r\n# note\r\ndb_mode = local\r\n' + COMMENTS.replace('\n', '\r\n')


@pytest.mark.skipif(sys.platform == 'win32', reason='the files of Windows have no mode')
def test_a_write_keeps_the_mode_of_the_file_and_the_link_to_it(ini, tmp_path):
    target = tmp_path / 'elsewhere.ini'
    write(target, '[default]\ndb_mode = cache\n')
    target.chmod(0o640)
    ini.symlink_to(target)

    change(ini, db_mode='local')

    assert ini.is_symlink() and values(target)['db_mode'] == 'local'
    assert stat.S_IMODE(target.stat().st_mode) == 0o640


@pytest.mark.skipif(sys.platform == 'win32', reason='needs a limit on the size of a file')
def test_a_write_that_the_disk_refuses_whole_leaves_the_file_as_it_was(ini):
    write(ini, WRITTEN_BY_HAND)
    done = warm_python.run(textwrap.dedent('''
        import resource, signal, sys
        sys.path.insert(0, sys.argv[1])
        import manager_config_writer
        signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
        resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
        try:
            manager_config_writer.write_settings(sys.argv[2], {'db_mode': 'local'}, {'db_mode'})
        except OSError:
            sys.exit(7)
    '''), str(GLOB_DIR), str(ini), timeout=60)

    assert done.returncode == 7, done.stderr[-2000:]
    assert read(ini) == WRITTEN_BY_HAND


def test_a_new_config_ini_has_the_items_of_the_login_as_comments():
    _, _, text = run_core(None, changes=[('db_mode', 'local')])

    assert text.startswith('[default]\n')
    assert text.endswith('\n' + COMMENTS)
    assert values_of(text)['db_mode'] == 'local' and values_of(text)['security_level'] == 'normal'
    assert not [key for key in values_of(text) if key.startswith('login_')]


@pytest.mark.parametrize('text, expected', [
    ('[default]\ndb_mode = cache\n', '[default]\ndb_mode = cache\n' + COMMENTS),
    ('[default]\ndb_mode = cache\n\n# about it\n[mine]\na = 1\n', '[default]\ndb_mode = cache\n' + COMMENTS + '\n# about it\n[mine]\na = 1\n'),
    ('[default]\nlogin_session = disable\n', '[default]\nlogin_session = disable\n# login_reset_token =\n'),
    ('[default]\n;login_reset_token=x\n', '[default]\n;login_reset_token=x\n# login_session = always\n'),
], ids=['neither', 'another section', 'one of them', 'the other as a comment'])
def test_a_config_ini_without_them_gets_them(ini, text, expected):
    write(ini, text)

    config_writer.add_login_lines(str(ini))
    assert read(ini) == expected
    config_writer.add_login_lines(str(ini))
    assert read(ini) == expected


@pytest.mark.parametrize('text', ['this is not an ini file\n', '\ufeff[default]\ndb_mode = cache\n', '[mine]\na = 1\n'], ids=['unreadable', 'BOM', 'no [default]'])
def test_a_file_the_manager_does_not_read_is_left_alone(ini, text):
    write(ini, text)

    config_writer.add_login_lines(str(ini))

    assert read(ini) == text


def test_no_file_stays_no_file(ini):
    config_writer.add_login_lines(str(ini))

    assert not ini.exists()


@needs_modes
def test_a_read_only_file_is_left_alone(ini):
    write(ini, '[default]\ndb_mode = cache\n')
    ini.chmod(0o444)

    config_writer.add_login_lines(str(ini))
    for act in (lambda: config_writer.set_login(str(ini), TOKEN, turn_on=True), lambda: change(ini, db_mode='local')):
        with pytest.raises(PermissionError):
            act()

    assert read(ini) == '[default]\ndb_mode = cache\n'


def test_turning_the_login_on_takes_the_place_of_the_comments(ini):
    write(ini, WRITTEN_BY_HAND)

    config_writer.set_login(str(ini), TOKEN, turn_on=True)

    on = f'login_session = always\nlogin_reset_token = {TOKEN}\n'
    assert read(ini) == WRITTEN_BY_HAND.replace(COMMENTS, on)
    config_writer.clear_reset_token(str(ini))
    assert read(ini) == WRITTEN_BY_HAND.replace(COMMENTS, 'login_session = always\n# login_reset_token =\n')


def test_turning_the_login_on_writes_over_an_earlier_value(ini):
    write(ini, '[default]\nlogin_session = disable\n# login_reset_token = old-token-1\nlogin_reset_token = old-token-2\n')

    config_writer.set_login(str(ini), TOKEN, turn_on=True)

    assert values(ini) == {'login_session': 'always', 'login_reset_token': TOKEN}


def test_a_new_token_for_a_login_that_is_on_changes_no_other_line(ini):
    write(ini, '[default]\nlogin_session = non-loopback\n# login_reset_token =\n')

    config_writer.set_login(str(ini), TOKEN, turn_on=False)

    assert read(ini) == f'[default]\nlogin_session = non-loopback\nlogin_reset_token = {TOKEN}\n'


@pytest.mark.parametrize('text', [
    f'[default]\nlogin_reset_token = {TOKEN}\nLogin_Reset_Token: {TOKEN}\n',
    f'[default]\nlogin_reset_token = {TOKEN}\n[mine]\na = 1\n[default]\nlogin_reset_token = other-token\n',
    f'[DEFAULT]\nlogin_reset_token = {TOKEN}\n[default]\ndb_mode = cache\n',
], ids=['twice', 'section twice', '[DEFAULT]'])
def test_no_line_of_a_token_is_left(ini, text):
    write(ini, text)

    config_writer.clear_reset_token(str(ini))

    assert 'login_reset_token' not in values(ini)
    assert TOKEN not in read(ini)


def test_the_settings_of_the_manager_have_neither_item_and_a_write_keeps_both():
    on = f'[default]\npreview_method = none\nlogin_session = non-loopback\nlogin_reset_token = {TOKEN}\n'

    settings, _, text = run_core(on, changes=[('db_mode', 'local')])

    assert not [key for key in settings if key.startswith('login_')]
    assert TOKEN not in str(settings)
    assert text == on + 'db_mode = local\n'


@pytest.mark.parametrize('text, kept', [
    ('[default]\nlogin_session = always\ndb_mode cache\n', 'always'),
    ('[default]\nLogin_Session: alwyas\ndb_mode cache\n', 'alwyas'),
    (f'[default]\nlogin_session = non-loopback\nlogin_reset_token {TOKEN}\n', 'non-loopback'),
], ids=['on', 'unknown value', 'broken token line'])
def test_a_file_that_cannot_be_parsed_keeps_its_login_when_it_is_written_anew(text, kept):
    _, _, after = run_core(text, changes=[('db_mode', 'local')])

    assert values_of(after)['login_session'] == kept
    assert values_of(after)['db_mode'] == 'local'
    assert 'login_reset_token' not in values_of(after)
    assert TOKEN not in after


def test_a_file_that_cannot_be_parsed_is_written_anew_where_the_system_does_not_have_the_letters_of_its_login(ini):
    ini.write_bytes(b'[default]\nlogin_session = caf\xe9\ndb_mode cache\n')
    script = ("import sys; sys.path.insert(0, sys.argv[1])\n"
              "import manager_config_writer\n"
              "manager_config_writer.write_settings(sys.argv[2], {'db_mode': 'local'}, {'db_mode'})\n")

    done = subprocess.run([sys.executable, '-c', script, str(GLOB_DIR), str(ini)], capture_output=True, text=True, env={**os.environ, **OTHER_ENCODING}, timeout=60)

    assert done.returncode == 0, done.stderr[-2000:]
    assert values(ini)['db_mode'] == 'local'
    assert manager_login.session_rule(values(ini)['login_session']) is manager_login.SessionRule.INVALID


def test_a_file_that_cannot_be_parsed_and_has_no_login_gets_none_when_it_is_written_anew():
    _, _, after = run_core('[default]\n# login_session = always\ndb_mode cache\n', changes=[('db_mode', 'local')])

    assert not [key for key in values_of(after) if key.startswith('login_')]
    assert COMMENTS in after


@pytest.mark.parametrize('text', [f'[default]\nlogin_reset_token {TOKEN}\n', f'login_reset_token = {TOKEN}\n[default]\n'], ids=['no =', 'no section'])
def test_a_file_that_cannot_be_parsed_is_told_of_without_its_token(text):
    _, said, _ = run_core(text, changes=[('db_mode', 'local')])

    assert 'could not be read' in said and 'could not be parsed' in said
    assert TOKEN not in said
