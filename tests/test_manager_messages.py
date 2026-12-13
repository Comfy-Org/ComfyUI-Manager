import json
import re
from dataclasses import dataclass, field, replace

import pytest

import test_update_all_result
from test_grid_highlight_escaping import browser  # noqa: F401 -- fixture
from test_update_all_result import ANSWERS, EXTENSION, JS, REBOOT, UPDATED, finish, open_menu, queue_requests

playwright = pytest.importorskip("playwright.sync_api")
page = test_update_all_result.page

MESSAGE = "#cm-message-dialog"
GIT_URL = "/customnode/install/git_url"
PIP = "/customnode/install/pip"
URL = "https://example.test/someone/pack"
PLAIN_TEXT = {"contentType": "text/plain"}


def message(page, title):
    try:
        page.wait_for_function("(title) => document.querySelector('#cm-message-dialog h2')?.innerText.trim() == title", arg=title, timeout=5000)
    except playwright.TimeoutError:
        shown = page.evaluate("() => [...document.querySelectorAll('#cm-message-dialog, .comfy-modal')].filter((box) => box.checkVisibility()).map((box) => box.innerText)")
        raise AssertionError(f"{title!r} is not shown; shown: {shown!r}") from None
    assert page.evaluate("errors") == []
    assert page.locator(".comfy-modal").filter(visible=True).count() == 0
    return page.locator(MESSAGE)


def kind_of(box):
    return box.evaluate("box => [...box.classList].find((name) => /^cm-message-(error|warning|done|info|progress)$/.test(name)).slice('cm-message-'.length)")


def items_of(box):
    return box.locator(".cm-message-list li").evaluate_all("items => items.map((item) => item.innerText.split('\\n'))")


def requested(page, path):
    return page.evaluate("requested.filter((request) => request.path == '%s').map((request) => request.body)" % path)


def install_by_git_url(page, url):
    page.once("dialog", lambda dialog: dialog.accept(url))
    page.get_by_role("button", name="Install via Git URL", exact=True).click()


def install_pip(page, packages):
    page.once("dialog", lambda dialog: dialog.accept(packages))
    page.get_by_role("button", name="Install PIP packages", exact=True).click()


def restart_and_confirm(page, box):
    box.get_by_role("button", name="Restart", exact=True).click()
    page.get_by_text("Are you sure you'd like to reboot the server?").wait_for()
    page.get_by_role("button", name="Confirm").click()
    page.wait_for_function("requested.some((request) => request.method == 'POST' && request.path == '%s')" % REBOOT)


@pytest.mark.parametrize("install, title, body", [
    (lambda page: install_by_git_url(page, URL), "Install scheduled", (GIT_URL, {"url": URL})),
    (lambda page: install_pip(page, "verify-package"), "Pip packages scheduled", (PIP, {"packages": "verify-package"})),
], ids=["git-url", "pip"])
def test_an_install_that_needs_a_restart_asks_for_it_beside_its_buttons(page, install, title, body):
    open_menu(page)
    install(page)

    box = message(page, title)
    assert requested(page, body[0]) == [body[1]]
    assert kind_of(box) == "done"
    assert box.locator(".cm-message-restart").inner_text().startswith("Restart ComfyUI to ")
    assert box.locator(".cm-message-body button:has-text('Restart')").count() == 0
    assert box.locator(".cm-message-footer button").evaluate_all("""buttons => buttons.map((button) => {
        const lines = new Set();
        const words = document.createTreeWalker(button, NodeFilter.SHOW_TEXT);
        while(words.nextNode()) {
            const range = document.createRange();
            range.selectNodeContents(words.currentNode);
            [...range.getClientRects()].forEach((rect) => lines.add(Math.round(rect.top)));
        }
        return [button.innerText.trim(), lines.size, button.classList.contains('cm-message-primary')];
    })""") == [["Close", 1, False], ["Restart", 1, True]]
    restart_and_confirm(page, box)


@pytest.mark.parametrize("install, typed, title", [
    (install_by_git_url, "https://example.test/someone/<b>pack</b>\"'", "Install scheduled"),
    (install_pip, "<b>pack</b> & \"x\" 'y'", "Invalid package list"),
], ids=["git-url", "pip"])
def test_what_was_typed_shows_apart_as_typed(page, install, typed, title):
    open_menu(page)
    install(page, typed)

    box = message(page, title)
    assert box.locator(".cm-message-detail pre").text_content() == typed
    assert box.locator("b").count() == 0


@pytest.mark.parametrize("status, title", [(200, "Install scheduled"), (400, "Nodepack not installed")], ids=["scheduled", "refused"])
def test_a_git_url_message_names_the_address_without_its_user_and_password(page, status, title):
    page.evaluate("window.statuses = {'%s': %d}; window.contentTypes = {'%s': 'text/plain'}" % (GIT_URL, status, GIT_URL))
    open_menu(page)
    install_by_git_url(page, "https://someone:a-token@git.example.test/someone/pack")

    shown = message(page, title).inner_text()
    assert "https://git.example.test/someone/pack" in shown
    assert "a-token" not in shown and "someone:" not in shown


