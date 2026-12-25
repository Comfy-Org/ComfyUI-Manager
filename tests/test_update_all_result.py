import os
from pathlib import Path

import pytest


JS = Path(os.environ.get("MANAGER_JS_DIR") or (Path(__file__).resolve().parent.parent / "js"))
EXTENSION = "http://manager.test/extensions/comfyui-manager/"

UPDATE_COMFYUI = "/manager/queue/update_comfyui"
UPDATE_ALL = "/manager/queue/update_all"
START = "/manager/queue/start"
REBOOT = "/manager/reboot"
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
BOOT = "/manager/boot_id"
# What the route answers at one start of ComfyUI and at the start after it
FIRST_START, NEXT_START = "0" * 31 + "1", "0" * 31 + "2"
RESERVED = "/manager/reserved"
CANCEL = "/manager/reserved/cancel"
NOTHING_RESERVED = {"reserved": {}, "last_result": {}, "last_applied_at": None}
RESTART = "Restart ComfyUI to carry out the scheduled actions."
ANSWERS = {
    BOOT: FIRST_START,
    "/manager/db_mode": "cache",
    "/manager/channel_url_list": {"list": ["default::https://example.invalid/channel"], "selected": "default"},
    RESERVED: NOTHING_RESERVED,
}

STAND_INS = {
    "scripts/api.js": """
        class Api extends EventTarget {
            async fetchApi(path, options) {
                const route = path.split('?')[0];
                const answer = window.answers[route] ?? '';
                const request = {path, method: options?.method ?? 'GET', body: options?.body ? JSON.parse(options.body) : null};
                window.requested.push(request);
                window.onRequest?.(request);
                if(window.failing?.includes(route)) {
                    throw new TypeError('Failed to fetch');
                }
                const status = window.statuses?.[route] ?? 200;
                const text = typeof answer == 'string' ? answer : JSON.stringify(answer);
                const type = window.contentTypes?.[route] ?? (typeof answer == 'string' ? null : 'application/json');
                return {status, ok: status < 300, statusText: '', headers: new Headers(type ? {'Content-Type': type} : {}),
                        json: async () => window.unreadable?.includes(route) ? JSON.parse(text) : answer, text: async () => text};
            }
            async getNodeDefs() { return {}; }
        }
        export const api = new Api();
    """,
    "scripts/app.js": """
        import { ComfyDialog } from './ui.js';
        export const app = {
            ui: {dialog: new ComfyDialog(), settings: {settingsValues: {}}},
            graph: {_nodes: [], extra: {}},
            registerExtension(extension) { window.extension = extension; },
        };
    """,
    "scripts/ui.js": """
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
                if(typeof html == 'string') {
                    this.textElement.innerHTML = html;
                }
                else {
                    this.textElement.replaceChildren(html);
                }
                this.element.style.display = 'flex';
            }
        }
    """.replace("RESET", RESET),
    "extensions/core/groupNode.js": """
        export class GroupNodeConfig { async registerType() {} }
        export class GroupNodeHandler {}
    """,
}

UPDATED = {"msg": "success", "title": "ComfyUI-TechsToolz", "url": "https://verify.invalid/packs/ComfyUI-TechsToolz"}
UP_TO_DATE = {"msg": "skip", "title": "ComfyUI-CyberUtils", "url": "https://verify.invalid/packs/ComfyUI-CyberUtils"}
COMFYUI_FAILED = "No version tag of ComfyUI was found"
FAILED = {"msg": "An error occurred while updating 'comfyui-glitchkit'.", "title": "ComfyUI-GlitchKit",
          "url": "https://verify.invalid/packs/ComfyUI-GlitchKit"}


@pytest.fixture
def page(browser):
    page = browser.new_page()

    def route(request):
        url = request.request.url
        name = url.rsplit("/", 1)[-1]
        stand_in = url.removeprefix("http://manager.test/")
        if url == "http://manager.test/":
            request.fulfill(body="<body></body>", content_type="text/html")
        elif url.startswith(EXTENSION) and (JS / name).is_file():
            request.fulfill(path=str(JS / name), content_type="text/css" if name.endswith(".css") else "text/javascript")
        elif stand_in in STAND_INS:
            request.fulfill(body=STAND_INS[stand_in], content_type="text/javascript")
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


