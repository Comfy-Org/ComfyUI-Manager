"""The legacy UI enables a disabled node pack that another extension asks for, and then restarts.

An extension asks through `cm.try-install-custom-node` for a node pack it needs. When the pack is
disabled, the legacy UI asks the user whether to enable it and restart. It enables the pack as
the Enable button of the Custom Nodes Manager does: it finds the pack in the node list, puts it
in the queue, and waits for the queue. It restarts only after the queue reports success, and
the wait has an end.

The cases run the shipped cm-api.js and common.js in Chromium against stand-ins for ComfyUI's
scripts; no ComfyUI server is used. The stand-in for the API answers each route as the case
says and records the requests.

Browser cases require Playwright and its Chromium install.
"""
import hashlib
import os
from pathlib import Path

import pytest

from test_grid_highlight_escaping import browser  # noqa: F401 -- fixture
from test_reload_after_restart import HOLD_THE_NEXT_READ
from test_update_all_result import SCRIPTS as PAGE_SCRIPTS

JS = Path(os.environ.get("MANAGER_JS_DIR") or (Path(__file__).resolve().parent.parent / "comfyui_manager" / "js"))
EXTENSION = "http://manager.test/extensions/comfyui-manager-legacy/"

GETLIST = "/v2/customnode/getlist"
STATUS = "/v2/manager/queue/status"
BATCH = "/v2/manager/queue/batch"
REBOOT = "/v2/manager/reboot"
BOOT = "/v2/manager/boot_id"
FIRST_START = "0" * 31 + "1"
LOAD = [("GET", BOOT)]
# the requests that enable the pack
ENABLE = [("GET", GETLIST), ("GET", STATUS), ("POST", BATCH)]

URL = "https://github.com/someone/Other-Pack"
# The entry of custom-node-list.json that the server sends with the request
TARGET = {"title": "Other Pack", "installed": "Disabled", "files": [URL], "id": "listed-id"}
# The node list as /v2/customnode/getlist answers it: rows by key
PACKS = {
    "another-pack": {"id": "another-pack", "title": "Another Pack", "version": "1.0.0", "state": "disabled",
                     "files": ["https://github.com/someone/Another-Pack"]},
    "from-the-registry": {"id": "from-the-registry", "title": "No Files", "version": "1.0.0", "state": "disabled"},
    "other-pack": {"id": "other-pack", "title": "Other Pack", "version": "nightly", "state": "disabled",
                   "files": [URL], "repository": URL},
}
UI_ID = hashlib.md5(b"other-pack").hexdigest()

SCRIPTS = {
    # `window.answers[route]` says how a route answers: `status`, `json`, `fails` for a request that
    # gets no answer, and for the batch route `result`, which the queue reports for the pack either
    # `before` the request is answered or after it; `remaining` is the number of batches the queue
    # then holds, this one included. With `emptied` the queue only reports that it has finished, and
    # with `silent` no report reaches the page. The end of an earlier run is reported while the
    # batch request is handled. A ComfyUI that was told to restart answers nothing more until
    # `reconnect` brings it back.
    "api.js": """
        class Api extends EventTarget {
            report(detail) {
                this.dispatchEvent(new CustomEvent('cm-queue-status', {detail}));
            }

            async fetchApi(path, options) {
                const route = path.split('?')[0];
                const answer = window.answers[route] ?? {};
                const body = options?.body ? JSON.parse(options.body) : null;
                window.requested.push({path, method: options?.method ?? 'GET', body});
                if(answer.fails || window.restarting) {
                    throw new TypeError('Failed to fetch');
                }
                window.restarting = route == '/v2/manager/reboot' && answer.status === undefined;
                if(route == '/v2/manager/queue/batch') {
                    this.report({status: 'all-done'});
                }
                if(answer.emptied) {
                    setTimeout(() => this.report({status: 'all-done'}), 50);
                }
                else if(answer.result !== undefined && !answer.silent) {
                    const report = () => {
                        this.report({status: 'in_progress', target: body.install[0].ui_id, batch_id: body.batch_id});
                        this.report({status: 'batch-done', batch_id: 'another-batch', nodepack_result: {}});
                        this.report({status: 'batch-done', batch_id: body.batch_id,
                                     remaining_batch_count: answer.remaining ?? 1,
                                     nodepack_result: answer.result === null ? {} : {[body.install[0].ui_id]: answer.result}});
                        this.report({status: 'all-done'});
                    };
                    if(answer.before) report(); else setTimeout(report, 50);
                }
                return {status: answer.status ?? 200, statusText: '', headers: new Headers(answer.json === undefined ? {} : {'Content-Type': 'application/json'}), json: async () => answer.json, text: async () => answer.text ?? ''};
            }
        }
        export const api = new Api();
    """,
    "app.js": "export const app = {};",
    "ui.js": PAGE_SCRIPTS["ui.js"],
}
MESSAGE = "#cm-message-dialog"