def test_the_reason_the_server_gives_shows_with_what_it_is_about_and_is_text(page):
    page.evaluate("""async (module) => {
        window.requested = [];
        window.answers = {'/manager/queue/status': {is_processing: false}, '/manager/queue/uninstall': 'no <b>such</b> & "nodepack"'};
        window.statuses = {'/manager/queue/uninstall': 400};
        window.contentTypes = {'/manager/queue/uninstall': 'text/plain'};
        const { uninstallNodes } = await import(module);
        uninstallNodes([{title: 'Some Pack', name: 'some-pack'}]);
    }""", EXTENSION + "common.js")
    page.get_by_role("button", name="Confirm").click()

    box = message(page, "Nodepack not uninstalled")
    assert kind_of(box) == "error"
    assert items_of(box) == [["Some Pack", 'no <b>such</b> & "nodepack"']]
    assert box.locator("b").count() == 0


def test_a_long_text_without_a_place_to_break_stays_inside_the_message(page):
    long_url = "https://example.test/someone/" + "a" * 300
    page.evaluate("window.statuses = {'%s': 400}" % GIT_URL)
    open_menu(page)
    install_by_git_url(page, long_url)

    box = message(page, "Nodepack not installed")
    text = box.locator(".cm-message-list li span", has_text=long_url)
    assert text.evaluate("""text => [text.scrollWidth <= text.clientWidth,
        text.getBoundingClientRect().right <= text.closest('.cm-ui-dialog').getBoundingClientRect().right]""") == [True, True]


def test_a_new_message_takes_the_place_of_the_one_shown(page):
    page.evaluate("window.statuses = {'%s': 400}" % GIT_URL)
    open_menu(page)
    page.get_by_role("button", name="Update All", exact=True).click()
    queue_requests(page)
    install_by_git_url(page, URL)
    message(page, "Nodepack not installed")

    finish(page, {"comfyui-techstoolz": UPDATED})
    message(page, "Update All")
    assert page.locator(MESSAGE).count() == 1


def test_close_and_the_x_of_the_frame_take_the_message_away(page):
    page.evaluate("window.statuses = {'%s': 400}" % GIT_URL)
    open_menu(page)
    install_by_git_url(page, URL)
    message(page, "Nodepack not installed").get_by_role("button", name="Close", exact=True).last.click()
    assert page.locator(MESSAGE).count() == 0

    install_by_git_url(page, URL)
    message(page, "Nodepack not installed").locator(".cm-ui-close").click()
    assert page.locator(MESSAGE).count() == 0


@pytest.mark.parametrize("answer", [{"json": {"error": "security_level"}}, {"text": "Forbidden"}], ids=["json", "not-json"])
def test_a_refusal_without_a_message_of_its_own_says_it_is_not_allowed(page, answer):
    page.evaluate("""async ([module, answer]) => {
        window.requested = [];
        window.answers = {'/snapshot/restore': answer};
        window.statuses = {'/snapshot/restore': 403};
        const { handle403Response } = await import(module);
        const { api } = await import('/scripts/api.js');
        handle403Response(await api.fetchApi('/snapshot/restore', {method: 'POST'}));
    }""", [EXTENSION + "common.js", answer.get("json", answer.get("text"))])

    box = message(page, "Not allowed")
    assert kind_of(box) == "warning"
    assert "security_level" in box.locator(".cm-message-hint").inner_text()


@dataclass
class Message:
    id: str
    call: tuple
    trigger: str
    drive: str
    kind: str
    title: str
    says: tuple = ()
    restart: bool = False
    answers: dict = field(default_factory=dict)


PACK_URL = "https://github.com/someone/Other-Pack"
OTHER_PACK = {"id": "other-pack", "title": "Other Pack", "version": "nightly", "state": "disabled", "files": [PACK_URL],
              "repository": PACK_URL}
TRY_INSTALL = """
    await mod('cm-api.js');
    api.dispatchEvent(new CustomEvent('cm-api-try-install-customnode', {detail: {
        sender: 'Some Pack', msg: 'needed for the detector nodes',
        target: {title: 'Other Pack', installed: 'Disabled', files: ['%s'], id: 'other-pack'}}}));
""" % PACK_URL
QUEUE_IDLE = {"/manager/queue/status": {"json": {"is_processing": False}}}
UNINSTALL = """
    const { uninstallNodes } = await mod('common.js');
    await uninstallNodes([{title: 'Some Pack', name: 'some-pack'}]);
"""
UPDATE_ALL = """
    await mod('comfyui-manager.js');
    window.extension.commands.find((command) => command.id == 'Comfy.Manager.Menu.ToggleVisibility').function();
    await until(() => button('Update All'));
    button('Update All').click();
    await until(() => requested.some((request) => request.path == '/manager/queue/start'));
    api.dispatchEvent(new CustomEvent('cm-queue-status', {detail: {status: 'done', model_result: {},
        nodepack_result: {'comfyui-techstoolz': {msg: 'success', title: 'ComfyUI-TechsToolz', url: 'https://example.test/techstoolz'}}}}));
"""
COMPONENT = {"nodes": [], "links": [], "version": "1.0", "datetime": 1, "packname": "", "category": ""}
SAVE_COMPONENT = """
    app.graph.extra.groupNodes = {'pack::Pack Node': %s};
    const { ComponentBuilderDialog } = await mod('components-manager.js');
    const builder = new ComponentBuilderDialog();
    builder.target_node = {category: 'group nodes>workflow', comfyClass: 'workflow>pack::Pack Node'};
    builder.show();
    builder.save_button.click();
""" % json.dumps(COMPONENT)
PASTE_COMPONENTS = """
    await mod('components-manager.js');
    const data = new DataTransfer();
    data.setData('text/plain', JSON.stringify({kind: 'ComfyUI Components', timestamp: Date.now(),
        components: {'pack::one': %s, 'pack::two': %s}}));
    document.dispatchEvent(new ClipboardEvent('paste', {clipboardData: data}));
""" % (json.dumps(COMPONENT), json.dumps(COMPONENT))
NODE_LIST = """
    window.LiteGraph = {registered_node_types: {}};
    const { setManagerInstance } = await mod('common.js');
    setManagerInstance({datasrc_combo: {value: 'cache'}});
    const { CustomNodesManager } = await mod('custom-nodes-manager.js');
    window.cnm = CustomNodesManager.instance = new CustomNodesManager(app, null);
    cnm.show(CustomNodesManager.ShowMode.%s);
    await until(() => /^[\\d,]+ nodepacks?$/.test(document.querySelector('.cn-manager-status')?.textContent));
"""


