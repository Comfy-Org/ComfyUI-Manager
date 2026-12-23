import asyncio
import logging
import os
import re
import stat
import subprocess
import sys
import traceback
from types import SimpleNamespace

import pytest

from _install_flags_testutil import GIT_LOCATION
from test_check_update_server import ended
from legacy_html_testutil import generated_models
from test_glob_comfyui_fetch import handler
from test_invalid_installation import core, custom_nodes  # noqa: F401 -- fixtures

pytest.importorskip('pygit2')

TESTS = os.path.dirname(__file__)
FAILED = "An error occurred while updating 'zz-pack'."
GIVEN_BACK = {'file': 'VERSION = 1\nMINE = True\n', 'commit': 'version 1', 'stashes': ['On main: older work']}
PULL_OF_THE_GLOB_CORE = '''
import sys
sys.path.insert(0, sys.argv[1])
from _install_flags_testutil import import_reader
core = import_reader('glob')
assert sys.modules[core.open_repo.__module__].USE_PYGIT2
core.git_pull(sys.argv[2])
'''


def git(path, *args):
    return subprocess.run(['git', *args], cwd=path, check=True, capture_output=True, text=True).stdout


@pytest.fixture(autouse=True)
def git_of_the_case(monkeypatch, tmp_path):
    for name in (*GIT_LOCATION, 'CM_USE_PYGIT2'):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / 'gitconfig').write_text('[user]\n\tname = t\n\temail = t@example.invalid\n[protocol "file"]\n\tallow = always\n', encoding='utf-8')
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', str(tmp_path / 'gitconfig'))
    (tmp_path / 'folder_paths.py').touch()
    monkeypatch.setenv('COMFYUI_PATH', str(tmp_path))


@pytest.fixture(params=['in the server process', 'in the git helper', 'in the git helper with pygit2'])
def where(request, core, monkeypatch):  # noqa: F811
    if request.param != 'in the server process':
        monkeypatch.setattr(core.platform, 'system', lambda: 'Windows')
    if request.param == 'in the git helper with pygit2':
        monkeypatch.setenv('CM_USE_PYGIT2', '1')


def origin(tmp_path, name='zz-pack', commits=2):
    path = tmp_path / 'origins' / name
    path.mkdir(parents=True)
    git(path, 'init', '-q', '-b', 'main')
    for version in range(1, commits + 1):
        (path / '__init__.py').write_text(f'VERSION = {version}\n')
        git(path, 'add', '.')
        git(path, 'commit', '-q', '-m', f'version {version}')
    return path


def a_clone(folder, upstream, commits_behind=1):
    git(folder, 'clone', '-q', upstream.as_posix(), upstream.name)
    git(folder / upstream.name, 'reset', '-q', '--hard', f'HEAD~{commits_behind}')
    return folder / upstream.name


def an_older_stash_of_the_user(pack):
    (pack / '__init__.py').write_text('OLDER = True\n')
    git(pack, 'stash', 'push', '-q', '-m', 'older work')


def before_the_pull(pack, upstream):
    git(pack, 'branch', '--unset-upstream')


def in_the_pull(pack, upstream):
    (upstream / 'data').mkdir()
    (upstream / 'data/table.txt').write_text('1\n')
    git(upstream, 'add', '.')
    git(upstream, 'commit', '-q', '-m', 'version 3')
    (pack / 'data').mkdir()
    (pack / 'data').chmod(stat.S_IRUSR | stat.S_IXUSR)
    try:
        (pack / 'data/probe').touch()
    except PermissionError:
        return
    pytest.skip('a folder can be written here whatever its mode, as by root or on Windows')


def after_the_pull(pack, upstream):
    (upstream / '.gitmodules').write_text(f'[submodule "library"]\n\tpath = library\n\turl = {(upstream.parent / "gone").as_posix()}\n')
    git(upstream, 'add', '.gitmodules')
    git(upstream, 'update-index', '--add', '--cacheinfo', '160000,' + git(upstream, 'rev-parse', 'HEAD').strip() + ',library')
    git(upstream, 'commit', '-q', '-m', 'a library that cannot be cloned')


