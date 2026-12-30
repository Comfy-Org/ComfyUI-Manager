"""RED->GREEN guard for the warning before "Try fix" runs (issue #2052).

WHY

"Try fix" (`mode: "fix"` in js/custom-nodes-manager.js) forcibly installs the
dependencies of the selected nodepack. The maintainer said on the issue that
this can break nodepacks that require different versions of the same packages,
that the feature is therefore not applied automatically, and that it seems
necessary to add a warning message to the button.

The shipped `installNodes` confirms uninstall and reinstall, and asks about
dependency changes for install and switch, but a "fix" click went straight to
the queue with no warning at all. These cases execute the lifted shipped
`installNodes` in node and pin the behaviour: declining the warning queues
nothing, accepting it queues the fix as before, and other modes show no
Try fix warning.
"""
import json
import os
import unittest
from pathlib import Path

from js_lift import NODE, JsSource, run_node, slice_braced

REPO_ROOT = Path(__file__).resolve().parent.parent
JS = JsSource(os.environ.get("MANAGER_JS_DIR") or (REPO_ROOT / "js"))
MANAGER = "custom-nodes-manager.js"
COMMON = "common.js"


def _lift_get_time_ago() -> str:
    span = JS.lift_span(COMMON, "export function getTimeAgo(",
                        "'in a year', diff < 0);")
    return span.replace("export ", "", 1) + "\n}"


def _preamble() -> str:
    return "\n".join([
        JS.lift_declaration(COMMON, "export function sanitizeHTML("),
        _lift_get_time_ago(),
    ])


def _methods() -> str:
    return ",\n".join(
        slice_braced(JS.text(MANAGER), "\n\t" + marker) for marker in [
            "async installNodes(list, btn, title, selected_version)",
            "async alertIfQueueBusy(action_label)",
            "showError(err)",
            "showMessage(msg, color)",
            "showStatus(msg, color)",
        ])


def _run(mode, answer, busy_after_confirm=False):
    script = """
        %s
        const calls = [];
        const confirms = [];
        let statusCalls = 0;
        const api = {fetchApi: async path => { calls.push(path); return {
            ok: true, status: 200, statusText: '',
            headers: new Headers({'Content-Type': 'application/json'}),
            json: async () => {
                if (path === '/manager/queue/status') {
                    statusCalls++;
                    return {is_processing: %s && statusCalls > 1};
                }
                return {is_processing: false};
            }, text: async () => 'none'}; }};
        const managerFetch = api.fetchApi;
        const customConfirm = async msg => { confirms.push(msg); return %s; };
        const customAlert = () => {};
        const show_message = () => {};
        const showTerminal = () => {};
        const item = {title: 'Pack', originalData: {}, hash: 'pack'};
        const elements = {};
        const ctx = {
            %s,
            element: {querySelector: selector => elements[selector] ||= {innerHTML: '', textContent: ''},
                      querySelectorAll: () => []},
            grid: {getRowItemBy: () => item, scrollRowIntoView() {}, updateCell() {}, onNextUpdated() {}},
            focusInstall() {return true;},
            showStop() {},
        };
        await ctx.installNodes(['pack'], {target: {classList: {add() {}, remove() {}}},
            label: 'Operation', mode: %s}, '', null);
        console.log(JSON.stringify({calls, confirms}));
    """ % (_preamble(), "true" if busy_after_confirm else "false", "true" if answer else "false", _methods(), json.dumps(mode))
    return run_node(script)


@unittest.skipIf(NODE is None, "node is required to execute the lifted production JS")
class TryFixWarningTest(unittest.TestCase):
    def test_declining_the_warning_queues_no_fix(self):
        out = _run("fix", False)
        self.assertEqual(len(out["confirms"]), 1, out)
        self.assertIn("forcibly installs", out["confirms"][0])
        self.assertIn("other nodepacks", out["confirms"][0])
        self.assertNotIn("/manager/queue/fix", out["calls"])
        self.assertNotIn("/manager/queue/reset", out["calls"])

    def test_accepting_the_warning_queues_the_fix(self):
        out = _run("fix", True)
        self.assertEqual(len(out["confirms"]), 1, out)
        self.assertLess(out["calls"].index("/manager/queue/reset"),
                        out["calls"].index("/manager/queue/fix"))
        self.assertLess(out["calls"].index("/manager/queue/fix"),
                        out["calls"].index("/manager/queue/start"))

    def test_queue_busy_after_the_warning_queues_no_fix(self):
        out = _run("fix", True, busy_after_confirm=True)
        self.assertEqual(len(out["confirms"]), 1, out)
        self.assertNotIn("/manager/queue/fix", out["calls"])
        self.assertNotIn("/manager/queue/reset", out["calls"])

    def test_install_shows_no_try_fix_warning(self):
        out = _run("install", False)
        self.assertEqual(out["confirms"], [])
        self.assertIn("/manager/queue/install", out["calls"])


if __name__ == "__main__":
    unittest.main()
