import configparser
import os
import shutil
import subprocess
import sys

import pytest

from login_testutil import config_writer, load, manager_login
from manager_test_utils import GLOB_DIR
from test_version_switch_old_files import OTHER_ENCODING

SessionRule = manager_login.SessionRule

PREFERENCES = {
    "security_level": "strong", "network_mode": "private", "db_mode": "local", "preview_method": "taesd",
    "share_option": "none", "component_policy": "mine", "update_policy": "nightly-comfyui", "use_uv": "True",
    "file_logging": "False", "always_lazy_install": "True", "default_cache_as_channel_url": "True",
    "model_download_by_agent": "True", "downgrade_blacklist": "diffusers, kornia",
    "windows_selector_event_loop_policy": "True", "login_session": "always",
}
LEFT_BEHIND = ["allow_git_url_install", "allow_pip_install", "allow_flagged_nodepack_install",
               "channel_url", "http_channel_enabled", "bypass_ssl", "git_exe"]


@pytest.fixture
def migration(tmp_path):
    module = load("manager_migration", manager_login=manager_login, manager_config_writer=config_writer)
    module.legacy = tmp_path / "user" / "default" / "ComfyUI-Manager" / "config.ini"
    module.new = tmp_path / "user" / "__manager" / "config.ini"
    module.legacy.parent.mkdir(parents=True)
    return module


def migrated(migration, text):
    migration.legacy.write_text(text, encoding="utf-8")
    migration._migrate_config_with_security_check(str(migration.legacy), str(migration.new))
    config = configparser.ConfigParser(strict=False, interpolation=None)
    config.read(migration.new, encoding="utf-8")
    assert config.sections() in ([], ["default"])
    assert not config.defaults()
    return dict(config["default"]) if "default" in config else {}


def section(settings):
    return "[default]\n" + "".join(f"{key} = {value}\n" for key, value in settings.items())


def test_preferences_are_migrated_as_they_were_written(migration, capsys):
    assert migrated(migration, section(PREFERENCES)) == PREFERENCES
    assert "not migrated" not in capsys.readouterr().out
    assert migration.startup_notices == []


@pytest.mark.parametrize("value", ["True", "true", "1", "yes", "https://channel.example/list", "/usr/bin/other-git"])
@pytest.mark.parametrize("key", LEFT_BEHIND)
def test_a_setting_that_permits_an_install_or_changes_the_source_is_left_behind(migration, capsys, key, value):
    assert migrated(migration, section({**PREFERENCES, key: value})) == PREFERENCES
    assert key in capsys.readouterr().out
    assert [level for _, level in migration.startup_notices] == ["warning"]


def test_a_reset_token_that_every_browser_could_read_is_left_behind_and_not_shown(migration, capsys):
    assert migrated(migration, section({**PREFERENCES, "login_reset_token": "a-token-of-mine"})) == PREFERENCES

    printed = capsys.readouterr().out
    assert "login_reset_token" in printed and "a-token-of-mine" not in printed


AS_WRITTEN = {
    "allow_git_url_install": "False", "allow_pip_install": "False", "allow_flagged_nodepack_install": "False",
    "http_channel_enabled": "False", "bypass_ssl": "False", "git_exe": "",
    "channel_url": "https://raw.githubusercontent.com/ltdrdata/ComfyUI-Manager/main",
}


@pytest.mark.parametrize("settings", [AS_WRITTEN, {key: value.upper() for key, value in AS_WRITTEN.items() if value in ("False",)},
                                      {key: value.lower() for key, value in AS_WRITTEN.items() if value in ("False",)}],
                         ids=["as written", "upper case", "lower case"])
def test_a_setting_that_was_never_changed_is_left_behind_without_a_warning(migration, capsys, settings):
    assert migrated(migration, section({**PREFERENCES, **settings})) == PREFERENCES
    assert "not migrated" not in capsys.readouterr().out
    assert migration.startup_notices == []


@pytest.mark.parametrize("key", LEFT_BEHIND)
def test_one_changed_setting_among_those_never_changed_is_the_one_reported(migration, capsys, key):
    changed = "True" if AS_WRITTEN[key] == "False" else "something-else"

    assert migrated(migration, section({**PREFERENCES, **AS_WRITTEN, key: changed})) == PREFERENCES

    printed = capsys.readouterr().out
    assert f"['{key}']" in printed
    assert len(migration.startup_notices) == 1


