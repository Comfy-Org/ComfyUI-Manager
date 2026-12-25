import pytest

import test_update_all_result
from test_manager_messages import (MENU, MESSAGE, NO_CONNECTION, NODE_LIST, PLAIN_TEXT, QUEUE_ENDS, QUEUE_IDLE, ROW_BUTTON, drive, items_of, kind_of,
                                   message, no_connection, prepare, requested, row_pack)

playwright = pytest.importorskip("playwright.sync_api")
page = test_update_all_result.page

POLICY = "/manager/policy/dependency"
CHECK = "/customnode/dependency_changes"
INSTALL = "/manager/queue/install"
START = "/manager/queue/start"
QUEUED = ["/manager/queue/reset", INSTALL, START]
QUESTION = "Change installed packages?"
NOT_CHECKED = "Dependencies not checked"
HINT = "Other nodepacks that use these packages can stop working."
NUMPY = {"name": "numpy", "installed": "2.5.4", "version": "1.26.4", "downgrade": True}
PACKAGING = {"name": "packaging", "installed": "24.1", "version": "26.4", "downgrade": False}
CHANGES = {"json": {"changes": [NUMPY, PACKAGING], "not_checked": []}}
NOTHING_CHANGES = {"json": {"changes": [], "not_checked": []}}
NO_WHEEL = {"requirement": "numpy<2", "reason": "ERROR: No matching distribution found for numpy<2"}
NOT_FETCHED = {"status": 422, "text": "Failed to get the archive: pack-x@1.0.1: Connection refused", **PLAIN_TEXT}
NO_LIST = "The answer of the check has no list of changes and of lines that were not checked."
SERVER_ERROR = {"status": 500, "text": "500 Internal Server Error\n\nServer got itself in trouble", **PLAIN_TEXT}
CLICK = ROW_BUTTON % "button[mode=\"%s\"]"
SELECT_VERSION = "await until(() => button('Select')); button('Select').click();"
VERSIONS = {"/customnode/versions/pack-x": {"json": [{"version": "1.0.1"}, {"version": "1.0.0"}]}}
OF_THE_REGISTRY = {"version": "1.0.0", "cnr_latest": "1.0.1"}


def server(*packs, policy="ask", check=CHANGES, **answers):
    packs = packs or [row_pack()]
    return {"/customnode/getlist": {"json": {"channel": "default", "node_packs": {pack["id"]: pack for pack in packs}}},
            "/customnode/getmappings": {"json": {}}, **QUEUE_IDLE, POLICY: {"text": policy}, CHECK: check, **answers}


def queue_requests(page):
    return page.evaluate("requested.filter((request) => request.method == 'POST' && request.path.startsWith('/manager/queue/')).map((request) => request.path)")


def started(page):
    page.wait_for_function("requested.some((request) => request.path == '%s')" % START)


def lists_of(box):
    return box.locator(".cm-message-list").evaluate_all("""lists => lists.map((list) => [
        list.querySelector('h3 > span')?.innerText ?? null,
        [...list.classList].find((name) => /^cm-message-(error|warning|info)$/.test(name)).slice('cm-message-'.length)])""")


def test_an_install_that_changes_installed_packages_asks_before_anything_is_queued(page):
    prepare(page, server())
    drive(page, CLICK % "install")

    box = message(page, QUESTION)
    assert kind_of(box) == "warning"
    assert box.locator(".cm-message-body > p").all_inner_texts() == ["Installing 'Pack X' changes Python packages that are already installed.", HINT]
    assert lists_of(box) == [["Downgrade", "warning"], ["Upgrade", "warning"]]
    assert items_of(box) == [["numpy", "2.5.4 → 1.26.4"], ["packaging", "24.1 → 26.4"]]
    assert box.locator(".cm-message-footer button").all_inner_texts() == ["Cancel", "Install"]
    assert queue_requests(page) == []


@pytest.mark.parametrize("pack, click, selected_version", [
    (row_pack(), CLICK % "install", None),
    (row_pack(**OF_THE_REGISTRY), CLICK % "install" + SELECT_VERSION, "latest"),
    (row_pack(state="enabled", active_version="1.0.0", **OF_THE_REGISTRY), CLICK % "switch" + SELECT_VERSION, "latest"),
], ids=["a nodepack of a channel", "a version of the registry", "a switch to another version"])
def test_the_check_gets_the_body_of_the_install_request_and_install_goes_on_as_without_a_question(page, pack, click, selected_version):
    prepare(page, server(pack, **VERSIONS))
    drive(page, click)
    message(page, QUESTION).get_by_role("button", name="Install", exact=True).click()

    started(page)
    assert queue_requests(page) == QUEUED
    assert requested(page, CHECK) == requested(page, INSTALL)
    assert [body.get("selected_version") for body in requested(page, CHECK)] == [selected_version]
    assert page.locator(MESSAGE).count() == 0


