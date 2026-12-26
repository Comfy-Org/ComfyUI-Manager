"""`cm-cli save-snapshot --output <path>` says where the snapshot was saved.

The name was taken from the text between the last two dots of the path, so a snapshot saved
into `backup.2026.12.25.json` was said to be saved as `25.json`, and every other `.json`
path lost its folder. A `.yaml` path was already said whole.
"""
import asyncio
import json
import os
from types import SimpleNamespace

import pytest

from legacy_html_testutil import PACKAGE, load_functions

YAML = SimpleNamespace(dump=lambda data, file, **options: file.write(json.dumps(data)))
SNAPSHOT = {"comfyui": None, "git_custom_nodes": {}, "cnr_custom_nodes": {}, "file_custom_nodes": [], "pips": {}}
cores = pytest.mark.parametrize("core", ["glob", "legacy"])


def save(core, snapshots, *args):
    async def get_current_snapshot(custom_nodes_only=False):
        return SNAPSHOT

    loaded = load_functions(PACKAGE / core / "manager_core.py", {"save_snapshot_with_postfix"}, {
        "os": os, "json": json, "yaml": YAML, "context": SimpleNamespace(manager_snapshot_path=str(snapshots)),
        "get_current_snapshot": get_current_snapshot, "get_timestamp_for_path": lambda: "2026-12-25_10-00-00"})
    return asyncio.run(loaded["save_snapshot_with_postfix"](*args))


@cores
@pytest.mark.parametrize("name", ["snapshot.json", "backup.2026.12.25.json", "my.snapshot.yaml"])
def test_a_snapshot_saved_to_a_path_is_said_to_be_saved_there(tmp_path, core, name):
    path = str(tmp_path / name)

    assert save(core, tmp_path / "snapshots", "snapshot", path) == path
    assert os.path.isfile(path)


@cores
def test_a_snapshot_saved_to_the_snapshot_folder_is_said_by_its_name(tmp_path, core):
    snapshots = tmp_path / "snapshots"
    snapshots.mkdir()

    name = save(core, snapshots, "snapshot")

    assert name == "2026-12-25_10-00-00_snapshot.json"
    assert os.listdir(snapshots) == [name]
    assert json.loads((snapshots / name).read_text(encoding="utf-8")) == SNAPSHOT
