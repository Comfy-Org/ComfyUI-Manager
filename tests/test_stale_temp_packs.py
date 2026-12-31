"""A temporary pack that a fetch left in a clone is removed: at once when a fetch of the Manager fails, and by the next fetch of
the clone or the next start when the process of the fetch ended.
"""
import ast
import contextlib
import json
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import git as gitpython
import pytest

from _install_flags_testutil import import_reader
import test_legacy_failure_answers as legacy_server
from test_git_compat import COMPAT_DIR, _run_snippet

PRESTARTUP = Path(COMPAT_DIR).parent / 'prestartup_script.py'
LEGACY = Path(COMPAT_DIR).parent / 'legacy'
HOURS = 3600

FETCH_THAT_DIES = """
import os, sys, pygit2
class Dies(pygit2.RemoteCallbacks):
    def transfer_progress(self, stats):
        if stats.received_objects:
            os._exit(9)
pygit2.Repository(sys.argv[1]).remotes['origin'].fetch(callbacks=Dies())
"""

ORIGIN_THAT_STOPS = """
import subprocess, sys
answering = subprocess.Popen(['git', 'upload-pack', sys.argv[1]], stdout=subprocess.PIPE)
sent = 0
while sent < 300_000:
    answer = answering.stdout.read1(65536)
    sys.stdout.buffer.write(answer)
    sys.stdout.buffer.flush()
    sent += len(answer)
answering.kill()
"""

ORIGIN_THAT_ANSWERS_WHILE_ANOTHER_FETCH_BEGINS = """
import subprocess, sys
subprocess.run([sys.executable, sys.argv[1], sys.argv[2]])
sys.exit(subprocess.run(['git', 'upload-pack', sys.argv[3]]).returncode)
"""

ORIGIN_THAT_ANSWERS_SLOWLY = """
import subprocess, sys, time
answering = subprocess.Popen(['git', 'upload-pack', sys.argv[1]], stdout=subprocess.PIPE)
while answer := answering.stdout.read1(65536):
    sys.stdout.buffer.write(answer)
    sys.stdout.buffer.flush()
    time.sleep(0.25)
"""

FETCH_OF_ANOTHER_PROCESS = """
import subprocess, sys
clone, upload_pack, how_it_ended = sys.argv[1:]
ended = subprocess.run(['git', 'fetch', '--upload-pack', upload_pack, 'origin'], cwd=clone, capture_output=True, text=True)
open(how_it_ended, 'w').write(f'exit {ended.returncode}: {ended.stderr}')
"""

ORIGIN_THAT_STOPS_WHILE_ANOTHER_FETCH_RUNS = """
import os, subprocess, sys, time
other, clone, slowly, ended, repository = sys.argv[1:]
subprocess.Popen([sys.executable, other, clone, slowly, ended], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
while not any(name.startswith('tmp_pack_') for name in os.listdir(os.path.join(clone, '.git', 'objects', 'pack'))) and not os.path.exists(ended):
    time.sleep(0.05)
answering = subprocess.Popen(['git', 'upload-pack', repository], stdout=subprocess.PIPE)
sent = 0
while sent < 300_000:
    answer = answering.stdout.read1(65536)
    sys.stdout.buffer.write(answer)
    sys.stdout.buffer.flush()
    sent += len(answer)
answering.kill()
"""

FETCH = """
open_repo(REPO_PATH).get_remote('origin').fetch()
print(json.dumps({}))
"""

REMOVE = {
    'the next fetch, GitPython backend': (FETCH, False),
    'the next fetch, pygit2 backend': (FETCH, True),
    'the next start': ("""
import git_compat
print(json.dumps({'removed': git_compat.remove_stale_temp_packs(json.loads(os.environ['FOLDERS']))}))
""", False),
}