def open_menu(page, electron=False, answers=ANSWERS):
    page.evaluate("""async ({module, answers, electron}) => {
        if(electron) {
            window.restarts = 0;
            window.electronAPI = {restartApp() { window.restarts++; }};
        }
        window.requested = [];
        window.answers = answers;
        await import(module);
        window.extension.commands.find((command) => command.id == 'Comfy.Manager.Menu.ToggleVisibility').function();
    }""", {"module": EXTENSION + "comfyui-manager.js", "answers": answers, "electron": electron})


def queue_requests(page):
    page.wait_for_function("requested.some((request) => request.path == '%s')" % START)
    return page.evaluate("requested.filter((request) => request.path.startsWith('/manager/queue/'))"
                         ".map((request) => [request.method, request.path, request.body])")


def report(page, detail):
    page.evaluate("""async (detail) => {
        const { api } = await import('/scripts/api.js');
        api.dispatchEvent(new CustomEvent('cm-queue-status', {detail}));
    }""", detail)


def finish(page, nodepack_result, restart_required=False):
    total = len(nodepack_result)
    for done, target in enumerate(nodepack_result):
        report(page, {"status": "in_progress", "target": target, "ui_target": "main",
                      "total_count": total, "done_count": done})
    report(page, {"status": "done", "nodepack_result": nodepack_result, "model_result": {}, "restart_required": restart_required,
                  "total_count": total, "done_count": total})


def result(page):
    page.wait_for_function("errors.length > 0 || document.querySelector('%s')" % RESULT, timeout=5000)
    assert page.evaluate("errors") == []
    box = page.locator(RESULT)
    return box.inner_text(), box.locator("li > :first-child").all_inner_texts()


def kind(page):
    return page.locator(RESULT).evaluate("box => [...box.classList].find((name) => /^cm-message-(error|warning|done|info)$/.test(name))")


def restart_buttons(page):
    return page.locator(RESULT).get_by_role("button", name="Restart", exact=True)


def test_update_all_shows_what_it_reserved_with_comfyui(page):
    open_menu(page)
    page.get_by_role("button", name="Update All", exact=True).click()

    assert queue_requests(page) == [["POST", UPDATE_COMFYUI, None], ["POST", UPDATE_ALL, {"mode": "cache"}], ["POST", START, None]]

    finish(page, {"comfyui": "success", "comfyui-techstoolz": UPDATED, "comfyui-cyberutils": UP_TO_DATE,
                  "comfyui-glitchkit": FAILED})
    text, items = result(page)
    assert RESTART in text
    assert "The update of ComfyUI is scheduled." in text
    assert page.locator(RESULT + " h3 > span:first-child").all_inner_texts() == ["Not updated", "Update scheduled"]
    assert page.locator(RESULT + " h3 .cm-message-count").all_inner_texts() == ["1", "1"]
    assert items == ["ComfyUI-GlitchKit", "ComfyUI-TechsToolz"]
    assert kind(page) == "cm-message-warning"
    assert page.locator(RESULT + " .cm-message-reason").all_inner_texts() == [FAILED["msg"]]

    restart_buttons(page).click()
    page.get_by_text("Are you sure you'd like to reboot the server?").wait_for()
    page.get_by_role("button", name="Confirm").click()
    page.wait_for_function("requested.some((request) => request.method == 'POST' && request.path == '%s')" % REBOOT)


def test_a_nodepack_of_the_result_is_a_link_to_its_repository_or_its_id(page):
    url = "https://example.test/guide?q=O'Reilly&lang=en"
    closing = "https://example.test/x' onmouseover='window.__probe=1"
    open_menu(page)
    page.get_by_role("button", name="Update All", exact=True).click()
    queue_requests(page)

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
    queue_requests(page)

    finish(page, {"comfyui-techstoolz": UPDATED, "comfyui-glitchkit": FAILED})
    result(page)
    assert page.locator(RESULT + " li a").evaluate_all("links => links.map((link) => getComputedStyle(link).textDecorationLine)") == ["underline"] * 2
    assert page.locator(RESULT + " li").evaluate_all(ROWS) == [["rgb(70, 80, 90)", True, True]] * 2


@pytest.mark.parametrize("button, requests", [
    ("Update ComfyUI", [["POST", UPDATE_COMFYUI, None], ["POST", START, None]]),
    ("Update All", [["POST", UPDATE_COMFYUI, None], ["POST", UPDATE_ALL, {"mode": "cache"}], ["POST", START, None]]),
], ids=["update-comfyui", "update-all"])
def test_the_result_is_titled_with_the_button_that_was_clicked(page, button, requests):
    open_menu(page)
    page.get_by_role("button", name=button, exact=True).click()
    assert queue_requests(page) == requests

    finish(page, {"comfyui": "success"})
    text, _ = result(page)
    assert "The update of ComfyUI is scheduled." in text
    assert page.locator(RESULT + " h2").inner_text() == button