def node_list(pack):
    return {"/customnode/getlist": {"json": {"channel": "default", "node_packs": {pack["id"]: pack}}},
            "/customnode/getmappings": {"json": {}}, **QUEUE_IDLE}


def usage_list():
    return {**node_list(row_pack(state="enabled")), "/customnode/get_node_types_in_workflows": {"status": 204}}


def row_pack(**fields):
    return {"id": "pack-x", "title": "Pack X", "author": "someone", "description": "nodes", "reference": PACK_URL,
            "repository": PACK_URL, "files": [PACK_URL], "install_type": "git-clone", "version": "unknown",
            "state": "not-installed", "stars": 1, "last_update": "2025-01-01 00:00:00", **fields}


ROW_BUTTON = NODE_LIST % "NORMAL" + """
    document.querySelector('.cn-manager-grid %s').click();
"""
QUEUE_ENDS = """
    window.onRequest = (request) => request.path == '/manager/queue/start' && setTimeout(() =>
        api.dispatchEvent(new CustomEvent('cm-queue-status', {detail: {status: 'done', %s}})), 50);
"""
MODEL = {"name": "Model A", "type": "checkpoint", "base": "SD1.5", "save_path": "default", "filename": "a.safetensors",
         "url": "https://example.test/a.safetensors", "size": "1KB", "installed": "False", "description": "a model",
         "reference": "https://example.test/a"}
MANAGER_MENU = """
    const { setManagerInstance } = await mod('common.js');
    setManagerInstance({datasrc_combo: {value: 'cache'}});
"""
MODEL_LIST = MANAGER_MENU + """
    const { ModelManager } = await mod('model-manager.js');
    ModelManager.instance = new ModelManager(app, null);
    ModelManager.instance.show();
    await until(() => document.querySelector('.cmm-manager-grid button[mode="install"]'));
    document.querySelector('.cmm-manager-grid button[mode="install"]').click();
"""
USAGE = MANAGER_MENU + """
    const { NodeUsageAnalyzer } = await mod('node-usage-analyzer.js');
    const analyzer = NodeUsageAnalyzer.instance = new NodeUsageAnalyzer(app, null);
    analyzer.show();
    await until(() => document.querySelector('.nu-manager-grid button[mode="uninstall"]'));
    document.querySelector('.nu-manager-grid button[mode="uninstall"]').click();
"""
RESERVED_ROW = NODE_LIST % "NORMAL" + """
    await until(() => document.querySelector('.cn-manager-grid button[mode="cancel"]'));
    document.querySelector('.cn-manager-grid button[mode="cancel"]').click();
"""
RESERVED = {"kind": "uninstall", "version": None}
SNAPSHOTS = """
    const { SnapshotManager } = await mod('snapshot.js');
    SnapshotManager.instance = new SnapshotManager(app, null);
    SnapshotManager.instance.show();
    await until(() => document.querySelector('%s'));
    document.querySelector('%s').click();
"""
SNAPSHOT = "2026-01-01_00-00-00_snapshot"


SNAPSHOT_LIST = {"/snapshot/getlist": {"json": {"items": [SNAPSHOT]}}}
RESTORE = SNAPSHOTS % (".snapshot-restore-btn", ".snapshot-restore-btn")
REMOVE = SNAPSHOTS % (".snapshot-remove-btn", ".snapshot-remove-btn")
SAVE = SNAPSHOTS % (".snapshot-footer button", ".snapshot-footer button")
REFUSED = {"status": 400, "text": "Invalid target", "contentType": "text/plain"}
CLONE_FAILED = "fatal: could not read Username for 'https://example.test': No such device or address"
CHECK_THE_ADDRESS = "If git asks for a login, check the address: the repository does not exist or is private."
ALREADY_THERE = "Already exists: '/custom_nodes/pack'"
DOWNLOAD_FAILED = "[Errno 13] Permission denied: '/models/vae_approx/a.pth'"


