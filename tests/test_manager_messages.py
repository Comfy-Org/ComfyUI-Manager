import json
import re
from dataclasses import dataclass, field, replace

import pytest

import test_update_all_result
from test_update_all_result import ANSWERS, BOOT, EXTENSION, FIRST_START, JS, NEXT_START, REBOOT, UPDATED, finish, open_menu, queue_requests

playwright = pytest.importorskip("playwright.sync_api")
page = test_update_all_result.page

MESSAGE = "#cm-message-dialog"
GIT_URL = "/customnode/install/git_url"
PIP = "/customnode/install/pip"
URL = "https://example.test/someone/pack"
PLAIN_TEXT = {"contentType": "text/plain"}
NO_CONNECTION = "No connection to ComfyUI"


def message(page, title):
    try:
        page.wait_for_function("(title) => document.querySelector('#cm-message-dialog h2')?.innerText.trim() == title", arg=title, timeout=5000)
    except playwright.TimeoutError:
        shown = page.evaluate("() => [...document.querySelectorAll('#cm-message-dialog, .comfy-modal')].filter((box) => box.checkVisibility()).map((box) => box.innerText)")
        raise AssertionError(f"{title!r} is not shown; shown: {shown!r}") from None
    assert [error for error in page.evaluate("errors") if "ResizeObserver loop" not in error] == []
    assert page.locator(".comfy-modal").filter(visible=True).count() == 0
    return page.locator(MESSAGE)


def no_connection(page):
    box = message(page, NO_CONNECTION)
    assert kind_of(box) == "error"
    assert box.locator(".cm-message-body > p").all_inner_texts() == ["ComfyUI does not answer, so this cannot be done now.",
                                                                     "Check that ComfyUI is running, then try again."]
    assert box.locator(".cm-message-detail pre").text_content() == "Failed to fetch"
    assert box.locator(".cm-message-list").count() == 0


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


NOT_REACHED = "TypeError: Failed to fetch"
ERROR_OF_THE_SERVER = "500 Internal Server Error\n\nServer got itself in trouble"
LIST_NOT_READ = [pytest.param(NOT_REACHED, id="the server is not reached"), pytest.param(ERROR_OF_THE_SERVER, id="the server answers with an error")]


def snapshot_list_cannot_be_read(page, reason):
    page.evaluate("""([reason, reached]) => {
        if(!reached) {
            (window.failing ??= []).push('/snapshot/getlist');
        }
        else {
            (window.answers ??= {})['/snapshot/getlist'] = reason;
            (window.statuses ??= {})['/snapshot/getlist'] = 500;
            (window.contentTypes ??= {})['/snapshot/getlist'] = 'text/plain';
        }
    }""", [reason, reason != NOT_REACHED])


@pytest.mark.parametrize("reason", LIST_NOT_READ)
def test_a_snapshot_list_that_cannot_be_read_opens_no_empty_snapshot_manager(page, reason):
    page.evaluate("() => { window.requested = []; window.answers = {}; }")
    snapshot_list_cannot_be_read(page, reason)
    page.evaluate("""async (module) => {
        const { SnapshotManager } = await import(module);
        SnapshotManager.instance = new SnapshotManager(null, null);
        await SnapshotManager.instance.show();
    }""", EXTENSION + "snapshot.js")

    box = message(page, "Snapshot list not loaded")
    assert kind_of(box) == "error"
    assert box.locator(".cm-message-detail pre").inner_text() == reason
    assert not page.locator("#snapshot-manager-dialog").is_visible()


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
    confirm: str = ""
    answers: dict = field(default_factory=dict)


PACK_URL = "https://github.com/someone/Other-Pack"
OTHER_PACK = {"id": "other-pack", "title": "Other Pack", "version": "nightly", "state": "disabled", "files": [PACK_URL],
              "repository": PACK_URL}
ENABLE_AND_RESTART = "Enable and restart"


def asked(installed):
    """An extension asks for the nodepack, which the server found in this state."""
    return """
    await mod('cm-api.js');
    api.dispatchEvent(new CustomEvent('cm-api-try-install-customnode', {detail: {
        sender: 'Some Pack', msg: 'needed for the detector nodes',
        target: {title: 'Other Pack', installed: '%s', files: ['%s'], id: 'other-pack'}}}));
""" % (installed, PACK_URL)


TRY_INSTALL = asked("Disabled") + "await until(() => button('%s')); button('%s').click();" % (ENABLE_AND_RESTART, ENABLE_AND_RESTART)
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
MENU_BUTTON = """
    await mod('comfyui-manager.js');
    window.extension.commands.find((command) => command.id == 'Comfy.Manager.Menu.ToggleVisibility').function();
    await until(() => button('%s'));
    button('%s').click();
"""
CHOOSE_DEPENDENCY = """
    await mod('comfyui-manager.js');
    window.extension.commands.find((command) => command.id == 'Comfy.Manager.Menu.ToggleVisibility').function();
    await until(() => document.querySelector('#cm-manager-dialog .setting-item'));
    const dependency = [...document.querySelectorAll('#cm-manager-dialog .setting-item select')].at(-1);
    dependency.value = 'ask';
    dependency.dispatchEvent(new Event('change'));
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
ENABLED_BY_THE_QUEUE = QUEUE_ENDS % "model_result: {}, nodepack_result: {[md5('other-pack')]: 'success'}" + "const { md5 } = await mod('common.js');" + TRY_INSTALL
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
OPEN_SNAPSHOTS = """
    const { SnapshotManager } = await mod('snapshot.js');
    SnapshotManager.instance = new SnapshotManager(app, null);
    await SnapshotManager.instance.show();
"""
SNAPSHOTS = OPEN_SNAPSHOTS + """
    await until(() => document.querySelector('%s'));
    document.querySelector('%s').click();
"""
SNAPSHOT = "2026-01-01_00-00-00_snapshot"


SNAPSHOT_LIST = {"/snapshot/getlist": {"json": {"items": [SNAPSHOT]}}}
RESTORE = SNAPSHOTS % (".snapshot-restore-btn", ".snapshot-restore-btn")
REMOVE = SNAPSHOTS % (".snapshot-remove-btn", ".snapshot-remove-btn")
SAVE = SNAPSHOTS % (".snapshot-footer button", ".snapshot-footer button")
SAVE_WITHOUT_LIST = OPEN_SNAPSHOTS + """
    await until(() => document.querySelector('.snapshot-footer button'));
    failing.push('/snapshot/getlist');
    document.querySelector('.snapshot-footer button').click();
