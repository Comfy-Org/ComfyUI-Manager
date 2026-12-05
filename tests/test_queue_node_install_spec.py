"""The nightly-without-repository guard of _queue_node_install must fire.

The guard tested `git_url is None` on a list literal, which is never None, so
a nightly install of a registry pack whose data carries no `repository`
slipped past the intended 404 and went into the unknown-URL security gate
(get_risky_level on `[None]` reads 'high') instead.
"""

import ast
import asyncio
import json
import logging
import os
from types import SimpleNamespace

from aiohttp import web

from manager_test_utils import GLOB_DIR


def load_queue_node_install():
    """Compile `_queue_node_install` from the real manager_server source with
    the collaborators it touches stubbed out."""
    source = (GLOB_DIR / "manager_server.py").read_text(encoding="utf-8")
    node = next(n for n in ast.parse(source).body
                if isinstance(n, ast.AsyncFunctionDef) and n.name == "_queue_node_install")
    assert node is not None, "_queue_node_install not found"

    queued = []

    class FakeQueue:
        def put(self, item):
            queued.append(item)

    async def get_risky_level(files, pip_packages):
        # the real one reads channel data; None or a known url decides the arm
        return "high" if any(f is None for f in files) else "middle"

    def reject(request):
        return None

    core = SimpleNamespace(
        unified_manager=SimpleNamespace(nightly_inactive_nodes={}, cnr_inactive_nodes={}),
        get_config=lambda: {"allow_git_url_install": "true"},
    )
    ns = {
        "os": os,
        "json": json,
        "logging": logging,
        "web": web,
        "args": SimpleNamespace(listen="127.0.0.1"),
        "core": core,
        "task_queue": FakeQueue(),
        "_reject_non_json_content_type": reject,
        "is_allowed_security_level": lambda level: True,
        "is_dedicated_install_allowed": lambda flag, listen: True,
        "get_risky_level": get_risky_level,
        "SECURITY_MESSAGE_FLAG_GIT_URL": "{listen}",
        "SECURITY_MESSAGE_BLOCKED_RISK": "blocked",
        "SECURITY_MESSAGE_MIDDLE_OR_BELOW": "middle",
    }
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(GLOB_DIR / "manager_server.py"), "exec"), ns)
    return ns["_queue_node_install"], queued


def make_request(body):
    async def read_json():
        return body

    return SimpleNamespace(json=read_json, headers={"Content-Type": "application/json"})


def run(handler, body):
    return asyncio.run(handler(make_request(body), "install"))


def base_body(**overrides):
    body = {
        "id": "some-pack",
        "version": "latest",
        "selected_version": "nightly",
        "channel": "default",
        "mode": "cache",
        "ui_id": "ui-1",
        "files": [],
        "pip": [],
    }
    body.update(overrides)
    return body


def test_nightly_without_repository_is_refused():
    """A registry pack with no repository cannot be installed nightly: the
    request gets the intended 404 instead of walking into the unknown-URL
    security gate."""
    handler, queued = load_queue_node_install()
    response = run(handler, base_body(repository=None))

    assert response.status == 404
    assert "doesn't provide `nightly` version" in response.text
    assert "some-pack" in response.text
    assert queued == []


def test_nightly_with_repository_is_queued():
    handler, queued = load_queue_node_install()
    response = run(handler, base_body(repository="https://github.com/owner/pack"))

    assert response.status == 200
    assert len(queued) == 1
    operation, item = queued[0]
    assert operation == "install"
    assert item[1] == "some-pack@nightly"


def test_pinned_version_is_queued_as_low_risk():
    handler, queued = load_queue_node_install()
    response = run(handler, base_body(selected_version="1.2.3", repository=None))

    assert response.status == 200
    assert queued[0][1][1] == "some-pack@1.2.3"
