import asyncio
import importlib.util
import json
import logging
import os
import shutil
from types import SimpleNamespace

import pytest
from aiohttp import web

from legacy_html_testutil import PACKAGE, load_functions

SERVER = PACKAGE / "legacy/manager_server.py"

denied_by_mode = pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0,
                                    reason="a mode set with chmod denies nothing to root or on Windows")


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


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


def answer(files, route, query={"target": "saved"}):
    async def get_current_snapshot(custom_nodes_only=False):
        return {"comfyui": None, "git_custom_nodes": {}, "cnr_custom_nodes": {}, "file_custom_nodes": [], "pips": {}}

    context = SimpleNamespace(manager_snapshot_path=str(files.snapshots),
                              manager_startup_script_path=str(files.startup_scripts))
    timestamps = module("_timestamp_utils", PACKAGE / "common/timestamp_utils.py")
    core = load_functions(PACKAGE / "legacy/manager_core.py", {"save_snapshot_with_postfix"}, {
        "os": os, "json": json, "context": context, "get_current_snapshot": get_current_snapshot,
        "get_timestamp_for_path": timestamps.get_timestamp_for_path})
    server = load_functions(SERVER, {"remove_snapshot", "restore_snapshot", "save_snapshot"}, {
        "routes": web.RouteTableDef(), "web": web, "logging": logging, "os": os, "shutil": shutil,
        "context": context, "core": SimpleNamespace(**core),
        "manager_security": module("_manager_security", PACKAGE / "common/manager_security.py"),
        "is_allowed_security_level": lambda level: True})

    request = SimpleNamespace(content_type="application/json", rel_url=SimpleNamespace(query=query))
    response = asyncio.run(server[route](request))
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
def test_a_request_without_a_target_says_it_needs_one(files, route):
    assert answer(files, route, {}) == (400, "text/plain", "Missing 'target' query parameter")
    assert files.saved.exists()


@pytest.mark.parametrize("route", ["restore_snapshot", "remove_snapshot", "save_snapshot"])
def test_a_snapshot_request_that_succeeds_answers_200(files, route):
    assert answer(files, route)[0] == 200
