import os
from pathlib import Path

import pytest

from test_grid_highlight_escaping import browser  # noqa: F401 -- fixture

JS = Path(os.environ.get("MANAGER_JS_DIR") or (Path(__file__).resolve().parent.parent / "comfyui_manager" / "js"))
EXTENSION = "http://manager.test/extensions/comfyui-manager-legacy/"

BATCH = "/v2/manager/queue/batch"
REBOOT = "/v2/manager/reboot"
RESULT = "#cm-message-dialog"
# what the stylesheet of ComfyUI does to every link and list of the page (the preflight of Tailwind, in its base layer),
# and a color of an error as its themes define one
RESET = ("@layer base { a { color: inherit; text-decoration: inherit; } ol, ul, menu { list-style: none; } }"
         " :root { --error-text: rgb(255, 68, 68); }")
ERROR_COLOR = "rgb(255, 68, 68)"
TOKENS = (":root { --destructive: rgb(200, 0, 0); --warning: rgb(0, 200, 0); --success: rgb(0, 0, 200); --primary: rgb(200, 200, 0);"
          " --node: rgb(10, 20, 30); --node-header: rgb(40, 50, 60); --input: rgb(70, 80, 90); }")
ROWS = """items => items.map((item, index) => [getComputedStyle(item).backgroundColor, parseFloat(getComputedStyle(item).borderTopLeftRadius) > 0,
    index == 0 || item.getBoundingClientRect().top > items[index - 1].getBoundingClientRect().bottom])"""
BOOT = "/v2/manager/boot_id"
# What the route answers at one start of ComfyUI and at the start after it
FIRST_START, NEXT_START = "0" * 31 + "1", "0" * 31 + "2"
ANSWERS = {
    "/v2/manager/version": "V4.4.3",
    "/v2/manager/share_option": "all",
    "/v2/manager/db_mode": "cache",
    "/v2/manager/channel_url_list": {"list": ["default::https://example.invalid/channel"], "selected": "default"},
    "/v2/manager/policy/update": "stable-comfyui",
    "/v2/manager/notice": "",
    BOOT: FIRST_START,
    BATCH: {"failed": []},
}

SCRIPTS = {
    "api.js": """
        class Api extends EventTarget {
            async fetchApi(path, options) {
                const route = path.split('?')[0];
                const answer = window.answers[route] ?? '';
                window.requested.push({path, method: options?.method ?? 'GET', body: options?.body ? JSON.parse(options.body) : null});
                if(window.unreachable?.includes(route)) {
                    throw new TypeError('Failed to fetch');
                }
                const status = window.statuses?.[route] ?? 200;
                const type = window.contentTypes?.[route] ?? (typeof answer == 'string' ? null : 'application/json');
                return {status, ok: status < 300, statusText: '', headers: new Headers(type ? {'Content-Type': type} : {}),
                        json: async () => answer, text: async () => typeof answer == 'string' ? answer : JSON.stringify(answer)};
            }
            async getNodeDefs() { return {}; }
        }
        export const api = new Api();
    """,
    "app.js": """
        import { ComfyDialog } from './ui.js';
        window.LiteGraph = {registered_node_types: {}};
        export const app = {
            ui: {dialog: new ComfyDialog(), settings: {settingsValues: {}}},
            graph: {_nodes: [], extra: {}},
            registerExtension(extension) { window.extension = extension; },
        };
    """,
    "ui.js": """
        const style = document.createElement('style');
        style.textContent = 'RESET .comfy-modal { display: none; position: fixed; z-index: 100; top: 50%; left: 50%; transform: translate(-50%, -50%); padding: 20px; background: #353535; color: var(--error-text); font-family: monospace; }'
            + ' .comfy-modal p { white-space: pre-line; overflow: auto; }';
        document.head.append(style);

        export function $el(tag, propsOrChildren, children) {
            const [name, ...classes] = tag.split('.');
            const element = document.createElement(name);
            if(classes.length > 0) {
                element.classList.add(...classes);
            }
            if(typeof propsOrChildren == 'string') {
                propsOrChildren = {textContent: propsOrChildren};
            }
            else if(Array.isArray(propsOrChildren) || propsOrChildren instanceof Element) {
                children = propsOrChildren;
                propsOrChildren = {};
            }
            const {parent, $: callback, dataset, style, ...props} = propsOrChildren ?? {};
            Object.assign(element.style, style);
            Object.assign(element.dataset, dataset);
            Object.assign(element, props);
            if(children) {
                element.append(...[children].flat());
            }
            parent?.append(element);
            callback?.(element);
            return element;
        }

        export class ComfyDialog {
            constructor() {
                this.element = $el('div.comfy-modal', {parent: document.body}, [
                    $el('div.comfy-modal-content', [
                        $el('p', {$: (p) => (this.textElement = p)}),
                        $el('button', {type: 'button', textContent: 'Close', onclick: () => this.close()}),
                    ]),
                ]);
            }

            close() {
                this.element.style.display = 'none';
            }

            show(html) {
                if(typeof html == 'string') this.textElement.innerHTML = html;
                else this.textElement.replaceChildren(...(Array.isArray(html) ? html : [html]));
                this.element.style.display = 'flex';
            }
        }
    """.replace("RESET", RESET),
}