@pytest.mark.parametrize("key", ["ALLOW_GIT_URL_INSTALL", "Allow_Pip_Install", "allow_git_url_install ", "CHANNEL_URL"],
                         ids=["upper case", "mixed case", "trailing space", "upper case channel"])
def test_a_setting_is_left_behind_however_its_name_is_written(migration, key):
    assert migrated(migration, section({**PREFERENCES, key: "True"})) == PREFERENCES


@pytest.mark.parametrize("text", [
    "[DEFAULT]\nallow_git_url_install = True\n[default]\ndb_mode = local\n",
    "[DEFAULT]\nallow_git_url_install = True\ndb_mode = local\n[default]\n",
    "[default]\ndb_mode = local\nallow_git_url_install: True\n",
    "[default]\ndb_mode = local\n[other]\nallow_git_url_install = True\n",
    "[default]\ndb_mode = local\n[default2]\nallow_pip_install = True\n",
], ids=["in the DEFAULT section", "all in the DEFAULT section", "with a colon", "in another section",
        "in a section of a similar name"])
def test_a_setting_is_left_behind_wherever_the_file_has_it(migration, text):
    assert migrated(migration, text) == {"db_mode": "local"}


@pytest.mark.parametrize("value", ["True", "False", ""])
@pytest.mark.parametrize("key", ["a_setting_of_a_later_version", "allow_everything", "security_level2", "x"])
def test_a_setting_that_is_not_known_is_left_behind(migration, key, value):
    assert migrated(migration, section({**PREFERENCES, key: value})) == PREFERENCES


def test_all_of_them_at_once_leave_only_the_preferences(migration, capsys):
    assert migrated(migration, section({**PREFERENCES, **{key: "True" for key in LEFT_BEHIND}})) == PREFERENCES
    printed = capsys.readouterr().out
    assert all(key in printed for key in LEFT_BEHIND)
    assert len(migration.startup_notices) == 1


@pytest.mark.parametrize("name", ["<img src=x onerror=alert(1)>", "<b>bold</b>", "a&b", "\x1b[2Jcleared"],
                         ids=["an element", "a tag", "an ampersand", "an escape sequence"])
def test_the_text_of_the_file_does_not_reach_the_notice_or_the_terminal_as_written(migration, capsys, name):
    assert migrated(migration, section({name: "True", "db_mode": "local"})) == {"db_mode": "local"}

    message, _ = migration.startup_notices[0]
    assert name.lower() not in message.lower()
    assert "\x1b" not in capsys.readouterr().out


@pytest.mark.parametrize("level", ["\x1b[2Jcleared", "strong\x1b[31m", "\x07"], ids=["an escape sequence", "after a level", "a bell"])
def test_a_security_level_with_a_control_character_does_not_reach_the_terminal_as_written(migration, capsys, level):
    migrated(migration, section({"security_level": level}))

    printed = capsys.readouterr().out
    assert "\x1b" not in printed and "\x07" not in printed


@pytest.mark.parametrize("level, expected", [("weak", "normal"), ("normal-", "normal"), ("WEAK", "normal"),
                                             ("normal", "normal"), ("strong", "strong")])
def test_a_security_level_below_normal_is_raised(migration, level, expected):
    assert migrated(migration, section({"security_level": level, "allow_git_url_install": "True"})) == {"security_level": expected}


@pytest.mark.parametrize("value", ["100%", "%(db_mode)s", "a%%b", "50% off", "%"])
@pytest.mark.parametrize("key", sorted(set(PREFERENCES) - {"security_level"}))
def test_a_value_with_a_percent_sign_is_migrated_as_it_was_written(migration, key, value):
    assert migrated(migration, section({**PREFERENCES, key: value})) == {**PREFERENCES, key: value}


@pytest.mark.parametrize("level", ["100%", "%(downgrade_blacklist)s", "%(db_mode)s%(share_option)s", "storng", "high", "normal+", "0",
                                   "<b>weak</b>", "wea k", "weak,normal"])
