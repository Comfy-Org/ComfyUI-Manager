# ruff: noqa: F811 -- the page fixture is imported by name and taken as an argument
import pytest

from test_manager_messages import (BATCH, MESSAGE, NO_CONNECTION, OBSERVE, answer, items_of, kind_of, last_batch, message,
                                   open_custom_nodes_manager, requested)
from test_update_all_result import ANSWERS, finish, open_menu, page  # noqa: F401 -- fixture

playwright = pytest.importorskip("playwright.sync_api")

POLICY = "/v2/manager/policy/dependency"
CHECK = "/v2/customnode/dependency_changes"
VERSIONS = "/v2/customnode/versions/pack-x"
QUESTION = "Change installed packages?"
NOT_CHECKED = "Dependencies not checked"
HINT = "Other nodepacks that use these packages can stop working."
NUMPY = {"name": "numpy", "installed": "2.5.4", "version": "1.26.4", "downgrade": True}
PACKAGING = {"name": "packaging", "installed": "24.1", "version": "26.4", "downgrade": False}
CHANGES = {"changes": [NUMPY, PACKAGING], "not_checked": []}
NO_WHEEL = {"requirement": "numpy<2", "reason": "ERROR: No matching distribution found for numpy<2"}
NOT_FETCHED = "Failed to get the archive: pack-x@1.0.1: Connection refused"
NO_LIST = "The answer of the check has no list of changes and of lines that were not checked."
OF_THE_REGISTRY = {"version": "1.0.0", "cnr_latest": "1.0.1"}
INSTALL = ".cn-manager-grid button[mode='install']"
WATCH_REQUESTS = """async () => {
    const { api } = await import('/scripts/api.js');
    const fetchApi = api.fetchApi.bind(api);
    api.fetchApi = (path, options) => {
        window.onRequest?.(path.split('?')[0], options?.body ? JSON.parse(options.body) : null);
        return fetchApi(path, options);
    };
}"""


def pack(name="x", **fields):
    return {"id": f"pack-{name}", "title": f"Pack {name.upper()}", "state": "not-installed", "author": "someone", "description": "",
            "files": [f"https://example.test/pack-{name}"], "version": "unknown", **fields}


def custom_nodes_manager(page, *packs, policy="ask", check=CHANGES, status=200, content_type=None):
    open_menu(page)
    page.evaluate(OBSERVE)
    answer(page, POLICY, policy)
    answer(page, CHECK, check, status, content_type)
    open_custom_nodes_manager(page, {row["id"]: row for row in packs or [pack()]})


def not_fetched(page, *packs):
    custom_nodes_manager(page, *packs, check=NOT_FETCHED, status=422, content_type="text/plain")


def batches(page):
    return requested(page, BATCH)


def lists_of(box):
    return box.locator(".cm-message-list").evaluate_all("""lists => lists.map((list) => [
        list.querySelector('h3 > span')?.innerText ?? null,
        [...list.classList].find((name) => /^cm-message-(error|warning|info)$/.test(name)).slice('cm-message-'.length)])""")


def test_an_install_that_changes_installed_packages_asks_before_anything_is_queued(page):
    custom_nodes_manager(page)
    page.locator(INSTALL).click()

    box = message(page, QUESTION)
    assert kind_of(box) == "warning"
    assert box.locator(".cm-message-body > p").all_inner_texts() == ["Installing 'Pack X' changes Python packages that are already installed.", HINT]
    assert lists_of(box) == [["Downgrade", "warning"], ["Upgrade", "warning"]]
    assert items_of(box) == [["numpy", "2.5.4 → 1.26.4"], ["packaging", "24.1 → 26.4"]]
    assert box.locator(".cm-message-footer button").all_inner_texts() == ["Cancel", "Install"]
    assert batches(page) == []


def select_version(page):
    page.get_by_role("button", name="Select", exact=True).click()


