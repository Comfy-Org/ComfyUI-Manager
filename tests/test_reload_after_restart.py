"""The page asks to be loaded again when ComfyUI has restarted with a change that waited for it.

An install, an update or a restored snapshot is applied by a restart of ComfyUI, and the page
shows what the restart added only after it is loaded again. The page asks for that once ComfyUI
has restarted. A connection that only came back, as after the computer slept, is not a restart:
`/v2/manager/boot_id` still answers with the value it had.

The cases run the shipped scripts of the legacy UI in Chromium against stand-ins for ComfyUI's
scripts; no ComfyUI server is used. The stand-in for the API answers each route as the case says.

Browser cases require Playwright and its Chromium install.
"""
from collections.abc import Callable
from dataclasses import dataclass

import pytest

import test_update_all_result
from test_manager_messages import (GIT_URL, PIP, SNAPSHOT, URL, answer, disable_broken_pack, in_snapshot_manager, install_by_git_url, install_pip,
                                   last_batch, open_snapshot_manager, report_queue, reserved, toggle_menu, update_all)
from test_update_all_result import BOOT, RESERVED, open_menu

page = test_update_all_result.page

TITLE = "document.querySelector('#cm-message-dialog h2')?.innerText.trim() == '%s'"


@dataclass
class Flow:
    id: str
    drive: Callable
    shows: str


def disable_in_the_custom_nodes_manager(page):
    disable_broken_pack(page)
    batch = last_batch(page)
    answer(page, RESERVED, reserved({"comfyui-broken": {"kind": "disable", "version": None}}))
    report_queue(page, {"status": "batch-done", "batch_id": batch["batch_id"], "remaining_batch_count": 0, "restart_required": True,
                        "nodepack_result": {batch["disable"][0]["ui_id"]: "success"}, "model_result": {}})


def open_the_menu_after_an_update_of_comfyui_was_scheduled(page):
    answer(page, RESERVED, reserved({"/comfyui": {"kind": "update-comfyui", "version": None}}))
    toggle_menu(page)
    toggle_menu(page)


def after_answer(drive, path, body, status=200, content_type=None):
    def flow(page):
        answer(page, path, body, status, content_type)
        drive(page)
    return flow


def git_url(page):
    install_by_git_url(page, URL)


def pip(page):
    install_pip(page, "verify-package")


WAITING = [
    Flow("update-all", update_all, TITLE % "Update All"),
    Flow("git-url", git_url, TITLE % "Install scheduled"),
    Flow("pip", pip, TITLE % "Pip packages scheduled"),
    Flow("snapshot", in_snapshot_manager("Restore"), "document.querySelector('#cm-reboot-button2')"),
    Flow("custom-nodes-manager", disable_in_the_custom_nodes_manager, "document.querySelector('.cn-manager-restart')?.checkVisibility()"),
    Flow("menu-of-a-page-loaded-after-an-update-of-comfyui-was-scheduled", open_the_menu_after_an_update_of_comfyui_was_scheduled,
         "[...document.querySelectorAll('button')].some((button) => button.innerText.trim() == 'Cancel ComfyUI update')"),
]
GIT_URL_FLOW = WAITING[1]
NOT_WAITING = [
    Flow("git-url-already", after_answer(git_url, GIT_URL, {"changed": False}), TITLE % "Nodepack already installed"),
    Flow("pip-failed", after_answer(pip, PIP, "the packages are not valid", 400, "text/plain"), TITLE % "Pip packages not scheduled"),
    Flow("snapshot-refused", after_answer(in_snapshot_manager("Restore"), "/v2/snapshot/restore", "Invalid target", 400, "text/plain"),
         TITLE % "Snapshot not restored"),
]


def ids(flows):
    return [pytest.param(flow, id=flow.id) for flow in flows]


def load(page):
    open_menu(page)
    page.evaluate("""() => {
        window.asked = 0;
        window.app = {extensionManager: {dialog: {confirm: async ({message}) => {
            if(!message.includes('you need to refresh the browser')) {
                return true;
            }
            window.asked++;
            return window.agrees ?? false;
        }}}};
    }""")


def go(page, flow):
    flow.drive(page)
    page.wait_for_function(flow.shows, timeout=5000)


def run(page, flow):
    load(page)
    go(page, flow)


def reconnect(page, restarted):
    page.evaluate("""async ([route, restarted]) => {
        if(restarted) {
            window.answers[route] = (BigInt('0x' + window.answers[route]) + 1n).toString(16).padStart(32, '0');
        }
        (await import('/scripts/api.js')).api.dispatchEvent(new CustomEvent('reconnected'));
    }""", [BOOT, restarted])


def asked(page):
    page.wait_for_timeout(300)
    assert [error for error in page.evaluate("errors") if "ResizeObserver loop" not in error] == []
    return page.evaluate("asked")


def close_the_result(page):
    page.locator("#cm-message-dialog .cm-message-footer").get_by_role("button", name="Close", exact=True).click()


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
    close_the_result(page)

    reconnect(page, restarted=True)
    assert asked(page) == 1


def test_after_a_restart_a_connection_that_only_came_back_is_not_another_restart(page):
    run(page, GIT_URL_FLOW)
    reconnect(page, restarted=True)
    assert asked(page) == 1

    close_the_result(page)
    go(page, GIT_URL_FLOW)
    reconnect(page, restarted=False)
    assert asked(page) == 1
    reconnect(page, restarted=True)
    assert asked(page) == 2


NO_ANSWER = "(route) => (window.unreachable ??= []).push(route)"
PAGE_OF_A_PROXY = "(route) => { (window.statuses ??= {})[route] = %d; window.kept = window.answers[route]; window.answers[route] = '<h1>%s</h1>'; }"
ANSWERS_AGAIN = "(route) => { window.unreachable = []; (window.statuses ??= {})[route] = 200; window.answers[route] = window.kept ?? window.answers[route]; }"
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
    page.evaluate(NO_ANSWER, BOOT)
    load(page)
    page.evaluate("window.unreachable = []")
    go(page, GIT_URL_FLOW)

    reconnect(page, restarted=True)
    assert asked(page) == 1


def test_a_start_that_is_first_read_as_the_connection_comes_back_is_not_taken_for_a_restart(page):
    page.evaluate(NO_ANSWER, BOOT)
    load(page)
    go(page, GIT_URL_FLOW)
    page.evaluate("window.unreachable = []")

    reconnect(page, restarted=False)
    assert asked(page) == 0
    reconnect(page, restarted=True)
    assert asked(page) == 1


def test_the_restart_after_an_update_from_a_manager_without_the_route_is_asked_about(page):
    page.evaluate("(route) => { window.statuses = {[route]: 404}; }", BOOT)
    load(page)
    go(page, GIT_URL_FLOW)

    reconnect(page, restarted=False)
    assert asked(page) == 0
    page.evaluate("(route) => { window.statuses[route] = 200; }", BOOT)
    reconnect(page, restarted=False)
    assert asked(page) == 1


def test_a_restore_whose_list_cannot_be_read_again_is_asked_about(page):
    load(page)
    answer(page, "/v2/snapshot/getlist", {"items": [SNAPSHOT]})
    open_snapshot_manager(page)
    restore = page.get_by_role("button", name="Restore", exact=True)
    restore.wait_for()
    page.evaluate("(window.unreachable ??= []).push('/v2/snapshot/getlist')")
    restore.click()
    page.wait_for_function("requested.some((request) => request.path.startsWith('/v2/snapshot/restore'))")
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
    load(page)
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
