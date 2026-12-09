"""An update whose fetch fails is a failure, not an update with nothing to do."""
from test_install_flags_config import _run_child


CLONE = '''
import pathlib, subprocess
from unittest.mock import Mock
core = manager_core
tmp = pathlib.Path(tmp)
(tmp / 'folder_paths.py').touch()
os.environ['COMFYUI_PATH'] = str(tmp)
core.execute_install_script = Mock(return_value=True)

def git(path, *args):
    return subprocess.run(['git', '-c', 'user.name=test', '-c', 'user.email=test@example.invalid', *args],
                          cwd=path, check=True, capture_output=True, text=True).stdout.strip()

origin, pack = tmp / 'origin', tmp / 'pack'
origin.mkdir()
git(origin, 'init', '-q', '-b', 'main')
git(origin, 'commit', '-q', '--allow-empty', '-m', 'version 1')
git(tmp, 'clone', '-q', str(origin), 'pack')
git(origin, 'commit', '-q', '--allow-empty', '-m', 'version 2')
origin.rename(tmp / 'origin.away')
'''


def test_update_of_a_nodepack_whose_origin_cannot_be_reached_fails():
    assert _run_child(CLONE + '''
res = core.UnifiedManager().repo_update(str(pack))
print()
print(json.dumps({'result': res.result, 'action': res.action, 'fetch failed': res.msg.startswith('Failed to fetch: ' + str(pack)),
                  'install scripts': core.execute_install_script.call_count}))
''') == {'result': False, 'action': 'update-git', 'fetch failed': True, 'install scripts': 0}


def test_update_of_comfyui_whose_origin_cannot_be_reached_fails():
    assert _run_child(CLONE + '''
print()
print(json.dumps({'result': core.update_path(str(pack)), 'install scripts': core.execute_install_script.call_count}))
''') == {'result': 'fail', 'install scripts': 0}