"""
LIST_CLOSED = "The list of snapshots could not be read again, so the Snapshot Manager was closed."
REFUSED = {"status": 400, "text": "Invalid target", "contentType": "text/plain"}
CLONE_FAILED = "fatal: could not read Username for 'https://example.test': No such device or address"
CHECK_THE_ADDRESS = "If git asks for a login, check the address: the repository does not exist or is private."
ALREADY_THERE = "Already exists: '/custom_nodes/pack'"
DOWNLOAD_FAILED = "[Errno 13] Permission denied: '/models/vae_approx/a.pth'"


MESSAGES = [
    Message("ask-to-enable", ("cm-api.js", '{ kind: "info", title: "Enable nodepack?"'), "an extension asks for a disabled nodepack",
            asked("Disabled"), "info", "Enable nodepack?",
            ("'Some Pack' needs the nodepack 'Other Pack', which is disabled.", "'Some Pack' says: needed for the detector nodes",
             "ComfyUI restarts after it is enabled."), confirm=ENABLE_AND_RESTART),
    Message("needed-not-working", ("cm-api.js", '{ kind: "warning", title: "Nodepack not working"'), "an extension asks for a nodepack that is enabled",
            asked("True"), "warning", "Nodepack not working",
            ("'Some Pack' needs the nodepack 'Other Pack'. It is installed and enabled, so it may have failed to load, or it does not fit this version of ComfyUI.",
             "'Some Pack' says: needed for the detector nodes", "Look for IMPORT FAILED on its row in the Custom Nodes Manager.")),
    Message("enabling", ("cm-api.js", '{ kind: "progress", title: "Enabling nodepack"'), "an extension asks for a disabled nodepack; the user agrees to enable it",
            TRY_INSTALL, "progress", "Enabling nodepack", ("Scheduling the enable of 'Other Pack'. ComfyUI restarts to carry it out.",),
            answers={"/customnode/getlist": {"status": 500}}),
    Message("enable-failed", ("cm-api.js", '{ kind: failure.kind, title: "Nodepack not enabled"'), "the same, and the node list cannot be read",
            TRY_INSTALL, "error", "Nodepack not enabled", ("Other Pack", "The nodepack list could not be read: HTTP 500"),
            answers={"/customnode/getlist": {"status": 500}}),
    Message("rebooting", ("cm-api.js", '{ kind: "progress", title: "Restarting ComfyUI"'), "the same, and the queue reserves its enable",
            ENABLED_BY_THE_QUEUE, "progress", "Restarting ComfyUI", ("ComfyUI enables 'Other Pack' as it starts. This page reconnects when ComfyUI is back.",),
            answers={"/customnode/getlist": {"json": {"channel": "default", "node_packs": {"other-pack": OTHER_PACK}}}, **QUEUE_IDLE}),
    Message("enabled-back", ("cm-api.js", '{ kind: "done", title: "Nodepack enabled"'), "the same, and ComfyUI is back",
            ENABLED_BY_THE_QUEUE + "await until(() => shown.some((seen) => seen.title == 'Restarting ComfyUI'));"
            f"answers['{BOOT}'] = '{NEXT_START}'; api.dispatchEvent(new CustomEvent('reconnected'));",
            "done", "Nodepack enabled", ("'Other Pack' is enabled, and ComfyUI is back.", "Reload this page to load what it adds to the page."), confirm="Reload",
            answers={BOOT: {"text": FIRST_START}, "/customnode/getlist": {"json": {"channel": "default", "node_packs": {"other-pack": OTHER_PACK}}}, **QUEUE_IDLE}),
    Message("update-all", ("comfyui-manager.js", '{ kind, title, text: summary'), "Update All of the menu ends",
            UPDATE_ALL, "done", "Update All", ("Update scheduled", "ComfyUI-TechsToolz"), restart=True,
            answers={route: {"json": answer} for route, answer in ANSWERS.items()}),
    Message("setting-not-saved", ("comfyui-manager.js", '{ kind: "error", title: "Setting not saved"'),
            "a choice of the Dependency setting of the menu, and the server does not save it",
            CHOOSE_DEPENDENCY, "error", "Setting not saved", ("HTTP 500",),
            answers={**{route: {"json": answer} for route, answer in ANSWERS.items()}, "/manager/policy/dependency": {"status": 500, "text": "none"}}),
    Message("refused", ("common.js", '{ title: "Not allowed", text: reason'), "Install PIP packages refused by its own setting",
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
    Message("uninstall-refused", ("common.js", '{ kind: failure.kind, title: "Nodepack not uninstalled"'), "Uninstall, and the server refuses the task",
            UNINSTALL, "error", "Nodepack not uninstalled", ("Some Pack", "no such nodepack"),
            answers={"/manager/queue/uninstall": {"status": 400, "text": "no such nodepack", **PLAIN_TEXT}, **QUEUE_IDLE}),
    Message("uninstall-not-started", ("common.js", '{ kind: "error", title: "Nodepack not uninstalled", text:'), "Uninstall, and the queue does not start",
            UNINSTALL, "error", "Nodepack not uninstalled", ("The queue did not start, so nothing was uninstalled.", "HTTP 500"),
            answers={"/manager/queue/start": {"status": 500}, **QUEUE_IDLE}),
    Message("component-saved", ("components-manager.js", '{ kind: "done", title: "Component saved"'),
            "Save of the component builder", SAVE_COMPONENT, "done", "Component saved", ("'pack::Pack Node' is saved into this file:", "components/pack.json"),
            answers={"/manager/component/save": {"text": "components/pack.json"}}),
    Message("component-save-unanswered", ("common.js", '{ kind: "error", title: NO_CONNECTION'),
            "Save of the component builder, and no answer comes", SAVE_COMPONENT, "error", NO_CONNECTION,
            ("ComfyUI does not answer, so this cannot be done now.", "Check that ComfyUI is running, then try again.", "Failed to fetch"),
            answers={"/manager/component/save": {"fails": True}}),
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
    Message("install-changes-packages", ("custom-nodes-manager.js", "question)"),
            "Install of a row with the Dependency setting at Ask before changes, and the install changes installed pip packages",
            ROW_BUTTON % "button[mode=\"install\"]", "warning", "Change installed packages?",
            ("Installing 'Pack X' changes Python packages that are already installed.", "numpy", "2.5.4 → 1.26.4",
             "Other nodepacks that use these packages can stop working."), confirm="Install",
            answers={**node_list(row_pack()), "/manager/policy/dependency": {"text": "ask"}, "/customnode/dependency_changes": {"json": {"changes": [
                {"name": "numpy", "installed": "2.5.4", "version": "1.26.4", "downgrade": True}], "not_checked": []}}}),
    Message("install-refused", ("custom-nodes-manager.js", '{ kind: failure.kind, title: notDoneTitle(mode, 1)'), "Install of a row, and the server refuses the task",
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
    Message("model-refused", ("model-manager.js", '{ kind: failure.kind, title: "Model not installed"'), "Install of a model, and the server refuses the task",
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
    Message("restore-scheduled", ("snapshot.js", '{ kind: "done", title: "Snapshot restore scheduled"'), "Restore of a snapshot, accepted",
            RESTORE, "done", "Snapshot restore scheduled", ("The snapshot is restored when ComfyUI starts again.", SNAPSHOT), restart=True,
            answers={**SNAPSHOT_LIST, "/snapshot/restore": {}}),
    Message("remove-refused", ("snapshot.js", '{ kind: "error", title: "Snapshot not removed", lists: [{ items: [{ name: target, reason: await'),
            "Remove of a snapshot, and the server refuses it", REMOVE, "error", "Snapshot not removed", (SNAPSHOT, "Invalid target"),
            answers={**SNAPSHOT_LIST, "/snapshot/remove": REFUSED}),
    Message("remove-unanswered", ("snapshot.js", '{ kind: "error", title: "Snapshot not removed", lists: [{ items: [{ name: target, reason: String'),
            "Remove of a snapshot, and no answer comes", REMOVE, "error", "Snapshot not removed", (SNAPSHOT, "Failed to fetch"),
            answers={**SNAPSHOT_LIST, "/snapshot/remove": {"fails": True}}),
    Message("backup-failed", ("snapshot.js", '{ kind: "error", title: "Snapshot not saved"'), "Save snapshot, and the server cannot write it",
            SAVE, "error", "Snapshot not saved", ("Permission denied",),
            answers={**SNAPSHOT_LIST, "/snapshot/save": {"status": 400, "text": "Permission denied", "contentType": "text/plain"}}),
    Message("saved-without-list", ("snapshot.js", '{ kind: "warning", title, text: "The list of snapshots could not be read again'),
            "Save snapshot or Remove of a snapshot, done, and the list cannot be read after it", SAVE_WITHOUT_LIST, "warning", "Snapshot saved",
            (LIST_CLOSED, "Failed to fetch"), answers={**SNAPSHOT_LIST, "/snapshot/save": {}}),
    Message("snapshot-list-failed", ("snapshot.js", '{ kind: "error", title: "Snapshot list not loaded"'), "the Snapshot Manager opens, and the list of snapshots cannot be read",
            OPEN_SNAPSHOTS, "error", "Snapshot list not loaded", ("Failed to fetch",), answers={"/snapshot/getlist": {"fails": True}}),
]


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


def prepare(page, server):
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
    }""" % EXTENSION, {"server": server})
    page.evaluate(OBSERVE)


