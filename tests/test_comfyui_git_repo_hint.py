"""A ComfyUI checkout whose git refuses to be read is not reported as not a git repository.

`print_comfyui_version` in `glob/manager_server.py` reads the ComfyUI revision with
GitPython. When git refuses (most often the 'detected dubious ownership'
safe.directory error after a folder was moved or is owned by another user), every
read fails and the sentinel datetime stays, so the startup log and the notice dialog
claimed the ComfyUI install was not a git repository at all (issue #1995). The
nodepack git paths already try fixing dubious ownership by adding the
safe.directory entry and retrying; the ComfyUI root detection now does the same
once, and when the revision still cannot be read it says so, with the
safe.directory command, instead of denying the checkout is a repository. A
checkout with no `.git` at all keeps the original message.
"""
import asyncio
import ast
import html
import logging
import re
import os
import traceback
from datetime import datetime, timezone
from types import SimpleNamespace

from manager_test_utils import GLOB_DIR

SENTINEL = datetime(1900, 1, 1, 0, 0, 0)


class FakeCommit:
    hexsha = "0123456789abcdef0123456789abcdef01234567"
    committed_datetime = datetime(2026, 1, 1, tzinfo=timezone.utc)


class FakeHead:
    commit = FakeCommit()
    is_detached = False


class DubiousThenReadableRepo:
    """First construction refuses like git on dubious ownership, the retry reads fine."""

    head = FakeHead()
    active_branch = SimpleNamespace(name="master")

    def __init__(self, path, attempts):
        attempts.append(path)
        if len(attempts) == 1:
            raise RuntimeError("detected dubious ownership in repository")

    def iter_commits(self, ref):
        return ["one", "two", "three"]


def refusing_repo(path):
    raise RuntimeError("boom")


def detect(repo, comfy_dir, runs):
    """Run the real `print_comfyui_version` extracted from manager_server.py."""
    source = (GLOB_DIR / "manager_server.py").read_text(encoding="utf-8")
    nodes = [node for node in ast.parse(source).body
             if isinstance(node, ast.FunctionDef)
             and node.name in ("print_comfyui_version", "_comfyui_git_dir_hint")]
    assert any(node.name == "print_comfyui_version" for node in nodes)
    core = SimpleNamespace(
        comfy_ui_revision="Unknown",
        comfy_ui_commit_datetime=SENTINEL,
        comfy_ui_required_commit_datetime=datetime(2024, 1, 24),
        get_comfyui_tag=lambda: None,
        comfy_path=str(comfy_dir),
    )
    namespace = {
        "git": SimpleNamespace(Repo=repo, Git=SimpleNamespace(GIT_PYTHON_GIT_EXECUTABLE="/opt/selected/git")),
        "folder_paths": SimpleNamespace(__file__=str(comfy_dir / "folder_paths.py")),
        "core": core,
        "cm_global": SimpleNamespace(variables={}),
        "logging": logging,
        "os": os,
        "traceback": traceback,
        "datetime": datetime,
        "subprocess": SimpleNamespace(run=lambda command: runs.append(command)),
        "_comfyui_version_detection_retried": False,
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "<detect_comfyui>", "exec"), namespace)
    if "_comfyui_git_dir_hint" not in namespace:
        namespace["_comfyui_git_dir_hint"] = lambda path: None
    namespace["print_comfyui_version"]()
    return core


def test_dubious_ownership_adds_safe_directory_and_retries(tmp_path, caplog):
    comfy_dir = tmp_path / "ComfyUI"
    comfy_dir.mkdir()
    (comfy_dir / ".git").mkdir()
    attempts, runs = [], []
    with caplog.at_level(logging.INFO):
        core = detect(lambda path: DubiousThenReadableRepo(path, attempts), comfy_dir, runs)
    safedir = str(comfy_dir).replace("\\", "/")
    assert runs == [["/opt/selected/git", "config", "--global", "--add", "safe.directory", safedir]]
    assert len(attempts) == 2
    assert core.comfy_ui_revision == 3
    assert core.comfy_ui_commit_datetime.date().isoformat() == "2026-01-01"
    assert "is not a Git repository" not in caplog.text
    assert "UNKNOWN" not in caplog.text


def test_unreadable_checkout_with_git_dir_gets_the_safe_directory_hint(tmp_path, caplog):
    comfy_dir = tmp_path / "ComfyUI"
    comfy_dir.mkdir()
    (comfy_dir / ".git").mkdir()
    with caplog.at_level(logging.INFO):
        detect(refusing_repo, comfy_dir, [])
    safedir = str(comfy_dir).replace("\\", "/")
    assert "could not read its revision" in caplog.text
    assert f'git config --global --add safe.directory "{safedir}"' in caplog.text
    assert "is not a Git repository" not in caplog.text


def test_checkout_without_git_dir_keeps_the_not_a_repository_message(tmp_path, caplog):
    comfy_dir = tmp_path / "ComfyUI"
    comfy_dir.mkdir()
    runs = []
    with caplog.at_level(logging.INFO):
        detect(refusing_repo, comfy_dir, runs)
    assert "is not a Git repository" in caplog.text
    assert "safe.directory" not in caplog.text
    assert runs == []


def test_notice_banner_escapes_the_checkout_path_in_the_hint(tmp_path, monkeypatch):
    """The notice HTML must not interpret characters from the checkout path."""
    comfy_dir = tmp_path / "ComfyUI&dev"
    comfy_dir.mkdir()
    (comfy_dir / ".git").mkdir()
    monkeypatch.delenv("__COMFYUI_DESKTOP_VERSION__", raising=False)
    source = (GLOB_DIR / "manager_server.py").read_text(encoding="utf-8")
    nodes = [node for node in ast.parse(source).body
             if (isinstance(node, ast.FunctionDef) and node.name == "_comfyui_git_dir_hint")
             or (isinstance(node, ast.AsyncFunctionDef) and node.name == "get_notice")]
    assert len(nodes) == 2
    core = SimpleNamespace(
        version_str="3.test",
        comfy_ui_revision="Unknown",
        comfy_ui_commit_datetime=SENTINEL,
        comfy_ui_required_commit_datetime=datetime(2024, 1, 24),
        get_comfyui_tag=lambda: None,
        comfy_path=str(comfy_dir),
    )

    class FakeResponse:
        status = 200

        async def text(self):
            return '<div class="markdown-body">news</div>'

    class FakeGet:
        async def __aenter__(self):
            return FakeResponse()

        async def __aexit__(self, *args):
            return False

    class FakeSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def get(self, url):
            return FakeGet()

    namespace = {
        "routes": SimpleNamespace(get=lambda path: lambda func: func),
        "aiohttp": SimpleNamespace(ClientSession=lambda trust_env=None, connector=None: FakeSession()),
        "asyncio": asyncio,
        "logging": logging,
        "re": re,
        "html": html,
        "os": os,
        "web": SimpleNamespace(Response=lambda text, status=200: text),
        "manager_util": SimpleNamespace(
            sanitize_html_fragment=lambda fragment: fragment,
            aiohttp_connector=lambda: None,
        ),
        "core": core,
        "manager_migration": SimpleNamespace(startup_notices=[]),
        "comfy_ui_hash": "0123456789abcdef",
        "datetime": datetime,
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "manager_server.py", "exec"), namespace)
    result = asyncio.run(namespace["get_notice"](None))
    assert "safe.directory" in result
    assert "&amp;" in result
    assert "ComfyUI&dev" not in result