FAILS = pytest.mark.parametrize('fails', [before_the_pull, in_the_pull, after_the_pull])


def a_changed_clone_whose_update_fails(folder, tmp_path, fails):
    upstream = origin(tmp_path)
    pack = a_clone(folder, upstream)
    fails(pack, upstream)
    an_older_stash_of_the_user(pack)
    (pack / '__init__.py').write_text('VERSION = 1\nMINE = True\n')
    return pack


def update(core, monkeypatch, pack):  # noqa: F811
    asyncio.run(core.unified_manager.reload('cache'))
    if core.__name__ == 'comfyui_manager.legacy.manager_core':
        return ended(core, monkeypatch, ('update', ('row', pack.name, 'unknown')))['row'][0]
    models = generated_models(monkeypatch)
    do_update = handler('do_update', {
        'logging': logging, 'traceback': traceback, 'os': os, 'core': core, 'manager_util': SimpleNamespace(clear_pip_cache=lambda: None),
        'OperationResult': models.OperationResult, 'UpdatePackParams': models.UpdatePackParams,
    })
    return asyncio.run(do_update(models.UpdatePackParams(node_name=pack.name, node_ver='unknown')))['msg']


def pull_of_the_glob_core_with_pygit2(pack):
    return subprocess.run([sys.executable, '-c', PULL_OF_THE_GLOB_CORE, TESTS, str(pack)], env={**os.environ, 'CM_USE_PYGIT2': '1'},
                          capture_output=True, text=True)


def seen(pack):
    return {'file': (pack / '__init__.py').read_text(), 'commit': git(pack, 'log', '-1', '--format=%s').strip(),
            'stashes': [re.sub(' [0-9a-f]{7,} ', ' ', stash) for stash in git(pack, 'stash', 'list', '--format=%gs').splitlines()]}


@FAILS
def test_an_update_that_fails_gives_the_local_changes_back(core, where, custom_nodes, tmp_path, monkeypatch, fails):  # noqa: F811
    pack = a_changed_clone_whose_update_fails(custom_nodes, tmp_path, fails)

    assert update(core, monkeypatch, pack) == FAILED
    assert seen(pack) == GIVEN_BACK


@FAILS
def test_a_pull_of_the_glob_core_with_pygit2_that_fails_gives_the_local_changes_back(tmp_path, fails):
    pack = a_changed_clone_whose_update_fails(tmp_path, tmp_path, fails)

    assert pull_of_the_glob_core_with_pygit2(pack).returncode == 1
    assert seen(pack) == GIVEN_BACK


def a_clone_whose_pull_stops_halfway(folder, tmp_path, changed):
    upstream = origin(tmp_path)
    pack = a_clone(folder, upstream)
    (upstream / '__init__.py').write_text('VERSION = 3\n')
    for added in ('data/table.txt', 'extra/deep/module.py'):
        (upstream / added).parent.mkdir(parents=True)
        (upstream / added).write_text('NEW = True\n')
    git(upstream, 'add', '.')
    git(upstream, 'commit', '-q', '-m', 'version 3')
    (pack / 'data').mkdir()
    (pack / 'data').chmod(stat.S_IRUSR | stat.S_IXUSR)
    try:
        (pack / 'data/probe').touch()
    except PermissionError:
        pass
    else:
        pytest.skip('a folder can be written here whatever its mode, as by root or on Windows')
    (pack / 'notes.txt').write_text('of the user\n')
    if changed:
        (pack / '__init__.py').write_text('VERSION = 1\nMINE = True\n')
    return pack


def as_it_was(pack, changed):
    return ({**seen(pack), 'on disk': sorted(p.relative_to(pack).as_posix() for p in pack.rglob('*') if '.git' not in p.parts)},
            {'file': 'VERSION = 1\nMINE = True\n' if changed else 'VERSION = 1\n', 'commit': 'version 1', 'stashes': [],
             'on disk': ['__init__.py', 'data', 'notes.txt']})


