import pytest

import test_update_all_result
from test_update_all_result import EXTENSION, ROWS, TOKENS

page = test_update_all_result.page

ERROR = "ModuleNotFoundError: No module named 'cv2'"
TRACEBACK = "Traceback (most recent call last):\n" + "".join(
    f'  File "/opt/ComfyUI/custom_nodes/comfyui-videohelpersuite/videohelpersuite/{"nested/" * 6}module_{i}.py", line {i}, in <module>\n'
    f"    from .load_video_nodes import LoadVideoUpload, LoadVideoPath, LoadVideoFFmpegUpload, LoadImagePath_{i}\n" for i in range(16)) + ERROR
SIZES = [(1280, 800), (1024, 600)]

MEASURE = """(error) => {
    const box = document.querySelector('#cm-message-dialog');
    const inside = (element, { onlyItsStart = false } = {}) => {
        const r = element.getBoundingClientRect();
        if(r.top < 0 || r.left < 0 || r.bottom > innerHeight || (onlyItsStart ? r.left : r.right) > innerWidth) return false;
        const hit = document.elementFromPoint(r.left + Math.min(r.width, 40) / 2, r.top + r.height / 2);
        return element.contains(hit) || hit?.contains(element);
    };
    const scrolls = (element) => element.scrollHeight > element.clientHeight + 1 && ['auto', 'scroll'].includes(getComputedStyle(element).overflowY);
    const cause = [...box.querySelectorAll('*')].find((element) => element.childElementCount == 0 && element.textContent.trim() == error && element.checkVisibility());
    return {
        title: inside(box.querySelector('h2')),
        buttons: [...box.querySelectorAll('.cm-message-footer button')].map((button) => [button.innerText.trim(), inside(button)]),
        dialogScrolls: box.scrollHeight > box.clientHeight + 1,
        bodyScrolls: scrolls(box.querySelector('.cm-message-body')),
        cause: cause ? inside(cause, { onlyItsStart: true }) : null,
    };
}"""


def show(page, message, size=(1280, 800)):
    page.set_viewport_size({"width": size[0], "height": size[1]})
    page.evaluate("async ([module, message]) => { (await import(module)).show_message(message); }", [EXTENSION + "common.js", message])
    page.wait_for_function("() => [...document.styleSheets].some((sheet) => sheet.href?.endsWith('comfyui-gui-builder.css'))")
    page.evaluate("() => new Promise((painted) => requestAnimationFrame(() => requestAnimationFrame(painted)))")
    return page.locator("#cm-message-dialog")


@pytest.mark.parametrize("kind, icon", [("error", "mdi-alert-circle-outline"), ("warning", "mdi-alert-outline"), ("done", "mdi-check-circle-outline"),
                                        ("info", "mdi-information-outline"), ("progress", "mdi-loading")])
def test_the_kind_shows_in_the_icon_and_the_title_names_the_dialog(page, kind, icon):
    box = show(page, {"kind": kind, "title": "Nodepack not installed"})

    assert box.evaluate("""box => [box.getAttribute('role'), box.getAttribute('aria-modal'),
        document.getElementById(box.getAttribute('aria-labelledby'))?.innerText.trim()]""") == ["dialog", "true", "Nodepack not installed"]
    assert f"cm-message-{kind}" in box.evaluate("box => [...box.classList]")
    assert box.locator("h2 i").evaluate("(icon, name) => [icon.classList.contains(name), icon.getAttribute('aria-hidden')]", icon) == [True, "true"]


KIND_TOKENS = {"error": "--destructive", "warning": "--warning", "done": "--success", "info": "--primary", "progress": "--primary"}


def test_the_icon_of_the_title_is_in_the_color_of_its_kind(page):
    page.add_style_tag(content=TOKENS)
    colors = {}
    for kind, token in KIND_TOKENS.items():
        box = show(page, {"kind": kind, "title": "Nodepack not installed"})
        colors[kind] = box.locator("h2 i").evaluate("icon => getComputedStyle(icon).color")
        assert colors[kind] == color_of(page, token), kind
    assert len({colors[kind] for kind in ("error", "warning", "done", "info")}) == 4, colors


