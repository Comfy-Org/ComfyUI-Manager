import ast
import asyncio
import json
import logging
from types import SimpleNamespace

import pytest
import yaml
from aiohttp import web
from pydantic import ValidationError

from legacy_html_testutil import PACKAGE, generated_models, load_functions

REFUSAL = load_functions(PACKAGE / "common/manager_security.py", {"refusal"}, {"web": web})["refusal"]
OPENAPI = yaml.safe_load((PACKAGE.parent / "openapi.yaml").read_text(encoding="utf-8"))
HANDLERS = {
    "/v2/manager/queue/update_all": "_update_all", "/v2/snapshot/remove": "remove_snapshot", "/v2/snapshot/restore": "restore_snapshot",
    "/v2/comfyui_manager/comfyui_switch_version": "comfyui_switch_version", "/v2/manager/db_mode": "set_db_mode_api",
    "/v2/manager/policy/update": "set_update_policy_api", "/v2/manager/channel_url_list": "set_channel_url", "/v2/manager/reboot": "restart",
}
CODES = ["security_level", "allow_git_url_install", "allow_pip_install"]


@pytest.mark.parametrize("handler", HANDLERS.values())
def test_a_refusal_by_the_security_level_says_so_in_its_answer(handler):
    namespace = load_functions(PACKAGE / "glob/manager_server.py", {handler}, {
        "web": web, "logging": logging, "routes": SimpleNamespace(post=lambda path: lambda function: function),
        "manager_security": SimpleNamespace(refusal=REFUSAL), "UpdateAllQueryParams": None,
        "security_utils": SimpleNamespace(reject_non_json_post=lambda request: None, is_allowed_security_level=lambda level: False),
        "SECURITY_MESSAGE_MIDDLE": "", "SECURITY_MESSAGE_MIDDLE_P": "", "SECURITY_MESSAGE_HIGH_P": "",
    })

    answer = namespace[handler](SimpleNamespace())
    answer = asyncio.run(answer) if asyncio.iscoroutine(answer) else answer

    assert (answer.status, answer.content_type, json.loads(answer.text or "null")) == (403, "application/json", {"error": "security_level"})


def test_the_document_of_the_api_gives_the_body_of_each_403():
    documented = {path: operation["responses"]["403"].get("content") for path, operations in OPENAPI["paths"].items()
                  for operation in operations.values() if "403" in operation["responses"]}

    assert documented == {path: {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}}
                          for path in [*HANDLERS, "/v2/customnode/dependency_changes"]}
    assert OPENAPI["components"]["schemas"]["Error"]["properties"]["error"] == {"$ref": "#/components/schemas/ErrorCode"}


def codes_of_refusals(server):
    path = PACKAGE / server / "manager_server.py"
    codes = set()
    for call in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(call, ast.Call) or getattr(call.func, "attr", getattr(call.func, "id", None)) != "refusal":
            continue
        code = call.args[0] if call.args else next((keyword.value for keyword in call.keywords if keyword.arg == "code"), None)
        if not isinstance(code, ast.Constant) or not isinstance(code.value, str):
            pytest.fail(f"{server}/{path.name}:{call.lineno}: this test cannot see the code that `{ast.unparse(call)}` sends. Give the code as a string.")
        codes.add(code.value)
    return codes


def test_the_code_of_a_refusal_is_one_that_the_document_of_the_api_lists(monkeypatch):
    models = generated_models(monkeypatch)
    sent = codes_of_refusals("glob") | codes_of_refusals("legacy")

    assert sorted(sent) == sorted(CODES)
    assert OPENAPI["components"]["schemas"]["ErrorCode"]["enum"] == CODES
    assert [models.Error.model_validate({"error": code}).error.value for code in CODES] == CODES
    with pytest.raises(ValidationError):
        models.Error.model_validate({"error": "A sentence is not a code."})
