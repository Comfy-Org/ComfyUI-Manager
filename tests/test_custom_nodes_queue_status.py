import os
from pathlib import Path

import pytest

from test_grid_highlight_escaping import browser  # noqa: F401 -- fixture

JS = Path(os.environ.get("MANAGER_JS_DIR") or (Path(__file__).resolve().parent.parent / "js"))
EXTENSION = "http://manager.test/extensions/comfyui-manager/"
CONTENT_TYPES = {".js": "text/javascript", ".css": "text/css"}

INSTALL = "/manager/queue/install"
START = "/manager/queue/start"
TITLES = ["ZZ Alpha", "ZZ Beta", "ZZ Gamma"]
FAILED = "Install(git-clone) error[2]: https://github.com/zz-example/zz-alpha / the clone failed"
RESTART = "The actions are scheduled. Restart ComfyUI to carry them out, then refresh the browser."
RESERVED = "Install scheduled\nCancel"

SCRIPTS = {
    "api.js": """
        class Api extends EventTarget {
            async getNodeDefs() { return {}; }
            async fetchApi(route, options) {
                const path = route.split('?')[0];
                requested.push({path, method: options?.method ?? 'GET', body: options?.body ? JSON.parse(options.body) : null});
                let answer = server[path];
                if(typeof answer === 'function') answer = answer(options?.body ? JSON.parse(options.body) : null);
                if(answer === undefined) return {status: 404, statusText: 'Not Found', text: async () => ''};
                return {status: 200, json: async () => structuredClone(answer), text: async () => ''};
            }
        }
        export const api = new Api();
    """,
    "app.js": """
        export const app = {
            graph: {_nodes: [], extra: {}},
            registerExtension() {},
            ui: {settings: {settingsValues: {}}, dialog: {element: document.createElement('div'), show() {}}},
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
            element.append(...[children ?? []].flat());
            parent?.append(element);
            return element;
        }
        export class ComfyDialog {}
    """,
}


