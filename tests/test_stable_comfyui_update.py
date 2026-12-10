"""The stable update of ComfyUI on a clone whose HEAD is detached at a tag and has no local `master`, as the portable build ships."""
from test_install_flags_config import _run_child


CLONE = '''
import pathlib, subprocess
from unittest.mock import Mock
core = manager_core
tmp = pathlib.Path(tmp)
core.execute_install_script = Mock(return_value=True)

def git(path, *args):
    return subprocess.run(['git', '-c', 'user.name=test', '-c', 'user.email=test@example.invalid', *args],
                          cwd=path, check=True, capture_output=True, text=True).stdout.strip()

origin, comfyui = tmp / 'origin', tmp / 'ComfyUI'
origin.mkdir()
git(origin, 'init', '-q', '-b', 'master')
for tag in ('v0.3.1', 'v0.3.2'):
    git(origin, 'commit', '-q', '--allow-empty', '-m', tag)
    git(origin, 'tag', tag)
git(origin, 'commit', '-q', '--allow-empty', '-m', 'a commit after the latest tag')
git(tmp, 'clone', '-q', str(origin), 'ComfyUI')
git(comfyui, 'checkout', '-q', 'v0.3.1')
git(comfyui, 'branch', '-D', 'master')
'''


def test_stable_update_of_a_clone_without_a_local_master_checks_out_the_latest_tag():
    assert _run_child(CLONE + '''
result = core.update_to_stable_comfyui(str(comfyui))
print()
print(json.dumps({'result': list(result), 'at': git(comfyui, 'describe', '--tags', '--exact-match'),
                  'install scripts': core.execute_install_script.call_count}))
''') == {'result': ['updated', 'v0.3.2'], 'at': 'v0.3.2', 'install scripts': 1}
