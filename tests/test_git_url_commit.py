import asyncio
import subprocess
from unittest.mock import AsyncMock, Mock

import pytest

from _install_flags_testutil import GIT_LOCATION, import_reader

HOST = 'git.example.invalid'
PREFIXES = [f'https://{HOST}/grp/', f'https://user:token@{HOST}/grp/', f'git@{HOST}:grp/', f'ssh://git@{HOST}/grp/']
REFS = [('zz-pack.git', 'tip'), ('zz-pack.git@{first}', 'first'), ('zz-pack.git@feature/x', 'branch')]


def git(path, *args):
    return subprocess.run(['git', '-c', 'user.name=test', '-c', 'user.email=test@example.invalid', *args],
                          cwd=path, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture(params=['glob', 'legacy'])
def core(request):
    return import_reader(request.param)


@pytest.fixture
def git_reads_the_folder_of_the_test_for_each_prefix(tmp_path, monkeypatch):
    for name in GIT_LOCATION:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('GIT_CONFIG_COUNT', str(len(PREFIXES)))
    for index, prefix in enumerate(PREFIXES):
        monkeypatch.setenv(f'GIT_CONFIG_KEY_{index}', f'url.{tmp_path}/grp/.insteadOf')
        monkeypatch.setenv(f'GIT_CONFIG_VALUE_{index}', prefix)


@pytest.fixture
def commits(tmp_path, git_reads_the_folder_of_the_test_for_each_prefix):
    origin = tmp_path / 'grp' / 'zz-pack.git'
    origin.mkdir(parents=True)
    git(origin, 'init', '-q', '-b', 'main')
    commits = {}
    for name, branch in (('first', None), ('tip', None), ('branch', 'feature/x')):
        if branch:
            git(origin, 'checkout', '-q', '-b', branch)
        (origin / '__init__.py').write_text(f'# {name}')
        git(origin, 'add', '.')
        git(origin, 'commit', '-q', '-m', name)
        commits[name] = git(origin, 'rev-parse', 'HEAD')
    git(origin, 'checkout', '-q', 'main')
    return commits


@pytest.fixture
def install(core, monkeypatch, tmp_path):
    nodes = tmp_path / 'custom_nodes'
    nodes.mkdir()
    monkeypatch.setattr(core, 'get_default_custom_nodes_path', lambda: str(nodes))
    monkeypatch.setattr(core, 'get_custom_nodes_paths', lambda: [str(nodes)])
    monkeypatch.setattr(core, 'execute_install_script', Mock(return_value=True))
    monkeypatch.setattr(core.unified_manager, 'reload', AsyncMock())
    monkeypatch.setattr(core.unified_manager, 'get_custom_nodes', AsyncMock(return_value={}))
    monkeypatch.setattr(core.unified_manager, 'get_cnr_by_repo', lambda url: None)

    def run(url, instant_execution=True):
        result = asyncio.run(core.gitclone_install(url, instant_execution=instant_execution, no_deps=True))
        return result.result, {path.name: git(path, 'rev-parse', 'HEAD') for path in nodes.iterdir()}

    return run


@pytest.mark.parametrize('prefix', PREFIXES)
@pytest.mark.parametrize('rest, wanted', REFS, ids=[wanted for _, wanted in REFS])
def test_git_url_is_installed_at_its_commit(install, commits, prefix, rest, wanted):
    assert install(prefix + rest.format(**commits)) == (True, {'zz-pack': commits[wanted]})


def test_clone_that_the_helper_script_makes_on_windows_is_at_the_commit(install, commits, core, monkeypatch, tmp_path):
    monkeypatch.setattr(core.platform, 'system', lambda: 'Windows')
    (tmp_path / 'folder_paths.py').write_text('')
    monkeypatch.setenv('COMFYUI_PATH', str(tmp_path))

    assert install(f'https://{HOST}/grp/zz-pack.git@{commits["first"]}', instant_execution=False) == (True, {'zz-pack': commits['first']})


def test_git_url_whose_commit_is_not_there_fails_and_leaves_no_clone(install, commits):
    assert install(f'https://{HOST}/grp/zz-pack.git@no-such-commit') == (False, {})


def test_clone_that_the_helper_script_makes_on_windows_is_removed_when_the_commit_is_not_there(install, commits, core, monkeypatch, tmp_path):
    monkeypatch.setattr(core.platform, 'system', lambda: 'Windows')
    (tmp_path / 'folder_paths.py').write_text('')
    monkeypatch.setenv('COMFYUI_PATH', str(tmp_path))

    assert install(f'https://{HOST}/grp/zz-pack.git@no-such-commit', instant_execution=False) == (False, {})


def test_user_of_a_git_url_with_no_path_is_not_a_commit(core):
    assert core.git_utils.extract_url_and_commit_id(f'https://user:token@{HOST}') == (f'https://user:token@{HOST}', '')


GITHUB = 'https://github.com/owner/repo'


@pytest.mark.parametrize('url, clone_url, repository', [
    ('git@gitlab.example.invalid:owner/repo.git', 'git@gitlab.example.invalid:owner/repo.git', 'git@gitlab.example.invalid:owner/repo.git'),
    ('git@gitlab.example.invalid:github/repo.git', 'git@gitlab.example.invalid:github/repo.git', 'git@gitlab.example.invalid:github/repo.git'),
    ('https://gitlab.example.invalid/owner/github-tools.git', 'https://gitlab.example.invalid/owner/github-tools.git', 'https://gitlab.example.invalid/owner/github-tools.git'),
    ('https://github-bot:token@gitlab.example.invalid/owner/repo.git', 'https://github-bot:token@gitlab.example.invalid/owner/repo.git', 'https://github-bot:token@gitlab.example.invalid/owner/repo.git'),
    ('https://user:token@github.com/owner/repo.git', GITHUB, GITHUB),
    ('https://github.com/owner/repo.git', GITHUB, GITHUB),
    ('https://GitHub.com/owner/repo.git', GITHUB, GITHUB),
    ('git@github.com:owner/repo.git', GITHUB, GITHUB),
    ('git@GitHub.com:owner/repo.git', GITHUB, GITHUB),
    ('ssh://git@github.com/owner/repo.git', GITHUB, GITHUB),
    ('owner/repo', GITHUB, GITHUB),
])
def test_only_a_url_of_a_github_host_is_a_github_repository(core, monkeypatch, url, clone_url, repository):
    monkeypatch.setattr(core.git_utils, 'GITHUB_ENDPOINT', None)

    assert (core.git_utils.get_url_for_clone(url), core.git_utils.normalize_url(url)) == (clone_url, repository)
