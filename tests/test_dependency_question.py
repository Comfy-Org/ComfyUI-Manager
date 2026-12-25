import json
import os
from pathlib import Path

import pytest

from js_lift import JsSource, run_node, slice_braced

JS = JsSource(Path(os.environ.get("MANAGER_JS_DIR") or (Path(__file__).resolve().parent.parent / "comfyui_manager" / "js")))
TITLE = "Change installed packages?"
HINT = "Other nodepacks that use these packages can stop working."
NOT_KNOWN = "a file or a URL, version not known"
ONE = "Installing '%s' changes Python packages that are already installed."
SEVERAL = "Installing these nodepacks changes Python packages that are already installed."

NUMPY = {"name": "numpy", "installed": "2.5.4", "version": "1.26.4", "downgrade": True}
URLLIB3 = {"name": "urllib3", "installed": "2.8.0", "version": "1.26.20", "downgrade": True}
PACKAGING = {"name": "packaging", "installed": "24.1", "version": "26.4", "downgrade": False}
WHEEL = {"name": "demo-wheel", "installed": "1.0", "version": None, "downgrade": False}
DOWN = [{"name": "numpy", "reason": "2.5.4 → 1.26.4"}, {"name": "urllib3", "reason": "2.8.0 → 1.26.20"}]
UP = [{"name": "packaging", "reason": "24.1 → 26.4"}]
FILE = [{"name": "demo-wheel", "reason": "1.0 → " + NOT_KNOWN}]
CLONE_FAILED = {"kind": "error", "reason": "Failed to clone repo: https://example.test/someone/pack"}
NOT_FETCHED = {"kind": "error", "reason": "Failed to get the archive: pack-y@1.0.1: Connection refused"}
NO_WHEEL = {"requirement": "numpy<2", "reason": "ERROR: No matching distribution found for numpy<2"}
BY_ADDRESS = {"requirement": "git+https://example.test/someone/package", "reason": "With pip, a line is checked when it names a package with its versions and nothing else."}
LINES = [{"name": "numpy<2", "reason": NO_WHEEL["reason"]}, {"name": "git+https://example.test/someone/package", "reason": BY_ADDRESS["reason"]}]
NOT_KNOWN_HINT = "They can change Python packages that are already installed."


def question(checks):
    source = slice_braced(JS.text("custom-nodes-manager.js"), "function dependencyQuestion(checks)")
    return run_node(source + "\nconsole.log(JSON.stringify({question: dependencyQuestion(%s) ?? null}));" % json.dumps(checks))["question"]


@pytest.mark.parametrize("checks", [[], [{"name": "Pack X", "changes": [], "notChecked": []}],
                                    [{"name": "Pack X", "changes": [], "notChecked": []}, {"name": "Pack Y", "changes": [], "notChecked": []}]],
                         ids=["no check", "one nodepack", "several nodepacks"])
def test_an_install_that_changes_no_installed_package_asks_nothing(checks):
    assert question(checks) is None


def test_the_changes_of_one_nodepack_are_listed_by_direction():
    assert question([{"name": "Pack X", "changes": [NUMPY, PACKAGING, WHEEL, URLLIB3], "notChecked": []}]) == {
        "kind": "warning", "title": TITLE, "text": ONE % "Pack X", "hint": HINT, "confirm": "Install",
        "lists": [{"heading": "Downgrade", "items": DOWN},
                  {"heading": "Upgrade", "items": UP},
                  {"heading": "Version not known", "items": FILE}]}


@pytest.mark.parametrize("changes, lists", [
    ([PACKAGING], [{"heading": "Upgrade", "items": UP}]),
    ([NUMPY, URLLIB3], [{"heading": "Downgrade", "items": DOWN}]),
    ([WHEEL], [{"heading": "Version not known", "items": FILE}]),
], ids=["upgrade", "downgrade", "version not known"])
def test_a_direction_without_a_change_has_no_list(changes, lists):
    assert question([{"name": "Pack X", "changes": changes, "notChecked": []}])["lists"] == lists


def test_the_changes_of_several_nodepacks_are_listed_by_nodepack():
    assert question([{"name": "Pack X", "changes": [NUMPY, PACKAGING], "notChecked": []}, {"name": "Pack Y", "changes": [PACKAGING], "notChecked": []},
                     {"name": "Pack Z", "changes": [WHEEL], "notChecked": []}, {"name": "Pack W", "changes": [], "notChecked": []}]) == {
        "kind": "warning", "title": TITLE, "text": SEVERAL, "hint": HINT, "confirm": "Install",
        "lists": [{"heading": "Pack X", "items": [DOWN[0], *UP]},
                  {"heading": "Pack Y", "items": UP},
                  {"heading": "Pack Z", "items": FILE}]}


