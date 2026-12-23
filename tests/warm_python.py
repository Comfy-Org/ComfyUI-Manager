"""Run a script as `python -c` does, in a fork of a Python that has the libraries of the Manager imported.

A test that runs a scenario in a Python of its own pays for the start of the interpreter and for the import of
what the Manager imports, about 0.3 seconds, before its first line. `run` gives the script a fork of one warm
Python instead: the libraries are there, and the modules of this repository are not, so the script still
imports the Manager anew, in a process that nothing else has touched.

The script gets a Python that was started as before where that is not possible: where the system cannot fork,
until the warm Python is ready, which it begins to get with the second script of a test run, and for an
environment that differs in what the interpreter or a library reads when it starts.
"""
import atexit
import os
import pickle
import select
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import types
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
READ_AT_THE_START = ("PATH", "HOME", "LANG", "LANGUAGE")
READ_AT_THE_START_PREFIXES = ("PYTHON", "LC_", "GIT_PYTHON", "COVERAGE")
LIBRARIES_OF = f"""
import os, sys, tempfile, types
folder_paths = types.ModuleType("folder_paths")
folder_paths.get_user_directory = tempfile.gettempdir
folder_paths.get_system_user_directory = lambda *args, **kwargs: os.path.join(tempfile.gettempdir(), "sysuser")
sys.modules["folder_paths"] = folder_paths
sys.path.insert(0, {str(REPO_ROOT / "glob")!r})
import manager_core
"""


def run(script, *argv, cwd=None, env=None, timeout=None):
    """What `subprocess.run([sys.executable, "-c", script, *argv], capture_output=True, text=True, ...)` gives."""
    env = dict(os.environ) if env is None else {os.fspath(name): os.fspath(value) for name, value in env.items()}
    cwd = os.getcwd() if cwd is None else os.fspath(cwd)
    argv = [os.fspath(arg) for arg in argv]
    args = [sys.executable, "-c", script, *argv]
    with _ASKING:
        warm = _warm_python(env)
        if warm is None:
            return subprocess.run(args, capture_output=True, text=True, cwd=cwd, env=env, timeout=timeout)
        with tempfile.TemporaryDirectory() as written:
            out, err = os.path.join(written, "out"), os.path.join(written, "err")
            _send(warm.stdin, {"script": script, "argv": argv, "cwd": cwd, "env": env, "out": out, "err": err, "timeout": timeout})
            code = _receive(warm.stdout)
            stdout, stderr = (Path(path).read_text() if os.path.exists(path) else "" for path in (out, err))
    if code == "timeout":
        raise subprocess.TimeoutExpired(args, timeout, stdout, stderr)
    return subprocess.CompletedProcess(args, code, stdout, stderr)


_ASKING = threading.Lock()
_STATE = {"scripts": 0, "process": None, "ready": False, "read_at_the_start": None}


def _read_at_the_start(env):
    return {name: value for name, value in env.items() if name in READ_AT_THE_START or name.startswith(READ_AT_THE_START_PREFIXES)}