def test_a_failed_update_of_comfyui_alone_asks_for_no_restart(page):
    open_menu(page)
    page.get_by_role("button", name="Update All", exact=True).click()
    queue_requests(page)

    finish(page, {"comfyui": COMFYUI_FAILED, "comfyui-cyberutils": UP_TO_DATE})
    text, items = result(page)
    assert "You are already up to date." not in text
    assert RESTART not in text
    assert items == ["ComfyUI"]
    assert kind(page) == "cm-message-error"
    assert restart_buttons(page).count() == 0


def test_a_failed_update_of_comfyui_says_why(page):
    open_menu(page)
    page.get_by_role("button", name="Update All", exact=True).click()
    queue_requests(page)

    finish(page, {"comfyui": COMFYUI_FAILED, "comfyui-cyberutils": UP_TO_DATE})
    result(page)
    assert page.locator(RESULT + " li").evaluate_all("items => items.map((item) => item.innerText.split('\\n'))") == [
        ["ComfyUI", COMFYUI_FAILED]]


def test_what_failed_is_a_list_of_its_own_and_no_text_is_in_the_color_of_an_error(page):
    open_menu(page)
    page.get_by_role("button", name="Update All", exact=True).click()
    queue_requests(page)

    finish(page, {"comfyui": COMFYUI_FAILED, "comfyui-techstoolz": UPDATED, "comfyui-glitchkit": FAILED})
    result(page)
    lists = page.locator(RESULT + " .cm-message-list").evaluate_all("""lists => lists.map((list) => [
        [...list.classList].find((name) => name != 'cm-message-list'), list.querySelector('h3 > span').innerText,
        [...list.querySelectorAll('li > :first-child')].map((name) => name.innerText)])""")
    assert lists == [["cm-message-error", "Not updated", ["ComfyUI", FAILED["title"]]], ["cm-message-done", "Update scheduled", [UPDATED["title"]]]]
    colors = page.locator(RESULT).evaluate("""box => [...box.querySelectorAll('*')]
        .filter((element) => element.childElementCount == 0 && element.textContent.trim())
        .map((element) => getComputedStyle(element).color)""")
    assert ERROR_COLOR not in colors


def test_a_reserved_update_of_comfyui_alone_asks_for_a_restart(page):
    open_menu(page)
    page.get_by_role("button", name="Update All", exact=True).click()
    queue_requests(page)

    finish(page, {"comfyui": "success", "comfyui-cyberutils": UP_TO_DATE}, restart_required=True)
    text, items = result(page)
    assert "The update of ComfyUI is scheduled." in text
    assert RESTART in text
    assert items == []
    assert kind(page) == "cm-message-done"
    assert restart_buttons(page).count() == 1


@pytest.mark.parametrize("nodepack_result, asked", [
    ({"comfyui": "success", "comfyui-techstoolz": UPDATED}, True),
    ({"comfyui": COMFYUI_FAILED, "comfyui-glitchkit": FAILED}, False),
], ids=["updated", "nothing-updated"])
def test_the_page_asks_to_be_loaded_again_after_a_restart_only_when_something_was_updated(page, nodepack_result, asked):
    open_menu(page)
    page.get_by_role("button", name="Update All", exact=True).click()
    queue_requests(page)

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
    queue_requests(page)
    page.locator("#prompt").focus()

    finish(page, {"comfyui-techstoolz": UPDATED})
    result(page)
    page.keyboard.type("a cat")
    assert page.locator("#prompt").input_value() == "a cat"


def test_a_failed_nodepack_is_listed_with_what_happened_to_comfyui(page):
    open_menu(page)
    page.get_by_role("button", name="Update All", exact=True).click()
    queue_requests(page)

    finish(page, {"comfyui": "success", "comfyui-glitchkit": FAILED, "comfyui-cyberutils": UP_TO_DATE}, restart_required=True)
    text, items = result(page)
    assert "The update of ComfyUI is scheduled." in text
    assert "Not updated" in text
    assert "You are already up to date." not in text
    assert items == ["ComfyUI-GlitchKit"]
    assert kind(page) == "cm-message-warning"
    assert restart_buttons(page).count() == 1


