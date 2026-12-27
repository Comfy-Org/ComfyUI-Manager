# ruff: noqa: F811 -- the page fixture is imported by name and taken as an argument
import re
from collections.abc import Callable
from dataclasses import dataclass, field

import pytest

from test_update_all_result import BOOT, CANCEL, ERROR_COLOR, EXTENSION, JS, NEXT_START, REBOOT, RESERVED, ROWS, TOKENS, UPDATED, finish, open_menu, page  # noqa: F401 -- fixture

playwright = pytest.importorskip("playwright.sync_api")

MESSAGE = "#cm-message-dialog"
NO_CONNECTION = "No connection to ComfyUI"
GIT_URL = "/v2/customnode/install/git_url"
PIP = "/v2/customnode/install/pip"
BATCH = "/v2/manager/queue/batch"
URL = "https://example.test/someone/pack"
PLAIN_TEXT = {"contentType": "text/plain"}
PACKS = {
    "comfyui-broken": {"id": "comfyui-broken", "title": "Broken Pack", "state": "enabled", "import-fail": True,
                       "author": "someone", "description": "", "files": ["https://example.test/broken"],
                       "version": "1.0.0", "cnr_latest": "1.0.0"},
    "comfyui-loose": {"id": "comfyui-loose", "title": "Loose Pack", "state": "enabled", "invalid-installation": True,
                      "author": "someone", "description": "", "files": ["https://example.test/loose"],
                      "version": "1.0.0", "cnr_latest": "1.0.0"},
}


def message(page, title):
    try:
        page.wait_for_function("(title) => document.querySelector('#cm-message-dialog h2')?.innerText.trim() == title", arg=title, timeout=5000)
    except playwright.TimeoutError:
        shown = page.evaluate("() => [...document.querySelectorAll('#cm-message-dialog, .comfy-modal')].filter((box) => box.checkVisibility()).map((box) => box.innerText)")
        raise AssertionError(f"{title!r} is not shown; shown: {shown!r}") from None
    assert page.evaluate("errors") == []
    assert page.locator(".comfy-modal").filter(visible=True).count() == 0
    return page.locator(MESSAGE)


def kind_of(box):
    return box.evaluate("box => [...box.classList].find((name) => /^cm-message-(error|warning|done|info|progress)$/.test(name)).slice('cm-message-'.length)")


def items_of(box):
    return box.locator(".cm-message-list li").evaluate_all("items => items.map((item) => item.innerText.split('\\n'))")


def requested(page, path):
    return page.evaluate("requested.filter((request) => request.path == '%s').map((request) => request.body)" % path)


def answer(page, path, body, status=200, content_type=None):
    page.evaluate("""([path, body, status, type]) => {
        window.answers[path] = body;
        (window.statuses ??= {})[path] = status;
        if(type) (window.contentTypes ??= {})[path] = type;
    }""", [path, body, status, content_type])


def install_by_git_url(page, url):
    page.once("dialog", lambda dialog: dialog.accept(url))
    page.get_by_role("button", name="Install via Git URL", exact=True).click()


def install_pip(page, packages):
    page.once("dialog", lambda dialog: dialog.accept(packages))
    page.get_by_role("button", name="Install PIP packages", exact=True).click()


def restart_and_confirm(page, box):
    box.get_by_role("button", name="Restart", exact=True).click()
    page.get_by_text("Are you sure you'd like to reboot the server?").wait_for()
    page.get_by_role("button", name="Confirm").click()
    page.wait_for_function("requested.some((request) => request.method == 'POST' && request.path == '%s')" % REBOOT)


def open_custom_nodes_manager(page, packs=PACKS):
    answer(page, "/v2/customnode/getlist", {"channel": "default", "node_packs": packs})
    answer(page, "/v2/customnode/getmappings", {})
    page.get_by_role("button", name="Custom Nodes Manager", exact=True).click()
    page.locator(".cn-manager-grid .tg-body .tg-row").first.wait_for()


@pytest.mark.parametrize("install, title, body", [
    (lambda page: install_by_git_url(page, URL), "Install scheduled", (GIT_URL, {"url": URL})),
    (lambda page: install_pip(page, "verify-package"), "Pip packages scheduled", (PIP, {"packages": "verify-package"})),
], ids=["git-url", "pip"])
def test_an_install_that_needs_a_restart_asks_for_it_beside_its_buttons(page, install, title, body):
    open_menu(page)
    install(page)

    box = message(page, title)
    assert requested(page, body[0]) == [body[1]]
    assert kind_of(box) == "done"
    assert box.locator(".cm-message-restart").inner_text().startswith("Restart ComfyUI to ")
    assert box.locator(".cm-message-body button:has-text('Restart')").count() == 0
    assert box.locator(".cm-message-footer button").evaluate_all("""buttons => buttons.map((button) => {
        const lines = new Set();
        const words = document.createTreeWalker(button, NodeFilter.SHOW_TEXT);
        while(words.nextNode()) {
            const range = document.createRange();
            range.selectNodeContents(words.currentNode);
            [...range.getClientRects()].forEach((rect) => lines.add(Math.round(rect.top)));
        }
        return [button.innerText.trim(), lines.size, button.classList.contains('cm-message-primary')];
    })""") == [["Close", 1, False], ["Restart", 1, True]]
    restart_and_confirm(page, box)


def test_restart_of_an_install_on_comfy_desktop_closes_the_message_and_the_menu(page):
    open_menu(page, electron=True)
    install_by_git_url(page, URL)

    box = message(page, "Install scheduled")
    box.get_by_role("button", name=re.compile("^restart$", re.IGNORECASE)).click()
    page.wait_for_function("window.restarts == 1")
    assert page.evaluate("errors") == []
    assert page.locator(MESSAGE).count() == 0
    page.locator("#cm-manager-dialog").wait_for(state="hidden")


@pytest.mark.parametrize("install, typed, title", [
    (install_by_git_url, "https://example.test/someone/<b>pack</b>\"'", "Install scheduled"),
    (install_pip, "<b>pack</b> & \"x\" 'y'", "Invalid package list"),
], ids=["git-url", "pip"])
def test_what_was_typed_shows_apart_as_typed(page, install, typed, title):
    open_menu(page)
    install(page, typed)

    box = message(page, title)
    assert box.locator(".cm-message-detail pre").text_content() == typed
    assert box.locator("b").count() == 0


def test_an_invalid_pip_list_is_a_failure_and_sends_nothing(page):
    open_menu(page)
    install_pip(page, "a & b")

    box = message(page, "Invalid package list")
    page.wait_for_timeout(300)
    assert requested(page, PIP) == []
    assert kind_of(box) == "error"


def test_the_reason_the_server_gives_shows_with_what_it_is_about_and_is_text(page):
    open_menu(page)
    answer(page, PIP, 'no <b>such</b> & "package"', 400, "text/plain")
    install_pip(page, "verify-package")

    box = message(page, "Pip packages not scheduled")
    assert kind_of(box) == "error"
    assert items_of(box) == [["verify-package", 'no <b>such</b> & "package"']]
    assert box.locator("b").count() == 0


def test_an_answer_whose_text_cannot_be_read_gives_its_status_line(page):
    open_menu(page)
    page.evaluate("""async () => {
        const { api } = await import('/scripts/api.js');
        const fetchApi = api.fetchApi.bind(api);
        api.fetchApi = async (path, options) => ({ ...await fetchApi(path, options), text: async () => { throw new TypeError('network error'); } });
    }""")
    answer(page, PIP, "", 500, "text/plain")
    install_pip(page, "verify-package")

    box = message(page, "Pip packages not scheduled")
    assert items_of(box) == [["verify-package", "HTTP 500"]]


@pytest.mark.parametrize("install, route, feature, flag", [
    (lambda page: install_by_git_url(page, URL), GIT_URL, "Install via Git URL", "allow_git_url_install"),
    (lambda page: install_pip(page, "verify-package"), PIP, "Install PIP packages", "allow_pip_install"),
], ids=["git-url", "pip"])
def test_an_install_turned_off_by_its_own_setting_names_that_setting(page, install, route, feature, flag):
    open_menu(page)
    answer(page, route, {"reason": flag}, 403)
    install(page)

    box = message(page, f"{feature} is turned off")
    assert kind_of(box) == "warning"
    assert f"{flag} = true" in [name for name, *_ in items_of(box)]


NOT_ALLOWED_HERE = "The security level of the Manager does not allow this action."
BY_LEVEL = {"reason": "security_level"}
IN_USE = {"text": "the folder is in use"}
TWO_PACKS = {"comfyui-broken": PACKS["comfyui-broken"],
             "comfyui-other": {**PACKS["comfyui-broken"], "id": "comfyui-other", "title": "Other Pack"}}


@pytest.mark.parametrize("reasons, kind, says, items", [
    ({"comfyui-broken": BY_LEVEL, "comfyui-other": BY_LEVEL}, "warning", "The queue refused them.",
     [["Broken Pack", NOT_ALLOWED_HERE], ["Other Pack", NOT_ALLOWED_HERE]]),
    ({"comfyui-broken": BY_LEVEL, "comfyui-other": IN_USE}, "error", "The queue refused them.",
     [["Broken Pack", NOT_ALLOWED_HERE], ["Other Pack", "the folder is in use"]]),
    ({"comfyui-broken": IN_USE}, "warning", "The queue refused it.", [["Broken Pack", "the folder is in use"]]),
    ({"comfyui-broken": {"reason": "allow_git_url_install"}}, "warning", "The queue refused it.",
     [["Broken Pack", "Install via Git URL is turned off."]]),
], ids=["all-by-the-level", "by-the-level-and-failed", "failed-one-of-two", "by-the-git-url-setting"])
def test_the_rows_the_queue_refused_show_the_reason_the_server_gives(page, reasons, kind, says, items):
    open_menu(page)
    failed = list(reasons)
    answer(page, BATCH, {"failed": failed, "reasons": reasons})
    open_custom_nodes_manager(page, TWO_PACKS)
    page.locator(".cn-manager-grid .tg-select-icon-all").click()
    page.locator(".cn-manager-selection button[mode='disable']").click()

    box = message(page, "Nodepacks not disabled" if len(failed) > 1 else "Nodepack not disabled")
    assert kind_of(box) == kind
    assert box.locator(".cm-message-body > p").inner_text() == says
    assert items_of(box) == items


