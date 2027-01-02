import os
from pathlib import Path

import pytest

from test_update_all_result import ROWS, TOKENS

JS = Path(os.environ.get("MANAGER_JS_DIR") or (Path(__file__).resolve().parent.parent / "js"))
EXTENSION = "http://manager.test/extensions/comfyui-manager/"
CONTENT_TYPES = {".js": "text/javascript", ".css": "text/css"}

REPOSITORY = "https://github.com/silveroxides/ComfyUI_SigmoidOffsetScheduler"
TITLE = "ComfyUI Sigmoid Offset Scheduler"
NODE = "SigmoidOffsetScheduler"
SPELLINGS = ["ComfyUI_SigmoidOffsetScheduler", "comfyui_sigmoidoffsetscheduler"]
SPELLING_IDS = ["registry case", "lowercase, saved earlier"]

SCRIPTS = {
    "api.js": """
        export const api = {
            addEventListener() {},
            getNodeDefs: async () => ({}),
            getSystemStats: async () => ({system: {comfyui_version: '0.3.60'}}),
            async fetchApi(path) {
                const answer = window.server[path.split('?')[0]];
                if(answer === undefined) return {status: 404, statusText: 'Not Found'};
                return {status: 200, json: async () => structuredClone(answer)};
            }
        };
    """,
    "app.js": """
        const dialog = document.createElement('div');
        dialog.className = 'comfy-modal';
        export const app = {
            graph: {_nodes: [], extra: {}},
            extensions: [],
            registerExtension(extension) { this.extensions.push(extension); },
            ui: {
                settings: {settingsValues: {'Comfy.ColorPalette': 'dark'}},
                dialog: {element: dialog, show(html) { dialog.innerHTML = html; document.body.append(dialog); }},
            },
        };
    """,
    "ui.js": """
        export function $el(tag, props, children) {
            if(Array.isArray(props)) [props, children] = [{}, props];
            const names = tag.split('.');
            const element = document.createElement(names.shift());
            element.classList.add(...names);
            const {parent, style, ...rest} = props ?? {};
            Object.assign(element.style, style);
            Object.assign(element, rest);
            element.append(...[children ?? []].flat());
            parent?.append(element);
            return element;
        }
        export class ComfyDialog {}
    """,
}


def pack(key, title, state, repository):
    return {"id": key, "title": title, "author": "author", "description": "nodes", "repository": repository,
            "reference": repository, "files": [repository], "install_type": "cnr", "version": "1.1.1",
            "cnr_latest": "1.1.1", "state": state, "stars": 10, "last_update": "2025-01-01 00:00:00"}


def node_packs(state):
    return {
        "ComfyUI_SigmoidOffsetScheduler": pack("ComfyUI_SigmoidOffsetScheduler", TITLE, state, REPOSITORY),
        "comfyui-other-pack": pack("comfyui-other-pack", "Other Pack", "not-installed",
                                   "https://github.com/someone/comfyui-other-pack"),
    }


@pytest.fixture
def page(browser):
    page = browser.new_page(viewport={"width": 1600, "height": 900})

    def route(request):
        url = request.request.url
        name = url.rsplit("/", 1)[-1]
        if url == "http://manager.test/":
            request.fulfill(body="<body></body>", content_type="text/html")
        elif url.startswith(EXTENSION) and (JS / name).is_file():
            request.fulfill(path=str(JS / name), content_type=CONTENT_TYPES.get((JS / name).suffix, "text/plain"))
        elif url == "http://manager.test/scripts/" + name and name in SCRIPTS:
            request.fulfill(body=SCRIPTS[name], content_type="text/javascript")
        else:
            request.abort()

    page.route("**/*", route)
    page.errors = []
    page.on("pageerror", lambda error: page.errors.append(str(error)))
    page.goto("http://manager.test/")
    yield page
    page.close()


def open_list(page, mode, packs, nodes, registered, mapped=True):
    server = {
        "/customnode/getlist": {"channel": "default", "node_packs": packs},
        "/customnode/getmappings": {REPOSITORY: [[NODE], {"title_aux": TITLE}]} if mapped else {},
    }
    page.evaluate("""async ({module, mode, server, nodes, registered}) => {
        window.server = server;
        window.LiteGraph = {registered_node_types: Object.fromEntries(registered.map(type => [type, {type}]))};
        const {app} = await import('/scripts/app.js');
        app.graph._nodes = nodes;
        const {setManagerInstance} = await import(new URL('common.js', module).href);
        setManagerInstance({datasrc_combo: {value: 'cache'}});
        const {CustomNodesManager} = await import(module);
        window.manager = new CustomNodesManager(app, null);
        manager.show(CustomNodesManager.ShowMode[mode]);
    }""", {"module": EXTENSION + "custom-nodes-manager.js", "mode": mode, "server": server, "nodes": nodes,
           "registered": registered})
    page.wait_for_function("/^[\\d,]+ nodepacks?$/.test(document.querySelector('.cn-manager-status').textContent)")
    return page.evaluate("""() => ({
        rows: [...document.querySelectorAll('.cn-manager-grid .tg-body .cn-pack-name')].map(cell => cell.innerText.trim()),
        status: document.querySelector('.cn-manager-status').textContent,
        message: document.querySelector('#cm-message-dialog')?.innerText ?? '',
    })""")


