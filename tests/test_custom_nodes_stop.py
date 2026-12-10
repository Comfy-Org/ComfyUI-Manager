import os
from pathlib import Path

import pytest

from test_grid_highlight_escaping import browser  # noqa: F401 -- fixture

JS = Path(os.environ.get("MANAGER_JS_DIR") or (Path(__file__).resolve().parent.parent / "comfyui_manager" / "js"))
EXTENSION = "http://manager.test/extensions/comfyui-manager-legacy/"
CONTENT_TYPES = {".js": "text/javascript", ".css": "text/css"}

BATCH = "/v2/manager/queue/batch"
RESET = "/v2/manager/queue/reset"
STATUS = "/v2/manager/queue/status"
TITLES = ["String Join Tools", "ComfyUI-PromptUtilities", "String Join (Multi)"]
RESERVED_ROW = "Install reserved | Cancel"

SCRIPTS = {
    "api.js": """
        class Api extends EventTarget {
            async getNodeDefs() { return {}; }
            async fetchApi(route, options) {
                const path = route.split('?')[0];
                const body = options?.body ? JSON.parse(options.body) : null;
                requested.push({path, method: options?.method ?? 'GET', body});
                await during[path]?.(body);
                const answer = server[path];
                if(answer === undefined) return {status: 404, statusText: 'Not Found', text: async () => ''};
                if(refused[path]) return {status: refused[path], statusText: 'Refused', text: async () => answer};
                return {status: 200, json: async () => structuredClone(answer)};
            }
        }
        export const api = new Api();
    """,
    "app.js": """
        const dialog = document.createElement('div');
        export const app = {
            graph: {_nodes: [], extra: {}},
            registerExtension() {},
            ui: {settings: {settingsValues: {}}, dialog: {element: dialog, show(html) { dialog.innerHTML = html; shownMessages.push(dialog.textContent); }}},
        };
    """,
    "ui.js": """
        export function $el(tag, props, children) {
            if(Array.isArray(props)) [props, children] = [{}, props];
            const names = tag.split('.');
            const element = document.createElement(names.shift());
            element.classList.add(...names);
            const {parent, style, ...rest} = props ?? {};
            Object.assign(element.style, style);
            Object.assign(element, rest);
            element.append(...(children ?? []));
            parent?.append(element);
            return element;
        }
        export class ComfyDialog {}
    """,
}


def pack(title):
    key = title.lower().replace(" ", "-")
    repository = "https://github.com/someone/" + key
    return {"id": key, "title": title, "author": "someone", "description": "nodes", "repository": repository,
            "reference": repository, "files": [repository], "install_type": "cnr", "version": "1.0.0",
            "cnr_latest": "1.0.0", "state": "not-installed", "stars": 10, "last_update": "2025-01-01 00:00:00"}


@pytest.fixture
def page(browser):  # noqa: F811
    page = browser.new_page(viewport={"width": 1600, "height": 900})

    def route(request):
        url = request.request.url
        name = url.rsplit("/", 1)[-1]
        if url == "http://manager.test/":
            request.fulfill(body="<body></body>", content_type="text/html")
        elif url.startswith(EXTENSION) and (JS / name).is_file():
            request.fulfill(path=str(JS / name), content_type=CONTENT_TYPES.get((JS / name).suffix, "text/plain"))
        elif url == "http://manager.test/scripts/" + name and name in SCRIPTS:
            request.fulfill(body=SCRIPTS[name], content_type="text/javascript")
        else:
            request.abort()

    page.route("**/*", route)
    page.errors = []
    page.on("pageerror", lambda error: page.errors.append(str(error)))
    page.goto("http://manager.test/")
    page.evaluate("""async ({module, packs}) => {
        window.requested = [];
        window.refused = {};
        window.shownMessages = [];
        window.server = {
            '/v2/customnode/getlist': {channel: 'default', node_packs: Object.fromEntries(packs.map(pack => [pack.id, pack]))},
            '/v2/customnode/getmappings': {},
            '/v2/manager/queue/batch': {failed: []},
            '/v2/manager/queue/reset': '',
            '/v2/manager/reserved': {reserved: {}, last_result: {}, last_applied_at: null},
        };
        window.during = {
            '/v2/customnode/getlist': async () => {
                for(const [key, row] of Object.entries(server['/v2/customnode/getlist'].node_packs)) {
                    row.reserved = server['/v2/manager/reserved'].reserved[key];
                }
            },
            '/v2/manager/reserved/cancel': async (body) => {
                const {reserved} = server['/v2/manager/reserved'];
                server['/v2/manager/reserved/cancel'] = body.id in reserved ? {reserved} : undefined;
                delete reserved[body.id];
            },
        };
        const {app} = await import('/scripts/app.js');
        const {setManagerInstance} = await import(new URL('common.js', module).href);
        setManagerInstance({datasrc_combo: {value: 'cache'}});
        const {CustomNodesManager} = await import(module);
        CustomNodesManager.instance = new CustomNodesManager(app, null);
        CustomNodesManager.instance.show(CustomNodesManager.ShowMode.NORMAL);
    }""", {"module": EXTENSION + "custom-nodes-manager.js", "packs": [pack(title) for title in TITLES]})
    page.wait_for_function("document.querySelector('.cn-manager-status').textContent == '3 custom nodes'")
    yield page
    page.close()


