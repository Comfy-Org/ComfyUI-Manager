import ast
import asyncio
import copy
import heapq
import importlib.util
import json
import logging
import os
import platform
import sys
import threading
import time
import traceback
import uuid
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from aiohttp import web
from pydantic import ValidationError

from _install_flags_testutil import _import_real
from legacy_html_testutil import PACKAGE, load_functions
from legacy_html_testutil import generated_models


class Core:
    """The check of an update or a switch of ComfyUI answers `outcome(reserved_actions)`: a plan, which the queue schedules,
    or a refusal."""

    def __init__(self, outcome):
        self.outcome = outcome
        self.reserved_actions = None
        self.unified_manager = SimpleNamespace(reload=self.reload)
        self.version_str = "V"

    async def reload(self, *args, **kwargs):
        pass

    def check_update_comfyui(self, stable):
        return self.outcome(self.reserved_actions)

    def check_switch_comfyui(self, version):
        return self.outcome(self.reserved_actions)

    def is_comfyui_downgrade(self, tag):
        return False

    def take_back_put_off_deletion(self, outcome):
        pass

    def get_config(self):
        return {}

    def get_installed_node_packs(self):
        return {}

    def get_installed_pip_packages(self):
        return {}


def request(query=None, body=None):
    async def json_body():
        return body
    return SimpleNamespace(rel_url=SimpleNamespace(query=query or {}), json=json_body)


def run(monkeypatch, tmp_path, core, queue_request):
    models = generated_models(monkeypatch)
    spec = importlib.util.spec_from_file_location("_timestamp_utils", PACKAGE / "common/timestamp_utils.py")
    stamps = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(stamps)
    safe_path = load_functions(PACKAGE / "common/manager_security.py", {"is_safe_path_target", "get_safe_file_path"},
                               {"os": os, "Optional": Optional})
    sent = []

    namespace = {name: getattr(models, name) for name in dir(models) if not name.startswith("_")}
    namespace.update(
        asyncio=asyncio, copy=copy, heapq=heapq, json=json, logging=logging, os=os, platform=platform, sys=sys,
        threading=threading, time=time, traceback=traceback, uuid=uuid, Any=Any, Optional=Optional, web=web,
        ValidationError=ValidationError, get_now=stamps.get_now,
        get_timestamp_for_filename=stamps.get_timestamp_for_filename, core=core, args=SimpleNamespace(),
        folder_paths=SimpleNamespace(__file__=str(tmp_path / "ComfyUI/folder_paths.py")), model_dir_name_map={},
        context=SimpleNamespace(manager_batch_history_path=str(tmp_path)), reserved_actions=core.reserved_actions,
        security_utils=SimpleNamespace(reject_non_json_post=lambda request: None,
                                       is_allowed_security_level=lambda level: True,
                                       get_safe_file_path=safe_path["get_safe_file_path"]),
        PromptServer=SimpleNamespace(instance=SimpleNamespace(
            send_sync=lambda event, data, client_id=None: sent.append((event, data)))),
        MAXIMUM_HISTORY_SIZE=10000, SECURITY_MESSAGE_HIGH_P="",
    )
    path = PACKAGE / "glob/manager_server.py"
    names = {"TaskQueue", "task_worker", "update_comfyui", "comfyui_switch_version", "get_history"}
    nodes = [node for node in ast.parse(path.read_text(encoding="utf-8")).body if getattr(node, "name", None) in names]
    assert {node.name for node in nodes} == names
    for node in nodes:
        node.decorator_list = []
    exec(compile(ast.Module(nodes, []), str(path), "exec"), namespace)

    class NoWaitQueue(namespace["TaskQueue"]):
        def get(self, timeout):
            return super().get(0)

    namespace["task_queue"] = NoWaitQueue()

    async def page():
        queued = await namespace[queue_request[0]](queue_request[1])
        assert queued.status == 200
        await namespace["task_worker"]()
        history = await namespace["get_history"](request({"ui_id": "ui-1"}))
        batch_id = os.listdir(tmp_path)[0][:-len(".json")]
        batch = await namespace["get_history"](request({"id": batch_id}))
        return json.loads(history.text)["history"], json.loads(batch.text)

    history, batch = asyncio.run(page())
    completed = [data for event, data in sent if event == "cm-task-completed"]
    assert len(completed) == 1
    return SimpleNamespace(message=completed[0], history=history, batch=batch)


