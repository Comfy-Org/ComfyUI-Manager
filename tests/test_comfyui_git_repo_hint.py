import asyncio
import logging
import os
import re
import subprocess
import sys
import traceback
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import web

from _install_flags_testutil import GIT_LOCATION, import_context, import_reader
from legacy_html_testutil import PACKAGE, load_functions, load_renderer

SERVER = PACKAGE / "legacy/manager_server.py"
NEVER_READ = datetime(1900, 1, 1, 0, 0, 0)
NO_GIT_REPOSITORY = "### ComfyUI Revision: UNKNOWN (The currently installed ComfyUI is not a Git repository)"
BANNER = '<P style="text-align: center; color:red; background-color:white; font-weight:bold">'


def cannot_be_read(comfyui, ownership=""):
    return (f"ComfyUI has a .git entry at {comfyui}, but Manager could not read its revision.{ownership} Check the checkout's validity, "
            "ownership and permissions. If Git reports dubious ownership, verify the owner and contents before explicitly trusting "
            "this directory via Git's safe.directory setting.")


@pytest.fixture(autouse=True)
def global_git_config(tmp_path, monkeypatch):
    for name in (*GIT_LOCATION, "GIT_TEST_ASSUME_DIFFERENT_OWNER", "__COMFYUI_DESKTOP_VERSION__"):
        monkeypatch.delenv(name, raising=False)
    config = tmp_path / "gitconfig"
    config.write_text("")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("LC_ALL", "C")
    return config


def git(folder, *arguments):
    subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", *arguments], cwd=folder, check=True, capture_output=True)


def checkout(folder, commits=1):
    folder.mkdir()
    git(folder, "init", "-q", "-b", "master")
    for number in range(commits):
        git(folder, "commit", "-q", "--allow-empty", "-m", f"commit {number}")
    return folder


def checkout_without_a_commit(folder):
    return checkout(folder, commits=0)


def folder_whose_git_file_points_nowhere(folder):
    folder.mkdir()
    (folder / ".git").write_text("gitdir: missing")
    return folder


def folder_without_git_entry(folder):
    folder.mkdir()
    return folder


def checkout_that_lost_its_head(folder):
    checkout(folder)
    (folder / ".git/HEAD").unlink()
    return folder


def folder_the_pygit2_backend_tried_to_open(folder):
    pytest.importorskip("pygit2")
    folder.mkdir()
    code = "import sys, git_compat\nassert git_compat.USE_PYGIT2\ntry:\n    git_compat.open_repo(sys.argv[1])\nexcept Exception as e:\n    print(e)"
    child = subprocess.run([sys.executable, "-c", code, str(folder)], cwd=PACKAGE / "common", env={**os.environ, "CM_USE_PYGIT2": "1"},
                           capture_output=True, text=True)
    assert child.stdout.startswith("Repository not found"), child.stderr[-600:]
    return folder


def revision_lines(comfyui, monkeypatch, caplog):
    context = import_context()
    monkeypatch.setattr(context, "comfy_path", str(comfyui))
    core = SimpleNamespace(Repo=import_reader("legacy").Repo, comfy_ui_revision="Unknown", comfy_ui_commit_datetime=NEVER_READ,
                           comfy_ui_required_commit_datetime=NEVER_READ)
    print_comfyui_version = load_functions(SERVER, {"print_comfyui_version"}, {
        "os": os, "logging": logging, "traceback": traceback, "context": context, "core": core,
        "cm_global": SimpleNamespace(variables={}),
        "folder_paths": SimpleNamespace(__file__=str(comfyui / "folder_paths.py")), "comfy_ui_hash": "-", "comfyui_tag": None,
    })["print_comfyui_version"]
    with caplog.at_level(logging.INFO):
        print_comfyui_version()
    return [record.getMessage() for record in caplog.records if record.getMessage().startswith("### ComfyUI")], core


