"""The page asks to be loaded again when ComfyUI has restarted with a change that waited for it.

An install, an update or a restored snapshot is applied by a restart of ComfyUI, and the page
shows what the restart added only after it is loaded again. The page asks for that once ComfyUI
has restarted. A connection that only came back, as after the computer slept, is not a restart:
`/manager/boot_id` still answers with the value it had.

The cases run the shipped scripts in Chromium against stand-ins for ComfyUI's scripts; no ComfyUI
server is used. The stand-in for the API answers each route as the case says.

Browser cases require Playwright and its Chromium install.
"""
from dataclasses import dataclass, field

import pytest

import test_update_all_result
from test_manager_messages import (GIT_URL, MENU, PIP, PLAIN_TEXT, REFUSED, RESTORE, ROW_BUTTON, SNAPSHOT_LIST, UPDATE_ALL, URL, USAGE,
                                   drive, node_list, prepare, row_pack, usage_list)
from test_update_all_result import ANSWERS, BOOT, FIRST_START

page = test_update_all_result.page

TITLE = "document.querySelector('#cm-message-dialog h2')?.innerText.trim() == '%s'"
GIT_URL_INSTALL = f"const {{ install_via_git_url }} = await mod('common.js'); await install_via_git_url('{URL}');"
PIP_INSTALL = "const { install_pip } = await mod('common.js'); await install_pip('verify-package');"
OPEN_MENU = """
    await mod('comfyui-manager.js');
    window.extension.commands.find((command) => command.id == 'Comfy.Manager.Menu.ToggleVisibility').function();
"""
# The queue schedules what it was asked for the row, and reports the task done
QUEUE_SCHEDULES = """
    window.onRequest = (request) => request.path == '/manager/queue/start' && setTimeout(() => {
        answers['/manager/reserved'] = {reserved: {'Other-Pack': {kind: '%s', version: null}}, last_result: {}, last_applied_at: null};
        api.dispatchEvent(new CustomEvent('cm-queue-status', {detail: {status: 'done', model_result: {}, restart_required: true, nodepack_result: {[%s]: 'success'}}}));
    }, 50);
"""


@dataclass
class Flow:
    id: str
    drive: str
    shows: str
    answers: dict = field(default_factory=dict)


WAITING = [
    Flow("update-all", UPDATE_ALL, TITLE % "Update All", {route: {"json": answer} for route, answer in ANSWERS.items()}),
    Flow("git-url", GIT_URL_INSTALL, TITLE % "Install scheduled"),
    Flow("pip", PIP_INSTALL, TITLE % "Pip packages scheduled"),
    Flow("snapshot", RESTORE, "document.querySelector('#cm-reboot-button2')", {**SNAPSHOT_LIST, "/snapshot/restore": {}}),
    Flow("custom-nodes-manager",
         QUEUE_SCHEDULES % ("install", "cnm.install_context.targets[0].hash") + ROW_BUTTON % "button[mode=\"install\"]",
         "document.querySelector('.cn-manager-restart')?.checkVisibility()", node_list(row_pack())),
    Flow("node-usage-analyzer", QUEUE_SCHEDULES % ("uninstall", "requested.find((r) => r.path == '/manager/queue/uninstall').body.ui_id") + USAGE,
         "document.querySelector('.nu-manager-reserved')?.innerText.includes('Restart ComfyUI to carry them out')", usage_list()),
    Flow("menu-of-a-page-loaded-after-an-update-of-comfyui-was-scheduled", OPEN_MENU, "window.button('Cancel ComfyUI update') != undefined",
         {**MENU, "/manager/reserved": {"json": {"reserved": {"/comfyui": {"kind": "update-comfyui", "version": None}}, "last_result": {}, "last_applied_at": None}}}),
]
GIT_URL_FLOW = WAITING[1]
NOT_WAITING = [
    Flow("git-url-already", GIT_URL_INSTALL, TITLE % "Nodepack already installed", {GIT_URL: {"json": {"changed": False}}}),
    Flow("pip-failed", PIP_INSTALL, TITLE % "Pip packages not scheduled", {PIP: {"status": 400, "text": "the packages are not valid", **PLAIN_TEXT}}),
    Flow("snapshot-refused", RESTORE, TITLE % "Snapshot not restored", {**SNAPSHOT_LIST, "/snapshot/restore": REFUSED}),
]