FETCHES_OF_GITPYTHON = [
    "repo.get_remote('origin').fetch()",
    "repo.get_remote('origin').pull()",
    "repo.list_remotes()[0].fetch()",
    "repo.fetch_remote_by_index(0)",
    "repo.pull_remote_by_index(0)",
    "repo.pull_ff_only()",
]

FETCHES_OF_THE_LEGACY_CORE = [
    pytest.param(lambda repo: repo.remote('origin').fetch()[0].commit.hexsha, id="repo.remote('origin').fetch()"),
    pytest.param(lambda repo: repo.remote('origin').pull()[0].commit.hexsha, id="repo.remote('origin').pull()"),
    pytest.param(lambda repo: repo.remotes['origin'].pull()[0].commit.hexsha, id="repo.remotes['origin'].pull()"),
    pytest.param(lambda repo: repo.git.pull('--ff-only'), id="repo.git.pull('--ff-only')"),
]

RUNS_GIT_IN_ANOTHER_PROCESS_ON_WINDOWS = pytest.mark.skipif(platform.system() == 'Windows', reason='on Windows the legacy core runs this git in another process, git_helper.py')

UPDATES_OF_THE_LEGACY_CORE = [
    pytest.param(lambda core, path: core.git_repo_update_check_with(str(path)), id='git_repo_update_check_with', marks=RUNS_GIT_IN_ANOTHER_PROCESS_ON_WINDOWS),
    pytest.param(lambda core, path: core.update_path(str(path)), id='update_path'),
    pytest.param(lambda core, path: core.update_to_stable_comfyui(str(path)), id='update_to_stable_comfyui'),
    pytest.param(lambda core, path: core.git_pull(str(path)), id='git_pull', marks=RUNS_GIT_IN_ANOTHER_PROCESS_ON_WINDOWS),
    pytest.param(lambda core, path: core.unified_manager.repo_update(str(path)), id='UnifiedManager.repo_update'),
    pytest.param(lambda core, path: core.switch_comfyui('nightly'), id="switch_comfyui('nightly')"),
]

UPDATES_OF_SUBMODULES_OF_THE_LEGACY_CORE = [
    pytest.param(lambda core, path, commit: core.git_pull(str(path)), id='git_pull', marks=RUNS_GIT_IN_ANOTHER_PROCESS_ON_WINDOWS),
    pytest.param(lambda core, path, commit: core.repo_switch_commit(str(path), commit), id='repo_switch_commit'),
]

FETCH_THAT_FAILS = """
repo = open_repo(REPO_PATH)
try:
    {fetch}
    failed = None
except GitCommandError as e:
    failed = str(e)
print(json.dumps({{'failed': failed}}))
"""


