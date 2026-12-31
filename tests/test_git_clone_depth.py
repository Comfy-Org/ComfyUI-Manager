import asyncio
import importlib.util
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from _install_flags_testutil import GIT_LOCATION, import_context, import_reader

COMMON = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'comfyui_manager', 'common')
HELPER = os.path.join(COMMON, 'git_helper.py')
BACKENDS = [pytest.param('', id='git'),
            pytest.param('1', id='pygit2', marks=pytest.mark.skipif(importlib.util.find_spec('pygit2') is None, reason='pygit2 is not installed'))]
# git asks for a commit by its hash under protocol 2 whatever the host allows; libgit2 speaks the older protocol only
OLDER_PROTOCOL = {'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'protocol.version', 'GIT_CONFIG_VALUE_0': '0'}


def git(path, *args):
    return subprocess.run(['git', '-c', 'user.name=test', '-c', 'user.email=test@example.invalid', *args],
                          cwd=path, check=True, capture_output=True, text=True).stdout.strip()


def commits_of(clone, branch='HEAD'):
    return git(clone, 'rev-list', branch).split()


def has_commit(clone, commit):
    return subprocess.run(['git', 'cat-file', '-e', commit + '^{commit}'], cwd=clone, capture_output=True).returncode == 0


class GitHost(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def serve(self):
        self.server.asked.append(f'{self.command} {self.path}')
        path, _, query = self.path.partition('?')
        body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        env = dict(os.environ, GIT_PROJECT_ROOT=self.server.root, GIT_HTTP_EXPORT_ALL='1', REQUEST_METHOD=self.command, PATH_INFO=path, QUERY_STRING=query,
                   CONTENT_TYPE=self.headers.get('Content-Type', ''), CONTENT_LENGTH=str(len(body)), GIT_PROTOCOL=self.headers.get('Git-Protocol', ''),
                   HTTP_CONTENT_ENCODING=self.headers.get('Content-Encoding', ''))
        head, _, payload = subprocess.run(['git', 'http-backend'], input=body, env=env, stdout=subprocess.PIPE).stdout.partition(b'\r\n\r\n')
        fields = dict(line.split(': ', 1) for line in head.decode().split('\r\n'))
        self.send_response(int(fields.pop('Status', '200').split()[0]))
        for name, value in fields.items():
            self.send_header(name, value)
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    do_GET = do_POST = serve


@pytest.fixture
def origin(tmp_path, monkeypatch):
    for name in (*GIT_LOCATION, 'CM_USE_PYGIT2'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('GIT_TERMINAL_PROMPT', '0')
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', os.devnull)
    monkeypatch.setenv('GIT_CONFIG_NOSYSTEM', '1')
    path = tmp_path / 'host' / 'zz-pack'
    path.mkdir(parents=True)
    git(path, 'init', '-q', '-b', 'main')
    history = []
    for version in (1, 2, 3):
        (path / '__init__.py').write_text(f'VERSION = {version}')
        git(path, 'add', '.')
        git(path, 'commit', '-q', '-m', f'version {version}')
        history.append(git(path, 'rev-parse', 'HEAD'))
    git(path, 'tag', 'v2', history[1])
    git(path, 'checkout', '-q', '-b', 'side', history[0])
    side = []
    for version in (1, 2):
        (path / 'side.py').write_text(f'SIDE = {version}')
        git(path, 'add', '.')
        git(path, 'commit', '-q', '-m', f'side {version}')
        side.append(git(path, 'rev-parse', 'HEAD'))
    git(path, 'checkout', '-q', 'main')

    server = ThreadingHTTPServer(('127.0.0.1', 0), GitHost)
    server.root, server.asked = str(tmp_path / 'host'), []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield SimpleNamespace(path=path, url=f'http://127.0.0.1:{server.server_port}/zz-pack', history=history, side=side, asked=server.asked,
                          commits={'an older commit of the branch': history[0], 'a commit of another branch': side[0]},
                          named={'a hash': (history[1], history[1]), 'a short hash': (history[1][:10], history[1]),
                                 'a tag': ('v2', history[1]), 'a branch of the origin': ('side', side[1])})
    server.shutdown()
    server.server_close()


@pytest.fixture
def host_gives_a_commit_by_its_hash(origin):
    git(origin.path, 'config', 'uploadpack.allowReachableSHA1InWant', 'true')


def with_backend(pygit2, code, *args):
    code = ('import os, sys\nsys.path.insert(0, sys.argv[1])\nimport git_compat\n'
            'assert git_compat.USE_PYGIT2 == (os.environ["CM_USE_PYGIT2"] == "1")\n' + code)
    child = subprocess.run([sys.executable, '-c', code, COMMON, *map(str, args)], env={**os.environ, **OLDER_PROTOCOL, 'CM_USE_PYGIT2': pygit2},
                           capture_output=True, text=True, timeout=120)
    assert child.returncode == 0, child.stderr


CLONE = 'git_compat.clone_repo(sys.argv[2], sys.argv[3], depth=int(sys.argv[4])).close()'
CHECK_OUT = '''
with git_compat.open_repo(sys.argv[2]) as repo:
    repo.fetch_commit(sys.argv[3])
    repo.checkout(sys.argv[3])
'''


@pytest.mark.parametrize('backend', BACKENDS)
@pytest.mark.parametrize('depth', [1, 2])
def test_a_clone_with_a_depth_has_that_many_commits(origin, tmp_path, backend, depth):
    with_backend(backend, CLONE, origin.url, tmp_path / 'clone', depth)

    assert commits_of(tmp_path / 'clone') == origin.history[::-1][:depth]
    assert (tmp_path / 'clone' / '__init__.py').read_text() == 'VERSION = 3'


@pytest.mark.parametrize('backend', BACKENDS)
def test_a_clone_without_a_depth_has_the_whole_history(origin, tmp_path, backend):
    with_backend(backend, CLONE, origin.url, tmp_path / 'clone', 0)

    assert commits_of(tmp_path / 'clone') == origin.history[::-1]


@pytest.mark.parametrize('backend', BACKENDS)
@pytest.mark.parametrize('commit', ['an older commit of the branch', 'a commit of another branch'])
def test_a_shallow_clone_checks_out_a_commit_that_it_lacks_and_fetches_no_commit_after_it(origin, host_gives_a_commit_by_its_hash, tmp_path, backend, commit):
    with_backend(backend, CLONE, origin.url, tmp_path / 'clone', 1)

    with_backend(backend, CHECK_OUT, tmp_path / 'clone', origin.commits[commit])

    assert git(tmp_path / 'clone', 'rev-parse', 'HEAD') == origin.commits[commit]
    assert not has_commit(tmp_path / 'clone', origin.history[1])


@pytest.mark.parametrize('backend', BACKENDS)
@pytest.mark.parametrize('cloned_with', BACKENDS)
@pytest.mark.parametrize('commit', ['an older commit of the branch', 'a commit of another branch'])
def test_a_shallow_clone_checks_out_a_commit_that_it_lacks_from_a_host_that_gives_no_commit_by_its_hash(origin, tmp_path, backend, cloned_with, commit):
    with_backend(cloned_with, CLONE, origin.url, tmp_path / 'clone', 1)

    with_backend(backend, CHECK_OUT, tmp_path / 'clone', origin.commits[commit])

    assert git(tmp_path / 'clone', 'rev-parse', 'HEAD') == origin.commits[commit]


@pytest.mark.parametrize('backend', BACKENDS)
@pytest.mark.parametrize('host', ['gives a commit by its hash', 'gives no commit by its hash'])
def test_a_whole_clone_checks_out_a_commit_that_the_origin_got_after_it(origin, request, tmp_path, backend, host):
    if host == 'gives a commit by its hash':
        request.getfixturevalue('host_gives_a_commit_by_its_hash')
    with_backend(backend, CLONE, origin.url, tmp_path / 'clone', 0)
    (origin.path / '__init__.py').write_text('VERSION = 4')
    git(origin.path, 'commit', '-q', '-a', '-m', 'version 4')
    newer = git(origin.path, 'rev-parse', 'HEAD')

    with_backend(backend, CHECK_OUT, tmp_path / 'clone', newer)

    assert git(tmp_path / 'clone', 'rev-parse', 'HEAD') == newer


@pytest.mark.parametrize('backend', BACKENDS)
def test_a_clone_of_one_branch_fetches_the_history_of_that_branch_alone_for_an_older_commit_of_it(origin, tmp_path, backend):
    git(tmp_path, 'clone', '-q', '--depth', '1', origin.url, 'clone')

    with_backend(backend, CHECK_OUT, tmp_path / 'clone', origin.history[0])

    assert git(tmp_path / 'clone', 'rev-parse', 'HEAD') == origin.history[0]
    assert not has_commit(tmp_path / 'clone', origin.side[1])


@pytest.mark.parametrize('backend', BACKENDS)
@pytest.mark.parametrize('what', ['a hash', 'a short hash', 'a tag', 'a branch of the origin'])
def test_a_whole_clone_checks_out_what_it_has_and_asks_the_host_for_nothing(origin, tmp_path, backend, what):
    with_backend(backend, CLONE, origin.url, tmp_path / 'clone', 0)
    name, commit = origin.named[what]
    origin.asked.clear()

    with_backend(backend, CHECK_OUT, tmp_path / 'clone', name)

    assert git(tmp_path / 'clone', 'rev-parse', 'HEAD') == commit
    assert origin.asked == []


@pytest.mark.parametrize('backend', BACKENDS)
@pytest.mark.parametrize('what', ['a short hash', 'a tag'])
def test_a_shallow_clone_checks_out_what_a_whole_clone_checks_out(origin, tmp_path, backend, what):
    with_backend(backend, CLONE, origin.url, tmp_path / 'clone', 1)
    name, commit = origin.named[what]

    with_backend(backend, CHECK_OUT, tmp_path / 'clone', name)

    assert git(tmp_path / 'clone', 'rev-parse', 'HEAD') == commit


@pytest.mark.parametrize('backend', BACKENDS)
@pytest.mark.parametrize('name', ['7', 'a1', 'abc'])
def test_a_whole_clone_checks_out_a_branch_of_the_origin_whose_name_reads_as_a_hash_that_is_too_short(origin, tmp_path, backend, name):
    git(origin.path, 'branch', name, origin.side[1])
    with_backend(backend, CLONE, origin.url, tmp_path / 'clone', 0)
    origin.asked.clear()

    with_backend(backend, CHECK_OUT, tmp_path / 'clone', name)

    assert git(tmp_path / 'clone', 'rev-parse', 'HEAD') == origin.side[1]
    assert origin.asked == []


@pytest.mark.parametrize('backend', BACKENDS)
def test_a_whole_clone_checks_out_a_tag_that_the_origin_got_after_it_whose_name_reads_as_a_hash_that_is_too_short(origin, tmp_path, backend):
    with_backend(backend, CLONE, origin.url, tmp_path / 'clone', 0)
    git(origin.path, 'tag', 'a4', origin.history[0])

    with_backend(backend, CHECK_OUT, tmp_path / 'clone', 'a4')

    assert git(tmp_path / 'clone', 'rev-parse', 'HEAD') == origin.history[0]


@pytest.fixture
def clone_of_upstream(origin, tmp_path):
    git(tmp_path, 'clone', '-q', origin.url, 'clone')
    git(tmp_path / 'clone', 'remote', 'rename', 'origin', 'upstream')
    return tmp_path / 'clone'


def test_a_clone_with_no_remote_named_origin_checks_out_a_branch_of_its_remote_and_asks_the_host_for_nothing(origin, clone_of_upstream):
    origin.asked.clear()

    with_backend('', CHECK_OUT, clone_of_upstream, 'side')

    assert git(clone_of_upstream, 'rev-parse', 'HEAD') == origin.side[1]
    assert origin.asked == []


@pytest.mark.parametrize('backend', BACKENDS)
def test_a_clone_with_no_remote_named_origin_checks_out_a_commit_that_its_remote_got_after_it(origin, clone_of_upstream, backend):
    (origin.path / '__init__.py').write_text('VERSION = 4')
    git(origin.path, 'commit', '-q', '-a', '-m', 'version 4')
    newer = git(origin.path, 'rev-parse', 'HEAD')

    with_backend(backend, CHECK_OUT, clone_of_upstream, newer)

    assert git(clone_of_upstream, 'rev-parse', 'HEAD') == newer


@pytest.mark.parametrize('backend', BACKENDS)
def test_a_repository_with_no_remote_checks_out_a_commit_that_it_has(origin, clone_of_upstream, backend):
    git(clone_of_upstream, 'remote', 'remove', 'upstream')

    with_backend(backend, CHECK_OUT, clone_of_upstream, origin.history[0])

    assert git(clone_of_upstream, 'rev-parse', 'HEAD') == origin.history[0]


@pytest.mark.parametrize('backend', BACKENDS)
def test_a_repository_with_no_remote_says_that_it_lacks_the_commit(origin, clone_of_upstream, backend):
    git(clone_of_upstream, 'remote', 'remove', 'upstream')
    absent = '0' * 40

    child = subprocess.run([sys.executable, '-c', 'import sys\nsys.path.insert(0, sys.argv[1])\nimport git_compat\n' + CHECK_OUT, COMMON, str(clone_of_upstream), absent],
                           env={**os.environ, 'CM_USE_PYGIT2': backend}, capture_output=True, text=True, timeout=120)

    assert child.returncode != 0
    assert absent in child.stderr


def test_a_name_that_begins_with_a_dash_is_no_option_of_the_fetch(origin, tmp_path):
    with_backend('', CLONE, origin.url, tmp_path / 'clone', 0)
    git(origin.path, 'branch', '-D', 'side')

    with pytest.raises(AssertionError):
        with_backend('', CHECK_OUT, tmp_path / 'clone', '--prune')

    assert git(tmp_path / 'clone', 'rev-parse', 'origin/side') == origin.side[1]


@pytest.fixture(params=['glob', 'legacy'])
def core(request, monkeypatch, tmp_path):
    core = import_reader(request.param)
    nodes = tmp_path / 'custom_nodes'
    nodes.mkdir()
    monkeypatch.setattr(core, 'get_default_custom_nodes_path', lambda: str(nodes))
    monkeypatch.setattr(core, 'get_custom_nodes_paths', lambda: [str(nodes)])
    monkeypatch.setattr(core, 'execute_install_script', Mock(return_value=True))
    monkeypatch.setattr(core.manager_util, 'restore_pip_snapshot', Mock(return_value=[]))
    manager = core.UnifiedManager()
    manager.reload = AsyncMock()
    manager.get_custom_nodes = AsyncMock(return_value={})
    manager.execute_install_script = Mock(return_value=True)
    monkeypatch.setattr(core, 'unified_manager', manager)
    monkeypatch.setattr(import_context(), 'manager_config_path', str(tmp_path / 'config.ini'))
    monkeypatch.setattr(core, 'cached_config', None)
    return core


@pytest.fixture
def git_clone_depth_is_1(core, tmp_path):
    (tmp_path / 'config.ini').write_text('[default]\ngit_clone_depth = 1\n')


@pytest.fixture
def install(core, origin, tmp_path):
    clone = tmp_path / 'custom_nodes' / 'zz-pack'

    def install(what, instant_execution=True):
        if what == 'a nodepack of the list':
            result = core.unified_manager.repo_install(origin.url, str(clone), instant_execution=instant_execution, no_deps=True)
        else:
            result = asyncio.run(core.gitclone_install(what, instant_execution=instant_execution, no_deps=True))
        return result.result, commits_of(clone)

    return install


@pytest.fixture
def the_helper_script_clones(core, monkeypatch, tmp_path):
    monkeypatch.setattr(core.platform, 'system', lambda: 'Windows')
    (tmp_path / 'folder_paths.py').write_text('')
    monkeypatch.setenv('COMFYUI_PATH', str(tmp_path))


INSTALLED = pytest.mark.parametrize('what', ['a URL', 'a nodepack of the list'])


@INSTALLED
def test_an_install_clones_as_many_commits_as_git_clone_depth_says(install, origin, git_clone_depth_is_1, what):
    assert install(origin.url if what == 'a URL' else what) == (True, origin.history[-1:])


@INSTALLED
def test_an_install_without_git_clone_depth_clones_the_whole_history(install, origin, what):
    assert install(origin.url if what == 'a URL' else what) == (True, origin.history[::-1])


@INSTALLED
def test_an_install_by_the_helper_script_clones_as_many_commits_as_git_clone_depth_says(install, origin, git_clone_depth_is_1, the_helper_script_clones, what):
    assert install(origin.url if what == 'a URL' else what, instant_execution=False) == (True, origin.history[-1:])


def test_an_install_clones_as_many_commits_of_a_submodule_as_git_clone_depth_says(install, origin, git_clone_depth_is_1, tmp_path):
    library = origin.path.parent / 'library'
    library.mkdir()
    git(library, 'init', '-q', '-b', 'main')
    for version in (1, 2):
        (library / '__init__.py').write_text(f'VERSION = {version}')
        git(library, 'add', '.')
        git(library, 'commit', '-q', '-m', f'version {version}')
    git(origin.path, 'submodule', 'add', '-q', origin.url.replace('zz-pack', 'library'), 'library')
    git(origin.path, 'commit', '-q', '-m', 'a library')

    install(origin.url)

    assert commits_of(tmp_path / 'custom_nodes' / 'zz-pack' / 'library') == [git(library, 'rev-parse', 'HEAD')]


def test_an_install_at_a_commit_is_at_that_commit_with_git_clone_depth_set(install, origin, git_clone_depth_is_1):
    assert install(f'{origin.url}@{origin.history[1]}') == (True, origin.history[1::-1])


def test_an_install_at_a_commit_by_the_helper_script_is_at_that_commit_with_git_clone_depth_set(install, origin, git_clone_depth_is_1, the_helper_script_clones):
    assert install(f'{origin.url}@{origin.history[1]}', instant_execution=False) == (True, origin.history[1::-1])


def restore(core, tmp_path, url, commit):
    (tmp_path / 'snapshot.json').write_text(json.dumps({'cnr_custom_nodes': {}, 'file_custom_nodes': [],
                                                        'git_custom_nodes': {url: {'hash': commit, 'disabled': False}}}))
    return asyncio.run(core.restore_snapshot(str(tmp_path / 'snapshot.json')))


def test_a_snapshot_is_restored_onto_a_nodepack_that_was_cloned_shallow(core, origin, tmp_path):
    clone = tmp_path / 'custom_nodes' / 'zz-pack'
    git(tmp_path, 'clone', '-q', '--depth', '1', origin.url, str(clone))
    core.unified_manager.unknown_active_nodes['zz-pack'] = (origin.url, str(clone))

    restore(core, tmp_path, origin.url, origin.history[0])

    assert (git(clone, 'rev-parse', 'HEAD'), (clone / '__init__.py').read_text()) == (origin.history[0], 'VERSION = 1')


@pytest.mark.parametrize('the_registry', ['has the nodepack', 'does not have the nodepack'])
def test_a_nodepack_that_a_restore_clones_is_at_the_commit_and_has_the_whole_history_with_git_clone_depth_set(core, origin, git_clone_depth_is_1, tmp_path, the_registry):
    if the_registry == 'has the nodepack':
        core.unified_manager.get_cnr_by_repo = lambda url: {'id': 'zz-pack'}

    restore(core, tmp_path, origin.url, origin.history[1])

    assert commits_of(tmp_path / 'custom_nodes' / 'zz-pack') == origin.history[1::-1]
    assert commits_of(tmp_path / 'custom_nodes' / 'zz-pack', 'origin/main') == origin.history[::-1]


def helper(pygit2, cwd, *args):
    (cwd / 'folder_paths.py').write_text('')
    return subprocess.run([sys.executable, HELPER, *map(str, args)], cwd=cwd, capture_output=True, text=True, timeout=120,
                          env={**os.environ, **OLDER_PROTOCOL, 'COMFYUI_PATH': str(cwd), 'CM_USE_PYGIT2': pygit2})


@pytest.mark.parametrize('backend', BACKENDS)
def test_the_helper_script_clones_as_many_commits_as_it_is_told(origin, tmp_path, backend):
    nodes = tmp_path / 'custom_nodes'
    nodes.mkdir()

    done = helper(backend, nodes, '--clone', nodes, origin.url, nodes / 'zz-pack', '--depth', '1')

    assert done.returncode == 0, done.stderr
    assert commits_of(nodes / 'zz-pack') == origin.history[-1:]


@pytest.mark.parametrize('backend', BACKENDS)
def test_the_helper_script_restores_a_snapshot_onto_a_nodepack_that_was_cloned_shallow(origin, tmp_path, backend):
    nodes = tmp_path / 'custom_nodes'
    nodes.mkdir()
    git(nodes, 'clone', '-q', '--depth', '1', origin.url, 'zz-pack')
    (tmp_path / 'snapshot.json').write_text(json.dumps({'comfyui': None, 'file_custom_nodes': [],
                                                        'git_custom_nodes': {origin.url: {'hash': origin.history[0], 'disabled': False}}}))

    helper(backend, nodes, '--apply-snapshot', tmp_path / 'snapshot.json')

    assert git(nodes / 'zz-pack', 'rev-parse', 'HEAD') == origin.history[0]