def queue_is_running(page, running):
    page.evaluate("running => server['%s'] = {total_count: 0, done_count: 0, in_progress_count: 0, is_processing: running}"
                  % STATUS, running)


def install_all(page):
    page.locator(".cn-manager-grid .tg-select-icon-all").click()
    page.locator(".cn-manager-selection button[mode='install']").click()
    page.wait_for_function("requested.some(request => request.path == '%s')" % BATCH)
    batch = page.evaluate("requested.find(request => request.path == '%s').body" % BATCH)
    page.ids = {item["ui_id"]: item["id"] for item in batch["install"]}
    return batch["batch_id"], [item["ui_id"] for item in batch["install"]]


def reserved_on_the_server(page, key, kind="install", version="1.0.0"):
    page.evaluate("([key, action]) => server['/v2/manager/reserved'].reserved[key] = action", [key, {"kind": kind, "version": version}])


def report(page, detail):
    page.evaluate("""async (detail) => {
        const { api } = await import('/scripts/api.js');
        api.dispatchEvent(new CustomEvent('cm-queue-status', {detail}));
        await new Promise(resolve => setTimeout(resolve));
    }""", detail)


def installed(page, batch_id, targets, results=None):
    results = results or dict.fromkeys(targets, "success")
    for done, target in enumerate(targets, 1):
        if results[target] == "success":
            reserved_on_the_server(page, page.ids.get(target, target))
        report(page, {"status": "in_progress", "target": target, "batch_id": batch_id, "ui_target": "nodepack_manager",
                      "restart_required": results[target] == "success", "total_count": len(TITLES), "done_count": done})


def end(page, batch_id, results, restart_required):
    report(page, {"status": "batch-done", "nodepack_result": results, "model_result": {}, "restart_required": restart_required,
                  "total_count": len(TITLES), "done_count": len(TITLES), "batch_id": batch_id, "remaining_batch_count": 1})
    report(page, {"status": "all-done"})


def finish(page, batch_id, targets, results=None):
    results = results or dict.fromkeys(targets, "success")
    installed(page, batch_id, targets, results)
    end(page, batch_id, results, "success" in results.values())


def shown(page):
    return page.evaluate("""() => {
        const rows = [...document.querySelectorAll('.cn-manager-grid .tg-body .tg-row')];
        return {
            rows: rows.filter(row => row.querySelector('.cn-pack-name')).map(row => {
                const right = rows.find(other => other.getAttribute('row') == row.getAttribute('row') && other != row);
                const action = right.querySelector('.cn-install-buttons');
                const said = [...action.querySelectorAll('.cn-reserved, button')].map(element => element.innerText.trim()).join(' | ');
                return [row.querySelector('.cn-pack-name').innerText.trim(), said, !!action.querySelector('.cn-btn-loading')];
            }),
            stop: document.querySelector('.cn-manager-stop').checkVisibility(),
            restart: document.querySelector('.cn-manager-restart').checkVisibility(),
        };
    }""")


