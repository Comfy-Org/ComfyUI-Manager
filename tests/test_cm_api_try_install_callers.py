"""The page is asked about a nodepack that another nodepack requests, wherever the request comes from.

A nodepack calls `cm.try-install-custom-node` from a node: ComfyUI runs nodes, `async` or not,
inside the event loop of its prompt worker thread. It also calls from a route handler, which runs
in the loop of the server, and from a thread of its own, which has no loop.

The real `confirm_try_install` of `glob/manager_server.py` runs against a stand-in server whose
loop runs in a thread, as ComfyUI's does; `core` is replaced.
"""
import ast
import asyncio
import logging
import queue
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from manager_test_utils import GLOB_DIR, load_manager_util

URL = "https://github.com/someone/Other-Pack"
TARGET = {"title": "Other Pack", "installed": "Disabled", "files": [URL]}
ASKED = ("cm-api-try-install-customnode", {"sender": "Some Pack", "target": TARGET, "msg": "needed for the detector nodes"})


class Server:
    """Holds what the page is sent."""
    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.sent = queue.Queue()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()

    def send_sync(self, event, data, sid=None):
        self.sent.put((event, data))


@pytest.fixture
def server():
    server = Server()
    yield server
    server.loop.call_soon_threadsafe(server.loop.stop)


@pytest.fixture
def try_install(server):
    async def get_data_by_mode(mode, filename):
        await asyncio.sleep(0.1)  # the list is read from the channel
        return {"custom_nodes": [TARGET]}

    source = (GLOB_DIR / "manager_server.py").read_text(encoding="utf-8")
    names = {"_confirm_try_install", "confirm_try_install"}
    functions = [node for node in ast.parse(source).body
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names]
    assert {node.name for node in functions} == names
    namespace = {"asyncio": asyncio, "logging": logging, "manager_util": load_manager_util(),
                 "PromptServer": SimpleNamespace(instance=server),
                 "core": SimpleNamespace(get_data_by_mode=get_data_by_mode,
                                         lookup_customnode_by_url=lambda data, url: dict(TARGET))}
    exec(compile(ast.Module(body=functions, type_ignores=[]), "<confirm_try_install>", "exec"), namespace)
    return lambda: namespace["confirm_try_install"]("Some Pack", URL, "needed for the detector nodes")


def in_a_thread(function):
    with ThreadPoolExecutor(1) as pool:
        return pool.submit(function).result(timeout=5)


def from_a_node(server, call):
    """As the prompt worker runs a node: inside its own loop, which ends when the prompt is done."""
    async def execute():
        call()

    in_a_thread(lambda: asyncio.run(execute()))


def from_a_route_handler(server, call):
    async def handler():
        call()

    asyncio.run_coroutine_threadsafe(handler(), server.loop).result(timeout=5)


def from_a_thread_of_its_own(server, call):
    in_a_thread(call)


@pytest.mark.parametrize("caller", [from_a_node, from_a_route_handler, from_a_thread_of_its_own])
def test_the_page_is_asked_wherever_the_request_comes_from(server, try_install, caller):
    caller(server, try_install)

    assert server.sent.get(timeout=5) == ASKED