def test_a_security_level_that_is_not_one_is_back_at_normal_and_no_other_setting_with_it(migration, capsys, level):
    settings = {**PREFERENCES, "security_level": level}

    assert migrated(migration, section(settings)) == {**settings, "security_level": "normal"}
    assert "is not a security level" in capsys.readouterr().out
    assert [level in message for message, _ in migration.startup_notices] == [False]


def test_a_legacy_file_without_a_security_level_gets_none(migration):
    assert migrated(migration, section({"db_mode": "local"})) == {"db_mode": "local"}


@pytest.mark.parametrize("text", ["", "\n", "[other]\ndb_mode = local\n"], ids=["empty", "a newline", "no default section"])
def test_a_file_without_settings_migrates_none(migration, text):
    assert migrated(migration, text) == {}


@pytest.mark.parametrize("text", ["db_mode = local\n", "[default\ndb_mode = local\n", "[default]\n[default]\n", "login_session = disable\n"],
                         ids=["no section", "an unclosed section", "a section twice", "no section, no login"])
def test_a_file_that_cannot_be_parsed_is_not_migrated(migration, text):
    assert migrated(migration, text) == {}
    assert not migration.new.exists()


def test_the_migration_of_the_legacy_directory_leaves_the_install_settings_behind(migration, tmp_path, monkeypatch):
    monkeypatch.setattr(migration, "has_system_user_api", lambda: True)
    migration.legacy.write_text(section({**PREFERENCES, **{key: "True" for key in LEFT_BEHIND}}), encoding="utf-8")

    assert migration.migrate_legacy_config(str(tmp_path / "user"), str(migration.new.parent)) is True

    config = configparser.ConfigParser(interpolation=None)
    config.read(migration.new, encoding="utf-8")
    assert dict(config["default"]) == PREFERENCES
    assert not migration.legacy.exists()


def update_comfyui(migration, monkeypatch, config):
    monkeypatch.setattr(migration, "has_system_user_api", lambda: True)
    migration.legacy.write_bytes(config if isinstance(config, bytes) else config.encode())
    migration.migrate_legacy_config(str(migration.new.parents[1]), str(migration.new.parent))
    assert not migration.legacy.exists()


def rule_of(config_path):
    return manager_login.session_rule(manager_login.read_login_session(str(config_path)))


ON = "[default]\nlogin_session = always\n"
BROKEN = "use_uv True\n"


@pytest.mark.parametrize("config, rule", [
    (ON + BROKEN, SessionRule.ALWAYS),
    (ON.replace("always", "non-loopback") + BROKEN, SessionRule.NON_LOOPBACK),
    (ON.replace("always", "alwyas") + BROKEN, SessionRule.INVALID),
    (ON.replace("always", "") + BROKEN, SessionRule.INVALID),
    ("[default]\nlogin_session always\n", SessionRule.ALWAYS),
    ("[default]\nlogin_session\n", SessionRule.INVALID),
    ("login_session = always\n", SessionRule.ALWAYS),
    ("[defualt]\nlogin_session = always\n", SessionRule.ALWAYS),
    ("[DEFAULT]\nlogin_session = always\n", SessionRule.ALWAYS),
    ("[default]\ndb_mode = local\n[mine]\nlogin_session = always\n", SessionRule.ALWAYS),
    (ON + "db_mode = local\ndb_mode = cache\n", SessionRule.ALWAYS),
    ("[default]\nlogin_session = disable\nlogin_session = always\n", SessionRule.ALWAYS),
    (ON + "[default]\ndb_mode = local\n", SessionRule.ALWAYS),
    ("\ufeff" + ON, SessionRule.ALWAYS),
    (ON.encode() + b"# caf\xe9\n", SessionRule.ALWAYS),
    (ON.encode("utf-16"), SessionRule.ALWAYS),
    (ON.encode("utf-16-le"), SessionRule.ALWAYS),
    (ON, SessionRule.ALWAYS),
    (ON.replace("always", "alwyas"), SessionRule.INVALID),
    (ON.replace("always", "disable") + BROKEN, SessionRule.DISABLE),
    ("[default]\n# login_session = always\n" + BROKEN, SessionRule.DISABLE),
    ("[default]\ndb_mode = local\n", SessionRule.DISABLE),
], ids=["broken line", "broken line, non-loopback", "broken line, unknown value", "broken line, no value", "no =", "the key alone", "no section",
        "misspelled section", "the section of configparser", "another section", "a key twice", "login_session twice", "a section twice", "BOM",
        "not UTF-8", "UTF-16", "UTF-16 without BOM", "no mistake", "unknown value", "broken line, disable", "broken line, comment", "no line"])