def drive(page, script):
    page.evaluate("async () => { const app = window.app_; %s }" % script)


@pytest.mark.parametrize("row", [
    pytest.param(row, id=row.id) for row in MESSAGES])
def test_each_message_says_what_happened_to_what_and_why(page, row):
    prepare(page, row.answers)
    drive(page, row.drive)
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
    assert ("Cancel" in buttons) == bool(row.confirm), buttons
    assert [name for name, primary in seen["buttons"] if primary] == ([] if row.kind == "progress" else [row.confirm or ("Restart" if row.restart else "Close")]), buttons


@pytest.mark.parametrize("install, route, feature, flag", [
    (lambda page: install_by_git_url(page, URL), GIT_URL, "Install via Git URL", "allow_git_url_install"),
    (lambda page: install_pip(page, "verify-package"), PIP, "Install PIP packages", "allow_pip_install"),
], ids=["git-url", "pip"])
def test_an_install_turned_off_by_its_own_setting_names_that_setting(page, install, route, feature, flag):
    open_menu(page)
    page.evaluate("([route, flag]) => { window.statuses = {[route]: 403}; window.answers[route] = {error: flag}; }", [route, flag])
    install(page)

    box = message(page, f"{feature} is turned off")
    assert kind_of(box) == "warning"
    assert items_of(box)[0] == [f"{flag} = true", "in config.ini of the Manager, in the [default] section"]


def test_a_refusal_by_the_security_level_names_the_setting_that_decides_it(page):
    prepare(page, {**SNAPSHOT_LIST, "/snapshot/restore": {"status": 403, "json": {"error": "security_level"}}})
    drive(page, RESTORE)

    box = message(page, "Not allowed")
    assert kind_of(box) == "warning"
    assert "security_level" in box.locator(".cm-message-hint").inner_text()


def test_a_refusal_that_names_no_reason_says_only_that_it_was_not_allowed(page):
    prepare(page, {**SNAPSHOT_LIST, "/snapshot/restore": {"status": 403}})
    drive(page, RESTORE)

    box = message(page, "Not allowed")
    assert kind_of(box) == "error"
    assert box.locator(".cm-message-body").inner_text() == "HTTP 403"


@pytest.mark.parametrize("refusal, kind, title", [
    ("comfyui_outdated", "error", "ComfyUI is outdated"),
    ("security_level", "warning", "Not allowed"),
], ids=["outdated", "security-level"])
def test_a_refusal_shows_the_same_kind_and_sentence_whatever_it_refused(page, refusal, kind, title):
    answer = {"status": 403, "json": {"error": refusal}}
    prepare(page, {**SNAPSHOT_LIST, "/snapshot/restore": answer})
    drive(page, RESTORE)
    box = message(page, title)
    alone = [kind_of(box), box.locator(".cm-message-body p").first.inner_text()]

    prepare(page, {"/manager/queue/uninstall": answer, **QUEUE_IDLE})
    drive(page, UNINSTALL)
    box = message(page, "Nodepack not uninstalled")
    [[name, reason]] = items_of(box)

    assert alone == [kind, reason]
    assert kind_of(box) == kind


CHANNEL_REFUSED = "The channel is not allowed. A channel has to be in `channels.list`."


def test_a_refusal_the_server_explains_shows_its_explanation(page):
    prepare(page, {"/customnode/getlist": {"status": 403, "text": CHANNEL_REFUSED, **PLAIN_TEXT}})
    drive(page, TRY_INSTALL)

    box = message(page, "Nodepack not enabled")
    assert kind_of(box) == "error"
    assert items_of(box) == [["Other Pack", "The nodepack list could not be read: " + CHANNEL_REFUSED]]


QUEUE_REFUSED = {"status": 403, "json": {"error": "security_level"}}


@pytest.mark.parametrize("server, script, title, name", [
    ({"/customnode/getlist": {"json": {"channel": "default", "node_packs": {"other-pack": OTHER_PACK}}}, "/manager/queue/install": QUEUE_REFUSED,
      **QUEUE_IDLE}, TRY_INSTALL, "Nodepack not enabled", "Other Pack"),
    ({"/manager/queue/uninstall": QUEUE_REFUSED, **QUEUE_IDLE}, UNINSTALL, "Nodepack not uninstalled", "Some Pack"),
    ({**node_list(row_pack()), "/manager/queue/install": QUEUE_REFUSED}, ROW_BUTTON % "button[mode=\"install\"]", "Nodepack not installed", "Pack X"),
    ({"/externalmodel/getlist": {"json": {"models": [MODEL]}}, "/manager/queue/install_model": QUEUE_REFUSED, **QUEUE_IDLE}, MODEL_LIST,
     "Model not installed", "Model A"),
], ids=["enable", "uninstall", "install", "model-install"])
def test_a_refusal_by_the_security_level_in_the_queue_reads_the_same_everywhere(page, server, script, title, name):
    prepare(page, server)
    drive(page, script)

    box = message(page, title)
    assert kind_of(box) == "warning"
    assert items_of(box) == [[name, "The security level of the Manager does not allow this action."]]


def open_snapshots(page):
    page.evaluate("""async ([module, snapshot]) => {
        window.requested = [];
        window.answers = {'/snapshot/getlist': {items: [snapshot]}};
        const { SnapshotManager } = await import(module);
        SnapshotManager.instance = new SnapshotManager((await import('/scripts/app.js')).app, null);
        SnapshotManager.instance.show();
    }""", [EXTENSION + "snapshot.js", SNAPSHOT])
    return page.get_by_role("button", name="Save snapshot", exact=True)


def test_a_save_after_the_server_stopped_says_the_snapshot_is_not_saved(page):
    save = open_snapshots(page)
    page.evaluate("window.failing = ['/snapshot/save', '/snapshot/getlist']")
    save.click()

    box = message(page, "Snapshot not saved")
    assert "Failed to fetch" in box.locator(".cm-message-body").inner_text()


def test_a_refused_save_after_a_save_that_succeeded_does_not_say_saved(page):
    save = open_snapshots(page)
    save.click()
    page.get_by_text("Current snapshot saved.").wait_for()
    page.evaluate("""() => {
        window.answers['/snapshot/save'] = 'Permission denied';
        window.statuses = {'/snapshot/save': 400};
        window.contentTypes = {'/snapshot/save': 'text/plain'};
    }""")
    save.click()

    box = message(page, "Snapshot not saved")
    assert "Permission denied" in box.locator(".cm-message-body").inner_text()
    assert page.locator("#custom-download-message").inner_text().strip() == ""


def test_a_save_that_fails_after_a_refresh_that_failed_says_the_snapshot_is_not_saved_and_not_that_it_saved(page):
    save = open_snapshots(page)
    save.click()
    page.get_by_text("Current snapshot saved.").wait_for()
    page.evaluate("window.failing = ['/snapshot/remove', '/snapshot/getlist']")
    page.locator(".snapshot-remove-btn").click()
    message(page, "Snapshot not removed")
    page.evaluate("window.failing.push('/snapshot/save')")
    save.click()

    assert "Failed to fetch" in message(page, "Snapshot not saved").locator(".cm-message-body").inner_text()
    assert page.locator("#custom-download-message").inner_text().strip() == ""
    page.wait_for_timeout(200)
    assert page.evaluate("errors") == []


def click_in_the_snapshot_manager_whose_list_cannot_be_read_again(page, button, reason, refused=None):
    open_snapshots(page)
    clicked = page.get_by_role("button", name=button, exact=True)
    clicked.wait_for()
    if refused:
        page.evaluate("(route) => { window.answers[route] = 'Permission denied'; window.statuses = {[route]: 400}; window.contentTypes = {[route]: 'text/plain'}; }", refused)
    snapshot_list_cannot_be_read(page, reason)
    clicked.click()


