import json
import os
from pathlib import Path

import pytest

from js_lift import NODE, JsSource, run_node, slice_braced

JS = JsSource(Path(os.environ.get("MANAGER_JS_DIR") or (Path(__file__).resolve().parent.parent / "comfyui_manager" / "js")))

pytestmark = pytest.mark.skipif(NODE is None, reason="node is required to execute the lifted production JS")


def save(status, body="", content_type=None, status_text="", fails=False):
    answer = {"status": status, "statusText": status_text,
              "headers": {"Content-Type": content_type} if content_type else {}}
    script = """
        %s
        const calls = [];
        const api = {fetchApi: async () => {
            if(%s) {
                throw new TypeError('Failed to fetch');
            }
            const response = new Response(null, %s);
            response.text = async () => %s;
            return response;
        }};
        const show_message = (message) => calls.push(message);
        const SnapshotManager = {instance: {
            invalidateControl: async () => calls.push('list refreshed'),
            updateMessage: (text) => calls.push('message line: ' + text),
        }};
        %s
        await save_current_snapshot();
        console.log(JSON.stringify(calls));
    """ % (
        JS.lift_declaration("common.js", "export async function failureReason(res)"),
        json.dumps(fails), json.dumps(answer), json.dumps(body),
        slice_braced(JS.text("snapshot.js"), "async function save_current_snapshot()"),
    )
    return run_node(script)


def not_saved(reason):
    return {"kind": "error", "title": "Snapshot not saved", "detail": reason}


@pytest.mark.parametrize("status, body, content_type, status_text, reason", [
    (400, "Permission denied", "text/plain; charset=utf-8", "Bad Request", "Permission denied"),
    (400, "", None, "Bad Request", "HTTP 400 Bad Request"),
    (500, "<html>Internal Server Error</html>", "text/html", "Internal Server Error", "HTTP 500 Internal Server Error"),
], ids=["a reason", "no text", "a page"])
def test_a_save_that_failed_says_why_and_not_that_it_saved(status, body, content_type, status_text, reason):
    assert save(status, body, content_type, status_text) == ["list refreshed", not_saved(reason)]


def test_a_save_without_an_answer_says_why_and_not_that_it_saved():
    assert save(0, fails=True) == ["list refreshed", not_saved("TypeError: Failed to fetch")]


def test_a_save_that_succeeded_says_it_saved():
    assert save(200, status_text="OK") == ["list refreshed", "message line: <BR>Current snapshot saved."]
