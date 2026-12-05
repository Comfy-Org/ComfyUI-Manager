"""normalize_to_github_id must survive URL shapes that are not a plain
https path.

A URL with a trailing '/' used to yield 'repo/' (the empty basename became
the repository), and an ssh origin on POSIX yielded 'ssh://git@github.com'
as the author — so a nodepack whose origin was cloned over SSH, or a
registry entry whose repository ends with '/', never matched its CNR entry
in repo_cnr_map and could not be resolved or updated by id.
"""

import importlib.util

import pytest

from manager_test_utils import GLOB_DIR


def _load_git_utils():
    spec = importlib.util.spec_from_file_location("_git_utils_under_test", GLOB_DIR / "git_utils.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def git_utils():
    return _load_git_utils()


def test_trailing_slash_keeps_the_repository_name(git_utils):
    assert git_utils.normalize_to_github_id("https://github.com/owner/repo/") == "owner/repo"
    assert git_utils.normalize_to_github_id("https://github.com/owner/repo.git/") == "owner/repo"


def test_ssh_origin_yields_owner_repo(git_utils):
    assert git_utils.normalize_to_github_id("ssh://git@github.com/owner/repo") == "owner/repo"


def test_scp_style_yields_owner_repo(git_utils):
    assert git_utils.normalize_to_github_id("git@github.com:owner/repo") == "owner/repo"


def test_plain_and_git_suffix_unchanged(git_utils):
    assert git_utils.normalize_to_github_id("https://github.com/owner/repo") == "owner/repo"
    assert git_utils.normalize_to_github_id("https://github.com/owner/repo.git") == "owner/repo"


def test_single_segment_falls_back_to_the_old_composition(git_utils):
    assert git_utils.normalize_to_github_id("https://github.com/repo") == "github.com/repo"


def test_non_github_url_is_not_normalized(git_utils):
    assert git_utils.normalize_to_github_id("https://gitlab.com/owner/repo") is None