def notice(comfyui, monkeypatch):
    context = import_context()
    monkeypatch.setattr(context, "comfy_path", str(comfyui))
    page = MagicMock(status=200)
    page.text = AsyncMock(return_value='<div class="markdown-body"><p>News</p></div>')
    session = MagicMock()
    session.get.return_value.__aenter__ = AsyncMock(return_value=page)
    client = MagicMock()
    client.__aenter__ = AsyncMock(return_value=session)
    get_notice = load_functions(SERVER, {"get_notice"}, {
        "routes": web.RouteTableDef(), "re": re, "web": web, "os": os, "datetime": datetime, "context": context,
        "html_utils": load_renderer()["html_utils"], "aiohttp": SimpleNamespace(ClientSession=lambda **kwargs: client),
        "manager_util": SimpleNamespace(aiohttp_connector=lambda: None), "comfy_ui_hash": "-",
        "core": SimpleNamespace(version_str="4.8", comfy_ui_revision="Unknown", comfy_ui_commit_datetime=NEVER_READ,
                                comfy_ui_required_commit_datetime=datetime(2024, 1, 24)),
    })["get_notice"]
    return asyncio.run(get_notice(None)).text


def test_a_checkout_that_git_refuses_as_one_of_another_owner_is_reported_with_that_reason(tmp_path, monkeypatch, caplog, global_git_config):
    comfyui = checkout(tmp_path / "ComfyUI")
    monkeypatch.setenv("GIT_TEST_ASSUME_DIFFERENT_OWNER", "1")
    refused = subprocess.run(["git", "rev-parse", "HEAD"], cwd=comfyui, capture_output=True, text=True)
    if "detected dubious ownership" not in refused.stderr:
        pytest.skip("this git cannot be told to take a repository for one of another owner")

    lines, core = revision_lines(comfyui, monkeypatch, caplog)

    assert lines == [f"### ComfyUI Revision: UNKNOWN ({cannot_be_read(comfyui, ' Git reports dubious ownership.')})"]
    assert (core.comfy_ui_revision, core.comfy_ui_commit_datetime) == ("Unknown", NEVER_READ)
    assert global_git_config.read_text() == ""


@pytest.mark.parametrize("unreadable", [checkout_without_a_commit, folder_whose_git_file_points_nowhere])
def test_a_checkout_that_cannot_be_read_is_reported_as_one(unreadable, tmp_path, monkeypatch, caplog):
    comfyui = unreadable(tmp_path / "ComfyUI")

    lines, _ = revision_lines(comfyui, monkeypatch, caplog)

    assert lines == [f"### ComfyUI Revision: UNKNOWN ({cannot_be_read(comfyui)})"]


@pytest.mark.parametrize("no_checkout", [folder_without_git_entry, folder_the_pygit2_backend_tried_to_open, checkout_that_lost_its_head])
def test_a_folder_that_is_no_checkout_is_reported_as_no_git_repository(no_checkout, tmp_path, monkeypatch, caplog):
    comfyui = no_checkout(tmp_path / "ComfyUI")

    lines, _ = revision_lines(comfyui, monkeypatch, caplog)

    assert lines == [NO_GIT_REPOSITORY]


def test_a_linked_worktree_that_can_be_read_is_reported_with_its_revision(tmp_path, monkeypatch, caplog):
    origin = checkout(tmp_path / "origin", commits=2)
    comfyui = tmp_path / "ComfyUI"
    git(origin, "worktree", "add", "-q", "--detach", str(comfyui))
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=comfyui, capture_output=True, text=True, check=True).stdout

    lines, core = revision_lines(comfyui, monkeypatch, caplog)

    assert (comfyui / ".git").is_file()
    assert lines == [f"### ComfyUI Revision: 2 [{head[:8]}] *DETACHED | Released on '{core.comfy_ui_commit_datetime.date()}'"]


def test_the_notice_tells_in_one_line_that_the_revision_could_not_be_read_and_points_at_the_log(tmp_path, monkeypatch):
    comfyui = folder_whose_git_file_points_nowhere(tmp_path / "Comfy&UI")

    text = notice(comfyui, monkeypatch)

    assert text.startswith(BANNER + "Manager could not read the revision of your ComfyUI. Please check the terminal logs.</P><p>News</p>")


@pytest.mark.parametrize("no_checkout", [folder_without_git_entry, folder_the_pygit2_backend_tried_to_open])
def test_the_notice_of_a_folder_that_is_no_checkout_tells_that_it_is_no_git_repository(no_checkout, tmp_path, monkeypatch):
    comfyui = no_checkout(tmp_path / "Comfy&UI")

    text = notice(comfyui, monkeypatch)

    assert text.startswith(BANNER + "Your ComfyUI isn't git repo.</P><p>News</p>")