def ids(flows):
    return [pytest.param(flow, id=flow.id) for flow in flows]


def load(page, flow, start=None):
    prepare(page, {BOOT: {"text": FIRST_START} if start is None else start, **flow.answers})
    page.evaluate("""async () => {
        window.asked = 0;
        window.app.extensionManager.dialog.confirm = async ({message}) => {
            if(!message.includes('you need to refresh the browser')) {
                return true;
            }
            window.asked++;
            return window.agrees ?? false;
        };
        await mod('common.js');
    }""")


def go(page, flow):
    drive(page, flow.drive)
    page.wait_for_function(flow.shows, timeout=5000)


def run(page, flow):
    load(page, flow)
    go(page, flow)


def reconnect(page, restarted):
    page.evaluate("""([route, restarted]) => {
        if(restarted) {
            window.answers[route] = (BigInt('0x' + window.answers[route]) + 1n).toString(16).padStart(32, '0');
        }
        window.api.dispatchEvent(new CustomEvent('reconnected'));
    }""", [BOOT, restarted])


def asked(page):
    page.wait_for_timeout(300)
    assert [error for error in page.evaluate("errors") if "ResizeObserver loop" not in error] == []
    return page.evaluate("asked")


@pytest.mark.parametrize("flow", ids(WAITING))
def test_after_a_restart_the_page_asks_once_to_be_loaded_again(page, flow):
    run(page, flow)

    reconnect(page, restarted=True)
    assert asked(page) == 1
    reconnect(page, restarted=True)
    assert asked(page) == 1


@pytest.mark.parametrize("flow", ids(WAITING))
def test_a_connection_that_only_came_back_asks_nothing_and_the_restart_after_it_is_asked_about(page, flow):
    run(page, flow)

    reconnect(page, restarted=False)
    reconnect(page, restarted=False)
    assert asked(page) == 0
    assert page.evaluate(flow.shows)
    reconnect(page, restarted=True)
    assert asked(page) == 1


@pytest.mark.parametrize("flow", ids(NOT_WAITING))
def test_a_restart_that_nothing_waits_for_asks_nothing(page, flow):
    run(page, flow)

    reconnect(page, restarted=True)
    assert asked(page) == 0


def test_the_page_is_loaded_again_when_the_user_agrees(page):
    run(page, GIT_URL_FLOW)
    page.evaluate("window.agrees = true")

    with page.expect_navigation():
        reconnect(page, restarted=True)
    assert page.evaluate("window.asked === undefined")


def test_the_page_stays_when_the_user_declines(page):
    run(page, GIT_URL_FLOW)

    reconnect(page, restarted=True)
    assert asked(page) == 1
    assert page.evaluate(GIT_URL_FLOW.shows)


def test_a_result_that_was_closed_is_asked_about_after_the_restart(page):
    run(page, GIT_URL_FLOW)
    page.locator("#cm-message-dialog .cm-message-footer").get_by_role("button", name="Close", exact=True).click()

    reconnect(page, restarted=True)
    assert asked(page) == 1


def test_after_a_restart_a_connection_that_only_came_back_is_not_another_restart(page):
    run(page, GIT_URL_FLOW)
    reconnect(page, restarted=True)
    assert asked(page) == 1

    drive(page, GIT_URL_FLOW.drive)
    reconnect(page, restarted=False)
    assert asked(page) == 1
    reconnect(page, restarted=True)
    assert asked(page) == 2


NO_ANSWER = "(route) => window.failing.push(route)"
PAGE_OF_A_PROXY = "(route) => { window.statuses[route] = %d; window.kept = window.answers[route]; window.answers[route] = '<h1>%s</h1>'; }"
ANSWERS_AGAIN = "(route) => { window.failing = []; window.statuses[route] = 200; window.answers[route] = window.kept ?? window.answers[route]; }"
UNREADABLE = [pytest.param(NO_ANSWER, id="no answer"), pytest.param(PAGE_OF_A_PROXY % (502, "502 Bad Gateway"), id="the error page of a proxy"),
              pytest.param(PAGE_OF_A_PROXY % (200, "Sign in"), id="the sign-in page of a proxy")]


