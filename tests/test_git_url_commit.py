import asyncio
import base64
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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
        run.message = str(result.msg)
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


MIRROR = 'https://mirror.example.invalid'


@pytest.mark.parametrize('url, kept_url, mirror, clone_url, credentials', [
    ('https://user:token@gitlab.example.invalid/owner/repo.git', 'https://gitlab.example.invalid/owner/repo.git', None,
     'https://gitlab.example.invalid/owner/repo.git', ('https://gitlab.example.invalid', 'user', 'token')),
    ('HTTP://token@gitlab.example.invalid/owner/repo.git', 'HTTP://gitlab.example.invalid/owner/repo.git', None,
     'HTTP://gitlab.example.invalid/owner/repo.git', ('HTTP://gitlab.example.invalid', 'token', None)),
    ('https://user:p%40ss@gitlab.example.invalid:8443/owner/repo.git', 'https://gitlab.example.invalid:8443/owner/repo.git', None,
     'https://gitlab.example.invalid:8443/owner/repo.git', ('https://gitlab.example.invalid:8443', 'user', 'p@ss')),
    ('https://user:p#s?s@gitlab.example.invalid/owner/repo.git', 'https://gitlab.example.invalid/owner/repo.git', None,
     'https://gitlab.example.invalid/owner/repo.git', ('https://gitlab.example.invalid', 'user', 'p#s?s')),
    ('https://user:token@github.com/owner/repo.git', 'https://github.com/owner/repo.git', None, GITHUB, None),
    ('https://user:token@github.com/owner/repo.git', 'https://github.com/owner/repo.git', MIRROR, f'{MIRROR}/owner/repo', None),
    (f'https://user:token@{MIRROR[8:]}/owner/repo', f'{MIRROR}/owner/repo', MIRROR, f'{MIRROR}/owner/repo', (MIRROR, 'user', 'token')),
    ('https://gitlab.example.invalid/owner/repo.git', 'https://gitlab.example.invalid/owner/repo.git', None, 'https://gitlab.example.invalid/owner/repo.git', None),
    ('https://gitlab.example.invalid/owner/re@po.git', 'https://gitlab.example.invalid/owner/re@po.git', None, 'https://gitlab.example.invalid/owner/re@po.git', None),
    ('ssh://git@gitlab.example.invalid/owner/repo.git', 'ssh://git@gitlab.example.invalid/owner/repo.git', None, 'ssh://git@gitlab.example.invalid/owner/repo.git', None),
    ('git@gitlab.example.invalid:owner/repo.git', 'git@gitlab.example.invalid:owner/repo.git', None, 'git@gitlab.example.invalid:owner/repo.git', None),
])
def test_user_and_password_of_an_http_url_are_apart_from_the_url_that_is_cloned(core, monkeypatch, url, kept_url, mirror, clone_url, credentials):
    monkeypatch.setattr(core.git_utils, 'GITHUB_ENDPOINT', mirror)

    kept = core.git_utils.url_without_credentials(url)
    cloned = core.git_utils.get_url_for_clone(kept)

    assert (kept, cloned, core.git_utils.credentials_of(url)) == (kept_url, clone_url, credentials)


SECRET = 't0ken-of-the-test'