def pack(title):
    key = title.lower().replace(" ", "-")
    repository = "https://github.com/zz-example/" + key
    return {"id": key, "title": title, "author": "zz-example", "description": "nodes", "repository": repository,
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
        window.server = {
            '/customnode/getlist': {channel: 'default', node_packs: Object.fromEntries(packs.map(pack => [pack.id, pack]))},
            '/customnode/getmappings': {},
            '/manager/queue/status': {total_count: 0, done_count: 0, in_progress_count: 0, is_processing: false},
            '/manager/queue/reset': '',
            '/manager/queue/install': '',
            '/manager/queue/start': '',
            '/manager/reserved': {reserved: {}, last_result: {}, last_applied_at: null},
        };
        const {app} = await import('/scripts/app.js');
        const {setManagerInstance} = await import(new URL('common.js', module).href);
        setManagerInstance({datasrc_combo: {value: 'cache'}});
        const {CustomNodesManager} = await import(module);
        CustomNodesManager.instance = new CustomNodesManager(app, null);
        CustomNodesManager.instance.show(CustomNodesManager.ShowMode.NORMAL);
    }""", {"module": EXTENSION + "custom-nodes-manager.js", "packs": [pack(title) for title in TITLES]})
    page.wait_for_function("document.querySelector('.cn-manager-status').textContent == '3 nodepacks'")
    yield page
    page.close()


def install_all(page):
    page.locator(".cn-manager-grid .tg-select-icon-all").click()
    page.locator(".cn-manager-selection button[mode='install']").click()
    page.wait_for_function("requested.some(request => request.path == '%s')" % START)
    return [request["body"]["ui_id"] for request in page.evaluate("requested") if request["path"] == INSTALL]


def report(page, detail):
    page.evaluate("""async (detail) => {
        const { api } = await import('/scripts/api.js');
        api.dispatchEvent(new CustomEvent('cm-queue-status', {detail}));
        await new Promise(resolve => setTimeout(resolve));
    }""", detail)


def end(page, results, restart_required):
    report(page, {"status": "done", "nodepack_result": results, "model_result": {}, "restart_required": restart_required,
                  "total_count": len(results), "done_count": len(results)})


def finish(page, results, reserved=()):
    page.evaluate("keys => server['/manager/reserved'].reserved = Object.fromEntries(keys.map(key => [key, {kind: 'install', version: '1.0.0'}]))",
                  list(reserved))
    for done, target in enumerate(results):
        report(page, {"status": "in_progress", "target": target, "ui_target": "nodepack_manager",
                      "restart_required": bool(reserved), "total_count": len(results), "done_count": done})
    end(page, results, bool(reserved))
    settle(page)


def settle(page):
    page.evaluate("async () => { for(let i = 0; i < 20; i++) await new Promise(resolve => setTimeout(resolve)); }")


def key(title):
    return title.lower().replace(" ", "-")


def shown(page):
    return page.evaluate("""() => {
        const rows = [...document.querySelectorAll('.cn-manager-grid .tg-body .tg-row')];
        return {
            rows: rows.filter(row => row.querySelector('.cn-pack-name')).map(row => {
                const right = rows.find(other => other.getAttribute('row') == row.getAttribute('row') && other != row);
                const action = right.querySelector('.cn-install-buttons, font');
                return [row.querySelector('.cn-pack-name').innerText.trim(), action.innerText.trim(), !!action.querySelector('.cn-btn-loading')];
            }),
            stop: document.querySelector('.cn-manager-stop').checkVisibility(),
            restart: document.querySelector('.cn-manager-restart').checkVisibility(),
            message: document.querySelector('.cn-manager-message').textContent,
            reserved: document.querySelector('.cn-manager-reserved').textContent,
        };
    }""")


def show_the_list_again(page, titles=TITLES):
    page.evaluate("""async ({module, packs}) => {
        const reserved = server['/manager/reserved'].reserved;
        server['/customnode/getlist'].node_packs = Object.fromEntries(packs.map(pack => [pack.id, reserved[pack.id] ? {...pack, reserved: reserved[pack.id]} : pack]));
        const {CustomNodesManager} = await import(module);
        CustomNodesManager.instance.show(CustomNodesManager.ShowMode.NORMAL);
    }""", {"module": EXTENSION + "custom-nodes-manager.js", "packs": [pack(title) for title in titles]})
    page.wait_for_function("document.querySelector('.cn-manager-status').textContent == '%d nodepacks'" % len(titles))
    settle(page)


@pytest.mark.parametrize("result, row, restart", [("success", RESERVED, True), ("skip", "Install", False),
                                                  (FAILED, "Install", False)], ids=["success", "skip", "failed"])
def test_a_row_shows_its_reservation_only_when_its_task_reserved_one(page, result, row, restart):
    targets = install_all(page)

    finish(page, dict.fromkeys(targets, result), reserved=[key(title) for title in TITLES] if result == "success" else ())

    data = shown(page)
    assert {name: data[name] for name in ("rows", "stop", "restart")} == {
        "rows": [[title, row, False] for title in TITLES], "stop": False, "restart": restart}
    assert page.errors == []


def test_a_batch_whose_every_task_failed_shows_the_errors_and_asks_for_no_restart(page):
    targets = install_all(page)

    finish(page, dict.fromkeys(targets, FAILED))

    assert shown(page)["message"] == (FAILED + "\n") * len(TITLES)
    assert shown(page)["restart"] is False
    assert shown(page)["reserved"] == ""
    assert page.errors == []


def test_a_batch_with_one_success_shows_the_reservation_of_that_row_only(page):
    targets = install_all(page)

    finish(page, {targets[0]: FAILED, targets[1]: "success", targets[2]: FAILED}, reserved=[key(TITLES[1])])

    assert shown(page) == {"rows": [[TITLES[0], "Install", False], [TITLES[1], RESERVED, False],
                                    [TITLES[2], "Install", False]], "stop": False, "restart": True,
                           "message": (FAILED + "\n") * 2, "reserved": RESTART}
    assert page.errors == []


def test_the_reservations_are_shown_again_when_the_list_is_shown_again(page):
    targets = install_all(page)
    finish(page, {targets[0]: FAILED, targets[1]: "success", targets[2]: "skip"}, reserved=[key(TITLES[1])])

    show_the_list_again(page)

    assert shown(page)["rows"] == [[TITLES[0], "Install", False], [TITLES[1], RESERVED, False],
                                   [TITLES[2], "Install", False]]
    assert shown(page)["restart"] is True


def test_a_task_that_ended_while_its_row_was_not_listed_shows_its_reservation_when_the_row_is_listed_again(page):
    targets = install_all(page)
    show_the_list_again(page, TITLES[1:])
    finish(page, dict.fromkeys(targets, "success"), reserved=[key(title) for title in TITLES])

    show_the_list_again(page)

    assert shown(page)["rows"] == [[title, RESERVED, False] for title in TITLES]
    assert page.errors == []


def test_the_end_of_the_queue_shows_the_reservations_when_the_reports_of_its_tasks_did_not_arrive(page):
    targets = install_all(page)
    page.evaluate("keys => server['/manager/reserved'].reserved = Object.fromEntries(keys.map(key => [key, {kind: 'install', version: '1.0.0'}]))",
                  [key(title) for title in TITLES])

    end(page, dict.fromkeys(targets, "success"), restart_required=True)
    settle(page)

    data = shown(page)
    assert (data["rows"], data["stop"], data["restart"], data["message"], data["reserved"]) == (
        [[title, RESERVED, False] for title in TITLES], False, True, "", RESTART)
    assert page.errors == []


def test_the_end_of_the_queue_shows_the_reservations_when_the_list_was_loaded_again_while_it_ran(page):
    targets = install_all(page)
    show_the_list_again(page)

    finish(page, dict.fromkeys(targets, "success"), reserved=[key(title) for title in TITLES])

    assert shown(page) == {"rows": [[title, RESERVED, False] for title in TITLES], "stop": False, "restart": True,
                           "message": "", "reserved": RESTART}
    assert page.errors == []


def test_a_reservation_of_a_nodepack_that_is_not_in_the_list_still_offers_the_restart(page):
    targets = install_all(page)

    finish(page, {**dict.fromkeys(targets, FAILED), "a row that is not in the list": "success"},
           reserved=["a-nodepack-that-is-not-in-the-list"])

    data = shown(page)
    assert data["rows"] == [[title, "Install", False] for title in TITLES]
    assert data["restart"] is True
    assert page.errors == []


@pytest.mark.parametrize("results, status", [(("success", "success", "success"), "3 actions scheduled"),
                                             (("success", "skip", "skip"), "1 action scheduled")], ids=["three", "one"])
def test_the_status_line_counts_the_actions_that_the_batch_scheduled(page, results, status):
    targets = install_all(page)
    page.evaluate("""() => {
        const status = document.querySelector('.cn-manager-status');
        window.statuses = [];
        new MutationObserver((records) => statuses.push(...records.flatMap((record) => [...record.addedNodes].map((node) => node.textContent)))).observe(status, {childList: true});
    }""")

    finish(page, dict(zip(targets, results)), reserved=[key(title) for title, result in zip(TITLES, results) if result == "success"])

    assert status in page.evaluate("statuses")
    assert page.errors == []


def test_after_a_batch_the_status_line_says_how_many_actions_it_scheduled(page):
    targets = install_all(page)

    finish(page, dict.fromkeys(targets, "success"), reserved=[key(title) for title in TITLES])

    assert page.locator(".cn-manager-status").inner_text().strip() == "3 actions scheduled"
    page.evaluate("""async (module) => {
        const {CustomNodesManager} = await import(module);
        const grid = CustomNodesManager.instance.grid;
        grid.updateCell(grid.getRowItemBy('hash', grid.viewRows[0].hash), 'action');
    }""", EXTENSION + "custom-nodes-manager.js")
    settle(page)
    assert page.locator(".cn-manager-status").inner_text().strip() == "3 actions scheduled"
    assert page.errors == []


def test_after_a_batch_the_selection_bar_offers_the_cancel_of_the_rows_it_scheduled(page):
    targets = install_all(page)

    finish(page, dict.fromkeys(targets, "success"), reserved=[key(title) for title in TITLES])

    bar = page.locator(".cn-manager-selection .cn-selected-buttons")
    assert bar.count() == 1
    assert bar.inner_text().split("\n")[0].strip() == "Selected 3 scheduled"
    assert bar.locator("button[mode='cancel']").count() == 1
    assert page.errors == []


CANCELS = {
    "row": (lambda page: page.locator(".cn-manager-grid .tg-body button[mode='cancel']").first.click()),
    "bar": (lambda page: page.locator(".cn-manager-selection .cn-selected-buttons button[mode='cancel']").click()),
    "unlisted": (lambda page: page.locator(".cn-manager-reserved-unlisted button[mode='cancel']").click()),
}


def a_cancel_route(page, reaches=True):
    page.evaluate("""(reaches) => { server['/manager/reserved/cancel'] = (body) => {
        if(!reaches) throw new TypeError('Failed to fetch');
        delete server['/manager/reserved'].reserved[body.id];
        return {reserved: server['/manager/reserved'].reserved};
    }; }""", reaches)


@pytest.mark.parametrize("cancel", CANCELS)
def test_after_a_cancel_the_status_line_says_the_row_count_again(page, cancel):
    targets = install_all(page)
    reserved = ["an-unlisted-nodepack"] if cancel == "unlisted" else [key(title) for title in TITLES]
    finish(page, dict.fromkeys(targets, "success"), reserved=reserved)
    a_cancel_route(page)
    scheduled = page.locator(".cn-manager-status").inner_text().strip()

    CANCELS[cancel](page)
    settle(page)

    assert [scheduled, page.locator(".cn-manager-status").inner_text().strip()] == ["3 actions scheduled", "3 nodepacks"]
    assert page.errors == []


def test_a_cancel_that_does_not_reach_the_server_leaves_the_status_line_as_it_was(page):
    targets = install_all(page)
    finish(page, dict.fromkeys(targets, "success"), reserved=[key(title) for title in TITLES])
    a_cancel_route(page, reaches=False)

    CANCELS["bar"](page)
    settle(page)

    assert page.locator(".cn-manager-status").inner_text().strip() == "3 actions scheduled"
    assert page.errors == []
