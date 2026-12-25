import json
import os
from pathlib import Path

import pytest

from js_lift import NODE, JsSource, run_node, slice_braced

JS = JsSource(Path(os.environ.get("MANAGER_JS_DIR") or (Path(__file__).resolve().parent.parent / "comfyui_manager" / "js")))

pytestmark = pytest.mark.skipif(NODE is None, reason="node is required to execute the lifted production JS")


def switch(version, status, versions_status=200, reserved=None, readable=True):
    script = """
        const shown = [], requested = [];
        const COMFYUI_KEY = '/comfyui';
        let comfyui_reserved = null, asks_after_restart = false;
        const askAfterRestart = () => { asks_after_restart = true; };
        const update_comfyui_button = {};
        const fetchData = async (path) => (%s ? {data: {reserved: %s}} : {error: new Error('Failed to load data')});
        const api = {clientId: 'client', fetchApi: async (path, options) => {
            if(path == '/v2/comfyui_manager/comfyui_versions') {
                if(%s === null) throw new TypeError('Failed to fetch');
                return {status: %s, json: async () => ({versions: ['nightly', 'v0.3.60'], current: 'v0.3.59'})};
            }
            requested.push({path, body: JSON.parse(options.body)});
            if(path == '/v2/comfyui_manager/comfyui_switch_version' && %s === null) throw new TypeError('Failed to fetch');
            return {status: path == '/v2/comfyui_manager/comfyui_switch_version' ? %s : 200};
        }};
        const switch_comfyui_button = {style: {}};
        const update_policy_combo = {value: 'unchanged'};
        let update_policy_chosen = false;
        let chosen;
        const showVersionSelectorDialog = (versions, current, onSelect) => { chosen = onSelect(%s); };
        const infoToast = (text) => shown.push('toast: ' + text);
        const customAlert = (text) => shown.push('alert: ' + text);
        const show_no_connection = (exception) => shown.push('no connection: ' + exception.message);
        %s
        %s
        %s
        await switchComfyUI();
        await chosen;
        console.log(JSON.stringify({shown, requested, update_policy: update_policy_combo.value, update_policy_chosen, asks_after_restart,
                                    button_disabled: switch_comfyui_button.disabled, button: switch_comfyui_button.innerText}));
    """ % (json.dumps(readable), json.dumps(reserved or {}), json.dumps(versions_status), json.dumps(versions_status), json.dumps(status),
           json.dumps(status), json.dumps(version),
           *(slice_braced(JS.text("comfyui-manager.js"), name)
             for name in ("async function switchComfyUI()", "async function showComfyUIReservation()", "function labelComfyUIButtons()")))
    return run_node(script)


def switch_request(version):
    return {"path": "/v2/comfyui_manager/comfyui_switch_version",
            "body": {"ver": version, "client_id": "client", "ui_id": "client"}}


@pytest.mark.parametrize("version", ["nightly", "v0.3.60"])
def test_a_switch_that_was_reserved_says_so_and_leaves_the_update_policy_to_the_start(version):
    did = switch(version, 200, reserved={"/comfyui": {"kind": "switch-comfyui", "version": version}})

    assert did["requested"] == [switch_request(version)]
    assert did["update_policy"] == "unchanged"
    assert did["update_policy_chosen"] is False
    assert did["shown"] == [f"toast: The switch of ComfyUI to {version} is scheduled. Restart ComfyUI to carry it out."]
    assert did["button"] == f"Cancel switch to {version}"
    assert did["asks_after_restart"] is True


def test_a_switch_to_the_version_comfyui_is_at_says_so():
    did = switch("v0.3.59", 200)

    assert did["requested"] == [switch_request("v0.3.59")]
    assert did["shown"] == ["toast: ComfyUI is already at v0.3.59"]
    assert did["button"] == "Switch ComfyUI"
    assert did["asks_after_restart"] is False


@pytest.mark.parametrize("version", ["nightly", "v0.3.60"])
@pytest.mark.parametrize("status, shown", [
    (400, "alert: Failed to switch ComfyUI version."),
    (500, "alert: Failed to switch ComfyUI version."),
    (None, "no connection: Failed to fetch"),
], ids=["400", "500", "no-answer"])
def test_a_switch_that_did_not_happen_leaves_the_update_policy(version, status, shown):
    did = switch(version, status)

    assert did["requested"] == [switch_request(version)]
    assert did["update_policy"] == "unchanged"
    assert did["update_policy_chosen"] is False
    assert did["shown"] == [shown]


@pytest.mark.parametrize("versions_status, shown", [
    (400, "alert: Failed to fetch ComfyUI versions."),
    (None, "no connection: Failed to fetch"),
], ids=["400", "no-answer"])
def test_without_the_list_of_versions_nothing_is_switched(versions_status, shown):
    did = switch("v0.3.60", 200, versions_status=versions_status)

    assert did["requested"] == []
    assert did["shown"] == [shown]
    assert did["button_disabled"] is False


def test_a_switch_whose_reservation_cannot_be_read_back_claims_no_state():
    did = switch("v0.3.60", 200, readable=False)

    assert did["requested"] == [switch_request("v0.3.60")]
    assert did["shown"] == ["toast: The switch of ComfyUI to v0.3.60 was asked, but the scheduled actions could not be read."]