@pytest.mark.parametrize("answer", [
    lambda page, box: box.get_by_role("button", name="Cancel", exact=True).click(),
    lambda page, box: page.keyboard.press("Escape"),
    lambda page, box: box.locator(".cm-ui-close").click(),
], ids=["Cancel", "Escape", "the x of the frame"])
@pytest.mark.parametrize("check, title", [(CHANGES, QUESTION), (NOT_FETCHED, NOT_CHECKED)], ids=["changes", "not checked"])
def test_a_question_that_is_not_confirmed_queues_nothing_and_leaves_the_list_as_it_was(page, check, title, answer):
    prepare(page, server(check=check))
    drive(page, CLICK % "install")
    answer(page, message(page, title))

    page.wait_for_function("!document.querySelector('.cn-btn-loading')")
    page.wait_for_timeout(200)
    assert page.locator(MESSAGE).count() == 0
    assert queue_requests(page) == []
    assert page.locator(".cn-manager-status").inner_text() == "1 nodepack"
    assert page.locator(".cn-manager-message").inner_text() == ""
    assert page.evaluate("errors") == []


def test_while_a_nodepack_is_checked_the_status_says_so_and_the_clicked_button_is_loading(page):
    prepare(page, server())
    drive(page, """window.onRequest = (request) => {
        if(request.path == '%s') {
            window.during = {status: document.querySelector('.cn-manager-status').innerText,
                             loading: document.querySelector('.cn-manager-grid button[mode="install"]').classList.contains('cn-btn-loading')};
        }
    };""" % CHECK + CLICK % "install")

    message(page, QUESTION)
    assert page.evaluate("during") == {"status": "Checking dependencies of Pack X ...", "loading": True}


def test_with_do_not_check_an_install_asks_nothing_and_checks_nothing(page):
    prepare(page, server(policy="none"))
    drive(page, CLICK % "install")

    started(page)
    assert requested(page, CHECK) == []
    assert page.evaluate("shown") == []
    assert queue_requests(page) == QUEUED


def test_a_dependency_setting_that_the_server_does_not_tell_is_taken_as_ask(page):
    prepare(page, server(**{POLICY: {"status": 500, "text": "none"}}))
    drive(page, CLICK % "install")

    message(page, QUESTION)
    assert len(requested(page, CHECK)) == 1
    assert queue_requests(page) == []


def test_an_install_that_changes_no_installed_package_goes_on_without_a_question(page):
    prepare(page, server(check=NOTHING_CHANGES))
    drive(page, CLICK % "install")

    started(page)
    assert len(requested(page, CHECK)) == 1
    assert page.evaluate("shown") == []
    assert queue_requests(page) == QUEUED


@pytest.mark.parametrize("check, reason", [
    (NOT_FETCHED, ["Failed to get the archive: pack-x@1.0.1: Connection refused"]),
    (SERVER_ERROR, ["500 Internal Server Error Server got itself in trouble"]),
    ({"status": 502}, ["HTTP 502"]),
    ({"json": {}}, [NO_LIST]),
    ({"json": {"changes": None, "not_checked": []}}, [NO_LIST]),
    ({"json": {"changes": []}}, [NO_LIST]),
    ({"text": "<html><body>a page of a proxy</body></html>", "unreadable": True}, [NO_LIST]),
], ids=["422", "500", "a status that the route does not answer", "200 without changes", "200 with changes that are no list", "200 without the lines that were not checked", "200 that is not JSON"])
def test_a_check_that_could_not_be_made_says_why_and_the_install_can_go_on_without_it(page, check, reason):
    prepare(page, server(check=check))
    drive(page, CLICK % "install")

    box = message(page, NOT_CHECKED)
    assert kind_of(box) == "error"
    assert lists_of(box) == [[None, "error"]]
    assert items_of(box) == [["Pack X", *reason]]
    assert box.locator(".cm-message-body > p").all_inner_texts() == ["The nodepack can be installed without the check."]
    assert queue_requests(page) == []

    box.get_by_role("button", name="Install anyway", exact=True).click()
    started(page)
    assert queue_requests(page) == QUEUED