@pytest.fixture
def page(browser):  # noqa: F811
    page = browser.new_page()

    def route(request):
        url = request.request.url
        name = url.rsplit("/", 1)[-1]
        if url == "http://manager.test/":
            request.fulfill(body="<body></body>", content_type="text/html")
        elif url.startswith(EXTENSION) and (JS / name).is_file():
            request.fulfill(path=str(JS / name), content_type="text/css" if name.endswith(".css") else "text/javascript")
        elif url == "http://manager.test/scripts/" + name and name in SCRIPTS:
            request.fulfill(body=SCRIPTS[name], content_type="text/javascript")
        else:
            request.abort()

    page.route("**/*", route)
    page.errors = []
    page.on("pageerror", lambda error: page.errors.append(str(error)))
    page.goto("http://manager.test/")
    yield page
    page.close()


# The batch is accepted, and the queue reports the pack as enabled.
ENABLED = {"json": {"failed": []}, "result": "success"}


def answers(batch=ENABLED, reboot=None, packs=PACKS, getlist=None, status=None):
    """How the routes answer; by default the pack is listed as disabled, the queue is idle, the pack is enabled, and the restart is accepted."""
    return {
        GETLIST: {"json": {"channel": "default", "node_packs": packs}} if getlist is None else getlist,
        STATUS: {"json": {"is_processing": False}} if status is None else status,
        BATCH: batch,
        REBOOT: {} if reboot is None else reboot,
        BOOT: {"text": FIRST_START},
    }


def ask(page, answers, target=TARGET, msg="needed for the detector nodes"):
    """Deliver the request an extension makes for `target`."""
    page.evaluate("""async ({answers, target, msg, module}) => {
        window.requested = [];
        window.answers = answers;
        await import(module);
        const { api } = await import('/scripts/api.js');
        api.dispatchEvent(new CustomEvent('cm-api-try-install-customnode', {detail: {sender: 'Some Pack', msg, target}}));
    }""", {"answers": answers, "target": target, "msg": msg, "module": EXTENSION + "cm-api.js"})


def question(page):
    """The message of the Manager that asks whether to enable the pack and restart."""
    box = page.locator(MESSAGE)
    box.get_by_role("heading", name="Enable nodepack?").wait_for(timeout=5000)
    return box


def confirm(page):
    question(page).get_by_role("button", name="Enable and restart").click()


def paragraphs(box):
    return box.locator(".cm-message-body > p").all_inner_texts()


def buttons(box):
    return box.locator(".cm-message-footer button").evaluate_all(
        "buttons => buttons.map((button) => [button.innerText.trim(), button.classList.contains('cm-message-primary')])")


def only_the_message_of_the_manager_is_on_the_page(page):
    return page.evaluate("[...document.body.children].filter((box) => box.checkVisibility()).map((box) => box.firstElementChild?.id)") == ["cm-message-dialog"]


def kind_of(box):
    return box.evaluate("box => [...box.classList].find((name) => /^cm-message-(error|warning|done|info|progress)$/.test(name)).slice('cm-message-'.length)")


def shown(page, text):
    page.locator(MESSAGE).get_by_text(text).wait_for(timeout=5000)


def requested(page):
    return [(request["method"], request["path"].split("?")[0]) for request in page.evaluate("window.requested")]


def test_the_pack_is_enabled_through_the_queue_and_then_comfyui_restarts(page):
    ask(page, answers())
    confirm(page)

    shown(page, "Restarting ComfyUI")
    assert requested(page) == LOAD + ENABLE + [("POST", REBOOT)]
    assert page.evaluate("window.requested[1].path") == GETLIST + "?mode=cache&skip_update=true"
    batch = page.evaluate("window.requested[3].body")
    # what the Enable button of the Custom Nodes Manager sends for this row
    assert batch["install"] == [{**PACKS["other-pack"], "channel": "default", "mode": "cache",
                                 "ui_id": UI_ID, "skip_post_install": True}]
    assert set(batch) == {"batch_id", "install"}
    assert page.errors == []


