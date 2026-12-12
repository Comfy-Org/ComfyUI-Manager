"""Uninstall Selected of the Node Usage Analyzer queues the selected nodepacks and starts the queue.

The cases run the shipped `uninstallNodes` of common.js in node, on the rows that the shipped code of
node-usage-analyzer.js makes from two installed nodepacks as `/customnode/getlist` gives them: one that only the
registry lists, which comes without an `id`, and one of custom-node-list.json. A stand-in for the API records each
request that changes the queue and answers the start of the queue as the case says.
"""
import json
import os
from pathlib import Path

import pytest

from js_lift import NODE, TEXT_OF_HTML, JsSource, run_node, slice_braced
from test_workflow_node_scan import in_any_order

JS = JsSource(Path(os.environ.get("MANAGER_JS_DIR") or (Path(__file__).resolve().parent.parent / "js")))

pytestmark = pytest.mark.skipif(NODE is None, reason="node is required to execute the lifted production JS")

NODEPACKS = {"comfyui-registry-only": {"title": "Registry only", "state": "enabled", "version": "1.0.0"},
             "comfyui-listed": {"id": "comfyui-listed", "title": "Listed", "state": "enabled", "version": "nightly"}}
JSON_POST = {"method": "POST", "content_type": "application/json"}


def uninstall_selected(start_status, body="async () => ''"):
    """Select both rows and confirm Uninstall Selected; return the requests, the result and the messages."""
    script = """
        const requests = [], messages = [];
        const api = {fetchApi: async (route, options = {}) => {
            if(route === '/manager/queue/status') {
                return {status: 200, json: async () => ({is_processing: false})};
            }
            const request = {route, method: (options.method || 'GET').toUpperCase(),
                             content_type: new Headers(options.headers).get('Content-Type')};
            if(options.body) {
                request.id = JSON.parse(options.body).id ?? null;
            }
            requests.push(request);
            return {status: route === '/manager/queue/start' ? %s : 200, statusText: '', headers: new Headers({'Content-Type': 'text/plain'}), text: %s};
        }};
        const customConfirm = async () => true;
        const show_message = (text) => messages.push(text);
        %s
        const showTerminal = () => {};
        const md5 = (text) => 'md5 of ' + text;
        %s
        %s
        const node_packs = %s;
        const result = {};
        const models = [];
        %s);
        const answer = await uninstallNodes(models);
        console.log(JSON.stringify({requests, success: answer.success, messages}));
    """ % (
        json.dumps(start_status),
        body,
        TEXT_OF_HTML,
        JS.lift_declaration("common.js", "export function sanitizeHTML("),
        JS.lift_declaration("common.js", "export async function uninstallNodes(nodeList, options = {})")
        + JS.lift_declaration("common.js", "export async function failureReason(res)"),
        json.dumps(NODEPACKS),
        slice_braced(JS.text("node-usage-analyzer.js"), "Object.keys(node_packs).forEach((packKey, index) => "),
    )
    return run_node(script)


def test_the_selected_nodepacks_are_queued_by_their_names_and_the_queue_is_started():
    seen = uninstall_selected(start_status=200)
    first, *queued, last = seen["requests"]

    assert first == {"route": "/manager/queue/reset", **JSON_POST}
    assert in_any_order(queued) == in_any_order([
        {"route": "/manager/queue/uninstall", **JSON_POST, "id": "comfyui-registry-only"},
        {"route": "/manager/queue/uninstall", **JSON_POST, "id": "comfyui-listed"}])
    assert last == {"route": "/manager/queue/start", **JSON_POST}
    assert seen["success"] is True
    assert seen["messages"] == []


def test_a_queue_that_is_already_running_counts_as_started():
    assert uninstall_selected(start_status=201)["success"] is True


@pytest.mark.parametrize("status, body", [(400, "async () => ''"), (502, "async () => ''"), (502, "async () => { throw new TypeError('network error'); }")],
                         ids=["400", "502", "502-unreadable"])
def test_a_queue_that_does_not_start_is_reported(status, body):
    seen = uninstall_selected(start_status=status, body=body)

    assert seen["success"] is False
    assert [(message["kind"], message["title"], message["text"], ("HTTP %d" % status) in message["detail"]) for message in seen["messages"]] == [
        ("error", "Nodepack not uninstalled", "The queue did not start, so nothing was uninstalled.", True)]
