import base64
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from test_install_flags_config import GIT_LOCATION, _run_child

GITHUB = 'https://github.com/owner/repo'
GITLAB = 'https://gitlab.example.invalid/owner/repo.git'
MIRROR = 'https://mirror.example.invalid'
# (url, the url without the user and the password, GITHUB_ENDPOINT, the url that is cloned, the credentials that the clone is given)
URLS = [
    ('https://user:token@gitlab.example.invalid/owner/repo.git', GITLAB, None, GITLAB, ['https://gitlab.example.invalid', 'user', 'token']),
    ('HTTP://token@gitlab.example.invalid/owner/repo.git', 'HTTP://gitlab.example.invalid/owner/repo.git', None,
     'HTTP://gitlab.example.invalid/owner/repo.git', ['HTTP://gitlab.example.invalid', 'token', None]),
    ('https://user:p%40ss@gitlab.example.invalid:8443/owner/repo.git', 'https://gitlab.example.invalid:8443/owner/repo.git', None,
     'https://gitlab.example.invalid:8443/owner/repo.git', ['https://gitlab.example.invalid:8443', 'user', 'p@ss']),
    ('https://user:p#s?s@gitlab.example.invalid/owner/repo.git', GITLAB, None, GITLAB, ['https://gitlab.example.invalid', 'user', 'p#s?s']),
    ('https://user:token@github.com/owner/repo.git', 'https://github.com/owner/repo.git', None, GITHUB, None),
    ('https://user:token@github.com/owner/repo.git', 'https://github.com/owner/repo.git', MIRROR, f'{MIRROR}/owner/repo', None),
    (f'https://user:token@{MIRROR[8:]}/owner/repo', f'{MIRROR}/owner/repo', MIRROR, f'{MIRROR}/owner/repo', [MIRROR, 'user', 'token']),
    (GITLAB, GITLAB, None, GITLAB, None),
    ('https://gitlab.example.invalid/owner/re@po.git', 'https://gitlab.example.invalid/owner/re@po.git', None, 'https://gitlab.example.invalid/owner/re@po.git', None),
    ('ssh://git@gitlab.example.invalid/owner/repo.git', 'ssh://git@gitlab.example.invalid/owner/repo.git', None, 'ssh://git@gitlab.example.invalid/owner/repo.git', None),
    ('git@gitlab.example.invalid:owner/repo.git', 'git@gitlab.example.invalid:owner/repo.git', None, 'git@gitlab.example.invalid:owner/repo.git', None),
]

SPLIT = '''
import git_utils
git_utils.GITHUB_ENDPOINT = MIRROR
kept = git_utils.url_without_credentials(URL)
cloned = git_utils.get_url_for_clone(kept)
print(json.dumps([kept, cloned, git_utils.credentials_of(URL)]))
'''


@pytest.mark.parametrize('url, kept_url, mirror, clone_url, credentials', URLS, ids=[f'{url} {mirror}' for url, _, mirror, _, _ in URLS])
def test_user_and_password_of_an_http_url_are_apart_from_the_url_that_is_cloned(url, kept_url, mirror, clone_url, credentials):
    assert _run_child(SPLIT.replace('URL', repr(url)).replace('MIRROR', repr(mirror))) == [kept_url, clone_url, credentials]


SECRET = 't0ken-of-the-test'