def test_a_batch_the_server_does_not_take_shows_the_reason_it_gives(page):
    open_menu(page)
    answer(page, BATCH, "the queue is <b>locked</b>", 500, "text/plain")
    open_custom_nodes_manager(page)
    page.locator(".cn-manager-grid button[mode='disable']").first.click()

    box = message(page, "Request to the queue failed")
    assert kind_of(box) == "error"
    assert box.locator(".cm-message-detail pre").text_content() == "the queue is <b>locked</b>"


def test_fetch_data_gives_the_status_line_as_its_error_for_an_answer_whose_text_cannot_be_read(page):
    open_menu(page)
    answer(page, BATCH, "", 500, "text/plain")
    result = page.evaluate("""async (module) => {
        const { api } = await import('/scripts/api.js');
        const fetchApi = api.fetchApi.bind(api);
        api.fetchApi = async (path, options) => ({ ...await fetchApi(path, options), text: async () => { throw new TypeError('network error'); } });
        const { status, error } = await (await import(module)).fetchData('%s', { method: 'POST', body: '{}' });
        return [status, error.message];
    }""" % BATCH, EXTENSION + "common.js")

    assert result == [500, "HTTP 500"]


def test_a_failed_install_by_git_url_shows_the_status_of_an_answer_without_a_reason_and_nothing_else(page):
    open_menu(page)
    answer(page, GIT_URL, "<html>Bad Gateway</html>", 502, "text/html")
    install_by_git_url(page, URL)

    box = message(page, "Nodepack not installed")
    assert box.locator(".cm-message-body > p:not(.cm-message-hint)").all_inner_texts() == []
    assert items_of(box) == [[URL, "HTTP 502"]]
    assert box.locator(".cm-message-hint").count() == 0


def test_the_messages_of_an_install_by_git_url_name_the_address_without_its_user_and_password(page):
    refused = "An address with a user or a password is not installed from the page: let a credential helper of git give the login for its host, or install it with cm-cli."
    open_menu(page)
    answer(page, GIT_URL, refused, 400, "text/plain")
    page.evaluate("""() => {
        window.shownTexts = [];
        new MutationObserver(() => {
            const box = document.querySelector('#cm-message-dialog');
            if(box) shownTexts.push(box.innerText);
        }).observe(document.body, {childList: true, subtree: true, characterData: true});
    }""")
    install_by_git_url(page, "https://someone:pass-1@example.test/someone/pack")

    box = message(page, "Nodepack not installed")
    assert items_of(box) == [[URL, refused]]
    assert requested(page, GIT_URL) == [{"url": "https://someone:pass-1@example.test/someone/pack"}]
    assert [text for text in page.evaluate("shownTexts") if "pass-1" in text or "someone:" in text] == []
    assert any("Checking the address before the install is scheduled." in text and URL in text for text in page.evaluate("shownTexts"))


@pytest.mark.parametrize("result", ["HTTP Error 404: Not Found", "The terminal log has the reason."], ids=["its-error", "an-error-that-says-nothing"])
def test_a_failed_download_shows_the_result_of_the_server_as_its_reason_and_nothing_else(page, result):
    open_menu(page)
    install_model_and_report(result)(page)

    box = message(page, "Model not installed")
    assert box.locator(".cm-message-body > p").all_inner_texts() == []
    assert items_of(box) == [["Model X", result]]


def test_a_title_and_a_traceback_with_markup_show_as_text(page):
    title, traceback = '<b>Pack</b> & "q"', 'Traceback (most recent call last):\nImportError: <b>x</b> & "q"'
    open_menu(page)
    answer(page, "/v2/customnode/import_fail_info", {"msg": traceback})
    open_custom_nodes_manager(page, {"comfyui-broken": {**PACKS["comfyui-broken"], "title": title.replace("<", "&lt;").replace(">", "&gt;")}})
    page.locator(".cn-btn-import-failed").click()

    box = message(page, "Import failed")
    assert box.locator(".cm-message-body > p").inner_text() == f"'{title}' failed to load when ComfyUI started."
    assert box.locator(".cm-message-detail pre").text_content() == traceback
    assert box.locator(".cm-message-last-line").inner_text() == 'ImportError: <b>x</b> & "q"'
    assert box.locator("b").count() == 0


@pytest.mark.parametrize("button, title", [
    (".cn-btn-import-failed", "Import failed"),
    (".cn-btn-invalid-installation", "Invalid installation"),
], ids=["import-failed", "invalid-installation"])
def test_what_a_row_says_of_its_nodepack_is_not_in_the_color_of_an_error(page, button, title):
    page.add_style_tag(content=":root { --destructive: %s; --warning: %s; }" % (ERROR_COLOR, ERROR_COLOR))
    open_menu(page)
    answer(page, "/v2/customnode/import_fail_info", {"msg": "Traceback (most recent call last):\nImportError: no module named gguf"})
    open_custom_nodes_manager(page)
    page.locator(button).click()

    box = message(page, title)
    colors = box.evaluate("""box => [box, ...box.querySelectorAll('*')].filter((element) => element.checkVisibility()
        && [...element.childNodes].some((node) => node.nodeType == 3 && node.textContent.trim()))
        .map((element) => getComputedStyle(element).color)""")
    assert ERROR_COLOR not in colors, colors


def test_the_ids_the_registry_does_not_have_are_rows_as_the_workflow_has_them(page):
    page.add_style_tag(content=TOKENS)
    ids = ["pack-one", '<b>pack</b> & "two"', 3]
    open_menu(page)
    page.evaluate("""async (ids) => {
        const { app } = await import('/scripts/app.js');
        app.graph._nodes = ids.map((cnr_id, i) => ({type: 'Missing' + i, properties: {cnr_id}}));
    }""", ids)
    answer(page, "/v2/customnode/getlist", {"channel": "default", "node_packs": PACKS})
    answer(page, "/v2/customnode/getmappings", {})
    page.get_by_role("button", name="Install Missing Custom Nodes", exact=True).click()

    box = message(page, "Nodepacks not found")
    assert kind_of(box) == "warning"
    assert items_of(box) == [[str(cnr_id)] for cnr_id in ids]
    assert box.locator("li").evaluate_all(ROWS) == [["rgb(70, 80, 90)", True, True]] * 3
    assert box.locator("b").count() == 0


def test_a_long_text_without_a_place_to_break_stays_inside_the_message(page):
    long_url = "https://example.test/someone/" + "a" * 300
    open_menu(page)
    answer(page, GIT_URL, "", 400)
    install_by_git_url(page, long_url)

    box = message(page, "Nodepack not installed")
    text = box.locator(".cm-message-list li span", has_text=long_url)
    assert text.evaluate("""text => [text.scrollWidth <= text.clientWidth,
        text.getBoundingClientRect().right <= text.closest('.cm-ui-dialog').getBoundingClientRect().right]""") == [True, True]


def test_a_new_message_takes_the_place_of_the_one_shown(page):
    open_menu(page)
    page.get_by_role("button", name="Update All", exact=True).click()
    answer(page, GIT_URL, "", 400)
    install_by_git_url(page, URL)
    message(page, "Nodepack not installed")

    finish(page, {"comfyui-techstoolz": UPDATED})
    message(page, "Update All")
    assert page.locator(MESSAGE).count() == 1


def test_close_and_the_x_of_the_frame_take_the_message_away(page):
    open_menu(page)
    answer(page, GIT_URL, "", 400)
    install_by_git_url(page, URL)
    message(page, "Nodepack not installed").get_by_role("button", name="Close", exact=True).last.click()
    assert page.locator(MESSAGE).count() == 0

    install_by_git_url(page, URL)
    message(page, "Nodepack not installed").locator(".cm-ui-close").click()
    assert page.locator(MESSAGE).count() == 0


NOT_REACHED = "TypeError: Failed to fetch"
ERROR_OF_THE_SERVER = "500 Internal Server Error\n\nServer got itself in trouble"
LIST_NOT_READ = [pytest.param(NOT_REACHED, id="the server is not reached"), pytest.param(ERROR_OF_THE_SERVER, id="the server answers with an error")]


def snapshot_list_cannot_be_read(page, reason):
    if reason == NOT_REACHED:
        page.evaluate("(path) => (window.unreachable ??= []).push(path)", "/v2/snapshot/getlist")
    else:
        answer(page, "/v2/snapshot/getlist", reason, 500, "text/plain")


@pytest.mark.parametrize("reason", LIST_NOT_READ)
def test_a_snapshot_list_that_cannot_be_read_leaves_no_empty_snapshot_manager_open(page, reason):
    open_menu(page)
    snapshot_list_cannot_be_read(page, reason)
    open_snapshot_manager(page)

    box = message(page, "Snapshot list not loaded")
    assert kind_of(box) == "error"
    assert box.locator(".cm-message-detail pre").inner_text() == reason
    assert not page.locator("#snapshot-manager-dialog").is_visible()


@dataclass
class Message:
    id: str
    call: tuple
    trigger: str
    drive: Callable[[playwright.Page], None] | None
    kind: str
    title: str
    says: tuple = ()
    unsaid: tuple = ()
    restart: bool = False
    confirm: str = ""
    answers: dict = field(default_factory=dict)


SNAPSHOT = "2026-12-10_00-00-00_snapshot"
LIST_CLOSED = "The list of snapshots could not be read again, so the Snapshot Manager was closed."
NEW_PACK = {"id": "comfyui-new", "title": "New Pack", "state": "not-installed", "author": "someone", "description": "",
            "files": ["https://example.test/new"], "version": "1.0.0", "cnr_latest": "1.0.0"}
CHANNEL_PACK = {"id": "comfyui-channel", "title": "Channel Pack", "state": "not-installed", "author": "someone", "description": "",
                "files": ["https://example.test/channel"], "version": "unknown"}
OFF_PACK = {"comfyui-off": {"title": "Off Pack", "state": "disabled", "files": ["https://example.test/off"]}}
MODEL = {"id": "model-x", "name": "Model X", "type": "checkpoint", "base": "SD1.5", "save_path": "default",
         "description": "", "reference": "https://example.test/model-x", "filename": "model-x.safetensors",
         "url": "https://example.test/model-x.safetensors", "size": "1MB", "installed": "False"}
FAILED = {"json": {"failed": ["comfyui-broken"], "reasons": {"comfyui-broken": BY_LEVEL}}}
CLONE_FAILED = "fatal: could not read Username for 'https://example.test': No such device or address"
CHECK_THE_ADDRESS = "If git asks for a login, check the address: the repository does not exist or is private."
ALREADY_THERE = "Already exists: '/ComfyUI/custom_nodes/pack'"
DOWNLOAD_FAILED = "HTTP Error 404: Not Found"