MESSAGES = [
    Message("enabling", ("cm-api.js", '{ kind: "progress", title: "Enabling nodepack"'), "an extension asks for a disabled nodepack; the user agrees to enable it",
            TRY_INSTALL, "progress", "Enabling nodepack", ("Scheduling the enable of 'Other Pack'. ComfyUI restarts to carry it out.",),
            answers={"/customnode/getlist": {"status": 500}}),
    Message("enable-failed", ("cm-api.js", '{ kind: "error", title: "Nodepack not enabled"'), "the same, and the node list cannot be read",
            TRY_INSTALL, "error", "Nodepack not enabled", ("Other Pack", "The nodepack list could not be read: HTTP 500"),
            answers={"/customnode/getlist": {"status": 500}}),
    Message("rebooting", ("cm-api.js", '{ kind: "progress", title: "Restarting ComfyUI"'), "the same, and the queue reserves its enable",
            QUEUE_ENDS % "model_result: {}, nodepack_result: {[md5('other-pack')]: 'success'}" + "const { md5 } = await mod('common.js');" + TRY_INSTALL,
            "progress", "Restarting ComfyUI", ("ComfyUI enables 'Other Pack' as it starts. This page reconnects when ComfyUI is back.",),
            answers={"/customnode/getlist": {"json": {"channel": "default", "node_packs": {"other-pack": OTHER_PACK}}}, **QUEUE_IDLE}),
    Message("update-all", ("comfyui-manager.js", '{ kind, title: "Update All"'), "Update All of the menu ends",
            UPDATE_ALL, "done", "Update All", ("Update scheduled", "ComfyUI-TechsToolz"), restart=True,
            answers={route: {"json": answer} for route, answer in ANSWERS.items()}),
    Message("outdated", ("common.js", '{ kind: "error", title: "ComfyUI is outdated"'), "Install PIP packages on a ComfyUI too old for the Manager",
            "const { install_pip } = await mod('common.js'); await install_pip('verify-package');",
            "error", "ComfyUI is outdated", ("Update ComfyUI to use the Manager.",), answers={PIP: {"status": 403, "json": {"error": "comfyui_outdated"}}}),
    Message("refused", ("common.js", "refusal ||"), "Install PIP packages refused by its own setting",
            "const { install_pip } = await mod('common.js'); await install_pip('verify-package');",
            "warning", "Install PIP packages is turned off", ("It needs both of these:", "allow_pip_install = true", "--listen 127.0.0.1 or ::1",
                                                               "ComfyUI reads both when it starts."),
            answers={PIP: {"status": 403, "json": {"error": "allow_pip_install"}}}),
    Message("pip-invalid", ("common.js", '{ kind: "error", title: "Invalid package list"'), "Install PIP packages with an & in the list",
            "const { install_pip } = await mod('common.js'); await install_pip('a & b');",
            "error", "Invalid package list", ("A package list cannot contain '&'.", "a & b")),
    Message("pip-processed", ("common.js", '{ kind: "done", title: "Pip packages scheduled"'), "Install PIP packages",
            "const { install_pip } = await mod('common.js'); await install_pip('verify-package');",
            "done", "Pip packages scheduled", ("They are installed when ComfyUI starts again.", "verify-package"), restart=True),
    Message("pip-failed", ("common.js", '{ kind: "error", title: "Pip packages not scheduled"'), "Install PIP packages, and the server fails",
            "const { install_pip } = await mod('common.js'); await install_pip('verify-package');",
            "error", "Pip packages not scheduled", ("verify-package", "the packages are not valid"),
            answers={PIP: {"status": 400, "text": "the packages are not valid", **PLAIN_TEXT}}),
    Message("git-url-invalid", ("common.js", '{ kind: "error", title: "Invalid Git URL"'), "Install via Git URL with an address that is not one",
            "const { install_via_git_url } = await mod('common.js'); await install_via_git_url('not an address');",
            "error", "Invalid Git URL", ("Enter the address of a Git repository", "not an address")),
    Message("git-url-wait", ("common.js", '{ kind: "progress", title: "Scheduling install"'), "Install via Git URL, while the server checks it",
            f"const {{ install_via_git_url }} = await mod('common.js'); await install_via_git_url('{URL}');",
            "progress", "Scheduling install", ("Checking the address before the install is scheduled.", URL)),
    Message("git-url-scheduled", ("common.js", '{ kind: "done", title: "Install scheduled"'), "Install via Git URL",
            f"const {{ install_via_git_url }} = await mod('common.js'); await install_via_git_url('{URL}');",
            "done", "Install scheduled", ("The nodepack is installed from its Git URL when ComfyUI starts again.", URL), restart=True),
    Message("git-url-failed", ("common.js", '{ kind: "error", title: "Nodepack not installed"'), "Install via Git URL, and the server fails",
            f"const {{ install_via_git_url }} = await mod('common.js'); await install_via_git_url('{URL}');",
            "error", "Nodepack not installed", (URL, ALREADY_THERE),
            answers={GIT_URL: {"status": 400, "text": ALREADY_THERE, **PLAIN_TEXT}}),
    Message("git-url-canceled", ("common.js", '{ kind: "info", title: "Nodepack already installed", text: `The nodepack is already installed. Its'),
            "Install via Git URL of a nodepack that is installed and whose uninstall is scheduled",
            f"const {{ install_via_git_url }} = await mod('common.js'); await install_via_git_url('{URL}');",
            "info", "Nodepack already installed", ("The nodepack is already installed. Its scheduled uninstall was canceled.", URL),
            answers={GIT_URL: {"json": {"changed": True, "canceled": "uninstall"}}}),
    Message("git-url-already", ("common.js", '{ kind: "info", title: "Nodepack already installed", text: "The nodepack is already installed, so'), "Install via Git URL of a nodepack that is installed",
            f"const {{ install_via_git_url }} = await mod('common.js'); await install_via_git_url('{URL}');",
            "info", "Nodepack already installed", ("The nodepack is already installed, so nothing was changed.", URL),
            answers={GIT_URL: {"json": {"changed": False}}}),
    Message("uninstall-refused", ("common.js", '{ kind: refused ? "warning" : "error", title: "Nodepack not uninstalled"'), "Uninstall, and the server refuses the task",
            UNINSTALL, "error", "Nodepack not uninstalled", ("Some Pack", "no such nodepack"),
            answers={"/manager/queue/uninstall": {"status": 400, "text": "no such nodepack", **PLAIN_TEXT}, **QUEUE_IDLE}),
    Message("uninstall-not-started", ("common.js", '{ kind: "error", title: "Nodepack not uninstalled", text:'), "Uninstall, and the queue does not start",
            UNINSTALL, "error", "Nodepack not uninstalled", ("The queue did not start, so nothing was uninstalled.", "HTTP 500"),
            answers={"/manager/queue/start": {"status": 500}, **QUEUE_IDLE}),
    Message("component-saved", ("components-manager.js", '{ kind: "done", title: "Component saved"'),
            "Save of the component builder", SAVE_COMPONENT, "done", "Component saved", ("'pack::Pack Node' is saved into this file:", "components/pack.json"),
            answers={"/manager/component/save": {"text": "components/pack.json"}}),
    Message("component-save-failed", ("components-manager.js", '{ kind: "error", title: "Component not saved"'),
            "Save of the component builder, and the server fails", SAVE_COMPONENT, "error", "Component not saved", ("pack::Pack Node", "HTTP 500"),
            answers={"/manager/component/save": {"status": 500}}),
    Message("components-saved", ("components-manager.js", '{ kind: "done", title: "Components saved"'), "paste of components, saved",
            "window.confirms = [true, true];" + PASTE_COMPONENTS, "done", "Components saved"),
    Message("components-loaded", ("components-manager.js", '{ kind: "done", title: "Components loaded"'), "paste of components, loaded without saving",
            "window.confirms = [true, false];" + PASTE_COMPONENTS, "done", "Components loaded"),
    Message("import-fail-unrecorded", ("custom-nodes-manager.js", "{ kind: \"error\", title: \"Import failed\", text: `'${name}' failed to load when ComfyUI started. No"),
            "IMPORT FAILED of a row, for a nodepack the server recorded no error of", ROW_BUTTON % ".cn-btn-import-failed",
            "error", "Import failed", ("'Pack X' failed to load when ComfyUI started. No error message was recorded.",),
            answers={**node_list(row_pack(state="enabled", **{"import-fail": True})), "/customnode/import_fail_info": {"status": 400}}),
    Message("import-fail-unreadable", ("custom-nodes-manager.js", '{ kind: "error", title: "Import failed", text: "The error message could not be read."'),
            "IMPORT FAILED of a row, and the server fails", ROW_BUTTON % ".cn-btn-import-failed",
            "error", "Import failed", ("The error message could not be read.", "Pack X", "HTTP 500"),
            answers={**node_list(row_pack(state="enabled", **{"import-fail": True})), "/customnode/import_fail_info": {"status": 500}}),
    Message("import-fail", ("custom-nodes-manager.js", "{ kind: \"error\", title: \"Import failed\", text: `'${name}' failed to load when ComfyUI started.`, detail"),
            "IMPORT FAILED of a row", ROW_BUTTON % ".cn-btn-import-failed",
            "error", "Import failed", ("'Pack X' failed to load when ComfyUI started.", "RuntimeError: boom"),
            answers={**node_list(row_pack(state="enabled", **{"import-fail": True})),
                    "/customnode/import_fail_info": {"json": {"msg": "Traceback (most recent call last):\nRuntimeError: boom"}}}),
    Message("invalid-installation", ("custom-nodes-manager.js", '{ kind: "warning", title: "Invalid installation"'), "INVALID INSTALLATION of a row",
            ROW_BUTTON % ".cn-btn-invalid-installation", "warning", "Invalid installation",
            ("Pack X", "was not installed through ComfyUI-Manager, or its installation is damaged", "click Reinstall in the Action column"),
            answers=node_list(row_pack(state="enabled", **{"invalid-installation": True}))),
    Message("versions-failed", ("custom-nodes-manager.js", '{ kind: "error", title: "Versions not loaded"'), "Install of a registry nodepack, and its versions cannot be read",
            ROW_BUTTON % "button[mode=\"install\"]", "error", "Versions not loaded", ("could not be read from ComfyRegistry", "Pack X", "HTTP 500"),
            answers={**node_list(row_pack(version="1.0.0", cnr_latest="1.0.0")), "/customnode/versions/pack-x": {"status": 500}}),
    Message("install-refused", ("custom-nodes-manager.js", '{ kind: refused ? "warning" : "error", title: notDoneTitle(mode, 1)'), "Install of a row, and the server refuses the task",
            ROW_BUTTON % "button[mode=\"install\"]", "error", "Nodepack not installed", ("Pack X", "the clone failed"),
            answers={**node_list(row_pack()), "/manager/queue/install": {"status": 400, "text": "the clone failed", **PLAIN_TEXT}}),
    Message("install-failed", ("custom-nodes-manager.js", "{ kind: outcomeKind(failures.length, Object.keys(result).length), title: notDoneTitle"), "Install of a row, and the task fails",
            QUEUE_ENDS % "model_result: {}, nodepack_result: {[cnm.install_context.targets[0].hash]: 'the clone failed'}"
            + ROW_BUTTON % "button[mode=\"install\"]",
            "error", "Nodepack not installed", ("Pack X", "the clone failed"), answers=node_list(row_pack())),
    Message("task-canceled", ("custom-nodes-manager.js", '{ kind: "info", title: canceled.length > 1 ? "Scheduled actions canceled" : "Scheduled action canceled"'),
            "Enable of a row whose nodepack the server finds enabled, with its uninstall scheduled",
            QUEUE_ENDS % "model_result: {}, nodepack_result: {[cnm.install_context.targets[0].hash]: 'skip'}, nodepack_canceled: {[cnm.install_context.targets[0].hash]: 'uninstall'}"
            + ROW_BUTTON % "button[mode=\"enable\"]",
            "info", "Scheduled action canceled", ("The nodepack is already as asked.", "Pack X", "Its scheduled uninstall was canceled."),
            answers=node_list(row_pack(state="disabled"))),
    Message("registry-list", ("custom-nodes-manager.js", '{ kind: "warning", title: "Nodepacks not found"'),
            "Install Missing Custom Nodes with a node whose id the registry does not have",
            "app.graph._nodes = [{type: 'NowhereNode', properties: {cnr_id: 'comfyui-nowhere', ver: '1.0.0'}}];" + NODE_LIST % "MISSING",
            "warning", "Nodepacks not found", ("The workflow uses nodepacks that ComfyRegistry does not list.", "comfyui-nowhere", "The cache may be outdated"),
            answers=node_list(row_pack())),
    Message("model-refused", ("model-manager.js", '{ kind: refused ? "warning" : "error", title: "Model not installed"'), "Install of a model, and the server refuses the task",
            MODEL_LIST, "error", "Model not installed", ("Model A", "no space"),
            answers={"/externalmodel/getlist": {"json": {"models": [MODEL]}}, "/manager/queue/install_model": {"status": 400, "text": "no space", **PLAIN_TEXT}, **QUEUE_IDLE}),
    Message("model-failed", ("model-manager.js", "{ kind: outcomeKind(failures.length, total)"), "Install of a model, and the download fails",
            "window.onRequest = (request) => request.path == '/manager/queue/start' && setTimeout(() => api.dispatchEvent(new CustomEvent("
            "'cm-queue-status', {detail: {status: 'done', nodepack_result: {}, model_result: {[requested.find((r) => r.path == "
            "'/manager/queue/install_model').body.ui_id]: %r}}})), 50);" % DOWNLOAD_FAILED + MODEL_LIST,
            "error", "Model not installed", ("Model A", DOWNLOAD_FAILED),
            answers={"/externalmodel/getlist": {"json": {"models": [MODEL]}}, **QUEUE_IDLE}),
    Message("usage-failed", ("node-usage-analyzer.js", "{ kind: outcomeKind(failures.length, Object.keys(result).length)"),
            "Uninstall in the Node Usage Analyzer, and the task fails",
            QUEUE_ENDS % "model_result: {}, nodepack_result: {[requested.find((r) => r.path == '/manager/queue/uninstall').body.ui_id]: 'the folder is in use'}"
            + USAGE, "error", "Nodepack not uninstalled", ("pack-x", "the folder is in use"), answers=usage_list()),
    Message("cancel-failed", ("common.js", '{ kind: "error", title: "Scheduled action not canceled"'), "Cancel of a reserved row, and the server fails",
            RESERVED_ROW, "error", "Scheduled action not canceled", ("Pack X", "the file is in use"),
            answers={**node_list(row_pack(state="enabled", version="1.0.0", cnr_latest="1.0.0", reserved=RESERVED)), "/manager/reserved": {"json": {"reserved": {"pack-x": RESERVED}, "last_result": {}, "last_applied_at": None}},
                     "/manager/reserved/cancel": {"status": 500, "text": "the file is in use", **PLAIN_TEXT}}),
    Message("reserved-failed", ("common.js", "{ kind: last_unreadable ? \"error\" : outcomeKind(failed.length, Object.keys(last_result).length)"), "the first page after a start whose reserved action failed",
            "const { getReserved, announceReserved } = await mod('common.js'); announceReserved(await getReserved());",
            "warning", "Scheduled action failed", ("These failed when ComfyUI last started.", "Pack X", "The scheduled install failed: " + CLONE_FAILED, CHECK_THE_ADDRESS),
            answers={**node_list(row_pack(version="1.0.0")),
                     "/manager/reserved": {"json": {"reserved": {}, "last_applied_at": "2026-12-11T00:00:00+00:00",
                                                    "last_result": {"pack-x": {"kind": "install", "status": "error", "msg": CLONE_FAILED, "git_url": True},
                                                                    "/comfyui": {"kind": "update-comfyui", "status": "success", "msg": ""}}}}}),
    Message("restore-refused", ("snapshot.js", '{ kind: "error", title: "Snapshot not restored", lists: [{ items: [{ name: target, reason: await'),
            "Restore of a snapshot, and the server refuses it", RESTORE, "error", "Snapshot not restored", (SNAPSHOT, "Invalid target"),
            answers={**SNAPSHOT_LIST, "/snapshot/restore": REFUSED}),
    Message("restore-unanswered", ("snapshot.js", '{ kind: "error", title: "Snapshot not restored", lists: [{ items: [{ name: target, reason: String'),
            "Restore of a snapshot, and no answer comes", RESTORE, "error", "Snapshot not restored", (SNAPSHOT, "Failed to fetch"),
            answers={**SNAPSHOT_LIST, "/snapshot/restore": {"fails": True}}),
    Message("remove-refused", ("snapshot.js", '{ kind: "error", title: "Snapshot not removed", lists: [{ items: [{ name: target, reason: await'),
            "Remove of a snapshot, and the server refuses it", REMOVE, "error", "Snapshot not removed", (SNAPSHOT, "Invalid target"),
            answers={**SNAPSHOT_LIST, "/snapshot/remove": REFUSED}),
    Message("remove-unanswered", ("snapshot.js", '{ kind: "error", title: "Snapshot not removed", lists: [{ items: [{ name: target, reason: String'),
            "Remove of a snapshot, and no answer comes", REMOVE, "error", "Snapshot not removed", (SNAPSHOT, "Failed to fetch"),
            answers={**SNAPSHOT_LIST, "/snapshot/remove": {"fails": True}}),
    Message("backup-unanswered", ("snapshot.js", '{ kind: "error", title: "Snapshot not saved"'), "Save snapshot, and no answer comes",
            SAVE, "error", "Snapshot not saved", ("Failed to fetch",), answers={**SNAPSHOT_LIST, "/snapshot/save": {"fails": True}}),
    Message("snapshot-list-failed", ("snapshot.js", '{ kind: "error", title: "Snapshot list not loaded"'), "none: the try of SnapshotManager.show holds "
            "no statement that throws (the list is read by a call it does not await)", "", "error", "Snapshot list not loaded"),
]
UNREACHABLE = {"snapshot-list-failed"}


