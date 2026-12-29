import json
import os
from pathlib import Path

import pytest

from js_lift import NODE, JsSource, run_node, slice_braced

JS = JsSource(Path(os.environ.get("MANAGER_JS_DIR") or (Path(__file__).resolve().parent.parent / "comfyui_manager" / "js")))

pytestmark = pytest.mark.skipif(NODE is None, reason="node is required to execute the lifted production JS")

BATCH = "/v2/manager/queue/batch"
WARNING = ("This forcibly installs the dependencies of %s, "
           "which can change Python packages that other nodepacks depend on and break them.")
ONE = "Try fix %s? " + WARNING % "the nodepack"
SEVERAL = "Try fix %d nodepacks? " + WARNING % "these nodepacks"


def click(mode, answer, packs=1, title=None):
    source = JS.text("custom-nodes-manager.js")
    script = """
        %(sanitize_html)s
        %(dependency_question)s
        const requested = [], questions = [], loading = [];
        const api = {fetchApi: async (path, options) => {
            requested.push([path, options?.body ? JSON.parse(options.body) : null]);
            const answer = path == '%(batch)s' ? {failed: []} : 'none';
            return {ok: true, status: 200, json: async () => answer, text: async () => answer};
        }};
        const managerFetch = api.fetchApi;
        const customConfirm = async (question) => { questions.push(question); return %(answer)s; };
        const show_message = async () => true, show_no_connection = () => {}, showTerminal = () => {};
        const NO_CONNECTION = 'no connection';
        const generateUUID = () => 'the batch';
        const rows = Object.fromEntries(Array.from({length: %(packs)d}, (_, i) =>
            ['row ' + i, {hash: 'row ' + i, title: 'Pack ' + i, originalData: {id: 'pack-' + i, version: '1.0.0'}}]));
        const page = {
            %(install_nodes)s,
            element: {querySelector: () => ({innerHTML: ''}), querySelectorAll: () => []},
            grid: {getRowItemBy: (key, hash) => rows[hash], scrollRowIntoView() {}},
            focusInstall: () => true, showError() {}, showStatus() {}, showStop() {},
        };
        const target = {classList: {add: (name) => loading.push(name), remove: (name) => loading.splice(loading.indexOf(name), 1)}};
        await page.installNodes(Object.keys(rows), {target, label: 'Try fix', mode: %(mode)s}, %(title)s, null);
        console.log(JSON.stringify({questions, loading,
            requested: requested.filter(([path]) => path == '%(batch)s').map(([, {batch_id, ...lists}]) =>
                Object.fromEntries(Object.entries(lists).map(([kind, items]) => [kind, items.map((item) => item.id)])))}));
    """ % {
        "sanitize_html": JS.lift_declaration("common.js", "export function sanitizeHTML("),
        "dependency_question": slice_braced(source, "function dependencyQuestion(checks)"),
        "install_nodes": slice_braced(source, "\n\tasync installNodes(list, btn, title, selected_version)"),
        "batch": BATCH, "answer": json.dumps(answer), "packs": packs, "mode": json.dumps(mode),
        "title": "undefined" if title is None else json.dumps(title),
    }
    return run_node(script)


def test_try_fix_of_a_row_asks_once_with_the_warning_before_it_queues_the_fix():
    clicked = click("fix", True, title="Pack 0")

    assert clicked == {"questions": [ONE % "Pack 0"], "requested": [{"fix": ["pack-0"]}], "loading": ["cn-btn-loading"]}


@pytest.mark.parametrize("answer", [False, None], ids=["cancel", "closed"])
@pytest.mark.parametrize("packs, title, question", [(1, "Pack 0", ONE % "Pack 0"), (3, None, SEVERAL % 3)],
                         ids=["a row", "three selected"])
def test_try_fix_that_is_not_confirmed_queues_nothing(answer, packs, title, question):
    clicked = click("fix", answer, packs, title)

    assert clicked == {"questions": [question], "requested": [], "loading": []}


def test_try_fix_of_several_selected_nodepacks_asks_one_question_for_all_of_them():
    clicked = click("fix", True, packs=3)

    assert clicked == {"questions": [SEVERAL % 3], "requested": [{"fix": ["pack-0", "pack-1", "pack-2"]}],
                       "loading": ["cn-btn-loading"]}


def test_try_fix_of_one_selected_nodepack_counts_one_nodepack():
    clicked = click("fix", True, packs=1)

    assert clicked["questions"] == [ONE % "1 nodepack"]
    assert clicked["requested"] == [{"fix": ["pack-0"]}]


@pytest.mark.parametrize("mode, queued_as", [("install", "install"), ("switch", "install"), ("enable", "install"),
                                             ("disable", "disable"), ("update", "update")])
def test_an_action_that_is_not_try_fix_is_queued_without_the_warning(mode, queued_as):
    clicked = click(mode, False, title="Pack 0")

    assert clicked == {"questions": [], "requested": [{queued_as: ["pack-0"]}], "loading": ["cn-btn-loading"]}
