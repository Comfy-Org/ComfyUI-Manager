import ast
import io
import locale
import os
import subprocess
import sys
import threading
import types
from pathlib import Path

import pytest

PRESTARTUP = Path(os.environ.get("MANAGER_PRESTARTUP") or (Path(__file__).resolve().parent.parent / "prestartup_script.py"))


def is_step(node):
    if isinstance(node, ast.FunctionDef):
        return node.name in ("run_cm_cli", "cm_cli_output")
    if isinstance(node, ast.Assign):
        return ast.unparse(node) == "script_executed = False"
    return isinstance(node, ast.If) and ast.unparse(node.test) == "not _has_system_user_api" and any(
        name in ast.unparse(node) for name in ("restore_snapshot_path", "reserved_actions_path", "script_list_path"))


def start(monkeypatch, tmp_path, has_system_user_api=True, scheduled=("reserved-actions.json",), exit_code=0, adds_scripts=False,
          listen="127.0.0.1", leaves=None):
    steps = [node for node in ast.parse(PRESTARTUP.read_text(encoding="utf-8")).body if is_step(node)]

    cli_args = types.ModuleType("comfy.cli_args")
    cli_args.args = types.SimpleNamespace(listen=listen)
    monkeypatch.setitem(sys.modules, "comfy", types.ModuleType("comfy"))
    monkeypatch.setitem(sys.modules, "comfy.cli_args", cli_args)
    for name in ("COMFYUI_PATH", "COMFYUI_FOLDERS_BASE_PATH"):
        monkeypatch.delenv(name, raising=False)

    scripts = tmp_path / "startup-scripts"
    scripts.mkdir()
    for name in scheduled:
        (scripts / name).write_text("{}", encoding="utf-8")
    ran = []

    def process_wrap(command, cwd, handler=None, env=None):
        ran.append({"command": command[2], "file": command[3], "options": command[4:], "cwd": cwd, "handler": handler.__name__,
                    "flagged": env["_COMFYUI_MANAGER_CNR_ALLOW_FLAGGED"], "comfyui": env["COMFYUI_PATH"]})
        if exit_code is None:
            raise OSError("cm-cli could not be started")
        if adds_scripts:
            (scripts / "install-scripts.txt").write_text("['foo', '#LAZY-DELETE-NODEPACK', 'foo']\n", encoding="utf-8")
        if leaves is not None and command[3].endswith("reserved-actions.json"):
            os.remove(command[3]) if leaves == "nothing" else Path(command[3]).write_text(leaves, encoding="utf-8")
        return exit_code

    namespace = {
        "os": os, "sys": sys, "locale": locale, "_has_system_user_api": has_system_user_api, "process_wrap": process_wrap,
        "restore_snapshot_path": str(scripts / "restore-snapshot.json"), "reserved_actions_path": str(scripts / "reserved-actions.json"),
        "script_list_path": str(scripts / "install-scripts.txt"), "comfy_path": str(tmp_path), "custom_nodes_base_path": str(tmp_path / "custom_nodes"),
        "cm_cli_path": "cm-cli.py", "default_conf": {}, "execute_startup_script": lambda: ran.append("install-scripts.txt"),
        "manager_util": types.SimpleNamespace(is_loopback_listener=lambda listen: listen == "127.0.0.1"),
        "folder_paths": types.SimpleNamespace(__file__=str(tmp_path / "ComfyUI" / "folder_paths.py"), get_user_directory=lambda: str(tmp_path / "user"),
                                              get_folder_paths=lambda name: [str(tmp_path / "custom_nodes"), str(tmp_path / "more_custom_nodes")]),
    }
    exec(compile(ast.Module(body=steps, type_ignores=[]), str(PRESTARTUP), "exec"), namespace)
    return {"ran": ran, "left": sorted(x.name for x in scripts.iterdir()), "restarts": namespace["script_executed"]}


def test_the_reserved_actions_are_carried_out_by_cm_cli_with_the_directories_of_the_server(monkeypatch, tmp_path):
    started = start(monkeypatch, tmp_path)

    assert started["ran"] == [{"command": "apply-reserved", "file": str(tmp_path / "startup-scripts" / "reserved-actions.json"),
                               "options": ["--user-directory", str(tmp_path / "user"), "--custom-nodes-path", str(tmp_path / "custom_nodes"),
                                           "--custom-nodes-path", str(tmp_path / "more_custom_nodes")],
                               "cwd": str(tmp_path / "custom_nodes"), "handler": "cm_cli_output", "flagged": "true",
                               "comfyui": str(tmp_path / "ComfyUI")}]
    assert started["left"] == []
    assert started["restarts"] is True


def test_cm_cli_is_given_the_flagged_policy_of_the_server(monkeypatch, tmp_path):
    assert start(monkeypatch, tmp_path, listen="0.0.0.0")["ran"][0]["flagged"] == "false"


@pytest.mark.parametrize("exit_code, said", [
    (1, "[ComfyUI-Manager] Some reserved nodepack actions failed."),
    (None, "[ComfyUI-Manager] Reserved nodepack actions failed."),
], ids=["an action failed", "cm-cli did not start"])
def test_the_file_is_removed_and_the_start_restarts_whatever_happened(monkeypatch, tmp_path, capsys, exit_code, said):
    started = start(monkeypatch, tmp_path, exit_code=exit_code)

    assert started["left"] == []
    assert started["restarts"] is True
    assert said in capsys.readouterr().out.splitlines()


def test_the_reserved_actions_come_after_the_snapshot_restore_and_before_install_scripts(monkeypatch, tmp_path):
    started = start(monkeypatch, tmp_path, scheduled=("restore-snapshot.json", "reserved-actions.json"), adds_scripts=True)

    assert [x if isinstance(x, str) else x["command"] for x in started["ran"]] == [
        "restore-snapshot", "apply-reserved", "install-scripts.txt"]