@pytest.mark.parametrize("changes, title, lists, items, confirm", [
    ([], NOT_CHECKED, [["Lines not checked", "warning"]], [["numpy<2", NO_WHEEL["reason"]]], "Install anyway"),
    ([PACKAGING], QUESTION, [["Upgrade", "warning"], ["Lines not checked", "warning"]], [["packaging", "24.1 → 26.4"], ["numpy<2", NO_WHEEL["reason"]]], "Install"),
], ids=["nothing is known to change", "with a change"])
def test_a_line_that_was_not_checked_is_asked_about_before_anything_is_queued(page, changes, title, lists, items, confirm):
    prepare(page, server(check={"json": {"changes": changes, "not_checked": [NO_WHEEL]}}))
    drive(page, CLICK % "install")

    box = message(page, title)
    assert kind_of(box) == "warning"
    assert (lists_of(box), items_of(box)) == (lists, items)
    assert queue_requests(page) == []

    box.get_by_role("button", name=confirm, exact=True).click()
    started(page)
    assert queue_requests(page) == QUEUED


@pytest.mark.parametrize("refusal, reason", [
    ({"status": 404, "text": "A security error has occurred. Please check the terminal logs", **PLAIN_TEXT},
     "A security error has occurred. Please check the terminal logs"),
    ({"status": 403, "json": {"error": "security_level"}}, "The security level of the Manager does not allow this action."),
    ({"status": 400, "text": "Invalid installation request", **PLAIN_TEXT}, "Invalid installation request"),
], ids=["404", "403", "400"])
def test_a_refusal_that_the_install_gets_as_well_is_reported_once_by_the_install(page, refusal, reason):
    prepare(page, server(check=refusal, **{INSTALL: refusal}))
    drive(page, CLICK % "install")

    box = message(page, "Nodepack not installed")
    assert items_of(box) == [["Pack X", reason]]
    assert {seen["title"] for seen in page.evaluate("shown")} == {"Nodepack not installed"}
    assert len(requested(page, CHECK)) == 1


TAKEN = "Install path already exists: custom_nodes/pack-x"
TASK_FAILS = QUEUE_ENDS % ("model_result: {}, nodepack_result: {[cnm.install_context.targets[0].hash]: %r}" % TAKEN)


def test_a_request_that_the_queue_fails_at_once_is_not_asked_about_and_the_queue_reports_it(page):
    """The check refuses it with the reason, the install route takes it, and the task fails with that reason."""
    prepare(page, server(check={"status": 400, "text": TAKEN, **PLAIN_TEXT}))
    drive(page, TASK_FAILS + CLICK % "install")

    box = message(page, "Nodepack not installed")
    assert items_of(box) == [["Pack X", TAKEN]]
    assert {seen["title"] for seen in page.evaluate("shown")} == {"Nodepack not installed"}
    assert (len(requested(page, CHECK)), queue_requests(page)) == (1, QUEUED)


BUSY = "[ComfyUI-Manager] There are already tasks in progress. Please try again after it is completed. (0/1)"
PROCESSING = "answers['/manager/queue/status'] = {is_processing: true, done_count: 0, total_count: 1};"
WATCH_ALERTS = "window.alerts = []; window.app.extensionManager.toast.addAlert = (message) => alerts.push(message);"
QUEUE_STARTS_DURING_THE_CHECK = WATCH_ALERTS + "window.onRequest = (request) => { if(request.path == '%s') { %s } };" % (CHECK, PROCESSING)


@pytest.mark.parametrize("check, title, confirm", [(NOTHING_CHANGES, None, None), (CHANGES, QUESTION, "Install"), (NOT_FETCHED, NOT_CHECKED, "Install anyway")],
                         ids=["no question", "changes confirmed", "not checked, confirmed"])
def test_a_queue_that_started_while_the_nodepack_was_checked_is_left_alone_as_by_a_click_at_that_moment(page, check, title, confirm):
    prepare(page, server(check=check))
    drive(page, QUEUE_STARTS_DURING_THE_CHECK + CLICK % "install")
    if title:
        message(page, title).get_by_role("button", name=confirm, exact=True).click()

    page.wait_for_function("alerts.length > 0", timeout=5000)
    page.wait_for_function("!document.querySelector('.cn-btn-loading')")
    page.wait_for_timeout(200)
    assert page.evaluate("alerts") == [BUSY]
    assert queue_requests(page) == []
    assert page.locator(".cn-manager-status").inner_text() == "1 nodepack"
    assert page.locator(".cn-manager-message").inner_text() == ""
    assert page.evaluate("errors") == []