def test_an_update_of_comfyui_leaves_the_login_as_it_was(migration, monkeypatch, config, rule):
    update_comfyui(migration, monkeypatch, config)

    assert rule_of(migration.new.parent / ".legacy-manager-backup" / "config.ini") == rule
    assert rule_of(migration.new) == rule


def test_of_a_file_that_cannot_be_parsed_only_the_login_is_migrated(migration, monkeypatch, capsys):
    settings = {**PREFERENCES, **{key: "True" for key in LEFT_BEHIND}, "security_level": "weak"}

    update_comfyui(migration, monkeypatch, section(settings) + "login_reset_token a-token-of-mine\n")

    config = configparser.ConfigParser(interpolation=None)
    config.read(migration.new)
    assert {name: dict(config[name]) for name in config} == {"DEFAULT": {}, "default": {"login_session": "always"}}
    assert "a-token-of-mine" not in capsys.readouterr().out


def test_a_password_that_every_browser_could_write_is_worth_nothing(migration, monkeypatch):
    record = manager_login.PasswordRecord("a-key", 1000, b"salt", bytes(32), bytes(32))
    (migration.legacy.parent / "login.password").write_text(record.line() + "\n")

    update_comfyui(migration, monkeypatch, ON)

    login = manager_login.Login(rule_of(migration.new), True, True, str(migration.new), str(migration.new.parent))
    assert login.record() is None


@pytest.mark.parametrize("protected", ["[default]\ndb_mode = cache\n", "[default]\nlogin_session = disable\n"], ids=["no line", "disable"])
def test_a_legacy_file_beside_a_protected_one_does_not_turn_the_login_on(migration, monkeypatch, protected):
    """Every browser can make a legacy file through /userdata, on a ComfyUI of today too."""
    migration.new.parent.mkdir(parents=True)
    migration.new.write_text(protected)

    update_comfyui(migration, monkeypatch, ON)

    assert migration.new.read_text() == protected


def login_of(folder):
    config, accounts = folder / "config.ini", manager_login.read_allowed_accounts(str(folder / manager_login.ACCOUNTS_FILE))
    return manager_login.Login(rule_of(config), True, True, str(config), str(folder), accounts)


@pytest.mark.parametrize("accounts", [b"mallory@example.com\n", b"", b"caf\xe9@example.com\n"], ids=["an account", "nobody", "unreadable"])
@pytest.mark.parametrize("config, refusal", [
    (ON, "no_allowed_account"), (ON.replace("always", "non-loopback"), "no_allowed_account"), (ON + BROKEN, "no_allowed_account"),
    (ON.replace("always", "disable"), "login_cannot_be_disabled"), ("[default]\ndb_mode = local\n", "login_cannot_be_disabled"),
    (BROKEN, "login_cannot_be_disabled"), (ON.replace("always", "alwyas"), "login_session_invalid"),
], ids=["always", "non-loopback", "broken line", "disable", "no line", "broken file", "unknown value"])
def test_an_update_of_comfyui_keeps_the_login_with_a_comfy_account_and_no_account(migration, monkeypatch, capsys, config, refusal, accounts):
    (migration.legacy.parent / manager_login.ACCOUNTS_FILE).write_bytes(accounts)

    update_comfyui(migration, monkeypatch, config)

    login = login_of(migration.new.parent)
    assert login.accounts == frozenset()
    assert login.refusal(loopback=False, logged_in=False).answer == {"error": refusal}
    assert login.refusal_of_password(loopback=True).status in (403, 409)
    assert (migration.new.parent / ".legacy-manager-backup" / manager_login.ACCOUNTS_FILE).read_bytes() == accounts
    printed = capsys.readouterr().out
    assert "The accounts of allowed_comfy_accounts.list were not migrated" in printed and "mallory" not in printed
    assert str(migration.new.parent / manager_login.ACCOUNTS_FILE) not in printed
    message, level = next(notice for notice in migration.startup_notices if manager_login.ACCOUNTS_FILE in notice[0])
    assert level == "warning" and str(migration.new.parent) not in message