UPDATED = {"msg": "success", "title": "ComfyUI-TechsToolz", "url": "https://verify.invalid/packs/ComfyUI-TechsToolz"}
UP_TO_DATE = {"msg": "skip", "title": "ComfyUI-CyberUtils", "url": "https://verify.invalid/packs/ComfyUI-CyberUtils"}
COMFYUI_FAILED = "No version tag of ComfyUI was found"
FAILED = {"msg": "An error occurred while updating 'comfyui-manager'.", "title": "ComfyUI-Manager",
          "url": "https://github.com/Comfy-Org/ComfyUI-Manager"}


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
    page.add_init_script("""
        window.errors = [];
        addEventListener('error', (event) => errors.push(String(event.error ?? event.message)));
        addEventListener('unhandledrejection', (event) => errors.push(String(event.reason)));
    """)
    page.goto("http://manager.test/")
    yield page
    page.close()


def open_menu(page, electron=False):
    page.evaluate("""async ({module, answers, electron}) => {
        if(electron) {
            window.restarts = 0;
            window.electronAPI = {restartApp() { window.restarts++; }};
        }
        window.requested = [];
        window.answers = answers;
        await import(module);
        window.extension.commands.find((command) => command.id == 'Comfy.Manager.Menu.ToggleVisibility').function();
    }""", {"module": EXTENSION + "comfyui-manager.js", "answers": ANSWERS, "electron": electron})


def sent_batch(page):
    batches = page.evaluate("requested.filter((request) => request.path == '%s').map((request) => request.body)" % BATCH)
    assert len(batches) == 1
    return batches[0]


def report(page, detail):
    page.evaluate("""async (detail) => {
        const { api } = await import('/scripts/api.js');
        api.dispatchEvent(new CustomEvent('cm-queue-status', {detail}));
    }""", detail)


def finish(page, nodepack_result):
    batch_id = sent_batch(page).get("batch_id")
    total = len(nodepack_result)
    for done, target in enumerate(nodepack_result, 1):
        report(page, {"status": "in_progress", "target": target, "batch_id": batch_id, "ui_target": "main",
                      "total_count": total, "done_count": done})
    report(page, {"status": "batch-done", "nodepack_result": nodepack_result, "model_result": {},
                  "total_count": total, "done_count": total, "batch_id": batch_id, "remaining_batch_count": 1})
    report(page, {"status": "all-done"})


def result(page):
    page.wait_for_function("errors.length > 0 || document.querySelector('%s')" % RESULT, timeout=5000)
    assert page.evaluate("errors") == []
    box = page.locator(RESULT)
    return box.inner_text(), box.locator("li > :first-child").all_inner_texts()


def kind(page):
    return page.locator(RESULT).evaluate("box => [...box.classList].find((name) => /^cm-message-(error|warning|done|info)$/.test(name))")


def restart_buttons(page):
    return page.locator(RESULT).get_by_role("button", name="Restart", exact=True)