def calls_of_show_message():
    for path in sorted(JS.glob("*.js")):
        source = path.read_text()
        for match in re.finditer(r"(?<![\w.])show_message\(", source):
            if source[max(0, match.start() - len("function ")):match.start()] != "function ":
                yield path.name, source.count("\n", 0, match.start()) + 1, re.sub(r"\s+", " ", source[match.end():match.end() + 120])


def rows_by_call():
    calls = list(calls_of_show_message())
    rows = {}
    for message in MESSAGES:
        rows.setdefault(message.call, []).append(message)
    pairs, taken = [], {}
    for file, line, argument in calls:
        matches = [call for call in rows if call[0] == file and argument.startswith(call[1])]
        assert len(matches) == 1, (file, line, argument, matches)
        call = matches[0]
        index = taken.get(call, 0)
        taken[call] = index + 1
        pairs.append((file, line, rows[call][index] if index < len(rows[call]) else None))
    return pairs, {call: len(messages) - taken.get(call, 0) for call, messages in rows.items()}


def test_every_call_of_show_message_has_a_row():
    pairs, left = rows_by_call()
    assert [f"{file}:{line}" for file, line, row in pairs if row is None] == []
    assert {call: count for call, count in left.items() if count} == {}
    assert len(pairs) == len(MESSAGES)