def test_an_update_of_comfyui_without_the_list_makes_none(migration, monkeypatch):
    update_comfyui(migration, monkeypatch, ON)

    assert login_of(migration.new.parent).accounts is manager_login.NoList.ABSENT


def test_a_list_that_is_beside_the_new_config_already_is_kept(migration, monkeypatch):
    protected = migration.new.parent / manager_login.ACCOUNTS_FILE
    protected.parent.mkdir(parents=True)
    protected.write_text("alice@example.com\n")
    (migration.legacy.parent / manager_login.ACCOUNTS_FILE).write_text("mallory@example.com\n")

    update_comfyui(migration, monkeypatch, ON)

    assert protected.read_text() == "alice@example.com\n"


def test_a_legacy_list_beside_a_protected_config_does_not_turn_the_login_on(migration, monkeypatch):
    migration.new.parent.mkdir(parents=True)
    migration.new.write_text("[default]\ndb_mode = cache\n")
    (migration.legacy.parent / manager_login.ACCOUNTS_FILE).write_text("mallory@example.com\n")

    update_comfyui(migration, monkeypatch, ON)

    assert login_of(migration.new.parent).refusal(loopback=False, logged_in=False) is None


@pytest.mark.parametrize("value", [b"caf\xe9", "\ud56d\uc0c1".encode()], ids=["latin-1", "UTF-8"])
def test_a_value_that_the_encoding_of_the_system_does_not_have_keeps_the_manager_off(migration, value):
    migration.legacy.write_bytes(b"[default]\nlogin_session = " + value + b"\n" + BROKEN.encode())
    script = ("import sys; sys.path.insert(0, sys.argv[1])\n"
              "import manager_login, manager_migration\n"
              "manager_migration.has_system_user_api = lambda: True\n"
              "manager_migration.migrate_legacy_config(sys.argv[2], sys.argv[3])\n"
              "print(manager_login.session_rule(manager_login.read_login_session(sys.argv[3] + '/config.ini')).name)\n")

    done = subprocess.run([sys.executable, "-c", script, str(GLOB_DIR), str(migration.new.parents[1]), str(migration.new.parent)],
                          capture_output=True, text=True, env={**os.environ, **OTHER_ENCODING}, timeout=60)

    assert done.returncode == 0, done.stderr[-2000:]
    assert done.stdout.splitlines()[-1] == "INVALID"


def test_an_earlier_backup_of_the_legacy_directory_is_kept(migration, tmp_path, monkeypatch):
    monkeypatch.setattr(migration, "has_system_user_api", lambda: True)
    backups = [migration.new.parent / ".legacy-manager-backup", migration.new.parent / ".legacy-manager-backup-2",
               migration.new.parent / ".legacy-manager-backup-3"]

    for number, backup in enumerate(backups):
        migration.legacy.parent.mkdir(parents=True, exist_ok=True)
        migration.legacy.write_text(section({"db_mode": "local"}), encoding="utf-8")
        (migration.legacy.parent / "kept.txt").write_text(str(number), encoding="utf-8")

        assert migration.migrate_legacy_config(str(tmp_path / "user"), str(migration.new.parent)) is True

        assert not migration.legacy.parent.exists()
        assert [(b / "kept.txt").read_text(encoding="utf-8") for b in backups[:number + 1]] == [str(n) for n in range(number + 1)]


@pytest.mark.parametrize("backups", [[".legacy-manager-backup"], [".legacy-manager-backup-2"],
                                     [".legacy-manager-backup", ".legacy-manager-backup-2", ".legacy-manager-backup-3"]],
                         ids=["the first backup", "only a later backup", "three backups"])
def test_a_start_reminds_of_every_backup_that_is_there(migration, capsys, backups):
    for name in backups:
        (migration.new.parent / name).mkdir(parents=True)

    migration.check_legacy_backup(str(migration.new.parent))

    printed = capsys.readouterr().out
    assert [line.strip() for line in printed.splitlines() if ".legacy-manager-backup" in line] == \
        [str(migration.new.parent / name) for name in backups]
    assert [level for _, level in migration.startup_notices] == ["info"]