def test_the_question_is_answered_from_the_keyboard(page):
    ask(page, answers())
    question(page)
    page.keyboard.press("Tab")
    page.keyboard.press("Enter")

    shown(page, "Restarting ComfyUI")
    assert requested(page)[-1] == ("POST", REBOOT)
    assert page.errors == []


def reconnect(page, restarted=True):
    page.evaluate("""async (restarted) => {
        window.restarting = false;
        if(restarted) {
            window.answers['%s'] = {text: window.answers['%s'].text.replace(/.$/, (digit) => Number(digit) + 1)};
        }
        (await import('/scripts/api.js')).api.dispatchEvent(new CustomEvent('reconnected'));
    }""" % (BOOT, BOOT), restarted)


def enabled(page):
    """The message of the Manager that says the nodepack is enabled and offers to load the page again."""
    box = page.locator(MESSAGE)
    box.get_by_role("heading", name="Nodepack enabled").wait_for(timeout=5000)
    return box


def test_when_comfyui_is_back_the_page_says_the_nodepack_is_enabled_and_offers_to_load_again(page):
    ask(page, answers())
    confirm(page)
    shown(page, "Restarting ComfyUI")
    reconnect(page)

    box = enabled(page)
    assert kind_of(box) == "done"
    assert paragraphs(box) == ["'Other Pack' is enabled, and ComfyUI is back.", "Reload this page to load what it adds to the page."]
    assert buttons(box) == [["Cancel", False], ["Reload", True]]
    assert only_the_message_of_the_manager_is_on_the_page(page)
    with page.expect_navigation():
        box.get_by_role("button", name="Reload").click()
    assert page.evaluate("window.requested === undefined")


def test_a_connection_that_only_came_back_leaves_the_restart_announced(page):
    ask(page, answers())
    confirm(page)
    shown(page, "Restarting ComfyUI")
    reconnect(page, restarted=False)

    page.wait_for_timeout(300)
    assert page.locator("#cm-message-dialog h2").inner_text().strip() == "Restarting ComfyUI"
    reconnect(page)
    enabled(page)
    assert page.errors == []


def test_a_restart_that_an_earlier_install_waits_for_is_asked_about_once(page):
    ask(page, answers())
    page.evaluate("""async (module) => {
        window.app = {extensionManager: {dialog: {confirm: async () => { window.askedByComfyUI = true; return false; }}}};
        (await import(module)).askAfterRestart();
    }""", EXTENSION + "common.js")
    confirm(page)
    shown(page, "Restarting ComfyUI")
    reconnect(page)

    enabled(page)
    page.wait_for_timeout(300)
    assert page.evaluate("window.askedByComfyUI") is None
    assert page.errors == []


def test_the_page_stays_when_the_user_does_not_load_it_again(page):
    ask(page, answers())
    confirm(page)
    shown(page, "Restarting ComfyUI")
    reconnect(page)
    enabled(page).get_by_role("button", name="Cancel").click()
    reconnect(page)

    page.wait_for_timeout(300)
    assert page.locator(MESSAGE).count() == 0
    assert page.evaluate("window.requested !== undefined")
    assert page.errors == []


def test_a_reconnection_after_a_question_that_was_declined_shows_nothing(page):
    ask(page, answers())
    question(page).get_by_role("button", name="Cancel").click()
    reconnect(page)

    page.wait_for_timeout(300)
    assert page.locator(MESSAGE).count() == 0
    assert page.errors == []


def test_a_report_that_arrives_before_the_request_is_answered_is_not_missed(page):
    ask(page, answers(batch={**ENABLED, "before": True}))
    confirm(page)

    shown(page, "Restarting ComfyUI")
    assert requested(page)[-1] == ("POST", REBOOT)


def test_the_restart_is_announced_when_the_server_restarts_without_answering(page):
    ask(page, answers(reboot={"fails": True}))
    confirm(page)

    shown(page, "Restarting ComfyUI")
    assert page.errors == []


def test_a_refused_restart_is_reported(page):
    ask(page, answers(reboot={"status": 403, "json": {"reason": "security_level"}}))
    confirm(page)

    shown(page, "The security level of the Manager does not allow this action.")
    assert requested(page)[-1] == ("POST", REBOOT)
    reconnect(page, restarted=False)
    page.wait_for_timeout(300)
    assert page.locator(MESSAGE + " h2").inner_text().strip() != "Nodepack enabled"
    assert page.errors == []