def color_of(page, token):
    return page.evaluate("""(token) => {
        const probe = document.createElement('span');
        probe.style.color = `var(${token})`;
        document.body.append(probe);
        const color = getComputedStyle(probe).color;
        probe.remove();
        return color;
    }""", token)


RING = """box => getComputedStyle(box).boxShadow.split(/,(?![^(]*\\))/).map((layer) => layer.trim())
    .filter((layer) => / 0px 0px 0px \\d+px$/.test(layer) && !/rgba\\(0, 0, 0, 0\\)/.test(layer))"""


@pytest.mark.parametrize("kind, ring", [("error", "--destructive 4px"), ("warning", "--warning 4px"), ("progress", "--primary 3px"),
                                        ("done", None), ("info", None)])
def test_a_failure_or_a_warning_has_a_ring_of_its_color_and_a_running_message_a_border(page, kind, ring):
    page.add_style_tag(content=TOKENS)
    box = show(page, {"kind": kind, "title": "Nodepack not installed"})

    expected = [] if ring is None else ["%s 0px 0px 0px %s" % (color_of(page, ring.split()[0]), ring.split()[1])]
    assert box.evaluate(RING) == expected


# What paints with a color: the message itself is "box", any other element is its tag
PAINTED = """(box, color) => [...new Set([box, ...box.querySelectorAll('*')].flatMap((element) => [null, '::before', '::after'].map((part) => [element, part]))
    .filter(([element, part]) => { const style = getComputedStyle(element, part);
        return (!part || style.content != 'none') && [style.color, style.backgroundColor, style.borderTopColor, style.borderLeftColor, style.outlineColor,
            style.boxShadow].some((value) => value.includes(color)); })
    .map(([element]) => element == box ? 'box' : element.tagName.toLowerCase()))]"""


@pytest.mark.parametrize("kind, painted", [("error", ["box", "i"]), ("warning", ["box", "i"]), ("done", ["i"])])
def test_the_color_of_the_kind_is_on_the_icon_and_the_ring_and_on_no_item(page, kind, painted):
    page.add_style_tag(content=TOKENS)
    box = show(page, {"kind": kind, "title": "Nodepacks not updated", "text": "Two nodepacks were not updated.",
                      "lists": [{"heading": "Not updated", "items": [{"name": "Pack A", "url": "https://example.test/a", "reason": "local changes"}, "Pack B"]}],
                      "detail": TRACEBACK, "hint": "Try again later.", "restart": "Restart ComfyUI to apply the updates."})

    assert box.evaluate(PAINTED, color_of(page, KIND_TOKENS[kind])) == painted


def test_a_running_message_shows_a_bar_that_moves(page):
    page.add_style_tag(content=TOKENS)
    box = show(page, {"kind": "progress", "title": "Installing nodepack"})

    bar = box.locator(".cm-ui-header").evaluate("""header => { const bar = getComputedStyle(header, '::after');
        return [bar.content != 'none', parseFloat(bar.width) > 0, parseFloat(bar.height) > 0, bar.backgroundColor, bar.animationName != 'none']; }""")
    assert bar == [True, True, True, color_of(page, "--primary"), True]


def test_the_header_and_the_body_are_faces_of_a_node(page):
    page.add_style_tag(content=TOKENS)
    box = show(page, {"kind": "error", "title": "Nodepack not installed", "text": "The terminal log has the reason."})

    faces = box.evaluate("""box => [getComputedStyle(box.querySelector('.cm-ui-header')).backgroundColor, getComputedStyle(box).backgroundColor,
        getComputedStyle(box.querySelector('.cm-message-body')).backgroundColor]""")
    assert faces == [color_of(page, "--node-header"), color_of(page, "--node"), "rgba(0, 0, 0, 0)"]