def git(cwd, *args):
    return subprocess.run(['git', '-c', 'protocol.file.allow=always', *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def origin(tmp_path):
    """A repository whose second commit has a pack to transfer: its path, and a function that pushes that commit to it."""
    source = tmp_path / 'source'
    source.mkdir()
    git(source, 'init', '-b', 'master')
    git(source, 'config', 'user.email', 'test@example.invalid')
    git(source, 'config', 'user.name', 'Test')
    (source / 'one.txt').write_text('one')
    git(source, 'add', '.')
    git(source, 'commit', '-m', 'one')
    git(tmp_path, 'clone', '--bare', str(source), 'origin.git')

    def move_on():
        for name in ('a', 'b', 'c', 'd'):
            (source / f'{name}.bin').write_bytes(os.urandom(300_000))
        for number in range(120):  # git keeps what it fetches as a pack from 100 objects on, and unpacks less
            (source / f'{number}.txt').write_text(f'file {number}')
        git(source, 'add', '.')
        git(source, 'commit', '-m', 'two')
        git(source, 'push', str(tmp_path / 'origin.git'), 'master')
        return git(source, 'rev-parse', 'HEAD')

    return tmp_path / 'origin.git', move_on


@pytest.fixture
def clone(origin, tmp_path):
    """A clone that is one commit behind its origin, so a fetch has a pack to write: its path, and the commit origin is at."""
    origin_path, move_on = origin
    git(tmp_path, 'clone', str(origin_path), 'clone')
    return tmp_path / 'clone', move_on()


@pytest.fixture
def origin_that_stops(tmp_path):
    """The value of `remote.origin.uploadpack` with which a fetch of git fails in the middle of the pack."""
    script = tmp_path / 'origin_that_stops.py'
    script.write_text(ORIGIN_THAT_STOPS)
    return f'"{Path(sys.executable).as_posix()}" "{script.as_posix()}"'


def temp_packs(folder):
    """The temporary packs anywhere under the folder."""
    return sorted(p.name for p in Path(folder).rglob('pack/*') if p.name.startswith(('tmp_pack_', 'pack_git2_')))


def aged(left, age):
    """The one temporary pack, as last written `age` seconds ago: its path."""
    assert len(left) == 1 and left[0].parent.name == 'pack', left
    written = time.time() - age
    os.utime(left[0], (written, written))
    return left[0]


def left_by_a_fetch_that_died(clone_path, age, under=None):
    """The temporary pack that a fetch of libgit2 leaves when its process ends in the middle."""
    died = subprocess.run([sys.executable, '-c', FETCH_THAT_DIES, str(clone_path)], capture_output=True, text=True)
    assert died.returncode == 9, died.stderr
    return aged(list(Path(under or clone_path).rglob('pack_git2_*')), age)


@pytest.fixture(params=['a fetch of libgit2 whose process ended', 'a fetch of git that failed'])
def left_by(request, origin_that_stops):
    """Leave the temporary pack of such a fetch in the clone."""
    def leave(clone_path, age):
        if 'libgit2' in request.param:
            return left_by_a_fetch_that_died(clone_path, age)
        failed = subprocess.run(['git', '-c', f'remote.origin.uploadpack={origin_that_stops}', 'fetch', 'origin'], cwd=clone_path, capture_output=True, text=True)
        assert failed.returncode == 128, failed.stderr
        return aged(list(Path(clone_path).rglob('tmp_pack_*')), age)

    return leave


@pytest.fixture(params=list(REMOVE))
def remove(request, monkeypatch):
    """Fetch the clone through the Manager, or run over the folders what a start runs."""
    def run(clone_path, folders=None):
        monkeypatch.setenv('FOLDERS', json.dumps([str(folder) for folder in folders or [clone_path]]))
        snippet, use_pygit2 = REMOVE[request.param]
        return _run_snippet(snippet, str(clone_path), use_pygit2=use_pygit2)

    return run


def test_the_pack_of_a_fetch_that_is_over_is_removed(clone, left_by, remove):
    clone_path, head_of_origin = clone
    left_by(clone_path, age=2 * HOURS)

    remove(clone_path)

    assert temp_packs(clone_path) == []
    assert 'garbage: 0' in git(clone_path, 'count-objects', '-v')
    git(clone_path, 'fetch', 'origin')
    assert git(clone_path, 'rev-parse', 'origin/master') == head_of_origin


def test_a_pack_that_another_fetch_may_still_be_writing_stays(clone, left_by, remove):
    clone_path, _ = clone
    being_written = left_by(clone_path, age=60)

    remove(clone_path)

    assert temp_packs(clone_path) == [being_written.name]


def test_only_the_temporary_packs_are_removed(clone, remove):
    clone_path, _ = clone
    pack_folder = left_by_a_fetch_that_died(clone_path, age=2 * HOURS).parent
    long_ago = time.time() - 2 * HOURS
    others = ['pack-0123456789abcdef0123456789abcdef01234567.keep', 'multi-pack-index']
    for name in others:
        (pack_folder / name).write_bytes(b'')
        os.utime(pack_folder / name, (long_ago, long_ago))
    packs_before = {p.name for p in pack_folder.iterdir() if p.name.startswith('pack-')}

    remove(clone_path)

    assert temp_packs(clone_path) == []
    assert packs_before | set(others) <= {p.name for p in pack_folder.iterdir()}


def test_a_file_that_cannot_be_removed_does_not_keep_the_others(clone, remove):
    clone_path, _ = clone
    left = left_by_a_fetch_that_died(clone_path, age=2 * HOURS)
    for number in range(8):
        shutil.copy2(left, left.with_name(f'pack_git2_{number:016x}'))
    folder_that_unlink_refuses = left.with_name('pack_git2_7fffffffffffffff')
    folder_that_unlink_refuses.mkdir()
    os.utime(folder_that_unlink_refuses, (time.time() - 2 * HOURS,) * 2)

    remove(clone_path)

    assert temp_packs(clone_path) == [folder_that_unlink_refuses.name]


@pytest.fixture
def clone_with_a_submodule(origin, tmp_path):
    """A clone with the origin as its submodule `inner`, which is one commit behind: its path, and the commit origin is at."""
    origin_path, move_on = origin
    git(tmp_path, 'clone', str(origin_path), 'outer')
    outer = tmp_path / 'outer'
    git(outer, 'config', 'user.email', 'test@example.invalid')
    git(outer, 'config', 'user.name', 'Test')
    git(outer, 'submodule', 'add', str(origin_path), 'inner')
    git(outer, 'commit', '-m', 'with a submodule')
    return outer, move_on()


@pytest.mark.parametrize('kind', ['a submodule', 'a linked worktree'])
def test_a_clone_whose_git_folder_is_elsewhere_is_cleaned_too(origin, tmp_path, kind, remove, request):
    if kind == 'a submodule':
        clone_path = request.getfixturevalue('clone_with_a_submodule')[0] / 'inner'
    else:
        origin_path, move_on = origin
        git(tmp_path, 'clone', str(origin_path), 'main-clone')
        git(tmp_path / 'main-clone', 'worktree', 'add', '-b', 'other', str(tmp_path / 'worktree'))
        clone_path = tmp_path / 'worktree'
        move_on()
    assert (clone_path / '.git').is_file()
    left_by_a_fetch_that_died(clone_path, age=2 * HOURS, under=tmp_path)

    remove(clone_path)

    assert temp_packs(tmp_path) == []


def test_the_submodules_of_a_clone_are_cleaned_with_it(clone_with_a_submodule, remove):
    outer, _ = clone_with_a_submodule
    left_by_a_fetch_that_died(outer / 'inner', age=2 * HOURS, under=outer)

    remove(outer)

    assert temp_packs(outer) == []


@pytest.fixture
def clone_whose_origin_stops(clone, origin_that_stops):
    """The clone, whose fetches fail in the middle of the pack, and a function that lets them succeed again and tells the commit origin is at."""
    clone_path, head_of_origin = clone
    git(clone_path, 'config', 'remote.origin.uploadpack', origin_that_stops)

    def answer_again():
        git(clone_path, 'config', '--unset', 'remote.origin.uploadpack')
        return head_of_origin

    return clone_path, answer_again


@pytest.mark.parametrize('fetch', FETCHES_OF_GITPYTHON)
def test_a_fetch_of_the_manager_that_fails_leaves_no_pack(clone_whose_origin_stops, fetch):
    clone_path, answer_again = clone_whose_origin_stops

    result = _run_snippet(FETCH_THAT_FAILS.format(fetch=fetch), str(clone_path), use_pygit2=False)

    assert result['failed'], 'the fetch was to fail in the middle of the pack'
    assert temp_packs(clone_path) == []
    assert 'garbage: 0' in git(clone_path, 'count-objects', '-v')
    head_of_origin = answer_again()
    git(clone_path, 'fetch', 'origin')
    assert git(clone_path, 'rev-parse', 'origin/master') == head_of_origin


def test_a_fetch_of_a_commit_that_fails_leaves_no_pack(clone, clone_whose_origin_stops):
    clone_path, commit_of_origin = clone

    result = _run_snippet(FETCH_THAT_FAILS.format(fetch=f'repo.fetch_commit({commit_of_origin!r})'), str(clone_path), use_pygit2=False)

    assert result['failed'], 'the fetch was to fail in the middle of the pack'
    assert temp_packs(clone_path) == []


@pytest.fixture
def clone_whose_submodule_origin_stops(clone_with_a_submodule, origin_that_stops, monkeypatch):
    """The clone with a submodule, whose update fetches a commit for it and fails in the middle of the pack, and a function that lets it
    succeed again and tells that commit."""
    outer, head_of_origin = clone_with_a_submodule
    inner_at_a_commit_it_has_yet_to_fetch = f'160000,{head_of_origin},inner'
    git(outer, 'update-index', '--cacheinfo', inner_at_a_commit_it_has_yet_to_fetch)
    git(outer / 'inner', 'config', 'remote.origin.uploadpack', origin_that_stops)
    for name, value in (('COUNT', '1'), ('KEY_0', 'protocol.file.allow'), ('VALUE_0', 'always')):  # git fetches a submodule from a folder only when it is told so
        monkeypatch.setenv(f'GIT_CONFIG_{name}', value)

    def answer_again():
        git(outer / 'inner', 'config', '--unset', 'remote.origin.uploadpack')
        return head_of_origin

    return outer, answer_again


def test_an_update_of_the_submodules_that_fails_leaves_no_pack(clone_whose_submodule_origin_stops):
    outer, _ = clone_whose_submodule_origin_stops

    result = _run_snippet(FETCH_THAT_FAILS.format(fetch='repo.submodule_update()'), str(outer), use_pygit2=False)

    assert 'early EOF' in result['failed'] or 'index-pack' in result['failed'], result['failed']
    assert temp_packs(outer) == []


def test_a_fetch_that_fails_leaves_the_pack_another_fetch_may_still_be_writing(clone_whose_origin_stops):
    clone_path, _ = clone_whose_origin_stops
    being_written = left_by_a_fetch_that_died(clone_path, age=60)

    result = _run_snippet(FETCH_THAT_FAILS.format(fetch=FETCHES_OF_GITPYTHON[0]), str(clone_path), use_pygit2=False)

    assert result['failed']
    assert temp_packs(clone_path) == [being_written.name]


def test_a_fetch_that_fails_leaves_the_pack_of_a_fetch_that_began_meanwhile_and_writes_on(clone, tmp_path):
    clone_path, head_of_origin = clone
    scripts = {}
    for name, script in (('other', FETCH_OF_ANOTHER_PROCESS), ('slowly', ORIGIN_THAT_ANSWERS_SLOWLY), ('stops', ORIGIN_THAT_STOPS_WHILE_ANOTHER_FETCH_RUNS)):
        (tmp_path / f'{name}.py').write_text(script)
        scripts[name] = (tmp_path / f'{name}.py').as_posix()
    python, ended = Path(sys.executable).as_posix(), tmp_path / 'the_other_fetch_ended'
    slowly = f"""'"{python}" "{scripts['slowly']}"'"""
    git(clone_path, 'config', 'remote.origin.uploadpack',
        f'"{python}" "{scripts["stops"]}" "{scripts["other"]}" "{clone_path.as_posix()}" {slowly} "{ended.as_posix()}"')

    result = _run_snippet(FETCH_THAT_FAILS.format(fetch=FETCHES_OF_GITPYTHON[0]), str(clone_path), use_pygit2=False)

    assert result['failed']
    assert [name[:9] for name in temp_packs(clone_path)] == ['tmp_pack_'], 'the fetch of the other process was to be running still'
    for _ in range(600):
        if ended.exists() and ended.read_text():
            break
        time.sleep(0.1)
    assert ended.read_text().startswith('exit 0:'), ended.read_text()
    assert git(clone_path, 'rev-parse', 'origin/master') == head_of_origin
    assert temp_packs(clone_path) == []


def test_a_fetch_that_succeeds_leaves_the_pack_of_a_fetch_that_began_meanwhile(clone, tmp_path):
    clone_path, head_of_origin = clone
    script = tmp_path / 'origin_that_answers.py'
    script.write_text(ORIGIN_THAT_ANSWERS_WHILE_ANOTHER_FETCH_BEGINS)
    dies = tmp_path / 'fetch_that_dies.py'
    dies.write_text(FETCH_THAT_DIES)
    git(clone_path, 'config', 'remote.origin.uploadpack',
        f'"{Path(sys.executable).as_posix()}" "{script.as_posix()}" "{dies.as_posix()}" "{clone_path.as_posix()}"')

    _run_snippet(FETCH, str(clone_path), use_pygit2=False)

    assert git(clone_path, 'rev-parse', 'origin/master') == head_of_origin
    assert [name[:10] for name in temp_packs(clone_path)] == ['pack_git2_']


@pytest.fixture
def legacy_core():
    """The legacy core of this tree, not a copy installed in site-packages."""
    core = import_reader('legacy')
    assert Path(core.__file__).is_relative_to(LEGACY), core.__file__
    return core


@pytest.mark.parametrize('fetch', FETCHES_OF_THE_LEGACY_CORE)
def test_a_fetch_of_a_clone_the_legacy_core_opened_that_fails_leaves_no_pack(clone_whose_origin_stops, legacy_core, fetch):
    clone_path, answer_again = clone_whose_origin_stops

    with legacy_core.Repo(clone_path) as repo, pytest.raises(gitpython.GitCommandError):
        fetch(repo)

    assert temp_packs(clone_path) == []
    assert 'garbage: 0' in git(clone_path, 'count-objects', '-v')
    head_of_origin = answer_again()
    git(clone_path, 'fetch', 'origin')
    assert git(clone_path, 'rev-parse', 'origin/master') == head_of_origin


@pytest.mark.parametrize('fetch', FETCHES_OF_THE_LEGACY_CORE)
def test_a_fetch_of_a_clone_the_legacy_core_opened_that_succeeds_brings_the_new_commit_and_tells_it(clone, legacy_core, fetch):
    clone_path, head_of_origin = clone

    with legacy_core.Repo(clone_path) as repo:
        told = fetch(repo)

    assert git(clone_path, 'rev-parse', 'origin/master') == head_of_origin
    assert head_of_origin[:7] in told


def test_an_update_of_the_submodules_of_a_clone_the_legacy_core_opened_that_fails_leaves_no_pack(clone_whose_submodule_origin_stops, legacy_core):
    outer, answer_again = clone_whose_submodule_origin_stops

    with legacy_core.Repo(outer) as repo, pytest.raises(gitpython.GitCommandError):
        repo.git.submodule('update', '--init', '--recursive')

    assert temp_packs(outer) == []
    assert 'garbage: 0' in git(outer / 'inner', 'count-objects', '-v')
    head_of_origin = answer_again()
    with legacy_core.Repo(outer) as repo:
        assert head_of_origin in repo.git.submodule('update', '--init', '--recursive')
    assert git(outer / 'inner', 'rev-parse', 'HEAD') == head_of_origin


@pytest.mark.parametrize('update', UPDATES_OF_THE_LEGACY_CORE)
def test_an_update_by_the_legacy_core_whose_fetch_fails_leaves_no_pack(clone_whose_origin_stops, legacy_core, update, monkeypatch):
    clone_path, _ = clone_whose_origin_stops
    monkeypatch.setattr(legacy_core.context, 'comfy_path', str(clone_path))

    with contextlib.suppress(gitpython.GitCommandError):
        update(legacy_core, clone_path)

    assert temp_packs(clone_path) == []


def test_the_version_list_of_the_legacy_server_whose_fetch_fails_leaves_no_pack(clone_whose_origin_stops, legacy_core, caplog):
    clone_path, _ = clone_whose_origin_stops
    handlers, _ = legacy_server.server(comfy_path=str(clone_path), Repo=legacy_core.Repo, get_remote_name=legacy_core.get_remote_name,
                                       failure_reason=legacy_core.failure_reason, get_comfyui_versions=legacy_core.get_comfyui_versions)

    status, _ = legacy_server.answer(handlers['comfyui_versions'], legacy_server.request())

    assert status == 200
    assert 'Failed to fetch ComfyUI' in caplog.text
    assert temp_packs(clone_path) == []


@pytest.fixture
def clone_whose_pull_moves_its_submodule(clone_whose_submodule_origin_stops, tmp_path):
    """The clone with a submodule, one commit behind its own origin; that commit moves the submodule to a commit whose fetch fails
    in the middle of the pack. Its path, and that commit."""
    outer, _ = clone_whose_submodule_origin_stops
    git(outer, 'commit', '-m', 'inner at a commit it has yet to fetch')
    git(tmp_path, 'clone', '--bare', str(outer), 'outer.git')
    git(outer, 'remote', 'set-url', 'origin', str(tmp_path / 'outer.git'))
    git(outer, 'fetch', '--no-recurse-submodules', 'origin')
    moves_the_submodule = git(outer, 'rev-parse', 'HEAD')
    git(outer, 'reset', '--hard', 'HEAD~1')
    return outer, moves_the_submodule


@pytest.mark.parametrize('update', UPDATES_OF_SUBMODULES_OF_THE_LEGACY_CORE)
def test_an_update_by_the_legacy_core_whose_update_of_the_submodules_fails_leaves_no_pack(clone_whose_pull_moves_its_submodule, legacy_core, update):
    outer, moves_the_submodule = clone_whose_pull_moves_its_submodule

    with contextlib.suppress(gitpython.GitCommandError):
        update(legacy_core, outer, moves_the_submodule)

    assert temp_packs(outer) == []


def test_a_pull_of_the_legacy_core_that_succeeds_removes_the_pack_of_a_fetch_that_is_over(clone, left_by, legacy_core, monkeypatch):
    clone_path, head_of_origin = clone
    left_by(clone_path, age=2 * HOURS)
    monkeypatch.setattr(legacy_core.context, 'comfy_path', str(clone_path))

    legacy_core.switch_comfyui('nightly')

    assert git(clone_path, 'rev-parse', 'HEAD') == head_of_origin
    assert temp_packs(clone_path) == []


def test_a_pull_of_the_legacy_core_that_succeeds_leaves_a_pack_another_fetch_may_still_be_writing(clone, left_by, legacy_core, monkeypatch):
    clone_path, head_of_origin = clone
    being_written = left_by(clone_path, age=60)
    monkeypatch.setattr(legacy_core.context, 'comfy_path', str(clone_path))

    legacy_core.switch_comfyui('nightly')

    assert git(clone_path, 'rev-parse', 'HEAD') == head_of_origin
    assert temp_packs(clone_path) == [being_written.name]


def test_the_legacy_code_opens_every_clone_with_the_class_of_the_legacy_core():
    opened_otherwise = [f'{path.name}:{node.lineno}' for path in sorted(LEGACY.glob('*.py')) for node in ast.walk(ast.parse(path.read_text(encoding='utf-8')))
                        if isinstance(node, ast.Call) and ast.unparse(node.func).split('.')[:2] == ['git', 'Repo']]

    assert opened_otherwise == []


@pytest.fixture
def installation(clone, tmp_path):
    """ComfyUI with two custom_nodes folders: a clone in ComfyUI itself, an enabled and a disabled nodepack, each with an old temporary pack."""
    clone_path, _ = clone
    left = left_by_a_fetch_that_died(clone_path, age=2 * HOURS)
    three_megabytes = 3 * 1024 ** 2
    os.chmod(left, 0o644)
    os.truncate(left, three_megabytes)
    os.chmod(left, 0o444)
    os.utime(left, (time.time() - 2 * HOURS,) * 2)
    comfyui = tmp_path / 'ComfyUI'
    places = [comfyui, comfyui / 'custom_nodes' / 'zz-enabled', tmp_path / 'more_nodes' / '.disabled' / 'zz-disabled']
    shutil.move(clone_path, comfyui)
    shutil.copytree(comfyui, places[2])
    shutil.copytree(places[2], places[1])
    (comfyui / 'custom_nodes' / 'zz-single-file.py').write_text('')
    folder_paths = types.SimpleNamespace(__file__=str(comfyui / 'folder_paths.py'),
                                         get_folder_paths=lambda kind: {'custom_nodes': [str(comfyui / 'custom_nodes'), str(tmp_path / 'more_nodes')]}[kind])
    return tmp_path, folder_paths, len(places) * three_megabytes


def start_of_the_manager(folder_paths):
    """Run what prestartup_script.py has for the temporary packs, and wait for the thread it starts."""
    sys.path.insert(0, COMPAT_DIR)
    try:
        import git_compat
    finally:
        sys.path.remove(COMPAT_DIR)
    body = ast.parse(PRESTARTUP.read_text(encoding='utf-8')).body
    nodes = [node for node in body if isinstance(node, ast.FunctionDef) and node.name == 'remove_temp_packs_that_fetches_left'
             or isinstance(node, ast.Expr) and 'remove_temp_packs_that_fetches_left' in ast.unparse(node)]
    assert len(nodes) == 2
    started = []

    class Thread(threading.Thread):
        def start(self):
            started.append(self)
            super().start()

    exec(compile(ast.Module(nodes, []), str(PRESTARTUP), 'exec'),
         {'os': os, 'sys': sys, 'threading': types.SimpleNamespace(Thread=Thread), 'folder_paths': folder_paths, 'git_compat': git_compat})
    for thread in started:
        thread.join(30)
    return started


def test_a_start_removes_them_from_comfyui_and_every_nodepack_and_says_so(installation, capsys):
    root, folder_paths, size = installation

    started = start_of_the_manager(folder_paths)

    assert temp_packs(root) == []
    assert capsys.readouterr().err.splitlines() == [f"[ComfyUI-Manager] Removed 3 temporary pack file(s) that fetches left behind ({size / 1024 ** 2:.1f} MB)."]
    assert [thread.daemon for thread in started] == [True]


def test_the_removal_of_a_start_begins_after_its_startup_scripts_and_its_restart():
    statements = [ast.unparse(node) for node in ast.parse(PRESTARTUP.read_text(encoding='utf-8')).body]
    begins = next(at for at, statement in enumerate(statements) if statement.startswith('threading.Thread(target=remove_temp_packs_that_fetches_left'))

    removes_or_moves_nodepacks = [at for at, statement in enumerate(statements) if 'execute_startup_script()' in statement or 'build_restart_command' in statement]
    assert removes_or_moves_nodepacks and max(removes_or_moves_nodepacks) < begins


def test_a_start_with_nothing_to_remove_says_nothing(clone, tmp_path, capsys):
    clone_path, _ = clone
    just_written = left_by_a_fetch_that_died(clone_path, age=60)
    folder_paths = types.SimpleNamespace(__file__=str(clone_path / 'folder_paths.py'), get_folder_paths=lambda kind: [str(tmp_path / 'no-such-folder')])

    start_of_the_manager(folder_paths)

    assert temp_packs(clone_path) == [just_written.name]
    assert capsys.readouterr().err == ''
