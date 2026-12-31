import logging

import pytest

from _install_flags_testutil import import_context, import_reader

VALUES = {
    "security_level": ["normal", "strong", "normal-", "weak"],
    "network_mode": ["public", "private", "offline", "personal_cloud"],
    "db_mode": ["cache", "channel", "local", "remote"],
    "update_policy": ["stable-comfyui", "nightly-comfyui", "stable", "nightly"],
}
NON_DEFAULT = {key: values[1] for key, values in VALUES.items()}
DEFAULTS = {key: values[0] for key, values in VALUES.items()}


@pytest.fixture(params=["glob", "legacy"])
def read(request, monkeypatch, tmp_path, caplog):
    core = import_reader(request.param)
    path = tmp_path / "config.ini"
    monkeypatch.setattr(import_context(), "manager_config_path", str(path))
    monkeypatch.setattr(core, "cached_config", None)

    def read_text(written, changes=()):
        if written is not None:
            path.write_bytes(written if isinstance(written, bytes) else written.encode("utf-8"))
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            settings = dict(core.get_config())
            for key, value in changes:
                core.get_config()[key] = value
            if changes:
                core.write_config()
        warnings = "\n".join(record.getMessage() for record in caplog.records)
        return settings, warnings, path.read_bytes() if path.exists() else None

    return read_text


def section(settings):
    return "[default]\n" + "".join(f"{key} = {value}\n" for key, value in settings.items())


@pytest.mark.parametrize("value", ["100%", "%(downgrade_blacklist)s", "%", "bogus", "weak,normal", "<b>weak</b>", "nor mal",
                                   "[/x]", "[bold]weak", "cache[/]"])
@pytest.mark.parametrize("key", sorted(VALUES))
def test_a_value_that_a_setting_cannot_have_gives_its_default_and_changes_no_other_setting(read, key, value):
    text = section({**NON_DEFAULT, key: value, "downgrade_blacklist": "kornia"})

    settings, printed, file = read(text)

    assert {name: settings[name] for name in VALUES} == {**NON_DEFAULT, key: DEFAULTS[key]}
    assert settings["downgrade_blacklist"] == "kornia"
    assert f"{key} = {value!r} in config.ini is not valid; '{DEFAULTS[key]}' is used." in printed
    assert file == text.encode("utf-8")


@pytest.mark.parametrize("key", sorted(VALUES))
def test_a_value_that_a_setting_cannot_have_stays_in_config_ini_when_another_setting_is_saved(read, key):
    text = section({**NON_DEFAULT, key: "bogus"})

    _, _, file = read(text, changes=[("share_option", "none")])

    assert f"{key} = bogus\n".encode() in file
    assert b"share_option = none\n" in file


@pytest.mark.parametrize("key, value", [(key, value) for key, values in sorted(VALUES.items()) for value in values])
@pytest.mark.parametrize("written", [str.lower, str.upper], ids=["lower case", "upper case"])
def test_a_value_that_a_setting_can_have_is_read_and_nothing_is_said(read, key, value, written):
    settings, printed, _ = read(section({key: written(value)}))

    assert settings[key] == value
    assert printed == ""


def test_a_config_ini_without_these_settings_has_their_defaults_and_nothing_is_said(read):
    settings, printed, _ = read(section({"file_logging": "True"}))

    assert {name: settings[name] for name in VALUES} == DEFAULTS
    assert printed == ""


@pytest.mark.parametrize("key, value", [
    ("downgrade_blacklist", "100%"), ("downgrade_blacklist", "%(security_level)s"), ("git_exe", "/opt/100%/git"),
    ("channel_url", "https://example.invalid/some%20one/channel"), ("channel_url", "%"), ("git_exe", "/opt/100%%/git"),
], ids=["a percent sign", "the form of a reference", "a path", "a percent-encoded url", "only a percent sign",
        "two percent signs"])
def test_a_percent_sign_is_plain_text_and_the_other_settings_are_read(read, key, value):
    text = section({**NON_DEFAULT, key: value})

    settings, printed, file = read(text)

    assert settings[key] == value
    assert {name: settings[name] for name in VALUES} == NON_DEFAULT
    assert printed == ""
    assert file == text.encode("utf-8")


def test_a_setting_is_written_beside_a_value_with_a_percent_sign_and_one_with_it_is_written(read):
    text = section({"security_level": "strong", "downgrade_blacklist": "100%"})

    _, _, file = read(text, changes=[("db_mode", "local"), ("channel_url", "https://example.invalid/some%20one/channel")])

    for line in (b"security_level = strong\n", b"downgrade_blacklist = 100%\n", b"db_mode = local\n",
                 b"channel_url = https://example.invalid/some%20one/channel\n"):
        assert line in file


