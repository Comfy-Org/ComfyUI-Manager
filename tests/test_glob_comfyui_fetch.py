"""The glob server fails an update of a nodepack or of ComfyUI whose fetch fails, lists the local versions of ComfyUI, and
prints the name of a nodepack it updates on a line of its own.

Each case runs the real `do_update`, `do_update_comfyui` and `comfyui_versions` of `glob/manager_server.py` on the real glob
core and a clone.
"""
import ast
import asyncio
import importlib.util
import logging
import os
import subprocess
import sys
import traceback
from types import SimpleNamespace

import pytest

from _install_flags_testutil import import_reader
from legacy_html_testutil import PACKAGE
from test_invalid_installation import custom_nodes  # noqa: F401 -- fixture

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


def generated_models(monkeypatch):
    spec = importlib.util.spec_from_file_location("_generated_models", PACKAGE / "data_models/generated_models.py")
    models = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, models)
    spec.loader.exec_module(models)
    return models


def update(core, monkeypatch, comfyui, stable):
    models = generated_models(monkeypatch)
    do_update_comfyui = handler("do_update_comfyui", {
        "logging": logging, "traceback": traceback, "os": os, "core": core,
        "folder_paths": SimpleNamespace(__file__=str(comfyui / "folder_paths.py")),
        "OperationResult": models.OperationResult, "UpdateComfyUIParams": models.UpdateComfyUIParams,
    })
    return asyncio.run(do_update_comfyui(models.UpdateComfyUIParams(is_stable=stable)))


@pytest.mark.parametrize("stable, gone, result", [
    (True, True, "fail"),
    (False, True, "An error occurred while updating 'comfyui'."),
    (True, False, "skip"),
    (False, False, "skip"),
], ids=["stable-fetch-fails", "nightly-fetch-fails", "stable-up-to-date", "nightly-up-to-date"])
def test_an_update_of_comfyui_whose_fetch_fails_is_a_failure(core, tmp_path, monkeypatch, stable, gone, result):
    comfyui = a_clone_of_comfyui(tmp_path, "gone" if gone else str(tmp_path / "origin"))

    assert update(core, monkeypatch, comfyui, stable) == result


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
def test_an_update_of_a_nodepack_whose_fetch_fails_has_the_message_of_git_as_its_result(core, custom_nodes, tmp_path, monkeypatch, ahead, dubious):  # noqa: F811
    monkeypatch.setenv("LC_ALL", "C")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    origin, clone = tmp_path / "origins" / "zz-gone", custom_nodes / "zz-gone"
    subprocess.run(["git", "init", "-q", "-b", "main", str(origin)], check=True)
    for version in range(1 + ahead):
        subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "-q", "--allow-empty", "-m", f"version {version}"],
                       cwd=origin, check=True)
    subprocess.run(["git", "clone", "-q", origin.as_posix(), str(clone)], check=True)
    subprocess.run(["git", "reset", "-q", "--hard", f"HEAD~{ahead}"], cwd=clone, check=True)
    asyncio.run(core.unified_manager.reload("cache"))
    subprocess.run(["git", "remote", "set-url", "origin", "gone"], cwd=clone, check=True)
    before = core.git_utils.get_commit_hash(str(clone))
    models = generated_models(monkeypatch)
    do_update = handler("do_update", {
        "logging": logging, "traceback": traceback, "os": os, "core": core,
        "manager_util": SimpleNamespace(clear_pip_cache=lambda: None), "OperationResult": models.OperationResult,
        "UpdatePackParams": models.UpdatePackParams,
    })

    if dubious:
        remote = sys.modules[core.open_repo.__module__]._RemoteProxy
        fetch = remote.fetch

        def dubious_once(self):
            monkeypatch.setattr(remote, "fetch", fetch)
            raise core.GitCommandError(["git", "fetch"], 128, "fatal: detected dubious ownership in repository at 'zz-gone'")

        monkeypatch.setattr(remote, "fetch", dubious_once)

    row = asyncio.run(do_update(models.UpdatePackParams(node_name="zz-gone", node_ver="unknown")))

    assert row == {"url": origin.as_posix(), "title": "zz-gone", "msg": f"Failed to fetch: {clone} / fatal: 'gone' does not appear to be a git repository"}
    assert core.git_utils.get_commit_hash(str(clone)) == before
    assert subprocess.run(["git", "branch", "--format=%(refname:short)"], cwd=clone, capture_output=True, text=True, check=True).stdout.split() == ["main"]
    assert core.unified_manager.execute_install_script.call_count == 0
    assert subprocess.run(["git", "config", "--global", "--get-all", "safe.directory"], capture_output=True, text=True).stdout.splitlines() == (
        [clone.as_posix()] if dubious else [])


def test_an_update_of_a_nodepack_prints_its_name_on_a_line_of_its_own(core, custom_nodes, tmp_path, monkeypatch, capsys):  # noqa: F811
    origin, clone = tmp_path / "origins" / "zz-pack", custom_nodes / "zz-pack"
    subprocess.run(["git", "init", "-q", "-b", "main", str(origin)], check=True)
    for version in range(2):
        subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "-q", "--allow-empty", "-m", f"version {version}"],
                       cwd=origin, check=True)
    subprocess.run(["git", "clone", "-q", origin.as_posix(), str(clone)], check=True)
    subprocess.run(["git", "reset", "-q", "--hard", "HEAD~1"], cwd=clone, check=True)
    asyncio.run(core.unified_manager.reload("cache"))
    models = generated_models(monkeypatch)
    do_update = handler("do_update", {
        "logging": logging, "traceback": traceback, "os": os, "core": core,
        "manager_util": SimpleNamespace(clear_pip_cache=lambda: None), "OperationResult": models.OperationResult,
        "UpdatePackParams": models.UpdatePackParams,
    })
    params = models.UpdatePackParams(node_name="zz-pack", node_ver="unknown")

    updated = asyncio.run(do_update(params))
    subprocess.run(["git", "remote", "set-url", "origin", "gone"], cwd=clone, check=True)
    failed = asyncio.run(do_update(params))

    assert [updated["msg"], failed["msg"].split(" / ")[0]] == ["success", f"Failed to fetch: {clone}"]
    assert capsys.readouterr().out.splitlines() == ["Updating: zz-pack", "Updating: zz-pack"]