CHANGED = pytest.mark.parametrize('changed', [True, False], ids=['a nodepack with local changes', 'a nodepack without local changes'])


@CHANGED
def test_a_pull_that_stops_halfway_leaves_the_files_as_they_were(core, where, custom_nodes, tmp_path, monkeypatch, changed):  # noqa: F811
    pack = a_clone_whose_pull_stops_halfway(custom_nodes, tmp_path, changed)

    assert update(core, monkeypatch, pack) == FAILED
    now, before = as_it_was(pack, changed)
    assert now == before


@CHANGED
def test_a_pull_of_the_glob_core_with_pygit2_that_stops_halfway_leaves_the_files_as_they_were(tmp_path, changed):
    pack = a_clone_whose_pull_stops_halfway(tmp_path, tmp_path, changed)

    assert pull_of_the_glob_core_with_pygit2(pack).returncode == 1
    now, before = as_it_was(pack, changed)
    assert now == before


def a_clone_with_a_staged_change_whose_update_fails(folder, tmp_path):
    upstream = origin(tmp_path)
    pack = a_clone(folder, upstream)
    before_the_pull(pack, upstream)
    (pack / '__init__.py').write_text('VERSION = 1\nSTAGED = True\n')
    git(pack, 'add', '__init__.py')
    (pack / '__init__.py').write_text('VERSION = 1\nMINE = True\n')
    return pack


STAGED_GIVEN_BACK = {'file': 'VERSION = 1\nMINE = True\n', 'staged': 'VERSION = 1\nSTAGED = True\n', 'stashes': []}


def test_a_failed_update_gives_back_a_staged_change_as_staged(core, where, custom_nodes, tmp_path, monkeypatch):  # noqa: F811
    pack = a_clone_with_a_staged_change_whose_update_fails(custom_nodes, tmp_path)

    assert update(core, monkeypatch, pack) == FAILED
    assert {**seen(pack), 'staged': git(pack, 'show', ':__init__.py')} == {**STAGED_GIVEN_BACK, 'commit': 'version 1'}


def test_a_failed_pull_of_the_glob_core_with_pygit2_gives_back_a_staged_change_as_staged(tmp_path):
    pack = a_clone_with_a_staged_change_whose_update_fails(tmp_path, tmp_path)

    assert pull_of_the_glob_core_with_pygit2(pack).returncode == 1
    assert {**seen(pack), 'staged': git(pack, 'show', ':__init__.py')} == {**STAGED_GIVEN_BACK, 'commit': 'version 1'}


def test_an_update_that_succeeds_leaves_the_local_changes_in_the_stash(core, where, custom_nodes, tmp_path, monkeypatch):  # noqa: F811
    pack = a_clone(custom_nodes, origin(tmp_path))
    (pack / '__init__.py').write_text('VERSION = 1\nMINE = True\n')

    assert update(core, monkeypatch, pack) == 'success'
    assert seen(pack) == {'file': 'VERSION = 2\n', 'commit': 'version 2', 'stashes': ['WIP on main: version 1']}


def test_a_pull_of_the_glob_core_with_pygit2_that_succeeds_leaves_the_local_changes_in_the_stash(tmp_path):
    pack = a_clone(tmp_path, origin(tmp_path))
    (pack / '__init__.py').write_text('VERSION = 1\nMINE = True\n')

    pulled = pull_of_the_glob_core_with_pygit2(pack)

    assert pulled.returncode == 0, pulled.stderr
    assert seen(pack) == {'file': 'VERSION = 2\n', 'commit': 'version 2', 'stashes': ['WIP on main: version 1']}


def test_an_update_with_nothing_to_do_leaves_the_local_changes_in_the_file(core, custom_nodes, tmp_path, monkeypatch):  # noqa: F811
    pack = a_clone(custom_nodes, origin(tmp_path), commits_behind=0)
    (pack / '__init__.py').write_text('VERSION = 2\nMINE = True\n')

    assert update(core, monkeypatch, pack) == 'skip'
    assert seen(pack) == {'file': 'VERSION = 2\nMINE = True\n', 'commit': 'version 2', 'stashes': []}