def snapshot_manager_with_the_list_it_had(page):
    page.wait_for_timeout(200)
    return (page.evaluate("errors") == [] and page.locator("#snapshot-manager-dialog").is_visible() and page.locator(".snapshot-remove-btn").count() == 1
            and page.evaluate(BUTTONS_OFF) == [False, False, False])


@pytest.mark.parametrize("button, title, rows", [("Save snapshot", "Snapshot saved", []), ("Remove", "Snapshot removed", [[SNAPSHOT]])])
@pytest.mark.parametrize("reason", LIST_NOT_READ)
def test_a_save_or_a_removal_whose_list_cannot_be_read_again_says_that_it_was_done_and_closes_the_snapshot_manager(page, button, title, rows, reason):
    click_in_the_snapshot_manager_whose_list_cannot_be_read_again(page, button, reason)

    box = message(page, title)
    assert kind_of(box) == "warning"
    assert box.locator(".cm-message-body p").all_inner_texts() == [LIST_CLOSED]
    assert items_of(box) == rows
    assert box.locator(".cm-message-detail pre").inner_text() == reason
    assert box.locator(".cm-message-footer button").all_inner_texts() == ["Close"]
    assert not page.locator("#snapshot-manager-dialog").is_visible()
    page.wait_for_timeout(200)
    assert page.evaluate("errors") == []


SNAPSHOT_ROUTES = {"Save snapshot": "/snapshot/save", "Remove": "/snapshot/remove", "Restore": "/snapshot/restore"}
LIST_ROUTE = "/snapshot/getlist"
LATER = "2026-12-11_00-00-00_snapshot"
LISTED = "[...document.querySelectorAll('#snapshot-list-grid tbody tr')].map((row) => row.cells[1].innerText.trim())"
BUTTONS_OFF = "[...document.querySelectorAll('.snapshot-manager button')].map((button) => button.disabled)"
HOLD_THE_NEXT = """async (route) => {
    const { api } = await import('/scripts/api.js');
    const answer = api.fetchApi.bind(api);
    api.fetchApi = (path, options) => path.split('?')[0] != route || window.release ? answer(path, options)
        : new Promise((resolve) => window.release = () => resolve(answer(path, options)));
}"""
HELD = [pytest.param(False, id="its request has no answer yet"), pytest.param(True, id="the list is not read again yet")]


def snapshots_listed(page, names):
    page.evaluate("([route, names]) => { window.answers[route] = {items: names}; }", [LIST_ROUTE, names])


def open_snapshot_manager(page):
    page.get_by_role("button", name="Snapshot Manager", exact=True).click()


def refused(page, route):
    page.evaluate("(route) => { window.answers[route] = 'Permission denied'; (window.statuses ??= {})[route] = 400; (window.contentTypes ??= {})[route] = 'text/plain'; }", route)


def snapshot_manager_shows(page, names):
    page.wait_for_function("(names) => String(%s) == String(names) && !(%s).some(Boolean)" % (LISTED, BUTTONS_OFF), arg=names)


def click_and_hold(page, button, held_route, is_refused=False):
    """Opens the Snapshot Manager with one snapshot and clicks the button; the next request of the route gets no answer until release()."""
    open_menu(page)
    snapshots_listed(page, [SNAPSHOT])
    open_snapshot_manager(page)
    snapshot_manager_shows(page, [SNAPSHOT])
    if is_refused:
        refused(page, SNAPSHOT_ROUTES[button])
    page.evaluate(HOLD_THE_NEXT, held_route)
    page.get_by_role("button", name=button, exact=True).click()
    page.wait_for_function("window.release !== undefined")


def close_the_snapshot_manager(page):
    page.locator("#snapshot-manager-dialog .cm-ui-close").click()


@pytest.mark.parametrize("button", ["Save snapshot", "Remove", "Restore"])
@pytest.mark.parametrize("list_held", HELD)
def test_the_buttons_of_the_snapshot_manager_are_off_until_an_action_and_the_list_after_it_are_done(page, button, list_held):
    click_and_hold(page, button, LIST_ROUTE if list_held else SNAPSHOT_ROUTES[button])

    assert page.evaluate(BUTTONS_OFF) == [True, True, True]
    page.evaluate("window.release()")
    snapshot_manager_shows(page, [SNAPSHOT])
    page.wait_for_timeout(200)
    assert page.evaluate("errors") == []


def test_the_buttons_are_off_while_the_snapshot_manager_opened_again_reads_its_list(page):
    open_menu(page)
    snapshots_listed(page, [SNAPSHOT])
    open_snapshot_manager(page)
    snapshot_manager_shows(page, [SNAPSHOT])
    close_the_snapshot_manager(page)
    page.evaluate(HOLD_THE_NEXT, LIST_ROUTE)
    open_snapshot_manager(page)
    page.wait_for_function("window.release !== undefined")

    assert page.evaluate(BUTTONS_OFF) == [True, True, True]
    snapshots_listed(page, [SNAPSHOT, LATER])
    page.evaluate("window.release()")
    snapshot_manager_shows(page, [SNAPSHOT, LATER])
    page.wait_for_timeout(200)
    assert page.evaluate("errors") == []


@pytest.mark.parametrize("button, title", [("Save snapshot", "Snapshot not saved"), ("Remove", "Snapshot not removed"), ("Restore", "Snapshot not restored")])
@pytest.mark.parametrize("reason", LIST_NOT_READ)
def test_the_buttons_are_back_after_an_action_that_failed_while_the_list_cannot_be_read(page, button, title, reason):
    open_menu(page)
    snapshots_listed(page, [SNAPSHOT])
    open_snapshot_manager(page)
    snapshot_manager_shows(page, [SNAPSHOT])
    refused(page, SNAPSHOT_ROUTES[button])
    snapshot_list_cannot_be_read(page, reason)
    page.get_by_role("button", name=button, exact=True).click()

    message(page, title)
    snapshot_manager_shows(page, [SNAPSHOT])
    assert page.locator("#snapshot-manager-dialog").is_visible()
    page.wait_for_timeout(200)
    assert page.evaluate("errors") == []


@pytest.mark.parametrize("late", [pytest.param(None, id="the late read answers with the list of before"), *LIST_NOT_READ])
def test_the_read_of_an_opening_that_was_closed_before_it_ended_is_not_shown_in_the_snapshot_manager_opened_again(page, late):
    open_menu(page)
    snapshots_listed(page, [SNAPSHOT])
    page.evaluate(HOLD_THE_NEXT, LIST_ROUTE)
    open_snapshot_manager(page)
    page.wait_for_function("window.release !== undefined")
    close_the_snapshot_manager(page)
    snapshots_listed(page, [SNAPSHOT, LATER])
    open_snapshot_manager(page)
    snapshot_manager_shows(page, [SNAPSHOT, LATER])
    if late:
        snapshot_list_cannot_be_read(page, late)
    else:
        snapshots_listed(page, [SNAPSHOT])
    page.evaluate("window.release()")
    page.wait_for_timeout(200)

    assert page.evaluate("errors") == []
    assert page.locator(MESSAGE).count() == 0
    assert page.locator("#snapshot-manager-dialog").is_visible()
    assert page.evaluate(LISTED) == [SNAPSHOT, LATER]


@pytest.mark.parametrize("told", [pytest.param([], id="a save"), pytest.param(["Snapshot not saved"], id="a save that is refused")])
def test_the_snapshot_manager_opened_again_after_a_save_is_done_reads_its_list(page, told):
    open_menu(page)
    snapshots_listed(page, [SNAPSHOT])
    open_snapshot_manager(page)
    snapshot_manager_shows(page, [SNAPSHOT])
    for title in told:
        refused(page, SNAPSHOT_ROUTES["Save snapshot"])
    page.get_by_role("button", name="Save snapshot", exact=True).click()
    snapshot_manager_shows(page, [SNAPSHOT])
    for title in told:
        message(page, title).locator(".cm-message-footer button").click()
    close_the_snapshot_manager(page)
    snapshots_listed(page, [SNAPSHOT, LATER])
    open_snapshot_manager(page)

    snapshot_manager_shows(page, [SNAPSHOT, LATER])
    page.wait_for_timeout(200)
    assert page.evaluate("errors") == []


