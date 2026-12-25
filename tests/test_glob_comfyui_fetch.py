"""An update of a nodepack or of ComfyUI that the glob server schedules fails at the start when its fetch fails, and the glob
server lists the local versions of ComfyUI.

Each case runs the real queue worker and `comfyui_versions` of `glob/manager_server.py` on the real glob core and a clone, and
the real `cm-cli apply-reserved` that the start runs.
"""
import ast
import asyncio
import logging
import subprocess
from types import SimpleNamespace

import git
import pytest

from _install_flags_testutil import import_reader
from legacy_html_testutil import PACKAGE
from test_invalid_installation import apply_reserved, custom_nodes, run_glob_worker  # noqa: F401 -- fixture
from test_reserved_actions import glob_task

SERVER = PACKAGE / "glob/manager_server.py"


@pytest.fixture
def core():
    return import_reader("glob")


def a_clone_of_comfyui(tmp_path, origin):
    subprocess.run(["git", "init", "-q", "-b", "master", str(tmp_path / "origin")], check=True)
    subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "-q", "--allow-empty", "-m", "ComfyUI"],
                   cwd=tmp_path / "origin", check=True)
    subprocess.run(["git", "tag", "v0.0.1"], cwd=tmp_path / "origin", check=True)
    subprocess.run(["git", "clone", "-q", str(tmp_path / "origin"), str(tmp_path / "ComfyUI")], check=True)
    subprocess.run(["git", "remote", "set-url", "origin", origin], cwd=tmp_path / "ComfyUI", check=True)
    return tmp_path / "ComfyUI"


def handler(name, namespace):
    nodes = [node for node in ast.walk(ast.parse(SERVER.read_text(encoding="utf-8")))
             if isinstance(node, ast.AsyncFunctionDef) and node.name == name]
    assert len(nodes) == 1
    nodes[0].decorator_list = []
    exec(compile(ast.Module(nodes, []), str(SERVER), "exec"), namespace)
    return namespace[name]


def scheduled_and_applied(core, monkeypatch, kind, params, key):
    """The answer of the queue to the task, and the status and the message of what the start did for the key."""
    (_, answer, _), = run_glob_worker(monkeypatch, core, glob_task(monkeypatch, kind, params))
    result = apply_reserved(core, monkeypatch)[2][key]
    return answer, [result["status"], result["msg"]]


@pytest.mark.parametrize("stable, gone, result", [
    (True, True, ["error", "fatal: 'gone' does not appear to be a git repository"]),
    (False, True, ["error", "fatal: 'gone' does not appear to be a git repository"]),
    (True, False, ["skip", "ComfyUI is already up to date."]),
    (False, False, ["skip", "ComfyUI is already up to date."]),
], ids=["stable-fetch-fails", "nightly-fetch-fails", "stable-up-to-date", "nightly-up-to-date"])
def test_a_scheduled_update_of_comfyui_whose_fetch_fails_is_a_failure_at_the_start(core, custom_nodes, tmp_path, monkeypatch, stable, gone, result):  # noqa: F811
    monkeypatch.setenv("LC_ALL", "C")
    comfyui = a_clone_of_comfyui(tmp_path, "gone" if gone else str(tmp_path / "origin"))
    monkeypatch.setattr(core.context, "comfy_path", str(comfyui))
    before = core.git_utils.get_commit_hash(str(comfyui))

    assert scheduled_and_applied(core, monkeypatch, "update-comfyui", {"is_stable": stable}, "/comfyui") == ("success", result)
    assert core.git_utils.get_commit_hash(str(comfyui)) == before