def test_the_items_are_rows_and_the_heading_counts_them(page):
    page.add_style_tag(content=TOKENS)
    box = show(page, {"kind": "error", "title": "Nodepacks not updated",
                      "lists": [{"heading": "Not updated", "items": ["Pack A", {"name": "Pack B", "reason": "local changes"}, "Pack C"]}]})

    assert box.locator(".cm-message-list h3 > span:first-child").inner_text() == "Not updated"
    assert box.locator(".cm-message-list h3 .cm-message-count").inner_text() == "3"
    assert box.locator(".cm-message-list li").evaluate_all(ROWS) == [[color_of(page, "--input"), True, True]] * 3


def test_the_sentences_the_items_with_their_reasons_and_the_text_from_outside_are_apart(page):
    box = show(page, {"kind": "error", "title": "Nodepacks not updated", "text": "Two nodepacks were not updated.\nThe others were.",
                      "lists": [{"heading": "Not updated", "items": [{"name": "Pack A", "url": "https://example.test/a", "reason": "local changes"}, "Pack B"]}],
                      "detail": "git: fatal: <b>not</b> a repository", "hint": "Try again later."})

    assert box.locator(".cm-message-body > p:not(.cm-message-hint)").all_inner_texts() == ["Two nodepacks were not updated.", "The others were."]
    assert box.locator(".cm-message-list h3 > span:first-child").inner_text() == "Not updated"
    assert box.locator(".cm-message-list h3 .cm-message-count").inner_text() == "2"
    assert box.locator(".cm-message-list li").evaluate_all("items => items.map((item) => item.innerText.split('\\n'))") == [["Pack A", "local changes"], ["Pack B"]]
    assert box.locator(".cm-message-list a").get_attribute("href") == "https://example.test/a"
    assert box.locator(".cm-message-detail pre").text_content() == "git: fatal: <b>not</b> a repository"
    assert box.locator("b").count() == 0
    assert box.locator(".cm-message-hint").inner_text() == "Try again later."


def test_a_link_of_a_list_takes_only_an_address_a_link_can_open(page):
    box = show(page, {"kind": "done", "title": "Update All", "lists": [{"items": [
        {"name": "Script", "url": "javascript:alert(1)"}, {"name": "Guide", "url": "https://example.test/guide"}]}]})

    assert box.locator(".cm-message-list li").all_inner_texts() == ["Script", "Guide"]
    assert box.locator(".cm-message-list a").evaluate_all("links => links.map((link) => [link.innerText, link.getAttribute('href')])") == [
        ["Guide", "https://example.test/guide"]]


def test_copy_puts_the_text_from_outside_on_the_clipboard(page):
    page.evaluate("Object.defineProperty(navigator, 'clipboard', {value: {writeText: async (text) => { window.copied = text; }}})")
    box = show(page, {"kind": "error", "title": "Import failed", "detail": TRACEBACK})

    box.get_by_role("button", name="Copy", exact=True).click()
    assert page.evaluate("window.copied") == TRACEBACK
    box.locator(".cm-message-copy i.mdi-check").wait_for(state="attached")


@pytest.mark.parametrize("clipboard", [
    "{writeText: async () => { throw new DOMException('Write permission denied.', 'NotAllowedError'); }}",
    "undefined",
], ids=["refused", "none"])
def test_copy_shows_no_check_mark_when_the_text_is_not_on_the_clipboard(page, clipboard):
    page.evaluate(f"Object.defineProperty(navigator, 'clipboard', {{value: {clipboard}}})")
    box = show(page, {"kind": "error", "title": "Import failed", "detail": TRACEBACK})

    box.get_by_role("button", name="Copy", exact=True).click()
    page.evaluate("() => new Promise((done) => setTimeout(done))")
    assert box.locator(".cm-message-copy i").evaluate("icon => [...icon.classList]") == ["mdi", "mdi-content-copy"]
    assert page.evaluate("errors") == []


