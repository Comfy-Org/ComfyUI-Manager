"""The Windows git fetch check must not discard the child's stderr.

``__win_check_git_update`` runs git_helper.py as a subprocess with both
streams piped. git writes its failures (dubious ownership, credential
prompts, transport errors) to stderr, so discarding it means the
"Fetch error" report shows only whatever landed on stdout, and the
'dubious repository' auto-fix branch never fires for a stderr report.
"""

from test_install_flags_config import _run_child

PRELUDE = '''
import subprocess
core = manager_core

printed = []
core.print = lambda *objects, **kwargs: printed.append(" ".join(str(o) for o in objects))

commands = []
answers = []

class FakePopen:
    def __init__(self, command, **kwargs):
        commands.append(list(command))
        self.answer = answers.pop(0)
        if isinstance(self.answer, Exception):
            raise self.answer
    def communicate(self):
        return self.answer
    def wait(self):
        return 0

subprocess.Popen = FakePopen

def check(queued):
    global answers
    answers = list(queued)
    del commands[:]
    del printed[:]
    return getattr(core, "__win_check_git_update")("/some/repo")
'''


def run(body):
    return _run_child(PRELUDE + body)


def test_dubious_ownership_on_stderr_triggers_the_safe_directory_fix():
    data = run('''
result = check([
    (b"", b"fatal: detected dubious ownership in repository at '/some/repo'"),
    (b"", b""),
    (b"CUSTOM NODE CHECK: True", b""),
])
print(json.dumps({"result": result, "commands": commands}))
''')
    assert data["result"] == [True, True]
    assert any("safe.directory" in command for command in data["commands"]), data


def test_fetch_failure_reports_stderr_not_just_stdout():
    data = run('''
result = check([
    (b"", b"fatal: could not read Username for 'https://github.com': terminal prompts disabled"),
])
print(json.dumps({"result": result, "printed": printed}))
''')
    assert data["result"] == [False, True]
    assert any("could not read Username" in line for line in data["printed"]), data


def test_stdout_only_failure_still_reports_stdout():
    data = run('''
result = check([
    (b"CUSTOM NODE CHECK: Error", b""),
])
print(json.dumps({"result": result, "printed": printed}))
''')
    assert data["result"] == [False, True]
    assert any("CUSTOM NODE CHECK: Error" in line for line in data["printed"]), data


def test_retry_failure_reports_stderr_not_just_stdout():
    data = run("""
result = check([
    (b"", b"fatal: detected dubious ownership in repository at '/some/repo'"),
    (b"", b""),
    (b"", b"fatal: could not read Username for 'https://github.com': terminal prompts disabled"),
])
print(json.dumps({"result": result, "printed": printed}))
""")
    assert data["result"] == [False, True]
    assert any("could not read Username" in line for line in data["printed"]), data


def test_non_utf8_stdout_and_stderr_do_not_raise():
    data = run("""
result = check([
    (b"\\xff CUSTOM NODE CHECK: Error", b"fatal: could not read Username \\xff"),
])
print(json.dumps({"result": result, "printed": printed}))
""")
    assert data["result"] == [False, True]
    assert any("could not read Username" in line for line in data["printed"]), data


def test_retry_that_cannot_start_keeps_the_original_error_text():
    data = run("""
result = check([
    (b"", b"fatal: detected dubious ownership in repository at '/some/repo'"),
    (b"", b""),
    OSError("retry boom"),
])
print(json.dumps({"result": result, "printed": printed}))
""")
    assert data["result"] == [False, True]
    assert any("failed to fixing" in line for line in data["printed"]), data
    assert any("detected dubious" in line for line in data["printed"]), data
