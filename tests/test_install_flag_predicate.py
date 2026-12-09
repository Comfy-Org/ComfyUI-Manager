"""Unit tests for the dedicated-install-flag predicate.

Covers `is_dedicated_install_allowed(flag_value, listen_address, request=None)`
in glob/manager_server.py:

  - Truth table: allowed iff flag is true AND (the listener is loopback
    OR the request arrived from a loopback peer). A server bound to
    0.0.0.0 (ComfyUI Desktop default) still serves local callers; a
    remote peer keeps the deny.
  - REPLACE-by-construction: the signature has no security_level /
    network_mode parameter and the body references no config machinery,
    so security_level cannot influence the outcome in either direction.
  - Cross-flag isolation: a single flag_value input cannot consult the
    other flag.
  - Request-time evaluation: the body must not read the import-time
    `is_local_mode` snapshot (callers pass args.listen per request).

Harness: glob/manager_server.py is not importable under the test runner
(`from comfy.cli_args import args`, PromptServer), so we AST-parse the
file and exec only the wanted pure defs — `glob/` is never added to
sys.path (the dir name shadows the stdlib `glob`).
"""
import ast
import inspect
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
MANAGER_SERVER_PATH = REPO_ROOT / "glob" / "manager_server.py"

_WANTED = {"is_loopback", "is_loopback_request", "is_dedicated_install_allowed"}


class _StubRequest:
    """Minimal stand-in for an aiohttp request: only `.remote` is read."""

    def __init__(self, remote):
        self.remote = remote


def _load_predicates():
    """Parse manager_server.py; exec only the wanted pure function defs."""
    source = MANAGER_SERVER_PATH.read_text()
    tree = ast.parse(source)
    nodes = []
    node_by_name = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in _WANTED:
            nodes.append(node)
            node_by_name[node.name] = node
    missing = _WANTED - node_by_name.keys()
    assert not missing, f"expected pure defs missing from manager_server.py: {missing}"
    module = ast.Module(body=nodes, type_ignores=[])
    ns: dict = {"bool": bool}
    exec(compile(module, "manager_server_predicates", "exec"), ns)
    return ns, node_by_name


_NS, _NODES = _load_predicates()
IS_LOOPBACK: Any = _NS["is_loopback"]
IS_LOOPBACK_REQUEST: Any = _NS["is_loopback_request"]
PREDICATE: Any = _NS["is_dedicated_install_allowed"]
PREDICATE_NODE = _NODES["is_dedicated_install_allowed"]


class IsLoopbackBehaviorTest(unittest.TestCase):
    """Pins the loopback term the predicate composes."""

    def test_ipv4_loopback(self):
        self.assertTrue(IS_LOOPBACK("127.0.0.1"))

    def test_public_address(self):
        self.assertFalse(IS_LOOPBACK("0.0.0.0"))

    def test_ipv6_loopback(self):
        self.assertTrue(IS_LOOPBACK("::1"))

    def test_invalid_address_reads_false(self):
        # Non-IP strings deny-by-default (ValueError path).
        self.assertFalse(IS_LOOPBACK("localhost"))
        self.assertFalse(IS_LOOPBACK(""))


class IsLoopbackRequestBehaviorTest(unittest.TestCase):
    """Pins the loopback-peer term the predicate composes."""

    def test_none_request_reads_false(self):
        self.assertFalse(IS_LOOPBACK_REQUEST(None))

    def test_request_without_remote_reads_false(self):
        self.assertFalse(IS_LOOPBACK_REQUEST(object()))

    def test_none_remote_reads_false(self):
        self.assertFalse(IS_LOOPBACK_REQUEST(_StubRequest(None)))

    def test_ipv4_loopback_peer(self):
        self.assertTrue(IS_LOOPBACK_REQUEST(_StubRequest("127.0.0.1")))

    def test_ipv6_loopback_peer(self):
        self.assertTrue(IS_LOOPBACK_REQUEST(_StubRequest("::1")))

    def test_remote_peer_reads_false(self):
        self.assertFalse(IS_LOOPBACK_REQUEST(_StubRequest("192.168.1.10")))

    def test_invalid_peer_reads_false(self):
        self.assertFalse(IS_LOOPBACK_REQUEST(_StubRequest("not-an-ip")))