def open_again_while_the_action_runs(page, button, list_held, is_refused=False):
    click_and_hold(page, button, LIST_ROUTE if list_held else SNAPSHOT_ROUTES[button], is_refused)
    close_the_snapshot_manager(page)
    open_snapshot_manager(page)
    page.locator("#snapshot-manager-dialog").wait_for()


@pytest.mark.parametrize("button, is_refused, listed, said, told", [
    pytest.param("Save snapshot", False, [SNAPSHOT, LATER], "Current snapshot saved.", [], id="a save"),
    pytest.param("Save snapshot", True, [SNAPSHOT, LATER], "", ["Snapshot not saved"], id="a save that is refused"),
    pytest.param("Remove", False, [LATER], "", [], id="a removal"),
    pytest.param("Restore", False, [SNAPSHOT], "", ["Snapshot restore scheduled"], id="a restore")])
@pytest.mark.parametrize("list_held", HELD)
def test_the_snapshot_manager_opened_again_while_an_action_runs_has_its_buttons_off_until_the_action_shows_the_list_there(page, button, is_refused, listed, said, told, list_held):
    open_again_while_the_action_runs(page, button, list_held, is_refused)
    page.wait_for_timeout(200)

    assert page.evaluate(LISTED) == [SNAPSHOT]
    assert page.evaluate(BUTTONS_OFF) == [True, True, True]
    snapshots_listed(page, listed)
    page.evaluate("window.release()")
    snapshot_manager_shows(page, listed)
    page.wait_for_timeout(200)
    assert page.evaluate("errors") == []
    assert page.locator(MESSAGE + " h2").all_inner_texts() == told
    assert page.locator("#snapshot-manager-dialog").is_visible()
    assert page.evaluate(LISTED) == listed
    assert page.locator("#custom-download-message").inner_text().strip() == said


@pytest.mark.parametrize("button, is_refused, title, buttons", [
    pytest.param("Restore", False, "Snapshot restore scheduled", ["Close", "Restart"], id="a restore that is scheduled"),
    pytest.param("Restore", True, "Snapshot not restored", ["Close"], id="a restore that is refused"),
    pytest.param("Remove", True, "Snapshot not removed", ["Close"], id="a removal that is refused"),
    pytest.param("Save snapshot", True, "Snapshot not saved", ["Close"], id="a save that is refused")])
@pytest.mark.parametrize("list_held", HELD)
@pytest.mark.parametrize("reason", LIST_NOT_READ)
def test_an_action_that_ends_in_the_snapshot_manager_opened_again_keeps_its_own_message_and_the_page_when_the_list_cannot_be_read(page, button, is_refused, title, buttons, list_held, reason):
    open_again_while_the_action_runs(page, button, list_held, is_refused)
    snapshot_list_cannot_be_read(page, reason)
    page.evaluate("window.release()")

    message(page, title)
    snapshot_manager_shows(page, [SNAPSHOT])
    page.wait_for_timeout(200)
    assert page.evaluate("errors") == []
    assert [name.strip() for name in message(page, title).locator(".cm-message-footer button").all_inner_texts()] == buttons
    assert page.locator("#snapshot-manager-dialog").is_visible()


@pytest.mark.parametrize("button, title, rows", [("Save snapshot", "Snapshot saved", []), ("Remove", "Snapshot removed", [[SNAPSHOT]])])
@pytest.mark.parametrize("list_held", HELD)
@pytest.mark.parametrize("reason", LIST_NOT_READ)
def test_a_save_or_a_removal_that_ends_in_the_snapshot_manager_opened_again_says_that_it_was_done_and_closes_it_when_the_list_cannot_be_read(page, button, title, rows, list_held, reason):
    open_again_while_the_action_runs(page, button, list_held)
    snapshot_list_cannot_be_read(page, reason)
    page.evaluate("window.release()")

    box = message(page, title)
    assert kind_of(box) == "warning"
    assert box.locator(".cm-message-body p").all_inner_texts() == [LIST_CLOSED]
    assert items_of(box) == rows
    assert box.locator(".cm-message-detail pre").inner_text() == reason
    assert not page.locator("#snapshot-manager-dialog").is_visible()
    page.wait_for_timeout(200)
    assert page.evaluate("errors") == []


@pytest.mark.parametrize("button", ["Save snapshot", "Remove"])
@pytest.mark.parametrize("list_held", HELD)
@pytest.mark.parametrize("reason", LIST_NOT_READ)
def test_an_action_that_ends_after_the_snapshot_manager_was_closed_opens_nothing_and_says_nothing_about_the_list(page, button, list_held, reason):
    click_and_hold(page, button, LIST_ROUTE if list_held else SNAPSHOT_ROUTES[button])
    close_the_snapshot_manager(page)
    snapshot_list_cannot_be_read(page, reason)
    page.evaluate("window.release()")
    page.wait_for_timeout(200)

    assert page.evaluate("errors") == []
    assert page.locator(MESSAGE).count() == 0
    assert not page.locator("#snapshot-manager-dialog").is_visible()


@pytest.mark.parametrize("list_held", HELD)
def test_a_save_that_ends_while_the_snapshot_manager_is_closed_writes_nothing_under_the_list_of_before(page, list_held):
    click_and_hold(page, "Save snapshot", LIST_ROUTE if list_held else SNAPSHOT_ROUTES["Save snapshot"])
    close_the_snapshot_manager(page)
    page.evaluate("window.release()")
    page.wait_for_timeout(200)
    page.evaluate("window.release = undefined")
    page.evaluate(HOLD_THE_NEXT, LIST_ROUTE)
    open_snapshot_manager(page)
    page.wait_for_function("window.release !== undefined")

    assert page.evaluate(LISTED) == [SNAPSHOT]
    assert page.locator("#custom-download-message").inner_text().strip() == ""
    snapshots_listed(page, [SNAPSHOT, LATER])
    page.evaluate("window.release()")
    snapshot_manager_shows(page, [SNAPSHOT, LATER])
    page.wait_for_timeout(200)
    assert page.evaluate("errors") == []


@pytest.mark.parametrize("reason", [None, *LIST_NOT_READ])
def test_a_restore_that_is_scheduled_asks_for_the_restart_in_its_message_and_keeps_the_list(page, reason):
    if reason:
        click_in_the_snapshot_manager_whose_list_cannot_be_read_again(page, "Restore", reason)
    else:
        open_snapshots(page)
        page.get_by_role("button", name="Restore", exact=True).click()

    box = message(page, "Snapshot restore scheduled")
    assert kind_of(box) == "done"
    assert items_of(box) == [[SNAPSHOT]]
    assert box.locator(".cm-message-restart").inner_text() == "Restart ComfyUI to restore it."
    assert [name.strip() for name in box.locator(".cm-message-footer button").all_inner_texts()] == ["Close", "Restart"]
    assert page.locator("#snapshot-manager-dialog button").filter(has_text=re.compile("restart", re.IGNORECASE)).count() == 0
    assert snapshot_manager_with_the_list_it_had(page)
    restart_and_confirm(page, box)