@pytest.mark.parametrize("message, buttons", [
    ({"kind": "error", "title": "Model not installed"}, [["Close", True]]),
    ({"kind": "done", "title": "Nodepack installed", "restart": "Restart ComfyUI to load it."}, [["Close", False], ["Restart", True]]),
    ({"kind": "progress", "title": "Installing nodepack"}, [["Close", False]]),
    ({"kind": "info", "title": "Enable nodepack?", "confirm": "Enable and restart"}, [["Cancel", False], ["Enable and restart", True]]),
], ids=["close", "restart", "progress", "question"])
def test_the_buttons_are_at_the_right_and_one_action_stands_out(page, message, buttons):
    box = show(page, message)

    assert box.locator(".cm-message-footer button").evaluate_all(
        "buttons => buttons.map((button) => [button.innerText.trim(), button.classList.contains('cm-message-primary')])") == buttons
    gap = box.evaluate("""box => box.getBoundingClientRect().right
        - [...box.querySelectorAll('.cm-message-footer button')].at(-1).getBoundingClientRect().right""")
    assert 0 < gap <= 24
    assert box.locator(".cm-message-footer button").evaluate_all(
        "buttons => buttons.map((button) => [...button.getClientRects()].length == 1 && button.scrollWidth <= button.clientWidth)") == [True] * len(buttons)


def test_the_dialog_does_not_take_the_focus_of_the_page(page):
    page.evaluate("() => { const input = document.createElement('input'); document.body.append(input); input.focus(); }")
    show(page, {"kind": "error", "title": "Model not installed", "detail": TRACEBACK})

    assert page.evaluate("document.activeElement.tagName") == "INPUT"


@pytest.mark.parametrize("size", SIZES, ids=["1280x800", "1024x600"])
def test_the_error_of_a_traceback_and_the_buttons_show_without_scrolling(page, size):
    show(page, {"kind": "error", "title": "Import failed", "detail": TRACEBACK,
                "text": "'ComfyUI-VideoHelperSuite' failed to load when ComfyUI started."}, size)
    measured = page.evaluate(MEASURE, ERROR)

    assert measured["title"] and measured["cause"], measured
    assert measured["buttons"] == [["Close", True]], measured
    assert not measured["dialogScrolls"], measured


@pytest.mark.parametrize("size", SIZES, ids=["1280x800", "1024x600"])
def test_only_the_body_of_a_long_message_scrolls(page, size):
    items = [{"name": f"ComfyUI-Nodepack-{i}", "reason": "An error occurred while updating it."} for i in range(40)]
    show(page, {"kind": "error", "title": "Update All", "text": "ComfyUI is already up to date.",
                "lists": [{"heading": "Not updated", "items": items}], "restart": "Restart ComfyUI to apply the updates."}, size)
    measured = page.evaluate(MEASURE, ERROR)

    assert measured["title"], measured
    assert measured["buttons"] == [["Close", True], ["Restart", True]], measured
    assert measured["bodyScrolls"] and not measured["dialogScrolls"], measured


def test_a_message_that_has_only_its_title_has_no_body(page):
    box = show(page, {"kind": "done", "title": "Components saved"})

    assert box.locator(".cm-message-body").count() == 0
    gaps = box.evaluate("""box => { const header = box.querySelector('.cm-ui-header').getBoundingClientRect();
        const button = box.querySelector('.cm-message-footer button').getBoundingClientRect();
        return [Math.round(button.top - header.bottom), Math.round(box.getBoundingClientRect().bottom - button.bottom)]; }""")
    assert gaps[0] == gaps[1] > 0, gaps


@pytest.mark.parametrize("size", SIZES, ids=["1280x800", "1024x600"])
def test_a_long_text_without_a_place_to_break_wraps_inside_the_message(page, size):
    word = "comfyui-" + "a" * 300
    box = show(page, {"kind": "error", "title": "Nodepack not installed " + word, "text": word, "lists": [{"items": [{"name": word, "reason": word}]}],
                      "hint": word, "restart": "Restart ComfyUI to load it."}, size)

    right = box.evaluate("box => box.getBoundingClientRect().right")
    pieces = box.locator("h2, .cm-message-body p > span, .cm-message-body > p:not(.cm-message-hint), li > span, .cm-message-reason").evaluate_all(
        "pieces => pieces.map((piece) => [piece.scrollWidth <= piece.clientWidth, piece.getBoundingClientRect().right])")
    assert len(pieces) == 5
    assert all(fits and edge <= right for fits, edge in pieces), (right, pieces)
    assert page.evaluate(MEASURE, ERROR)["buttons"] == [["Close", True], ["Restart", True]]
    assert box.locator(".cm-message-footer button").evaluate_all(
        "buttons => buttons.map((button) => [...button.getClientRects()].length == 1 && button.scrollWidth <= button.clientWidth)") == [True, True]


