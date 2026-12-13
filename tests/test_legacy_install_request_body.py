import asyncio
import json
import logging
from types import SimpleNamespace

import pytest
from aiohttp import web

from _install_flags_testutil import _import_real
from legacy_html_testutil import PACKAGE, load_functions


def load(outcome=None, change=None):
    requested, installed = [], []
    Plan = _import_real("comfyui_manager.common.reserved_actions").Plan

    async def check_gitclone_install(url):
        node_id = url.rsplit("/", 1)[-1]
        return node_id, True, outcome or Plan("install", {"id": node_id, "version": "unknown", "url": url})

    def request(key, asked):
        requested.append(asked)
        return {"scheduled": asked.kind} if change is None else change

    namespace = {
        "routes": web.RouteTableDef(), "web": web, "logging": logging,
        "core": SimpleNamespace(check_gitclone_install=check_gitclone_install, pip_install=installed.append),
        "reserved_actions": SimpleNamespace(Plan=Plan, request=request),
        "reservation_key": lambda node_id, is_unknown: node_id, "git_utils": _import_real("comfyui_manager.common.git_utils"),
        "manager_security": SimpleNamespace(reject_non_json_post=lambda request: None),
        "_dedicated_install_allowed": lambda flag: True,
    }
    load_functions(PACKAGE / "legacy/manager_server.py", {"install_custom_node_git_url", "install_custom_node_pip"}, namespace)
    return namespace["install_custom_node_git_url"], namespace["install_custom_node_pip"], requested, installed


def post(handler, text):
    async def read_json():
        return json.loads(text)

    return asyncio.run(handler(SimpleNamespace(json=read_json))).status


def test_a_git_url_install_is_reserved_from_the_url_field():
    git_url, _, requested, _ = load()

    assert post(git_url, '{"url": "https://github.com/someone/a-pack"}') == 200
    assert [asked.params["url"] for asked in requested] == ["https://github.com/someone/a-pack"]


@pytest.mark.parametrize("text, packages", [
    ('{"packages": "a-package"}', ["a-package"]),
    ('{"packages": "a-package another==1.0"}', ["a-package", "another==1.0"]),
], ids=["one package", "two packages"])
def test_pip_packages_are_installed_from_the_packages_field(text, packages):
    _, pip, _, installed = load()

    assert post(pip, text) == 200
    assert installed == [packages]


@pytest.mark.parametrize("text", ["", "https://github.com/someone/a-pack", "{", '{"other": 1}', "{}", "[]", '"a-pack"', "null", "5",
                                  '{"url": 5, "packages": 5}', '{"url": null, "packages": null}', '{"url": ["a"], "packages": ["a"]}',
                                  '{"url": {"a": 1}, "packages": {"a": 1}}', '{"url": true, "packages": true}'],
                         ids=["empty", "plain text", "cut off", "another field", "no field", "a list", "a string", "null", "a number",
                              "the field a number", "the field null", "the field a list", "the field an object", "the field a boolean"])
@pytest.mark.parametrize("route", [0, 1], ids=["git_url", "pip"])
def test_a_body_without_the_field_is_a_bad_request_and_installs_nothing(route, text):
    handlers = load()

    assert post(handlers[route], text) == 400
    assert handlers[2] == [] and handlers[3] == []


def answer_to_git_url(outcome=None, change=None):
    git_url, *_ = load(outcome, change)

    async def read_json():
        return {"url": "https://github.com/someone/a-pack"}

    answer = asyncio.run(git_url(SimpleNamespace(json=read_json)))
    return answer.status, answer.content_type, answer.text


def test_a_git_url_install_that_its_check_refuses_is_answered_with_the_reason():
    said = "Invalid git url: 'a-pack'"
    refused = SimpleNamespace(action="install-git", result=False, msg=said, reason=said)

    assert answer_to_git_url(refused) == (400, "text/plain", said)


@pytest.mark.parametrize("change, answer", [
    (None, '{"changed": true, "scheduled": "install"}'),
    ({"canceled": "uninstall"}, '{"changed": true, "canceled": "uninstall"}'),
    ({}, '{"changed": false}'),
], ids=["an install scheduled", "a scheduled uninstall canceled", "nothing changed"])
def test_a_git_url_install_is_answered_with_what_it_changed(change, answer):
    assert answer_to_git_url(change=change) == (200, "application/json", answer)
