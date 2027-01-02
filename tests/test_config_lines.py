import configparser
import logging
import os
import stat
import sys

import pytest

from _install_flags_testutil import import_reader
from login_testutil import config_writer

COMMENTS = '# login_session = always\n# login_reset_token =\n'
TOKEN = 'a-token-of-mine'

needs_modes = pytest.mark.skipif(sys.platform == 'win32' or os.geteuid() == 0, reason='needs a file that this user cannot write')


@pytest.fixture
def ini(tmp_path):
    return tmp_path / 'config.ini'


@pytest.fixture(params=['glob', 'legacy'])
def core(request, ini, monkeypatch):
    core = import_reader(request.param)
    monkeypatch.setattr(core, 'cached_config', None)
    monkeypatch.setattr(core.context, 'manager_config_path', str(ini))
    return core


def write(ini, text):
    ini.write_bytes(text.encode())


def read(ini):
    return ini.read_bytes().decode()


def values(ini):
    config = configparser.ConfigParser(strict=False, interpolation=None)
    config.read(ini)
    return dict(config['default'])


def change(ini, **settings):
    cached = config_writer.DirtyTrackingConfig(db_mode='cache', use_uv=True, channel_url='')
    cached.update(settings)
    config_writer.write_config_merged(str(ini), cached, ('db_mode', 'use_uv', 'channel_url'))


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


def test_an_indented_option_below_the_comments_stays_an_option(ini):
    write(ini, '[default]\n' + COMMENTS + '  db_mode = cache\n')

    config_writer.set_login(str(ini), TOKEN, turn_on=True)

    assert values(ini) == {'login_session': 'always', 'login_reset_token': TOKEN, 'db_mode': 'cache'}


def test_the_line_endings_of_windows_stay(ini):
    write(ini, '[default]\r\n# note\r\ndb_mode = cache\r\n')

    change(ini, db_mode='local')

    assert read(ini) == '[default]\r\n# note\r\ndb_mode = local\r\n' + COMMENTS.replace('\n', '\r\n')


@pytest.mark.skipif(sys.platform == 'win32', reason='the files of Windows have no mode')
def test_the_mode_of_the_file_stays_and_a_new_one_is_for_its_owner(ini):
    change(ini)
    assert stat.S_IMODE(ini.stat().st_mode) == 0o600

    ini.chmod(0o640)
    change(ini, db_mode='local')
    assert stat.S_IMODE(ini.stat().st_mode) == 0o640


def test_a_new_config_ini_has_the_items_of_the_login_as_comments(core, ini):
    core.write_config()

    assert read(ini).startswith('[default]\n')
    assert read(ini).endswith('\n' + COMMENTS)
    assert not [key for key in values(ini) if key.startswith('login_')]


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
    with pytest.raises(PermissionError):
        config_writer.set_login(str(ini), TOKEN, turn_on=True)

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


def test_the_settings_of_the_manager_have_neither_item_and_a_write_keeps_both(core, ini):
    on = f'[default]\nlogin_session = non-loopback\nlogin_reset_token = {TOKEN}\n'
    write(ini, on)

    settings = core.get_config()
    settings['db_mode'] = 'local'
    core.write_config()

    assert not [key for key in settings if key.startswith('login_')]
    assert TOKEN not in str(settings)
    assert read(ini) == on + 'db_mode = local\n'


@pytest.mark.parametrize('text, kept', [
    ('[default]\nlogin_session = always\ndb_mode cache\n', 'always'),
    ('[default]\nLogin_Session: alwyas\ndb_mode cache\n', 'alwyas'),
    (f'[default]\nlogin_session = non-loopback\nlogin_reset_token {TOKEN}\n', 'non-loopback'),
], ids=['on', 'unknown value', 'broken token line'])
def test_a_file_that_cannot_be_parsed_keeps_its_login_when_it_is_written_anew(core, ini, text, kept):
    write(ini, text)

    core.get_config()['db_mode'] = 'local'
    core.write_config()

    assert values(ini)['login_session'] == kept
    assert 'login_reset_token' not in values(ini)
    assert TOKEN not in read(ini)


def test_a_file_that_cannot_be_parsed_and_has_no_login_gets_none_when_it_is_written_anew(core, ini):
    write(ini, '[default]\n# login_session = always\ndb_mode cache\n')

    core.get_config()['db_mode'] = 'local'
    core.write_config()

    assert not [key for key in values(ini) if key.startswith('login_')]
    assert COMMENTS in read(ini)


@pytest.mark.parametrize('text', [f'[default]\nlogin_reset_token {TOKEN}\n', f'login_reset_token = {TOKEN}\n[default]\n'], ids=['no =', 'no section'])
def test_a_file_that_cannot_be_parsed_is_told_of_without_its_token(core, ini, text, caplog):
    write(ini, text)

    with caplog.at_level(logging.DEBUG):
        core.get_config()['db_mode'] = 'local'
        core.write_config()

    assert 'could not be read' in caplog.text and 'could not be parsed' in caplog.text
    assert TOKEN not in caplog.text