OBSERVE = """async () => {
    window.shown = [];
    const errorBox = (await import('/scripts/app.js')).app.ui.dialog.element;
    const look = () => {
        if(errorBox.checkVisibility()) {
            window.shown.push({box: '.comfy-modal', text: errorBox.innerText});
        }
        const box = document.querySelector('#cm-message-dialog');
        if(!box?.checkVisibility()) return;
        const seen = {
            box: '#cm-message-dialog',
            kind: [...box.classList].find((name) => /^cm-message-(error|warning|done|info|progress)$/.test(name))?.slice('cm-message-'.length),
            title: box.querySelector('h2')?.innerText.trim(),
            body: box.querySelector('.cm-message-body')?.innerText,
            buttons: [...box.querySelectorAll('.cm-message-footer button')].map((button) => [button.innerText.trim(), button.classList.contains('cm-message-primary')]),
        };
        if(JSON.stringify(window.shown.at(-1)) != JSON.stringify(seen)) {
            window.shown.push(seen);
        }
    };
    new MutationObserver(look).observe(document.body, {subtree: true, childList: true, characterData: true, attributes: true});
}"""


@pytest.mark.parametrize("row", [
    pytest.param(row, id=row.id, marks=[pytest.mark.skip(reason=row.trigger)] if row.id in UNREACHABLE else [])
    for row in MESSAGES])
