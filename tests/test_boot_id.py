"""`/v2/manager/boot_id` names the start of ComfyUI that answers.

The page tells a restart of ComfyUI from a connection that only came back by this value: it
stays the same for as long as ComfyUI runs and is another one after a restart.

The legacy page reads it, so the server of the legacy UI has the route. The route and the names
it reads are taken out of that manager_server.py and served by aiohttp; running them once more
stands for another start of ComfyUI.
"""
import ast
import asyncio
import re
import uuid

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from legacy_html_testutil import PACKAGE

ROUTE = "/v2/manager/boot_id"


def start():
    body = ast.parse((PACKAGE / "legacy/manager_server.py").read_text(encoding="utf-8")).body
    handlers = [node for node in body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and any(isinstance(decorator, ast.Call) and decorator.args and getattr(decorator.args[0], "value", None) == ROUTE
                        for decorator in node.decorator_list)]
    assert len(handlers) == 1, [handler.name for handler in handlers]
    routes = web.RouteTableDef()
    given = {"web": web, "uuid": uuid, "routes": routes}
    read = {node.id for node in ast.walk(handlers[0]) if isinstance(node, ast.Name)} - set(given)
    assigned = [node for node in body if isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) in read]
    exec(compile(ast.Module(body=[*assigned, *handlers], type_ignores=[]), "manager_server.py", "exec"), given)
    return routes


def answers(routes, times):
    async def ask():
        app = web.Application()
        app.add_routes(routes)
        async with TestClient(TestServer(app)) as client:
            responses = [await client.get(ROUTE) for _ in range(times)]
            return [(response.status, await response.text()) for response in responses]

    return asyncio.run(ask())


def test_a_start_of_comfyui_answers_with_one_value():
    first, second, third = answers(start(), 3)

    assert first[0] == 200
    assert re.fullmatch("[0-9a-f]{32}", first[1])
    assert first == second == third


def test_another_start_of_comfyui_answers_with_another_value():
    values = {answers(start(), 1)[0][1] for _ in range(3)}

    assert len(values) == 3