class DedicatedInstallPredicateTest(unittest.TestCase):
    """P-direct truth table + REPLACE-by-construction."""

    def test_truth_table(self):
        """allowed iff flag AND (loopback listener OR loopback peer)."""
        cases = [
            # (flag_value, listen_address, request, expected)
            (True, "127.0.0.1", None, True),
            (False, "127.0.0.1", None, False),
            (True, "0.0.0.0", None, False),
            (False, "0.0.0.0", None, False),
            (True, "::1", None, True),
            (True, "not-an-ip", None, False),  # invalid listen -> deny
            # loopback peer on a public listener (ComfyUI Desktop default)
            (True, "0.0.0.0", _StubRequest("127.0.0.1"), True),
            (True, "0.0.0.0", _StubRequest("::1"), True),
            # remote peer on a public listener stays denied
            (True, "0.0.0.0", _StubRequest("192.168.1.10"), False),
            (True, "0.0.0.0", _StubRequest("10.0.0.5"), False),
            # flag still gates the loopback-peer allow
            (False, "0.0.0.0", _StubRequest("127.0.0.1"), False),
        ]
        for flag_value, listen, request, expected in cases:
            with self.subTest(flag=flag_value, listen=listen, remote=getattr(request, "remote", None)):
                result = PREDICATE(flag_value, listen, request)
                self.assertIsInstance(result, bool)
                self.assertEqual(result, expected)

    def test_request_defaults_to_none(self):
        """Old 2-arg calls keep the bind-only behavior."""
        self.assertTrue(PREDICATE(True, "127.0.0.1"))
        self.assertFalse(PREDICATE(True, "0.0.0.0"))

    def test_falsy_flag_values_deny(self):
        """Secure-by-default: any falsy flag never allows."""
        for falsy in (False, None, 0, ""):
            with self.subTest(flag=falsy):
                self.assertFalse(PREDICATE(falsy, "127.0.0.1"))
                self.assertFalse(PREDICATE(falsy, "0.0.0.0", _StubRequest("127.0.0.1")))

    def test_signature_has_no_security_level(self):
        """(flag_value, listen_address, request=None) — no security_level term."""
        params = inspect.signature(PREDICATE).parameters
        self.assertEqual(list(params), ["flag_value", "listen_address", "request"])
        self.assertIsNone(params["request"].default)
        for name in params:
            self.assertNotIn("security", name)
            self.assertNotIn("network_mode", name)

    def test_body_free_of_config_machinery(self):
        """Body references no security_level plumbing, config reader, or the
        import-time `is_local_mode` snapshot (request-time evaluation)."""
        forbidden = {
            "is_allowed_security_level",
            "security_level",
            "get_config",
            "core",
            "is_local_mode",
            "network_mode",
            "args",
        }
        seen = set()
        for node in ast.walk(PREDICATE_NODE):
            if isinstance(node, ast.Name):
                seen.add(node.id)
            elif isinstance(node, ast.Attribute):
                seen.add(node.attr)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                seen.add(node.value)
        self.assertEqual(
            seen & forbidden, set(),
            "predicate body must stay config-import-free",
        )

    def test_cross_flag_isolation_by_construction(self):
        """A single flag_value input cannot consult the other flag."""
        seen_strings = {
            node.value
            for node in ast.walk(PREDICATE_NODE)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        }
        self.assertNotIn("allow_git_url_install", seen_strings)
        self.assertNotIn("allow_pip_install", seen_strings)
        self.assertTrue(PREDICATE(True, "127.0.0.1"))
        self.assertFalse(PREDICATE(False, "127.0.0.1"))

    def test_purity_deterministic(self):
        """Pure predicate — repeat calls identical."""
        for _ in range(3):
            self.assertTrue(PREDICATE(True, "127.0.0.1"))
            self.assertFalse(PREDICATE(True, "0.0.0.0"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
