"""Shared settings-file writer for glob and legacy."""
import configparser
import logging
import os
import re
import tempfile
from enum import Enum
from typing import NamedTuple, Optional


class DirtyTrackingConfig(dict):
    """Track keys assigned after loading the startup configuration."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.dirty_keys = set()

    def __setitem__(self, key, value):
        self.dirty_keys.add(key)
        super().__setitem__(key, value)

    def update(self, *args, **kwargs):
        incoming = dict(*args, **kwargs)
        self.dirty_keys.update(incoming)
        super().update(incoming)


SETTING_VALUES = {
    'security_level': ('normal', 'strong', 'normal-', 'weak'),
    'network_mode': ('public', 'private', 'offline', 'personal_cloud'),
    'db_mode': ('cache', 'channel', 'local', 'remote'),
    'update_policy': ('stable-comfyui', 'nightly-comfyui', 'stable', 'nightly'),
    'dependency_policy': ('none', 'ask'),
}
# git and libgit2 keep a depth in an `int` of C
MAX_GIT_CLONE_DEPTH = 2 ** 31 - 1


def with_valid_values(settings):
    for key, values in SETTING_VALUES.items():
        if key not in settings:
            continue
        default = values[0]
        if settings[key] not in values:
            logging.warning(f"[ComfyUI-Manager] {key} = {settings[key]!r} in config.ini is not valid; '{default}' is used.")
            settings[key] = default

    depth = settings['git_clone_depth']
    if depth.isdecimal() and int(depth) <= MAX_GIT_CLONE_DEPTH:
        settings['git_clone_depth'] = int(depth)
    else:
        logging.warning(f"[ComfyUI-Manager] git_clone_depth = {depth!r} in config.ini is not valid; '0' is used.")
        settings['git_clone_depth'] = 0

    return settings


LOGIN_LINES = {
    'login_session': '# login_session = always',
    'login_reset_token': '# login_reset_token =',
}


LOGIN_SESSION_LINE = re.compile(rb'\s*login_session\b\s*[=:]?(.*)', re.IGNORECASE)


def login_session_in_broken_config(config_path):
    try:
        with open(config_path, 'rb') as file:
            utf16_as_ascii = file.read().replace(b'\0', b'')
    except OSError:
        return None
    values = [line[1] for line in map(LOGIN_SESSION_LINE.fullmatch, utf16_as_ascii.splitlines()) if line]
    return values[-1].decode(errors='replace').strip() if values else None


def without_token(text):
    """The text of an error about config.ini, which can quote the line of the reset token, without the token."""
    return re.sub('login_reset_token.*', 'login_reset_token ...', text, flags=re.IGNORECASE)


class _Kind(Enum):
    HEADER = 'header'
    OPTION = 'option'
    LOGIN_COMMENT = 'login comment'


class _Entry(NamedTuple):
    kind: _Kind
    section: Optional[str]
    name: str
    first: int
    end: int


def _read_lines(config_path):
    config = configparser.ConfigParser(strict=False, interpolation=None)
    with open(config_path) as file:
        text = file.read()
        newline = file.newlines
    config.read_string(text, config_path)
    return text.split('\n'), config, newline if isinstance(newline, str) else None


def _entries(lines):
    """The entries as configparser finds them: a line that is indented deeper than its option goes on with its value."""
    entries = []
    section, option, indent = None, None, 0
    for number, line in enumerate(lines):
        text = line.strip()
        if text.startswith(('#', ';')):
            comment = re.fullmatch(r'[#;]\s*(\w+)\s*[=:]\s*\S*', text)
            if comment and comment[1] in LOGIN_LINES:
                entries.append(_Entry(_Kind.LOGIN_COMMENT, section, comment[1], number, number + 1))
            continue
        if not text:
            continue

        depth = len(line) - len(line.lstrip())
        if option is not None and depth > indent:
            entries[option:] = [entries[option]._replace(end=number + 1)]  # a comment between is inside the value
            continue

        indent = depth
        header = configparser.ConfigParser.SECTCRE.match(text)
        if header:
            section, option = header['header'], None
            entries.append(_Entry(_Kind.HEADER, section, section, number, number + 1))
        else:
            option, name = len(entries), re.split('[=:]', text, maxsplit=1)[0].strip().lower()
            entries.append(_Entry(_Kind.OPTION, section, name, number, number + 1))
    return entries


def _set_line(lines, key, value):
    entries = _entries(lines)
    default = [entry for entry in entries if entry.section == 'default']
    own = [entry for entry in default if entry.kind is _Kind.OPTION and entry.name == key]
    comments = [entry for entry in default if entry.kind is _Kind.LOGIN_COMMENT and entry.name == key]
    if own or comments:
        replaced = (own or comments)[-1]  # configparser takes the last one of two
        first, end = replaced.first, replaced.end
    else:
        first = end = [entry for entry in default if entry.kind is not _Kind.LOGIN_COMMENT][-1].end

    # As deep as the line it replaces, or as the option below it, which would be a line of this value if it were deeper.
    model = own[-1] if own else next((entry for entry in entries if entry.kind is not _Kind.LOGIN_COMMENT and entry.first >= end), None)
    indent = re.match(r'\s*', lines[model.first])[0] if model and model.kind is _Kind.OPTION else ''
    value = str(value).replace('\r', '').replace('\n', '').replace('\x00', '')
    lines[first:end] = [f'{indent}{key} = {value}']


def _add_missing_login_lines(lines):
    default = [entry for entry in _entries(lines) if entry.section == 'default']
    names = {entry.name for entry in default if entry.kind is not _Kind.HEADER}
    missing = [line for key, line in LOGIN_LINES.items() if key not in names]
    lines[default[-1].end:default[-1].end] = missing
    return bool(missing)


def replace_file(path, text, newline=None):
    directory = os.path.dirname(path)
    if directory and not os.path.exists(directory):
        os.makedirs(directory)

    # Replace from the same directory so readers never see a partial write.
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            'w', dir=directory or '.', prefix='.config-', suffix='.tmp', delete=False, newline=newline
        ) as file:
            tmp_path = file.name
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        # Retain the existing mode instead of the temporary file's 0600.
        if os.path.exists(path):
            os.chmod(tmp_path, os.stat(path).st_mode & 0o777)
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None and os.path.exists(tmp_path):
            os.remove(tmp_path)


def write_config_merged(config_path, cached, written_config_keys):
    lines, newline, has_default, login_session = [], None, False, None
    try:
        lines, config, newline = _read_lines(config_path)
        has_default = config.has_section('default')
    except FileNotFoundError:
        pass
    except OSError as e:
        raise OSError(f"'{config_path}' exists but could not be read; refusing to overwrite it with default settings. Fix the file's permissions, then retry.") from e
    except (configparser.Error, UnicodeDecodeError) as e:
        # Preserve the existing fallback for malformed files.
        logging.warning(f"[ComfyUI-Manager] '{config_path}' could not be parsed ({without_token(str(e))}); rewriting it from the current settings.")
        lines = []
        login_session = login_session_in_broken_config(config_path)

    if has_default:
        keys = [key for key in written_config_keys if key in cached.dirty_keys]
    else:
        lines += ['[default]', '']
        keys = list(written_config_keys)

    for key in keys:
        _set_line(lines, key, cached[key])
    if login_session is not None:
        _set_line(lines, 'login_session', login_session)
    _add_missing_login_lines(lines)
    replace_file(config_path, '\n'.join(lines), newline)

    # Clear only persisted keys, and only after a successful write.
    cached.dirty_keys.difference_update(keys)


def _refuse_read_only(config_path):
    # os.replace would take the place of a file that its owner has locked
    if not os.access(config_path, os.W_OK):
        raise PermissionError(f"'{config_path}' is read-only")


def add_login_lines(config_path):
    try:
        lines, config, newline = _read_lines(config_path)
        if config.has_section('default') and _add_missing_login_lines(lines):
            _refuse_read_only(config_path)
            replace_file(config_path, '\n'.join(lines), newline)
    except (OSError, configparser.Error, UnicodeDecodeError):
        pass


def set_login(config_path, reset_token, turn_on):
    lines, config, newline = _read_lines(config_path)
    _refuse_read_only(config_path)
    if not config.has_section('default'):
        lines += ['[default]', '']
    if turn_on:
        _set_line(lines, 'login_session', 'always')
    _set_line(lines, 'login_reset_token', reset_token)
    replace_file(config_path, '\n'.join(lines), newline)


def clear_reset_token(config_path):
    lines, _, newline = _read_lines(config_path)
    _refuse_read_only(config_path)
    for entry in reversed(_entries(lines)):
        # [default] has what is in [DEFAULT] as well
        if entry.kind is _Kind.OPTION and entry.name == 'login_reset_token' and entry.section in ('default', configparser.DEFAULTSECT):
            lines[entry.first:entry.end] = [LOGIN_LINES['login_reset_token']]
    replace_file(config_path, '\n'.join(lines), newline)