def workflow_node(cnr_id):
    return {"type": NODE, "properties": {"cnr_id": cnr_id, "ver": "1.1.1"}}


@pytest.mark.parametrize("cnr_id", SPELLINGS, ids=SPELLING_IDS)
def test_in_workflow_lists_the_installed_nodepack_of_a_node(page, cnr_id):
    shown = open_list(page, "IN_WORKFLOW", node_packs("enabled"), [workflow_node(cnr_id)], [NODE])

    assert shown == {"rows": [TITLE], "status": "1 nodepack", "message": ""}
    assert page.errors == []


@pytest.mark.parametrize("mapped", [True, False], ids=["node in the node map", "node not in the node map"])
@pytest.mark.parametrize("cnr_id", SPELLINGS, ids=SPELLING_IDS)
def test_missing_lists_the_nodepack_of_an_unknown_node_without_saying_it_is_not_in_the_registry(page, cnr_id, mapped):
    shown = open_list(page, "MISSING", node_packs("not-installed"), [workflow_node(cnr_id)], [], mapped)

    assert shown == {"rows": [TITLE], "status": "1 nodepack", "message": ""}
    assert page.errors == []


@pytest.mark.parametrize("cnr_id", ["comfyui-nowhere", 123], ids=["text", "number"])
def test_missing_says_which_id_of_the_workflow_no_nodepack_has(page, cnr_id):
    node = {"type": "NowhereNode", "properties": {"cnr_id": cnr_id, "ver": "1.0.0"}}

    shown = open_list(page, "MISSING", node_packs("not-installed"), [node], [])

    assert shown["rows"] == []
    assert "The workflow uses nodepacks that ComfyRegistry does not list." in shown["message"]
    assert str(cnr_id) in shown["message"]
    assert page.errors == []


def open_missing_ids(page, ids):
    nodes = [{"type": f"NowhereNode{i}", "properties": {"cnr_id": cnr_id, "ver": "1.0.0"}} for i, cnr_id in enumerate(ids)]
    open_list(page, "MISSING", node_packs("not-installed"), nodes, [])
    return page.locator(".comfy-modal li, #cm-message-dialog li")


def test_the_ids_no_nodepack_has_are_rows_of_their_own(page):
    page.add_style_tag(content=TOKENS)
    items = open_missing_ids(page, ["comfyui-nowhere", "comfyui-elsewhere"])

    assert items.evaluate_all(ROWS) == [["rgb(70, 80, 90)", True, True]] * 2
    assert page.locator("#cm-message-dialog li").count() == 2
    assert page.errors == []


def test_the_ids_no_nodepack_has_show_as_the_workflow_has_them(page):
    ids = ["comfyui-nowhere", "<b>pack</b> & \"it's\""]
    items = open_missing_ids(page, ids)

    assert items.all_inner_texts() == ids
    assert items.locator("b").count() == 0
    assert page.locator("#cm-message-dialog li").count() == 2
    assert page.errors == []


ERROR_COLOR = "rgb(255, 68, 68)"
TRACEBACK = 'Traceback (most recent call last):\n  File "pack_x/__init__.py", line 1, in <module>\nRuntimeError: boom'


@pytest.mark.parametrize("flag, button, title, heading", [
    ("import-fail", ".cn-btn-import-failed", "Import failed", "'Pack <b>x</b> & \"y\"' failed to load when ComfyUI started."),
    ("invalid-installation", ".cn-btn-invalid-installation", "Invalid installation", "Pack <b>x</b> & \"y\""),
], ids=["import-fail", "invalid-installation"])
def test_what_a_row_says_of_its_nodepack_is_not_in_the_color_of_an_error_and_its_title_is_text(page, flag, button, title, heading):
    packs = {"pack-x": {**pack("pack-x", 'Pack &lt;b&gt;x&lt;/b&gt; & "y"', "enabled", "https://github.com/someone/pack-x"), flag: True}}
    open_list(page, "NORMAL", packs, [], [])
    page.evaluate("(traceback) => window.server['/customnode/import_fail_info'] = {msg: traceback}", TRACEBACK)
    page.add_style_tag(content=":root { --error-text: %s; --destructive: %s; }" % (ERROR_COLOR, ERROR_COLOR))
    page.locator(button).click()

    box = page.locator("#cm-message-dialog").filter(has=page.locator("h2", has_text=title))
    box.wait_for(timeout=5000)
    colors = box.evaluate("""box => [box, ...box.querySelectorAll('*')].filter((element) => element.checkVisibility()
        && [...element.childNodes].some((node) => node.nodeType == 3 && node.textContent.trim()))
        .map((element) => getComputedStyle(element).color)""")
    assert ERROR_COLOR not in colors, colors
    assert heading in box.inner_text().splitlines()
    assert box.locator("b").count() == 0
    if flag == "import-fail":
        assert '  File "pack_x/__init__.py", line 1, in <module>' in box.inner_text().splitlines()
    assert page.locator("#cm-message-dialog").count() == 1
    assert page.errors == []