def test_a_question_takes_the_focus_to_cancel(page):
    page.evaluate("() => { const input = document.createElement('input'); document.body.append(input); input.focus(); }")
    show(page, {"title": "Enable nodepack?", "confirm": "Enable and restart"})

    assert page.evaluate("[document.activeElement.tagName, document.activeElement.innerText.trim()]") == ["BUTTON", "Cancel"]


ASK = """async (module) => {
    const { show_message } = await import(module);
    window.answered = undefined;
    show_message({title: 'Enable nodepack?', confirm: 'Enable and restart'}).then((answer) => window.answered = answer);
}"""


@pytest.mark.parametrize("keys, answer", [(["Escape"], False), (["Enter"], False), (["Tab", "Enter"], True)],
                         ids=["Escape", "Enter, on Cancel", "Tab to the button that agrees, Enter"])
def test_a_question_is_answered_from_the_keyboard(page, keys, answer):
    page.evaluate(ASK, EXTENSION + "common.js")
    for key in keys:
        page.keyboard.press(key)

    page.wait_for_function("window.answered !== undefined", timeout=2000)
    assert page.evaluate("window.answered") is answer
    assert page.locator("#cm-message-dialog").count() == 0


FIELD = "() => { const field = document.createElement('input'); field.id = 'field'; document.body.append(field); field.focus(); }"


def test_escape_that_is_pressed_elsewhere_leaves_the_question(page):
    page.evaluate(ASK, EXTENSION + "common.js")
    page.locator("#cm-message-dialog").wait_for()
    page.evaluate(FIELD)
    page.keyboard.press("Escape")
    page.wait_for_timeout(200)

    assert page.locator("#cm-message-dialog h2").inner_text().strip() == "Enable nodepack?"
    assert page.evaluate("window.answered") is None


@pytest.mark.parametrize("answer", [
    lambda page: page.keyboard.press("Escape"),
    lambda page: page.keyboard.press("Enter"),
    lambda page: page.locator("#cm-message-dialog").get_by_role("button", name="Enable and restart").click(),
    lambda page: page.locator("#cm-message-dialog .cm-ui-close").click(),
], ids=["Escape", "Enter, on Cancel", "the button that agrees", "the x of the frame"])
def test_typing_goes_on_in_its_field_after_a_question_is_answered(page, answer):
    page.evaluate(FIELD)
    page.keyboard.type("a photo of ")
    page.evaluate(ASK, EXTENSION + "common.js")
    page.locator("#cm-message-dialog").wait_for()
    answer(page)
    page.wait_for_function("window.answered !== undefined", timeout=2000)
    page.keyboard.type("a cat")

    assert page.locator("#field").input_value() == "a photo of a cat"


def test_a_question_that_ends_leaves_the_focus_that_something_else_took(page):
    page.evaluate(FIELD)
    page.evaluate(ASK, EXTENSION + "common.js")
    page.locator("#cm-message-dialog").wait_for()
    page.evaluate("() => { const other = document.createElement('input'); other.id = 'other'; document.body.append(other); other.focus(); }")
    page.evaluate("[...document.querySelectorAll('#cm-message-dialog button')].find((button) => button.innerText.trim() == 'Cancel').click()")
    page.wait_for_function("window.answered !== undefined", timeout=2000)

    assert page.evaluate("document.activeElement.id") == "other"