def test_update_all_shows_what_was_updated_and_restarts_comfyui(page):
    open_menu(page)
    page.get_by_role("button", name="Update All", exact=True).click()

    batch = sent_batch(page)
    assert batch["update_comfyui"] is True
    assert batch["update_all"] == "cache"
    assert batch.get("batch_id")

    finish(page, {"comfyui-techstoolz": UPDATED, "comfyui-cyberutils": UP_TO_DATE, "comfyui-manager": FAILED,
                  "comfyui": "success-stable-v0.3.60"})
    text, items = result(page)
    assert "Restart ComfyUI to apply the updates." in text
    assert "ComfyUI was updated to v0.3.60." in text
    assert page.locator(RESULT + " h3 > span:first-child").all_inner_texts() == ["Not updated", "Updated"]
    assert page.locator(RESULT + " h3 .cm-message-count").all_inner_texts() == ["1", "1"]
    assert items == ["ComfyUI-Manager", "ComfyUI-TechsToolz"]
    assert kind(page) == "cm-message-warning"
    assert page.locator(RESULT + " .cm-message-reason").all_inner_texts() == [FAILED["msg"]]

    restart_buttons(page).click()
    page.get_by_text("Are you sure you'd like to reboot the server?").wait_for()
    page.get_by_role("button", name="Confirm").click()
    page.wait_for_function("requested.some((request) => request.method == 'POST' && request.path == '%s')" % REBOOT)


def test_update_all_says_when_everything_is_up_to_date(page):
    open_menu(page)
    page.get_by_role("button", name="Update All", exact=True).click()

    finish(page, {"comfyui-cyberutils": UP_TO_DATE, "comfyui": "skip"})
    text, items = result(page)
    assert "You are already up to date." in text
    assert "ComfyUI is already up to date." not in text
    assert items == []
    assert kind(page) == "cm-message-info"
    assert restart_buttons(page).count() == 0


@pytest.mark.parametrize("button, update_all", [("Update ComfyUI", None), ("Update All", "cache")], ids=["update-comfyui", "update-all"])
def test_the_result_is_titled_with_the_button_that_was_clicked(page, button, update_all):
    open_menu(page)
    page.get_by_role("button", name=button, exact=True).click()

    batch = sent_batch(page)
    assert batch["update_comfyui"] is True
    assert batch.get("update_all") == update_all

    finish(page, {"comfyui": "success-nightly"})
    text, _ = result(page)
    assert "ComfyUI was updated to the latest nightly version." in text
    assert page.locator(RESULT + " h2").inner_text() == button


def test_a_nodepack_of_the_result_is_a_link_to_its_repository_or_its_id(page):
    url = "https://example.test/guide?q=O'Reilly&lang=en"
    closing = "https://example.test/x' onmouseover='window.__probe=1"
    open_menu(page)
    page.get_by_role("button", name="Update All", exact=True).click()

    finish(page, {"pack-link": {"msg": "success", "title": "Guide <draft> & notes", "url": url},
                  "Pack <draft>": {"msg": "success"},
                  "pack-script": {"msg": "failed", "title": "Script", "url": "javascript:alert(1)"},
                  "pack-untitled": {"msg": "success", "url": "https://example.test/untitled"},
                  "pack-failed": {"msg": "failed", "title": "Failed Pack", "url": closing},
                  "pack-plain": {"msg": "failed"}})
    _, items = result(page)
    assert items == ["Script", "Failed Pack", "pack-plain", "Guide <draft> & notes", "Pack <draft>", "pack-untitled"]

    links = page.locator(RESULT + " li a")
    assert links.all_inner_texts() == ["Failed Pack", "Guide <draft> & notes", "pack-untitled"]
    assert [link.get_attribute("href") for link in links.all()] == [closing, url, "https://example.test/untitled"]
    assert {link.get_attribute("target") for link in links.all()} == {"_blank"}
    assert {link.get_attribute("rel") for link in links.all()} == {"noopener noreferrer"}
    assert {name for link in links.all() for name in link.evaluate("node => node.getAttributeNames()")} == {"href", "target", "rel"}
    assert page.locator(RESULT + " draft").count() == 0


