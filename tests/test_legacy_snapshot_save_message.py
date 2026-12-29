import json
import os
from pathlib import Path

import pytest

from js_lift import NODE, JsSource, run_node, slice_braced

JS = JsSource(Path(os.environ.get("MANAGER_JS_DIR") or (Path(__file__).resolve().parent.parent / "comfyui_manager" / "js")))

pytestmark = pytest.mark.skipif(NODE is None, reason="node is required to execute the lifted production JS")


def answer(status, body="", content_type=None, status_text=""):
    return {"status": status, "statusText": status_text, "body": body,
            "headers": {"Content-Type": content_type} if content_type else {}}


def saves(*answers):
    script = """
        %s
        const answers = %s;
        const shown = [];
        let server_down = false;
        let foot = '<BR>';
        let refreshes = 0;
        const api = {fetchApi: async () => {
            const answer = answers.shift();
            server_down = answer === null;
            if(server_down) {
                throw new TypeError('Failed to fetch');
            }
            const response = new Response(null, answer);
            response.text = async () => answer.body;
            return response;
        }};
        const managerFetch = api.fetchApi;
        const show_message = (message) => shown.push(message);
        const SnapshotManager = {instance: {
            opening: 'the opening',
            startAction: () => {},
            readAgain: async () => {
                if(server_down) {
                    return 'TypeError: Failed to fetch';
                }
                refreshes++;
                foot = '<BR>';
            },
            updateMessage: (text) => { foot = text; },
        }};
        %s
        while(answers.length) {
            await save_current_snapshot();
        }
        console.log(JSON.stringify({shown, foot, refreshes}));
    """ % (
        JS.lift_failure_of(),
        json.dumps(list(answers)),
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
    result = saves(answer(status, body, content_type, status_text))
    assert (result["shown"], result["foot"]) == ([not_saved(reason)], "<BR>")


def test_a_save_without_an_answer_from_the_server_says_why_and_not_that_it_saved():
    result = saves(None)
    assert (result["shown"], result["foot"]) == ([not_saved("TypeError: Failed to fetch")], "<BR>")


def test_a_save_that_succeeded_says_it_saved():
    assert saves(answer(200, status_text="OK")) == {"shown": [], "foot": "<BR>Current snapshot saved.", "refreshes": 1}


def test_a_save_refused_after_one_that_succeeded_does_not_say_it_saved():
    refused = answer(400, "Permission denied", "text/plain; charset=utf-8", "Bad Request")
    result = saves(answer(200, status_text="OK"), refused)
    assert (result["shown"], result["foot"]) == ([not_saved("Permission denied")], "<BR>")
