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
os.environ.update(GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='url.%s/grp/.insteadOf' % tmp,
                  GIT_CONFIG_VALUE_0='https://git.example.invalid/grp/')

nodes = pathlib.Path(tmp) / 'custom_nodes'
nodes.mkdir()
sys.modules['folder_paths'].get_folder_paths = lambda name: [str(nodes)]
manager_core.get_default_custom_nodes_path = lambda: str(nodes)
manager_core.get_config = lambda: {'network_mode': 'public', 'channel_url': manager_core.DEFAULT_CHANNEL, 'http_channel_enabled': False,
                                   'allow_git_url_install': True, 'git_clone_depth': DEPTH}
manager_core.unified_manager.execute_install_script = lambda url, path, **given: True

async def registry(*args, **kwargs):
    return []

async def channel(mode, filename, channel_url=None):
    return {'custom_nodes': []}

cnr_utils.get_cnr_data = registry
manager_core.get_data_by_mode = channel
'''

GITCLONE = '''
result = asyncio.run(manager_core.gitclone_install('https://git.example.invalid/grp/zz-pack', instant_execution=True, no_deps=True))
clone = nodes / 'zz-pack'
print(json.dumps({'installed': result.result, 'commits': int(git(clone, 'rev-list', '--count', 'HEAD')) if clone.is_dir() else -1}))
'''

REPO_INSTALL = '''
result = manager_core.unified_manager.repo_install('https://git.example.invalid/grp/zz-pack', str(nodes / 'zz-pack'), instant_execution=True, no_deps=True)
clone = nodes / 'zz-pack'
print(json.dumps({'installed': result.result, 'commits': int(git(clone, 'rev-list', '--count', 'HEAD')) if clone.is_dir() else -1}))
'''


def clone_commits(depth, then):
    return _run_child((SCRIPT + then).replace('DEPTH', repr(depth)))


@pytest.mark.parametrize('then', [GITCLONE, REPO_INSTALL], ids=['gitclone_install', 'repo_install'])
def test_clone_depth_one_keeps_only_the_tip_commit(then):
    assert clone_commits(1, then) == {'installed': True, 'commits': 1}


@pytest.mark.parametrize('then', [GITCLONE, REPO_INSTALL], ids=['gitclone_install', 'repo_install'])
def test_clone_without_a_depth_keeps_the_full_history(then):
    assert clone_commits(0, then) == {'installed': True, 'commits': 2}


SWITCH_TO_PARENT = '''
result = asyncio.run(manager_core.gitclone_install('https://git.example.invalid/grp/zz-pack', instant_execution=True, no_deps=True))
clone = nodes / 'zz-pack'
parent = git(origin, 'rev-parse', 'HEAD~1')
switched = manager_core.repo_switch_commit(str(clone), parent)
print(json.dumps({'installed': result.result, 'switched': switched, 'head_is_parent': git(clone, 'rev-parse', 'HEAD') == parent, 'version': (clone / '__init__.py').read_text().strip()}))
'''


def test_switch_commit_fetches_a_commit_missing_from_a_shallow_clone():
    assert clone_commits(1, SWITCH_TO_PARENT) == {'installed': True, 'switched': True, 'head_is_parent': True, 'version': 'VERSION = 1'}