def test_each_message_says_what_happened_to_what_and_why(page, row):
    page.evaluate("""async ({server}) => {
        window.requested = [];
        window.answers = {}; window.statuses = {}; window.contentTypes = {}; window.failing = []; window.unreadable = [];
        for(const [route, answer] of Object.entries(server)) {
            window.answers[route] = answer.json ?? answer.text ?? '';
            window.statuses[route] = answer.status ?? 200;
            if(answer.contentType) window.contentTypes[route] = answer.contentType;
            if(answer.fails) window.failing.push(route);
            if(answer.unreadable) window.unreadable.push(route);
        }
        window.app = {extensionManager: {dialog: {confirm: async () => window.confirms?.length ? window.confirms.shift() : true},
                                         toast: {add() {}, addAlert() {}}}};
        window.mod = (name) => import('%s' + name);
        window.until = async (check) => {
            for(let i = 0; i < 100 && !check(); i++) await new Promise((resolve) => setTimeout(resolve, 50));
            if(!check()) throw new Error('not reached: ' + check);
        };
        window.button = (name) => [...document.querySelectorAll('button')].find((button) => button.innerText.trim() == name);
        window.api = (await import('/scripts/api.js')).api;
        window.app_ = (await import('/scripts/app.js')).app;
        await mod('comfyui-gui-builder.js');
        await until(() => [...document.styleSheets].some((sheet) => sheet.href?.endsWith('comfyui-gui-builder.css')));
    }""" % EXTENSION, {"server": row.answers})
    page.evaluate(OBSERVE)
    page.evaluate("async () => { const app = window.app_; %s }" % row.drive)
    try:
        page.wait_for_function("(title) => shown.some((seen) => seen.title == title)", arg=row.title, timeout=5000)
    except playwright.TimeoutError:
        raise AssertionError(f"{row.title!r} is not shown; shown: {page.evaluate('shown')!r}") from None
    page.wait_for_timeout(200)
    assert [error for error in page.evaluate("errors") if "ResizeObserver loop" not in error] == []

    shown = page.evaluate("shown")
    assert [seen for seen in shown if seen["box"] != MESSAGE] == []
    seen = [seen for seen in shown if seen["title"] == row.title][-1]
    assert seen["kind"] == row.kind, seen
    assert [piece for piece in row.says if piece not in seen["body"]] == [], seen
    buttons = dict(seen["buttons"])
    assert ("Restart" in buttons) == row.restart, buttons
    assert [name for name, primary in seen["buttons"] if primary] == ([] if row.kind == "progress" else ["Restart" if row.restart else "Close"]), buttons


