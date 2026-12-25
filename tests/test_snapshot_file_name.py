"""A request names a snapshot. Its file is in the snapshot folder, or the name is refused.

Each case runs with the path rules of POSIX and of Windows, whatever the machine.
"""
import ntpath
import posixpath
from types import SimpleNamespace

import pytest

from test_comfyui_downgrade_level import functions

FOLDERS = {"posix": (posixpath, "/user/snapshots"), "windows": (ntpath, r"C:\user\snapshots")}
NAMES = ["", "saved", "my snapshot", "v1.2", "a..b", "..", "sub/saved", "sub\\saved", "/saved", "\\saved", "saved\x00",
         "D:saved", "saved:1"]


@pytest.fixture(params=FOLDERS)
def folder(request):
    path, name = FOLDERS[request.param]
    namespace = {"os": SimpleNamespace(path=path), "core": SimpleNamespace(manager_snapshot_path=name)}
    exec(functions("manager_server.py", {"get_safe_snapshot_path"}), namespace)
    return SimpleNamespace(path=path, name=name, snapshot_path=namespace["get_safe_snapshot_path"])


@pytest.mark.parametrize("name", ["2026-12-23_10-00-00_snapshot", "my snapshot", "v1.2"])
def test_a_snapshot_name_gives_its_file_in_the_snapshot_folder(folder, name):
    assert folder.snapshot_path(name) == folder.path.join(folder.name, f"{name}.json")


@pytest.mark.parametrize("name", ["sub/saved", "sub\\saved", "..", "a..b", "saved\x00"])
def test_a_name_that_is_a_path_is_refused(folder, name):
    assert folder.snapshot_path(name) is None


@pytest.mark.parametrize("name", NAMES)
def test_a_name_gives_a_file_in_the_snapshot_folder_or_is_refused(folder, name):
    found = folder.snapshot_path(name)

    assert found is None or folder.path.dirname(folder.path.abspath(found)) == folder.name