@pytest.mark.parametrize("done", [1, 0], ids=["after-the-first-install", "before-the-batch-started"])
def test_stop_returns_the_rows_that_were_not_installed_to_install(page, done):
    queue_is_running(page, False)
    batch_id, targets = install_all(page)
    assert shown(page)["stop"] is True

    page.locator(".cn-manager-stop").click()
    page.wait_for_function("requested.some(request => request.path == '%s' && request.method == 'POST')" % RESET)
    installed(page, batch_id, targets[:done])
    report(page, {"status": "all-done"})

    assert shown(page) == {
        "rows": [[title, RESERVED_ROW if i < done else "Install", False] for i, title in enumerate(TITLES)],
        "stop": False, "restart": done > 0}
    assert page.errors == []


def test_the_end_of_an_earlier_queue_leaves_a_running_install_waiting(page):
    queue_is_running(page, True)
    batch_id, targets = install_all(page)

    report(page, {"status": "all-done"})
    assert shown(page) == {"rows": [[title, "Install", True] for title in TITLES], "stop": True, "restart": False}

    finish(page, batch_id, targets)
    assert shown(page) == {"rows": [[title, RESERVED_ROW, False] for title in TITLES], "stop": False, "restart": True}
    assert page.errors == []


def test_the_end_of_an_earlier_queue_while_the_install_is_being_queued_leaves_it_waiting(page):
    queue_is_running(page, False)
    page.evaluate("""() => during['%s'] = async () => {
        const { api } = await import('/scripts/api.js');
        api.dispatchEvent(new CustomEvent('cm-queue-status', {detail: {status: 'all-done'}}));
        await new Promise(resolve => setTimeout(resolve));
    }""" % BATCH)
    batch_id, targets = install_all(page)
    page.wait_for_function("document.querySelector('.cn-manager-stop').checkVisibility()", timeout=5000)
    assert shown(page) == {"rows": [[title, "Install", True] for title in TITLES], "stop": True, "restart": False}

    finish(page, batch_id, targets)
    assert shown(page) == {"rows": [[title, RESERVED_ROW, False] for title in TITLES], "stop": False, "restart": True}
    assert page.errors == []


FAILED = "Not available node: string-join-tools@1.0.0"
RESTART = "The actions are reserved. Restart ComfyUI to carry them out, then refresh the browser."


def message(page):
    return page.locator(".cn-manager-message").text_content()


def lines(page):
    """The message line, which has only errors, and the line that says actions are reserved."""
    return message(page), page.locator(".cn-manager-reserved").text_content()


def show_the_list_again(page, titles=TITLES):
    page.evaluate("""async ({module, packs}) => {
        server['/v2/customnode/getlist'].node_packs = Object.fromEntries(packs.map(pack => [pack.id, pack]));
        const {CustomNodesManager} = await import(module);
        CustomNodesManager.instance.show(CustomNodesManager.ShowMode.NORMAL);
    }""", {"module": EXTENSION + "custom-nodes-manager.js", "packs": [pack(title) for title in titles]})
    page.wait_for_function("document.querySelector('.cn-manager-status').textContent == '%d custom nodes'" % len(titles))


@pytest.mark.parametrize("result, row, restart", [("success", RESERVED_ROW, True), ("skip", "Install", False),
                                                  (FAILED, "Install", False)], ids=["success", "skip", "failed"])
def test_a_row_asks_for_a_restart_only_when_its_task_succeeded(page, result, row, restart):
    queue_is_running(page, False)
    batch_id, targets = install_all(page)

    finish(page, batch_id, targets, dict.fromkeys(targets, result))

    assert shown(page) == {"rows": [[title, row, False] for title in TITLES], "stop": False, "restart": restart}
    assert page.errors == []