def test_a_nodepack_whose_restart_was_refused_is_reported_once_comfyui_restarts(page):
    ask(page, answers(reboot={"status": 403, "json": {"reason": "security_level"}}))
    confirm(page)
    shown(page, "The security level of the Manager does not allow this action.")
    reconnect(page)

    enabled(page)
    assert page.errors == []


def test_the_page_asks_with_the_question_of_the_change_made_last(page):
    # the later change can be a disable or an uninstall of the nodepack that was enabled: its message would say what is no longer so
    ask(page, answers(reboot={"status": 403, "json": {"reason": "security_level"}}))
    confirm(page)
    shown(page, "The security level of the Manager does not allow this action.")
    page.evaluate("""async (module) => {
        window.app = {extensionManager: {dialog: {confirm: async () => { window.askedByComfyUI = true; return false; }}}};
        (await import(module)).askAfterRestart();
    }""", EXTENSION + "common.js")
    reconnect(page)

    page.wait_for_function("window.askedByComfyUI")
    page.wait_for_timeout(300)
    assert page.locator(MESSAGE + " h2").inner_text().strip() != "Nodepack enabled"
    assert page.errors == []


@pytest.mark.parametrize("at_first", [{"fails": True}, {"status": 404, "text": "404: Not Found"}],
                         ids=["no answer", "a Manager from before the route"])
def test_the_restart_is_told_when_the_start_could_not_be_read_as_the_page_was_loaded(page, at_first):
    ask(page, {**answers(), BOOT: at_first})
    question(page)
    page.evaluate("([route, start]) => { window.answers[route] = {text: start}; }", [BOOT, FIRST_START])
    confirm(page)
    shown(page, "Restarting ComfyUI")
    reconnect(page, restarted="fails" in at_first)

    enabled(page)
    assert page.errors == []


def test_the_restart_is_requested_when_the_start_that_was_not_read_has_answered(page):
    ask(page, {**answers(), BOOT: {"fails": True}})
    question(page)
    page.evaluate("([route, start]) => { window.answers[route] = {text: start}; }", [BOOT, FIRST_START])
    page.evaluate(HOLD_THE_NEXT_READ, BOOT)
    confirm(page)

    page.wait_for_function("window.release !== undefined")
    page.wait_for_timeout(300)
    assert ("POST", REBOOT) not in requested(page)
    page.evaluate("window.release()")
    shown(page, "Restarting ComfyUI")
    reconnect(page)
    enabled(page)
    assert page.errors == []


@pytest.mark.parametrize("batch, reason", [
    ({"json": {"failed": ["other-pack"], "reasons": {"other-pack": {"reason": "security_level"}}}}, "The security level of the Manager does not allow this action."),
    ({"json": {"failed": ["other-pack"], "reasons": {"other-pack": {"text": "Invalid installation request"}}}}, "Invalid installation request"),
    ({"status": 500}, "HTTP 500"),
    ({"json": {"failed": []}, "result": "Cannot resolve install target: 'other-pack@nightly'"},
     "Cannot resolve install target: 'other-pack@nightly'"),
], ids=["refused by the security level", "refused with a reason", "an error answer", "failed in the queue"])
def test_comfyui_does_not_restart_when_the_pack_was_not_enabled(page, batch, reason):
    ask(page, answers(batch=batch))
    confirm(page)

    shown(page, "Nodepack not enabled")
    shown(page, reason)
    page.wait_for_timeout(300)
    assert requested(page) == LOAD + ENABLE
    assert page.errors == []


@pytest.mark.parametrize("batch", [{"json": {"failed": []}, "emptied": True}, {**ENABLED, "result": None}],
                         ids=["the queue was emptied", "the batch is reported without the pack"])
def test_a_queue_that_finishes_without_the_pack_ends_the_wait(page, batch):
    ask(page, answers(batch=batch))
    confirm(page)

    shown(page, "Nodepack not enabled")
    shown(page, "The queue finished without this nodepack. Check the nodepack in the Custom Nodes Manager.")
    page.wait_for_timeout(300)
    assert requested(page) == LOAD + ENABLE
    assert page.errors == []


def test_the_wait_ends_when_no_report_reaches_the_page(page):
    page.clock.install()
    ask(page, answers(batch={**ENABLED, "silent": True}))
    confirm(page)
    shown(page, "Enabling 'Other Pack'. ComfyUI restarts when it is done.")

    page.clock.fast_forward(59000)
    assert "Nodepack not enabled" not in page.locator(MESSAGE).inner_text()
    page.clock.fast_forward(2000)
    shown(page, "Nodepack not enabled")
    shown(page, "The queue did not report the result.")

    # the batch is run at some later time, as when another tab wakes the queue
    page.evaluate("""async (ui_id) => {
        const { api } = await import('/scripts/api.js');
        api.report({status: 'batch-done', batch_id: window.requested[3].body.batch_id, remaining_batch_count: 1,
                    nodepack_result: {[ui_id]: 'success'}});
    }""", UI_ID)
    page.clock.fast_forward(1000)
    assert requested(page) == LOAD + ENABLE
    assert page.errors == []


