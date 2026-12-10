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
RESTART = "To apply the installed/updated/disabled/enabled custom node, please restart ComfyUI. And refresh browser."

SCRIPTS = {
    "api.js": """
        class Api extends EventTarget {
            async getNodeDefs() { return {}; }
            async fetchApi(route, options) {
                const path = route.split('?')[0];
                requested.push({path, method: options?.method ?? 'GET', body: options?.body ? JSON.parse(options.body) : null});
                const answer = server[path];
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
            element.append(...(children ?? []));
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


def finish(page, results, changed=()):
    asks = {target: result == "success" or target in changed for target, result in results.items()}
    for done, target in enumerate(results):
        report(page, {"status": "in_progress", "target": target, "ui_target": "nodepack_manager",
                      "restart_required": asks[target], "total_count": len(results), "done_count": done})
    end(page, results, any(asks.values()))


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
        };
    }""")


def show_the_list_again(page, titles=TITLES):
    page.evaluate("""async ({module, packs}) => {
        server['/customnode/getlist'].node_packs = Object.fromEntries(packs.map(pack => [pack.id, pack]));
        const {CustomNodesManager} = await import(module);
        CustomNodesManager.instance.show(CustomNodesManager.ShowMode.NORMAL);
    }""", {"module": EXTENSION + "custom-nodes-manager.js", "packs": [pack(title) for title in titles]})
    page.wait_for_function("document.querySelector('.cn-manager-status').textContent == '%d custom nodes'" % len(titles))


@pytest.mark.parametrize("result, row, restart", [("success", "Restart Required", True), ("skip", "Install", False),
                                                  (FAILED, "Install", False)], ids=["success", "skip", "failed"])
def test_a_row_asks_for_a_restart_only_when_its_task_succeeded(page, result, row, restart):
    targets = install_all(page)

    finish(page, dict.fromkeys(targets, result))

    data = shown(page)
    assert {key: data[key] for key in ("rows", "stop", "restart")} == {
        "rows": [[title, row, False] for title in TITLES], "stop": False, "restart": restart}
    assert page.errors == []


def test_a_batch_whose_every_task_failed_shows_the_errors_and_asks_for_no_restart(page):
    targets = install_all(page)

    finish(page, dict.fromkeys(targets, FAILED))

    assert shown(page)["message"] == (FAILED + "\n") * len(TITLES)
    assert shown(page)["restart"] is False
    assert page.errors == []


def test_a_batch_with_one_success_asks_for_a_restart_for_that_row_only(page):
    targets = install_all(page)

    finish(page, {targets[0]: FAILED, targets[1]: "success", targets[2]: FAILED})

    assert shown(page) == {"rows": [[TITLES[0], "Install", False], [TITLES[1], "Restart Required", False],
                                    [TITLES[2], "Install", False]], "stop": False, "restart": True, "message": RESTART}
    assert page.errors == []


def test_the_rows_of_the_tasks_that_succeeded_keep_their_mark_when_the_list_is_shown_again(page):
    targets = install_all(page)
    finish(page, {targets[0]: FAILED, targets[1]: "success", targets[2]: "skip"})

    show_the_list_again(page)

    assert shown(page)["rows"] == [[TITLES[0], "Install", False], [TITLES[1], "Restart Required", False],
                                   [TITLES[2], "Install", False]]
    assert page.errors == []


def test_a_task_that_ended_while_its_row_was_not_listed_has_its_mark_when_the_row_is_listed_again(page):
    targets = install_all(page)
    show_the_list_again(page, TITLES[1:])
    finish(page, dict.fromkeys(targets, "success"))

    show_the_list_again(page)

    assert shown(page)["rows"] == [[title, "Restart Required", False] for title in TITLES]
    assert page.errors == []


def test_a_failed_task_that_changed_its_nodepack_asks_for_a_restart(page):
    targets = install_all(page)

    finish(page, {targets[0]: FAILED, targets[1]: FAILED, targets[2]: FAILED}, changed=targets[:1])

    assert shown(page) == {"rows": [[TITLES[0], "Restart Required", False], [TITLES[1], "Install", False],
                                    [TITLES[2], "Install", False]], "stop": False, "restart": True, "message": RESTART}
    assert page.errors == []


def test_the_end_of_the_queue_asks_for_a_restart_when_the_reports_of_its_tasks_did_not_arrive(page):
    targets = install_all(page)

    end(page, dict.fromkeys(targets, "success"), restart_required=True)

    data = shown(page)
    assert (data["stop"], data["restart"], data["message"]) == (False, True, RESTART)
    assert page.errors == []


def test_the_end_of_the_queue_asks_for_a_restart_when_the_list_was_loaded_again_while_it_ran(page):
    targets = install_all(page)
    show_the_list_again(page)

    finish(page, dict.fromkeys(targets, "success"))

    assert shown(page) == {"rows": [[title, "Restart Required", False] for title in TITLES], "stop": False, "restart": True,
                           "message": RESTART}
    assert page.errors == []


def test_a_task_of_a_row_that_is_not_in_the_list_still_asks_for_a_restart_at_the_end(page):
    targets = install_all(page)

    finish(page, {**dict.fromkeys(targets, FAILED), "a row that is not in the list": "success"})

    data = shown(page)
    assert data["rows"] == [[title, "Install", False] for title in TITLES]
    assert data["restart"] is True
    assert page.errors == []
