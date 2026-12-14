import ast
import asyncio
import json
import logging
import os
from types import SimpleNamespace

import pytest
from aiohttp import web

from manager_test_utils import GLOB_DIR

HANDLERS = ["security_403_response", "_queue_node_install", "fix_custom_node", "uninstall_custom_node",
            "update_custom_node", "install_model"]


def load(allowed_levels):
    source = (GLOB_DIR / "manager_server.py").read_text(encoding="utf-8")
    nodes = [n for n in ast.parse(source).body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in HANDLERS]
    for node in nodes:
        node.decorator_list = []
    queued = []

    async def get_data_by_mode(mode, name, channel=None):
        return {"models": []}

    async def whitelisted(item):
        return True

    ns = {
        "os": os, "json": json, "logging": logging, "web": web,
        "manager_migration": SimpleNamespace(has_system_user_api=lambda: True),
        "core": SimpleNamespace(get_data_by_mode=get_data_by_mode),
        "task_queue": SimpleNamespace(put=queued.append),
        "_reject_non_json_content_type": lambda request: None,
        "is_allowed_security_level": lambda level: level in allowed_levels,
        "check_whitelist_for_model": whitelisted,
        "SECURITY_MESSAGE_MIDDLE_OR_BELOW": "middle",
        "SECURITY_MESSAGE_GENERAL": "general",
        "SECURITY_MESSAGE_NORMAL_MINUS_MODEL": "model",
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(GLOB_DIR / "manager_server.py"), "exec"), ns)
    return ns, queued


def request(body):
    async def read_json():
        return body

    return SimpleNamespace(json=read_json, headers={"Content-Type": "application/json"})


PACK = {"id": "some-pack", "version": "1.0.0", "selected_version": "1.0.0", "channel": "default", "mode": "cache", "ui_id": "ui-1"}
MODEL = {"name": "Model A", "save_path": "default", "base": "SD1.5", "filename": "a.ckpt", "url": "https://example.test/a.ckpt", "ui_id": "ui-1"}


@pytest.mark.parametrize("call, body, allowed", [
    (lambda ns, req: ns["_queue_node_install"](req, "install"), PACK, set()),
    (lambda ns, req: ns["_queue_node_install"](req, "reinstall"), PACK, set()),
    (lambda ns, req: ns["fix_custom_node"](req), PACK, set()),
    (lambda ns, req: ns["uninstall_custom_node"](req), PACK, set()),
    (lambda ns, req: ns["update_custom_node"](req), PACK, set()),
    (lambda ns, req: ns["install_model"](req), MODEL, set()),
    (lambda ns, req: ns["install_model"](req), MODEL, {"middle"}),
], ids=["install", "reinstall", "fix", "uninstall", "update", "install_model", "install_model of a file that is not safetensors"])
def test_a_queue_route_names_a_refusal_by_the_security_level(call, body, allowed):
    ns, queued = load(allowed)
    response = asyncio.run(call(ns, request(body)))

    assert [response.status, response.content_type, response.text] == [403, "application/json", json.dumps({"error": "security_level"})]
    assert queued == []
