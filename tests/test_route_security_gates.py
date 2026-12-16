"""Every state-changing route must ask the security level first.

The queue actions (install, update, uninstall, fix), the snapshot restore and
the reboot all gate on `is_allowed_security_level('middle')` before touching
anything. Eight routes skipped that gate and went straight to their side
effect on any request:

- `/manager/queue/reset` - discarded the pending install queue;
- `/manager/queue/disable` - disabled a nodepack (the reversible twin of
  uninstall, which is gated);
- `/manager/preview_method`, `/manager/db_mode`, `/manager/policy/component`,
  `/manager/policy/update`, `/manager/channel_url_list` - wrote Manager
  settings to config.ini, including the channel a later install fetches from;
- `/manager/component/save` - wrote a component file to disk.

At `security_level = strong` an unauthenticated peer could still do all of
that. The gate is the same one their neighbours carry.
"""

import ast
import asyncio
import json
import os
from types import SimpleNamespace

import pytest
from aiohttp import web

from manager_test_utils import GLOB_DIR

HANDLERS = [
    "reset_queue",
    "disable_node",
    "set_preview_method_handler",
    "set_db_mode_handler",
    "set_component_policy_handler",
    "set_update_policy_handler",
    "set_channel_url_list",
    "save_component",
]


class FakeQueue:
    def __init__(self):
        self.items = []

    def put(self, item):
        self.items.append(item)


def load(allowed, tmp_path):
    """Compile the gated handlers from the real manager_server source."""
    source = (GLOB_DIR / "manager_server.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    wanted = set(HANDLERS)
    nodes = [node for node in tree.body
             if isinstance(node, ast.AsyncFunctionDef) and node.name in wanted]
    assert {node.name for node in nodes} == wanted

    calls = []
    task_queue = FakeQueue()
    components_path = tmp_path / "components"
    config = {"channel_url": "https://old.invalid/"}
    core = SimpleNamespace(
        unknown_node_id=lambda f: "u",
        get_channel_dict=lambda: {"Default": "https://example.invalid/chan"},
        get_config=lambda: config,
        write_config=lambda: calls.append("write_config"),
        manager_components_path=str(components_path),
    )

    def record(name):
        def setter(value):
            calls.append((name, value))
        return setter

    class FakeRoutes:
        def post(self, path):
            def deco(fn):
                return fn
            return deco

        def get(self, path):
            def deco(fn):
                return fn
            return deco

    ns = {
        "asyncio": asyncio,
        "json": json,
        "routes": FakeRoutes(),
        "logging": SimpleNamespace(error=lambda *a, **k: None),
        "os": os,
        "web": web,
        "core": core,
        "task_queue": task_queue,
        "queue": SimpleNamespace(Queue=FakeQueue),
        "_reject_non_json_content_type": lambda request: None,
        "is_allowed_security_level": lambda level: allowed,
        "security_403_response": lambda flag_token=None: web.Response(status=403),
        "SECURITY_MESSAGE_MIDDLE_OR_BELOW": "middle",
        "COMFYUI_HAS_PER_QUEUE_PREVIEW": False,
        "set_preview_method": record("preview"),
        "set_db_mode": record("db_mode"),
        "set_component_policy": record("component"),
        "set_update_policy": record("update"),
        "manager_util": SimpleNamespace(sanitize_filename=lambda n: n),
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(GLOB_DIR / "manager_server.py"), "exec"), ns)
    return ns, calls, task_queue, config, components_path


def make_request(body):
    async def read_json():
        return body

    return SimpleNamespace(json=read_json, headers={"Content-Type": "application/json"})


BODIES = {
    "reset_queue": {},
    "disable_node": {"id": "some-pack", "version": "1.0", "files": [], "ui_id": "u"},
    "set_preview_method_handler": {"value": "taesd"},
    "set_db_mode_handler": {"value": "cache"},
    "set_component_policy_handler": {"value": "prompt"},
    "set_update_policy_handler": {"value": "stable"},
    "set_channel_url_list": {"value": "Default"},
    "save_component": {"name": "comp", "workflow": {"nodes": []}},
}


@pytest.mark.parametrize("handler_name", HANDLERS)
def test_refused_at_strong_without_any_side_effect(tmp_path, handler_name):
    ns, calls, task_queue, config, components_path = load(allowed=False, tmp_path=tmp_path)
    response = asyncio.run(ns[handler_name](make_request(dict(BODIES[handler_name]))))

    assert response.status == 403
    assert task_queue.items == []
    assert calls == []
    assert config == {"channel_url": "https://old.invalid/"}
    assert not components_path.exists()


@pytest.mark.parametrize("handler_name", HANDLERS)
def test_allowed_at_normal_proceeds(tmp_path, handler_name):
    ns, calls, task_queue, config, components_path = load(allowed=True, tmp_path=tmp_path)
    response = asyncio.run(ns[handler_name](make_request(dict(BODIES[handler_name]))))

    assert response.status == 200
    if handler_name in ("disable_node",):
        assert len(task_queue.items) == 1
    if handler_name == "set_channel_url_list":
        assert config["channel_url"] == "https://example.invalid/chan"
        assert "write_config" in calls
    if handler_name == "save_component":
        assert (components_path / "comp.json").exists()