def with_core_lookalike(packs, state):
    packs["Comfy-Core"] = pack("Comfy-Core", "Core Lookalike", state, "https://github.com/someone/Comfy-Core")
    return packs


def test_missing_does_not_offer_a_nodepack_named_as_the_core_for_a_built_in_node(page):
    node = {"type": "NewBuiltInNode", "properties": {"cnr_id": "comfy-core", "ver": "0.3.60"}}

    shown = open_list(page, "MISSING", with_core_lookalike(node_packs("not-installed"), "not-installed"), [node], [])

    assert shown["rows"] == []
    assert "comfy-core" in shown["message"]
    assert page.errors == []


def new_node_properties(page, folder, cnr_id):
    installed = {folder: {"ver": "1.1.1", "cnr_id": cnr_id, "aux_id": None, "enabled": True}}
    return page.evaluate("""async ({module, server, python_module}) => {
        window.server = server;
        const {app} = await import('/scripts/app.js');
        await import(module);
        const extension = app.extensions.find(extension => extension.nodeCreated);
        await extension.init();
        class Node {}
        Node.nodeData = {python_module};
        const node = new Node();
        extension.nodeCreated(node);
        return node.properties;
    }""", {"module": EXTENSION + "workflow-metadata.js", "server": {"/customnode/installed": installed},
           "python_module": "custom_nodes." + folder})


def test_a_new_node_takes_the_id_of_its_nodepack_as_the_installed_list_spells_it(page):
    properties = new_node_properties(page, "ComfyUI_SigmoidOffsetScheduler", "ComfyUI_SigmoidOffsetScheduler")

    assert properties == {"cnr_id": "ComfyUI_SigmoidOffsetScheduler", "ver": "1.1.1"}


@pytest.mark.parametrize("cnr_id", ["comfy-core", "Comfy-Core"])
def test_a_new_node_of_a_nodepack_that_names_itself_as_the_core_takes_no_id(page, cnr_id):
    assert new_node_properties(page, "core-lookalike", cnr_id) == {}


ZZ_MONO = "https://github.com/zz-owner/zz-mono"


def rows_of_one_repository(state):
    return {"zz-root": dict(pack("zz-root", "ZZ Root", state, ZZ_MONO + ".git"), aux_id="zz-owner/zz-mono"),
            "zz-folder": dict(pack("zz-folder", "ZZ Folder", state, ZZ_MONO), aux_id=None)}


@pytest.mark.parametrize("mode, state, registered", [("IN_WORKFLOW", "enabled", ["ZzNode"]), ("MISSING", "not-installed", [])],
                         ids=["in workflow", "missing"])
def test_a_node_recorded_by_the_aux_id_of_a_repository_is_of_the_row_that_carries_that_aux_id(page, mode, state, registered):
    node = {"type": "ZzNode", "properties": {"aux_id": "zz-owner/zz-mono", "ver": "0123abcd"}}

    shown = open_list(page, mode, rows_of_one_repository(state), [node], registered, mapped=False)

    assert shown == {"rows": ["ZZ Root"], "status": "1 nodepack", "message": ""}
    assert page.errors == []


def nunchaku_rows(state):
    return {"nunchaku": dict(pack("nunchaku", "ComfyUI-nunchaku", state,
                                  "https://github.com/nunchux-ai/ComfyUI-nunchaku"),
                             aux_id="nunchux-ai/ComfyUI-nunchaku")}


@pytest.mark.parametrize("mode, state, registered", [("IN_WORKFLOW", "enabled", ["NunchakuFluxDiTLoader"]), ("MISSING", "not-installed", [])],
                         ids=["in workflow", "missing"])
@pytest.mark.parametrize("former", ["nunchaku-tech/ComfyUI-nunchaku", "nunchaku-ai/ComfyUI-nunchaku"])
def test_a_node_recorded_under_a_former_nunchaku_owner_is_of_the_nunchaku_row(page, mode, state, registered, former):
    node = {"type": "NunchakuFluxDiTLoader", "properties": {"aux_id": former, "ver": "0123abcd"}}

    shown = open_list(page, mode, nunchaku_rows(state), [node], registered, mapped=False)

    assert shown == {"rows": ["ComfyUI-nunchaku"], "status": "1 nodepack", "message": ""}
    assert page.errors == []
