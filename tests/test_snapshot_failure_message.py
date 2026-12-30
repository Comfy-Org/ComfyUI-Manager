"""The Snapshot Manager says why restoring, removing or saving a snapshot failed.

For an answer that is not a success, the message is a failure that names the snapshot and
the reason, both as text. The reason is the server's text when the answer is plain text, which is how the
server gives one, and otherwise the status line: most refusals carry no text, and a proxy
answers with a page of markup. A restart is asked for only after a restore that the
server accepted, and the snapshot is said to be saved only after a save that it accepted.

The cases run the shipped `restore_snapshot`, `remove_snapshot` and `save_current_snapshot` of snapshot.js in node,
with a stand-in for the API that answers as the case says and stand-ins for the dialog
that record what the handlers do.
"""
import json
import os
from pathlib import Path

import pytest

from js_lift import NODE, JsSource, run_node, slice_braced

JS = JsSource(Path(os.environ.get("MANAGER_JS_DIR") or (Path(__file__).resolve().parent.parent / "js")))

pytestmark = pytest.mark.skipif(NODE is None, reason="node is required to execute the lifted production JS")

NAME = "2026-01-01_00-00-00_<b>snapshot</b>"
PROXY_PAGE = "<html><body><h1>502 Bad Gateway</h1><hr><center>nginx</center></body></html>"
FORBIDDEN = "refused"


def run(action, status, body="", content_type=None, status_text="", fails=False):
    """Click Restore or Remove on the snapshot NAME; return what the handler did."""
    source = JS.text("snapshot.js")
    helper = JS.lift_failure_of()
    answer = {"status": status, "statusText": status_text,
              "headers": {"Content-Type": content_type} if content_type else {}}
    script = """
        %s
        %s
        const calls = [];
        const api = {fetchApi: async () => {
            if(%s) {
                throw new TypeError('Failed to fetch');
            }
            // a body is not allowed with every status, so the text is given by hand
            const response = new Response(null, %s);
            response.text = async () => %s;
            response.json = async () => JSON.parse(%s);
            return response;
        }};
        const managerFetch = api.fetchApi;
        const exceptionReason = String;
        const show_message = (message) => calls.push(message);
        const handle403Response = async () => calls.push('refused');
        const SnapshotManager = {instance: {
            opening: 'the opening',
            startAction: () => {},
            readAgain: async () => { calls.push('list refreshed'); },
            updateMessage: (text) => calls.push('message line: ' + text),
        }};
        %s
        %s
        %s
        const handlers = {Restore: restore_snapshot, Remove: remove_snapshot, Save: save_current_snapshot};
        await handlers[%s](%s);
        console.log(JSON.stringify(calls));
    """ % (
        JS.lift_declaration("common.js", "export function sanitizeHTML("), helper,
        json.dumps(fails), json.dumps(answer), json.dumps(body), json.dumps(body or "{}"),
        slice_braced(source, "async function restore_snapshot(target)"),
        slice_braced(source, "async function remove_snapshot(target)"),
        slice_braced(source, "async function save_current_snapshot()"),
        json.dumps(action), json.dumps(NAME),
    )
    return run_node(script)


def failure(action, reason):
    title = {"Restore": "Snapshot not restored", "Remove": "Snapshot not removed"}[action]
    return {"kind": "error", "title": title, "lists": [{"items": [{"name": NAME, "reason": reason}]}]}


REFUSALS = [
    pytest.param(400, "", None, "Bad Request", "HTTP 400 Bad Request", id="400 without text"),
    pytest.param(400, "Invalid <i>target</i>", "text/plain; charset=utf-8", "Bad Request",
                 "Invalid <i>target</i>", id="400 with a reason"),
    pytest.param(502, PROXY_PAGE, "text/html", "Bad Gateway", "HTTP 502 Bad Gateway", id="502 with the page of a proxy"),
    pytest.param(500, "", None, "", "HTTP 500", id="500 without a status text"),
]


@pytest.mark.parametrize("action", ["Restore", "Remove"])
@pytest.mark.parametrize("status, body, content_type, status_text, reason", REFUSALS)
def test_refused_request_names_the_snapshot_and_the_reason(action, status, body, content_type, status_text, reason):
    calls = run(action, status, body, content_type, status_text)

    assert calls == [failure(action, reason), "list refreshed"]


@pytest.mark.parametrize("action", ["Restore", "Remove"])
def test_request_without_an_answer_names_the_snapshot(action):
    calls = run(action, 0, fails=True)

    assert calls == [failure(action, "TypeError: Failed to fetch"), "list refreshed"]


@pytest.mark.parametrize("action", ["Restore", "Remove"])
def test_request_refused_by_the_security_level_asks_for_no_restart(action):
    assert run(action, 403, status_text="Forbidden") == [FORBIDDEN, "list refreshed"]


def test_accepted_restore_asks_for_a_restart():
    scheduled = {"kind": "done", "title": "Snapshot restore scheduled", "text": "The snapshot is restored when ComfyUI starts again.",
                 "lists": [{"items": [NAME]}], "restart": "Restart ComfyUI to restore it."}

    assert run("Restore", 200, status_text="OK") == [scheduled, "list refreshed"]


def test_accepted_removal_asks_for_none():
    assert run("Remove", 200, status_text="OK") == ["list refreshed"]


def not_saved(reason):
    return {"kind": "error", "title": "Snapshot not saved", "detail": reason}


@pytest.mark.parametrize("status, body, content_type, status_text, reason", REFUSALS)
def test_a_save_that_failed_says_why_and_not_that_it_saved(status, body, content_type, status_text, reason):
    assert run("Save", status, body, content_type, status_text) == [not_saved(reason), "message line: <BR>", "list refreshed"]


def test_a_save_without_an_answer_says_why_and_not_that_it_saved():
    assert run("Save", 0, fails=True) == [not_saved("TypeError: Failed to fetch"), "message line: <BR>", "list refreshed"]


def test_a_save_that_succeeded_says_it_saved():
    assert run("Save", 200, status_text="OK") == ["list refreshed", "message line: <BR>Current snapshot saved."]
