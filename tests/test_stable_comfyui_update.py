"""The stable update of ComfyUI on a clone whose HEAD is detached at an older tag, with or without a local `master`."""
import subprocess
from unittest.mock import Mock

import pytest

from _install_flags_testutil import GIT_LOCATION
from test_snapshot_restore_pins import core  # noqa: F401


def git(path, *args):
    return subprocess.run(['git', '-c', 'user.name=test', '-c', 'user.email=test@example.invalid', *args],
                          cwd=path, check=True, capture_output=True, text=True).stdout.strip()


def update(manager_core, monkeypatch, tmp_path, start, local_master, commit_after_latest_tag):
    for name in GIT_LOCATION:
        monkeypatch.delenv(name, raising=False)
    install_script = Mock(return_value=True)
    monkeypatch.setattr(manager_core, 'execute_install_script', install_script)
    origin = tmp_path / 'origin'
    origin.mkdir()
    git(origin, 'init', '-q', '-b', 'master')
    for tag in ('v0.3.1', 'v0.3.2'):
        git(origin, 'commit', '-q', '--allow-empty', '-m', tag)
        git(origin, 'tag', tag)
    if commit_after_latest_tag:
        git(origin, 'commit', '-q', '--allow-empty', '-m', 'a commit after the latest tag')
    git(tmp_path, 'clone', '-q', str(origin), 'ComfyUI')
    comfyui = tmp_path / 'ComfyUI'
    git(comfyui, 'checkout', '-q', start)
    if not local_master:
        git(comfyui, 'branch', '-D', 'master')

    result = manager_core.update_to_stable_comfyui(str(comfyui))
    return {'result': result, 'at': git(comfyui, 'describe', '--tags', '--exact-match'), 'install scripts': install_script.call_count}


@pytest.mark.parametrize('local_master, commit_after_latest_tag', [
    (False, True),
    (False, False),
    (True, False),
    (True, True),
], ids=['no-local-master', 'no-local-master-master-at-the-latest-tag', 'master-at-the-latest-tag', 'master-after-the-latest-tag'])
def test_stable_update_from_an_older_tag_checks_out_the_latest_tag_and_runs_its_install_script(core, monkeypatch, tmp_path, local_master, commit_after_latest_tag):  # noqa: F811
    assert update(core, monkeypatch, tmp_path, 'v0.3.1', local_master, commit_after_latest_tag) == \
        {'result': ('updated', 'v0.3.2'), 'at': 'v0.3.2', 'install scripts': 1}


@pytest.mark.parametrize('local_master', [False, True], ids=['no-local-master', 'local-master'])
def test_stable_update_at_the_latest_tag_is_skipped(core, monkeypatch, tmp_path, local_master):  # noqa: F811
    assert update(core, monkeypatch, tmp_path, 'v0.3.2', local_master, True) == \
        {'result': ('skip', None), 'at': 'v0.3.2', 'install scripts': 0}
