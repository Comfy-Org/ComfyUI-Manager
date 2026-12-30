import subprocess

import pytest

from _install_flags_testutil import import_reader

REFUSED = b"fatal: detected dubious ownership in repository at '/some/repo'"
NO_USERNAME = b"fatal: could not read Username for 'https://github.com': terminal prompts disabled"


@pytest.fixture(params=['glob', 'legacy'])
def core(request, monkeypatch, tmp_path):
    core = import_reader(request.param)
    monkeypatch.setattr(core, 'get_default_custom_nodes_path', lambda: str(tmp_path))
    return core


def helper_answers(module, monkeypatch, answers):
    answers = list(answers)
    commands, printed = [], []

    class Popen:
        def __init__(self, command, stdout=None, stderr=None, **kwargs):
            commands.append(list(command))
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            self.answer = tuple(data if stream == subprocess.PIPE else None for data, stream in zip(answer, (stdout, stderr)))

        def communicate(self):
            return self.answer

        def wait(self):
            return 0

    monkeypatch.setattr(module.subprocess, 'Popen', Popen)
    monkeypatch.setattr(module, 'print', lambda *objects, **kwargs: printed.append(' '.join(str(o) for o in objects)))
    return commands, printed


def check(module, **flags):
    return getattr(module, '__win_check_git_update')('/some/repo', **flags)


def test_refusal_on_stderr_adds_the_safe_directory_and_tries_again(core, monkeypatch):
    commands, _ = helper_answers(core, monkeypatch, [(b'', REFUSED), (b'', b''), (b'CUSTOM NODE CHECK: True', b'')])

    assert check(core) == (True, True)
    assert commands[1] == ['git', 'config', '--global', '--add', 'safe.directory', '/some/repo']
    assert commands[2] == commands[0]


def test_fetch_error_shows_what_was_written_to_stderr(core, monkeypatch):
    _, printed = helper_answers(core, monkeypatch, [(b'', NO_USERNAME)])

    assert check(core) == (False, True)
    assert any('could not read Username' in line for line in printed), printed


def test_fetch_error_shows_stdout_as_before(core, monkeypatch):
    _, printed = helper_answers(core, monkeypatch, [(b'CUSTOM NODE CHECK: Error', b'')])

    assert check(core) == (False, True)
    assert any('CUSTOM NODE CHECK: Error' in line for line in printed), printed


def test_answer_is_read_with_warnings_on_stderr(core, monkeypatch):
    _, printed = helper_answers(core, monkeypatch, [(b'CUSTOM NODE CHECK: True', b'UserWarning: something else')])

    assert check(core) == (True, True)
    assert printed == []


def test_second_try_that_fails_shows_its_stderr(core, monkeypatch):
    _, printed = helper_answers(core, monkeypatch, [(b'', REFUSED), (b'', b''), (b'', NO_USERNAME)])

    assert check(core) == (False, True)
    assert any('could not read Username' in line for line in printed), printed


def test_output_that_is_not_utf8_is_read(core, monkeypatch):
    commands, printed = helper_answers(core, monkeypatch, [(b"fatal: detected dubious ownership in repository at 'C:/v\xe9rify'", b'\xff'),
                                                  (b'', b''), (b'CUSTOM NODE CHECK: False \xe9', b'\xff')])

    assert check(core) == (False, True)
    assert len(commands) == 3
    assert not any('failed to fixing' in line for line in printed), printed


def test_second_try_that_cannot_start_keeps_the_first_report(core, monkeypatch):
    _, printed = helper_answers(core, monkeypatch, [(REFUSED, b''), (b'', b''), OSError('no such program')])

    assert check(core) == (False, True)
    assert any('failed to fixing' in line for line in printed), printed
    assert any('detected dubious' in line for line in printed), printed


def test_pull_answer_is_read_with_warnings_on_stderr(monkeypatch, tmp_path):
    glob_core = import_reader('glob')
    monkeypatch.setattr(glob_core, 'get_default_custom_nodes_path', lambda: str(tmp_path))
    helper_answers(glob_core, monkeypatch, [(b'CUSTOM NODE PULL: None', b'UserWarning: something else')])

    assert check(glob_core, do_update=True) == (False, True)