@pytest.mark.parametrize("text", ["security_level = strong\n", "\ufeff[default]\nsecurity_level = strong\n",
                                  "[default\nsecurity_level = strong\n", "[other]\nsecurity_level = strong\n", "",
                                  "[default]\nsecurity_level = strong\nnot a setting [/x]\n",
                                  b"[default]\nsecurity_level = strong\ngit_exe = \xff\xfe\n"],
                         ids=["no section", "a byte order mark", "an unclosed section", "no default section", "empty",
                              "a line that is not a setting", "bytes that are not text"])
def test_a_config_ini_that_cannot_be_read_gives_the_defaults_and_says_so(read, text):
    settings, printed, file = read(text)

    assert {name: settings[name] for name in VALUES} == DEFAULTS
    assert "could not be read" in printed and "the default settings are used" in printed
    assert file == (text if isinstance(text, bytes) else text.encode("utf-8"))


def test_without_a_config_ini_the_defaults_are_used_and_nothing_is_said(read):
    settings, printed, file = read(None)

    assert {name: settings[name] for name in VALUES} == DEFAULTS
    assert printed == ""
    assert file is None


@pytest.mark.parametrize("written, depth", [("0", 0), ("1", 1), ("50", 50), ("2147483647", 2147483647)])
def test_a_git_clone_depth_that_is_a_number_of_commits_is_read_and_nothing_is_said(read, written, depth):
    settings, printed, _ = read(section({"git_clone_depth": written}))

    assert settings["git_clone_depth"] == depth
    assert printed == ""


@pytest.mark.parametrize("value", ["-1", "abc", "1.5", "", "1e3", "True", "50%", "2147483648", "999999999999"])
def test_a_git_clone_depth_that_is_no_number_of_commits_gives_the_whole_history_and_changes_no_other_setting(read, value):
    text = section({**NON_DEFAULT, "git_clone_depth": value})

    settings, printed, file = read(text)

    assert settings["git_clone_depth"] == 0
    assert {name: settings[name] for name in VALUES} == NON_DEFAULT
    assert f"git_clone_depth = {value!r} in config.ini is not valid; '0' is used." in printed
    assert file == text.encode("utf-8")


@pytest.mark.parametrize("text", [section({"file_logging": "True"}), "no section\n", None],
                         ids=["a config.ini without the setting", "a config.ini that cannot be read", "no config.ini"])
def test_without_a_git_clone_depth_the_whole_history_is_cloned_and_nothing_is_said_of_it(read, text):
    settings, printed, _ = read(text)

    assert settings["git_clone_depth"] == 0
    assert "is not valid" not in printed


def test_a_git_clone_depth_stays_in_config_ini_when_another_setting_is_saved(read):
    _, _, file = read(section({"git_clone_depth": "1"}), changes=[("share_option", "none")])

    assert b"git_clone_depth = 1\n" in file
    assert b"share_option = none\n" in file


LEGACY = pytest.mark.parametrize("read", ["legacy"], indirect=True)
GLOB = pytest.mark.parametrize("read", ["glob"], indirect=True)


@LEGACY
@pytest.mark.parametrize("value", ["none", "ask"])
@pytest.mark.parametrize("written", [str.lower, str.upper], ids=["lower case", "upper case"])
def test_the_dependency_policy_of_the_legacy_page_is_read_and_nothing_is_said(read, value, written):
    settings, printed, _ = read(section({"dependency_policy": written(value)}))

    assert settings["dependency_policy"] == value
    assert printed == ""


@LEGACY
@pytest.mark.parametrize("text", [section({"file_logging": "True"}), None, "security_level = strong\n"],
                         ids=["a config.ini without it", "no config.ini", "a config.ini that cannot be read"])
def test_without_a_dependency_policy_the_legacy_page_does_not_check(read, text):
    settings, _, _ = read(text)

    assert settings["dependency_policy"] == "none"


@LEGACY
def test_a_dependency_policy_that_is_not_one_gives_none_and_changes_no_other_setting(read):
    text = section({**NON_DEFAULT, "dependency_policy": "bogus"})

    settings, printed, file = read(text)

    assert {name: settings[name] for name in (*VALUES, "dependency_policy")} == {**NON_DEFAULT, "dependency_policy": "none"}
    assert "dependency_policy = 'bogus' in config.ini is not valid; 'none' is used." in printed
    assert file == text.encode("utf-8")


@LEGACY
def test_the_legacy_server_writes_the_dependency_policy_beside_the_other_settings(read):
    _, _, file = read(section({"security_level": "strong"}), changes=[("dependency_policy", "ask")])

    assert b"dependency_policy = ask\n" in file
    assert b"security_level = strong\n" in file


@GLOB
@pytest.mark.parametrize("value", ["ask", "bogus"])
def test_the_glob_server_keeps_the_dependency_policy_of_the_legacy_page_when_it_saves_a_setting_and_says_nothing_of_it(read, value):
    _, printed, file = read(section({"dependency_policy": value, "security_level": "strong"}), changes=[("db_mode", "local")])

    assert f"dependency_policy = {value}\n".encode() in file
    assert b"db_mode = local\n" in file
    assert printed == ""