def test_a_batch_whose_every_task_failed_shows_the_errors_and_asks_for_no_restart(page):
    queue_is_running(page, False)
    batch_id, targets = install_all(page)

    finish(page, batch_id, targets, dict.fromkeys(targets, FAILED))

    assert message(page) == (FAILED + "\n") * len(TITLES)
    assert shown(page)["restart"] is False
    assert page.errors == []


def test_a_batch_with_one_success_asks_for_a_restart_for_that_row_only(page):
    queue_is_running(page, False)
    batch_id, targets = install_all(page)

    finish(page, batch_id, targets, {targets[0]: FAILED, targets[1]: "success", targets[2]: FAILED})

    assert shown(page) == {"rows": [[TITLES[0], "Install", False], [TITLES[1], RESERVED_ROW, False],
                                    [TITLES[2], "Install", False]], "stop": False, "restart": True}
    assert lines(page) == ((FAILED + "\n") * 2, RESTART)
    assert page.errors == []


def test_the_rows_of_the_tasks_that_succeeded_keep_their_mark_when_the_list_is_shown_again(page):
    queue_is_running(page, False)
    batch_id, targets = install_all(page)
    finish(page, batch_id, targets, {targets[0]: FAILED, targets[1]: "success", targets[2]: "skip"})

    show_the_list_again(page)

    assert shown(page)["rows"] == [[TITLES[0], "Install", False], [TITLES[1], RESERVED_ROW, False],
                                   [TITLES[2], "Install", False]]
    assert page.errors == []


def test_stop_after_a_failed_task_asks_for_no_restart(page):
    queue_is_running(page, False)
    batch_id, targets = install_all(page)

    page.locator(".cn-manager-stop").click()
    page.wait_for_function("requested.some(request => request.path == '%s' && request.method == 'POST')" % RESET)
    installed(page, batch_id, targets[:1], {targets[0]: FAILED})
    report(page, {"status": "all-done"})

    assert shown(page) == {"rows": [[title, "Install", False] for title in TITLES], "stop": False, "restart": False}
    assert page.errors == []


def test_a_task_that_ended_while_its_row_was_not_listed_has_its_mark_when_the_row_is_listed_again(page):
    queue_is_running(page, False)
    batch_id, targets = install_all(page)
    show_the_list_again(page, TITLES[1:])
    finish(page, batch_id, targets)

    show_the_list_again(page)

    assert shown(page)["rows"] == [[title, RESERVED_ROW, False] for title in TITLES]
    assert page.errors == []


def test_the_end_of_a_batch_asks_for_a_restart_when_the_reports_of_its_tasks_did_not_arrive(page):
    queue_is_running(page, False)
    batch_id, targets = install_all(page)
    for target in targets:
        reserved_on_the_server(page, page.ids[target])

    end(page, batch_id, dict.fromkeys(targets, "success"), restart_required=True)

    data = shown(page)
    assert (data["stop"], data["restart"]) == (False, True)
    assert lines(page) == ("", RESTART)
    assert page.errors == []


def test_the_end_of_the_queue_asks_for_a_restart_when_the_list_was_loaded_again_while_it_ran(page):
    queue_is_running(page, False)
    batch_id, targets = install_all(page)
    show_the_list_again(page)

    finish(page, batch_id, targets)

    assert shown(page) == {"rows": [[title, RESERVED_ROW, False] for title in TITLES], "stop": False, "restart": True}
    assert lines(page) == ("", RESTART)
    assert page.errors == []


def test_a_task_of_a_row_that_is_not_in_the_list_still_asks_for_a_restart_at_the_end(page):
    queue_is_running(page, False)
    batch_id, targets = install_all(page)

    finish(page, batch_id, targets + ["a row that is not in the list"],
           {**dict.fromkeys(targets, FAILED), "a row that is not in the list": "success"})

    data = shown(page)
    assert data["rows"] == [[title, "Install", False] for title in TITLES]
    assert data["restart"] is True
    assert page.errors == []