def test_the_x_of_the_frame_and_close_take_the_result_away(page):
    open_menu(page)
    page.get_by_role("button", name="Update All", exact=True).click()
    queue_requests(page)
    finish(page, {"comfyui": "success", "comfyui-techstoolz": UPDATED}, restart_required=True)
    result(page)
    page.locator(RESULT).get_by_label("Close").click()
    assert page.locator(RESULT).count() == 0

    page.get_by_role("button", name="Update All", exact=True).click()
    page.wait_for_function("requested.filter((request) => request.path == '%s').length == 2" % START)
    finish(page, {"comfyui-cyberutils": UP_TO_DATE})
    page.get_by_text("You are already up to date.").wait_for()
    assert page.locator(RESULT).count() == 1
    assert page.locator(RESULT + " li").count() == 0

    page.locator(RESULT).get_by_text("Close", exact=True).click()
    assert page.locator(RESULT).count() == 0


@pytest.mark.parametrize("nodepack_result, shown, items, restart, shown_as", [
    ({"comfyui-techstoolz": UPDATED, "comfyui-cyberutils": UP_TO_DATE},
     RESTART, ["ComfyUI-TechsToolz"], True, "cm-message-done"),
    ({"comfyui-cyberutils": UP_TO_DATE}, "You are already up to date.", [], False, "cm-message-info"),
    ({"comfyui-glitchkit": FAILED, "comfyui-cyberutils": UP_TO_DATE},
     "Not updated", ["ComfyUI-GlitchKit"], False, "cm-message-error"),
], ids=["updated", "up-to-date", "failed"])
def test_the_electron_button_shows_a_result_without_comfyui(page, nodepack_result, shown, items, restart, shown_as):
    open_menu(page, electron=True)
    page.get_by_role("button", name="Update All Nodepacks", exact=True).click()

    assert queue_requests(page) == [["POST", UPDATE_ALL, {"mode": "cache"}], ["POST", START, None]]

    finish(page, nodepack_result)
    text, listed = result(page)
    assert shown in text
    assert "The update of ComfyUI" not in text
    assert listed == items
    assert kind(page) == shown_as
    assert restart_buttons(page).count() == (1 if restart else 0)

    if restart:
        restart_buttons(page).click()
        page.wait_for_function("window.restarts == 1")
        assert page.evaluate("errors") == []
        page.locator(RESULT).wait_for(state="detached")
        page.locator("#cm-manager-dialog").wait_for(state="hidden")


def reserved(page, comfyui):
    page.evaluate("(answer) => { window.answers['%s'] = answer; }" % RESERVED,
                  {**NOTHING_RESERVED, "reserved": {} if comfyui is None else {"/comfyui": comfyui}})


def comfyui_buttons(page):
    texts = page.locator("button.cm-button").all_inner_texts()
    return texts[texts.index("Update All") + 1:][:2]


def test_update_comfyui_is_reserved_and_its_button_cancels_it_also_after_a_reload(page):
    open_menu(page)
    page.get_by_role("button", name="Update ComfyUI", exact=True).click()
    assert queue_requests(page) == [["POST", UPDATE_COMFYUI, None], ["POST", START, None]]

    reserved(page, {"kind": "update-comfyui", "version": None})
    finish(page, {"comfyui": "success"})
    text, _ = result(page)
    assert RESTART in text
    assert "The update of ComfyUI is scheduled." in text
    page.get_by_role("button", name="Cancel ComfyUI update", exact=True).wait_for()

    page.reload()
    open_menu(page, answers={**ANSWERS, RESERVED: {**NOTHING_RESERVED, "reserved": {"/comfyui": {"kind": "update-comfyui", "version": None}}}})
    page.get_by_role("button", name="Cancel ComfyUI update", exact=True).wait_for()
    assert comfyui_buttons(page) == ["Cancel ComfyUI update", "Switch ComfyUI"]

    reserved(page, None)
    page.get_by_role("button", name="Cancel ComfyUI update", exact=True).click()
    page.get_by_role("button", name="Update ComfyUI", exact=True).wait_for()
    assert page.evaluate("requested.filter((request) => request.path == '%s').map((request) => [request.method, request.body])" % CANCEL) == [
        ["POST", {"id": "/comfyui"}]]
    assert page.evaluate("errors") == []


def test_a_reserved_switch_of_comfyui_reads_as_its_cancel_and_update_all_leaves_it_reserved(page):
    open_menu(page, answers={**ANSWERS, RESERVED: {**NOTHING_RESERVED, "reserved": {"/comfyui": {"kind": "switch-comfyui", "version": "v0.3.60"}}}})
    page.get_by_role("button", name="Cancel switch to v0.3.60", exact=True).wait_for()
    assert comfyui_buttons(page) == ["Update ComfyUI", "Cancel switch to v0.3.60"]

    page.get_by_role("button", name="Update All", exact=True).click()
    assert queue_requests(page) == [["POST", UPDATE_ALL, {"mode": "cache"}], ["POST", START, None]]
    assert page.evaluate("errors") == []


