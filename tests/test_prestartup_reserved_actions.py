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
          listen="127.0.0.1", leaves=None, reports=True):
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
        if reports and command[2] == "apply-reserved":
            (tmp_path / "reserved-actions-result.json").write_text('{"applied_at": "now", "results": {}}', encoding="utf-8")
        if adds_scripts:
            (scripts / "install-scripts.txt").write_text("['foo', '#LAZY-DELETE-NODEPACK', 'foo']\n", encoding="utf-8")
        if leaves is not None and command[3].endswith("reserved-actions.json"):
            os.remove(command[3]) if leaves == "nothing" else Path(command[3]).write_text(leaves, encoding="utf-8")
        return exit_code

    namespace = {
        "os": os, "sys": sys, "locale": locale, "_has_system_user_api": has_system_user_api, "process_wrap": process_wrap,
        "restore_snapshot_path": str(scripts / "restore-snapshot.json"), "reserved_actions_path": str(scripts / "reserved-actions.json"),
        "reserved_actions_result_path": str(tmp_path / "reserved-actions-result.json"),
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


def test_the_file_is_removed_and_the_start_restarts_when_cm_cli_reported_a_failed_action(monkeypatch, tmp_path, capsys):
    started = start(monkeypatch, tmp_path, exit_code=1)

    assert started["left"] == []
    assert started["restarts"] is True
    assert "[ComfyUI-Manager] Some reserved nodepack actions failed." in capsys.readouterr().out.splitlines()


@pytest.mark.parametrize("exit_code", [None, 1], ids=["cm-cli did not start", "cm-cli ended before it reported"])
def test_the_reserved_actions_stay_and_the_start_does_not_restart_when_cm_cli_reported_nothing(monkeypatch, tmp_path, capsys, exit_code):
    (tmp_path / "reserved-actions-result.json").write_text('{"applied_at": "an earlier start", "results": {}}', encoding="utf-8")

    started = start(monkeypatch, tmp_path, exit_code=exit_code, reports=False)

    assert started["left"] == ["reserved-actions.json"]
    assert started["restarts"] is False
    assert not (tmp_path / "reserved-actions-result.json").exists()
    assert "[ComfyUI-Manager] The reserved nodepack actions were not carried out, so they stay reserved." in capsys.readouterr().out.splitlines()


def test_the_reserved_actions_stay_and_cm_cli_does_not_run_when_the_report_of_an_earlier_start_cannot_be_removed(monkeypatch, tmp_path, capsys):
    report = tmp_path / "reserved-actions-result.json"
    report.write_text('{"applied_at": "an earlier start", "results": {}}', encoding="utf-8")
    remove = os.remove

    def held(path):
        if str(path) == str(report):
            raise PermissionError(13, "The process cannot access the file because it is being used by another process", str(path))
        remove(path)

    monkeypatch.setattr(os, "remove", held)
    started = start(monkeypatch, tmp_path)

    assert (started["ran"], started["left"], started["restarts"]) == ([], ["reserved-actions.json"], False)
    assert "[ComfyUI-Manager] The report of an earlier start cannot be removed, so the reserved nodepack actions are not carried out and stay reserved: " \
           "[Errno 13] The process cannot access the file because it is being used by another process: '%s'" % report in capsys.readouterr().out.splitlines()


def test_the_start_goes_on_and_restarts_when_the_apply_set_the_reserved_actions_aside(monkeypatch, tmp_path, capsys):
    started = start(monkeypatch, tmp_path, exit_code=1, leaves="nothing")

    assert (started["left"], started["restarts"]) == ([], True)
    assert "[ComfyUI-Manager] Some reserved nodepack actions failed." in capsys.readouterr().out.splitlines()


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