def test_a_queue_that_is_running_is_left_alone(page):
    ask(page, answers(status={"json": {"is_processing": True}}))
    confirm(page)

    shown(page, "Nodepack not enabled")
    shown(page, "Other tasks are running. Try again when they are done.")
    page.wait_for_timeout(300)
    assert requested(page) == LOAD + ENABLE[:2]
    assert page.errors == []


def test_comfyui_does_not_restart_while_other_work_is_queued_behind_the_pack(page):
    ask(page, answers(batch={**ENABLED, "remaining": 2}))
    confirm(page)

    shown(page, "Nodepack enabled")
    shown(page, "'Other Pack' was enabled. Other tasks are still running, so ComfyUI did not restart.")
    shown(page, "Restart ComfyUI when they are done.")
    page.wait_for_timeout(300)
    assert requested(page) == LOAD + ENABLE
    assert page.errors == []


def test_a_nodepack_that_was_enabled_while_other_work_was_queued_is_reported_once_comfyui_restarts(page):
    ask(page, answers(batch={**ENABLED, "remaining": 2}))
    confirm(page)
    shown(page, "Restart ComfyUI when they are done.")
    reconnect(page, restarted=False)
    page.wait_for_timeout(300)
    assert page.locator(MESSAGE).get_by_role("button", name="Reload").count() == 0
    reconnect(page)

    box = enabled(page)
    assert paragraphs(box) == ["'Other Pack' is enabled, and ComfyUI is back.", "Reload this page to load what it adds to the page."]
    assert page.errors == []


@pytest.mark.parametrize("packs", [
    {**PACKS, "other-pack": {**PACKS["other-pack"], "state": "enabled"}},
    {**PACKS, "other-pack": {**PACKS["other-pack"], "state": "not-installed"}},
    {key: pack for key, pack in PACKS.items() if key != "other-pack"},
], ids=["listed as enabled", "listed as not installed", "not listed"])
def test_a_pack_that_the_node_list_does_not_have_as_disabled_is_not_queued(page, packs):
    ask(page, answers(packs=packs))
    confirm(page)

    shown(page, "Nodepack not enabled")
    shown(page, "No disabled nodepack with this address was found. Check it in the Custom Nodes Manager.")
    page.wait_for_timeout(300)
    assert requested(page) == LOAD + ENABLE[:1]
    assert page.errors == []


def test_a_node_list_that_cannot_be_read_is_reported(page):
    ask(page, answers(getlist={"status": 500}))
    confirm(page)

    shown(page, "The nodepack list could not be read: HTTP 500")
    page.wait_for_timeout(300)
    assert requested(page) == LOAD + ENABLE[:1]


@pytest.mark.parametrize("failing, requests", [
    ({"getlist": {"fails": True}}, ENABLE[:1]),
    ({"status": {"fails": True}}, ENABLE[:2]),
    ({"batch": {"fails": True}}, ENABLE),
], ids=["the node list", "the queue status", "the batch request"])
def test_a_request_that_gets_no_answer_is_reported(page, failing, requests):
    ask(page, answers(**failing))
    confirm(page)

    shown(page, "Nodepack not enabled")
    shown(page, "Failed to fetch")
    page.wait_for_timeout(300)
    assert requested(page) == LOAD + requests
    assert page.errors == []


def test_text_from_the_node_list_and_the_queue_is_shown_as_text(page):
    markup = '<img src="/bad.png" onerror="window.__probe=1">'
    target = {**TARGET, "title": "Other " + markup}
    ask(page, answers(batch={"json": {"failed": []}, "result": "failed " + markup}), target, msg="needed " + markup)
    box = question(page)
    assert paragraphs(box)[0] == f"'Some Pack' needs the nodepack 'Other {markup}', which is disabled."
    assert paragraphs(box)[1] == "'Some Pack' says: needed " + markup
    assert box.locator("img").count() == 0
    confirm(page)

    shown(page, "failed " + markup)
    assert "Other " + markup in page.locator(MESSAGE + " .cm-message-list li").inner_text()
    assert page.locator(MESSAGE + " img").count() == 0
    assert page.evaluate("window.__probe === undefined")


