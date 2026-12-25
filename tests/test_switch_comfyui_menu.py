import json
import os
from pathlib import Path

import pytest

from js_lift import NODE, JsSource, run_node, slice_braced

JS = JsSource(Path(os.environ.get("MANAGER_JS_DIR") or (Path(__file__).resolve().parent.parent / "js")))

pytestmark = pytest.mark.skipif(NODE is None, reason="node is required to execute the lifted production JS")


def switch(version, status, versions_status=200, reserved_after=None, readable=True):
    script = """
        const shown = [], requested = [];
        const api = {fetchApi: async (path, options) => {
            if(path == '/comfyui_manager/comfyui_versions') {
                if(%s === null) throw new TypeError('Failed to fetch');
                return {status: %s, json: async () => ({versions: ['nightly', 'v0.3.60'], current: 'v0.3.59'})};
            }
            requested.push({path, body: JSON.parse(options.body)});
            if(path == '/comfyui_manager/comfyui_switch_version' && %s === null) throw new TypeError('Failed to fetch');
            return {status: path == '/comfyui_manager/comfyui_switch_version' ? %s : 200};
        }};
        const switch_comfyui_button = {style: {}};
        const update_policy_combo = {value: 'unchanged'};
        let update_policy_chosen = false;
        let comfyui_reserved = null;
        const load_comfyui_reservation = async () => {
            requested.push({path: '/manager/reserved'});
            if(!%s) return false;
            comfyui_reserved = %s;
            return true;
        };
        let chosen;
        const showVersionSelectorDialog = (versions, current, onSelect) => { chosen = onSelect(%s); };
        const infoToast = (text) => shown.push('toast: ' + text);
        const customAlert = (text) => shown.push('alert: ' + text);
        const handle403Response = async () => shown.push('security level message');
        const show_no_connection = (exception) => shown.push('no connection: ' + exception.message);
        %s
        await switchComfyUI();
        await chosen;
        console.log(JSON.stringify({shown, requested, update_policy: update_policy_combo.value, update_policy_chosen,
                                    button_disabled: switch_comfyui_button.disabled}));
    """ % (json.dumps(versions_status), json.dumps(versions_status), json.dumps(status), json.dumps(status), json.dumps(readable), json.dumps(reserved_after), json.dumps(version),
           slice_braced(JS.text("comfyui-manager.js"), "async function switchComfyUI()"))
    return run_node(script)


def switch_request(version):
    return {"path": "/comfyui_manager/comfyui_switch_version", "body": {"ver": version}}


@pytest.mark.parametrize("version", ["nightly", "v0.3.60"])
def test_a_switch_that_is_reserved_says_so_and_leaves_the_update_policy_to_the_start(version):
    did = switch(version, 200, reserved_after={"kind": "switch-comfyui", "version": version})

    assert did["requested"] == [switch_request(version), {"path": "/manager/reserved"}]
    assert did["update_policy"] == "unchanged"
    assert did["update_policy_chosen"] is False
    assert did["shown"] == [f"toast: The switch of ComfyUI to {version} is scheduled. Restart ComfyUI to carry it out."]


def test_a_switch_to_the_version_that_comfyui_is_at_reserves_nothing():
    did = switch("v0.3.59", 200)

    assert did["requested"] == [switch_request("v0.3.59"), {"path": "/manager/reserved"}]
    assert did["update_policy"] == "unchanged"
    assert did["shown"] == ["toast: ComfyUI is already at v0.3.59"]


@pytest.mark.parametrize("version", ["nightly", "v0.3.60"])
@pytest.mark.parametrize("status, shown", [
    (403, "security level message"),
    (400, "alert: Failed to switch ComfyUI version."),
    (500, "alert: Failed to switch ComfyUI version."),
    (None, "no connection: Failed to fetch"),
], ids=["403", "400", "500", "no-answer"])
def test_a_switch_that_did_not_happen_leaves_the_update_policy(version, status, shown):
    did = switch(version, status)

    assert did["requested"] == [switch_request(version)]
    assert did["update_policy"] == "unchanged"
    assert did["update_policy_chosen"] is False
    assert did["shown"] == [shown]


@pytest.mark.parametrize("versions_status, shown", [(400, "alert: Failed to fetch ComfyUI versions."), (None, "no connection: Failed to fetch")],
                         ids=["400", "no-answer"])
def test_without_the_list_of_versions_nothing_is_switched(versions_status, shown):
    did = switch("v0.3.60", 200, versions_status=versions_status)

    assert did["requested"] == []
    assert did["shown"] == [shown]
    assert did["button_disabled"] is False


def test_a_switch_whose_reservation_cannot_be_read_back_claims_no_state():
    did = switch("v0.3.60", 200, readable=False)

    assert did["requested"] == [switch_request("v0.3.60"), {"path": "/manager/reserved"}]
    assert did["shown"] == ["toast: The switch of ComfyUI to v0.3.60 was asked, but the scheduled actions could not be read."]
