"""The Model Manager ends its pending install when its own queue ends.

The server reports the end of every queue with two dicts, `nodepack_result` and
`model_result`, keyed by the id of each task. A queue that ends with the results of
the rows an install waits for ends it and reports them. A queue that ends without one is
another one's while tasks are left, and leaves the install pending with its Stop button in place. With no task
left, the install is over without a result, as when a node pack queue ends after a model
install request was refused, and the dialog returns to idle without reporting anything.

The cases run the shipped `onQueueStatus` and `onQueueCompleted` of model-manager.js in
node, against a stand-in for the dialog that records what the handlers do to it and a
stand-in for `/manager/queue/status`. The last cases run `installModels` as well, with a
queue that is still running when the request that started it is answered, and with one
that has ended before.
"""
import json
import os
from pathlib import Path

import pytest

from js_lift import NODE, TEXT_OF_HTML, JsSource, run_node, slice_braced

JS = JsSource(Path(os.environ.get("MANAGER_JS_DIR") or (Path(__file__).resolve().parent.parent / "js")))

pytestmark = pytest.mark.skipif(NODE is None, reason="node is required to execute the lifted production JS")

OTHER_QUEUE = {"status": "done", "nodepack_result": {"pack": "success"}, "model_result": {}}
REFRESH = "To apply the installed model, please click the 'Refresh' button."


DOWNLOADING = {"total_count": 2, "done_count": 0, "in_progress_count": 1, "is_processing": True}
NOTHING_LEFT = {"total_count": 0, "done_count": 0, "in_progress_count": 0, "is_processing": False}
# the server keeps the model results of the queue before until the next one is started
EARLIER_RESULTS_ONLY = {"total_count": 1, "done_count": 1, "in_progress_count": 0, "is_processing": False}


def run(events, queue_status=DOWNLOADING, install_started_while_asking=False):
    """Queue two models, deliver `events`, and return what the handlers did after each one.

    `queue_status` is what the server answers when it is asked what is left in the queue.
    With `install_started_while_asking`, another install of the page starts before that
    answer arrives."""
    source = JS.text("model-manager.js")
    script = """
        %s
        const calls = [];
        const rows = [{hash: 'model-a', name: 'Model A', refresh: true}, {hash: 'model-b', name: 'Model B', refresh: true}];
        const self = {
            modelList: rows,
            installs: [{
                btn: {classList: {remove: () => calls.push('button idle')}},
                targets: rows,
                sent: true,
            }],
            grid: {updateCell: (item) => calls.push('cell ' + item.hash + (item.refresh ? ', refresh required' : ''))},
            hideLoading() {},
            hideStop: () => calls.push('stop hidden'),
            showRefresh: () => calls.push('refresh shown'),
            showStatus: (text) => calls.push('status: ' + text),
            showError: (text) => calls.push('error: ' + text),
            showMessage: (text) => calls.push('message: ' + text),
            %s,
            %s,
            %s,
            %s,
        };
        const ModelManager = {instance: self};
        const api = {fetchApi: async (path) => {
            calls.push('asked ' + path);
            if(%s) {
                self.installs.push({
                    btn: {classList: {remove: () => calls.push('button of the new install idle')}},
                    targets: [{hash: 'model-c', name: 'Model C', refresh: true}],
                    sent: false,
                });
            }
            return {json: async () => (%s)};
        }};
        const show_message = (message) => calls.push({dialog: message});
        %s
        %s
        const infoToast = () => calls.push('toast');

        const steps = [];
        for(const detail of %s) {
            calls.length = 0;
            await self.onQueueStatus({detail});
            // onQueueStatus does not wait for the completion, which may ask the server first
            await new Promise((resolve) => setTimeout(resolve));
            steps.push({pending: self.installs.length > 0, calls: [...calls]});
        }
        console.log(JSON.stringify(steps));
    """ % (
        JS.lift_declaration("common.js", "export function sanitizeHTML("),
        slice_braced(source, "async onQueueStatus(event)"),
        slice_braced(source, "async onQueueCompleted(info)"),
        slice_braced(source, "\n\tendInstalls()"),
        slice_braced(source, "\n\trowsOf(hash)"),
        json.dumps(install_started_while_asking),
        json.dumps(queue_status),
        TEXT_OF_HTML,
        JS.lift_declaration("common.js", "export function outcomeKind("),
        json.dumps(events),
    )
    return run_node(script)


@pytest.mark.parametrize("event", [
    OTHER_QUEUE,
    {"status": "done", "nodepack_result": {"pack": "success"}},
])
def test_queue_without_a_model_result_leaves_the_install_pending(event):
    assert run([event]) == [{"pending": True, "calls": ["asked /manager/queue/status"]}]


@pytest.mark.parametrize("queue_status", [NOTHING_LEFT, EARLIER_RESULTS_ONLY])
def test_install_that_ends_without_a_result_returns_to_idle(queue_status):
    assert run([OTHER_QUEUE], queue_status=queue_status) == [{"pending": False, "calls": [
        "asked /manager/queue/status", "stop hidden", "button idle", "cell model-a, refresh required", "cell model-b, refresh required",
    ]}]


def test_install_started_while_the_server_is_asked_stays_pending():
    assert run([OTHER_QUEUE], queue_status=NOTHING_LEFT, install_started_while_asking=True) == [
        {"pending": True, "calls": [
            "asked /manager/queue/status", "button idle", "cell model-a, refresh required", "cell model-b, refresh required",
        ]},
    ]