@pytest.mark.parametrize("row, mode, selected_version", [
    (pack(), "install", None),
    (pack(**OF_THE_REGISTRY), "install", "latest"),
    (pack(state="enabled", active_version="1.0.0", **OF_THE_REGISTRY), "switch", "latest"),
], ids=["a nodepack of a channel", "a version of the registry", "a switch to another version"])
def test_the_check_gets_the_row_that_the_install_sends_and_the_install_goes_on_as_without_a_question(page, row, mode, selected_version):
    custom_nodes_manager(page, row)
    answer(page, VERSIONS, [{"version": "1.0.1"}, {"version": "1.0.0"}])
    page.locator(f".cn-manager-grid button[mode='{mode}']").click()
    if selected_version:
        select_version(page)
    message(page, QUESTION).get_by_role("button", name="Install", exact=True).click()

    sent = last_batch(page)
    assert requested(page, CHECK) == sent["install"]
    assert [row.get("selected_version") for row in sent["install"]] == [selected_version]
    assert len(batches(page)) == 1
    assert page.locator(MESSAGE).count() == 0


@pytest.mark.parametrize("answer_no", [
    lambda page, box: box.get_by_role("button", name="Cancel", exact=True).click(),
    lambda page, box: page.keyboard.press("Escape"),
    lambda page, box: box.locator(".cm-ui-close").click(),
], ids=["Cancel", "Escape", "the x of the frame"])
@pytest.mark.parametrize("prepare, title", [(custom_nodes_manager, QUESTION), (not_fetched, NOT_CHECKED)], ids=["changes", "not checked"])
def test_a_question_that_is_not_confirmed_queues_nothing_and_leaves_the_list_as_it_was(page, prepare, title, answer_no):
    prepare(page)
    status = page.locator(".cn-manager-status").inner_text()
    page.locator(INSTALL).click()
    answer_no(page, message(page, title))

    page.wait_for_function("!document.querySelector('.cn-btn-loading')")
    page.wait_for_timeout(200)
    assert page.locator(MESSAGE).count() == 0
    assert batches(page) == []
    assert (status, page.locator(".cn-manager-status").inner_text()) == ("1 nodepack", "1 nodepack")
    assert page.locator(".cn-manager-message").inner_text() == ""
    assert page.evaluate("errors") == []


def test_while_a_nodepack_is_checked_the_status_says_so_and_the_clicked_button_is_loading(page):
    custom_nodes_manager(page)
    page.evaluate(WATCH_REQUESTS)
    page.evaluate("""(check) => window.onRequest = (path) => {
        if(path == check) {
            window.during = {status: document.querySelector('.cn-manager-status').innerText,
                             loading: document.querySelector(".cn-manager-grid button[mode='install']").classList.contains('cn-btn-loading')};
        }
    }""", CHECK)
    page.locator(INSTALL).click()

    message(page, QUESTION)
    assert page.evaluate("during") == {"status": "Checking dependencies of Pack X ...", "loading": True}


def test_with_do_not_check_an_install_asks_nothing_and_checks_nothing(page):
    custom_nodes_manager(page, policy="none")
    page.locator(INSTALL).click()

    assert [row["id"] for row in last_batch(page)["install"]] == ["pack-x"]
    assert requested(page, CHECK) == []
    assert page.evaluate("shown") == []


def test_a_dependency_setting_that_the_server_does_not_tell_is_taken_as_ask(page):
    custom_nodes_manager(page, policy="none")
    answer(page, POLICY, "none", 500)
    page.locator(INSTALL).click()

    message(page, QUESTION)
    assert len(requested(page, CHECK)) == 1
    assert batches(page) == []


def test_an_install_that_changes_no_installed_package_goes_on_without_a_question(page):
    custom_nodes_manager(page, check={"changes": [], "not_checked": []})
    page.locator(INSTALL).click()

    assert [row["id"] for row in last_batch(page)["install"]] == ["pack-x"]
    assert len(requested(page, CHECK)) == 1
    assert page.evaluate("shown") == []


def test_a_check_that_could_not_be_made_says_why_and_the_install_can_go_on_without_it(page):
    not_fetched(page)
    page.locator(INSTALL).click()

    box = message(page, NOT_CHECKED)
    assert kind_of(box) == "error"
    assert lists_of(box) == [[None, "error"]]
    assert items_of(box) == [["Pack X", NOT_FETCHED]]
    assert box.locator(".cm-message-body > p").all_inner_texts() == ["The nodepack can be installed without the check."]
    assert box.locator(".cm-message-footer button").all_inner_texts() == ["Cancel", "Install anyway"]
    assert batches(page) == []

    box.get_by_role("button", name="Install anyway", exact=True).click()
    assert [row["id"] for row in last_batch(page)["install"]] == ["pack-x"]