def report_queue(page, detail):
    page.evaluate("""async (detail) => {
        const { api } = await import('/scripts/api.js');
        api.dispatchEvent(new CustomEvent('cm-queue-status', {detail}));
    }""", detail)


def last_batch(page):
    page.wait_for_function("requested.some((request) => request.path == '%s')" % BATCH)
    return page.evaluate("requested.filter((request) => request.path == '%s').at(-1).body" % BATCH)


def ask(page, installed="Disabled"):
    """An extension asks for a nodepack, which the server found in this state."""
    page.evaluate("""async ([module, installed]) => {
        await import(module);
        const { api } = await import('/scripts/api.js');
        api.dispatchEvent(new CustomEvent('cm-api-try-install-customnode', {detail: {
            sender: 'Some Extension', msg: 'it needs Off Pack',
            target: {title: 'Off Pack', installed, files: ['https://example.test/off']}}}));
    }""", [EXTENSION + "cm-api.js", installed])


def ask_to_enable(page):
    ask(page)
    page.locator(MESSAGE).get_by_role("button", name="Enable and restart").click()


def ask_for(packs, remaining=None):
    def drive(page):
        answer(page, "/v2/customnode/getlist", {"channel": "default", "node_packs": packs})
        answer(page, "/v2/manager/queue/status", {"is_processing": False})
        ask_to_enable(page)
        if remaining is not None:
            batch = last_batch(page)
            report_queue(page, {"status": "batch-done", "batch_id": batch["batch_id"], "remaining_batch_count": remaining,
                                "nodepack_result": {batch["install"][0]["ui_id"]: "success"}, "model_result": {}})
    return drive


def back_after_the_restart(page):
    ask_for(OFF_PACK, remaining=1)(page)
    page.wait_for_function("shown.some((seen) => seen.title == 'Restarting ComfyUI')")
    answer(page, BOOT, NEXT_START)
    page.evaluate("async () => (await import('/scripts/api.js')).api.dispatchEvent(new CustomEvent('reconnected'))")


def custom_nodes_manager_with(page, *packs):
    answer(page, "/v2/customnode/getlist", {"channel": "default", "node_packs": {**PACKS, **{p["id"]: p for p in packs}}})
    answer(page, "/v2/customnode/getmappings", {})
    page.get_by_role("button", name="Custom Nodes Manager", exact=True).click()
    page.locator(".cn-manager-grid .tg-body .tg-row").first.wait_for()


def click_in_custom_nodes_manager(selector, *packs):
    def drive(page):
        custom_nodes_manager_with(page, *packs)
        page.locator(selector).first.click()
    return drive


disable_broken_pack = click_in_custom_nodes_manager(".cn-manager-grid button[mode='disable']")


def disable_broken_pack_and_report(result):
    def drive(page):
        disable_broken_pack(page)
        batch = last_batch(page)
        report_queue(page, {"status": "batch-done", "batch_id": batch["batch_id"], "remaining_batch_count": 0,
                            "nodepack_result": {batch["disable"][0]["ui_id"]: result}, "model_result": {}})
    return drive


def disable_broken_pack_that_finds_it_disabled_and_cancels(kind):
    def drive(page):
        disable_broken_pack(page)
        batch = last_batch(page)
        ui_id = batch["disable"][0]["ui_id"]
        report_queue(page, {"status": "batch-done", "batch_id": batch["batch_id"], "remaining_batch_count": 0,
                            "nodepack_result": {ui_id: "skip"}, "model_result": {}, "canceled": {ui_id: kind}})
    return drive


def install_model(page):
    answer(page, "/v2/externalmodel/getlist", {"models": [dict(MODEL)]})
    page.get_by_role("button", name="Model Manager", exact=True).click()
    page.locator(".cmm-manager-grid .cmm-btn-install").first.click()


def install_model_and_report(result):
    def drive(page):
        install_model(page)
        batch = last_batch(page)
        report_queue(page, {"status": "batch-done", "batch_id": batch["batch_id"], "remaining_batch_count": 0,
                            "nodepack_result": {}, "model_result": {batch["install_model"][0]["ui_id"]: result}})
    return drive


def open_snapshot_manager(page):
    page.get_by_role("button", name="Snapshot Manager", exact=True).click()


def in_snapshot_manager(button):
    def drive(page):
        answer(page, "/v2/snapshot/getlist", {"items": [SNAPSHOT]})
        open_snapshot_manager(page)
        page.get_by_role("button", name=button, exact=True).click()
    return drive


def click_in_the_snapshot_manager_whose_list_cannot_be_read_again(page, button, reason=NOT_REACHED, refused=None):
    answer(page, "/v2/snapshot/getlist", {"items": [SNAPSHOT]})
    if refused:
        answer(page, refused, "Permission denied", 400, "text/plain")
    open_snapshot_manager(page)
    clicked = page.get_by_role("button", name=button, exact=True)
    clicked.wait_for()
    snapshot_list_cannot_be_read(page, reason)
    clicked.click()


def click_in_menu(name):
    return lambda page: page.get_by_role("button", name=name, exact=True).click()


def update_all(page):
    page.get_by_role("button", name="Update All", exact=True).click()
    finish(page, {"comfyui-techstoolz": UPDATED})


def install_missing(page):
    page.evaluate("""async () => {
        const { app } = await import('/scripts/app.js');
        app.graph._nodes = [{type: 'MissingNode', properties: {cnr_id: 'pack-one'}}];
    }""")
    answer(page, "/v2/customnode/getlist", {"channel": "default", "node_packs": PACKS})
    answer(page, "/v2/customnode/getmappings", {})
    page.get_by_role("button", name="Install Missing Custom Nodes", exact=True).click()


def reserved(actions, last_result=None):
    return {"reserved": actions, "last_result": last_result or {}, "last_applied_at": "2026-12-10T10:00:00+00:00" if last_result else None}


def toggle_menu(page):
    page.evaluate("window.extension.commands.find((command) => command.id == 'Comfy.Manager.Menu.ToggleVisibility').function()")


def cancel_comfyui_update(page):
    answer(page, RESERVED, reserved({"/comfyui": {"kind": "update-comfyui", "version": None}}))
    toggle_menu(page)
    toggle_menu(page)
    page.get_by_role("button", name="Cancel ComfyUI update", exact=True).click()


def cancel_reserved_row(page):
    answer(page, RESERVED, reserved({"comfyui-broken": {"kind": "update", "version": None}}))
    click_in_custom_nodes_manager(".cn-manager-grid .cn-btn-cancel")(page)


def load_after_a_start_that_failed(page):
    answer(page, "/v2/customnode/getlist", {"channel": "default", "node_packs": PACKS})
    answer(page, RESERVED, reserved({}, {"comfyui-broken": {"kind": "update", "status": "error", "msg": "Not updatable branch: local-work"},
                                         "/comfyui": {"kind": "update-comfyui", "status": "error", "msg": "ComfyUI has no remote to update from"},
                                         "pack": {"kind": "install", "status": "error", "msg": CLONE_FAILED, "git_url": True},
                                         "comfyui-fine": {"kind": "install", "status": "success"}}))
    page.evaluate("""async () => {
        document.body.append(Object.assign(document.createElement('div'), {className: 'comfy-menu'}));
        await window.extension.setup();
    }""")


