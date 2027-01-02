"""The Restart button of the Manager menu, which turns into Stop while the queue runs.

An extension can rewrite the label of the button (a translation is the usual case), so
a click must restart or stop by what the queue is doing, whatever the label says.
"""
import json
import os
from pathlib import Path

import pytest

from js_lift import NODE, JsSource, run_node

JS = JsSource(Path(os.environ.get("MANAGER_JS_DIR") or (Path(__file__).resolve().parent.parent / "comfyui_manager" / "js")))

pytestmark = pytest.mark.skipif(NODE is None, reason="node is required to execute the lifted production JS")

FILE = "comfyui-manager.js"

REWRITTEN = {"Restart": "Rewritten A", "Stop": "Rewritten B"}


def click(steps, rewrite):
    script = """
        const rewrite = %s;
        class RewritingButton {
            constructor(label) { this.style = {}; this.disabled = false; this.innerText = label; }
            get innerText() { return this.label; }
            set innerText(label) { this.label = rewrite[label] ?? label; }
            get textContent() { return this.label; }
            set textContent(label) { this.innerText = label; }
        }
        globalThis.window = {};
        const calls = [];
        const rebootAPI = () => { calls.push('restart'); return true; };
        const managerFetch = (url) => { calls.push(url); };
        const isLoginOn = () => false;
        const infoToast = (title, message) => { calls.push('toast: ' + message); };
        %s
        update_comfyui_button = new RewritingButton('Update ComfyUI');
        switch_comfyui_button = new RewritingButton('Switch ComfyUI');
        update_all_button = new RewritingButton('Update All');
        restart_stop_button = new RewritingButton('Restart');
        %s
        %s
        %s
        for (const step of %s) {
            await {in_progress: set_inprogress_mode, done: reset_action_buttons}[step]();
        }
        restartOrStop();
        console.log(JSON.stringify({label: restart_stop_button.innerText, calls}));
    """ % (json.dumps(rewrite),
           JS.lift_span(FILE, "var update_comfyui_button = null;", "var update_policy_chosen = false;"),
           JS.lift_declaration(FILE, "async function set_inprogress_mode()"),
           JS.lift_declaration(FILE, "async function reset_action_buttons()"),
           JS.lift_declaration("common.js", "async function stopQueue()") + JS.lift_declaration(FILE, "function restartOrStop()"),
           json.dumps(steps))
    return run_node(script)


IDLE = [
    pytest.param([], id="menu just opened"),
    pytest.param(["in_progress", "done"], id="after the queue is done"),
]


@pytest.mark.parametrize("rewrite", [{}, REWRITTEN], ids=["English", "rewritten"])
@pytest.mark.parametrize("steps", IDLE)
def test_restart_restarts_comfyui(steps, rewrite):
    result = click(steps, rewrite)

    assert result["calls"] == ["restart"], result


@pytest.mark.parametrize("rewrite", [{}, REWRITTEN], ids=["English", "rewritten"])
def test_stop_stops_the_queue_while_it_runs(rewrite):
    result = click(["in_progress"], rewrite)

    assert result["calls"] == ["/v2/manager/queue/reset", "toast: Remaining tasks will stop after completing the current task."], result