def test_cancel_removes_the_reservation_and_gives_the_row_its_buttons_back(page):
    queue_is_running(page, False)
    batch_id, targets = install_all(page)
    finish(page, batch_id, targets, {targets[0]: "success", targets[1]: "success", targets[2]: FAILED})

    page.locator(".cn-manager-grid .tg-body .cn-btn-cancel").first.click()
    page.wait_for_function("requested.filter(request => request.path == '/v2/manager/reserved').length > 4 && "
                           "document.querySelectorAll('.cn-manager-grid .tg-body .cn-btn-cancel').length == 1")

    assert [request["body"] for request in page.evaluate("requested") if request["path"] == "/v2/manager/reserved/cancel"] == [
        {"id": page.ids[targets[0]]}]
    assert shown(page) == {"rows": [[TITLES[0], "Install", False], [TITLES[1], RESERVED_ROW, False], [TITLES[2], "Install", False]],
                           "stop": False, "restart": True}

    page.locator(".cn-manager-grid .tg-body .cn-btn-cancel").click()
    page.wait_for_function("document.querySelectorAll('.cn-manager-grid .tg-body .cn-btn-cancel').length == 0")
    assert shown(page) == {"rows": [[title, "Install", False] for title in TITLES], "stop": False, "restart": False}
    assert page.errors == []


def cancel_the_first_reservation(page):
    left = page.evaluate("document.querySelectorAll('.cn-manager-grid .tg-body .cn-btn-cancel').length")
    page.locator(".cn-manager-grid .tg-body .cn-btn-cancel").first.click()
    page.wait_for_function("document.querySelectorAll('.cn-manager-grid .tg-body .cn-btn-cancel').length == %d" % (left - 1))


def test_the_cancel_of_the_last_reservation_takes_away_its_sentence_with_the_restart(page):
    queue_is_running(page, False)
    batch_id, targets = install_all(page)
    finish(page, batch_id, targets, {targets[0]: "success", targets[1]: "skip", targets[2]: "skip"})
    assert (lines(page), shown(page)["restart"]) == (("", RESTART), True)

    cancel_the_first_reservation(page)

    assert (lines(page), shown(page)["restart"]) == (("", ""), False)
    assert page.errors == []


def test_the_cancel_of_one_of_two_reservations_leaves_the_sentence_and_the_restart(page):
    queue_is_running(page, False)
    batch_id, targets = install_all(page)
    finish(page, batch_id, targets, {targets[0]: "success", targets[1]: "success", targets[2]: "skip"})

    cancel_the_first_reservation(page)

    assert (lines(page), shown(page)["restart"]) == (("", RESTART), True)
    assert page.errors == []


def test_the_cancel_of_a_reservation_leaves_an_error_that_is_not_about_it(page):
    queue_is_running(page, False)
    batch_id, targets = install_all(page)
    finish(page, batch_id, targets, {targets[0]: "success", targets[1]: "skip", targets[2]: "skip"})
    page.evaluate("refused['%s'] = 500" % BATCH)
    page.locator(".cn-manager-grid .tg-select-icon-all").click()
    page.locator(".cn-manager-selection button[mode='install']").click()
    page.wait_for_function("document.querySelector('.cn-manager-message').textContent.startsWith('Failed to submit installation request')")
    error = message(page)
    assert (lines(page), shown(page)["restart"]) == ((error, RESTART), True)

    cancel_the_first_reservation(page)

    assert (lines(page), shown(page)["restart"]) == ((error, ""), False)
    assert page.errors == []


