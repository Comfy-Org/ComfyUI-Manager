"""An update whose fetch fails is a failure, not an update with nothing to do."""
import subprocess
from unittest.mock import Mock

import pytest

from _install_flags_testutil import GIT_LOCATION
from test_snapshot_restore_pins import core  # noqa: F401


def git(path, *args):
    subprocess.run(['git', '-c', 'user.name=test', '-c', 'user.email=test@example.invalid', *args],
                   cwd=path, check=True, capture_output=True)


@pytest.fixture
def pack(core, monkeypatch, tmp_path):  # noqa: F811
    for name in GIT_LOCATION:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(core, 'execute_install_script', Mock(return_value=True))
    origin = tmp_path / 'origin'
    origin.mkdir()
    git(origin, 'init', '-q', '-b', 'main')
    git(origin, 'commit', '-q', '--allow-empty', '-m', 'version 1')
    git(tmp_path, 'clone', '-q', str(origin), 'pack')
    git(origin, 'commit', '-q', '--allow-empty', '-m', 'version 2')
    origin.rename(tmp_path / 'origin.away')
    return tmp_path / 'pack'


def test_update_of_a_nodepack_whose_origin_cannot_be_reached_fails(core, pack):  # noqa: F811
    res = core.UnifiedManager().repo_update(str(pack))

    assert (res.result, res.action) == (False, 'update-git')
    assert res.msg.startswith(f'Failed to fetch: {pack}')
    assert core.execute_install_script.call_count == 0


def test_update_of_comfyui_whose_origin_cannot_be_reached_fails(core, pack):  # noqa: F811
    assert core.update_path(str(pack)) == 'fail'
    assert core.execute_install_script.call_count == 0
