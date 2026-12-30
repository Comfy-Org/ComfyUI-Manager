"""Unreadable ComfyUI checkouts report accurate, diagnostic-only guidance (issue #1995).

Git's ownership refusal is a trust boundary, so version detection must not add
persistent safe.directory exceptions or retry after changing trust. An existing
.git directory or file does not prove a valid/readable checkout. The tests
record any direct configuration command without executing it, including when
real Git rejects a temporary checkout. The original no-.git and detached HEAD
messages remain unchanged.
"""
import asyncio
import ast
import html
import logging
import re
import os
import shutil
import subprocess
import traceback
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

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
        "_comfyui_version_detection_retried": False,  # legacy negative control
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "<detect_comfyui>", "exec"), namespace)
    if "_comfyui_git_dir_hint" not in namespace:
        namespace["_comfyui_git_dir_hint"] = lambda path: None
    namespace["print_comfyui_version"]()
    return core


def test_dubious_ownership_does_not_add_trust_or_retry(tmp_path, caplog):
    comfy_dir = tmp_path / "ComfyUI"
    comfy_dir.mkdir()
    (comfy_dir / ".git").mkdir()
    attempts, runs = [], []
    with caplog.at_level(logging.INFO):
        core = detect(lambda path: DubiousThenReadableRepo(path, attempts), comfy_dir, runs)
    assert runs == []
    assert len(attempts) == 1
    assert core.comfy_ui_revision == "Unknown"
    assert core.comfy_ui_commit_datetime == SENTINEL
    assert "Git reports dubious ownership" in caplog.text
    assert "safe.directory" in caplog.text
    assert "trust" in caplog.text
    assert "git config --global" not in caplog.text
    assert "is not a Git repository" not in caplog.text
    assert "UNKNOWN" in caplog.text


@pytest.mark.parametrize("git_file", [False, True])
def test_unreadable_checkout_with_git_entry_gets_conditional_guidance(tmp_path, caplog, git_file):
    comfy_dir = tmp_path / "ComfyUI&dev$sample`path`"
    comfy_dir.mkdir()
    if git_file:
        (comfy_dir / ".git").write_text("gitdir: missing")
    else:
        (comfy_dir / ".git").mkdir()
    runs = []
    with caplog.at_level(logging.INFO):
        detect(refusing_repo, comfy_dir, runs)
    assert "could not read its revision" in caplog.text
    assert "has a .git entry" in caplog.text
    assert str(comfy_dir) in caplog.text
    assert "If Git reports dubious ownership" in caplog.text
    assert "safe.directory" in caplog.text
    assert "trust" in caplog.text
    assert "git config --global" not in caplog.text
    assert "is not a Git repository" not in caplog.text
    assert runs == []


def isolated_real_repo(tmp_path, monkeypatch):
    executable = shutil.which("git")
    if executable is None:
        pytest.skip("needs a Git executable")
    # Never consult or mutate the actual user's global/system Git config.
    home = tmp_path / "home"
    home.mkdir()
    template = tmp_path / "template"
    template.mkdir()
    global_config = home / "gitconfig"
    global_config.write_text("# deliberately empty test configuration\n")
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS",
                "GIT_TEST_ASSUME_DIFFERENT_OWNER", "SUDO_UID", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                "GIT_ALTERNATE_OBJECT_DIRECTORIES"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(global_config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_TEMPLATE_DIR", str(template))
    repo = tmp_path / "ComfyUI"
    repo.mkdir()
    subprocess.run([executable, "-C", str(repo), "init", "-q"], check=True, capture_output=True)
    subprocess.run([executable, "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                    "commit", "--allow-empty", "-qm", "initial"], check=True, capture_output=True)
    return executable, repo, global_config


def test_real_git_ownership_refusal_is_not_bypassed(tmp_path, caplog, monkeypatch):
    git = pytest.importorskip("git")
    executable, repo, config = isolated_real_repo(tmp_path, monkeypatch)
    before = config.read_bytes()
    # Git's own ownership-test mode triggers its genuine refusal without
    # changing OS ownership, writing a trust exception, or using a real repo.
    monkeypatch.setenv("GIT_TEST_ASSUME_DIFFERENT_OWNER", "1")
    denied = subprocess.run([executable, "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True)
    if denied.returncode == 0 or "detected dubious ownership" not in denied.stderr:
        pytest.skip("installed Git does not support the ownership-test mode")
    attempts, runs = [], []
    def real_repo(path):
        attempts.append(path)
        return git.Repo(path)
    with caplog.at_level(logging.INFO):
        core = detect(real_repo, repo, runs)
    # Direct subprocess calls in detect() are recorded only, never executed.
    after = subprocess.run([executable, "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True)
    assert after.returncode != 0
    assert "detected dubious ownership" in after.stderr
    assert config.read_bytes() == before
    assert runs == []
    assert len(attempts) == 1
    assert core.comfy_ui_commit_datetime == SENTINEL
    assert "Git reports dubious ownership" in caplog.text
    assert "git config --global" not in caplog.text


def test_real_detached_worktree_keeps_revision_log(tmp_path, caplog, monkeypatch):
    git = pytest.importorskip("git")
    executable, repo, config = isolated_real_repo(tmp_path, monkeypatch)
    before = config.read_bytes()
    linked = tmp_path / "linked"
    subprocess.run([executable, "-C", str(repo), "worktree", "add", "--detach", str(linked)], check=True, capture_output=True)
    assert (linked / ".git").is_file()
    runs = []
    with caplog.at_level(logging.INFO):
        core = detect(git.Repo, linked, runs)
    assert runs == []
    assert config.read_bytes() == before
    assert core.comfy_ui_revision == 1
    assert "*DETACHED" in caplog.text
    assert "UNKNOWN" not in caplog.text
    assert "safe.directory" not in caplog.text


def test_checkout_without_git_dir_keeps_the_not_a_repository_message(tmp_path, caplog):
    comfy_dir = tmp_path / "ComfyUI"
    comfy_dir.mkdir()
    runs = []
    with caplog.at_level(logging.INFO):
        detect(refusing_repo, comfy_dir, runs)
    assert "is not a Git repository" in caplog.text
    assert "safe.directory" not in caplog.text
    assert runs == []


@pytest.mark.parametrize("has_git", [False, True])
def test_notice_banner_escapes_the_checkout_path_in_the_hint(tmp_path, monkeypatch, has_git):
    """The notice HTML must not interpret characters from the checkout path."""
    comfy_dir = tmp_path / "ComfyUI&dev$sample`path`"
    comfy_dir.mkdir()
    if has_git:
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
    if has_git:
        assert "safe.directory" in result
        assert html.escape(str(comfy_dir)) in result
        assert str(comfy_dir) not in result
        assert "trust" in result
        assert "git config --global" not in result
    else:
        assert "Your ComfyUI isn't git repo." in result
        assert "safe.directory" not in result