def test_restart_of_a_scheduled_restore_on_comfy_desktop_closes_the_message_and_the_menu(page):
    open_menu(page, electron=True)
    page.evaluate("(snapshot) => { window.answers['/snapshot/getlist'] = {items: [snapshot]}; }", SNAPSHOT)
    page.get_by_role("button", name="Snapshot Manager", exact=True).click()
    page.get_by_role("button", name="Restore", exact=True).click()

    message(page, "Snapshot restore scheduled").get_by_role("button", name=re.compile("^restart$", re.IGNORECASE)).click()
    page.wait_for_function("window.restarts == 1")
    assert page.evaluate("errors") == []
    assert page.locator(MESSAGE).count() == 0
    page.locator("#cm-manager-dialog").wait_for(state="hidden")


@pytest.mark.parametrize("button, route, title", [("Remove", "/snapshot/remove", "Snapshot not removed"), ("Restore", "/snapshot/restore", "Snapshot not restored")])
@pytest.mark.parametrize("reason", LIST_NOT_READ)
def test_an_action_that_failed_shows_its_own_reason_when_the_list_cannot_be_read_again(page, button, route, title, reason):
    click_in_the_snapshot_manager_whose_list_cannot_be_read_again(page, button, reason, refused=route)

    assert items_of(message(page, title)) == [[SNAPSHOT, "Permission denied"]]
    assert snapshot_manager_with_the_list_it_had(page)


MENU = {route: {"json": answer} for route, answer in ANSWERS.items()}
VERSIONS = {"/comfyui_manager/comfyui_versions": {"json": {"versions": ["nightly", "v0.3.60"], "current": "v0.3.59"}}}
SELECT_VERSION = MENU_BUTTON % ("Switch ComfyUI", "Switch ComfyUI") + """
    await until(() => button('Select'));
    button('Select').click();
"""


@pytest.mark.parametrize("server, script", [
    ({**node_list(row_pack(state="enabled", **{"import-fail": True})), "/customnode/import_fail_info": {"fails": True}}, ROW_BUTTON % ".cn-btn-import-failed"),
    ({GIT_URL: {"fails": True}}, f"const {{ install_via_git_url }} = await mod('common.js'); await install_via_git_url('{URL}');"),
    ({PIP: {"fails": True}}, "const { install_pip } = await mod('common.js'); await install_pip('verify-package');"),
    ({**MENU, **VERSIONS, "/comfyui_manager/comfyui_switch_version": {"fails": True}}, SELECT_VERSION),
    ({**MENU, "/manager/reserved": {"json": {"reserved": {"/comfyui": {"kind": "update-comfyui", "version": None}}, "last_result": {}, "last_applied_at": None}},
      "/manager/reserved/cancel": {"fails": True}}, MENU_BUTTON % ("Cancel ComfyUI update", "Cancel ComfyUI update")),
    ({**node_list(row_pack(state="enabled", version="1.0.0", cnr_latest="1.0.0", reserved=RESERVED)),
      "/manager/reserved": {"json": {"reserved": {"pack-x": RESERVED}, "last_result": {}, "last_applied_at": None}}, "/manager/reserved/cancel": {"fails": True}}, RESERVED_ROW),
], ids=["import-failed", "git-url", "pip", "switch-version", "cancel-comfyui-update", "cancel-of-a-row"])
def test_a_click_whose_request_gets_no_answer_says_that_comfyui_does_not_answer(page, server, script):
    prepare(page, server)
    drive(page, script)

    no_connection(page)


@pytest.mark.parametrize("unanswered", ["/manager/queue/status", "/manager/queue/reset", "/manager/queue/install", "/manager/queue/start"])
def test_an_install_of_a_row_whose_request_gets_no_answer_says_so_under_the_list_and_leaves_nothing_loading(page, unanswered):
    prepare(page, {**node_list(row_pack()), unanswered: {"fails": True}})
    drive(page, ROW_BUTTON % "button[mode=\"install\"]")

    no_connection(page)
    assert page.locator(".cn-manager-message").inner_text() == NO_CONNECTION
    assert page.locator(".cn-btn-loading").count() == 0


@pytest.mark.parametrize("unanswered", ["/manager/queue/status", "/manager/queue/reset", "/manager/queue/install_model", "/manager/queue/start"])
def test_an_install_of_a_model_whose_request_gets_no_answer_says_so_under_the_list_and_leaves_nothing_loading(page, unanswered):
    prepare(page, {"/externalmodel/getlist": {"json": {"models": [MODEL]}}, **QUEUE_IDLE, unanswered: {"fails": True}})
    drive(page, MODEL_LIST)

    no_connection(page)
    assert page.locator(".cmm-manager-message").inner_text() == NO_CONNECTION
    assert page.locator(".cmm-btn-loading").count() == 0


TWO_MODELS = MANAGER_MENU + """
    const { ModelManager } = await mod('model-manager.js');
    ModelManager.instance = new ModelManager(app, null);
    ModelManager.instance.show();
    await until(() => document.querySelector('.cmm-manager-grid .tg-select-icon-all'));
    document.querySelector('.cmm-manager-grid .tg-select-icon-all').click();
    await until(() => document.querySelector('.cmm-manager-selection button[mode="install"]'));
    document.querySelector('.cmm-manager-selection button[mode="install"]').click();
"""
# the queue as manager_server.py reports it: an in_progress per task that ended, and one result per ui_id at the end
QUEUE_REPORTS = """
    window.onRequest = (request) => request.path == '/manager/queue/start' && setTimeout(() => {
        const results = %s;
        const model_result = {};
        requested.filter((r) => r.path == '/manager/queue/install_model').forEach((r, i) => {
            model_result[r.body.ui_id] = results[i];
            api.dispatchEvent(new CustomEvent('cm-queue-status', {detail: {status: 'in_progress', target: r.body.ui_id, ui_target: 'model_manager'}}));
        });
        api.dispatchEvent(new CustomEvent('cm-queue-status', {detail: {status: 'done', nodepack_result: {}, model_result}}));
    }, 50);
"""


@pytest.mark.parametrize("field, values", [
    ("url", ["https://example.test/a/a.safetensors", "https://example.test/b/a.safetensors"]),
    ("save_path", ["checkpoints/a", "checkpoints/b"]),
    ("filename", ["a-1.safetensors", "a-2.safetensors"]),
    ("type", ["checkpoint", "vae"]),
], ids=["url", "save-path", "filename", "type"])
@pytest.mark.parametrize("results, cells", [
    ([DOWNLOAD_FAILED, "success"], ["Install", "Refresh Required"]),
    (["success", DOWNLOAD_FAILED], ["Refresh Required", "Install"]),
], ids=["failed-first", "failed-last"])
def test_two_models_with_one_name_and_reference_each_show_their_own_result(page, field, values, results, cells):
    prepare(page, {"/externalmodel/getlist": {"json": {"models": [{**MODEL, field: value} for value in values]}}, **QUEUE_IDLE})
    drive(page, QUEUE_REPORTS % results + TWO_MODELS)

    box = message(page, "Model not installed")
    assert box.locator(".cm-message-body > p").all_inner_texts() == ["1 of 2 models were installed."]
    assert page.locator(".cmm-manager-grid .tg-body .tg-cell").evaluate_all(
        "cells => cells.map((cell) => cell.innerText.trim()).filter((text) => text == 'Install' || text == 'Refresh Required')") == cells


SHOWN_LIST = MANAGER_MENU + """
    const { ModelManager } = await mod('model-manager.js');
    ModelManager.instance = new ModelManager(app, null);
    ModelManager.instance.show();
    await until(() => document.querySelector('.cmm-manager-grid button[mode="install"]'));
"""
CELLS = "cells => cells.map((cell) => cell.innerText.trim()).filter((text) => text == 'Install' || text == 'Refresh Required')"