@pytest.mark.parametrize("action, state, said", [
    ({"kind": "install", "version": "1.0.0"}, "not-installed", "Install reserved | Cancel"),
    ({"kind": "install", "version": "1.2.0"}, "enabled", "Switch to 1.2.0 reserved | Cancel"),
    ({"kind": "uninstall", "version": None}, "enabled", "Uninstall reserved | Cancel"),
    ({"kind": "update", "version": None}, "enabled", "Update reserved | Cancel"),
    ({"kind": "enable", "version": None}, "disabled", "Enable reserved | Cancel"),
], ids=["install", "switch", "uninstall", "update", "enable"])
def test_a_page_opened_after_the_actions_were_reserved_shows_them_and_offers_the_restart(page, action, state, said):
    page.evaluate("([key, action]) => server['/v2/manager/reserved'].reserved[key] = action", ["string-join-tools", action])
    show_the_list_again(page, [])
    page.evaluate("""async ({module, packs, state}) => {
        packs[0].state = state;
        server['/v2/customnode/getlist'].node_packs = Object.fromEntries(packs.map(pack => [pack.id, pack]));
        const {CustomNodesManager} = await import(module);
        CustomNodesManager.instance.show(CustomNodesManager.ShowMode.NORMAL);
    }""", {"module": EXTENSION + "custom-nodes-manager.js", "packs": [pack(title) for title in TITLES], "state": state})
    page.wait_for_function("document.querySelector('.cn-manager-restart').checkVisibility()")

    assert shown(page)["rows"][0] == [TITLES[0], said, False]
    assert shown(page)["restart"] is True
    assert lines(page) == ("", RESTART)
    assert page.errors == []


def test_the_failures_of_a_start_are_shown_once(page):
    report = {"string-join-tools": {"kind": "install", "status": "error", "msg": "Failed to extract archive"},
              "comfyui-promptutilities": {"kind": "uninstall", "status": "success", "msg": ""},
              "string-join-multi": {"kind": "enable", "status": "skip", "msg": "Already enabled"}}
    shown_after = []
    for applied_at in ["2026-12-09T10:00:00+00:00", "2026-12-09T10:00:00+00:00", "2026-12-09T11:00:00+00:00"]:
        page.evaluate("""async ([module, report, applied_at]) => {
            Object.assign(server['/v2/manager/reserved'], {last_result: report, last_applied_at: applied_at});
            const {showReservedFailures} = await import(new URL('common.js', module).href);
            await showReservedFailures();
        }""", [EXTENSION + "custom-nodes-manager.js", report, applied_at])
        shown_after.append(len(page.evaluate("shownMessages")))

    assert shown_after == [1, 1, 2]
    assert page.evaluate("shownMessages")[0] == (
        "These reserved actions failed when ComfyUI started:string-join-tools (install): Failed to extract archive")
    assert page.errors == []


def test_a_failure_of_the_reserved_update_of_comfyui_is_shown_under_its_name(page):
    page.evaluate("""async ([module, report]) => {
        Object.assign(server['/v2/manager/reserved'], {last_result: report, last_applied_at: '2026-12-10T10:00:00+00:00'});
        const {showReservedFailures} = await import(new URL('common.js', module).href);
        await showReservedFailures();
    }""", [EXTENSION + "custom-nodes-manager.js", {"/comfyui": {"kind": "update-comfyui", "status": "error", "msg": "Updating ComfyUI has failed."}}])

    assert page.evaluate("shownMessages") == ["These reserved actions failed when ComfyUI started:ComfyUI (update-comfyui): Updating ComfyUI has failed."]
    assert page.errors == []


MARKUP = '<img src=x onerror="window.pwned=1">'


def test_a_reserved_version_from_the_server_is_shown_as_text(page):
    page.evaluate("([key, action]) => server['/v2/manager/reserved'].reserved[key] = action",
                  ["string-join-tools", {"kind": "install", "version": MARKUP}])
    page.evaluate("""async ({module, packs}) => {
        packs[0].state = 'enabled';
        server['/v2/customnode/getlist'].node_packs = Object.fromEntries(packs.map(pack => [pack.id, pack]));
        const {CustomNodesManager} = await import(module);
        CustomNodesManager.instance.show(CustomNodesManager.ShowMode.NORMAL);
    }""", {"module": EXTENSION + "custom-nodes-manager.js", "packs": [pack(title) for title in TITLES]})
    page.wait_for_function("document.querySelector('.cn-manager-restart').checkVisibility()")

    assert shown(page)["rows"][0] == [TITLES[0], f"Switch to {MARKUP} reserved | Cancel", False]
    assert page.evaluate("document.querySelectorAll('.cn-manager-grid img').length") == 0
    assert page.evaluate("window.pwned") is None
    assert page.errors == []