IMPORT_FAIL_INFO = {"/v2/customnode/import_fail_info": {"json": {"msg": "Traceback (most recent call last):\nImportError: no module named gguf"}}}
ENABLE = "an extension asks for a disabled nodepack; Enable and restart"
REFUSED = {"status": 400, "json": "Invalid target", **PLAIN_TEXT}
MESSAGES = [
    Message("ask-to-enable", ("cm-api.js", '{ kind: "info", title: "Enable nodepack?"'), "an extension asks for a disabled nodepack",
            ask, "info", "Enable nodepack?",
            ("'Some Extension' needs the nodepack 'Off Pack', which is disabled.", "'Some Extension' says: it needs Off Pack",
             "ComfyUI restarts after it is enabled."), confirm="Enable and restart"),
    Message("needed-not-working", ("cm-api.js", '{ kind: "warning", title: "Nodepack not working"'), "an extension asks for a nodepack that is enabled",
            lambda page: ask(page, "True"), "warning", "Nodepack not working",
            ("'Some Extension' needs the nodepack 'Off Pack'. It is installed and enabled, so it may have failed to load, or it does not fit this version of ComfyUI.",
             "'Some Extension' says: it needs Off Pack", "Look for IMPORT FAILED on its row in the Custom Nodes Manager.")),
    Message("enabling", ("cm-api.js", '{ kind: "progress", title: "Enabling nodepack"'), f"{ENABLE}; while the queue schedules the enable",
            ask_for(OFF_PACK), "progress", "Enabling nodepack", ("Scheduling the enable of 'Off Pack'. ComfyUI restarts to carry it out.",)),
    Message("enable-failed", ("cm-api.js", '{ kind: "error", title: "Nodepack not enabled"'), f"{ENABLE}; the list has no such disabled nodepack",
            ask_for({}), "error", "Nodepack not enabled", ("Off Pack", "No disabled nodepack with this address was found.")),
    Message("enable-scheduled-busy", ("cm-api.js", '{ kind: "done", title: "Enable scheduled"'), f"{ENABLE}; other work is queued behind it",
            ask_for(OFF_PACK, remaining=2), "done", "Enable scheduled",
            ("The enable of 'Off Pack' is scheduled. Other tasks are still running, so ComfyUI did not restart.",
             "Restart ComfyUI when they are done to carry it out.")),
    Message("rebooting", ("cm-api.js", '{ kind: "progress", title: "Restarting ComfyUI"'), f"{ENABLE}; the restart is sent",
            ask_for(OFF_PACK, remaining=1), "progress", "Restarting ComfyUI", ("This page reconnects when ComfyUI is back.",)),
    Message("enabled-back", ("cm-api.js", '{ kind: "done", title: "Nodepack enabled"'), f"{ENABLE}; ComfyUI is back after the restart",
            back_after_the_restart, "done", "Nodepack enabled",
            ("'Off Pack' is enabled, and ComfyUI is back.", "Reload this page to load what it adds to the page."), confirm="Reload"),
    Message("update-all", ("comfyui-manager.js", '{ kind, title, text: summary'), "Update All, when the queue ends",
            update_all, "done", "Update All", ("Update scheduled", "ComfyUI-TechsToolz"), restart=True),
    Message("comfyui-cancel-failed", ("comfyui-manager.js", '{ kind: "error", title: "Scheduled action not canceled"'),
            "Cancel ComfyUI update, refused by the server", cancel_comfyui_update, "error", "Scheduled action not canceled",
            ("ComfyUI", "refused"), answers={CANCEL: {"status": 403, "json": "refused", **PLAIN_TEXT}}),
    Message("scheduled-failed-at-start", ("common.js", "{ kind: unreadable ? \"error\" : outcomeKind(failed.length, Object.keys(data.last_result).length)"),
            "the first page after a start at which reserved actions failed", load_after_a_start_that_failed, "warning", "Scheduled actions failed",
            ("These failed when ComfyUI last started.", "Broken Pack", "The scheduled update failed: Not updatable branch: local-work",
             "ComfyUI", "The scheduled update failed: ComfyUI has no remote to update from", "pack", "The scheduled install failed: " + CLONE_FAILED,
             CHECK_THE_ADDRESS), unsaid=("comfyui-broken",)),
    Message("setting-not-saved", ("comfyui-manager.js", '{ kind: "error", title: "Setting not saved"'),
            "a choice of the Dependency setting that the server does not save",
            lambda page: page.locator("#cm-manager-dialog .setting-item", has_text="Dependency").locator("select").select_option("ask"),
            "error", "Setting not saved", ("Invalid request",),
            answers={"/v2/manager/policy/dependency": {"status": 400, "json": "Invalid request", **PLAIN_TEXT}}),
    Message("refused", ("common.js", '{ title: "Not allowed", text: reason'), "Install PIP packages, refused by its own setting",
            lambda page: install_pip(page, "verify-package"), "warning", "Install PIP packages is turned off",
            ("It needs both of these:", "allow_pip_install = true", "network_mode = personal_cloud", "Both values are read once at ComfyUI startup"),
            answers={PIP: {"status": 403, "json": {"reason": "allow_pip_install"}}}),
    Message("pip-invalid", ("common.js", '{ kind: "error", title: "Invalid package list"'), "Install PIP packages with an & in the list",
            lambda page: install_pip(page, "a & b"), "error", "Invalid package list", ("A package list cannot contain '&'.", "a & b")),
    Message("pip-processed", ("common.js", '{ kind: "done", title: "Pip packages scheduled"'), "Install PIP packages, accepted",
            lambda page: install_pip(page, "verify-package"), "done", "Pip packages scheduled",
            ("They are installed when ComfyUI starts again.", "verify-package"), restart=True),
    Message("pip-failed", ("common.js", '{ kind: "error", title: "Pip packages not scheduled"'), "Install PIP packages, any other answer",
            lambda page: install_pip(page, "verify-package"), "error", "Pip packages not scheduled", ("verify-package", "the packages are not valid"),
            answers={PIP: {"status": 400, "json": "the packages are not valid", **PLAIN_TEXT}}),
    Message("no-connection", ("common.js", '{ kind: "error", title: NO_CONNECTION'), "a click whose request gets no answer, here Install PIP packages",
            lambda page: install_pip(page, "verify-package"), "error", NO_CONNECTION,
            ("ComfyUI does not answer, so this cannot be done now.", "Check that ComfyUI is running, then try again.", "Failed to fetch"),
            answers={PIP: {"fails": True}}),
    Message("git-url-invalid", ("common.js", '{ kind: "error", title: "Invalid Git URL"'), "Install via Git URL with an address that is not one",
            lambda page: install_by_git_url(page, "not an address"), "error", "Invalid Git URL", ("Enter the address of a Git repository", "not an address")),
    Message("git-url-wait", ("common.js", '{ kind: "progress", title: "Scheduling install"'), "Install via Git URL, while the server checks it",
            lambda page: install_by_git_url(page, URL), "progress", "Scheduling install", ("Checking the address before the install is scheduled.", URL)),
    Message("git-url-scheduled", ("common.js", '{ kind: "done", title: "Install scheduled"'), "Install via Git URL, scheduled",
            lambda page: install_by_git_url(page, URL), "done", "Install scheduled",
            ("The nodepack is installed from its Git URL when ComfyUI starts again.", URL), restart=True,
            answers={GIT_URL: {"json": {"changed": True, "scheduled": "install"}}}),
    Message("git-url-failed", ("common.js", '{ kind: "error", title: "Nodepack not installed"'), "Install via Git URL, refused by its check",
            lambda page: install_by_git_url(page, URL), "error", "Nodepack not installed", (URL, ALREADY_THERE),
            unsaid=("terminal log", CHECK_THE_ADDRESS), answers={GIT_URL: {"status": 400, "json": ALREADY_THERE, **PLAIN_TEXT}}),
    Message("git-url-canceled", ("common.js", '{ kind: "info", title: "Nodepack already installed", text: `The nodepack is already installed. Its'),
            "Install via Git URL of a nodepack that is installed and whose uninstall is scheduled",
            lambda page: install_by_git_url(page, URL), "info", "Nodepack already installed",
            ("The nodepack is already installed. Its scheduled uninstall was canceled.", URL), unsaid=("Restart",),
            answers={GIT_URL: {"json": {"changed": True, "canceled": "uninstall"}}}),
    Message("git-url-already", ("common.js", '{ kind: "info", title: "Nodepack already installed", text: "The nodepack is already installed, so'), "Install via Git URL of a nodepack that is installed",
            lambda page: install_by_git_url(page, URL), "info", "Nodepack already installed",
            ("The nodepack is already installed, so nothing was changed.", URL), unsaid=("Restart",), answers={GIT_URL: {"json": {"changed": False}}}),
    Message("import-fail-unrecorded", ("custom-nodes-manager.js", "{ kind: \"error\", title: \"Import failed\", text: `'${name}' failed to load when ComfyUI started. No"),
            "IMPORT FAILED of a row, for a nodepack the server recorded no error of", click_in_custom_nodes_manager(".cn-btn-import-failed"),
            "error", "Import failed", ("'Broken Pack' failed to load when ComfyUI started. No error message was recorded.",),
            answers={"/v2/customnode/import_fail_info": {"status": 400}}),
    Message("import-fail-unreadable", ("custom-nodes-manager.js", '{ kind: "error", title: "Import failed", text: "The error message could not be read."'),
            "IMPORT FAILED of a row, and the server fails", click_in_custom_nodes_manager(".cn-btn-import-failed"),
            "error", "Import failed", ("The error message could not be read.", "Broken Pack", "HTTP 500"),
            answers={"/v2/customnode/import_fail_info": {"status": 500}}),
    Message("import-fail", ("custom-nodes-manager.js", "{ kind: \"error\", title: \"Import failed\", text: `'${name}' failed to load when ComfyUI started.`, detail"),
            "IMPORT FAILED of a row", click_in_custom_nodes_manager(".cn-btn-import-failed"),
            "error", "Import failed", ("'Broken Pack' failed to load when ComfyUI started.", "ImportError: no module named gguf"), answers=IMPORT_FAIL_INFO),
    Message("invalid-installation", ("custom-nodes-manager.js", '{ kind: "warning", title: "Invalid installation"'), "INVALID INSTALLATION of a row",
            click_in_custom_nodes_manager(".cn-btn-invalid-installation"), "warning", "Invalid installation",
            ("Loose Pack", "was not installed through ComfyUI-Manager, or its installation is damaged", "click Reinstall in the Action column")),
    Message("versions-failed", ("custom-nodes-manager.js", '{ kind: "error", title: "Versions not loaded"'), "Install of a registry row, its versions cannot be read",
            click_in_custom_nodes_manager(".cn-manager-grid button[mode='install']", NEW_PACK), "error", "Versions not loaded",
            ("could not be read from ComfyRegistry", "New Pack", "HTTP 500"), answers={"/v2/customnode/versions/comfyui-new": {"status": 500}}),
    Message("install-changes-packages", ("custom-nodes-manager.js", "question)"),
            "Install of a row with the Dependency setting at Ask before changes; the install changes installed pip packages",
            click_in_custom_nodes_manager(".cn-manager-grid button[mode='install']", CHANNEL_PACK), "warning", "Change installed packages?",
            ("Installing 'Channel Pack' changes Python packages that are already installed.", "numpy", "2.5.4 → 1.26.4",
             "Other nodepacks that use these packages can stop working."), confirm="Install",
            answers={"/v2/manager/policy/dependency": {"json": "ask"}, "/v2/customnode/dependency_changes": {"json": {"changes": [
                {"name": "numpy", "installed": "2.5.4", "version": "1.26.4", "downgrade": True}], "not_checked": []}}}),
    Message("not-listed", ("custom-nodes-manager.js", "{ kind: \"error\", title: notDoneTitle(mode, 1)"), "none: the buttons of a row and of a "
            "selection act only on rows that are listed, and a new filter clears the selection", None, "error", "Nodepack not installed"),
    Message("submit-failed", ("custom-nodes-manager.js", '{ kind: "error", title: "Request to the queue failed"'),
            "an action on rows; the batch cannot be sent", disable_broken_pack, "error", "Request to the queue failed",
            ("The queue may still have taken it.", "Check the list before you try again.", "HTTP 500"), answers={BATCH: {"status": 500}}),
    Message("refused-rows", ("custom-nodes-manager.js", "refusedMessage("), "an action on rows; the queue refuses rows",
            disable_broken_pack, "warning", "Nodepack not disabled", ("The queue refused it.", "Broken Pack", NOT_ALLOWED_HERE),
            unsaid=("terminal log",), answers={BATCH: FAILED}),
    Message("task-failed", ("custom-nodes-manager.js", "{ kind: outcomeKind(failures.length"), "an action on rows; a task of the queue fails",
            disable_broken_pack_and_report("the folder is in use"), "error", "Nodepack not disabled", ("Broken Pack", "the folder is in use")),
    Message("task-canceled", ("custom-nodes-manager.js", '{ kind: "info", title: canceled.length > 1'),
            "an action on rows; a task finds the nodepack as it asks and cancels what was scheduled for it",
            disable_broken_pack_that_finds_it_disabled_and_cancels("uninstall"), "info", "Scheduled action canceled",
            ("The nodepack is already as asked.", "Broken Pack", "Its scheduled uninstall was canceled.")),
    Message("cancel-failed", ("custom-nodes-manager.js", '{ kind: "error", title: "Scheduled action not canceled"'), "Cancel of a reserved row, refused by the server",
            cancel_reserved_row, "error", "Scheduled action not canceled", ("Broken Pack", "refused"), answers={CANCEL: {"status": 403, "json": "refused", **PLAIN_TEXT}}),
    Message("missing-ids", ("custom-nodes-manager.js", '{ kind: "warning", title: "Nodepacks not found"'), "Install Missing Custom Nodes, ids the registry does not have",
            install_missing, "warning", "Nodepacks not found",
            ("The workflow uses nodepacks that ComfyRegistry does not list.", "pack-one", "The cache may be outdated")),
    Message("model-submit-failed", ("model-manager.js", '{ kind: "error", title: "Request to the queue failed"'), "Install of a model; the batch cannot be sent",
            install_model, "error", "Request to the queue failed", ("The queue may still have taken it.", "Check the list before you try again.", "HTTP 500"),
            answers={BATCH: {"status": 500}}),
    Message("model-refused", ("model-manager.js", "refusedMessage("), "Install of a model; the queue refuses it",
            install_model, "error", "Model not installed", ("The queue refused it.", "Model X", "Invalid model install request is detected"), unsaid=("terminal log",),
            answers={BATCH: {"json": {"failed": ["model-x"], "reasons": {"model-x": {"text": "Invalid model install request is detected"}}}}}),
    Message("model-task-failed", ("model-manager.js", "{ kind: outcomeKind(failures.length"), "Install of a model; its task fails",
            install_model_and_report(DOWNLOAD_FAILED), "error", "Model not installed", ("Model X", DOWNLOAD_FAILED),
            unsaid=("terminal log", "Model installation error")),
    Message("restore-failed", ("snapshot.js", '{ kind: "error", title: "Snapshot not restored", lists: [{ items: [{ name: target, reason: await'),
            "Restore of a snapshot, another answer that is not ok", in_snapshot_manager("Restore"), "error", "Snapshot not restored",
            (SNAPSHOT, "Invalid target"), answers={"/v2/snapshot/restore": REFUSED}),
    Message("restore-unanswered", ("snapshot.js", '{ kind: "error", title: "Snapshot not restored", lists: [{ items: [{ name: target, reason: String'),
            "Restore of a snapshot, no answer", in_snapshot_manager("Restore"), "error", "Snapshot not restored",
            (SNAPSHOT, "TypeError: Failed to fetch"), answers={"/v2/snapshot/restore": {"fails": True}}),
    Message("restore-scheduled", ("snapshot.js", '{ kind: "done", title: "Snapshot restore scheduled"'), "Restore of a snapshot, accepted",
            in_snapshot_manager("Restore"), "done", "Snapshot restore scheduled", ("The snapshot is restored when ComfyUI starts again.", SNAPSHOT), restart=True),
    Message("remove-failed", ("snapshot.js", '{ kind: "error", title: "Snapshot not removed", lists: [{ items: [{ name: target, reason: await'),
            "Remove of a snapshot, another answer that is not ok", in_snapshot_manager("Remove"), "error", "Snapshot not removed",
            (SNAPSHOT, "HTTP 400"), answers={"/v2/snapshot/remove": {"status": 400}}),
    Message("remove-unanswered", ("snapshot.js", '{ kind: "error", title: "Snapshot not removed", lists: [{ items: [{ name: target, reason: String'),
            "Remove of a snapshot, no answer", in_snapshot_manager("Remove"), "error", "Snapshot not removed",
            (SNAPSHOT, "TypeError: Failed to fetch"), answers={"/v2/snapshot/remove": {"fails": True}}),
    Message("backup-failed", ("snapshot.js", '{ kind: "error", title: "Snapshot not saved"'), "Save snapshot, and the server cannot write it",
            in_snapshot_manager("Save snapshot"), "error", "Snapshot not saved", ("Permission denied",),
            answers={"/v2/snapshot/save": {"status": 400, "json": "Permission denied", **PLAIN_TEXT}}),
    Message("saved-without-list", ("snapshot.js", '{ kind: "warning", title, text: "The list of snapshots could not be read again'),
            "Save snapshot or Remove of a snapshot, done, and the list cannot be read after it",
            lambda page: click_in_the_snapshot_manager_whose_list_cannot_be_read_again(page, "Save snapshot"), "warning", "Snapshot saved",
            (LIST_CLOSED, "TypeError: Failed to fetch")),
    Message("snapshot-list-failed", ("snapshot.js", '{ kind: "error", title: "Snapshot list not loaded"'), "the Snapshot Manager opens, and its list cannot be read",
            open_snapshot_manager, "error", "Snapshot list not loaded", ("TypeError: Failed to fetch",), answers={"/v2/snapshot/getlist": {"fails": True}}),
]


