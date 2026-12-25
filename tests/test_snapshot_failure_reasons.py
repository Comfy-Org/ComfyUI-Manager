import asyncio
import json
import logging
import os
import shutil
from datetime import datetime
from types import SimpleNamespace

import pytest
from aiohttp import web

from test_comfyui_downgrade_level import functions

SERVER = {"is_allowed_security_level", "security_403_response", "_reject_non_json_content_type",
          "get_safe_snapshot_path", "remove_snapshot", "restore_snapshot", "save_snapshot"}
BODY_REASON = "Invalid request body: expected JSON object with a 'target' field"
denied_by_mode = pytest.mark.skipif(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                                    reason="needs a file or a folder that its mode keeps from this process")


@pytest.fixture
def files(tmp_path):
    snapshots = tmp_path / "snapshots"
    snapshots.mkdir()
    (snapshots / "saved.json").write_text("{}", encoding="utf-8")
    startup_scripts = tmp_path / "startup-scripts"
    yield SimpleNamespace(snapshots=snapshots, saved=snapshots / "saved.json", startup_scripts=startup_scripts)
    for path in (snapshots, snapshots / "saved.json", startup_scripts):
        if path.exists():
            path.chmod(0o700)


def answer(files, route, body='{"target": "saved"}'):
    async def get_current_snapshot(custom_nodes_only=False):
        return {"comfyui": None, "git_custom_nodes": {}, "cnr_custom_nodes": {}, "file_custom_nodes": [], "pips": {}}

    core = {"os": os, "json": json, "datetime": datetime, "manager_snapshot_path": str(files.snapshots),
            "get_current_snapshot": get_current_snapshot}
    exec(functions("manager_core.py", {"save_snapshot_with_postfix"}), core)
    server = {
        "routes": web.RouteTableDef(), "web": web, "logging": logging, "os": os, "shutil": shutil,
        "is_local_mode": True,
        "core": SimpleNamespace(get_config=lambda: {"security_level": "normal-"},
                                manager_snapshot_path=str(files.snapshots),
                                manager_startup_script_path=str(files.startup_scripts),
                                save_snapshot_with_postfix=core["save_snapshot_with_postfix"]),
        "manager_migration": SimpleNamespace(has_system_user_api=lambda: True),
    }
    exec(functions("manager_server.py", SERVER), server)

    async def read_json():
        return json.loads(body)

    response = asyncio.run(server[route](SimpleNamespace(json=read_json, content_type="application/json")))
    return response.status, response.content_type, response.text


@denied_by_mode
def test_a_restore_of_a_snapshot_that_cannot_be_read_says_permission_denied(files, caplog):
    files.saved.chmod(0o000)

    assert answer(files, "restore_snapshot") == (400, "text/plain", "Permission denied")
    assert not (files.startup_scripts / "restore-snapshot.json").exists()
    assert str(files.saved) in caplog.text


@denied_by_mode
def test_a_restore_into_a_folder_that_cannot_be_written_says_permission_denied(files, caplog):
    files.startup_scripts.mkdir(mode=0o500)

    assert answer(files, "restore_snapshot") == (400, "text/plain", "Permission denied")
    assert str(files.startup_scripts) in caplog.text


def test_a_restore_of_a_snapshot_that_is_gone_says_it_was_not_found(files):
    files.saved.unlink()

    assert answer(files, "restore_snapshot") == (400, "text/plain", "Snapshot file not found")


@denied_by_mode
def test_a_removal_from_a_folder_that_cannot_be_written_says_permission_denied(files, caplog):
    files.snapshots.chmod(0o500)

    assert answer(files, "remove_snapshot") == (400, "text/plain", "Permission denied")
    assert files.saved.exists()
    assert str(files.saved) in caplog.text


@denied_by_mode
def test_a_save_into_a_folder_that_cannot_be_written_says_permission_denied(files, caplog):
    files.snapshots.chmod(0o500)

    assert answer(files, "save_snapshot") == (400, "text/plain", "Permission denied")
    assert str(files.snapshots) in caplog.text


@pytest.mark.parametrize("route", ["restore_snapshot", "remove_snapshot"])
@pytest.mark.parametrize("body", ["saved", "{}", "[]", '{"target": null}', '{"target": 1}'],
                         ids=["not JSON", "no target", "a list", "null", "a number"])
def test_a_body_without_a_snapshot_name_says_what_the_body_needs(files, route, body):
    assert answer(files, route, body) == (400, "text/plain", BODY_REASON)
    assert files.saved.exists()


@pytest.mark.parametrize("route", ["restore_snapshot", "remove_snapshot", "save_snapshot"])
def test_a_snapshot_request_that_succeeds_answers_200(files, route):
    assert answer(files, route)[0] == 200