def test_a_failure_message_from_the_server_is_shown_as_text(page):
    page.evaluate("""async ([module, report]) => {
        Object.assign(server['/v2/manager/reserved'], {last_result: report, last_applied_at: '2026-12-09T12:00:00+00:00'});
        const {showReservedFailures} = await import(new URL('common.js', module).href);
        await showReservedFailures();
    }""", [EXTENSION + "custom-nodes-manager.js", {"string-join-tools": {"kind": "install", "status": "error", "msg": MARKUP}}])

    assert page.evaluate("shownMessages") == [f"These reserved actions failed when ComfyUI started:string-join-tools (install): {MARKUP}"]
    assert page.evaluate("document.querySelectorAll('img').length") == 0
    assert page.evaluate("window.pwned") is None
    assert page.errors == []


def test_a_row_whose_id_is_not_lower_case_shows_its_reservation_and_cancels_it_by_the_key_of_the_server(page):
    page.evaluate("([key, action]) => server['/v2/manager/reserved'].reserved[key] = action",
                  ["string-join-tools", {"kind": "uninstall", "version": None}])
    page.evaluate("""async ({module, packs}) => {
        packs[0].id = 'String-Join-Tools';
        packs[0].state = 'enabled';
        server['/v2/customnode/getlist'].node_packs = Object.fromEntries(packs.map(pack => [pack.id, pack]));
        const {CustomNodesManager} = await import(module);
        CustomNodesManager.instance.show(CustomNodesManager.ShowMode.NORMAL);
    }""", {"module": EXTENSION + "custom-nodes-manager.js", "packs": [pack(title) for title in TITLES]})
    page.wait_for_function("document.querySelector('.cn-manager-restart').checkVisibility()")

    assert shown(page)["rows"][0] == [TITLES[0], "Uninstall reserved | Cancel", False]

    page.locator(".cn-manager-grid .tg-body .cn-btn-cancel").click()
    page.wait_for_function("requested.some(request => request.path == '/v2/manager/reserved/cancel')")

    assert [request["body"] for request in page.evaluate("requested") if request["path"] == "/v2/manager/reserved/cancel"] == [
        {"id": "string-join-tools"}]
    assert page.errors == []


def test_a_reserved_uninstall_leaves_the_row_installed_and_cancel_gives_it_its_buttons_back(page):
    queue_is_running(page, False)
    page.evaluate("""async ({module, packs}) => {
        window.app = {extensionManager: {dialog: {confirm: async () => true}}};
        packs[0].state = 'enabled';
        server['/v2/customnode/getlist'].node_packs = Object.fromEntries(packs.map(pack => [pack.id, pack]));
        const {CustomNodesManager} = await import(module);
        CustomNodesManager.instance.show(CustomNodesManager.ShowMode.NORMAL);
    }""", {"module": EXTENSION + "custom-nodes-manager.js", "packs": [pack(title) for title in TITLES]})
    page.wait_for_function("document.querySelector('.cn-manager-grid .tg-body button[mode=\"uninstall\"]')")
    before = shown(page)["rows"][0]

    page.locator(".cn-manager-grid .tg-body button[mode='uninstall']").first.click()
    page.wait_for_function("requested.some(request => request.path == '%s')" % BATCH)
    batch = page.evaluate("requested.find(request => request.path == '%s').body" % BATCH)
    (task,) = batch["uninstall"]
    reserved_on_the_server(page, task["id"], "uninstall", None)
    report(page, {"status": "in_progress", "target": task["ui_id"], "batch_id": batch["batch_id"], "ui_target": "nodepack_manager",
                  "restart_required": True, "total_count": 1, "done_count": 1})
    end(page, batch["batch_id"], {task["ui_id"]: "success"}, True)
    page.wait_for_function("document.querySelector('.cn-manager-grid .tg-body .cn-btn-cancel')")

    assert shown(page)["rows"][0] == [TITLES[0], "Uninstall reserved | Cancel", False]
    assert lines(page) == ("", RESTART)

    page.locator(".cn-manager-grid .tg-body .cn-btn-cancel").click()
    page.wait_for_function("document.querySelectorAll('.cn-manager-grid .tg-body .cn-btn-cancel').length == 0")

    assert shown(page)["rows"][0] == before
    assert lines(page) == ("", "")
    assert page.errors == []


