import pytest

from test_install_flags_config import _run_child

SCRIPT = '''
import asyncio, pathlib, subprocess
import cnr_utils

def git(path, *args):
    return subprocess.run(['git', '-c', 'user.name=test', '-c', 'user.email=test@example.invalid', *args],
                          cwd=path, check=True, capture_output=True, text=True).stdout.strip()

origin = pathlib.Path(tmp) / 'grp' / 'zz-pack'
origin.mkdir(parents=True)
git(origin, 'init', '-q')
for version in (1, 2):
    (origin / '__init__.py').write_text('VERSION = %d' % version)
    git(origin, 'add', '.')
    git(origin, 'commit', '-q', '-m', 'version %d' % version)
tip = git(origin, 'rev-parse', 'HEAD')
other = pathlib.Path(tmp) / 'other' / 'zz-pack'
other.mkdir(parents=True)
git(other, 'init', '-q')
(other / '__init__.py').write_text('ANOTHER = 1')
git(other, 'add', '.')
git(other, 'commit', '-q', '-m', 'another repository of the same name')
os.environ.update(GIT_CONFIG_COUNT='2', GIT_CONFIG_KEY_0='url.%s/%s/.insteadOf' % (tmp, 'grp' if CLONE_WORKS else 'gone'), GIT_CONFIG_VALUE_0='https://git.example.invalid/grp/',
                  GIT_CONFIG_KEY_1='url.%s/other/.insteadOf' % tmp, GIT_CONFIG_VALUE_1='https://git.example.invalid/other/')

nodes = pathlib.Path(tmp) / 'custom_nodes'
nodes.mkdir()
sys.modules['folder_paths'].get_folder_paths = lambda name: [str(nodes)]
manager_core.get_default_custom_nodes_path = lambda: str(nodes)
manager_core.get_config = lambda: {'network_mode': 'public', 'channel_url': manager_core.DEFAULT_CHANNEL, 'http_channel_enabled': False,
                                   'allow_git_url_install': True}
flags = []
manager_core.unified_manager.execute_install_script = lambda url, path, **given: flags.append(given) or True

async def registry(*args, **kwargs):
    return [{'id': 'zz-pack', 'repository': 'https://git.example.invalid/grp/zz-pack', 'latest_version': {'version': '1.0.0'}}]

async def channel(mode, filename, channel_url=None):
    return {'custom_nodes': LISTED_BY_THE_CHANNEL}

asked = []
cnr_utils.get_cnr_data = registry
cnr_utils.install_node = lambda node_id, version=None: asked.append([node_id, version])
manager_core.get_data_by_mode = channel
installed = FOLDER_OF_A_VERSION
if installed:
    (nodes / installed).mkdir(parents=True)
    (nodes / installed / 'pyproject.toml').write_text('[project]\\nname = "zz-pack"\\nversion = "1.0.0"\\n')
    (nodes / installed / '.tracking').write_text('pyproject.toml')
'''

INSTALL = '''
result = asyncio.run(manager_core.gitclone_install('https://git.example.invalid/grp/zz-pack', no_deps=True))
left = {str(path.relative_to(nodes)): 'the tip' if git(path, 'rev-parse', 'HEAD') == tip else 'a clone' for path in nodes.rglob('*') if (path / '.git').is_dir()}
left.update({str(path.relative_to(nodes)): 'version 1.0.0' for path in nodes.rglob('*') if (path / '.tracking').is_file()})
print(json.dumps({'installed': result.result, 'left': left, 'asked the registry for': asked, 'flags of the clone': flags}))
'''

ROUTE = '''
import ast, logging
from types import SimpleNamespace
from aiohttp import web
os.environ['LC_ALL'] = 'C'
source = (pathlib.Path(manager_core.__file__).parent / 'manager_server.py').read_text(encoding='utf-8')
handler = [node for node in ast.parse(source).body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in ('install_custom_node_git_url', 'git_url_install_allowed')]
scope = {'web': web, 'logging': logging, 'core': manager_core, 'git_utils': manager_core.git_utils, '_reject_non_json_content_type': lambda request: None,
         'routes': SimpleNamespace(post=lambda path: lambda handler: handler), 'is_dedicated_install_allowed': lambda flag, listen: True,
         'args': SimpleNamespace(listen='127.0.0.1')}
exec(compile(ast.Module(body=handler, type_ignores=[]), 'manager_server.py', 'exec'), scope)

for url in URLS:
    async def body():
        return {'url': url}

    answer = asyncio.run(scope['install_custom_node_git_url'](SimpleNamespace(json=body)))
print(json.dumps({'status': answer.status, 'content type': answer.content_type, 'text': answer.text and answer.text.replace(tmp, '<tmp>')}))
'''


