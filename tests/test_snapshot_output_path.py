"""`cm-cli save-snapshot --output <path>` says where the snapshot was saved.

The name was taken from the text between the last two dots of the path, so a snapshot saved
into `backup.2026.12.25.json` was said to be saved as `25.json`, and every other `.json`
path lost its folder. A `.yaml` path was already said whole.
"""
import asyncio
import json
import os
from datetime import datetime
from types import SimpleNamespace

import pytest

from test_comfyui_downgrade_level import functions

YAML = SimpleNamespace(dump=lambda data, file, **options: file.write(json.dumps(data)))
SNAPSHOT = {"comfyui": None, "git_custom_nodes": {}, "cnr_custom_nodes": {}, "file_custom_nodes": [], "pips": {}}


def save(snapshots, *args):
    async def get_current_snapshot(custom_nodes_only=False):
        return SNAPSHOT

    core = {"os": os, "json": json, "yaml": YAML, "datetime": datetime, "manager_snapshot_path": str(snapshots),
            "get_current_snapshot": get_current_snapshot}
    exec(functions("manager_core.py", {"save_snapshot_with_postfix"}), core)
    return asyncio.run(core["save_snapshot_with_postfix"](*args))


@pytest.mark.parametrize("name", ["snapshot.json", "backup.2026.12.25.json", "my.snapshot.yaml"])
def test_a_snapshot_saved_to_a_path_is_said_to_be_saved_there(tmp_path, name):
    path = str(tmp_path / name)

    assert save(tmp_path / "snapshots", "snapshot", path) == path
    assert os.path.isfile(path)


def test_a_snapshot_saved_to_the_snapshot_folder_is_said_by_its_name(tmp_path):
    snapshots = tmp_path / "snapshots"
    snapshots.mkdir()

    name = save(snapshots, "snapshot")

    assert name.endswith("_snapshot.json")
    assert os.listdir(snapshots) == [name]
    assert json.loads((snapshots / name).read_text(encoding="utf-8")) == SNAPSHOT
