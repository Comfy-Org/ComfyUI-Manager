import pytest

from test_install_flags_config import _run_child

SCRIPT = '''
import ast, asyncio, io, itertools, pathlib, subprocess
from types import SimpleNamespace
from unittest.mock import Mock
import cnr_utils
core = manager_core

def git(path, *args):
    return subprocess.run(['git', '-c', 'user.name=test', '-c', 'user.email=test@example.invalid', *args],
                          cwd=path, check=True, capture_output=True, text=True).stdout.strip()

URL = 'https://github.com/grp/zz.pack'
SHAPES = [URL + '?tab=readme-ov-file', URL + '#readme', 'git@github.com:grp/zz.pack.git']
origin = pathlib.Path(tmp) / 'grp' / 'zz.pack'
origin.mkdir(parents=True)
git(origin, 'init', '-q')
(origin / '__init__.py').write_text('NODE_CLASS_MAPPINGS = {}')
git(origin, 'add', '.')
git(origin, 'commit', '-q', '-m', 'one')
(origin.parent / 'zz.pack.git').symlink_to(origin)
os.environ.update(GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='url.%s/grp/.insteadOf' % tmp, GIT_CONFIG_VALUE_0='https://github.com/grp/')

sys.modules['folder_paths'].get_folder_paths = lambda name: [str(nodes)]
core.get_default_custom_nodes_path = lambda: str(nodes)
core.get_config = lambda: {'network_mode': 'public', 'channel_url': core.DEFAULT_CHANNEL, 'http_channel_enabled': False}
core.valid_channels.add(core.DEFAULT_CHANNEL)

async def get_cnr_data(*args, **kwargs):
    return []

async def get_data_by_mode(mode, filename, channel_url=None):
    return {'custom_nodes': [{'author': 'grp', 'title': 'zz.pack', 'reference': URL, 'files': [URL], 'install_type': 'git-clone', 'description': ''}]}

cnr_utils.get_cnr_data = get_cnr_data
core.get_data_by_mode = get_data_by_mode
core.execute_install_script = Mock(return_value=True)

fresh = itertools.count()

def start(*installed):
    global nodes
    nodes = pathlib.Path(tmp) / f'custom_nodes-{next(fresh)}'
    nodes.mkdir()
    for folder in installed:
        git(nodes, 'clone', '-q', URL, folder)
    core.unified_manager = core.UnifiedManager()
    core.unified_manager.execute_install_script = Mock(return_value=True)
    asyncio.run(core.unified_manager.reload('cache'))

def clones():
    return sorted(path.relative_to(nodes).as_posix() for path in nodes.rglob('*') if (path / '.git').is_dir())

def shown(msg):
    return msg and msg.replace(str(nodes) + os.sep, '<custom_nodes>/')

def by_url(url):
    result = asyncio.run(core.gitclone_install(url, no_deps=True))
    return [result.result, shown(result.msg), clones()]

def cm_cli_install(url):
    path = pathlib.Path(core.__file__).parent.parent / 'cm-cli.py'
    found = [node for node in ast.parse(path.read_text(encoding='utf-8')).body if isinstance(node, ast.FunctionDef) and node.name == 'install_node']
    namespace = {'asyncio': asyncio, 'sys': sys, 'core': core, 'git_utils': core.git_utils, 'unified_manager': core.unified_manager,
                 'cmd_ctx': SimpleNamespace(channel='default', mode='cache', no_deps=True), 'print': lambda *objects, **kwargs: None}
    exec(compile(ast.Module(found, []), str(path), 'exec'), namespace)
    namespace['install_node'](url)
    return clones()

out = {}
for url in [URL, URL + '.git', URL + '/', URL + '.git/']:
    start()
    out[url] = by_url(url)
start()
by_url(URL)
result = asyncio.run(core.unified_manager.install_by_id('zz.pack', 'unknown', core.DEFAULT_CHANNEL, 'cache'))
out['the list after the url'] = [result.result, shown(result.msg), clones()]
start('zz')
out['again over the short folder'] = by_url(URL)
for url in SHAPES:
    start()
    out[url] = by_url(url)
    start('zz')
    out[url + ' over the short folder'] = by_url(url)
start()
out['cm-cli'] = cm_cli_install(URL)
print(json.dumps(out))
'''

URL = 'https://github.com/grp/zz.pack'
SHAPES = [URL + '?tab=readme-ov-file', URL + '#readme', 'git@github.com:grp/zz.pack.git']


@pytest.fixture(scope='module')
def installed():
    return _run_child(SCRIPT)


@pytest.mark.parametrize('url', [URL, URL + '.git', URL + '/', URL + '.git/'])
def test_url_is_cloned_into_the_folder_named_after_the_repository(installed, url):
    assert installed[url] == [True, None, ['zz.pack']]


def test_install_from_the_list_after_the_url_install_makes_no_second_clone(installed):
    assert installed['the list after the url'] == [False, 'Install path already exists: <custom_nodes>/zz.pack', ['zz.pack']]


def test_url_of_the_repository_in_the_folder_of_an_earlier_url_install_is_answered_as_installed_and_not_cloned_again(installed):
    assert installed['again over the short folder'] == [True, None, ['zz']]


def test_cm_cli_install_of_the_url_clones_into_the_folder_named_after_the_repository(installed):
    assert installed['cm-cli'] == ['zz.pack']


@pytest.mark.parametrize('url', SHAPES)
def test_url_of_another_shape_is_cloned_into_the_folder_named_after_the_repository(installed, url):
    assert installed[url] == [True, None, ['zz.pack']]


@pytest.mark.parametrize('url', SHAPES)
def test_url_of_another_shape_of_the_repository_in_the_folder_of_an_earlier_url_install_is_answered_as_installed_and_not_cloned_again(installed, url):
    assert installed[url + ' over the short folder'] == [True, None, ['zz']]