@pytest.mark.parametrize("leaves, left, restarts, blocked", [
    (None, ["reserved-actions.json"], False, True),
    ('{"version": 1, "actions": [{"key": "comfyui-foo", "kind": "uninstall", "params": {}}]}', ["reserved-actions.json"], True, True),
    ("nothing", [], True, False),
], ids=["no update of ComfyUI is reserved", "an update of ComfyUI and a nodepack action are reserved", "only an update of ComfyUI is reserved"])
def test_on_an_older_comfyui_only_the_reserved_update_of_comfyui_is_carried_out(monkeypatch, tmp_path, capsys, leaves, left, restarts, blocked):
    started = start(monkeypatch, tmp_path, has_system_user_api=False, leaves=leaves)

    assert [(x["command"], x["options"]) for x in started["ran"]] == [
        ("apply-reserved", ["--user-directory", str(tmp_path / "user"), "--comfyui-update-only"])]
    assert [started["left"], started["restarts"]] == [left, restarts]
    assert ("[ComfyUI-Manager] Reserved nodepack actions blocked on old ComfyUI version." in capsys.readouterr().out) is blocked


def test_without_reserved_actions_nothing_runs_and_the_start_does_not_restart(monkeypatch, tmp_path, capsys):
    assert start(monkeypatch, tmp_path, scheduled=()) == {"ran": [], "left": [], "restarts": False}
    assert capsys.readouterr().out == ""


def test_the_start_echoes_both_streams_of_cm_cli(capsys):
    functions = [node for node in ast.parse(PRESTARTUP.read_text(encoding="utf-8")).body
                 if isinstance(node, ast.FunctionDef) and node.name in ("process_wrap", "cm_cli_output")]
    namespace = {"subprocess": subprocess, "threading": threading, "locale": locale, "sys": sys}
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(PRESTARTUP), "exec"), namespace)
    child = ("import sys, traceback\nprint('a printed line')\n"
             "try:\n    1 / 0\nexcept ZeroDivisionError:\n    traceback.print_exc()\nprint('an error line', file=sys.stderr)\nsys.exit(1)\n")

    code = namespace["process_wrap"]([sys.executable, "-c", child], ".", handler=namespace["cm_cli_output"], env=None)

    said = capsys.readouterr()
    assert code == 1
    assert said.out == " a printed line\n"
    assert "[!] ZeroDivisionError: division by zero\n" in said.err
    assert said.err.endswith("[!] an error line\n")


def test_a_byte_that_the_encoding_of_the_start_lacks_does_not_stop_the_echo_of_cm_cli(tmp_path):
    functions = [node for node in ast.parse(PRESTARTUP.read_text(encoding="utf-8")).body
                 if isinstance(node, ast.FunctionDef) and node.name in ("process_wrap", "cm_cli_output")]
    # the streams of a start on Windows: the ANSI code page, and errors are refused as ComfyUI's log interceptor refuses them
    err = io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="strict", line_buffering=True)
    namespace = {"subprocess": subprocess, "threading": threading, "sys": types.SimpleNamespace(stdout=io.StringIO(), stderr=err),
                 "locale": types.SimpleNamespace(getpreferredencoding=lambda *args: "cp1252")}
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(PRESTARTUP), "exec"), namespace)
    child = "import sys\nsys.stderr.buffer.write(b'a\\x81b\\n')\nsys.stderr.buffer.write(b'the reason\\n')\n"

    namespace["process_wrap"]([sys.executable, "-c", child], str(tmp_path), handler=namespace["cm_cli_output"], env=None)

    assert err.buffer.getvalue().decode("cp1252").splitlines() == ["[!] a\\x81b", "[!] the reason"]


@pytest.mark.parametrize("unbuffered", [True, False], ids=["PYTHONUNBUFFERED=1", "buffered"])
def test_what_the_start_wrote_reaches_its_log_before_it_restarts(tmp_path, unbuffered):
    child = f"""
import ast, io, os, sys, types
for name in ('stdout', 'stderr'):  # as ComfyUI's log interceptor wraps them: it keeps line_buffering, not write_through
    stream = getattr(sys, name)
    setattr(sys, name, io.TextIOWrapper(stream.buffer, encoding=stream.encoding, line_buffering=stream.line_buffering))
print('[!] the reason of a failed action', file=sys.stderr)
print(' an output line')
block = [node for node in ast.parse(open({str(PRESTARTUP)!r}, encoding='utf-8').read()).body
         if isinstance(node, ast.If) and ast.unparse(node.test) == 'script_executed']
exec(compile(ast.Module(body=block, type_ignores=[]), 'prestartup_script.py', 'exec'),
     {{'script_executed': True, 'os': os, 'sys': sys,
       'manager_util': types.SimpleNamespace(build_restart_command=lambda argv: [sys.executable, '-c', 'pass'])}})
"""
    env = {name: value for name, value in os.environ.items() if name not in ("__COMFY_CLI_SESSION__", "PYTHONUNBUFFERED")}
    if unbuffered:
        env["PYTHONUNBUFFERED"] = "1"
    log = tmp_path / "comfyui.log"
    with open(log, "ab") as file:
        subprocess.run([sys.executable, "-c", child], stdout=file, stderr=subprocess.STDOUT, env=env, check=True, timeout=60)

    written = log.read_text(encoding="utf-8")
    for line in ("[!] the reason of a failed action", " an output line", "Restarting to reapply dependency installation.", "-" * 74):
        assert line in written
