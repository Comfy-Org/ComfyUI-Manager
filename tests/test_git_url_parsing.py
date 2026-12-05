"""Git URL parsing must not read the user's '@' as a commit ref.

`extract_url_and_commit_id` split at the last '@' of the whole string, so an
install via 'git@github.com:owner/repo' extracted 'github.com:owner/repo' as
the commit id and cloned the url 'git' (issue #3627). The '@' of a user in
the authority is not a ref; the ref convention lives in the URL's path.
"""

import ast
import os
import re
from urllib.parse import urlparse, urlunparse

import pytest

from manager_test_utils import GLOB_DIR


@pytest.fixture
def funcs():
    """Compile the URL helpers from the real manager_core source."""
    path = GLOB_DIR / "manager_core.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = {"extract_url_and_commit_id", "git_repo_name", "is_valid_url"}
    functions = [node for node in tree.body
                 if isinstance(node, ast.FunctionDef) and node.name in names]
    assert len(functions) == len(names), "url helpers not found in manager_core"
    namespace = {"os": os, "re": re, "urlparse": urlparse, "urlunparse": urlunparse}
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(path), "exec"), namespace)
    return namespace


def test_scp_style_url_is_not_split(funcs):
    assert funcs["extract_url_and_commit_id"]("git@github.com:owner/repo") == ("git@github.com:owner/repo", "")


def test_scp_style_path_ref_is_split(funcs):
    """A pinned scp-style install keeps its ref, and the URL loses only it."""
    assert funcs["extract_url_and_commit_id"]("git@github.com:owner/repo@abc123") == (
        "git@github.com:owner/repo", "abc123")
    assert funcs["extract_url_and_commit_id"]("git@github.com:owner/repo@v1.0") == (
        "git@github.com:owner/repo", "v1.0")


def test_https_user_at_host_is_not_split(funcs):
    url = "https://user@github.com/owner/repo"
    assert funcs["extract_url_and_commit_id"](url) == (url, "")


def test_https_path_ref_is_split(funcs):
    assert funcs["extract_url_and_commit_id"]("https://github.com/owner/repo@abc123") == (
        "https://github.com/owner/repo", "abc123")
    assert funcs["extract_url_and_commit_id"]("https://github.com/owner/repo@v1.0") == (
        "https://github.com/owner/repo", "v1.0")


def test_plain_url_is_unchanged(funcs):
    url = "https://github.com/owner/repo"
    assert funcs["extract_url_and_commit_id"](url) == (url, "")


def test_scp_style_repo_name(funcs):
    assert funcs["git_repo_name"]("git@github.com:owner/repo") == "repo"


def test_https_repo_name(funcs):
    assert funcs["git_repo_name"]("https://github.com/owner/repo") == "repo"
    assert funcs["git_repo_name"]("https://github.com/owner/repo.git") == "repo"
    assert funcs["git_repo_name"]("https://github.com/owner/repo/") == "repo"


def test_scp_style_url_is_valid(funcs):
    assert funcs["is_valid_url"]("git@github.com:owner/repo") is True
