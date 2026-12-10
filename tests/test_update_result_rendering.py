"""Render actual update-completion handlers in an isolated browser."""
from pathlib import Path

import pytest

from js_lift import JsSource
from test_grid_highlight_escaping import browser  # noqa: F401 -- fixture

JS = JsSource(Path(__file__).resolve().parent.parent / "js")


@pytest.mark.parametrize("status", ["in_progress", "done"])
def test_a_queue_report_before_the_manager_menu_exists_is_ignored(browser, status):  # noqa: F811
    handler = JS.lift_declaration("comfyui-manager.js", "async function set_inprogress_mode(")
    handler += JS.lift_declaration("comfyui-manager.js", "async function reset_action_buttons(")
    handler += JS.lift_declaration("comfyui-manager.js", "async function onQueueStatus(")
    page = browser.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.add_script_tag(content="""
        let is_updating = false;
        let update_all_button = null, update_comfyui_button = null, switch_comfyui_button = null;
    """ + handler)

    page.evaluate("event => onQueueStatus(event)", {"detail": {
        "status": status, "nodepack_result": {}, "done_count": 0, "total_count": 1,
    }})
    page.wait_for_timeout(100)

    assert errors == []
    page.close()