def _warm_python(env):
    """The warm Python when it is there for this environment, and None when the script needs a Python of its own."""
    _STATE["scripts"] += 1
    if not hasattr(os, "fork") or os.environ.get("MANAGER_TESTS_COLD_PYTHON") or _STATE["scripts"] < 2:
        return None
    process = _STATE["process"]
    if process is None:
        _STATE["read_at_the_start"] = _read_at_the_start(os.environ)
        process = _STATE["process"] = subprocess.Popen(
            [sys.executable, "-c", f"__file__ = {__file__!r}\nexec(compile(open(__file__).read(), __file__, 'exec'))"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=str(REPO_ROOT))
        atexit.register(process.stdin.close)
    if not _STATE["ready"]:
        if process.poll() is not None or not select.select([process.stdout], [], [], 0)[0]:
            return None
        if process.stdout.read(1) != b"+":
            return None
        _STATE["ready"] = True
    if process.poll() is not None or _read_at_the_start(env) != _STATE["read_at_the_start"]:
        return None
    return process


def _send(stream, value):
    data = pickle.dumps(value)
    stream.write(struct.pack(">I", len(data)) + data)
    stream.flush()


def _receive(stream):
    size = stream.read(4)
    return pickle.loads(stream.read(struct.unpack(">I", size)[0])) if len(size) == 4 else None


def _libraries():
    """The modules that LIBRARIES_OF loads from outside this repository, found by a fork that is thrown away."""
    reading, writing = os.pipe()
    with tempfile.TemporaryDirectory() as tmp:
        child = os.fork()
        if child == 0:
            os.close(reading)
            os.environ["TMPDIR"] = tmp
            tempfile.tempdir = None
            devnull = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull, 1)
            os.dup2(devnull, 2)
            names = []
            try:
                exec(compile(LIBRARIES_OF, "<string>", "exec"), {"__name__": "__main__"})
                inside = str(REPO_ROOT) + os.sep
                names = [name for name, module in list(sys.modules.items())
                         if name != "folder_paths" and not (getattr(module, "__file__", None) or "").startswith(inside)]
            finally:
                with os.fdopen(writing, "wb") as answer:
                    pickle.dump(names, answer)
                os._exit(0)
        os.close(writing)
        with os.fdopen(reading, "rb") as answer:
            names = pickle.load(answer)
        os.waitpid(child, 0)
    return names


def _run_in_this_fork(script, argv, cwd, env, out, err):
    os.setsid()
    os.chdir(cwd)
    os.environ.clear()
    os.environ.update(env)
    for descriptor, path, flags in ((0, os.devnull, os.O_RDONLY), (1, out, os.O_WRONLY | os.O_CREAT), (2, err, os.O_WRONLY | os.O_CREAT)):
        opened = os.open(path, flags)
        os.dup2(opened, descriptor)
        os.close(opened)
    sys.stdin = sys.__stdin__ = open(0, closefd=False)
    sys.stdout = sys.__stdout__ = open(1, "w", closefd=False)
    sys.stderr = sys.__stderr__ = open(2, "w", closefd=False, errors="backslashreplace", buffering=1)
    sys.argv = ["-c", *argv]
    tempfile.tempdir = None
    main = sys.modules["__main__"] = types.ModuleType("__main__")
    main.__builtins__ = __builtins__
    code = 0
    try:
        exec(compile(script, "<string>", "exec"), main.__dict__)
    except SystemExit as exit:
        if isinstance(exit.code, int):
            code = exit.code
        elif exit.code is not None:
            print(exit.code, file=sys.stderr)
            code = 1
    except BaseException as error:
        traceback.print_exception(error.with_traceback(error.__traceback__.tb_next))
        code = 1
    try:
        threading._shutdown()
        atexit._run_exitfuncs()
    except BaseException:
        traceback.print_exc()
        code = code or 1
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except (OSError, ValueError):
            code = code or 120
    os._exit(code)


def _serve():
    asked, answered = sys.stdin.buffer, os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    for name in _libraries():
        try:
            __import__(name)
        except Exception:
            pass
    if threading.active_count() > 1:
        return
    answered.write(b"+")
    answered.flush()
    while (request := _receive(asked)) is not None:
        timeout = request.pop("timeout")
        child = os.fork()
        if child == 0:
            asked.close()
            answered.close()
            _run_in_this_fork(**request)
        deadline = time.monotonic() + timeout if timeout else None
        code = None
        while code is None:
            ended, status = os.waitpid(child, os.WNOHANG)
            if ended:
                code = os.waitstatus_to_exitcode(status)
            elif deadline and time.monotonic() > deadline:
                os.killpg(child, 9)
                os.waitpid(child, 0)
                code = "timeout"
            else:
                time.sleep(0.0005)
        _send(answered, code)


if __name__ == "__main__":
    _serve()