def test_a_link_and_a_list_of_the_result_look_like_one_under_the_stylesheet_of_comfyui(page):
    page.add_style_tag(content=TOKENS)
    open_menu(page)
    page.get_by_role("button", name="Update All", exact=True).click()

    finish(page, {"comfyui-techstoolz": UPDATED, "comfyui-manager": FAILED})
    result(page)
    assert page.locator(RESULT + " li a").evaluate_all("links => links.map((link) => getComputedStyle(link).textDecorationLine)") == ["underline"] * 2
    assert page.locator(RESULT + " li").evaluate_all(ROWS) == [["rgb(70, 80, 90)", True, True]] * 2


def test_a_failed_update_of_comfyui_alone_asks_for_no_restart(page):
    open_menu(page)
    page.get_by_role("button", name="Update All", exact=True).click()

    finish(page, {"comfyui-cyberutils": UP_TO_DATE, "comfyui": COMFYUI_FAILED})
    text, items = result(page)
    assert "You are already up to date." not in text
    assert "Restart ComfyUI to apply the updates." not in text
    assert items == ["ComfyUI"]
    assert kind(page) == "cm-message-error"
    assert restart_buttons(page).count() == 0


def test_a_failed_update_of_comfyui_says_why(page):
    open_menu(page)
    page.get_by_role("button", name="Update All", exact=True).click()

    finish(page, {"comfyui": COMFYUI_FAILED, "comfyui-cyberutils": UP_TO_DATE})
    result(page)
    assert page.locator(RESULT + " li").evaluate_all("items => items.map((item) => item.innerText.split('\\n'))") == [
        ["ComfyUI", COMFYUI_FAILED]]


def test_what_failed_is_a_list_of_its_own_and_no_text_is_in_the_color_of_an_error(page):
    open_menu(page)
    page.get_by_role("button", name="Update All", exact=True).click()

    finish(page, {"comfyui": COMFYUI_FAILED, "comfyui-techstoolz": UPDATED, "comfyui-manager": FAILED})
    result(page)
    lists = page.locator(RESULT + " .cm-message-list").evaluate_all("""lists => lists.map((list) => [
        [...list.classList].find((name) => name != 'cm-message-list'), list.querySelector('h3 > span').innerText,
        [...list.querySelectorAll('li > :first-child')].map((name) => name.innerText)])""")
    assert lists == [["cm-message-error", "Not updated", ["ComfyUI", FAILED["title"]]], ["cm-message-done", "Updated", [UPDATED["title"]]]]
    colors = page.locator(RESULT).evaluate("""box => [...box.querySelectorAll('*')]
        .filter((element) => element.childElementCount == 0 && element.textContent.trim())
        .map((element) => getComputedStyle(element).color)""")
    assert ERROR_COLOR not in colors


def test_an_update_of_comfyui_alone_asks_for_a_restart(page):
    open_menu(page)
    page.get_by_role("button", name="Update All", exact=True).click()

    finish(page, {"comfyui": "success-nightly", "comfyui-cyberutils": UP_TO_DATE})
    text, items = result(page)
    assert "ComfyUI was updated to the latest nightly version." in text
    assert "Restart ComfyUI to apply the updates." in text
    assert items == []
    assert kind(page) == "cm-message-done"
    assert restart_buttons(page).count() == 1


@pytest.mark.parametrize("nodepack_result, asked", [
    ({"comfyui": "skip", "comfyui-techstoolz": UPDATED}, True),
    ({"comfyui": COMFYUI_FAILED, "comfyui-manager": FAILED}, False),
], ids=["updated", "nothing-updated"])
def test_the_page_asks_to_be_loaded_again_after_a_restart_only_when_something_was_updated(page, nodepack_result, asked):
    open_menu(page)
    page.get_by_role("button", name="Update All", exact=True).click()

    finish(page, nodepack_result)
    result(page)
    page.evaluate("""async ([route, start]) => {
        const { api } = await import('/scripts/api.js');
        window.answers[route] = start;
        api.dispatchEvent(new CustomEvent('reconnected'));
    }""", [BOOT, NEXT_START])
    page.wait_for_timeout(300)
    assert page.get_by_text("you need to refresh the browser").count() == (1 if asked else 0)


