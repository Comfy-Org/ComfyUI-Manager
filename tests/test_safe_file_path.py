"""A request names a snapshot or a batch history. Its file is in the folder, or the name is refused.

Each case runs with the path rules of POSIX and of Windows, whatever the machine.
"""
import ntpath
import posixpath
from types import SimpleNamespace
from typing import Optional

import pytest

from legacy_html_testutil import PACKAGE, load_functions

FOLDERS = {"posix": (posixpath, "/user/snapshots"), "windows": (ntpath, r"C:\user\snapshots")}
NAMES = ["", "saved", "my snapshot", "v1.2", "a..b", "..", "sub/saved", "sub\\saved", "/saved", "\\saved", "saved\x00",
         "D:saved", "saved:1"]


@pytest.fixture(params=FOLDERS)
def folder(request):
    path, name = FOLDERS[request.param]
    file_path = load_functions(PACKAGE / "common/manager_security.py", {"is_safe_path_target", "get_safe_file_path"},
                               {"os": SimpleNamespace(path=path), "Optional": Optional})["get_safe_file_path"]
    return SimpleNamespace(path=path, name=name, file_path=lambda target: file_path(target, name))


@pytest.mark.parametrize("name", ["2026-12-23_10-00-00_snapshot", "my snapshot", "v1.2"])
def test_a_name_gives_its_file_in_the_folder(folder, name):
    assert folder.file_path(name) == folder.path.join(folder.name, f"{name}.json")


@pytest.mark.parametrize("name", ["sub/saved", "sub\\saved", "..", "a..b", "saved\x00"])
def test_a_name_that_is_a_path_is_refused(folder, name):
    assert folder.file_path(name) is None


@pytest.mark.parametrize("name", NAMES)
def test_a_name_gives_a_file_in_the_folder_or_is_refused(folder, name):
    found = folder.file_path(name)

    assert found is None or folder.path.dirname(folder.path.abspath(found)) == folder.name