@pytest.mark.parametrize("unreadable", UNREADABLE)
def test_a_start_that_cannot_be_read_is_read_again_at_the_next_connection(page, unreadable):
    run(page, GIT_URL_FLOW)

    page.evaluate(unreadable, BOOT)
    reconnect(page, restarted=False)
    page.evaluate(ANSWERS_AGAIN, BOOT)
    reconnect(page, restarted=False)
    assert asked(page) == 0

    page.evaluate(unreadable, BOOT)
    reconnect(page, restarted=False)
    page.evaluate(ANSWERS_AGAIN, BOOT)
    reconnect(page, restarted=True)
    assert asked(page) == 1


def test_a_start_that_could_not_be_read_when_the_page_was_loaded_is_read_when_a_change_waits(page):
    load(page, GIT_URL_FLOW, start={"fails": True})
    page.evaluate("([route, start]) => { window.failing = []; window.answers[route] = start; }", [BOOT, FIRST_START])
    go(page, GIT_URL_FLOW)

    reconnect(page, restarted=True)
    assert asked(page) == 1


def test_a_start_that_is_first_read_as_the_connection_comes_back_is_not_taken_for_a_restart(page):
    load(page, GIT_URL_FLOW, start={"fails": True})
    go(page, GIT_URL_FLOW)
    page.evaluate("([route, start]) => { window.failing = []; window.answers[route] = start; }", [BOOT, FIRST_START])

    reconnect(page, restarted=False)
    assert asked(page) == 0
    reconnect(page, restarted=True)
    assert asked(page) == 1


def test_the_restart_after_an_update_from_a_manager_without_the_route_is_asked_about(page):
    load(page, GIT_URL_FLOW, start={"status": 404, "text": "404: Not Found"})
    go(page, GIT_URL_FLOW)

    reconnect(page, restarted=False)
    assert asked(page) == 0
    page.evaluate("([route, start]) => { window.statuses[route] = 200; window.answers[route] = start; }", [BOOT, FIRST_START])
    reconnect(page, restarted=False)
    assert asked(page) == 1


def test_a_restore_whose_list_cannot_be_read_again_is_asked_about(page):
    load(page, WAITING[3])
    page.evaluate("() => { window.onRequest = (request) => request.path == '/snapshot/restore' && window.failing.push('/snapshot/getlist'); }")
    drive(page, WAITING[3].drive)
    page.wait_for_function("requested.some((request) => request.path == '/snapshot/restore')")
    page.wait_for_timeout(300)

    page.evaluate("errors.length = 0")
    reconnect(page, restarted=True)
    assert asked(page) == 1


HOLD_THE_NEXT_READ = """async (route) => {
    const { api } = await import('/scripts/api.js');
    const answer = api.fetchApi.bind(api);
    api.fetchApi = (path, options) => {
        const answered = answer(path, options);
        if(path != route || window.release) {
            return answered;
        }
        return new Promise((resolve) => window.release = () => resolve(answered));
    };
}"""


def test_a_connection_that_comes_back_before_the_start_was_first_read_waits_for_it(page):
    page.evaluate(HOLD_THE_NEXT_READ, BOOT)
    run(page, GIT_URL_FLOW)

    reconnect(page, restarted=True)
    assert asked(page) == 0
    page.evaluate("window.release()")
    assert asked(page) == 1


@pytest.mark.parametrize("earlier", [0, 1], ids=["nothing waited before", "an earlier change waited"])
def test_a_change_made_while_the_start_is_read_after_a_restart_waits_for_the_next_restart(page, earlier):
    load(page, GIT_URL_FLOW)
    if earlier:
        go(page, GIT_URL_FLOW)
        page.locator("#cm-message-dialog .cm-message-footer").get_by_role("button", name="Close", exact=True).click()

    page.evaluate(HOLD_THE_NEXT_READ, BOOT)
    reconnect(page, restarted=True)
    go(page, GIT_URL_FLOW)
    page.evaluate("window.release()")
    assert asked(page) == earlier
    reconnect(page, restarted=True)
    assert asked(page) == earlier + 1