def test_the_result_does_not_take_the_focus(page):
    open_menu(page)
    page.evaluate("document.body.insertAdjacentHTML('afterbegin', '<textarea id=\"prompt\"></textarea>')")
    page.get_by_role("button", name="Update All", exact=True).click()
    page.locator("#prompt").focus()

    finish(page, {"comfyui-techstoolz": UPDATED})
    result(page)
    page.keyboard.type("a cat")
    assert page.locator("#prompt").input_value() == "a cat"


def test_a_failed_nodepack_is_listed_with_what_happened_to_comfyui(page):
    open_menu(page)
    page.get_by_role("button", name="Update All", exact=True).click()

    finish(page, {"comfyui": "skip", "comfyui-manager": FAILED, "comfyui-cyberutils": UP_TO_DATE})
    text, items = result(page)
    assert "ComfyUI is already up to date." in text
    assert "Not updated" in text
    assert "You are already up to date." not in text
    assert items == ["ComfyUI-Manager"]
    assert kind(page) == "cm-message-error"
    assert restart_buttons(page).count() == 0


def test_the_x_of_the_frame_and_close_take_the_result_away(page):
    open_menu(page)
    page.get_by_role("button", name="Update All", exact=True).click()
    finish(page, {"comfyui-techstoolz": UPDATED})
    result(page)
    page.locator(RESULT).get_by_label("Close").click()
    assert page.locator(RESULT).count() == 0

    page.get_by_role("button", name="Update All", exact=True).click()
    page.wait_for_function("requested.filter((request) => request.path == '%s').length == 2" % BATCH)
    batch_id = page.evaluate("requested.filter((request) => request.path == '%s')[1].body.batch_id" % BATCH)
    report(page, {"status": "batch-done", "nodepack_result": {"comfyui-cyberutils": UP_TO_DATE}, "model_result": {},
                  "batch_id": batch_id, "remaining_batch_count": 0})
    page.get_by_text("You are already up to date.").wait_for()
    assert page.locator(RESULT).count() == 1
    assert page.locator(RESULT + " li").count() == 0

    page.locator(RESULT).get_by_text("Close", exact=True).click()
    assert page.locator(RESULT).count() == 0


@pytest.mark.parametrize("nodepack_result, shown, items, restart", [
    ({"comfyui-techstoolz": UPDATED, "comfyui-cyberutils": UP_TO_DATE},
     "Restart ComfyUI to apply the updates.", ["ComfyUI-TechsToolz"], True),
    ({"comfyui-cyberutils": UP_TO_DATE}, "You are already up to date.", [], False),
    ({"comfyui-manager": FAILED}, "Not updated", ["ComfyUI-Manager"], False),
], ids=["updated", "up-to-date", "failed"])
def test_the_electron_button_shows_a_result_without_comfyui(page, nodepack_result, shown, items, restart):
    open_menu(page, electron=True)
    page.get_by_role("button", name="Update All Nodepacks", exact=True).click()

    batch = sent_batch(page)
    assert "update_comfyui" not in batch
    assert batch["update_all"] == "cache"

    finish(page, nodepack_result)
    text, listed = result(page)
    assert shown in text
    assert "ComfyUI was updated" not in text
    assert "ComfyUI is already up to date" not in text
    assert listed == items
    assert restart_buttons(page).count() == (1 if restart else 0)

    if restart:
        restart_buttons(page).click()
        page.wait_for_function("window.restarts == 1")
        assert page.evaluate("errors") == []
        page.locator(RESULT).wait_for(state="detached")
        page.locator("#cm-manager-dialog").wait_for(state="hidden")


def test_the_end_of_another_batch_is_not_shown(page):
    open_menu(page)
    page.get_by_role("button", name="Update All", exact=True).click()

    report(page, {"status": "batch-done", "batch_id": "another-batch", "model_result": {}, "remaining_batch_count": 2,
                  "nodepack_result": {"foreign-pack": {"msg": "success", "title": "Foreign Pack"}}})
    assert page.locator(RESULT).count() == 0

    finish(page, {"comfyui-techstoolz": UPDATED, "comfyui": "skip"})
    text, items = result(page)
    assert "ComfyUI is already up to date." in text
    assert items == ["ComfyUI-TechsToolz"]