def test_the_question_is_a_message_of_the_manager_with_both_nodepacks_and_what_the_asking_one_says(page):
    ask(page, answers())

    box = question(page)
    assert kind_of(box) == "info"
    assert paragraphs(box) == ["'Some Pack' needs the nodepack 'Other Pack', which is disabled.", "'Some Pack' says: needed for the detector nodes",
                               "ComfyUI restarts after it is enabled."]
    assert buttons(box) == [["Cancel", False], ["Enable and restart", True]]
    assert only_the_message_of_the_manager_is_on_the_page(page)
    assert requested(page) == LOAD


def test_a_request_that_says_nothing_adds_no_line(page):
    ask(page, answers(), msg="")

    assert paragraphs(question(page)) == ["'Some Pack' needs the nodepack 'Other Pack', which is disabled.", "ComfyUI restarts after it is enabled."]


@pytest.mark.parametrize("installed", ["Disabled", "True"], ids=["in the question", "in the report"])
def test_a_long_sentence_of_the_asking_nodepack_is_read_whole_without_scrolling(page, installed):
    says = "To use the nodes 'Detector Loader' and 'Segment Anything Pipe', the nodepack 'Other Pack' is required. Enable it first."
    ask(page, answers(), {**TARGET, "installed": installed}, msg=says + "\nIts README says more.")

    box = page.locator(MESSAGE)
    box.wait_for(timeout=5000)
    page.wait_for_function("() => [...document.styleSheets].some((sheet) => sheet.href?.endsWith('comfyui-gui-builder.css'))")
    assert paragraphs(box)[1:3] == ["'Some Pack' says: " + says, "Its README says more."]
    assert box.locator(".cm-message-body, .cm-message-body *").evaluate_all(
        "pieces => pieces.filter((piece) => piece.scrollWidth > piece.clientWidth + 1).map((piece) => piece.className)") == []


@pytest.mark.parametrize("decline", [
    lambda box: box.get_by_role("button", name="Cancel").click(),
    lambda box: box.locator(".cm-ui-close").click(),
    lambda box: box.page.keyboard.press("Escape"),
], ids=["Cancel", "the x of the frame", "Escape"])
def test_nothing_is_requested_when_the_user_declines(page, decline):
    ask(page, answers())
    decline(question(page))

    page.wait_for_timeout(500)
    assert requested(page) == LOAD
    assert page.locator(MESSAGE).count() == 0
    assert page.errors == []


def test_a_pack_that_is_installed_but_did_not_load_is_only_reported(page):
    alerts = []
    page.on("dialog", lambda dialog: (alerts.append(dialog.message), dialog.dismiss()))

    ask(page, answers(), {**TARGET, "installed": "True"})

    box = page.locator(MESSAGE)
    box.get_by_role("heading", name="Nodepack not working").wait_for(timeout=5000)
    assert kind_of(box) == "warning"
    assert paragraphs(box) == ["'Some Pack' needs the nodepack 'Other Pack'. It is installed and enabled, so it may have failed to load, "
                               "or it does not fit this version of ComfyUI.", "'Some Pack' says: needed for the detector nodes",
                               "Look for IMPORT FAILED on its row in the Custom Nodes Manager."]
    assert buttons(box) == [["Close", True]]
    assert only_the_message_of_the_manager_is_on_the_page(page)
    assert alerts == []
    assert requested(page) == LOAD


def lift(name):
    """A function of comfyui-manager.js, as it is written there."""
    source = (JS / "comfyui-manager.js").read_text(encoding="utf-8")
    start = source.index(f"async function {name}(")
    return source[start:source.index("\n}\n", start) + 3]


@pytest.mark.parametrize("status", ["in_progress", "all-done"])
def test_a_queue_report_before_the_manager_menu_exists_is_ignored(browser, status):  # noqa: F811
    """A queue started from this handler reports to the menu's listener, whose buttons the menu creates."""
    page = browser.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.add_script_tag(content="""
        var update_all_button = null, update_comfyui_button = null, switch_comfyui_button = null;
        var restart_stop_button = null, batch_id = null;
    """ + lift("reset_action_buttons") + lift("onQueueStatus"))

    page.evaluate("event => onQueueStatus(event)", {"detail": {"status": status, "done_count": 0, "total_count": 1}})
    page.wait_for_timeout(100)

    assert errors == []
    page.close()
