import json
import os
import unittest
from pathlib import Path

from js_lift import NODE, JsSource, run_node, slice_braced, slice_object_entry

REPO_ROOT = Path(__file__).resolve().parent.parent

JS = JsSource(os.environ.get("MANAGER_JS_DIR") or (REPO_ROOT / "comfyui_manager" / "js"))

MANAGER = "custom-nodes-manager.js"
COMMON = "common.js"

VERSION_ANCHOR = "id: 'version',"
HELPER_MARKER = "function compareVersionSpecs"


def _helper_source() -> str:
    return slice_braced(JS.text(MANAGER), HELPER_MARKER)


def _version_formatter() -> str:
    block = slice_object_entry(JS.text(MANAGER), VERSION_ANCHOR)
    marker = "formatter:"
    return block[block.index(marker) + len(marker):].strip()


def _sanitize_html_source() -> str:
    return JS.lift_declaration(COMMON, "export function sanitizeHTML(")


def _render(formatter_source: str, installed, cnr_latest, **row) -> str:
    script = "\n".join([
        _sanitize_html_source(),
        _helper_source(),
        "const formatter = %s;" % (formatter_source,),
        "const rowItem = %s;" % json.dumps({"cnr_latest": cnr_latest, "originalData": {"id": "x"}, **row}),
        "console.log(JSON.stringify({markup: String(formatter(%s, rowItem, {}))}));"
        % json.dumps(installed),
    ])
    return run_node(script)["markup"]


BADGE = "<div>%s</div><div>[↑%s]</div>"

CASES = [
    ("1.78.1", "1.47.0", "1.78.1",
     "issue #3272: locally newer must NOT be flagged as updatable"),
    ("1.47.0", "1.47.0", "1.47.0",
     "equal versions: no badge"),
    ("1.0.0", "1.47.0", BADGE % ("1.0.0", "1.47.0"),
     "registry is genuinely newer: badge kept"),
    ("1.78.1", "0.0.0", "1.78.1",
     "manager_core's 'no latest_version' sentinel must not render [↑0.0.0]"),
    ("0.0.0", "1.47.0", BADGE % ("0.0.0", "1.47.0"),
     "a 0.0.0 install is still older than the registry: badge kept"),
    ("1.2", "1.10.0", BADGE % ("1.2", "1.10.0"),
     "numeric compare: 1.10.0 > 1.2 (a string compare would miss this update)"),
    ("1.10.0", "1.2", "1.10.0",
     "numeric compare: 1.10.0 > 1.2, so no badge"),
    ("nightly", "1.47.0", "<div>nightly</div><div>[1.47.0]</div>",
     "the nightly branch is untouched: no arrow, badge-free"),
    ("1.2.3rc1", "1.47.0", BADGE % ("1.2.3rc1", "1.47.0"),
     "unparseable spec: legacy string behavior kept"),
]


UNORDERED_CASES = [
    ("2.0.0rc1", "1.47.0", "enabled", "false", "2.0.0rc1",
     "a release candidate of a newer version is not behind the registry"),
    ("1.0.0-beta.2", "0.9.0", "enabled", "false", "1.0.0-beta.2",
     "a beta of a newer version is not behind the registry"),
    ("1.0.0", "nightly", "enabled", "false", "1.0.0",
     "a nodepack without a version in the registry has nothing to update to"),
    ("1.2.3rc1", "1.47.0", "enabled", "true", BADGE % ("1.2.3rc1", "1.47.0"),
     "the server offers the update: badge kept"),
    ("1.2.3rc1", "1.47.0", "disabled", "false", BADGE % ("1.2.3rc1", "1.47.0"),
     "disabled: the server has no answer, legacy string behavior kept"),
    ("1.78.1", "1.47.0", "enabled", "true", "1.78.1",
     "versions the helper orders do not read update-state"),
]


@unittest.skipIf(NODE is None, "node is required to execute the lifted production JS")
class VersionBadgeSemverTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.formatter = _version_formatter()

    def _markup(self, installed, cnr_latest) -> str:
        return _render(self.formatter, installed, cnr_latest)

    def test_the_badge_follows_numeric_ordering(self):
        for installed, latest, expected, why in CASES:
            with self.subTest(installed=installed, cnr_latest=latest):
                self.assertEqual(self._markup(installed, latest), expected, why)

    def test_an_enabled_nodepack_follows_the_server_for_versions_the_helper_cannot_order(self):
        for installed, latest, state, update_state, expected, why in UNORDERED_CASES:
            with self.subTest(installed=installed, cnr_latest=latest, state=state):
                row = {"state": state, "update-state": update_state}
                self.assertEqual(_render(self.formatter, installed, latest, **row), expected, why)


@unittest.skipIf(NODE is None, "node is required to execute the lifted production JS")
class CompareVersionSpecsTest(unittest.TestCase):
    def _compare(self, a, b):
        out = run_node(
            "%s\nconsole.log(JSON.stringify({r: compareVersionSpecs(%s, %s)}));"
            % (_helper_source(), json.dumps(a), json.dumps(b))
        )
        return out["r"]

    def test_dot_separated_specs_order_numerically(self):
        self.assertEqual(self._compare("1.2.10", "1.2.9"), 1)
        self.assertEqual(self._compare("1.10.0", "1.9"), 1)
        self.assertEqual(self._compare("1.9", "1.10.0"), -1)
        self.assertEqual(self._compare("1.47.0", "1.47.0"), 0)
        self.assertEqual(self._compare("1.2", "1.2.0"), 0)

    def test_non_numeric_specs_return_null(self):
        self.assertIsNone(self._compare("nightly", "1.47.0"))
        self.assertIsNone(self._compare("1.2.3rc1", "1.47.0"))
        self.assertIsNone(self._compare("1.47.0", ""))


if __name__ == "__main__":
    unittest.main()