ANOTHER_OF_THE_SAME_NAME = [{'id': 'zz-pack', 'title': 'zz-pack', 'author': 'other', 'install_type': 'git-clone', 'description': '',
                             'reference': 'https://git.example.invalid/other/zz-pack', 'files': ['https://git.example.invalid/other/zz-pack']}]


def install_by_url(folder_of_a_version=None, clone_works=True, channel=(), then=INSTALL):
    return _run_child((SCRIPT + then).replace('FOLDER_OF_A_VERSION', repr(folder_of_a_version)).replace('CLONE_WORKS', repr(clone_works)).replace('LISTED_BY_THE_CHANNEL', repr(list(channel))))


CLONED = {'installed': True, 'asked the registry for': [], 'flags of the clone': [{'no_deps': True}]}


def test_url_of_a_repository_that_the_registry_lists_is_cloned():
    assert install_by_url() == {**CLONED, 'left': {'zz-pack': 'the tip'}}


def test_url_is_what_is_cloned_when_the_channel_lists_another_repository_of_that_name():
    assert install_by_url(channel=ANOTHER_OF_THE_SAME_NAME) == {**CLONED, 'left': {'zz-pack': 'the tip'}}


@pytest.mark.parametrize('folder', ['zz-pack', '.disabled/zz-pack@1_0_0'], ids=['enabled', 'disabled'])
def test_url_of_a_nodepack_that_is_installed_at_a_version_is_cloned_and_the_version_is_disabled(folder):
    assert install_by_url(folder) == {**CLONED, 'left': {'zz-pack': 'the tip', '.disabled/zz-pack@1_0_0': 'version 1.0.0'}}


def test_enabled_version_is_enabled_again_when_the_clone_in_its_place_fails():
    assert install_by_url('zz-pack', clone_works=False) == {'installed': False, 'left': {'zz-pack': 'version 1.0.0'}, 'asked the registry for': [], 'flags of the clone': []}


CARRY_OUT = '''
result = asyncio.run(manager_core.gitclone_install(URL, no_deps=True))
print(json.dumps({'installed': result.result, 'reason': result.reason and result.reason.replace(tmp, '<tmp>')}))
'''


@pytest.mark.parametrize('url, reason', [
    ('https://git.example.invalid/other/yy-pack', "fatal: '<tmp>/other/yy-pack' does not appear to be a git repository"),
    ('https://git.example.invalid/grp/zz-pack', "fatal: '<tmp>/gone/zz-pack' does not appear to be a git repository"),
], ids=['unlisted', 'of-the-registry'])
def test_url_that_cannot_be_cloned_fails_with_what_git_said(url, reason):
    assert install_by_url(clone_works=False, then=CARRY_OUT.replace('URL', repr(url))) == {'installed': False, 'reason': reason}


def test_url_that_is_not_an_address_is_answered_with_the_reason():
    assert install_by_url(then=ROUTE.replace('URLS', repr(['git.example.invalid']))) == {
        'status': 400, 'content type': 'text/plain', 'text': "Invalid git url: 'git.example.invalid'"}


def test_url_of_a_nodepack_that_is_installed_is_answered_with_nothing_changed():
    url = 'https://git.example.invalid/grp/zz-pack'
    then = CARRY_OUT.replace('URL', repr(url)) + ROUTE.replace('URLS', repr([url]))
    assert install_by_url(then=then) == {'status': 200, 'content type': 'application/json', 'text': '{"changed": false}'}


def test_url_of_a_nodepack_that_is_not_installed_is_answered_with_the_install_it_scheduled():
    url = 'https://git.example.invalid/other/yy-pack'
    assert install_by_url(then=ROUTE.replace('URLS', repr([url]))) == {
        'status': 200, 'content type': 'application/json', 'text': '{"changed": true, "scheduled": "install"}'}


def test_url_of_a_nodepack_that_is_installed_and_whose_uninstall_is_scheduled_is_answered_with_the_canceled_uninstall():
    url = 'https://git.example.invalid/grp/zz-pack'
    then = CARRY_OUT.replace('URL', repr(url)) + """
manager_core.request_reserved_action('zz-pack', manager_core.unified_manager.check_uninstall('zz-pack', False))
""" + ROUTE.replace('URLS', repr([url]))
    assert install_by_url(then=then) == {
        'status': 200, 'content type': 'application/json', 'text': '{"changed": true, "canceled": "uninstall"}'}
