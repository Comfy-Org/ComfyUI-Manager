import asyncio
import json
import os
import re
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace

import pytest

from _install_flags_testutil import import_reader
from js_lift import NODE, JsSource, run_node, slice_braced, slice_object_entry
from legacy_html_testutil import PACKAGE, load_functions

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


def served(node_map):
    """What the legacy server answers to /v2/customnode/getmappings for the node map, when the registry has none of its repositories."""
    async def get_data_by_mode(mode, filename):
        return json.loads(json.dumps(node_map))

    legacy = import_reader('legacy')
    core = SimpleNamespace(get_data_by_mode=get_data_by_mode, map_to_unified_keys=load_functions(PACKAGE / 'legacy/manager_core.py', {'map_to_unified_keys'}, {
        'unified_manager': legacy.UnifiedManager(), 'unknown_node_id': legacy.unknown_node_id})['map_to_unified_keys'])
    server = load_functions(PACKAGE / 'legacy/manager_server.py', {'fetch_customnode_mappings', 'nickname_filter'}, {
        'core': core, 're': re, 'routes': SimpleNamespace(get=lambda path: lambda function: function),
        'nodes': SimpleNamespace(NODE_CLASS_MAPPINGS={}), 'web': SimpleNamespace(json_response=lambda body, content_type: body)})
    return asyncio.run(server['fetch_customnode_mappings'](SimpleNamespace(rel_url=SimpleNamespace(query={'mode': 'cache'}))))


def shown(packs, mappings, fields={}):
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
           json.dumps(served(mappings)),
           slice_braced(source, "\tasync loadNodes(node_packs) "),
           JS.lift_span(MANAGER, "\tshowNodes(d) {", "\t\tthis.flyover.show(titleHtml, bodyHtml);\n\t}"),
           json.dumps({key: {"key": key, "title": key, "hash": key, "state": "enabled", **fields.get(key, {})} for key in packs}))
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


def test_a_mapping_of_another_repository_with_the_same_name_is_not_listed():
    view = shown(["zz-dup"], {
        "zz-dup": [["ZzDupOwn"], {}],
        "https://github.com/zz-beta/zz-dup": [["ZzDupBeta"], {}],
    }, {"zz-dup": {"repository": "https://github.com/zz-alpha/zz-dup"}})

    assert view == {"zz-dup": {"column": "1 node", "nodes": {"ZzDupOwn": []}}}


def test_a_mapping_that_names_a_pack_by_title_is_not_listed_beside_its_own():
    view = shown(["zz-dup"], {
        "https://github.com/zz-alpha/zz-dup": [["ZzDupOwn"], {}],
        "https://github.com/zz-beta/zz-dup-fork": [["ZzDupFork"], {"title_aux": "zz-dup"}],
    }, {"zz-dup": {"repository": "https://github.com/zz-alpha/zz-dup"}})

    assert view == {"zz-dup": {"column": "1 node", "nodes": {"ZzDupOwn": []}}}


def test_a_pack_without_a_mapping_of_its_own_lists_the_one_that_names_it():
    view = shown(["zz-moved"], {
        "https://github.com/zz-alpha/zz-moved": [["ZzMovedA", "ZzMovedB"], {}],
    }, {"zz-moved": {"repository": "https://github.com/zz-gamma/zz-moved"}})

    assert view == {"zz-moved": {"column": "2 nodes", "nodes": {"ZzMovedA": [], "ZzMovedB": []}}}


def test_a_pack_without_a_mapping_of_its_own_lists_every_one_that_names_it():
    view = shown(["zz-moved"], {
        "https://github.com/zz-alpha/zz-moved": [["ZzMovedA"], {}],
        "https://github.com/zz-beta/zz-moved-fork": [["ZzMovedFork"], {"title_aux": "zz-moved"}],
    }, {"zz-moved": {"repository": "https://github.com/zz-gamma/zz-moved"}})

    assert view == {"zz-moved": {"column": "2 nodes", "nodes": {"ZzMovedA": [], "ZzMovedFork": []}}}


@pytest.mark.parametrize("row, url", [
    ({"repository": "https://github.com/zz-alpha/zz-pack"}, "https://github.com/zz-alpha/zz-pack"),
    ({"repository": "https://github.com/zz-alpha/zz-pack/"}, "https://github.com/zz-alpha/zz-pack"),
    ({"repository": "https://github.com/zz-alpha/zz-pack.git"}, "https://github.com/zz-alpha/zz-pack"),
    ({"repository": "https://github.com/ZZ-Alpha/zz-pack"}, "https://github.com/zz-alpha/zz-pack"),
    ({"repository": "https://github.com/zz-alpha/zz-pack"}, "https://github.com/ZZ-Alpha/zz-pack"),
], ids=["same", "trailing-slash", "dot-git", "case-of-row", "case-of-key"])
def test_the_mappings_of_a_pack_by_its_key_and_by_its_url_are_both_listed(row, url):
    view = shown(["zz-pack"], {
        "zz-pack": [["ZzPackByKey"], {}],
        url: [["ZzPackByUrl"], {}],
    }, {"zz-pack": row})

    assert view == {"zz-pack": {"column": "2 nodes", "nodes": {"ZzPackByKey": [], "ZzPackByUrl": []}}}


def test_a_node_of_another_repository_is_no_conflict_and_a_node_of_its_own_still_is():
    view = shown(["zz-dup", "zz-other"], {
        "zz-dup": [["ZzDupOwn", "ZzShared"], {}],
        "https://github.com/zz-beta/zz-dup": [["ZzBetaShared"], {}],
        "zz-other": [["ZzShared", "ZzBetaShared"], {}],
    }, {"zz-dup": {"repository": "https://github.com/zz-alpha/zz-dup"}})

    assert view == {
        "zz-dup": {"column": "2 nodes 1 conflict", "nodes": {"ZzDupOwn": [], "ZzShared": ["zz-other"]}},
        "zz-other": {"column": "2 nodes 1 conflict", "nodes": {"ZzShared": ["zz-dup"], "ZzBetaShared": []}},
    }


@pytest.mark.parametrize("url", ["https://github.com/zz-alpha/zz-pack.git", "https://github.com/zz-alpha/zz-pack/"], ids=[".git", "a slash at the end"])
def test_a_pack_of_the_node_list_written_with_git_or_a_slash_lists_the_nodes_of_its_mapping(url):
    view = shown(["zz-pack", "zz-other"], {
        url: [["ZzPackNode", "ZzShared"], {}],
        "zz-other": [["ZzShared"], {}],
    }, {"zz-pack": {"repository": url}})

    assert view == {
        "zz-pack": {"column": "2 nodes 1 conflict", "nodes": {"ZzPackNode": [], "ZzShared": ["zz-other"]}},
        "zz-other": {"column": "1 node 1 conflict", "nodes": {"ZzShared": ["zz-pack"]}},
    }