def test_a_row_of_an_unknown_nodepack_named_like_a_registry_nodepack_in_other_letters_shows_its_own_reservation(page):
    page.evaluate("([key, action]) => server['/v2/manager/reserved'].reserved[key] = action",
                  ["String-Join-Tools", {"kind": "disable", "version": None}])
    page.evaluate("""async ({module, packs}) => {
        const unknown = {...packs[0], id: 'String-Join-Tools', title: 'String-Join-Tools', version: 'unknown', install_type: 'git-clone', state: 'enabled'};
        packs[0].state = 'enabled';
        server['/v2/customnode/getlist'].node_packs = Object.fromEntries([...packs, unknown].map(pack => [pack.id, pack]));
        const {CustomNodesManager} = await import(module);
        CustomNodesManager.instance.show(CustomNodesManager.ShowMode.NORMAL);
    }""", {"module": EXTENSION + "custom-nodes-manager.js", "packs": [pack(title) for title in TITLES]})
    page.wait_for_function("document.querySelector('.cn-manager-restart').checkVisibility()")

    rows = {title: said for title, said, _ in shown(page)["rows"]}
    assert (rows["String-Join-Tools"], rows[TITLES[0]].endswith("reserved | Cancel")) == ("Disable reserved | Cancel", False)

    page.locator(".cn-manager-grid .tg-body .cn-btn-cancel").click()
    page.wait_for_function("requested.some(request => request.path == '/v2/manager/reserved/cancel')")

    assert [request["body"] for request in page.evaluate("requested") if request["path"] == "/v2/manager/reserved/cancel"] == [
        {"id": "String-Join-Tools"}]
    assert page.errors == []


@pytest.mark.parametrize("state, said", [("enabled", "Switch to 1.0.0 reserved | Cancel"), ("disabled", "Enable reserved | Cancel")],
                         ids=["a switch to a disabled version", "an enable of a disabled nodepack"])
def test_a_reserved_enable_of_a_version_reads_as_a_switch_while_another_version_is_enabled(page, state, said):
    page.evaluate("([key, action]) => server['/v2/manager/reserved'].reserved[key] = action",
                  ["string-join-tools", {"kind": "enable", "version": "1.0.0"}])
    page.evaluate("""async ({module, packs, state}) => {
        packs[0].state = state;
        server['/v2/customnode/getlist'].node_packs = Object.fromEntries(packs.map(pack => [pack.id, pack]));
        const {CustomNodesManager} = await import(module);
        CustomNodesManager.instance.show(CustomNodesManager.ShowMode.NORMAL);
    }""", {"module": EXTENSION + "custom-nodes-manager.js", "packs": [pack(title) for title in TITLES], "state": state})
    page.wait_for_function("document.querySelector('.cn-manager-restart').checkVisibility()")

    assert shown(page)["rows"][0] == [TITLES[0], said, False]
    assert page.errors == []


def test_a_cancel_that_the_server_refuses_says_why_and_keeps_the_reservation(page):
    page.evaluate("([key, action]) => server['/v2/manager/reserved'].reserved[key] = action",
                  ["string-join-tools", {"kind": "install", "version": "1.0.0"}])
    page.evaluate("""() => {
        server['/v2/manager/reserved/cancel'] = 'the security level does not allow it';
        refused['/v2/manager/reserved/cancel'] = 403;
        during['/v2/manager/reserved/cancel'] = async () => {};
    }""")
    show_the_list_again(page)
    page.wait_for_function("document.querySelector('.cn-manager-grid .tg-body .cn-btn-cancel')")

    page.locator(".cn-manager-grid .tg-body .cn-btn-cancel").click()
    page.wait_for_function("shownMessages.length > 0")

    assert page.evaluate("shownMessages") == [f"Failed to cancel the reserved action of {TITLES[0]}: the security level does not allow it"]
    assert shown(page)["rows"][0] == [TITLES[0], RESERVED_ROW, False]
    assert page.errors == []
