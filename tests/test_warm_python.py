import os
import subprocess
import sys
import time

import pytest

import warm_python


@pytest.fixture(scope="module")
def warm():
    if not hasattr(os, "fork") or os.environ.get("MANAGER_TESTS_COLD_PYTHON"):
        pytest.skip("no warm Python here")
    waited_until = time.monotonic() + 60
    while warm_python._warm_python(dict(os.environ)) is None:
        assert time.monotonic() < waited_until, "the warm Python did not get ready"
        time.sleep(0.05)
    return warm_python._STATE["process"]


def as_python_itself(script, *argv, **how):
    return subprocess.run([sys.executable, "-c", script, *argv], capture_output=True, text=True, **how)


def result(done):
    return done.returncode, done.stdout, done.stderr


SCRIPTS = {
    "both streams": "import sys\nprint('out')\nprint('err', file=sys.stderr)",
    "an exit code": "import sys\nprint('before')\nsys.exit(3)",
    "an exit code over 255": "import sys\nsys.exit(259)",
    "an exit with a message": "import sys\nsys.exit('gone wrong')",
    "an exception": "def scenario():\n    raise ValueError('gone wrong')\nscenario()",
    "a line that is no Python": "print('before')\nthis is no Python",
    "an exit without the end of Python": "import os\nprint('lost', end='')\nos._exit(7)",
    "what runs at the exit": "import atexit\natexit.register(print, 'at the exit')\nprint('before')",
    "a thread that is still working": "import threading, time\nthreading.Thread(target=lambda: (time.sleep(0.2), print('thread done'))).start()\nprint('main done')",
    "a signal": "import os, signal\nos.kill(os.getpid(), signal.SIGKILL)",
    "its arguments": "import sys\nprint(sys.argv)",
    "its own name and path": "import sys\nprint(__name__, '__file__' in globals(), repr(sys.path[0]), sys.modules['__main__'].__dict__ is globals())",
    "nothing of the Manager imported": "import sys\nprint(sorted(name for name in ('manager_core', 'manager_util', 'folder_paths', 'cm_global') if name in sys.modules))",
    "its input": "import sys\nprint(repr(sys.stdin.read()))",
}


@pytest.mark.parametrize("script", SCRIPTS.values(), ids=SCRIPTS.keys())
def test_a_script_gets_from_the_warm_python_what_python_itself_gives_it(warm, script):
    arguments = ("one", "two words", "삼")

    assert result(warm_python.run(script, *arguments)) == result(as_python_itself(script, *arguments, stdin=subprocess.DEVNULL))


def test_a_script_runs_in_the_folder_and_the_environment_it_is_given(warm, tmp_path):
    not_given = next(name for name in ("USER", "LOGNAME", "SHELL", "PWD", "TERM") if name in os.environ)
    script = f"import os, tempfile\nprint(os.getcwd(), os.environ.get('GIVEN'), {not_given!r} in os.environ, tempfile.gettempdir(), sep='|')"
    env = {**os.environ, "GIVEN": "a value", "TMPDIR": str(tmp_path)}
    del env[not_given]

    done = warm_python.run(script, cwd=tmp_path, env=env)

    assert result(done) == result(as_python_itself(script, cwd=tmp_path, env=env))
    assert done.stdout.strip() == f"{tmp_path}|a value|False|{tmp_path}"


def test_a_script_runs_in_a_fork_of_the_warm_python_with_the_libraries_and_without_the_manager(warm):
    done = warm_python.run("import os, sys\nprint(os.getppid(), 'git' in sys.modules, 'manager_core' in sys.modules)")

    assert done.stdout.split() == [str(warm.pid), "True", "False"]


def test_what_a_script_changes_does_not_reach_the_next_one(warm):
    warm_python.run("import os, sys, json\nsys.modules['left'] = json\nos.environ['LEFT'] = '1'\njson.left = True\nos.chdir('/')")

    done = warm_python.run("import os, sys, json\nprint('left' in sys.modules, 'LEFT' in os.environ, hasattr(json, 'left'), os.getcwd())")

    assert done.stdout.split() == ["False", "False", "False", os.getcwd()]


def test_a_script_that_runs_too_long_is_stopped_with_what_it_wrote(warm):
    script = "import sys, time\nprint('started', flush=True)\ntime.sleep(60)"
    began = time.monotonic()

    with pytest.raises(subprocess.TimeoutExpired) as stopped:
        warm_python.run(script, timeout=0.5)

    assert time.monotonic() - began < 10
    assert stopped.value.stdout == "started\n"
    assert warm_python.run("print('next')").stdout == "next\n"


def test_a_warm_python_that_has_ended_leaves_the_script_to_a_python_of_its_own(monkeypatch):
    ended = subprocess.Popen([sys.executable, "-c", "pass"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    ended.wait()
    monkeypatch.setattr(warm_python, "_STATE", {"scripts": 5, "process": ended, "ready": True, "read_at_the_start": warm_python._read_at_the_start(os.environ)})

    done = warm_python.run("import os\nprint(os.getppid())")

    assert done.stdout.strip() == str(os.getpid())


@pytest.mark.parametrize("name, value", [("PYTHONIOENCODING", "latin-1"), ("PATH", "/nowhere"), ("LC_ALL", "C"), ("GIT_PYTHON_REFRESH", "quiet")])
def test_an_environment_that_python_or_a_library_reads_at_its_start_gets_a_python_of_its_own(warm, name, value):
    script = "import os, sys\nprint(os.getppid(), sys.stdout.encoding)"
    env = {**os.environ, name: value}

    done = warm_python.run(script, env=env)

    assert done.stdout.split()[0] == str(os.getpid())
    assert done.stdout.split()[1] == as_python_itself(script, env=env).stdout.split()[1]


def test_the_first_script_of_a_run_gets_a_python_of_its_own(monkeypatch):
    monkeypatch.setattr(warm_python, "_STATE", {"scripts": 0, "process": None, "ready": False, "read_at_the_start": None})

    done = warm_python.run("import os\nprint(os.getppid())")

    assert done.stdout.strip() == str(os.getpid())
    assert warm_python._STATE["process"] is None