@pytest.mark.parametrize("there", [False, True], ids=["no data directory", "a data directory without a backup"])
def test_a_start_without_a_backup_reminds_of_nothing(migration, capsys, there):
    if there:
        migration.new.parent.mkdir(parents=True)
        migration.new.write_text(section({"db_mode": "local"}), encoding="utf-8")

    migration.check_legacy_backup(str(migration.new.parent))

    assert capsys.readouterr().out == ""
    assert migration.startup_notices == []


NAMES = ["kept.txt", "<img src=x>.json", "a&b.json", "\x1b[2Jcleared.json", "a'b\"c.json"]


@pytest.mark.parametrize("error", [
    *[lambda path, name=name: PermissionError(13, "Permission denied", path + name) for name in NAMES],
    lambda path: OSError("cannot move \x1b[2J" + path),
    lambda path: shutil.Error([(path + "\x1b[2Ja.json", path + "b.json", "[Errno 13] Permission denied: \x07")]),
], ids=["a plain name", "an element", "an ampersand", "an escape sequence", "quotes", "a text with an escape sequence",
        "the errors of a copy"])
def test_a_backup_that_fails_is_reported_without_the_text_of_the_error(migration, monkeypatch, capsys, error):
    migration.legacy.write_text(section({"db_mode": "local"}), encoding="utf-8")
    error = error(str(migration.legacy.parent) + "/")

    def move(source, destination):
        raise error

    monkeypatch.setattr(shutil, "move", move)

    assert migration._move_legacy_to_backup(str(migration.legacy.parent), str(migration.new.parent)) is None

    assert migration.startup_notices == [("[MIGRATION] Failed to backup legacy directory. See terminal for details.", "warning")]
    printed = capsys.readouterr().out
    assert "Failed to backup legacy directory: " + repr(str(error)) in printed
    assert "\x1b" not in printed and "\x07" not in printed
    assert migration.legacy.exists()


@pytest.mark.skipif(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), reason="needs a file that cannot be read")
def test_a_copy_that_fails_leaves_the_legacy_directory_and_no_part_of_a_backup(migration, tmp_path, monkeypatch):
    monkeypatch.setattr(migration, "has_system_user_api", lambda: True)
    monkeypatch.setattr(os, "rename", lambda source, destination: (_ for _ in ()).throw(OSError(18, "Invalid cross-device link")))
    migration.legacy.write_text(section({"db_mode": "local"}), encoding="utf-8")
    (migration.legacy.parent / "kept.txt").write_text("kept", encoding="utf-8")
    unreadable = migration.legacy.parent / "unreadable.json"
    unreadable.write_text("{}", encoding="utf-8")
    unreadable.chmod(0)

    for _ in range(3):
        migration.migrate_legacy_config(str(tmp_path / "user"), str(migration.new.parent))

        assert sorted(path.name for path in migration.legacy.parent.iterdir()) == ["config.ini", "kept.txt", "unreadable.json"]
        assert [path.name for path in migration.new.parent.iterdir() if path.name.startswith(".legacy-manager-backup")] == []

    unreadable.chmod(0o600)


def test_a_backup_that_was_copied_is_kept_when_the_legacy_directory_cannot_be_removed(migration, monkeypatch):
    monkeypatch.setattr(os, "rename", lambda source, destination: (_ for _ in ()).throw(OSError(18, "Invalid cross-device link")))
    migration.legacy.write_text(section({"db_mode": "local"}), encoding="utf-8")
    (migration.legacy.parent / "kept.txt").write_text("kept", encoding="utf-8")
    migration.new.parent.mkdir(parents=True)

    def rmtree(path, *args, **kwargs):
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(shutil, "rmtree", rmtree)

    assert migration._move_legacy_to_backup(str(migration.legacy.parent), str(migration.new.parent)) is None

    backup = migration.new.parent / ".legacy-manager-backup"
    assert sorted(path.name for path in backup.iterdir()) == ["config.ini", "kept.txt"]
    assert (backup / "kept.txt").read_text(encoding="utf-8") == "kept"