def update(is_stable):
    return "update_comfyui", request({"client_id": "client-1", "ui_id": "ui-1", "is_stable": is_stable})


def switch(version):
    return "comfyui_switch_version", request(body={"ver": version, "client_id": "client-1", "ui_id": "ui-1"})


def an_update_to_the_release(reserved_actions):
    return reserved_actions.Plan("update-comfyui", {"stable": True})


def an_update_to_nightly(reserved_actions):
    return reserved_actions.Plan("update-comfyui", {"stable": False})


def a_switch(reserved_actions):
    return reserved_actions.Plan("switch-comfyui", {"version": "v0.49.1", "from": "0" * 40})


def at_the_version(reserved_actions):
    return SimpleNamespace(result=True, action="skip", msg="ComfyUI is already at v0.49.1")


def refused(reserved_actions):
    return SimpleNamespace(result=False, action="update-comfyui", msg="ComfyUI has no remote to update from")


@pytest.fixture
def scheduled(core, monkeypatch, tmp_path_factory):
    core.reserved_actions = _import_real("comfyui_manager.common.reserved_actions")
    # not in tmp_path, which holds the batch record alone
    monkeypatch.setattr(core.reserved_actions.context, "manager_startup_script_path", str(tmp_path_factory.mktemp("startup-scripts")))


@pytest.mark.parametrize("core, queue_request, result, status", [
    (Core(an_update_to_the_release), update("true"), "success", "success"),
    (Core(an_update_to_nightly), update("false"), "success", "success"),
    (Core(a_switch), switch("v0.49.1"), "success", "success"),
    (Core(at_the_version), switch("v0.49.1"), "skip", "skip"),
    (Core(refused), update("true"), "ComfyUI has no remote to update from", "error"),
], ids=["update to the stable version scheduled", "update to nightly scheduled", "switch scheduled", "already at the version",
        "refused"])
def test_a_client_is_told_the_result_of_a_comfyui_update_with_its_status(monkeypatch, tmp_path, scheduled, core, queue_request,
                                                                          result, status):
    told = run(monkeypatch, tmp_path, core, queue_request)

    assert (told.message["kind"], told.message["result"], told.message["status"]["status_str"]) == \
        ("update-comfyui", result, status)
    assert (told.message["state"]["history"]["ui-1"]["result"],
            told.message["state"]["history"]["ui-1"]["status"]["status_str"]) == (result, status)
    assert (told.history["result"], told.history["status"]["status_str"]) == (result, status)


@pytest.mark.parametrize("core, queue_request, counts", [
    (Core(an_update_to_the_release), update("true"), ("success", 1, 0, 0)),
    (Core(an_update_to_nightly), update("false"), ("success", 1, 0, 0)),
    (Core(a_switch), switch("v0.49.1"), ("success", 1, 0, 0)),
    (Core(at_the_version), switch("v0.49.1"), ("skipped", 0, 0, 1)),
    (Core(refused), update("true"), ("failed", 0, 1, 0)),
], ids=["update to the stable version scheduled", "update to nightly scheduled", "switch scheduled", "already at the version",
        "refused"])
def test_the_batch_record_counts_a_comfyui_update_by_its_outcome(monkeypatch, tmp_path, scheduled, core, queue_request, counts):
    batch = run(monkeypatch, tmp_path, core, queue_request).batch

    assert (batch["operations"][0]["result"], batch["successful_operations"], batch["failed_operations"],
            batch["skipped_operations"]) == counts