@pytest.fixture
def private_host(tmp_path, monkeypatch):
    root = tmp_path / 'private'
    granted = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def serve(self):
            if self.headers.get('Authorization') != 'Basic ' + base64.b64encode(f'user:{SECRET}'.encode()).decode():
                if self.headers.get('Authorization'):
                    granted.append('refused')
                self.send_response(401)
                self.send_header('WWW-Authenticate', 'Basic realm="test"')
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
            path, _, query = self.path.partition('?')
            body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
            env = dict(os.environ, GIT_PROJECT_ROOT=str(root), GIT_HTTP_EXPORT_ALL='1', REQUEST_METHOD=self.command, PATH_INFO=path, QUERY_STRING=query,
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
            granted.append(path.split('/')[1])

        do_GET = do_POST = serve

    for name in GIT_LOCATION:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('GIT_TERMINAL_PROMPT', '0')
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', os.devnull)
    monkeypatch.setenv('GIT_CONFIG_NOSYSTEM', '1')
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    other_name_of_the_host = f'http://localhost:{server.server_port}'
    for name, submodule in (('zz-sub.git', None), ('zz-private.git', '../zz-sub.git'), ('zz-other-host.git', f'{other_name_of_the_host}/zz-sub.git')):
        (root / name).mkdir(parents=True)
        git(root / name, 'init', '-q', '-b', 'main')
        (root / name / '__init__.py').write_text('')
        git(root / name, 'add', '.')
        if submodule:
            git(root / name, '-c', 'protocol.file.allow=always', 'submodule', 'add', '-q', str(root / 'zz-sub.git'), 'sub')
            git(root / name, 'config', '-f', '.gitmodules', 'submodule.sub.url', submodule)
            git(root / name, 'add', '.gitmodules')
        git(root / name, 'commit', '-q', '-m', 'first')
    (root / 'zz-sub.git' / '__init__.py').write_text('# second')
    git(root / 'zz-sub.git', 'commit', '-q', '-am', 'second')
    git(root / 'zz-private.git', 'update-index', '--cacheinfo', f'160000,{git(root / "zz-sub.git", "rev-parse", "HEAD")},sub')
    git(root / 'zz-private.git', 'commit', '-q', '-m', 'second')

    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f'127.0.0.1:{server.server_port}', granted
    server.shutdown()
    server.server_close()


def files_with_the_secret(folder):
    return sorted(str(path.relative_to(folder)) for path in folder.rglob('*') if path.is_file() and SECRET.encode() in path.read_bytes())


@pytest.fixture(params=[False, True], ids=['in the process', 'by the helper script'])
def install_as_on(request, install, core, monkeypatch, tmp_path):
    if request.param:
        monkeypatch.setattr(core.platform, 'system', lambda: 'Windows')
        (tmp_path / 'folder_paths.py').write_text('')
        monkeypatch.setenv('COMFYUI_PATH', str(tmp_path))
    return lambda url: install(url, instant_execution=not request.param)


def test_clone_of_a_url_with_a_user_and_a_password_is_made_with_them_and_keeps_neither(install_as_on, private_host, tmp_path, capfd):
    host, granted = private_host

    installed, folders = install_as_on(f'http://user:{SECRET}@{host}/zz-private.git')

    assert (installed, sorted(folders), sorted(set(granted))) == (True, ['zz-private'], ['zz-private.git', 'zz-sub.git'])
    assert (tmp_path / 'custom_nodes' / 'zz-private' / 'sub' / '__init__.py').exists()
    assert files_with_the_secret(tmp_path) == []
    assert SECRET not in ''.join(capfd.readouterr())
    assert git(tmp_path / 'custom_nodes' / 'zz-private', 'config', '--get', 'remote.origin.url') == f'http://{host}/zz-private.git'


@pytest.mark.parametrize('url', ['http://user:wrong-{secret}@{host}/zz-private.git', 'http://user:{secret}@{host}/zz-private.git@no-such-commit',
                                 'http://user:{secret}@{host}/no-such-repository.git'])
def test_install_that_fails_says_no_password(install_as_on, install, private_host, tmp_path, capfd, url):
    host, _ = private_host

    installed, folders = install_as_on(url.format(secret=SECRET, host=host))

    assert (installed, folders, SECRET in install.message + ''.join(capfd.readouterr()), files_with_the_secret(tmp_path)) == (False, {}, False, [])


def test_environment_with_an_empty_count_of_settings_for_git_is_no_error(install_as_on, private_host, monkeypatch):
    host, _ = private_host
    monkeypatch.setenv('GIT_CONFIG_COUNT', '')

    assert install_as_on(f'http://user:{SECRET}@{host}/zz-private.git')[0] is True


def test_helper_script_of_the_pygit2_backend_is_given_the_user_and_the_password(install, private_host, core, monkeypatch, tmp_path):
    host, granted = private_host
    monkeypatch.setattr(core.platform, 'system', lambda: 'Windows')
    (tmp_path / 'folder_paths.py').write_text('')
    monkeypatch.setenv('COMFYUI_PATH', str(tmp_path))
    monkeypatch.setenv('CM_USE_PYGIT2', '1')

    installed, folders = install(f'http://user:{SECRET}@{host}/zz-private.git', instant_execution=False)

    assert (installed, sorted(folders), sorted(set(granted)), files_with_the_secret(tmp_path)) == (True, ['zz-private'], ['zz-private.git', 'zz-sub.git'], [])
    # what a clone of libgit2 has, and one of git has not
    assert (tmp_path / 'custom_nodes' / 'zz-private' / '.git' / 'hooks' / 'README.sample').exists()


def test_submodule_of_a_clone_at_a_commit_is_at_what_that_commit_names(install_as_on, private_host, tmp_path):
    host, _ = private_host
    first = git(tmp_path / 'private' / 'zz-private.git', 'rev-parse', 'HEAD~1')

    installed, folders = install_as_on(f'http://user:{SECRET}@{host}/zz-private.git@{first}')

    assert (installed, folders) == (True, {'zz-private': first})
    assert git(tmp_path / 'custom_nodes' / 'zz-private' / 'sub', 'rev-parse', 'HEAD') == git(tmp_path / 'private' / 'zz-sub.git', 'rev-parse', 'HEAD~1')


def test_credential_helper_of_the_user_is_not_asked_and_not_given_the_password(install_as_on, private_host, monkeypatch, tmp_path):
    host, _ = private_host
    (tmp_path / 'gitconfig').write_text(f'[credential]\n\thelper = "!f() {{ echo $1 >> {tmp_path / "called"}; }}; f"\n')
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', str(tmp_path / 'gitconfig'))

    installed, _ = install_as_on(f'http://user:{SECRET}@{host}/zz-private.git')

    assert (installed, (tmp_path / 'called').exists()) == (True, False)


def test_user_without_a_password_is_the_user_that_the_credential_helper_is_asked_for(install_as_on, private_host, monkeypatch, tmp_path):
    host, _ = private_host
    (tmp_path / 'gitconfig').write_text('[credential]\n\thelper = "!f() { grep -q username=user && echo password=' + SECRET + '; }; f"\n')
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', str(tmp_path / 'gitconfig'))

    installed, folders = install_as_on(f'http://user@{host}/zz-private.git')

    assert (installed, sorted(folders)) == (True, ['zz-private'])
    assert git(tmp_path / 'custom_nodes' / 'zz-private', 'config', '--get', 'remote.origin.url') == f'http://{host}/zz-private.git'


CLONE = ('import sys; sys.path.insert(0, sys.argv[1])\n'
         'import git_compat, git_utils\n'
         'url = git_utils.url_without_credentials(sys.argv[2])\n'
         'git_compat.clone_repo(url, sys.argv[3], credentials=git_utils.credentials_of(sys.argv[2])).close()')


@pytest.fixture(params=['', '1'], ids=['git', 'pygit2'])
def clone_with(request, tmp_path):
    common = os.path.join(os.path.dirname(__file__), '..', 'comfyui_manager', 'common')

    def clone(url):
        run = subprocess.run([sys.executable, '-c', CLONE, common, url, str(tmp_path / 'clone')], env=dict(os.environ, CM_USE_PYGIT2=request.param),
                             capture_output=True, text=True, timeout=120)
        return run.returncode == 0, SECRET in run.stdout + run.stderr

    return clone


def test_clone_of_either_backend_is_made_with_the_user_and_the_password_and_keeps_neither(clone_with, private_host, tmp_path):
    host, granted = private_host

    assert clone_with(f'http://user:{SECRET}@{host}/zz-private.git') == (True, False)
    assert ((tmp_path / 'clone' / 'sub' / '__init__.py').exists(), sorted(set(granted)), files_with_the_secret(tmp_path)) == (True, ['zz-private.git', 'zz-sub.git'], [])


def test_clone_of_either_backend_that_the_host_refuses_fails_and_says_no_password(clone_with, private_host):
    host, granted = private_host

    assert (clone_with(f'http://user:wrong-{SECRET}@{host}/zz-private.git'), granted) == ((False, False), ['refused'])


def test_submodule_of_another_host_is_not_given_the_user_and_the_password(clone_with, private_host):
    host, granted = private_host

    assert (clone_with(f'http://user:{SECRET}@{host}/zz-other-host.git')[0], sorted(set(granted))) == (False, ['zz-other-host.git'])