def git(path, *args):
    return subprocess.run(['git', '-c', 'user.name=test', '-c', 'user.email=test@example.invalid', *args],
                          cwd=path, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def private_host(tmp_path, monkeypatch):
    root = tmp_path / 'private'
    granted = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def serve(self):
            if self.headers.get('Authorization') != 'Basic ' + base64.b64encode(f'user:{SECRET}'.encode()).decode():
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


INSTALL = '''
import asyncio, pathlib
from unittest.mock import Mock
import cnr_utils
nodes = pathlib.Path(tmp) / 'custom_nodes'
nodes.mkdir()
(pathlib.Path(tmp) / 'folder_paths.py').write_text('')
os.environ['COMFYUI_PATH'] = tmp
os.environ.update({environment!r})
sys.modules['folder_paths'].get_folder_paths = lambda name: [str(nodes)]
manager_core.get_default_custom_nodes_path = lambda: str(nodes)
manager_core.get_config = lambda: {{'network_mode': 'public', 'channel_url': manager_core.DEFAULT_CHANNEL,
                                    'http_channel_enabled': False}}

async def get_cnr_data(*args, **kwargs):
    return []

async def get_data_by_mode(mode, filename, channel_url=None):
    return {{'custom_nodes': []}}

cnr_utils.get_cnr_data = get_cnr_data
manager_core.get_data_by_mode = get_data_by_mode
manager_core.execute_install_script = Mock(return_value=True)
manager_core.platform.system = lambda: {system!r}

said = os.path.join(tmp, 'said.txt')
outputs = os.dup(1), os.dup(2)
with open(said, 'w') as f:
    sys.stdout.flush()
    os.dup2(f.fileno(), 1)
    os.dup2(f.fileno(), 2)
    result = asyncio.run(manager_core.gitclone_install({url!r}, instant_execution={instant_execution!r}))
    sys.stdout.flush()
    sys.stderr.flush()
    os.dup2(outputs[0], 1)
    os.dup2(outputs[1], 2)

secret = {secret!r}
folder = nodes / 'zz-private'
print(json.dumps({{
    'installed': result.result,
    'folders': sorted(path.name for path in nodes.iterdir()),
    'commits': [manager_core.git.Repo(path).git.rev_parse('HEAD') for path in (folder, folder / 'sub') if (path / '.git').exists()],
    'submodule': (folder / 'sub' / '__init__.py').exists(),
    'remote': manager_core.git.Repo(folder).git.remote('-v').split()[:2] if folder.exists() else None,
    'files with the secret': sorted(str(path.relative_to(tmp)) for path in pathlib.Path(tmp).rglob('*') if path.is_file() and path.name != 'said.txt' and secret.encode() in path.read_bytes()),
    'said the secret': secret in open(said).read() + str(result.msg),
}}))
'''


@pytest.fixture(params=[('Linux', True), ('Windows', False)], ids=['in the process', 'by the helper script'])
def install_as_on(request):
    system, instant_execution = request.param
    return lambda url, **environment: _run_child(INSTALL.format(url=url, system=system, instant_execution=instant_execution, secret=SECRET, environment=environment))


def test_clone_of_a_url_with_a_user_and_a_password_is_made_with_them_and_keeps_neither(install_as_on, private_host, tmp_path):
    host, granted = private_host

    left = install_as_on(f'http://user:{SECRET}@{host}/zz-private.git')

    assert left == {'installed': True, 'folders': ['zz-private'], 'submodule': True, 'remote': ['origin', f'http://{host}/zz-private.git'],
                    'commits': [git(tmp_path / 'private' / name, 'rev-parse', 'HEAD') for name in ('zz-private.git', 'zz-sub.git')],
                    'files with the secret': [], 'said the secret': False}
    assert sorted(set(granted)) == ['zz-private.git', 'zz-sub.git']


@pytest.mark.parametrize('url', ['http://user:wrong-{secret}@{host}/zz-private.git', 'http://user:{secret}@{host}/no-such-repository.git'])
def test_install_that_fails_says_no_password(install_as_on, private_host, url):
    host, _ = private_host

    left = install_as_on(url.format(secret=SECRET, host=host))

    assert (left['installed'], left['folders'], left['files with the secret'], left['said the secret']) == (False, [], [], False)


def test_clone_at_a_commit_is_at_that_commit_and_its_submodule_at_what_the_commit_names(install_as_on, private_host, tmp_path):
    host, _ = private_host
    first = git(tmp_path / 'private' / 'zz-private.git', 'rev-parse', 'HEAD~1')

    left = install_as_on(f'http://user:{SECRET}@{host}/zz-private.git@{first}')

    assert (left['installed'], left['commits']) == (True, [first, git(tmp_path / 'private' / 'zz-sub.git', 'rev-parse', 'HEAD~1')])


def test_clone_that_a_failed_checkout_leaves_has_no_user_and_no_password(private_host, tmp_path):
    host, _ = private_host

    left = _run_child(INSTALL.format(url=f'http://user:{SECRET}@{host}/zz-private.git@no-such-commit', system='Linux', instant_execution=True, secret=SECRET, environment={}))

    assert left == {'installed': False, 'folders': ['zz-private'], 'submodule': True, 'remote': ['origin', f'http://{host}/zz-private.git'],
                    'commits': [git(tmp_path / 'private' / name, 'rev-parse', 'HEAD') for name in ('zz-private.git', 'zz-sub.git')],
                    'files with the secret': [], 'said the secret': False}


def test_credential_helper_of_the_user_is_not_asked_and_not_given_the_password(install_as_on, private_host, monkeypatch, tmp_path):
    host, _ = private_host
    (tmp_path / 'gitconfig').write_text(f'[credential]\n\thelper = "!f() {{ echo $1 >> {tmp_path / "called"}; }}; f"\n')
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', str(tmp_path / 'gitconfig'))

    left = install_as_on(f'http://user:{SECRET}@{host}/zz-private.git')

    assert (left['installed'], (tmp_path / 'called').exists()) == (True, False)


def test_user_without_a_password_is_the_user_that_the_credential_helper_is_asked_for(install_as_on, private_host, monkeypatch, tmp_path):
    host, _ = private_host
    (tmp_path / 'gitconfig').write_text('[credential]\n\thelper = "!f() { grep -q username=user && echo password=' + SECRET + '; }; f"\n')
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', str(tmp_path / 'gitconfig'))

    left = install_as_on(f'http://user@{host}/zz-private.git')

    assert (left['installed'], left['folders'], left['remote']) == (True, ['zz-private'], ['origin', f'http://{host}/zz-private.git'])


def test_submodule_of_another_host_is_not_given_the_user_and_the_password(install_as_on, private_host):
    host, granted = private_host

    left = install_as_on(f'http://user:{SECRET}@{host}/zz-other-host.git')

    assert (left['installed'], sorted(set(granted)), left['files with the secret'], left['said the secret']) == (False, ['zz-other-host.git'], [], False)


def test_environment_with_an_empty_count_of_settings_for_git_is_no_error(install_as_on, private_host):
    host, _ = private_host

    assert install_as_on(f'http://user:{SECRET}@{host}/zz-private.git', GIT_CONFIG_COUNT='')['installed'] is True


def test_settings_for_git_that_the_environment_has_are_kept(install_as_on, private_host):
    host, _ = private_host

    left = install_as_on(f'http://user:{SECRET}@{host}/zz-private.git', GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='clone.defaultRemoteName', GIT_CONFIG_VALUE_0='upstream')

    assert (left['installed'], left['remote']) == (True, ['upstream', f'http://{host}/zz-private.git'])


def test_reason_of_a_git_error_is_the_line_where_git_says_why_without_the_credentials_of_an_address():
    assert _run_child('''
import git
error = git.GitCommandError(['git', 'pull'], 1, stderr="From https://host.invalid/x\\nerror: cannot pull from 'https://user:t0ken@host.invalid/x.git/'\\nfatal: no more\\n")
print(json.dumps(manager_core.failure_reason(error)))
''') == "error: cannot pull from 'https://host.invalid/x.git/'"


@pytest.mark.parametrize('said, reason', [
    ("unable to access 'https://user:pa'ss@host.invalid/x.git/': error 403", "unable to access 'https://host.invalid/x.git/': error 403"),
    ('unable to access "https://user:pa"ss@host.invalid/x.git/": error 403', 'unable to access "https://host.invalid/x.git/": error 403'),
    ("unable to access 'https://user:p@ss@host.invalid/x.git/'", "unable to access 'https://host.invalid/x.git/'"),
    ("unable to access 'https://user:pa:ss@host.invalid:8443/x.git/'", "unable to access 'https://host.invalid:8443/x.git/'"),
    ("unable to access 'https://user:p#s?s@host.invalid/x.git/'", "unable to access 'https://host.invalid/x.git/'"),
    ("repository 'HTTP://t0ken@host.invalid' not found", "repository 'HTTP://host.invalid' not found"),
    ("https://user:a'b@one.invalid/x and https://user:c\"d@two.invalid/y", "https://one.invalid/x and https://two.invalid/y"),
    ("unable to access 'https://host.invalid:8443/x.git/'", "unable to access 'https://host.invalid:8443/x.git/'"),
    ("https://host.invalid/x.git/ asks someone@example.invalid", "https://host.invalid/x.git/ asks someone@example.invalid"),
], ids=['quote', 'double-quote', 'at', 'colon', 'hash-and-question-mark', 'in-quotes-without-a-path', 'two-addresses', 'port-without-a-user', 'at-outside-an-address'])
def test_reason_is_the_message_of_git_without_the_user_and_the_password_of_an_address_whatever_characters_they_have(said, reason):
    assert _run_child(f'''
import git
error = git.GitCommandError(['git', 'clone'], 128, stderr={'fatal: ' + said!r})
print(json.dumps(manager_core.failure_reason(error)))
''') == 'fatal: ' + reason
