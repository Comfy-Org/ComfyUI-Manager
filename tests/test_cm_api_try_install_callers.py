import ast
import asyncio
import logging
import logging.handlers
import queue
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from manager_test_utils import GLOB_DIR, load_manager_util

URL = "https://github.com/someone/Other-Pack"
TARGET = {"title": "Other Pack", "installed": "Disabled", "files": [URL]}
ASKED = ("cm-api-try-install-customnode", {"sender": "Some Pack", "target": TARGET, "msg": "needed for the detector nodes"})


def running_loop():
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    return loop


class Server:
    def __init__(self):
        self.loop = running_loop()
        self.sent = queue.Queue()

    def send_sync(self, event, data, sid=None):
        self.sent.put((event, data))


@pytest.fixture
def server():
    server = Server()
    yield server
    server.loop.call_soon_threadsafe(server.loop.stop)


@pytest.fixture
def prompt_worker():
    loop = running_loop()
    yield loop
    loop.call_soon_threadsafe(loop.stop)


@pytest.fixture
def core():
    async def get_data_by_mode(mode, filename):
        return {"custom_nodes": [TARGET]}

    return SimpleNamespace(get_data_by_mode=get_data_by_mode, lookup_customnode_by_url=lambda data, url: dict(TARGET))


@pytest.fixture
def try_install(server, core):
    source = (GLOB_DIR / "manager_server.py").read_text(encoding="utf-8")
    names = {"_confirm_try_install", "confirm_try_install"}
    functions = [node for node in ast.parse(source).body
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names]
    assert {node.name for node in functions} == names
    namespace = {"asyncio": asyncio, "logging": logging, "manager_util": load_manager_util(),
                 "PromptServer": SimpleNamespace(instance=server), "core": core}
    exec(compile(ast.Module(body=functions, type_ignores=[]), "<confirm_try_install>", "exec"), namespace)
    return lambda: namespace["confirm_try_install"]("Some Pack", URL, "needed for the detector nodes")


@pytest.fixture
def log():
    records = queue.Queue()
    handler = logging.handlers.QueueHandler(records)
    logging.getLogger().addHandler(handler)
    yield records
    logging.getLogger().removeHandler(handler)


def inside(loop, call):
    async def run():
        call()

    asyncio.run_coroutine_threadsafe(run(), loop).result(timeout=5)


def from_a_node(server, prompt_worker, call):
    inside(prompt_worker, call)


def from_a_route_handler(server, prompt_worker, call):
    inside(server.loop, call)


def from_a_thread_of_its_own(server, prompt_worker, call):
    with ThreadPoolExecutor(1) as pool:
        pool.submit(call).result(timeout=5)


CALLERS = [from_a_node, from_a_route_handler, from_a_thread_of_its_own]


@pytest.mark.parametrize("caller", CALLERS)
def test_the_page_is_asked_wherever_the_request_comes_from(server, prompt_worker, try_install, caller):
    caller(server, prompt_worker, try_install)

    assert server.sent.get(timeout=5) == ASKED


@pytest.mark.parametrize("caller", CALLERS)
def test_a_list_of_nodepacks_that_cannot_be_read_is_logged(server, prompt_worker, core, try_install, log, caller):
    async def get_data_by_mode(mode, filename):
        raise PermissionError(13, "Permission denied", "custom-node-list.json")

    core.get_data_by_mode = get_data_by_mode

    caller(server, prompt_worker, try_install)

    record = log.get(timeout=5)
    assert (record.levelno, record.getMessage()) == (
        logging.ERROR,
        f"[ComfyUI Manager API] Failed to try install '{URL}' - PermissionError: [Errno 13] Permission denied: 'custom-node-list.json'")