@pytest.mark.parametrize("target", ["ModelManager.instance.modelList[0].hash", "'the key of a row of another page'"], ids=["a-row-of-this-page", "no-row-of-this-page"])
def test_a_report_of_an_install_that_another_page_started_leaves_the_list_as_it_was(page, target):
    prepare(page, {"/externalmodel/getlist": {"json": {"models": [MODEL]}}, **QUEUE_IDLE})
    drive(page, SHOWN_LIST + """
        api.dispatchEvent(new CustomEvent('cm-queue-status', {detail: {status: 'in_progress', target: %s, ui_target: 'model_manager'}}));
        api.dispatchEvent(new CustomEvent('cm-queue-status', {detail: {status: 'done', nodepack_result: {}, model_result: {[%s]: 'success'}}}));
        await new Promise((resolve) => setTimeout(resolve, 100));
        ModelManager.instance.grid.updateRow(ModelManager.instance.modelList[0]);
    """ % (target, target))

    assert page.locator(".cmm-manager-grid .tg-body .tg-cell").evaluate_all(CELLS) == ["Install"]
    assert [error for error in page.evaluate("errors") if "ResizeObserver loop" not in error] == []


def test_a_row_whose_download_ends_after_the_list_was_shown_again_is_marked(page):
    prepare(page, {"/externalmodel/getlist": {"json": {"models": [MODEL]}}, **QUEUE_IDLE})
    drive(page, """
        // as the server answers it: each answer is a list of its own
        const list = JSON.stringify(window.answers['/externalmodel/getlist']);
        Object.defineProperty(window.answers, '/externalmodel/getlist', {get: () => JSON.parse(list)});
        window.onRequest = (request) => request.path == '/manager/queue/start' && setTimeout(async () => {
            const mine = requested.find((r) => r.path == '/manager/queue/install_model').body.ui_id;
            const shown = ModelManager.instance.modelList;
            ModelManager.instance.show();
            await until(() => ModelManager.instance.modelList != shown && document.querySelector('.cmm-manager-grid button[mode="install"]'));
            api.dispatchEvent(new CustomEvent('cm-queue-status', {detail: {status: 'in_progress', target: mine, ui_target: 'model_manager'}}));
            api.dispatchEvent(new CustomEvent('cm-queue-status', {detail: {status: 'done', nodepack_result: {}, model_result: {[mine]: 'success'}}}));
        }, 50);
        const { ModelManager } = await mod('model-manager.js');
        ModelManager.instance = new ModelManager(app, null);
        ModelManager.instance.show();
        await until(() => document.querySelector('.cmm-manager-grid button[mode="install"]'));
        document.querySelector('.cmm-manager-grid button[mode="install"]').click();
    """.replace("const { ModelManager }", MANAGER_MENU + "const { ModelManager }", 1))

    page.wait_for_function("document.querySelector('.cmm-manager-message')?.innerText.includes('Refresh')")
    assert page.locator(".cmm-manager-grid .tg-body .tg-cell").evaluate_all(CELLS) == ["Refresh Required"]


def test_a_row_whose_download_ends_while_the_next_request_is_sent_is_marked(page):
    models = [{**MODEL, "filename": name, "url": "https://example.test/" + name} for name in ["a-1.safetensors", "a-2.safetensors"]]
    prepare(page, {"/externalmodel/getlist": {"json": {"models": models}}, **QUEUE_IDLE})
    drive(page, """
        // a queue that is at work already: it reports the first row as soon as it was asked for
        window.onRequest = (request) => {
            const sent = requested.filter((r) => r.path == '/manager/queue/install_model').map((r) => r.body.ui_id);
            if(request.path == '/manager/queue/install_model' && sent.length == 1) {
                api.dispatchEvent(new CustomEvent('cm-queue-status', {detail: {status: 'in_progress', target: sent[0], ui_target: 'model_manager'}}));
            }
            if(request.path == '/manager/queue/start') {
                setTimeout(() => {
                    api.dispatchEvent(new CustomEvent('cm-queue-status', {detail: {status: 'in_progress', target: sent[1], ui_target: 'model_manager'}}));
                    api.dispatchEvent(new CustomEvent('cm-queue-status', {detail: {status: 'done', nodepack_result: {},
                        model_result: {[sent[0]]: 'success', [sent[1]]: 'success'}}}));
                }, 50);
            }
        };
    """ + TWO_MODELS)

    page.wait_for_function("document.querySelector('.cmm-manager-message')?.innerText.includes('Refresh')")
    assert page.locator(".cmm-manager-grid .tg-body .tg-cell").evaluate_all(CELLS) == ["Refresh Required", "Refresh Required"]


def test_two_rows_with_one_key_are_both_marked(page):
    prepare(page, {"/externalmodel/getlist": {"json": {"models": [MODEL, {**MODEL}]}}, **QUEUE_IDLE})
    drive(page, QUEUE_REPORTS % ["success", "success"] + TWO_MODELS)

    page.wait_for_function("document.querySelector('.cmm-manager-message')?.innerText.includes('Refresh')")
    assert page.locator(".cmm-manager-grid .tg-body .tg-cell").evaluate_all(CELLS) == ["Refresh Required", "Refresh Required"]


def test_a_result_of_another_install_is_left_out_of_what_this_install_reports(page):
    prepare(page, {"/externalmodel/getlist": {"json": {"models": [MODEL]}}, **QUEUE_IDLE})
    drive(page, """
        window.onRequest = (request) => request.path == '/manager/queue/start' && setTimeout(() => {
            const mine = requested.find((r) => r.path == '/manager/queue/install_model').body.ui_id;
            api.dispatchEvent(new CustomEvent('cm-queue-status', {detail: {status: 'in_progress', target: mine, ui_target: 'model_manager'}}));
            api.dispatchEvent(new CustomEvent('cm-queue-status', {detail: {status: 'done', nodepack_result: {},
                model_result: {[mine]: 'success', 'the key of a row of another page': %r}}}));
        }, 50);
    """ % DOWNLOAD_FAILED + MODEL_LIST)

    page.wait_for_function("document.querySelector('.cmm-manager-message')?.innerText.includes('Refresh')")
    assert page.locator("#cm-message-dialog h2").all_inner_texts() == []
    assert page.locator(".cmm-manager-grid .tg-body .tg-cell").evaluate_all(CELLS) == ["Refresh Required"]


# what the queue reports of one task that ended, and of the queue that ended with it
REPORT = """
    const report = (key) => {
        api.dispatchEvent(new CustomEvent('cm-queue-status', {detail: {status: 'in_progress', target: key, ui_target: 'model_manager'}}));
        api.dispatchEvent(new CustomEvent('cm-queue-status', {detail: {status: 'done', nodepack_result: {}, model_result: {[key]: 'success'}}}));
    };
    const asked = () => requested.filter((r) => r.path == '/manager/queue/install_model').map((r) => r.body.ui_id);
    const started = () => requested.filter((r) => r.path == '/manager/queue/start').length;
"""
TWO_ROWS = [{**MODEL, "filename": name, "url": "https://example.test/" + name} for name in ["a-1.safetensors", "a-2.safetensors"]]


def test_an_install_whose_request_is_sent_while_the_queue_of_the_one_before_ends_is_marked(page):
    prepare(page, {"/externalmodel/getlist": {"json": {"models": TWO_ROWS}}, **QUEUE_IDLE})
    drive(page, REPORT + """
        window.onRequest = (request) => {
            if(request.path == '/manager/queue/start' && started() == 1) {
                setTimeout(() => document.querySelectorAll('.cmm-manager-grid button[mode="install"]')[1].click());
            }
            if(request.path == '/manager/queue/install_model' && asked().length == 2) {
                report(asked()[0]);
            }
            if(request.path == '/manager/queue/start' && started() == 2) {
                setTimeout(() => { report(asked()[1]); window.reported = true; }, 50);
            }
        };
    """ + MODEL_LIST)

    page.wait_for_function("window.reported")
    assert page.locator(".cmm-manager-grid .tg-body .tg-cell").evaluate_all(CELLS) == ["Refresh Required", "Refresh Required"]
    assert page.locator(".cmm-manager-stop").is_hidden()


