import ast
import asyncio
import importlib.util
import json
import logging
import os
import runpy
import threading
from types import SimpleNamespace

import pytest
from aiohttp import web

from _install_flags_testutil import import_reader
from legacy_html_testutil import PACKAGE
from test_safe_file_path import FOLDERS, NAMES as FILE_NAMES

SERVER = PACKAGE / "legacy/manager_server.py"
MESSAGES = runpy.run_path(str(PACKAGE / "common/security_messages.py"))
NAMES = {"Refusal", "is_allowed_security_level", "_dedicated_install_allowed", "queue_batch",
         "_queue_node_install", "asks_for_an_enable", "_install_target", "_uninstall_custom_node", "_install_model"}
REGISTERED = {"id": "registered-pack", "version": "1.0.0", "files": ["https://example.test/registered"]}
UNREGISTERED = {"id": "https://example.test/unregistered", "version": "unknown", "files": ["https://example.test/unregistered"]}
NO_VERSION = dict(REGISTERED, selected_version="unknown")
MODEL = {"id": "model-x", "name": "Model X", "filename": "model-x.safetensors", "url": "https://example.test/model-x.safetensors"}


def manager_security():
    spec = importlib.util.spec_from_file_location("_manager_security", PACKAGE / "common/manager_security.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def post(body, security_level="normal", allow_git_url_install=False, rules=None):
    queued = []
    security = manager_security()
    path, history = FOLDERS[rules] if rules else (os.path, os.path.abspath("batch_history"))
    security.os = SimpleNamespace(path=path)

    async def high_risk(files, pip_packages):
        return "high+"

    namespace = {
        "web": web, "json": json, "os": os, "logging": logging, "threading": threading,
        "routes": SimpleNamespace(post=lambda path: lambda handler: handler),
        "manager_security": security, "args": SimpleNamespace(listen="127.0.0.1"), "is_local_mode": True,
        "context": SimpleNamespace(manager_batch_history_path=history),
        "core": SimpleNamespace(get_config=lambda: {"security_level": security_level, "network_mode": "public",
                                                    "allow_git_url_install": allow_git_url_install},
                                unknown_node_id=import_reader("legacy").unknown_node_id),
        "get_risky_level": high_risk, "temp_queue_batch": queued, "task_worker_lock": threading.Lock(),
        "finalize_temp_queue_batch": lambda batch, failed: None, "_queue_start": lambda: None,
        "SECURITY_MESSAGE_FLAG_GIT_URL": "{listen} {network_mode}",
        **{name: text for name, text in MESSAGES.items() if name.startswith("SECURITY_MESSAGE_")},
    }
    nodes = [node for node in ast.parse(SERVER.read_text(encoding="utf-8")).body if getattr(node, "name", None) in NAMES]
    exec(compile(ast.Module(nodes, []), str(SERVER), "exec"), namespace)

    async def read_json():
        return body

    answer = asyncio.run(namespace["queue_batch"](SimpleNamespace(json=read_json, content_type="application/json")))
    return answer, queued


def send(batch, security_level="normal", allow_git_url_install=False):
    answer, queued = post({"batch_id": "the batch", **batch}, security_level, allow_git_url_install)
    assert answer.status == 200
    return json.loads(answer.text), queued


def item(pack):
    return dict(pack, ui_id="the row", channel="default", mode="cache")


@pytest.mark.parametrize("batch, security_level, reason", [
    ({"uninstall": [item(REGISTERED)]}, "strong", {"reason": "security_level"}),
    ({"install": [item(UNREGISTERED)]}, "strong", {"reason": "security_level"}),
    ({"install_model": [MODEL]}, "strong", {"reason": "security_level"}),
    ({"install": [item(UNREGISTERED)]}, "weak", {"reason": "allow_git_url_install"}),
    ({"install": [item(NO_VERSION)]}, "normal", {"text": "Invalid installation request"}),
], ids=["uninstall-security-level", "install-security-level", "model-security-level", "git-url-setting", "invalid-request"])
def test_a_refused_item_is_failed_with_its_reason(batch, security_level, reason):
    answer, queued = send(batch, security_level)

    [items] = batch.values()
    assert answer == {"failed": [items[0]["id"]], "reasons": {items[0]["id"]: reason}}
    assert queued == []


def test_only_the_refused_items_of_a_batch_have_a_reason():
    answer, queued = send({"uninstall": [item(REGISTERED)], "install": [item(NO_VERSION)]})

    assert answer == {"failed": ["registered-pack"], "reasons": {"registered-pack": {"text": "Invalid installation request"}}}
    assert queued == [("uninstall", ("the row", "registered-pack", False))]


def test_a_batch_that_refuses_nothing_has_no_reasons():
    answer, queued = send({"uninstall": [item(REGISTERED)]})

    assert answer == {"failed": [], "reasons": {}}
    assert queued == [("uninstall", ("the row", "registered-pack", False))]


def test_an_install_the_git_url_setting_allows_is_queued():
    answer, queued = send({"install": [item(UNREGISTERED)]}, "weak", allow_git_url_install=True)

    assert answer == {"failed": [], "reasons": {}}
    assert [kind for kind, _ in queued] == ["install"]


@pytest.mark.parametrize("batch_id", ["sub/batch", "sub\\batch", "..", "a..b", 7, ["batch"], {"id": "batch"}],
                         ids=["a folder and a name", "a folder and a name of Windows", "the folder above",
                              "two dots inside", "a number", "a list", "an object"])
def test_a_batch_whose_id_is_not_a_file_name_is_refused_and_queues_nothing(batch_id):
    answer, queued = post({"batch_id": batch_id, "uninstall": [item(REGISTERED)]})

    assert (answer.status, answer.text) == (400, "Invalid batch id")
    assert queued == []


@pytest.mark.parametrize("body", [{}, {"batch_id": None}, {"batch_id": "0b0c9f3e-5d6a-4c1e-9c57-7f2f0c1c2a11"}],
                         ids=["no id", "null", "an id of the page"])
def test_a_batch_without_an_id_or_with_a_file_name_is_queued(body):
    answer, queued = post({**body, "uninstall": [item(REGISTERED)]})

    assert answer.status == 200
    assert queued == [("uninstall", ("the row", "registered-pack", False))]


@pytest.mark.parametrize("rules", FOLDERS)
@pytest.mark.parametrize("batch_id", FILE_NAMES)
def test_a_batch_is_queued_only_when_the_file_of_its_id_is_in_the_history_folder(rules, batch_id):
    path, history = FOLDERS[rules]

    answer, queued = post({"batch_id": batch_id, "uninstall": [item(REGISTERED)]}, rules=rules)

    if path.dirname(path.abspath(path.join(history, f"{batch_id}.json"))) != history:
        assert answer.status == 400
    assert (answer.status, queued) in [(400, []), (200, [("uninstall", ("the row", "registered-pack", False))])]