def test_the_list_of_versions_of_comfyui_is_what_is_local_when_the_fetch_fails(core, tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("LC_ALL", "C")
    comfyui = a_clone_of_comfyui(tmp_path, "gone")
    monkeypatch.setattr(core.context, "comfy_path", str(comfyui))
    comfyui_versions = handler("comfyui_versions", {
        "logging": logging, "core": core, "context": core.context, "open_repo": core.open_repo,
        "web": SimpleNamespace(json_response=lambda body, status, content_type: body),
    })

    assert asyncio.run(comfyui_versions(None)) == {"versions": ["nightly", "v0.0.1"], "current": "v0.0.1"}
    assert "[ComfyUI-Manager] Failed to fetch ComfyUI: fatal: 'gone' does not appear to be a git repository" in caplog.text


@pytest.mark.parametrize("ahead, dubious", [(0, False), (1, False), (0, True)],
                         ids=["last-fetch-at-the-commit", "last-fetch-ahead-of-the-commit", "fetch-fails-again-after-safe-directory"])
def test_a_scheduled_update_of_a_nodepack_whose_fetch_fails_has_the_message_of_git_as_its_result_at_the_start(
        core, custom_nodes, tmp_path, monkeypatch, ahead, dubious):  # noqa: F811
    monkeypatch.setenv("LC_ALL", "C")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    origin, clone = tmp_path / "origins" / "zz-gone", custom_nodes / "zz-gone"
    subprocess.run(["git", "init", "-q", "-b", "main", str(origin)], check=True)
    for version in range(1 + ahead):
        subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "-q", "--allow-empty", "-m", f"version {version}"],
                       cwd=origin, check=True)
    subprocess.run(["git", "clone", "-q", origin.as_posix(), str(clone)], check=True)
    subprocess.run(["git", "reset", "-q", "--hard", f"HEAD~{ahead}"], cwd=clone, check=True)
    # the origin is gone; its address, which names the nodepack, stays
    origin.rename(origin.with_name("zz-moved"))
    before = core.git_utils.get_commit_hash(str(clone))

    if dubious:
        # the start carries the update out with the legacy core, which fetches through GitPython
        fetch = git.Remote.fetch

        def dubious_once(remote, *args, **kwargs):
            monkeypatch.setattr(git.Remote, "fetch", fetch)
            raise git.GitCommandError(["git", "fetch"], 128, "fatal: detected dubious ownership in repository at 'zz-gone'")

        monkeypatch.setattr(git.Remote, "fetch", dubious_once)

    assert scheduled_and_applied(core, monkeypatch, "update", {"node_name": "zz-gone", "node_ver": "unknown"}, "zz-gone") == (
        "success", ["error", f"Failed to fetch: {clone} / fatal: '{origin.as_posix()}' does not appear to be a git repository"])
    assert core.git_utils.get_commit_hash(str(clone)) == before
    assert subprocess.run(["git", "branch", "--format=%(refname:short)"], cwd=clone, capture_output=True, text=True, check=True).stdout.split() == ["main"]
    assert core.unified_manager.execute_install_script.call_count == 0
    assert subprocess.run(["git", "config", "--global", "--get-all", "safe.directory"], capture_output=True, text=True).stdout.splitlines() == (
        [clone.as_posix()] if dubious else [])


def test_the_start_prints_the_name_of_a_nodepack_it_updates_on_a_line_of_its_own(core, custom_nodes, tmp_path, monkeypatch, capsys):  # noqa: F811
    origin, clone = tmp_path / "origins" / "zz-pack", custom_nodes / "zz-pack"
    subprocess.run(["git", "init", "-q", "-b", "main", str(origin)], check=True)
    for version in range(2):
        subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "-q", "--allow-empty", "-m", f"version {version}"],
                       cwd=origin, check=True)
    subprocess.run(["git", "clone", "-q", origin.as_posix(), str(clone)], check=True)
    subprocess.run(["git", "reset", "-q", "--hard", "HEAD~1"], cwd=clone, check=True)
    update = "update", {"node_name": "zz-pack", "node_ver": "unknown"}, "zz-pack"

    updated = scheduled_and_applied(core, monkeypatch, *update)
    origin.rename(origin.with_name("zz-moved"))
    failed = scheduled_and_applied(core, monkeypatch, *update)

    assert [updated[1][0], failed[1][0], failed[1][1].split(" / ")[0]] == ["success", "error", f"Failed to fetch: {clone}"]
    assert [line for line in capsys.readouterr().out.splitlines() if "Updating" in line] == ["Updating: zz-pack", "Updating: zz-pack"]
