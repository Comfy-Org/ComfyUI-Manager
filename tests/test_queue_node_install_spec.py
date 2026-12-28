import ast
import asyncio
import importlib.util
import json
import logging
import os
from types import SimpleNamespace

import pytest
from aiohttp import web

from manager_test_utils import GLOB_DIR


class InvalidChannel(Exception):
    reason = "The channel is not allowed. A channel has to be in `channels.list`."


LISTED = "https://github.com/listed/pack"
UNLISTED = "https://github.com/owner/pack"


def load_unknown_node_id():
    spec = importlib.util.spec_from_file_location("_git_utils_under_test", GLOB_DIR / "git_utils.py")
    git_utils = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(git_utils)
    found = [n for n in ast.parse((GLOB_DIR / "manager_core.py").read_text(encoding="utf-8")).body
             if isinstance(n, ast.FunctionDef) and n.name == "unknown_node_id"]
    namespace = {"os": os, "git_utils": git_utils}
    exec(compile(ast.Module(body=found, type_ignores=[]), "manager_core.py", "exec"), namespace)
    return namespace["unknown_node_id"]


def load_queue_node_install(found=None, git_url_install_allowed=True, risky_level=None):
    source = (GLOB_DIR / "manager_server.py").read_text(encoding="utf-8")
    nodes = [n for n in ast.parse(source).body
             if isinstance(n, ast.AsyncFunctionDef) and n.name in ("_queue_node_install", "_install_target")]

    queued = []

    class FakeQueue:
        def put(self, item):
            queued.append(item)

    async def get_risky_level(files, pip_packages):
        return risky_level or ("middle" if files == [LISTED] else "high")

    async def get_git_install_url(node_id, version_spec, channel, mode):
        if channel != "default":
            raise InvalidChannel(channel)
        if not found:
            raise LookupError(f"Node '{node_id}@{version_spec}' not found in [{channel}, {mode}]")
        return found

    def reject(request):
        return None

    core = SimpleNamespace(
        unified_manager=SimpleNamespace(nightly_inactive_nodes={}, cnr_inactive_nodes={}, get_git_install_url=get_git_install_url),
        get_config=lambda: {"allow_git_url_install": "true"},
        InvalidChannel=InvalidChannel,
        unknown_node_id=load_unknown_node_id(),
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
        "is_allowed_security_level": lambda level: level != "block",
        "is_dedicated_install_allowed": lambda flag, listen: git_url_install_allowed,
        "get_risky_level": get_risky_level,
        "SECURITY_MESSAGE_FLAG_GIT_URL": "{listen}",
        "SECURITY_MESSAGE_BLOCKED_RISK": "blocked",
        "SECURITY_MESSAGE_MIDDLE_OR_BELOW": "middle",
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(GLOB_DIR / "manager_server.py"), "exec"), ns)
    return ns["_queue_node_install"], queued


def make_request(body):
    async def read_json():
        return body

    return SimpleNamespace(json=read_json, headers={"Content-Type": "application/json"})


def run(handler, body, operation="install"):
    return asyncio.run(handler(make_request(body), operation))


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


@pytest.mark.parametrize("said", [{"repository": None}, {"repository": ""}, {}, {"repository": LISTED}],
                         ids=["null", "empty, as the page sends", "no key", "a url that the channel lists"])
def test_nightly_without_repository_is_refused(said):
    handler, queued = load_queue_node_install()
    response = run(handler, base_body(**said))

    assert response.status == 404
    assert "doesn't provide `nightly` version" in response.text
    assert "some-pack" in response.text
    assert queued == []


@pytest.mark.parametrize("said", [{"repository": UNLISTED}, {"repository": ""}, {}], ids=["its repository", "empty", "no key"])
def test_nightly_with_repository_is_queued(said):
    handler, queued = load_queue_node_install(found=UNLISTED)
    response = run(handler, base_body(**said))

    assert response.status == 200
    assert queued == [("install", ("ui-1", "some-pack@nightly", "default", "cache", None, UNLISTED))]


def test_pinned_version_is_queued_as_low_risk():
    handler, queued = load_queue_node_install()
    response = run(handler, base_body(selected_version="1.2.3", repository=None))

    assert response.status == 200
    assert queued == [("install", ("ui-1", "some-pack@1.2.3", "default", "cache", None, None))]


def test_unknown_install_is_queued_without_an_address():
    handler, queued = load_queue_node_install()
    response = run(handler, base_body(version="unknown", selected_version="unknown", files=[LISTED]))

    assert response.status == 200
    assert queued == [("install", ("ui-1", "pack@unknown", "default", "cache", None, None))]


def test_nightly_is_judged_by_the_repository_the_server_finds():
    handler, queued = load_queue_node_install(found=UNLISTED, git_url_install_allowed=False)
    response = run(handler, base_body(repository=LISTED))

    assert response.status == 404
    assert response.text == "A security error has occurred. Please check the terminal logs"
    assert queued == []


def test_nightly_of_a_pack_that_the_channel_lists_is_queued_without_the_flag():
    handler, queued = load_queue_node_install(found=LISTED, git_url_install_allowed=False)
    response = run(handler, base_body(repository=LISTED))

    assert response.status == 200
    assert queued[0][1][1] == "some-pack@nightly"


def test_nightly_of_a_channel_that_is_not_allowed_is_refused_with_the_reason():
    handler, queued = load_queue_node_install(found=UNLISTED)
    response = run(handler, base_body(channel="https://example.invalid/channel"))

    assert response.status == 404
    assert response.text == InvalidChannel.reason
    assert queued == []


def test_install_without_a_selected_version_is_queued_as_the_latest():
    handler, queued = load_queue_node_install()
    response = run(handler, base_body(selected_version=None))

    assert response.status == 200
    assert queued == [("install", ("ui-1", "some-pack@latest", "default", "cache", None, None))]


@pytest.mark.parametrize("selected_version", ["1.2.3", None])
def test_enable_of_a_nodepack_that_is_not_disabled_is_queued_with_the_version_it_names(selected_version):
    handler, queued = load_queue_node_install()
    response = run(handler, base_body(selected_version=selected_version, skip_post_install=True))

    assert response.status == 200
    assert queued == [("install", ("ui-1", f"some-pack@{selected_version}", "default", "cache", True, None))]


def test_reinstall_runs_the_post_install_whatever_the_request_says():
    handler, queued = load_queue_node_install()
    response = run(handler, base_body(selected_version=None, skip_post_install=True), "reinstall")

    assert response.status == 200
    assert queued == [("reinstall", ("ui-1", "some-pack@latest", "default", "cache", False, None))]


def test_a_registry_version_that_is_selected_as_unknown_is_refused():
    handler, queued = load_queue_node_install()
    response = run(handler, base_body(version="1.0.0", selected_version="unknown"))

    assert (response.status, response.text) == (400, "Invalid installation request")
    assert queued == []


def test_a_blocked_risk_is_refused_with_the_flag_set():
    handler, queued = load_queue_node_install(risky_level="block")
    response = run(handler, base_body(version="unknown", selected_version="unknown", files=[LISTED]))

    assert (response.status, response.text) == (404, "A security error has occurred. Please check the terminal logs")
    assert queued == []
