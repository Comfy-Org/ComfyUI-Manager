import json
import os
from pathlib import Path

import pytest

from js_lift import NODE, JsSource, run_node, slice_braced, slice_object_entry
from test_pack_with_two_mappings import served

JS = JsSource(Path(os.environ.get("MANAGER_JS_DIR") or (Path(__file__).resolve().parent.parent / "comfyui_manager" / "js")))
MANAGER = "custom-nodes-manager.js"


def nodes_column_and_list_text(states, mappings):
    source = JS.text(MANAGER)
    nodes_column = slice_object_entry(source, 'id: "nodes"')
    show_nodes = source[source.index("\tshowNodes(d) {"):source.index("\tasync loadNodes(node_packs) {")]
    rows = {key: {"key": key, "title": key, "hash": key, "state": state} for key, state in states.items()}
    script = "\n".join([
        JS.lift_declaration("common.js", "export function sanitizeHTML("),
        "const icons = {conflicts: '<svg></svg>'};",
        "const manager_instance = {datasrc_combo: {value: 'cache'}};",
        "const fetchData = async () => ({data: %s});" % json.dumps(served(mappings)),
        "const text = (html) => html.replace(/<[^>]+>/g, ' ').replace(/\\s+/g, ' ').trim();",
        "const column = {%s};" % nodes_column,
        "const manager = {showStatus() {}, flyover: {show(title, body) { manager.list = body; }},",
        slice_braced(source, "\tasync loadNodes(node_packs) ") + ",",
        show_nodes + "};",
        "const rows = %s;" % json.dumps(rows),
        "await manager.loadNodes(rows);",
        "console.log(JSON.stringify(Object.fromEntries(Object.entries(rows).map(([key, row]) => {",
        "    manager.list = '';",
        "    manager.showNodes({rowItem: row});",
        "    return [key, [text(column.formatter(row.nodes, row, column)), text(manager.list)]];",
        "}))));",
    ])
    return {key: tuple(value) for key, value in run_node(script).items()}


SHARED = {"A": [["X"], {}], "B": [["X"], {}]}
CASES = {
    "an enabled pack and a pack that is not installed": (
        {"A": "enabled", "B": "not-installed"}, SHARED,
        {"A": ("1 node", "1 X"),
         "B": ("1 node 1 potential conflict", "1 X Potential conflict if installed/enabled with A")}),
    "an enabled pack and a disabled pack": (
        {"A": "enabled", "B": "disabled"}, SHARED,
        {"A": ("1 node", "1 X"),
         "B": ("1 node 1 potential conflict", "1 X Potential conflict if installed/enabled with A")}),
    "two enabled packs": (
        {"A": "enabled", "B": "enabled"}, SHARED,
        {"A": ("1 node 1 conflict", "1 X Conflict with enabled packs B"),
         "B": ("1 node 1 conflict", "1 X Conflict with enabled packs A")}),
    "a disabled pack and a pack that is not installed": (
        {"A": "disabled", "B": "not-installed"}, SHARED,
        {"A": ("1 node", "1 X"), "B": ("1 node", "1 X")}),
    "a disabled pack beside two enabled packs, one of which lists a node twice": (
        {"A": "enabled", "B": "enabled", "C": "disabled"},
        {"A": [["Shared", "Shared", "Own"], {}], "B": [["Shared"], {}], "C": [["Shared"], {}]},
        {"A": ("2 nodes 1 conflict", "1 Shared Conflict with enabled packs B 2 Own"),
         "B": ("1 node 1 conflict", "1 Shared Conflict with enabled packs A"),
         "C": ("1 node 1 potential conflict", "1 Shared Potential conflict if installed/enabled with A , B")}),
    "an enabled pack whose node only a pack without a row lists": (
        {"A": "enabled"}, SHARED,
        {"A": ("1 node", "1 X")}),
    "packs found by the end of their URL and by their title": (
        {"A": "enabled", "B": "disabled"},
        {"https://example.invalid/A": [["X"], {}], "other": [["X"], {"title_aux": "B"}]},
        {"A": ("1 node", "1 X"),
         "B": ("1 node 1 potential conflict", "1 X Potential conflict if installed/enabled with A")}),
}


@pytest.mark.skipif(NODE is None, reason="node is required to execute the lifted production JS")
@pytest.mark.parametrize("states, mappings, expected", CASES.values(), ids=CASES.keys())
def test_only_an_enabled_pack_is_a_conflict_and_any_other_pack_sees_a_potential_one(states, mappings, expected):
    assert nodes_column_and_list_text(states, mappings) == expected