def test_a_queue_of_another_page_that_ends_while_the_request_of_an_install_is_sent_leaves_the_install_going(page):
    prepare(page, {"/externalmodel/getlist": {"json": {"models": [MODEL]}}, **QUEUE_IDLE})
    drive(page, REPORT + """
        window.onRequest = (request) => {
            if(request.path == '/manager/queue/install_model') {
                api.dispatchEvent(new CustomEvent('cm-queue-status', {detail: {status: 'done', nodepack_result: {},
                    model_result: {'the key of a row of another page': 'success'}}}));
            }
            if(request.path == '/manager/queue/start') {
                setTimeout(() => { report(asked()[0]); window.reported = true; }, 50);
            }
        };
    """ + MODEL_LIST)

    page.wait_for_function("window.reported")
    assert page.locator(".cmm-manager-grid .tg-body .tg-cell").evaluate_all(CELLS) == ["Refresh Required"]
    assert "Refresh" in page.locator(".cmm-manager-message").inner_text()


def test_an_install_whose_rows_are_all_reported_before_its_requests_are_answered_is_over(page):
    prepare(page, {"/externalmodel/getlist": {"json": {"models": [MODEL]}}, **QUEUE_IDLE, "/manager/queue/start": {"status": 201}})
    drive(page, REPORT + """
        // a queue that is at work already: it has run the row before the request for it is answered, and goes on
        window.onRequest = (request) => {
            if(request.path == '/manager/queue/install_model') {
                report(asked()[0]);
            }
            if(request.path == '/manager/queue/start') {
                setTimeout(() => window.started = true, 50);
            }
        };
    """ + MODEL_LIST)

    page.wait_for_function("window.started")
    assert page.locator(".cmm-manager-grid .tg-body .tg-cell").evaluate_all(CELLS) == ["Refresh Required"]
    assert page.locator(".cmm-manager-stop").is_hidden()
    assert page.locator(".cmm-btn-loading").count() == 0


def test_a_row_that_the_queue_refused_is_not_of_this_page_when_another_page_installs_it(page):
    prepare(page, {"/externalmodel/getlist": {"json": {"models": [MODEL]}}, **QUEUE_IDLE, "/manager/queue/install_model": QUEUE_REFUSED})
    drive(page, REPORT + TWO_MODELS + """
        await until(() => document.querySelector('#cm-message-dialog h2'));
        window.loading = document.querySelectorAll('.cmm-btn-loading').length;
        report(ModelManager.instance.modelList[0].hash);
        await new Promise((resolve) => setTimeout(resolve, 100));
        ModelManager.instance.grid.updateRow(ModelManager.instance.modelList[0]);
    """)

    assert page.locator(".cmm-manager-grid .tg-body .tg-cell").evaluate_all(CELLS) == ["Install"]
    assert "Refresh" not in page.locator(".cmm-manager-message").inner_text()
    assert page.evaluate("loading") == 0


def test_an_install_that_gets_no_answer_leaves_the_one_before_it_going(page):
    prepare(page, {"/externalmodel/getlist": {"json": {"models": TWO_ROWS}}, **QUEUE_IDLE})
    drive(page, REPORT + """
        window.onRequest = (request) => request.path == '/manager/queue/start' && setTimeout(async () => {
            window.failing.push('/manager/queue/status');
            document.querySelectorAll('.cmm-manager-grid button[mode="install"]')[1].click();
            await until(() => document.querySelector('#cm-message-dialog h2'));
            report(asked()[0]);
            window.reported = true;
        });
    """ + MODEL_LIST)

    page.wait_for_function("window.reported")
    assert page.locator(".cmm-manager-grid .tg-body .tg-cell").evaluate_all(CELLS) == ["Refresh Required", "Install"]
    assert "Refresh" in page.locator(".cmm-manager-message").inner_text()


def test_an_install_that_got_no_answer_ends_with_the_queue_of_the_next_one(page):
    prepare(page, {"/externalmodel/getlist": {"json": {"models": TWO_ROWS}}, **QUEUE_IDLE, "/manager/queue/install_model": {"fails": True}})
    drive(page, REPORT + """
        window.onRequest = (request) => request.path == '/manager/queue/start' && setTimeout(() => {
            report(asked()[1]);
            window.reported = true;
        }, 50);
    """ + MODEL_LIST + """
        await until(() => document.querySelector('#cm-message-dialog h2'));
        window.failing = [];
        document.querySelectorAll('.cmm-manager-grid button[mode="install"]')[1].click();
    """)

    page.wait_for_function("window.reported")
    page.wait_for_timeout(100)
    assert page.locator(".cmm-manager-grid .tg-body .tg-cell").evaluate_all(CELLS) == ["Install", "Refresh Required"]
    assert page.locator(".cmm-manager-stop").is_hidden()


def test_an_install_that_gets_no_answer_after_the_queue_reported_its_row_is_over(page):
    prepare(page, {"/externalmodel/getlist": {"json": {"models": TWO_ROWS}}, **QUEUE_IDLE})
    drive(page, REPORT + """
        window.onRequest = (request) => {
            if(request.path == '/manager/queue/start') {
                setTimeout(() => document.querySelectorAll('.cmm-manager-grid button[mode="install"]')[1].click());
            }
            if(request.path == '/manager/queue/install_model' && asked().length == 2) {
                // the queue ends with both rows, and the request for the second gets no answer
                asked().forEach((key) => api.dispatchEvent(new CustomEvent('cm-queue-status',
                    {detail: {status: 'in_progress', target: key, ui_target: 'model_manager'}})));
                api.dispatchEvent(new CustomEvent('cm-queue-status', {detail: {status: 'done', nodepack_result: {},
                    model_result: {[asked()[0]]: 'success', [asked()[1]]: 'success'}}}));
                window.failing.push('/manager/queue/install_model');
            }
        };
    """ + MODEL_LIST)

    no_connection(page)
    assert page.locator(".cmm-manager-grid .tg-body .tg-cell").evaluate_all(CELLS) == ["Refresh Required", "Refresh Required"]
    assert page.locator(".cmm-manager-stop").is_hidden()


@pytest.mark.parametrize("unanswered", ["/manager/queue/status", "/manager/queue/reset", "/manager/queue/uninstall", "/manager/queue/start"])
def test_an_uninstall_whose_request_gets_no_answer_says_so_to_the_list_that_asked(page, unanswered):
    prepare(page, {**QUEUE_IDLE, unanswered: {"fails": True}})
    drive(page, """
        const { uninstallNodes } = await mod('common.js');
        await uninstallNodes([{title: 'Some Pack', name: 'some-pack'}], {onError: (text) => window.said = text});
    """)

    no_connection(page)
    assert page.evaluate("said") == NO_CONNECTION


def test_versions_that_get_no_answer_leave_the_list_usable(page):
    prepare(page, {**node_list(row_pack(version="1.0.0", cnr_latest="1.0.0")), "/customnode/versions/pack-x": {"fails": True}})
    drive(page, ROW_BUTTON % "button[mode=\"install\"]")

    no_connection(page)
    assert page.locator(".cn-manager-keywords").is_enabled()


@pytest.mark.parametrize("name, route", [("Update ComfyUI", "/manager/queue/update_comfyui"), ("Update All", "/manager/queue/update_all"),
                                         ("Switch ComfyUI", "/comfyui_manager/comfyui_versions")])
def test_a_click_of_the_menu_that_gets_no_answer_leaves_the_buttons_of_the_menu_as_they_were(page, name, route):
    prepare(page, {**MENU, route: {"fails": True}})
    drive(page, MENU_BUTTON % (name, name))

    no_connection(page)
    assert {"Update All", "Update ComfyUI", "Switch ComfyUI", "Restart"} <= set(page.locator("#cm-manager-dialog button:enabled").all_inner_texts())
    assert page.get_by_role("button", name="Switch ComfyUI", exact=True).evaluate("button => button.style.backgroundColor") == ""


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


@pytest.mark.parametrize("key", ["constructor", "__proto__"])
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