def test_typing_goes_on_in_its_field_after_a_click_beside_the_question(page):
    page.evaluate(FIELD)
    page.keyboard.type("a photo of ")
    page.evaluate(ASK, EXTENSION + "common.js")
    page.locator("#cm-message-dialog").wait_for()
    # what the press of the mouse beside the message does before its click: the focus is on nothing
    page.evaluate("() => { document.activeElement.blur(); document.querySelector('#cm-message-dialog').parentElement.click(); }")
    page.wait_for_function("window.answered !== undefined", timeout=2000)
    page.keyboard.type("a cat")

    assert page.locator("#field").input_value() == "a photo of a cat"


def test_shift_tab_after_a_click_on_the_text_of_the_question_stays_in_it(page):
    page.evaluate(FIELD)
    page.evaluate(ASK, EXTENSION + "common.js")
    page.locator("#cm-message-dialog h2").click()
    page.keyboard.press("Shift+Tab")

    assert page.evaluate("document.activeElement.innerText.trim()") == "Enable and restart"


def test_escape_answers_no_after_a_click_on_the_text_of_the_question(page):
    page.evaluate(ASK, EXTENSION + "common.js")
    page.locator("#cm-message-dialog h2").click()
    page.keyboard.press("Escape")

    page.wait_for_function("window.answered !== undefined", timeout=2000)
    assert page.evaluate("window.answered") is False


@pytest.mark.parametrize("keys, button", [(["Tab"], "Enable and restart"), (["Tab", "Tab"], "Close"), (["Tab", "Tab", "Tab"], "Cancel"),
                                          (["Shift+Tab"], "Close"), (["Shift+Tab", "Shift+Tab"], "Enable and restart")],
                         ids=["Tab", "Tab twice", "Tab three times", "Shift+Tab", "Shift+Tab twice"])
def test_tab_goes_round_the_buttons_of_a_question(page, keys, button):
    page.evaluate(FIELD)
    page.evaluate(ASK, EXTENSION + "common.js")
    page.locator("#cm-message-dialog").wait_for()
    for key in keys:
        page.keyboard.press(key)

    assert page.evaluate("document.activeElement.innerText.trim() || document.activeElement.ariaLabel") == button
    assert page.evaluate("!!document.activeElement.closest('#cm-message-dialog')")


def test_escape_leaves_a_message_that_asks_nothing(page):
    page.evaluate(ASK, EXTENSION + "common.js")
    page.locator("#cm-message-dialog").get_by_role("button", name="Cancel").click()
    box = show(page, {"title": "Nodepack installed"})
    page.keyboard.press("Escape")
    page.wait_for_timeout(200)

    assert box.locator("h2").inner_text().strip() == "Nodepack installed"


def test_only_a_question_gives_its_caller_something_to_wait_for(page):
    told, asked = page.evaluate("""async (module) => {
        const { show_message } = await import(module);
        const told = show_message({title: 'Nodepack installed'});
        const asked = show_message({title: 'Enable nodepack?', confirm: 'Enable and restart'});
        return [told === undefined, asked instanceof Promise];
    }""", EXTENSION + "common.js")

    assert (told, asked) == (True, True)


@pytest.mark.parametrize("leave, answer", [
    ("button('Enable and restart').click()", True),
    ("button('Cancel').click()", False),
    ("box.querySelector('.cm-ui-close').click()", False),
    ("box.parentElement.click()", False),
    ("show_message({title: 'Update All'})", False),
], ids=["the button that agrees", "Cancel", "the x of the frame", "a click beside the message", "another message takes its place"])
def test_a_question_is_answered_by_every_way_it_goes(page, leave, answer):
    assert page.evaluate("""async (module) => {
        const { show_message } = await import(module);
        const answered = show_message({title: 'Enable nodepack?', confirm: 'Enable and restart'});
        const box = document.querySelector('#cm-message-dialog');
        const button = (name) => [...box.querySelectorAll('button')].find((button) => button.innerText.trim() == name);
        %s;
        return await Promise.race([answered, new Promise((resolve) => setTimeout(() => resolve('not answered'), 1000))]);
    }""" % leave, EXTENSION + "common.js") is answer