UNREADABLE_LIST = {"text": '{"channel": "default", "node_pa', "unreadable": True}


def test_the_failure_report_of_a_start_shows_the_name_of_a_nodepack_whose_title_cannot_be_read(page):
    row = next(row for row in MESSAGES if row.id == "reserved-failed")
    test_each_message_says_what_happened_to_what_and_why(page, replace(
        row, says=("These failed when ComfyUI last started.", "pack-x", "The scheduled install failed: " + CLONE_FAILED),
        answers={**row.answers, "/customnode/getlist": UNREADABLE_LIST}))


ANOTHER_COMPLETION = """
    await until(() => !document.querySelector('.nu-btn-loading'));
    await new Promise((resolve) => setTimeout(resolve, 500));
    api.dispatchEvent(new CustomEvent('cm-queue-status', {detail: {status: 'done', model_result: {},
        nodepack_result: {'comfyui-foo': {msg: 'success', title: 'Foo', url: 'https://example.test/foo'}}}}));
"""


@pytest.mark.parametrize("drive, answers", [
    (QUEUE_ENDS % "model_result: {}, nodepack_result: {}" + USAGE + ANOTHER_COMPLETION, {}),
    (USAGE + ANOTHER_COMPLETION, {"/manager/queue/status": {"fails": True}}),
], ids=["the queue ends with no result", "the uninstall cannot be asked"])
def test_a_completion_after_an_uninstall_of_the_node_usage_analyzer_ended_is_not_shown_as_its_failure(page, drive, answers):
    row = next(row for row in MESSAGES if row.id == "usage-failed")
    with pytest.raises(AssertionError, match="is not shown"):
        test_each_message_says_what_happened_to_what_and_why(page, replace(row, drive=drive, answers={**row.answers, **answers}))
    assert [error for error in page.evaluate("errors") if "ResizeObserver loop" not in error] == []


THE_PAGE_GOES_AWAY_WHILE_THE_TITLES_ARE_READ = """
    const { getReserved, announceReserved } = await mod('common.js');
    const fetchApi = api.fetchApi;
    api.fetchApi = (path, options) => path.startsWith('/customnode/getlist') ? new Promise(() => {}) : fetchApi.call(api, path, options);
    announceReserved(await getReserved());
    await new Promise((resolve) => setTimeout(resolve, 200));
    api.fetchApi = fetchApi;
    announceReserved(await getReserved());
"""


def test_the_failure_report_of_a_start_is_shown_by_the_next_page_when_the_first_went_away_before_it_was_shown(page):
    row = next(row for row in MESSAGES if row.id == "reserved-failed")
    test_each_message_says_what_happened_to_what_and_why(page, replace(row, drive=THE_PAGE_GOES_AWAY_WHILE_THE_TITLES_ARE_READ))


@pytest.mark.parametrize("key", ["constructor", "toString", "__proto__"])
def test_the_failure_report_of_a_start_shows_a_nodepack_named_like_a_member_of_every_object_by_its_name(page, key):
    row = next(row for row in MESSAGES if row.id == "reserved-failed")
    # parsed in the page, as an answer is: an object passed from Python loses a __proto__ key
    report = json.dumps({"reserved": {}, "last_applied_at": "2026-12-11T00:00:00+00:00",
                         "last_result": {key: {"kind": "install", "status": "error", "msg": "it failed"}}})
    test_each_message_says_what_happened_to_what_and_why(page, replace(
        row, kind="error", says=(f"{key}\nThe scheduled install failed: it failed",), answers={**row.answers, "/manager/reserved": {"text": report, "unreadable": True}}))


def test_scheduled_actions_that_a_start_could_not_read_are_shown_once_by_the_file_they_were_set_aside_as(page):
    row = next(row for row in MESSAGES if row.id == "reserved-failed")
    test_each_message_says_what_happened_to_what_and_why(page, replace(
        row, kind="error", says=("reserved-actions.unreadable.json\nThe scheduled actions could not be read, so they were not carried out: unknown version 2",),
        answers={**row.answers, "/manager/reserved": {"json": {"reserved": {}, "last_applied_at": "2026-12-11T00:00:00+00:00", "last_result": {},
                                                               "last_unreadable": {"file": "reserved-actions.unreadable.json", "reason": "unknown version 2"}}}}))
    assert page.evaluate("localStorage.getItem('comfyui-manager.reserved-actions-shown')") == "2026-12-11T00:00:00+00:00"
