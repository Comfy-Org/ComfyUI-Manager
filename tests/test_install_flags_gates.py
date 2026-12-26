"""Handler-gate tests for the dedicated install flags.

Two layers:

  1. DenialConstantsTest — content of the flag denial constants and the
     `security_403_response` precedence, asserted directly (no server).
  2. BindingProofTest — AST proof that the REAL handlers (S-A/S-B/S-C) are
     wired to the predicate.

The direct S-A/S-B allow/deny behavior is covered by the binding proof
(wiring) plus the real-server E2E suite (behavior).

Harness: glob/manager_server.py is not importable under the runner
(`from comfy.cli_args import args`, PromptServer), so we AST-extract the
gate primitives and exec them into a stub namespace — `glob/` is never
added to sys.path (the dir name shadows stdlib glob).
"""
import ast
import inspect
import json
import unittest
from pathlib import Path
from typing import Any

from aiohttp import web

REPO_ROOT = Path(__file__).resolve().parent.parent
MANAGER_SERVER_PATH = REPO_ROOT / "glob" / "manager_server.py"

_WANTED_FUNCS = {
    "is_loopback",
    "is_dedicated_install_allowed",
    "is_allowed_security_level",
    "security_403_response",
}
_WANTED_CONSTS = {
    "SECURITY_MESSAGE_MIDDLE_OR_BELOW",
    "SECURITY_MESSAGE_NORMAL_MINUS",
    "SECURITY_MESSAGE_GENERAL",
    "SECURITY_MESSAGE_FLAG_GIT_URL",
    "SECURITY_MESSAGE_FLAG_PIP",
}
_HANDLER_NAMES = {
    "install_custom_node_git_url",   # S-A
    "install_custom_node_pip",       # S-B
    "_queue_node_install",           # S-C
    "_install_target",
    "git_url_install_allowed",
}


class _MigrationStub:
    def __init__(self):
        self.system_user_api = True

    def has_system_user_api(self):
        return self.system_user_api


class _CoreStub:
    """Stand-in for `core` consulted by is_allowed_security_level."""

    def __init__(self):
        self.security_level = "normal"

    def get_config(self):
        return {"security_level": self.security_level}


def _load_surfaces():
    source = MANAGER_SERVER_PATH.read_text()
    tree = ast.parse(source)
    exec_nodes = []
    handler_nodes = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name in _WANTED_FUNCS:
                node.decorator_list = []  # exec needs no aiohttp routing context
                exec_nodes.append(node)
            if node.name in _HANDLER_NAMES:
                handler_nodes[node.name] = node
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in _WANTED_CONSTS:
                    exec_nodes.append(node)
    module = ast.Module(body=exec_nodes, type_ignores=[])
    ns: dict = {
        "web": web,
        "bool": bool,
        "manager_migration": _MigrationStub(),
        "core": _CoreStub(),
        "is_local_mode": True,
    }
    exec(compile(module, "manager_server_gate_surfaces", "exec"), ns)
    # Feature is implemented — these must resolve, else the extraction or
    # the production code regressed.
    for name in _WANTED_FUNCS | _WANTED_CONSTS:
        assert ns.get(name) is not None, "missing gate primitive: %s" % name
    for name in _HANDLER_NAMES:
        assert name in handler_nodes, "missing handler: %s" % name
    return ns, handler_nodes


NS, HANDLERS = _load_surfaces()
SEC_403: Any = NS["security_403_response"]


class DenialConstantsTest(unittest.TestCase):
    """Denial-copy honesty + security_403_response precedence (no server)."""

    def _assert_honest_copy(self, const, flag_name):
        self.assertIn(flag_name, const, "constant must name the responsible flag")
        self.assertIn("config.ini", const, "constant must name config.ini")
        # The gate is `flag AND loopback` (is_dedicated_install_allowed), so a
        # message that stops at the flag sends non-loopback users to re-check a
        # setting they already enabled.
        self.assertIn("loopback", const, "constant must name the loopback requirement")
        for cause_phrasing in (
            "is not allowed in this security_level",
            "set the security level",
            "a security_level of",
            "security level configuration",
        ):
            self.assertNotIn(cause_phrasing, const)
        self.assertNotEqual(const, NS["SECURITY_MESSAGE_NORMAL_MINUS"])
        self.assertNotEqual(const, NS["SECURITY_MESSAGE_GENERAL"])

    def test_flag_constants_content(self):
        self._assert_honest_copy(NS["SECURITY_MESSAGE_FLAG_GIT_URL"], "allow_git_url_install")
        self._assert_honest_copy(NS["SECURITY_MESSAGE_FLAG_PIP"], "allow_pip_install")

    def test_security_403_precedence(self):
        """outdated branch FIRST; flag_token names the flag; no-arg callers
        stay byte-identical."""
        self.assertIn("flag_token", inspect.signature(SEC_403).parameters)
        NS["manager_migration"].system_user_api = False
        try:
            resp = SEC_403(flag_token="allow_git_url_install")
            self.assertEqual(
                json.loads(resp.text), {"error": "comfyui_outdated"},
                "comfyui_outdated must take PRECEDENCE over flag_token",
            )
        finally:
            NS["manager_migration"].system_user_api = True
        resp = SEC_403(flag_token="allow_git_url_install")
        self.assertEqual(json.loads(resp.text), {"error": "allow_git_url_install"})
        resp = SEC_403()
        self.assertEqual(
            json.loads(resp.text), {"error": "security_level"},
            "no-arg callers must stay byte-identical",
        )


class BindingProofTest(unittest.TestCase):
    """AST proof that the REAL handlers are wired to the predicate."""

    @staticmethod
    def _ias_literal_calls(node):
        out = []
        for sub in ast.walk(node):
            if (
                isinstance(sub, ast.Call)
                and isinstance(sub.func, ast.Name)
                and sub.func.id == "is_allowed_security_level"
                and sub.args
            ):
                arg = sub.args[0]
                out.append(arg.value if isinstance(arg, ast.Constant) else None)
        return out

    def test_handlers_bind_predicate(self):
        """S-A, S-B, S-C all gate via is_dedicated_install_allowed with the
        right flag + args.listen (request-time); S-C keeps the 'middle'
        entry gate and a variable-arg retained is_allowed_security_level path.
        S-C applies its risk policy in _install_target."""
        self.assertIn("git_url_install_allowed()", ast.unparse(HANDLERS["install_custom_node_git_url"]))
        for name, flag in (
            ("git_url_install_allowed", "allow_git_url_install"),
            ("install_custom_node_pip", "allow_pip_install"),
            ("_install_target", "allow_git_url_install"),
        ):
            with self.subTest(handler=name):
                src = ast.unparse(HANDLERS[name])
                self.assertIn("is_dedicated_install_allowed(", src)
                self.assertIn(flag, src)
                self.assertIn("args.listen", src)
        self.assertIn("await _install_target(", ast.unparse(HANDLERS["_queue_node_install"]))
        self.assertIn("middle", self._ias_literal_calls(HANDLERS["_queue_node_install"]), "entry gate must stay UNCHANGED")
        self.assertIn(None, self._ias_literal_calls(HANDLERS["_install_target"]), "a variable-arg retained path must remain")


if __name__ == "__main__":
    unittest.main(verbosity=2)