def calls_of_show_message():
    for path in sorted(JS.glob("*.js")):
        source = path.read_text(encoding="utf-8")
        for match in re.finditer(r"(?<![\w.])show_message\(", source):
            if source[max(0, match.start() - len("function ")):match.start()] != "function ":
                yield path.name, source.count("\n", 0, match.start()) + 1, re.sub(r"\s+", " ", source[match.end():match.end() + 160])


def rows_by_call():
    rows = {}
    for row in MESSAGES:
        rows.setdefault(row.call, []).append(row)
    pairs, taken = [], {}
    for file, line, argument in calls_of_show_message():
        matches = [call for call in rows if call[0] == file and argument.startswith(call[1])]
        assert len(matches) == 1, (file, line, argument, matches)
        call = matches[0]
        index = taken.get(call, 0)
        taken[call] = index + 1
        pairs.append((file, line, rows[call][index] if index < len(rows[call]) else None))
    return pairs, {call: len(messages) - taken.get(call, 0) for call, messages in rows.items()}


def test_every_call_of_show_message_has_a_row():
    pairs, left = rows_by_call()
    assert [f"{file}:{line}" for file, line, row in pairs if row is None] == []
    assert {call: count for call, count in left.items() if count} == {}
    assert len(pairs) == len(MESSAGES)


OBSERVE = """() => {
    window.shown = [];
    const look = () => {
        for(const box of document.querySelectorAll('.comfy-modal')) {
            if(box.checkVisibility()) {
                window.shown.push({box: '.comfy-modal', text: box.innerText});
            }
        }
        const box = document.querySelector('#cm-message-dialog');
        if(!box?.checkVisibility()) return;
        const seen = {
            box: '#cm-message-dialog',
            kind: [...box.classList].find((name) => /^cm-message-(error|warning|done|info|progress)$/.test(name))?.slice('cm-message-'.length),
            title: box.querySelector('h2')?.innerText.trim(),
            body: box.querySelector('.cm-message-body')?.innerText,
            buttons: [...box.querySelectorAll('.cm-message-footer button')].map((button) => [button.innerText.trim(), button.classList.contains('cm-message-primary')]),
        };
        if(JSON.stringify(window.shown.at(-1)) != JSON.stringify(seen)) {
            window.shown.push(seen);
        }
    };
    new MutationObserver(look).observe(document.body, {subtree: true, childList: true, characterData: true, attributes: true});
}"""


@pytest.mark.parametrize("row", [
    pytest.param(row, id=row.id, marks=[pytest.mark.skip(reason=row.trigger)] if row.drive is None else [])
    for row in MESSAGES])
def test_each_message_says_what_happened_to_what_and_why(page, row):
    open_menu(page)
    page.evaluate(OBSERVE)
    for path, how in row.answers.items():
        if how.get("fails"):
            page.evaluate("(path) => (window.unreachable ??= []).push(path)", path)
        else:
            answer(page, path, how.get("json", ""), how.get("status", 200), how.get("contentType"))
    row.drive(page)

    try:
        page.wait_for_function("(title) => shown.some((seen) => seen.title == title)", arg=row.title, timeout=5000)
    except playwright.TimeoutError:
        raise AssertionError(f"{row.title!r} is not shown; shown: {page.evaluate('shown')!r}") from None
    page.wait_for_timeout(200)
    assert page.evaluate("errors") == []

    shown = page.evaluate("shown")
    assert [seen for seen in shown if seen["box"] != MESSAGE] == []
    seen = [seen for seen in shown if seen["title"] == row.title][-1]
    assert seen["kind"] == row.kind, seen
    assert [piece for piece in row.says if piece not in seen["body"]] == [], seen
    assert [piece for piece in row.unsaid if piece in seen["body"]] == [], seen
    buttons = dict(seen["buttons"])
    assert ("Restart" in buttons) == row.restart, buttons
    assert ("Cancel" in buttons) == bool(row.confirm), buttons
    assert [name for name, primary in seen["buttons"] if primary] == ([] if row.kind == "progress" else [row.confirm or ("Restart" if row.restart else "Close")]), buttons


@pytest.mark.parametrize("drive", [disable_broken_pack, install_model], ids=["nodepack", "model"])
@pytest.mark.parametrize("how", [{"status": 500}, {"json": {}}], ids=["an-error-status", "no-failed-list"])
def test_a_request_to_the_queue_that_failed_says_so_and_not_what_became_of_the_rows(page, drive, how):
    open_menu(page)
    answer(page, BATCH, how.get("json", ""), how.get("status", 200))
    drive(page)

    box = message(page, "Request to the queue failed")
    assert kind_of(box) == "error"
    assert box.locator(".cm-message-body > p:not(.cm-message-hint)").all_inner_texts() == ["The queue may still have taken it."]
    assert box.locator(".cm-message-hint").inner_text() == "Check the list before you try again."
    detail = box.locator(".cm-message-detail pre").text_content().strip()
    assert detail != ""
    assert page.locator(".cn-manager-message, .cmm-manager-message").filter(visible=True).inner_text() == f"Request to the queue failed: {detail}"
    assert page.locator(".cn-btn-loading, .cmm-btn-loading").count() == 0


def show_models_again(page):
    page.evaluate("""async ([module, model]) => {
        Object.defineProperty(answers, '/v2/externalmodel/getlist', {get: () => ({models: [structuredClone(model)]})});
        const { ModelManager } = await import(module);
        window.models = ModelManager.instance;
        window.shown_rows = models.grid.getRows();
        models.close();
    }""", [EXTENSION + "model-manager.js", MODEL])
    page.get_by_role("button", name="Model Manager", exact=True).click()
    page.wait_for_function("models.grid.getRows().length > 0 && models.grid.getRows().every((row) => !shown_rows.includes(row))")


