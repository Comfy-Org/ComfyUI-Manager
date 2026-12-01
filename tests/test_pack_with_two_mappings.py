import json
import os
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

from js_lift import NODE, JsSource, run_node, slice_braced, slice_object_entry

JS = JsSource(Path(os.environ.get("MANAGER_JS_DIR") or (Path(__file__).resolve().parent.parent / "comfyui_manager" / "js")))
MANAGER = "custom-nodes-manager.js"

pytestmark = pytest.mark.skipif(NODE is None, reason="node is required to execute the lifted production JS")


class NodesFlyover(HTMLParser):
    def __init__(self):
        super().__init__()
        self.nodes = {}
        self.open = []
        self.row = None

    def handle_starttag(self, tag, attrs):
        if tag == "div":
            self.open.append((dict(attrs).get("class") or "").split())

    def handle_endtag(self, tag):
        if tag == "div":
            self.open.pop()

    def handle_data(self, data):
        if self.open and "cn-nodes-name" in self.open[-1]:
            self.row = data
            self.nodes[data] = []
        elif self.open and "cn-nodes-pack" in self.open[-1] and self.row is not None:
            self.nodes[self.row].append(data)


def shown(packs, mappings):
    source = JS.text(MANAGER)
    column = slice_object_entry(source, 'id: "nodes",')
    script = """
        %s
        %s
        const formatter = %s;
        const manager_instance = {datasrc_combo: {value: 'cache'}};
        const fetchData = async () => ({data: %s});
        const manager = {
            showStatus() {},
            flyover: {show(title, body) { manager.body = body; }},
            %s,
            %s
        };
        const packs = %s;
        await manager.loadNodes(packs);
        const rows = {};
        for (const [key, rowItem] of Object.entries(packs)) {
            manager.body = '';
            manager.showNodes({rowItem});
            rows[key] = {column: String(formatter(null, rowItem, {})), flyover: manager.body};
        }
        console.log(JSON.stringify(rows));
    """ % (JS.lift_declaration("common.js", "export function sanitizeHTML("),
           JS.lift_declaration("common.js", "export const icons = "),
           column[column.index("formatter:") + len("formatter:"):].strip(),
           json.dumps(mappings),
           slice_braced(source, "\tasync loadNodes(node_packs) "),
           JS.lift_span(MANAGER, "\tshowNodes(d) {", "\t\tthis.flyover.show(titleHtml, bodyHtml);\n\t}"),
           json.dumps({key: {"key": key, "title": key, "hash": key, "state": "enabled"} for key in packs}))
    view = {}
    for key, row in run_node(script).items():
        flyover = NodesFlyover()
        flyover.feed(row["flyover"])
        view[key] = {"column": " ".join(re.sub(r"<[^>]+>", " ", row["column"]).split()), "nodes": flyover.nodes}
    return view


def test_the_nodes_of_both_mappings_are_shown_and_each_conflict_names_its_peer():
    view = shown(["A", "B"], {
        "https://example.invalid/A": [["Shared"], {}],
        "other": [["Own"], {"title_aux": "A"}],
        "B": [["Shared"], {}],
    })

    assert view == {
        "A": {"column": "2 nodes 1 conflict", "nodes": {"Shared": ["B"], "Own": []}},
        "B": {"column": "1 node 1 conflict", "nodes": {"Shared": ["A"]}},
    }


def test_a_node_in_both_mappings_of_a_pack_is_no_conflict_with_itself():
    view = shown(["A"], {
        "https://example.invalid/A": [["Shared"], {}],
        "other": [["Shared"], {"title_aux": "A"}],
    })

    assert view == {"A": {"column": "1 node", "nodes": {"Shared": []}}}


def test_a_node_in_both_mappings_of_a_pack_names_another_pack_once():
    view = shown(["A", "B"], {
        "https://example.invalid/A": [["Shared"], {}],
        "other": [["Shared"], {"title_aux": "A"}],
        "B": [["Shared"], {}],
    })

    assert view == {
        "A": {"column": "1 node 1 conflict", "nodes": {"Shared": ["B"]}},
        "B": {"column": "1 node 1 conflict", "nodes": {"Shared": ["A"]}},
    }