def test_a_click_while_the_queue_is_processing_is_told_so_and_nothing_is_checked(page):
    prepare(page, server())
    drive(page, WATCH_ALERTS + PROCESSING + CLICK % "install")

    page.wait_for_function("alerts.length > 0", timeout=5000)
    page.wait_for_timeout(200)
    assert page.evaluate("alerts") == [BUSY]
    assert requested(page, CHECK) == [] and queue_requests(page) == []
    assert page.locator(".cn-btn-loading").count() == 0


TWO_CLICKS = WATCH_ALERTS + NODE_LIST % "NORMAL" + """
    const fetchApi = api.fetchApi.bind(api);
    api.fetchApi = async (path, options) => {
        if(path == '%(check)s' && !window.held) {
            window.held = JSON.parse(options.body).id;
            await until(() => requested.some((request) => request.path == '%(start)s'));
        }
        return fetchApi(path, options);
    };
    window.onRequest = (request) => { if(request.path == '%(start)s') { %(processing)s } };
    const [first, second] = document.querySelectorAll('.cn-manager-grid button[mode="install"]');
    first.click();
    await until(() => window.held);
    second.click();
""" % {"check": CHECK, "start": START, "processing": PROCESSING}


def test_an_install_that_another_click_started_during_the_check_keeps_its_queue(page):
    prepare(page, server(*[row_pack(id="pack-" + name, title="Pack " + name.upper()) for name in "xy"], check=NOTHING_CHANGES))
    drive(page, TWO_CLICKS)

    page.wait_for_function("alerts.length > 0", timeout=5000)
    page.wait_for_timeout(200)
    first = page.evaluate("held")
    assert page.evaluate("alerts") == [BUSY]
    assert queue_requests(page) == QUEUED
    assert [body["id"] for body in requested(page, INSTALL)] == [({"pack-x", "pack-y"} - {first}).pop()]
    assert sorted(body["id"] for body in requested(page, CHECK)) == ["pack-x", "pack-y"]
    assert page.locator(".cn-manager-grid .cn-btn-loading").count() == 1


@pytest.mark.parametrize("unanswered", [POLICY, CHECK])
def test_a_check_that_gets_no_answer_says_so_under_the_list_and_leaves_nothing_loading(page, unanswered):
    prepare(page, {**server(), unanswered: {"fails": True}})
    drive(page, CLICK % "install")

    no_connection(page)
    assert page.locator(".cn-manager-message").inner_text() == NO_CONNECTION
    assert page.locator(".cn-btn-loading").count() == 0
    assert queue_requests(page) == []


@pytest.mark.parametrize("pack, mode", [
    (row_pack(state="disabled"), "enable"), (row_pack(state="enabled"), "update"), (row_pack(state="enabled"), "disable"),
    (row_pack(state="enabled"), "uninstall"), (row_pack(state="enabled", **{"import-fail": True}), "fix"),
    (row_pack(state="enabled", **{"invalid-installation": True}), "reinstall"),
], ids=["enable", "update", "disable", "uninstall", "fix", "reinstall"])
def test_what_is_not_an_install_or_a_switch_is_not_checked(page, pack, mode):
    prepare(page, server(pack))
    drive(page, CLICK % mode)

    started(page)
    assert requested(page, POLICY) == []
    assert requested(page, CHECK) == []
    assert page.evaluate("shown") == []


SELECTED = NODE_LIST % "NORMAL" + """
    window.checked = [];
    window.onRequest = (request) => {
        if(request.path == '%s') {
            statuses[request.path] = {'pack-y': 422, 'pack-z': 404}[request.body.id] ?? 200;
            checked.push([request.body.id, document.querySelector('.cn-manager-status').innerText]);
        }
    };
    cnm.grid.selectAll();
    await until(() => document.querySelector('.cn-manager-selection button[mode="install"]'));
    document.querySelector('.cn-manager-selection button[mode="install"]').click();
""" % CHECK


def test_the_nodepacks_of_a_selection_are_checked_one_at_a_time_and_asked_about_together(page):
    packs = [row_pack(id="pack-" + name, title="Pack " + name.upper()) for name in "xyz"]
    prepare(page, server(*packs))
    drive(page, SELECTED)

    box = message(page, QUESTION)
    assert sorted(page.evaluate("checked")) == [["pack-" + name, f"Checking dependencies of Pack {name.upper()} ..."] for name in "xyz"]
    assert box.locator(".cm-message-body > p").first.inner_text() == "Installing 'Pack X' changes Python packages that are already installed."
    assert lists_of(box) == [["Downgrade", "warning"], ["Upgrade", "warning"], ["Not checked", "error"]]
    assert items_of(box)[-1] == ["Pack Y", "HTTP 422"]
    assert queue_requests(page) == []

    box.get_by_role("button", name="Install", exact=True).click()
    started(page)
    assert sorted(body["id"] for body in requested(page, INSTALL)) == ["pack-x", "pack-y", "pack-z"]