@pytest.mark.parametrize("again", [False, True], ids=["as-it-was", "after-the-model-manager-was-opened-again"])
@pytest.mark.parametrize("result, cell", [("the download failed", "Install"), ("success", "Refresh Required")], ids=["failed", "installed"])
def test_the_row_of_a_model_says_refresh_required_only_when_its_download_succeeded(page, again, result, cell):
    open_menu(page)
    install_model(page)
    batch = last_batch(page)
    if again:
        show_models_again(page)
    hash = batch["install_model"][0]["ui_id"]
    report_queue(page, {"status": "in_progress", "target": hash, "batch_id": batch["batch_id"], "ui_target": "model_manager",
                        "total_count": 1, "done_count": 1})
    report_queue(page, {"status": "batch-done", "batch_id": batch["batch_id"], "remaining_batch_count": 0,
                        "nodepack_result": {}, "model_result": {hash: result}, "total_count": 1, "done_count": 1})
    report_queue(page, {"status": "all-done"})

    page.wait_for_function("!document.querySelector('.cmm-btn-loading')")
    assert page.locator(".cmm-manager-grid .tg-body .tg-cell").evaluate_all(
        "cells => cells.map((cell) => cell.innerText.trim()).filter((text) => text == 'Install' || text == 'Refresh Required')") == [cell]
    assert page.evaluate("errors") == []


@pytest.mark.parametrize("field, values", [
    ("url", ["https://example.test/a/model-x.safetensors", "https://example.test/b/model-x.safetensors"]),
    ("save_path", ["checkpoints/a", "checkpoints/b"]),
    ("filename", ["model-x-a.safetensors", "model-x-b.safetensors"]),
    ("type", ["checkpoint", "vae"]),
], ids=["url", "save-path", "filename", "type"])
@pytest.mark.parametrize("results, cells", [
    ([DOWNLOAD_FAILED, "success"], ["Install", "Refresh Required"]),
    (["success", DOWNLOAD_FAILED], ["Refresh Required", "Install"]),
], ids=["failed-first", "failed-last"])
def test_two_models_with_one_name_and_reference_each_show_their_own_result(page, field, values, results, cells):
    results = dict(zip(values, results))
    row = {key: value for key, value in MODEL.items() if key != "id"}
    open_menu(page)
    answer(page, "/v2/externalmodel/getlist", {"models": [{**row, field: value} for value in values]})
    page.get_by_role("button", name="Model Manager", exact=True).click()
    page.locator(".cmm-manager-grid .tg-select-icon-all").click()
    page.locator(".cmm-manager-selection button[mode='install']").click()
    batch = last_batch(page)
    model_result = {}
    for model in batch["install_model"]:
        model_result[model["ui_id"]] = results[model[field]]
        report_queue(page, {"status": "in_progress", "target": model["ui_id"], "batch_id": batch["batch_id"], "ui_target": "model_manager",
                            "total_count": 2, "done_count": len(model_result)})
    report_queue(page, {"status": "batch-done", "batch_id": batch["batch_id"], "remaining_batch_count": 0,
                        "nodepack_result": {}, "model_result": model_result, "total_count": 2, "done_count": len(model_result)})
    report_queue(page, {"status": "all-done"})

    box = message(page, "Model not installed")
    assert box.locator(".cm-message-body > p").all_inner_texts() == ["1 of 2 models were installed."]
    assert page.locator(".cmm-manager-grid .tg-body .tg-cell").evaluate_all(
        "cells => cells.map((cell) => cell.innerText.trim()).filter((text) => text == 'Install' || text == 'Refresh Required')") == cells


def test_a_model_the_queue_refused_leaves_the_result_of_the_other_with_its_name_and_reference(page):
    row = {key: value for key, value in MODEL.items() if key != "id"}
    open_menu(page)
    page.evaluate("""async () => {
        const { api } = await import('/scripts/api.js');
        const fetchApi = api.fetchApi.bind(api);
        api.fetchApi = async (path, options) => {
            const res = await fetchApi(path, options);
            if(path != '%s') return res;
            const id = JSON.parse(options.body).install_model[1].id;
            return { ...res, json: async () => ({ failed: [id], reasons: { [id]: { text: 'Invalid model install request is detected' } } }) };
        };
    }""" % BATCH)
    answer(page, "/v2/externalmodel/getlist", {"models": [{**row, "filename": name} for name in ["model-x-a.safetensors", "model-x-b.safetensors"]]})
    page.get_by_role("button", name="Model Manager", exact=True).click()
    page.locator(".cmm-manager-grid .tg-select-icon-all").click()
    page.locator(".cmm-manager-selection button[mode='install']").click()
    batch = last_batch(page)
    assert items_of(message(page, "Model not installed")) == [["Model X", "Invalid model install request is detected"]]
    queued = batch["install_model"][0]["ui_id"]
    report_queue(page, {"status": "in_progress", "target": queued, "batch_id": batch["batch_id"], "ui_target": "model_manager",
                        "total_count": 1, "done_count": 1})
    report_queue(page, {"status": "batch-done", "batch_id": batch["batch_id"], "remaining_batch_count": 0,
                        "nodepack_result": {}, "model_result": {queued: "success"}, "total_count": 1, "done_count": 1})
    report_queue(page, {"status": "all-done"})

    page.wait_for_function("!document.querySelector('.cmm-btn-loading')")
    assert page.locator(".cmm-manager-grid .tg-body .tg-cell").evaluate_all(
        "cells => cells.map((cell) => cell.innerText.trim()).filter((text) => text == 'Install' || text == 'Refresh Required')") == ["Refresh Required", "Install"]


def switch_comfyui(page):
    answer(page, "/v2/comfyui_manager/comfyui_versions", {"versions": ["nightly", "v0.3.60"], "current": "v0.3.59"})
    page.get_by_role("button", name="Switch ComfyUI", exact=True).click()
    page.get_by_role("button", name="Select", exact=True).click()


def restart_from_the_menu(page):
    page.locator("#cm-manager-dialog").get_by_role("button", name="Restart", exact=True).click()
    page.get_by_role("button", name="Confirm").click()


WINDOWS = [
    (restart_from_the_menu, REBOOT, "restart"),
    (in_snapshot_manager("Restore"), "/v2/snapshot/restore", "restore"),
    (in_snapshot_manager("Remove"), "/v2/snapshot/remove", "remove"),
    (ask_for(OFF_PACK, remaining=1), REBOOT, "restart-after-enable"),
    (switch_comfyui, "/v2/comfyui_manager/comfyui_switch_version", "switch-comfyui"),
]
INSTALLS = [
    (lambda page: install_by_git_url(page, URL), GIT_URL, "git-url"),
    (lambda page: install_pip(page, "verify-package"), PIP, "pip"),
]


def sentences_of(box):
    return box.locator(".cm-message-body > p:not(.cm-message-hint)").all_inner_texts()


def the_list_is_usable(page):
    assert page.locator(".cn-manager-keywords").is_enabled()


def the_red_line_says_it_and_no_button_is_busy(page):
    assert page.locator(".cn-manager-message, .cmm-manager-message").filter(visible=True).inner_text() == NO_CONNECTION
    assert page.locator(".cn-btn-loading, .cmm-btn-loading").count() == 0


def the_buttons_of_the_menu_are_as_they_were(page):
    assert {"Update All", "Update ComfyUI", "Switch ComfyUI"} <= set(page.locator("#cm-manager-dialog button:enabled").all_inner_texts())


@pytest.mark.parametrize("drive, route, left", [
    pytest.param(lambda page: install_pip(page, "verify-package"), PIP, None, id="install-pip-packages"),
    pytest.param(lambda page: install_by_git_url(page, URL), GIT_URL, None, id="install-via-git-url"),
    pytest.param(click_in_custom_nodes_manager(".cn-btn-import-failed"), "/v2/customnode/import_fail_info", None, id="import-failed-of-a-row"),
    pytest.param(click_in_custom_nodes_manager(".cn-manager-grid button[mode='install']", NEW_PACK), "/v2/customnode/versions/comfyui-new",
                 the_list_is_usable, id="install-of-a-registry-row"),
    pytest.param(disable_broken_pack, BATCH, the_red_line_says_it_and_no_button_is_busy, id="disable-of-a-row"),
    pytest.param(install_model, BATCH, the_red_line_says_it_and_no_button_is_busy, id="install-of-a-model"),
    pytest.param(click_in_menu("Update ComfyUI"), BATCH, the_buttons_of_the_menu_are_as_they_were, id="update-comfyui"),
    pytest.param(click_in_menu("Update All"), BATCH, the_buttons_of_the_menu_are_as_they_were, id="update-all"),
    pytest.param(click_in_menu("Switch ComfyUI"), "/v2/comfyui_manager/comfyui_versions", the_buttons_of_the_menu_are_as_they_were,
                 id="switch-comfyui"),
    pytest.param(switch_comfyui, "/v2/comfyui_manager/comfyui_switch_version", None, id="switch-comfyui-to-a-version"),
    pytest.param(cancel_comfyui_update, CANCEL, None, id="cancel-comfyui-update"),
    pytest.param(cancel_reserved_row, CANCEL, None, id="cancel-of-a-row"),
])
def test_a_click_whose_request_gets_no_answer_says_that_comfyui_does_not_answer(page, drive, route, left):
    open_menu(page)
    page.evaluate("(path) => (window.unreachable ??= []).push(path)", route)
    drive(page)

    box = message(page, NO_CONNECTION)
    assert kind_of(box) == "error"
    assert sentences_of(box) == ["ComfyUI does not answer, so this cannot be done now."]
    assert box.locator(".cm-message-hint").inner_text() == "Check that ComfyUI is running, then try again."
    assert box.locator(".cm-message-detail pre").text_content() == "Failed to fetch"
    if left:
        left(page)


@pytest.mark.parametrize("drive, route", [pytest.param(drive, route, id=id) for drive, route, id in WINDOWS])
def test_a_refusal_by_the_security_level_reads_the_same_in_every_window(page, drive, route):
    open_menu(page)
    answer(page, route, {"reason": "security_level"}, 403)
    drive(page)

    box = message(page, "Not allowed")
    assert kind_of(box) == "warning"
    assert sentences_of(box) == ["The security level of the Manager does not allow this action."]
    assert "security_level in config.ini" in box.locator(".cm-message-hint").inner_text()


@pytest.mark.parametrize("drive, route, body", [pytest.param(drive, route, None, id=id) for drive, route, id in WINDOWS + INSTALLS] + [
    pytest.param(INSTALLS[0][0], GIT_URL, body, id=f"git-url-{id}")
    for body, id in [([], "array"), ({"reason": 42}, "not-a-name"), ({"reason": "unknown_flag"}, "an-unknown-name")]])
def test_a_refusal_that_names_no_reason_says_only_that_it_was_not_allowed(page, drive, route, body):
    open_menu(page)
    answer(page, route, body, 403)
    drive(page)

    box = message(page, "Not allowed")
    assert kind_of(box) == "error"
    assert sentences_of(box) == ["HTTP 403"]
    assert box.locator(".cm-message-hint").count() == 0


