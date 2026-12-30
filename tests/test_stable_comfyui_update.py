"""The stable update of ComfyUI that the start carries out, on a clone whose HEAD is detached at an older tag, with or without a local `master`."""
import pytest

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
if commit_after_latest_tag:
    git(origin, 'commit', '-q', '--allow-empty', '-m', 'a commit after the latest tag')
git(tmp, 'clone', '-q', str(origin), 'ComfyUI')
git(comfyui, 'checkout', '-q', start)
if not local_master:
    git(comfyui, 'branch', '-D', 'master')

core.comfy_path = str(comfyui)
outcome = core.update_comfyui(True)
result = [outcome.result, outcome.action, outcome.msg]
print()
print(json.dumps({'result': result, 'at': git(comfyui, 'describe', '--tags', '--exact-match'),
                  'install scripts': core.execute_install_script.call_count}))
'''


def update(start, local_master, commit_after_latest_tag):
    return _run_child(f'start, local_master, commit_after_latest_tag = {start!r}, {local_master}, {commit_after_latest_tag}\n' + CLONE)


@pytest.mark.parametrize('local_master, commit_after_latest_tag', [
    (False, True),
    (False, False),
    (True, False),
    (True, True),
], ids=['no-local-master', 'no-local-master-master-at-the-latest-tag', 'master-at-the-latest-tag', 'master-after-the-latest-tag'])
def test_stable_update_from_an_older_tag_checks_out_the_latest_tag(local_master, commit_after_latest_tag):
    assert update('v0.3.1', local_master, commit_after_latest_tag) == {'result': [True, 'update-comfyui', 'v0.3.2'], 'at': 'v0.3.2', 'install scripts': 0}


@pytest.mark.parametrize('local_master', [False, True], ids=['no-local-master', 'local-master'])
def test_stable_update_at_the_latest_tag_is_skipped(local_master):
    assert update('v0.3.2', local_master, True) == {'result': [True, 'skip', 'ComfyUI is already up to date.'], 'at': 'v0.3.2', 'install scripts': 0}