def test_the_one_nodepack_of_several_that_changes_packages_is_named():
    asked = question([{"name": "Pack X", "changes": [], "notChecked": []}, {"name": "Pack Y", "changes": [NUMPY], "notChecked": []}])

    assert asked["text"] == ONE % "Pack Y"
    assert asked["lists"] == [{"heading": "Downgrade", "items": DOWN[:1]}]


def test_a_nodepack_that_was_not_checked_is_listed_after_the_changes_of_the_others():
    assert question([{"name": "Pack X", "changes": [PACKAGING], "notChecked": []}, {"name": "Pack Y", "failure": NOT_FETCHED}]) == {
        "kind": "warning", "title": TITLE, "text": ONE % "Pack X", "hint": HINT, "confirm": "Install",
        "lists": [{"heading": "Upgrade", "items": UP},
                  {"heading": "Not checked", "kind": "error", "items": [{"name": "Pack Y", "reason": NOT_FETCHED["reason"]}]}]}


def test_a_nodepack_that_was_not_checked_can_be_installed_without_the_check():
    assert question([{"name": "Pack X", "failure": CLONE_FAILED}]) == {
        "kind": "error", "title": "Dependencies not checked", "confirm": "Install anyway",
        "lists": [{"items": [{"name": "Pack X", "reason": CLONE_FAILED["reason"]}]}],
        "hint": "The nodepack can be installed without the check."}


def test_several_nodepacks_that_were_not_checked_are_listed_with_the_kind_of_the_first():
    refused = {"kind": "warning", "reason": "The security level of the Manager does not allow this action."}

    assert question([{"name": "Pack X", "failure": refused}, {"name": "Pack Y", "changes": [], "notChecked": []}, {"name": "Pack Z", "failure": NOT_FETCHED}]) == {
        "kind": "warning", "title": "Dependencies not checked", "confirm": "Install anyway",
        "lists": [{"items": [{"name": "Pack X", "reason": refused["reason"]}, {"name": "Pack Z", "reason": NOT_FETCHED["reason"]}]}],
        "hint": "The nodepacks can be installed without the check."}


def test_the_lines_of_one_nodepack_that_were_not_checked_are_listed_after_its_changes():
    assert question([{"name": "Pack X", "changes": [NUMPY, PACKAGING], "notChecked": [NO_WHEEL, BY_ADDRESS]}]) == {
        "kind": "warning", "title": TITLE, "text": ONE % "Pack X", "hint": HINT, "confirm": "Install",
        "lists": [{"heading": "Downgrade", "items": DOWN[:1]}, {"heading": "Upgrade", "items": UP}, {"heading": "Lines not checked", "items": LINES}]}


def test_lines_that_were_not_checked_are_asked_about_when_no_package_is_known_to_change():
    assert question([{"name": "Pack X", "changes": [], "notChecked": [NO_WHEEL, BY_ADDRESS]}, {"name": "Pack Y", "changes": [], "notChecked": []}]) == {
        "kind": "warning", "title": "Dependencies not checked", "confirm": "Install anyway",
        "text": "What some requirements of 'Pack X' install is not known.", "hint": NOT_KNOWN_HINT,
        "lists": [{"heading": "Lines not checked", "items": LINES}]}


def test_the_lines_of_several_nodepacks_that_were_not_checked_are_listed_by_nodepack_with_their_changes():
    assert question([{"name": "Pack X", "changes": [PACKAGING], "notChecked": [NO_WHEEL]}, {"name": "Pack Y", "changes": [], "notChecked": [BY_ADDRESS]},
                     {"name": "Pack Z", "failure": NOT_FETCHED}]) == {
        "kind": "warning", "title": TITLE, "text": ONE % "Pack X", "hint": HINT, "confirm": "Install",
        "lists": [{"heading": "Pack X", "items": UP}, {"heading": "Pack X: lines not checked", "items": LINES[:1]},
                  {"heading": "Pack Y: lines not checked", "items": LINES[1:]},
                  {"heading": "Not checked", "kind": "error", "items": [{"name": "Pack Z", "reason": NOT_FETCHED["reason"]}]}]}


def test_lines_of_several_nodepacks_that_were_not_checked_are_asked_about_when_no_package_is_known_to_change():
    asked = question([{"name": "Pack X", "changes": [], "notChecked": [NO_WHEEL]}, {"name": "Pack Y", "changes": [], "notChecked": [BY_ADDRESS]}])

    assert (asked["title"], asked["text"], asked["confirm"]) == (
        "Dependencies not checked", "What some requirements of these nodepacks install is not known.", "Install anyway")
    assert asked["lists"] == [{"heading": "Pack X: lines not checked", "items": LINES[:1]}, {"heading": "Pack Y: lines not checked", "items": LINES[1:]}]