@pytest.mark.parametrize("status", [500, 503])
def test_a_check_that_the_server_fails_is_a_check_that_could_not_be_made(page, status):
    custom_nodes_manager(page, check="", status=status)
    page.locator(INSTALL).click()

    box = message(page, NOT_CHECKED)
    assert items_of(box) == [["Pack X", f"HTTP {status}"]]
    assert batches(page) == []

    box.get_by_role("button", name="Install anyway", exact=True).click()
    assert [row["id"] for row in last_batch(page)["install"]] == ["pack-x"]


@pytest.mark.parametrize("changes, title, lists, items, confirm", [
    ([], NOT_CHECKED, [["Lines not checked", "warning"]], [["numpy<2", NO_WHEEL["reason"]]], "Install anyway"),
    ([PACKAGING], QUESTION, [["Upgrade", "warning"], ["Lines not checked", "warning"]], [["packaging", "24.1 → 26.4"], ["numpy<2", NO_WHEEL["reason"]]], "Install"),
], ids=["nothing is known to change", "with a change"])
def test_a_line_that_was_not_checked_is_asked_about_before_anything_is_queued(page, changes, title, lists, items, confirm):
    custom_nodes_manager(page, check={"changes": changes, "not_checked": [NO_WHEEL]})
    page.locator(INSTALL).click()

    box = message(page, title)
    assert kind_of(box) == "warning"
    assert (lists_of(box), items_of(box)) == (lists, items)
    assert batches(page) == []

    box.get_by_role("button", name=confirm, exact=True).click()
    assert [row["id"] for row in last_batch(page)["install"]] == ["pack-x"]


def an_answer_that_is_not_json(page):
    custom_nodes_manager(page)
    page.evaluate("""async (check) => {
        const { api } = await import('/scripts/api.js');
        const fetchApi = api.fetchApi.bind(api);
        api.fetchApi = (path, options) => path == check ? new Response('<html></html>', {headers: {'Content-Type': 'text/html'}}) : fetchApi(path, options);
    }""", CHECK)


@pytest.mark.parametrize("prepare", [
    lambda page: custom_nodes_manager(page, check={}),
    lambda page: custom_nodes_manager(page, check={"changes": None, "not_checked": []}),
    lambda page: custom_nodes_manager(page, check={"changes": []}),
    an_answer_that_is_not_json,
], ids=["no list", "null in place of the list", "no list of the lines that were not checked", "a body that is not JSON"])
def test_an_answer_of_the_check_without_the_list_of_changes_is_a_check_that_could_not_be_made(page, prepare):
    prepare(page)
    page.locator(INSTALL).click()

    box = message(page, NOT_CHECKED)
    assert kind_of(box) == "error"
    assert items_of(box) == [["Pack X", NO_LIST]]
    assert box.locator(".cm-message-footer button").all_inner_texts() == ["Cancel", "Install anyway"]
    assert batches(page) == []

    box.get_by_role("button", name="Install anyway", exact=True).click()
    assert [row["id"] for row in last_batch(page)["install"]] == ["pack-x"]


@pytest.mark.parametrize("status, body, content_type, refusal, reason", [
    (404, "A security error has occurred. Please check the terminal logs", "text/plain", {"reason": "allow_git_url_install"},
     "Install via Git URL is turned off."),
    (403, "A security error has occurred. Please check the terminal logs", "text/plain", {"reason": "security_level"},
     "The security level of the Manager does not allow this action."),
    (400, "Invalid installation request", "text/plain", {"text": "Invalid installation request"}, "Invalid installation request"),
], ids=["404", "403", "400"])
def test_a_refusal_that_the_install_gets_as_well_is_reported_once_by_the_install(page, status, body, content_type, refusal, reason):
    custom_nodes_manager(page, check=body, status=status, content_type=content_type)
    answer(page, BATCH, {"failed": ["pack-x"], "reasons": {"pack-x": refusal}})
    page.locator(INSTALL).click()

    box = message(page, "Nodepack not installed")
    assert items_of(box) == [["Pack X", reason]]
    assert {seen["title"] for seen in page.evaluate("shown")} == {"Nodepack not installed"}
    assert len(requested(page, CHECK)) == 1


TAKEN = "Install path already exists: custom_nodes/pack-x"