OPEN_MENU = """
    await mod('comfyui-manager.js');
    window.extension.commands.find((command) => command.id == 'Comfy.Manager.Menu.ToggleVisibility').function();
    await until(() => document.querySelector('#cm-manager-dialog .setting-item'));
"""
SETTINGS = "#cm-manager-dialog .setting-item"


@pytest.mark.parametrize("stored, shown", [("none", "Do not check"), ("ask", "Ask before changes")])
def test_the_menu_shows_the_stored_dependency_setting_after_the_update_setting(page, stored, shown):
    prepare(page, {**MENU, POLICY: {"text": stored}})
    drive(page, OPEN_MENU)

    labels = page.locator(SETTINGS + " .form-label").all_inner_texts()
    assert labels[labels.index("Update"):] == ["Update", "Dependency"]
    combo = page.locator(SETTINGS, has_text="Dependency").locator("select")
    assert combo.get_attribute("title") == "Before an install, check whether it changes Python packages that are already installed."
    assert combo.locator("option").all_inner_texts() == ["Do not check", "Ask before changes"]
    page.wait_for_function("(stored) => [...document.querySelectorAll('%s select')].at(-1).value == stored" % SETTINGS, arg=stored)
    assert combo.locator("option:checked").inner_text() == shown


def setting_that_shows(page, stored):
    prepare(page, {**MENU, POLICY: {"text": stored}})
    drive(page, OPEN_MENU)
    page.wait_for_function("(stored) => [...document.querySelectorAll('%s select')].at(-1).value == stored" % SETTINGS, arg=stored)
    return page.locator(SETTINGS, has_text="Dependency").locator("select")


@pytest.mark.parametrize("stored, chosen", [("none", "ask"), ("ask", "none")])
def test_a_choice_of_the_dependency_setting_is_sent_to_the_server_and_nothing_is_said(page, stored, chosen):
    combo = setting_that_shows(page, stored)

    combo.select_option(chosen)

    page.wait_for_function("requested.some((request) => request.method == 'POST' && request.path == '%s')" % POLICY)
    page.wait_for_timeout(200)
    assert requested(page, POLICY) == [None, {"value": chosen}]
    assert combo.input_value() == chosen
    assert page.evaluate("shown") == []


@pytest.mark.parametrize("stored, chosen", [("none", "ask"), ("ask", "none")])
def test_a_choice_of_the_dependency_setting_that_gets_no_answer_says_so_and_the_setting_shows_what_it_showed_before(page, stored, chosen):
    combo = setting_that_shows(page, stored)
    page.evaluate("failing.push('%s')" % POLICY)

    combo.select_option(chosen)

    no_connection(page)
    assert combo.input_value() == stored


NOT_SAVED = """() => {
    window.onRequest = (request) => {
        if(request.path == '%s') {
            statuses[request.path] = request.method == 'POST' ? 500 : 200;
            if(request.method == 'POST') answers[request.path] = '%s';
        }
    };
}"""


@pytest.mark.parametrize("server_has", ["ask", "none"], ids=["the server runs with the choice", "the server keeps what it had"])
def test_a_choice_of_the_dependency_setting_that_is_not_saved_says_so_and_the_setting_shows_what_the_server_has(page, server_has):
    combo = setting_that_shows(page, "none")
    page.evaluate(NOT_SAVED % (POLICY, server_has))

    combo.select_option("ask")

    box = message(page, "Setting not saved")
    assert kind_of(box) == "error"
    assert box.locator(".cm-message-body").inner_text() == "HTTP 500"
    page.wait_for_function("requested.filter((request) => request.path == '%s').length == 3" % POLICY)
    page.wait_for_timeout(200)
    assert requested(page, POLICY) == [None, {"value": "ask"}, None]
    assert combo.input_value() == server_has


def test_a_choice_that_is_not_saved_on_a_server_that_does_not_tell_the_setting_shows_what_it_showed_before(page):
    combo = setting_that_shows(page, "none")
    page.evaluate("statuses['%s'] = 502; answers['%s'] = 'a page of a proxy'" % (POLICY, POLICY))

    combo.select_option("ask")

    message(page, "Setting not saved")
    page.wait_for_function("requested.filter((request) => request.path == '%s').length == 3" % POLICY)
    page.wait_for_timeout(200)
    assert combo.input_value() == "none"