def test_queue_with_the_model_results_ends_the_install():
    own_queue = {"status": "done", "nodepack_result": {},
                 "model_result": {"model-a": "success", "model-b": "success"}}

    other, own = run([OTHER_QUEUE, own_queue])

    assert other == {"pending": True, "calls": ["asked /manager/queue/status"]}
    assert own == {"pending": False, "calls": [
        "stop hidden", "button idle", "cell model-a, refresh required", "cell model-b, refresh required",
        "status: Install 2 models successfully", "refresh shown", "message: " + REFRESH, "toast",
    ]}


def test_failed_download_is_reported_as_text():
    failure = "HTTP Error 404: <b>Not Found</b>"
    escaped = "HTTP Error 404: &lt;b&gt;Not Found&lt;/b&gt;\n"

    (step,) = run([{"status": "done", "nodepack_result": {},
                    "model_result": {"model-a": failure, "model-b": "success"}}])

    assert step["pending"] is False
    assert "error: " + escaped in step["calls"]
    assert {"dialog": {"kind": "warning", "title": "Model not installed",
                       "text": "1 of 2 models were installed.",
                       "lists": [{"items": [{"name": "Model A", "reason": failure}]}]}} in step["calls"]
    assert "cell model-a" in step["calls"] and "cell model-b, refresh required" in step["calls"]
    assert "refresh shown" in step["calls"] and "message: " + REFRESH in step["calls"]
    assert not [call for call in step["calls"] if str(call).startswith("status: ")]


def test_a_failed_download_asks_for_no_refresh():
    (step,) = run([{"status": "done", "nodepack_result": {},
                    "model_result": {"model-a": "HTTP Error 404: Not Found", "model-b": "File is not a zip file"}}])

    assert {"dialog": {"kind": "error", "title": "Models not installed",
                       "lists": [{"items": [{"name": "Model A", "reason": "HTTP Error 404: Not Found"},
                                            {"name": "Model B", "reason": "File is not a zip file"}]}]}} in step["calls"]
    assert "cell model-a" in step["calls"] and "cell model-b" in step["calls"]
    assert "refresh shown" not in step["calls"] and "message: " + REFRESH not in step["calls"]


def install(queue_ends_before_the_start_is_answered):
    """Install one model, and return whether the install is pending and the Stop button shown."""
    source = JS.text("model-manager.js")
    script = """
        %s
        let stop_shown = false;
        const row = {hash: 'model-a', name: 'a', originalData: {}};
        const self = {
            modelList: [row],
            installs: [],
            grid: {scrollRowIntoView() {}, updateCell() {}},
            focusInstall: () => true,
            hideLoading() {},
            showStop: () => { stop_shown = true; },
            hideStop: () => { stop_shown = false; },
            showRefresh() {}, showStatus() {}, showError() {}, showMessage() {},
            %s,
            %s,
            %s,
            %s,
            %s,
        };
        const ModelManager = {instance: self};
        const api = {fetchApi: async (path) => {
            if(path == '/manager/queue/status') {
                return {json: async () => ({is_processing: false, total_count: 0, done_count: 0})};
            }
            if(path == '/manager/queue/start' && %s) {
                // a download that fails at once: the queue ends while the request is on its way
                await self.onQueueStatus({detail: {
                    status: 'done', nodepack_result: {}, model_result: {'model-a': 'download failed'},
                }});
            }
            return {status: 200};
        }};
        const managerFetch = api.fetchApi;
        const show_message = () => {};
        %s
        %s
        const showTerminal = () => {};
        const infoToast = () => {};

        const button = {classList: {add() {}, remove() {}}};
        await self.installModels([row], button);
        console.log(JSON.stringify({pending: self.installs.length > 0, stop_shown}));
    """ % (
        JS.lift_declaration("common.js", "export function sanitizeHTML("),
        slice_braced(source, "async installModels(list, btn)"),
        slice_braced(source, "async onQueueStatus(event)"),
        slice_braced(source, "async onQueueCompleted(info)"),
        slice_braced(source, "\n\tendInstalls()"),
        slice_braced(source, "\n\trowsOf(hash)"),
        json.dumps(queue_ends_before_the_start_is_answered),
        TEXT_OF_HTML,
        JS.lift_declaration("common.js", "export function outcomeKind("),
    )
    return run_node(script)


def test_started_install_is_pending_with_its_stop_button():
    assert install(queue_ends_before_the_start_is_answered=False) == {"pending": True, "stop_shown": True}


def test_queue_that_ends_before_its_start_is_answered_leaves_no_stop_button():
    assert install(queue_ends_before_the_start_is_answered=True) == {"pending": False, "stop_shown": False}


def test_same_named_downloads_keep_separate_queue_results():
    script = """
        %s
        const sizeToBytes = v => v;
        const manager = {%s};
        const common = {name: "Zero123 3D object Model", reference: "https://example.invalid/zero123",
                        base: "Zero123", type: "checkpoint", save_path: "checkpoints"};
        const first = {...common, filename: "105000.ckpt", url: common.reference + "/105000.ckpt"};
        const second = {...common, filename: "165000.ckpt", url: common.reference + "/165000.ckpt"};
        const rows = manager.getModelList([first, second, {...first, save_path: "checkpoints/other"}]);
        const results = {[rows[0].hash]: "failed", [rows[1].hash]: "success", [rows[2].hash]: "success"};
        console.log(JSON.stringify(rows.map(row => results[row.hash])));
    """ % (
        JS.lift_declaration("common.js", "export function md5("),
        slice_braced(JS.text("model-manager.js"), "getModelList(models)"),
    )
    assert run_node(script) == ["failed", "success", "success"]