SERVER_REASON = "The server says why it refused."


@pytest.mark.parametrize("drive, route", [pytest.param(drive, route, id=id) for drive, route, id in INSTALLS])
def test_a_refusal_the_server_explains_shows_its_explanation(page, drive, route):
    open_menu(page)
    answer(page, route, SERVER_REASON, 403, "text/plain")
    drive(page)

    box = message(page, "Not allowed")
    assert kind_of(box) == "error"
    assert sentences_of(box) == [SERVER_REASON]


@pytest.mark.parametrize("route, body, content_type, reason", [
    ("/v2/customnode/getlist", SERVER_REASON, "text/plain", "The nodepack list could not be read: " + SERVER_REASON),
    (BATCH, "", None, "HTTP 403"),
], ids=["nodepack-list-with-a-reason", "queue-without-a-reason"])
def test_a_refused_request_in_a_row_gives_the_reason_of_the_server_or_its_status(page, route, body, content_type, reason):
    open_menu(page)
    answer(page, "/v2/customnode/getlist", {"channel": "default", "node_packs": OFF_PACK})
    answer(page, "/v2/manager/queue/status", {"is_processing": False})
    answer(page, route, body, 403, content_type)
    ask_to_enable(page)

    box = message(page, "Nodepack not enabled")
    assert kind_of(box) == "error"
    assert items_of(box) == [["Off Pack", reason]]


@pytest.mark.parametrize("drive, title, name", [
    (disable_broken_pack, "Nodepack not disabled", "Broken Pack"),
    (install_model, "Model not installed", "Model X"),
    (ask_for(OFF_PACK), "Nodepack not enabled", "Off Pack"),
], ids=["nodepack", "model", "enable"])
@pytest.mark.parametrize("reasons", [None, {}, {"text": ""}], ids=["no-reasons", "no-reason-for-it", "a-reason-without-text"])
def test_a_refusal_without_a_reason_shows_that_the_terminal_log_has_it(page, drive, title, name, reasons):
    open_menu(page)
    page.evaluate("""async (reasons) => {
        const { api } = await import('/scripts/api.js');
        const fetchApi = api.fetchApi.bind(api);
        api.fetchApi = async (path, options) => {
            const res = await fetchApi(path, options);
            if(path != '%s') return res;
            const body = JSON.parse(options.body);
            const id = (body.disable ?? body.install ?? body.install_model)[0].id;
            return { ...res, json: async () => reasons === null ? { failed: [id] } : { failed: [id], reasons: reasons.text === undefined ? {} : { [id]: reasons } } };
        };
    }""" % BATCH, reasons)
    drive(page)

    box = message(page, title)
    assert items_of(box) == [[name, "The terminal log has the reason."]]
    assert page.locator(".cn-btn-loading, .cmm-btn-loading").count() == 0


def test_a_save_that_fails_after_a_refresh_that_failed_says_the_snapshot_is_not_saved(page):
    open_menu(page)
    answer(page, "/v2/snapshot/getlist", {"items": [SNAPSHOT]})
    page.get_by_role("button", name="Snapshot Manager", exact=True).click()
    remove = page.get_by_role("button", name="Remove", exact=True)
    remove.wait_for()
    page.evaluate("window.unreachable = ['/v2/snapshot/remove', '/v2/snapshot/getlist']")
    remove.click()
    page.wait_for_function("document.querySelector('#cm-message-dialog h2')?.innerText.trim() == 'Snapshot not removed'")
    page.evaluate("window.unreachable.push('/v2/snapshot/save')")
    page.get_by_role("button", name="Save snapshot", exact=True).click()

    page.wait_for_function("document.querySelector('#cm-message-dialog h2')?.innerText.trim() == 'Snapshot not saved'", timeout=5000)
    assert "Failed to fetch" in page.locator(MESSAGE).locator(".cm-message-body").inner_text()


def test_a_save_that_fails_after_a_refresh_that_failed_does_not_leave_the_foot_saying_a_snapshot_was_saved(page):
    open_menu(page)
    answer(page, "/v2/snapshot/getlist", {"items": [SNAPSHOT]})
    page.get_by_role("button", name="Snapshot Manager", exact=True).click()
    page.get_by_role("button", name="Save snapshot", exact=True).click()
    foot = page.locator("#custom-download-message")
    page.wait_for_function("document.querySelector('#custom-download-message')?.innerText.trim() == 'Current snapshot saved.'")
    page.evaluate("window.unreachable = ['/v2/snapshot/remove', '/v2/snapshot/getlist']")
    page.get_by_role("button", name="Remove", exact=True).click()
    message(page, "Snapshot not removed").get_by_role("button", name="Close", exact=True).last.click()
    page.evaluate("window.unreachable.push('/v2/snapshot/save')")
    page.get_by_role("button", name="Save snapshot", exact=True).click()

    message(page, "Snapshot not saved")
    page.wait_for_timeout(200)
    assert page.evaluate("errors") == []
    assert foot.count() == 1
    assert foot.inner_text().strip() == ""


def snapshot_manager_with_the_list_it_had(page):
    page.wait_for_timeout(200)
    return (page.evaluate("errors") == [] and page.locator("#snapshot-manager-dialog").is_visible() and page.locator(".snapshot-remove-btn").count() == 1
            and page.evaluate(BUTTONS_OFF) == [False, False, False])


@pytest.mark.parametrize("button, title, rows", [("Save snapshot", "Snapshot saved", []), ("Remove", "Snapshot removed", [[SNAPSHOT]])])
@pytest.mark.parametrize("reason", LIST_NOT_READ)
def test_a_save_or_a_removal_whose_list_cannot_be_read_again_says_that_it_was_done_and_closes_the_snapshot_manager(page, button, title, rows, reason):
    open_menu(page)
    click_in_the_snapshot_manager_whose_list_cannot_be_read_again(page, button, reason)

    box = message(page, title)
    assert kind_of(box) == "warning"
    assert box.locator(".cm-message-body p").all_inner_texts() == [LIST_CLOSED]
    assert items_of(box) == rows
    assert box.locator(".cm-message-detail pre").inner_text() == reason
    assert box.locator(".cm-message-footer button").all_inner_texts() == ["Close"]
    assert not page.locator("#snapshot-manager-dialog").is_visible()
    page.wait_for_timeout(200)
    assert page.evaluate("errors") == []


SNAPSHOT_ROUTES = {"Save snapshot": "/v2/snapshot/save", "Remove": "/v2/snapshot/remove", "Restore": "/v2/snapshot/restore"}
LIST_ROUTE = "/v2/snapshot/getlist"
LATER = "2026-12-11_00-00-00_snapshot"
LISTED = "[...document.querySelectorAll('#snapshot-list-grid tbody tr')].map((row) => row.cells[1].innerText.trim())"
BUTTONS_OFF = "[...document.querySelectorAll('.snapshot-manager button')].map((button) => button.disabled)"
HOLD_THE_NEXT = """async (route) => {
    const { api } = await import('/scripts/api.js');
    const answer = api.fetchApi.bind(api);
    api.fetchApi = (path, options) => path.split('?')[0] != route || window.release ? answer(path, options)
        : new Promise((resolve) => window.release = () => resolve(answer(path, options)));
}"""
HELD = [pytest.param(False, id="its request has no answer yet"), pytest.param(True, id="the list is not read again yet")]


def snapshots_listed(page, names):
    answer(page, LIST_ROUTE, {"items": names})


def refused(page, route):
    answer(page, route, "Permission denied", 400, "text/plain")


def snapshot_manager_shows(page, names):
    page.wait_for_function("(names) => String(%s) == String(names) && !(%s).some(Boolean)" % (LISTED, BUTTONS_OFF), arg=names)


def click_and_hold(page, button, held_route, is_refused=False):
    """Opens the Snapshot Manager with one snapshot and clicks the button; the next request of the route gets no answer until release()."""
    open_menu(page)
    snapshots_listed(page, [SNAPSHOT])
    open_snapshot_manager(page)
    snapshot_manager_shows(page, [SNAPSHOT])
    if is_refused:
        refused(page, SNAPSHOT_ROUTES[button])
    page.evaluate(HOLD_THE_NEXT, held_route)
    page.get_by_role("button", name=button, exact=True).click()
    page.wait_for_function("window.release !== undefined")


def close_the_snapshot_manager(page):
    page.locator("#snapshot-manager-dialog .cm-ui-close").click()


@pytest.mark.parametrize("button", ["Save snapshot", "Remove", "Restore"])
@pytest.mark.parametrize("list_held", HELD)
def test_the_buttons_of_the_snapshot_manager_are_off_until_an_action_and_the_list_after_it_are_done(page, button, list_held):
    click_and_hold(page, button, LIST_ROUTE if list_held else SNAPSHOT_ROUTES[button])

    assert page.evaluate(BUTTONS_OFF) == [True, True, True]
    page.evaluate("window.release()")
    snapshot_manager_shows(page, [SNAPSHOT])
    page.wait_for_timeout(200)
    assert page.evaluate("errors") == []


def test_the_buttons_are_off_while_the_snapshot_manager_opened_again_reads_its_list(page):
    open_menu(page)
    snapshots_listed(page, [SNAPSHOT])
    open_snapshot_manager(page)
    snapshot_manager_shows(page, [SNAPSHOT])
    close_the_snapshot_manager(page)
    page.evaluate(HOLD_THE_NEXT, LIST_ROUTE)
    open_snapshot_manager(page)
    page.wait_for_function("window.release !== undefined")

    assert page.evaluate(BUTTONS_OFF) == [True, True, True]
    snapshots_listed(page, [SNAPSHOT, LATER])
    page.evaluate("window.release()")
    snapshot_manager_shows(page, [SNAPSHOT, LATER])
    page.wait_for_timeout(200)
    assert page.evaluate("errors") == []


@pytest.mark.parametrize("button, title", [("Save snapshot", "Snapshot not saved"), ("Remove", "Snapshot not removed"), ("Restore", "Snapshot not restored")])
@pytest.mark.parametrize("reason", LIST_NOT_READ)
def test_the_buttons_are_back_after_an_action_that_failed_while_the_list_cannot_be_read(page, button, title, reason):
    open_menu(page)
    snapshots_listed(page, [SNAPSHOT])
    open_snapshot_manager(page)
    snapshot_manager_shows(page, [SNAPSHOT])
    refused(page, SNAPSHOT_ROUTES[button])
    snapshot_list_cannot_be_read(page, reason)
    page.get_by_role("button", name=button, exact=True).click()

    message(page, title)
    snapshot_manager_shows(page, [SNAPSHOT])
    assert page.locator("#snapshot-manager-dialog").is_visible()
    page.wait_for_timeout(200)
    assert page.evaluate("errors") == []