def test_the_switch_comfyui_button_cancels_a_reserved_switch(page):
    open_menu(page, answers={**ANSWERS, RESERVED: {**NOTHING_RESERVED, "reserved": {"/comfyui": {"kind": "switch-comfyui", "version": "v0.3.60"}}}})
    reserved(page, None)
    page.get_by_role("button", name="Cancel switch to v0.3.60", exact=True).click()
    page.get_by_role("button", name="Switch ComfyUI", exact=True).wait_for()
    assert page.evaluate("requested.filter((request) => request.path == '%s').map((request) => [request.method, request.body])" % CANCEL) == [
        ["POST", {"id": "/comfyui"}]]
    assert page.evaluate("requested.some((request) => request.path == '/comfyui_manager/comfyui_versions')") is False
    assert page.evaluate("errors") == []


@pytest.mark.parametrize("comfyui, said", [
    ({"kind": "update-comfyui", "version": None}, "The update of ComfyUI is scheduled."),
    ({"kind": "switch-comfyui", "version": "v0.3.60"}, "The switch of ComfyUI to v0.3.60 is scheduled."),
], ids=["update", "switch"])
def test_update_all_with_nothing_but_a_reserved_comfyui_action_offers_the_restart(page, comfyui, said):
    open_menu(page, answers={**ANSWERS, RESERVED: {**NOTHING_RESERVED, "reserved": {"/comfyui": comfyui}}})
    page.get_by_role("button", name="Update All", exact=True).click()
    assert queue_requests(page) == [["POST", UPDATE_ALL, {"mode": "cache"}], ["POST", START, None]]

    finish(page, {"comfyui-cyberutils": UP_TO_DATE}, restart_required=True)
    text, _ = result(page)
    assert "You are already up to date." not in text
    assert RESTART in text
    assert said in text


def test_update_all_does_not_ask_for_the_update_of_comfyui_when_the_reservations_cannot_be_read(page):
    open_menu(page, answers={**ANSWERS, RESERVED: ""})
    page.get_by_role("button", name="Update All", exact=True).click()
    assert queue_requests(page) == [["POST", UPDATE_ALL, {"mode": "cache"}], ["POST", START, None]]

    finish(page, {"comfyui-cyberutils": UP_TO_DATE})
    text, _ = result(page)
    assert "You are already up to date." not in text
    assert page.locator(RESULT + " li").evaluate_all("items => items.map((item) => item.innerText.split('\\n'))") == [
        ["ComfyUI", "The scheduled actions could not be read, so ComfyUI was left out."]]
    assert kind(page) == "cm-message-error"


def test_update_all_whose_read_of_the_reservations_fails_does_not_say_that_a_reservation_it_read_before_is_scheduled(page):
    open_menu(page, answers={**ANSWERS, RESERVED: {**NOTHING_RESERVED, "reserved": {"/comfyui": {"kind": "update-comfyui", "version": None}}}})
    page.get_by_role("button", name="Cancel ComfyUI update", exact=True).wait_for()
    page.evaluate("() => { window.answers['%s'] = ''; }" % RESERVED)

    page.get_by_role("button", name="Update All", exact=True).click()
    queue_requests(page)
    finish(page, {"comfyui-cyberutils": UP_TO_DATE})
    text, _ = result(page)

    assert "The update of ComfyUI is scheduled." not in text
    assert "The scheduled actions could not be read, so ComfyUI was left out." in text


def test_a_cancel_whose_request_gets_no_answer_says_that_comfyui_does_not_answer_and_keeps_the_update(page):
    open_menu(page, answers={**ANSWERS, RESERVED: {**NOTHING_RESERVED, "reserved": {"/comfyui": {"kind": "update-comfyui", "version": None}}}})
    page.evaluate("() => { window.failing = ['%s']; }" % CANCEL)

    page.get_by_role("button", name="Cancel ComfyUI update", exact=True).click()
    page.wait_for_function("errors.length > 0 || document.querySelector('%s')" % RESULT, timeout=5000)

    assert page.evaluate("errors") == []
    assert page.locator(RESULT + " h2").inner_text() == "No connection to ComfyUI"
    assert page.get_by_role("button", name="Cancel ComfyUI update", exact=True).is_visible()