def test_a_task_that_would_fail_without_being_scheduled_is_not_asked_about_and_the_queue_reports_it(page):
    """The check refuses it with the reason, the batch takes it, and the task fails with that reason."""
    custom_nodes_manager(page, check=TAKEN, status=400, content_type="text/plain")
    page.locator(INSTALL).click()
    [row] = last_batch(page)["install"]
    finish(page, {row["ui_id"]: TAKEN})

    box = message(page, "Nodepack not installed")
    assert items_of(box) == [["Pack X", TAKEN]]
    assert {seen["title"] for seen in page.evaluate("shown")} == {"Nodepack not installed"}
    assert len(requested(page, CHECK)) == 1


@pytest.mark.parametrize("unanswered", [POLICY, CHECK])
def test_a_check_that_gets_no_answer_says_so_under_the_list_and_leaves_nothing_loading(page, unanswered):
    custom_nodes_manager(page)
    page.evaluate("(path) => (window.unreachable ??= []).push(path)", unanswered)
    page.locator(INSTALL).click()

    box = message(page, NO_CONNECTION)
    assert box.locator(".cm-message-detail pre").text_content() == "Failed to fetch"
    assert page.locator(".cn-manager-message").inner_text() == NO_CONNECTION
    assert page.locator(".cn-btn-loading").count() == 0
    assert batches(page) == []


@pytest.mark.parametrize("row, mode, asks", [
    (pack(state="disabled"), "enable", False), (pack(state="updatable"), "update", False), (pack(state="enabled"), "disable", False),
    (pack(state="enabled", **{"import-fail": True}), "fix", False), (pack(state="enabled"), "uninstall", True),
    (pack(state="enabled", **{"invalid-installation": True}), "reinstall", True),
], ids=["enable", "update", "disable", "fix", "uninstall", "reinstall"])
def test_what_is_not_an_install_or_a_switch_is_not_checked(page, row, mode, asks):
    custom_nodes_manager(page, row)
    page.locator(f".cn-manager-grid button[mode='{mode}']").click()
    if asks:
        page.get_by_role("button", name="Confirm").click()

    last_batch(page)
    assert requested(page, POLICY) == [None], "the menu alone reads the setting, when it opens"
    assert requested(page, CHECK) == []
    assert page.evaluate("shown.filter((seen) => seen.box == '#cm-message-dialog')") == []


def test_the_nodepacks_of_a_selection_are_checked_one_at_a_time_and_asked_about_together(page):
    custom_nodes_manager(page, *(pack(name) for name in "xyz"))
    page.evaluate(WATCH_REQUESTS)
    page.evaluate("""(check) => {
        window.checked = [];
        window.onRequest = (path, body) => {
            if(path == check) {
                statuses[path] = {'pack-y': 422, 'pack-z': 404}[body.id] ?? 200;
                checked.push([body.id, document.querySelector('.cn-manager-status').innerText]);
            }
        };
    }""", CHECK)
    page.locator(".cn-manager-grid .tg-select-icon-all").click()
    page.locator(".cn-manager-selection button[mode='install']").click()

    box = message(page, QUESTION)
    assert page.evaluate("checked") == [["pack-" + name, f"Checking dependencies of Pack {name.upper()} ..."] for name in "xyz"]
    assert box.locator(".cm-message-body > p").first.inner_text() == "Installing 'Pack X' changes Python packages that are already installed."
    assert lists_of(box) == [["Downgrade", "warning"], ["Upgrade", "warning"], ["Not checked", "error"]]
    assert items_of(box)[-1] == ["Pack Y", "HTTP 422"]
    assert batches(page) == []

    box.get_by_role("button", name="Install", exact=True).click()
    assert sorted(row["id"] for row in last_batch(page)["install"]) == ["pack-x", "pack-y", "pack-z"]


SETTINGS = "#cm-manager-dialog .setting-item"


