"""The stable update of ComfyUI on a clone whose HEAD is detached at a tag and has no local `master`, as the portable build ships."""
import subprocess
from unittest.mock import Mock

import pytest

from _install_flags_testutil import GIT_LOCATION
from test_snapshot_restore_pins import core  # noqa: F401


def git(path, *args):
    return subprocess.run(['git', '-c', 'user.name=test', '-c', 'user.email=test@example.invalid', *args],
                          cwd=path, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def comfyui(monkeypatch, tmp_path):
    for name in GIT_LOCATION:
        monkeypatch.delenv(name, raising=False)
    origin = tmp_path / 'origin'
    origin.mkdir()
    git(origin, 'init', '-q', '-b', 'master')
    for tag in ('v0.3.1', 'v0.3.2'):
        git(origin, 'commit', '-q', '--allow-empty', '-m', tag)
        git(origin, 'tag', tag)
    git(origin, 'commit', '-q', '--allow-empty', '-m', 'a commit after the latest tag')
    git(tmp_path, 'clone', '-q', str(origin), 'ComfyUI')
    comfyui = tmp_path / 'ComfyUI'
    git(comfyui, 'checkout', '-q', 'v0.3.1')
    git(comfyui, 'branch', '-D', 'master')
    return comfyui


def test_stable_update_of_a_clone_without_a_local_master_checks_out_the_latest_tag(core, monkeypatch, comfyui):  # noqa: F811
    install_script = Mock(return_value=True)
    monkeypatch.setattr(core, 'execute_install_script', install_script)

    assert core.update_to_stable_comfyui(str(comfyui)) == ('updated', 'v0.3.2')

    assert git(comfyui, 'describe', '--tags', '--exact-match') == 'v0.3.2'
    assert install_script.call_count == 1