@pytest.mark.parametrize("late", [pytest.param(None, id="the late read answers with the list of before"), *LIST_NOT_READ])
def test_the_read_of_an_opening_that_was_closed_before_it_ended_is_not_shown_in_the_snapshot_manager_opened_again(page, late):
    open_menu(page)
    snapshots_listed(page, [SNAPSHOT])
    page.evaluate(HOLD_THE_NEXT, LIST_ROUTE)
    open_snapshot_manager(page)
    page.wait_for_function("window.release !== undefined")
    close_the_snapshot_manager(page)
    snapshots_listed(page, [SNAPSHOT, LATER])
    open_snapshot_manager(page)
    snapshot_manager_shows(page, [SNAPSHOT, LATER])
    if late:
        snapshot_list_cannot_be_read(page, late)
    else:
        snapshots_listed(page, [SNAPSHOT])
    page.evaluate("window.release()")
    page.wait_for_timeout(200)

    assert page.evaluate("errors") == []
    assert page.locator(MESSAGE).count() == 0
    assert page.locator("#snapshot-manager-dialog").is_visible()
    assert page.evaluate(LISTED) == [SNAPSHOT, LATER]


@pytest.mark.parametrize("told", [pytest.param([], id="a save"), pytest.param(["Snapshot not saved"], id="a save that is refused")])
def test_the_snapshot_manager_opened_again_after_a_save_is_done_reads_its_list(page, told):
    open_menu(page)
    snapshots_listed(page, [SNAPSHOT])
    open_snapshot_manager(page)
    snapshot_manager_shows(page, [SNAPSHOT])
    for title in told:
        refused(page, SNAPSHOT_ROUTES["Save snapshot"])
    page.get_by_role("button", name="Save snapshot", exact=True).click()
    snapshot_manager_shows(page, [SNAPSHOT])
    for title in told:
        message(page, title).locator(".cm-message-footer button").click()
    close_the_snapshot_manager(page)
    snapshots_listed(page, [SNAPSHOT, LATER])
    open_snapshot_manager(page)

    snapshot_manager_shows(page, [SNAPSHOT, LATER])
    page.wait_for_timeout(200)
    assert page.evaluate("errors") == []


def open_again_while_the_action_runs(page, button, list_held, is_refused=False):
    click_and_hold(page, button, LIST_ROUTE if list_held else SNAPSHOT_ROUTES[button], is_refused)
    close_the_snapshot_manager(page)
    open_snapshot_manager(page)
    page.locator("#snapshot-manager-dialog").wait_for()


@pytest.mark.parametrize("button, is_refused, listed, said, told", [
    pytest.param("Save snapshot", False, [SNAPSHOT, LATER], "Current snapshot saved.", [], id="a save"),
    pytest.param("Save snapshot", True, [SNAPSHOT, LATER], "", ["Snapshot not saved"], id="a save that is refused"),
    pytest.param("Remove", False, [LATER], "", [], id="a removal"),
    pytest.param("Restore", False, [SNAPSHOT], "", ["Snapshot restore scheduled"], id="a restore")])
@pytest.mark.parametrize("list_held", HELD)
def test_the_snapshot_manager_opened_again_while_an_action_runs_has_its_buttons_off_until_the_action_shows_the_list_there(page, button, is_refused, listed, said, told, list_held):
    open_again_while_the_action_runs(page, button, list_held, is_refused)
    page.wait_for_timeout(200)

    assert page.evaluate(LISTED) == [SNAPSHOT]
    assert page.evaluate(BUTTONS_OFF) == [True, True, True]
    snapshots_listed(page, listed)
    page.evaluate("window.release()")
    snapshot_manager_shows(page, listed)
    page.wait_for_timeout(200)
    assert page.evaluate("errors") == []
    assert page.locator(MESSAGE + " h2").all_inner_texts() == told
    assert page.locator("#snapshot-manager-dialog").is_visible()
    assert page.evaluate(LISTED) == listed
    assert page.locator("#custom-download-message").inner_text().strip() == said


@pytest.mark.parametrize("button, is_refused, title, buttons", [
    pytest.param("Restore", False, "Snapshot restore scheduled", ["Close", "Restart"], id="a restore that is scheduled"),
    pytest.param("Restore", True, "Snapshot not restored", ["Close"], id="a restore that is refused"),
    pytest.param("Remove", True, "Snapshot not removed", ["Close"], id="a removal that is refused"),
    pytest.param("Save snapshot", True, "Snapshot not saved", ["Close"], id="a save that is refused")])
@pytest.mark.parametrize("list_held", HELD)
@pytest.mark.parametrize("reason", LIST_NOT_READ)
def test_an_action_that_ends_in_the_snapshot_manager_opened_again_keeps_its_own_message_and_the_page_when_the_list_cannot_be_read(page, button, is_refused, title, buttons, list_held, reason):
    open_again_while_the_action_runs(page, button, list_held, is_refused)
    snapshot_list_cannot_be_read(page, reason)
    page.evaluate("window.release()")

    message(page, title)
    snapshot_manager_shows(page, [SNAPSHOT])
    page.wait_for_timeout(200)
    assert page.evaluate("errors") == []
    assert [name.strip() for name in message(page, title).locator(".cm-message-footer button").all_inner_texts()] == buttons
    assert page.locator("#snapshot-manager-dialog").is_visible()


@pytest.mark.parametrize("button, title, rows", [("Save snapshot", "Snapshot saved", []), ("Remove", "Snapshot removed", [[SNAPSHOT]])])
@pytest.mark.parametrize("list_held", HELD)
@pytest.mark.parametrize("reason", LIST_NOT_READ)
def test_a_save_or_a_removal_that_ends_in_the_snapshot_manager_opened_again_says_that_it_was_done_and_closes_it_when_the_list_cannot_be_read(page, button, title, rows, list_held, reason):
    open_again_while_the_action_runs(page, button, list_held)
    snapshot_list_cannot_be_read(page, reason)
    page.evaluate("window.release()")

    box = message(page, title)
    assert kind_of(box) == "warning"
    assert box.locator(".cm-message-body p").all_inner_texts() == [LIST_CLOSED]
    assert items_of(box) == rows
    assert box.locator(".cm-message-detail pre").inner_text() == reason
    assert not page.locator("#snapshot-manager-dialog").is_visible()
    page.wait_for_timeout(200)
    assert page.evaluate("errors") == []


@pytest.mark.parametrize("button", ["Save snapshot", "Remove"])
@pytest.mark.parametrize("list_held", HELD)
@pytest.mark.parametrize("reason", LIST_NOT_READ)
def test_an_action_that_ends_after_the_snapshot_manager_was_closed_opens_nothing_and_says_nothing_about_the_list(page, button, list_held, reason):
    click_and_hold(page, button, LIST_ROUTE if list_held else SNAPSHOT_ROUTES[button])
    close_the_snapshot_manager(page)
    snapshot_list_cannot_be_read(page, reason)
    page.evaluate("window.release()")
    page.wait_for_timeout(200)

    assert page.evaluate("errors") == []
    assert page.locator(MESSAGE).count() == 0
    assert not page.locator("#snapshot-manager-dialog").is_visible()


@pytest.mark.parametrize("list_held", HELD)
def test_a_save_that_ends_while_the_snapshot_manager_is_closed_writes_nothing_under_the_list_of_before(page, list_held):
    click_and_hold(page, "Save snapshot", LIST_ROUTE if list_held else SNAPSHOT_ROUTES["Save snapshot"])
    close_the_snapshot_manager(page)
    page.evaluate("window.release()")
    page.wait_for_timeout(200)
    page.evaluate("window.release = undefined")
    page.evaluate(HOLD_THE_NEXT, LIST_ROUTE)
    open_snapshot_manager(page)
    page.wait_for_function("window.release !== undefined")

    assert page.evaluate(LISTED) == [SNAPSHOT]
    assert page.locator("#custom-download-message").inner_text().strip() == ""
    snapshots_listed(page, [SNAPSHOT, LATER])
    page.evaluate("window.release()")
    snapshot_manager_shows(page, [SNAPSHOT, LATER])
    page.wait_for_timeout(200)
    assert page.evaluate("errors") == []


@pytest.mark.parametrize("reason", [None, *LIST_NOT_READ])
def test_a_restore_that_is_scheduled_asks_for_the_restart_in_its_message_and_keeps_the_list(page, reason):
    open_menu(page)
    if reason:
        click_in_the_snapshot_manager_whose_list_cannot_be_read_again(page, "Restore", reason)
    else:
        in_snapshot_manager("Restore")(page)

    box = message(page, "Snapshot restore scheduled")
    assert kind_of(box) == "done"
    assert items_of(box) == [[SNAPSHOT]]
    assert box.locator(".cm-message-restart").inner_text() == "Restart ComfyUI to restore it."
    assert [name.strip() for name in box.locator(".cm-message-footer button").all_inner_texts()] == ["Close", "Restart"]
    assert page.locator("#snapshot-manager-dialog button").filter(has_text=re.compile("restart", re.IGNORECASE)).count() == 0
    assert snapshot_manager_with_the_list_it_had(page)
    restart_and_confirm(page, box)


def test_restart_of_a_scheduled_restore_on_comfy_desktop_closes_the_message_and_the_menu(page):
    open_menu(page, electron=True)
    in_snapshot_manager("Restore")(page)

    message(page, "Snapshot restore scheduled").get_by_role("button", name=re.compile("^restart$", re.IGNORECASE)).click()
    page.wait_for_function("window.restarts == 1")
    assert page.evaluate("errors") == []
    assert page.locator(MESSAGE).count() == 0
    page.locator("#cm-manager-dialog").wait_for(state="hidden")


@pytest.mark.parametrize("button, route, title", [("Remove", "/v2/snapshot/remove", "Snapshot not removed"), ("Restore", "/v2/snapshot/restore", "Snapshot not restored")])
@pytest.mark.parametrize("reason", LIST_NOT_READ)
def test_an_action_that_failed_shows_its_own_reason_when_the_list_cannot_be_read_again(page, button, route, title, reason):
    open_menu(page)
    click_in_the_snapshot_manager_whose_list_cannot_be_read_again(page, button, reason, refused=route)

    assert items_of(message(page, title)) == [[SNAPSHOT, "Permission denied"]]
    assert snapshot_manager_with_the_list_it_had(page)