@pytest.mark.parametrize("stored, shown", [("none", "Do not check"), ("ask", "Ask before changes")])
def test_the_menu_shows_the_stored_dependency_setting_after_the_update_setting(page, stored, shown):
    open_menu(page, answers={**ANSWERS, POLICY: stored})

    labels = page.locator(SETTINGS + " .form-label").all_inner_texts()
    assert labels[labels.index("Update"):] == ["Update", "Dependency"]
    combo = page.locator(SETTINGS, has_text="Dependency").locator("select")
    assert combo.get_attribute("title") == "Before an install, check whether it changes Python packages that are already installed."
    assert combo.locator("option").all_inner_texts() == ["Do not check", "Ask before changes"]
    page.wait_for_function("(stored) => [...document.querySelectorAll('%s select')].at(-1).value == stored" % SETTINGS, arg=stored)
    assert combo.locator("option:checked").inner_text() == shown


@pytest.mark.parametrize("stored, chosen", [("none", "ask"), ("ask", "none")])
def test_a_choice_of_the_dependency_setting_is_sent_to_the_server(page, stored, chosen):
    open_menu(page, answers={**ANSWERS, POLICY: stored})
    page.wait_for_function("(stored) => [...document.querySelectorAll('%s select')].at(-1).value == stored" % SETTINGS, arg=stored)

    page.locator(SETTINGS, has_text="Dependency").locator("select").select_option(chosen)

    page.wait_for_function("requested.some((request) => request.method == 'POST' && request.path == '%s')" % POLICY)
    assert [body for body in requested(page, POLICY) if body is not None] == [{"value": chosen}]


def shows(page, stored):
    page.wait_for_function("(stored) => [...document.querySelectorAll('%s select')].at(-1).value == stored" % SETTINGS, arg=stored)


def dependency_combo(page, stored):
    open_menu(page, answers={**ANSWERS, POLICY: stored})
    page.evaluate(OBSERVE)
    shows(page, stored)
    return page.locator(SETTINGS, has_text="Dependency").locator("select")


@pytest.mark.parametrize("stored, chosen", [("none", "ask"), ("ask", "none")])
def test_a_choice_of_the_dependency_setting_that_gets_no_answer_says_so_and_the_combo_shows_the_setting_as_before(page, stored, chosen):
    combo = dependency_combo(page, stored)
    page.evaluate("(path) => window.unreachable = [path]", POLICY)
    combo.select_option(chosen)

    box = message(page, NO_CONNECTION)
    assert box.locator(".cm-message-detail pre").text_content() == "Failed to fetch"
    shows(page, stored)


@pytest.mark.parametrize("running", ["none", "ask"], ids=["the server kept the setting", "the server runs with the choice"])
@pytest.mark.parametrize("status, body, reason", [(500, "", "HTTP 500"), (400, "Invalid request", "Invalid request")])
def test_a_choice_of_the_dependency_setting_that_is_not_saved_says_why_and_the_combo_shows_what_the_server_runs_with(page, running, status, body, reason):
    combo = dependency_combo(page, "none")
    page.evaluate("""async ([policy, status, body, running]) => {
        const { api } = await import('/scripts/api.js');
        const fetchApi = api.fetchApi.bind(api);
        api.fetchApi = (path, options) => {
            if(path == policy && options?.method == 'POST') {
                answers[policy] = running;
                return new Response(body, {status});
            }
            return fetchApi(path, options);
        };
    }""", [POLICY, status, body, running])
    combo.select_option("ask")

    box = message(page, "Setting not saved")
    assert kind_of(box) == "error"
    assert box.locator(".cm-message-body > p").all_inner_texts() == [reason]
    page.wait_for_function("(policy) => requested.filter((request) => request.path == policy).length == 2", arg=POLICY)
    shows(page, running)


def test_a_choice_that_is_not_saved_on_a_server_that_does_not_tell_the_setting_shows_what_it_showed_before(page):
    combo = dependency_combo(page, "none")
    answer(page, POLICY, "a page of a proxy", 502)
    combo.select_option("ask")

    message(page, "Setting not saved")
    page.wait_for_function("(policy) => requested.filter((request) => request.path == policy).length == 3", arg=POLICY)
    page.wait_for_timeout(200)
    assert combo.input_value() == "none"


def test_a_choice_of_the_dependency_setting_that_is_saved_shows_no_message(page):
    combo = dependency_combo(page, "none")
    combo.select_option("ask")

    page.wait_for_function("requested.some((request) => request.method == 'POST' && request.path == '%s')" % POLICY)
    page.wait_for_timeout(100)
    assert (combo.input_value(), page.evaluate("shown"), page.evaluate("errors")) == ("ask", [], [])