def a_clone_with_an_older_stash_whose_update_fails(folder, tmp_path, only_a_submodule_changed):
    library, upstream = origin(tmp_path, 'zz-library'), origin(tmp_path, commits=1)
    git(upstream, 'submodule', 'add', '-q', library.as_posix(), 'library')
    git(upstream, 'commit', '-q', '-m', 'a library')
    git(folder, 'clone', '-q', '--recursive', upstream.as_posix(), 'zz-pack')
    pack = folder / 'zz-pack'
    (upstream / '__init__.py').write_text('VERSION = 2\n')
    git(upstream, 'commit', '-q', '-a', '-m', 'version 2')
    git(pack, 'branch', '--unset-upstream')
    an_older_stash_of_the_user(pack)
    if only_a_submodule_changed:
        git(pack / 'library', 'checkout', '-q', 'HEAD~1')
    return pack


ONLY_A_SUBMODULE_CHANGED = pytest.mark.parametrize('only_a_submodule_changed', [False, True],
                                                   ids=['a clean nodepack', 'a nodepack whose only change is the commit of a submodule'])
OLDER_STASH_ALONE = {'file': 'VERSION = 1\n', 'commit': 'a library', 'stashes': ['On main: older work']}


@ONLY_A_SUBMODULE_CHANGED
def test_a_failed_update_that_stashed_nothing_leaves_an_older_stash_of_the_user_alone(
        core, where, custom_nodes, tmp_path, monkeypatch, only_a_submodule_changed):  # noqa: F811
    pack = a_clone_with_an_older_stash_whose_update_fails(custom_nodes, tmp_path, only_a_submodule_changed)

    assert update(core, monkeypatch, pack) == FAILED
    assert seen(pack) == OLDER_STASH_ALONE


@ONLY_A_SUBMODULE_CHANGED
def test_a_failed_pull_of_the_glob_core_with_pygit2_that_stashed_nothing_leaves_an_older_stash_of_the_user_alone(tmp_path, only_a_submodule_changed):
    pack = a_clone_with_an_older_stash_whose_update_fails(tmp_path, tmp_path, only_a_submodule_changed)

    assert pull_of_the_glob_core_with_pygit2(pack).returncode == 1
    assert seen(pack) == OLDER_STASH_ALONE


def a_detached_clone_whose_change_does_not_fit_its_branch(folder, tmp_path):
    pack = a_clone(folder, origin(tmp_path), commits_behind=0)
    git(pack, 'checkout', '-q', '--detach', 'HEAD~1')
    git(pack, 'branch', '--unset-upstream', 'main')
    (pack / '__init__.py').write_text('MINE = True\n')
    return pack


IN_THE_STASH = {'file': 'VERSION = 2\n', 'commit': 'version 2', 'stashes': ['WIP on (no branch): version 1']}


def test_local_changes_that_cannot_be_given_back_stay_in_the_stash_and_the_failure_says_so(core, where, custom_nodes, tmp_path, capfd):  # noqa: F811
    pack = a_detached_clone_whose_change_does_not_fit_its_branch(custom_nodes, tmp_path)

    with pytest.raises(Exception) as failure:
        core.git_pull(str(pack))

    assert f"The local changes are in the git stash of '{pack}'" in str(failure.value) + capfd.readouterr().out
    assert seen(pack) == IN_THE_STASH


def test_local_changes_that_the_glob_core_cannot_give_back_with_pygit2_stay_in_the_stash_and_the_failure_says_so(tmp_path):
    pack = a_detached_clone_whose_change_does_not_fit_its_branch(tmp_path, tmp_path)

    pulled = pull_of_the_glob_core_with_pygit2(pack)

    assert pulled.returncode == 1
    assert pulled.stderr.strip().endswith(f" / The local changes are in the git stash of '{pack}'")
    assert seen(pack) == IN_THE_STASH
