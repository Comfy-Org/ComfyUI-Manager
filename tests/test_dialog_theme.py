"""The look a Manager dialog takes from the theme of ComfyUI.

A dialog styles itself for a light theme through the class `<prefix>-light` on
its element and through the theme of its grid. The id of a theme is free text
that the user gives to a custom theme, so it may hold spaces, and a custom
theme says that it is light with `light_theme`, not with its id.
"""
import json
import os
from pathlib import Path

import pytest

from js_lift import NODE, JsSource, run_node

JS = JsSource(Path(os.environ.get("MANAGER_JS_DIR") or (Path(__file__).resolve().parent.parent / "js")))

pytestmark = pytest.mark.skipif(NODE is None, reason="node is required to execute the lifted production JS")

DIALOGS = [
    ("custom-nodes-manager.js", "cn-manager"),
    ("model-manager.js", "cmm-manager"),
    ("node-usage-analyzer.js", "nu-manager"),
]

THEME_HELPER = "export function getDialogTheme("

def custom(theme_id, **fields):
    return {"Comfy.ColorPalette": theme_id, "Comfy.CustomColorPalettes": {theme_id: {"id": theme_id, **fields}}}


# The settings hold only what the user stored: no theme id before one is chosen, no custom themes before one is added.
THEMES = [
    pytest.param({}, False, id="no theme chosen"),
    pytest.param({"Comfy.ColorPalette": "dark"}, False, id="built-in dark"),
    pytest.param({"Comfy.ColorPalette": "light"}, True, id="built-in light"),
    pytest.param({"Comfy.ColorPalette": "solarized", "Comfy.CustomColorPalettes": {}}, False, id="built-in solarized"),
    pytest.param(custom("my-dark"), False, id="custom dark"),
    pytest.param(custom("Dark (Better)"), False, id="custom dark, spaces in id"),
    pytest.param(custom("light-beige", light_theme=True), True, id="custom light"),
    pytest.param(custom("Light Beige", light_theme=True), True, id="custom light, space in id"),
]


def render_grid_head(filename, settings, classes):
    common = JS.text("common.js")
    helper = JS.lift_declaration("common.js", THEME_HELPER) if THEME_HELPER in common else ""
    script = """
        %s
        // refuses the tokens that the DOMTokenList of a browser refuses
        class ClassList {
            constructor(tokens) { this.tokens = new Set(tokens); }
            [Symbol.iterator]() { return this.tokens.values(); }
            add(token) {
                if (token === '' || /\\s/.test(token)) throw new Error('InvalidCharacterError: ' + token);
                this.tokens.add(token);
            }
            remove(token) { this.tokens.delete(token); }
        }
        globalThis.window = {getComputedStyle: () => ({getPropertyValue: () => ''})};
        globalThis.document = {body: {}};
        const dialog = {
            app: {ui: {settings: {settingsValues: %s}}},
            element: {classList: new ClassList(%s)},
            %s
                return options;
            }
        };
        let result;
        try {
            const options = dialog.renderGrid();
            result = {grid_theme: options.theme, classes: [...dialog.element.classList]};
        } catch (e) {
            result = {error: e.message};
        }
        console.log(JSON.stringify(result));
    """ % (helper,
           json.dumps(settings),
           json.dumps(classes),
           JS.lift_span(filename, "\trenderGrid() {", '? "" : "dark"\n\t\t};'))
    return run_node(script)


@pytest.mark.parametrize("filename, prefix", DIALOGS)
@pytest.mark.parametrize("settings, light", THEMES)
def test_dialog_is_drawn_in_the_look_of_the_theme(filename, prefix, settings, light):
    result = render_grid_head(filename, settings, [prefix])

    assert "error" not in result, result
    assert (prefix + "-light" in result["classes"]) is light
    assert result["grid_theme"] == ("" if light else "dark")


@pytest.mark.parametrize("filename, prefix", DIALOGS)
def test_dialog_drops_the_light_look_when_the_theme_turns_dark(filename, prefix):
    result = render_grid_head(filename, {"Comfy.ColorPalette": "dark"}, [prefix, prefix + "-light"])

    assert prefix + "-light" not in result["classes"]
    assert prefix in result["classes"]
