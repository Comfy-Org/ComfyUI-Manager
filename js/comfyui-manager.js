import { api } from "../../scripts/api.js";
import { app } from "../../scripts/app.js";
import { $el, ComfyDialog } from "../../scripts/ui.js";
import {
	SUPPORTED_OUTPUT_NODE_TYPES,
	ShareDialog,
	ShareDialogChooser,
	getPotentialOutputsAndOutputNodes,
	showShareDialog,
	showYouMLShareDialog
} from "./comfyui-share-common.js";
import {
	free_models, install_pip, install_via_git_url, manager_instance,
	rebootAPI, setManagerInstance, show_message, customAlert, customPrompt,
	infoToast, showTerminal, handle403Response, outcomeKind, show_no_connection, failureOf,
	managerFetch, NotLoggedIn, isRefusedByLogin, isLoginOn, ensureLogin, canLogOut, logOut, followComfyUser, stopQueue
} from "./common.js";
import { ComponentBuilderDialog, getPureName, load_component_policy, load_components, set_component_policy } from "./components-manager.js";
import { CustomNodesManager } from "./custom-nodes-manager.js";
import { NodeUsageAnalyzer } from "./node-usage-analyzer.js";
import { ModelManager } from "./model-manager.js";
import { SnapshotManager } from "./snapshot.js";
import { buildGuiFrame, createSettingsCombo } from "./comfyui-gui-builder.js";

let loaded_without_login = false;
let manager_version = await getVersion();

var docStyle = document.createElement('style');
docStyle.innerHTML = `
.comfy-toast {
	position: fixed;
	bottom: 20px;
	left: 50%;
	transform: translateX(-50%);
	background-color: rgba(0, 0, 0, 0.7);
	color: white;
	padding: 10px 20px;
	border-radius: 5px;
	z-index: 1000;
	transition: opacity 0.5s;
}

.comfy-toast-fadeout {
	opacity: 0;
}

#cm-manager-dialog {
	width: 1000px;
	height: auto;
	box-sizing: content-box;
	z-index: 1000;
	overflow-y: auto;
}

#cm-manager-dialog br {
	margin-bottom: 1em;
}

.cb-widget {
	width: 400px;
	height: 25px;
	box-sizing: border-box;
	z-index: 1000;
	margin-top: 10px;
	margin-bottom: 5px;
}

.cb-widget-input {
	width: 305px;
	height: 25px;
	box-sizing: border-box;
}
.cb-widget-input:disabled {
	background-color: #444444;
	color: white;
}

.cb-widget-input-label {
	width: 90px;
	height: 25px;
	box-sizing: border-box;
	color: white;
	text-align: right;
	display: inline-block;
	margin-right: 5px;
}

.cm-menu-container {
	padding : calc(var(--spacing)*2);
	column-gap: 20px;
	display: flex;
	flex-wrap: wrap;
	justify-content: center;
	box-sizing: content-box;
}

.cm-menu-column {
	display: flex;
	flex-direction: column;
	flex: 1 1 auto;
	width: 300px;
	box-sizing: content-box;
}

.cm-title {
	background-color: black;
	text-align: center;
	height: 40px;
	width: calc(100% - 10px);
	font-weight: bold;
	justify-content: center;
	align-content: center;
	vertical-align: middle;
}

#custom-nodes-grid a {
	color: #5555FF;
	font-weight: bold;
	text-decoration: none;
}

#custom-nodes-grid a:hover {
	color: #7777FF;
	text-decoration: underline;
}

#external-models-grid a {
	color: #5555FF;
	font-weight: bold;
	text-decoration: none;
}

#external-models-grid a:hover {
	color: #7777FF;
	text-decoration: underline;
}

.cm-notice-board {
	width: auto;
	height: 280px;
	overflow: auto;
	color: var(--input-text);
	border: 1px solid var(--descrip-text);
	padding: 5px 10px;
	overflow-x: hidden;
	box-sizing: content-box;
}

.cm-notice-board > ul {
	display: block;
	list-style-type: disc;
	margin-block-start: 1em;
	margin-block-end: 1em;
	margin-inline-start: 0px;
	margin-inline-end: 0px;
	padding-inline-start: 40px;
}

.cm-conflicted-nodes-text {
	background-color: #CCCC55 !important;
	color: #AA3333 !important;
	font-size: 10px;
	border-radius: 5px;
	padding: 10px;
}

.cm-warn-note {
	background-color: #101010 !important;
	color: #FF3800 !important;
	font-size: 13px;
	border-radius: 5px;
	padding: 10px;
	overflow-x: hidden;
	overflow: auto;
}

.cm-info-note {
	background-color: #101010 !important;
	color: #FF3800 !important;
	font-size: 13px;
	border-radius: 5px;
	padding: 10px;
	overflow-x: hidden;
	overflow: auto;
}
`;

function is_legacy_front() {
    let compareVersion = '1.2.49';
    try {
        const frontendVersion = window['__COMFYUI_FRONTEND_VERSION__'];
        if (typeof frontendVersion !== 'string') {
            return false;
        }

        function parseVersion(versionString) {
            const parts = versionString.split('.').map(Number);
            return parts.length === 3 && parts.every(part => !isNaN(part)) ? parts : null;
        }

        const currentVersion = parseVersion(frontendVersion);
        const comparisonVersion = parseVersion(compareVersion);

        if (!currentVersion || !comparisonVersion) {
            return false;
        }

        for (let i = 0; i < 3; i++) {
            if (currentVersion[i] > comparisonVersion[i]) {
                return false;
            } else if (currentVersion[i] < comparisonVersion[i]) {
                return true;
            }
        }

        return false;
    } catch {
        return true;
    }
}

document.head.appendChild(docStyle);

var update_comfyui_button = null;
var switch_comfyui_button = null;
var update_all_button = null;
var restart_stop_button = null;
var inprogress_mode = false;
var update_policy_combo = null;
var update_policy_chosen = false;

let share_option = 'all';
const share_options = [
	['none', 'None'],
	['youml', 'YouML'],
	['matrix', 'Matrix Server'],
	['all', 'All'],
];

// The saved choice may be a share site that Manager no longer has
function to_share_option(value) {
	return share_options.some(option => option[0] === value) ? value : 'all';
}

const youml_gallery_url = "https://youml.com/?from=comfyui-share";

// The gallery opened last, unless Manager no longer has it
function last_visited_gallery() {
	const url = localStorage.getItem("wg_last_visited");
	return url === youml_gallery_url ? url : null;
}
var update_title = null;


// copied style from https://github.com/pythongosssss/ComfyUI-Custom-Scripts
const style = `
#workflowgallery-button {
	height: 50px;
	padding: 0px !important;
}
#cm-nodeinfo-button {
	
}
#cm-manual-button {

}

.cm-button {
	width: auto;
	position: relative;
	overflow: hidden;
	background-color: var(--comfy-menu-secondary-bg);
	border-color: var(--border-color);
	color: var(--input-text);
}

.cm-button:hover {
	filter: brightness(125%);
}

.cm-button-red {
	background-color: #500000 !important;
	border-color: #88181b !important;
	color: white !important;
}

.cm-button-red:hover {
	background-color: #88181b !important;
}

.cm-button-orange {
	font-weight: bold;
	background-color: orange !important;
	color: black !important;
}

.cm-experimental-button {
	width: 100%;
}

.cm-experimental {
	border: 1px solid #555;
	border-radius: 5px;
	padding: 10px;
	align-items: center;
	text-align: center;
	justify-content: center;
	box-sizing: border-box;
}

.cm-experimental-legend {
	margin-top: -20px;
	margin-left: 50%;
	width:auto;
	height:20px;
	font-size: 13px;
	font-weight: bold;
	background-color: #990000;
	color: #CCFFFF;
	border-radius: 5px;
	text-align: center;
	transform: translateX(-50%);
	display: block;
}

.cm-menu-combo {
	cursor: pointer;
	padding: 0.5em 0.5em;
	border: 1px solid var(--border-color);
	border-radius: 6px;
	background: var(--comfy-menu-secondary-bg);
}

.cm-menu-combo:hover {
	filter: brightness(125%);
}

.cm-small-button {
	width: 120px;
	height: 30px;
	position: relative;
	overflow: hidden;
	box-sizing: border-box;
	font-size: 17px !important;
}

#cm-install-customnodes-button {
	width: 200px;
	height: 30px;
	position: relative;
	overflow: hidden;
	box-sizing: border-box;
	font-size: 17px !important;
}

.cm-search-filter {
	width: 200px;
	height: 30px !important;
	position: relative;
	overflow: hidden;
	box-sizing: border-box;
}

.cb-node-label {
	width: 400px;
	height:28px;
	color: black;
	background-color: #777777;
	font-size: 18px;
	text-align: center;
	font-weight: bold;
}

#cm-close-button {
	width: calc(100% - 65px);
	bottom: 10px;
	position: absolute;
	overflow: hidden;
}

#cm-save-button {
	width: calc(100% - 65px);
	bottom:40px;
	position: absolute;
	overflow: hidden;
}
#cm-save-button:disabled {
	background-color: #444444;
}

.pysssss-workflow-arrow-2 {
	position: absolute;
	top: 0;
	bottom: 0;
	right: 0;
	font-size: 12px;
	display: flex;
	align-items: center;
	width: 24px;
	justify-content: center;
	background: rgba(255,255,255,0.1);
	content: "▼";
}
.pysssss-workflow-arrow-2:after {
	content: "▼";
 }
 .pysssss-workflow-arrow-2:hover {
	filter: brightness(1.6);
	background-color: var(--comfy-menu-bg);
 }
.pysssss-workflow-popup-2 ~ .litecontextmenu {
	transform: scale(1.3);
}
#workflowgallery-button-menu {
	z-index: 10000000000 !important;
}
#cm-manual-button-menu {
	z-index: 10000000000 !important;
}
.cm-share-none .cm-share-button {
	display: none;
}
`;

// the frontend mounts the new style buttons into its top bar after setup(), so they are hidden by a class of the page
function update_share_buttons() {
	document.body.classList.toggle("cm-share-none", share_option === 'none');
}

async function open_after_login(open) {
	if(isLoginOn()) {
		try {
			if(!await ensureLogin()) {
				return;
			}
			if(loaded_without_login) {
				await init_share_option();
				manager_version = await getVersion();
			}
		}
		catch(exception) {
			show_no_connection(exception);
			return;
		}
	}
	open();
}

function show_menu() {
	if(!manager_instance)
		setManagerInstance(new ManagerMenuDialog());
	manager_instance.show();
}

function open_share() {
	if (share_option === 'matrix') {
		showShareDialog();
		return;
	} else if (share_option === 'youml') {
		showYouMLShareDialog();
		return;
	}

	if(!ShareDialogChooser.instance) {
		ShareDialogChooser.instance = new ShareDialogChooser();
	}
	ShareDialogChooser.instance.show();
}

function init_share_option() {
	return api.fetchApi('/manager/share_option')
		.then(response => response.text())
		.then(data => {
			share_option = to_share_option(data);
			update_share_buttons();
		});
}

async function init_notice(notice) {
	api.fetchApi('/manager/notice')
		.then(response => response.text())
		.then(data => {
			notice.innerHTML = data;
		})
}

init_share_option();


async function set_inprogress_mode() {
	update_comfyui_button.disabled = true;
	update_comfyui_button.style.backgroundColor = "gray";

	update_all_button.disabled = true;
	update_all_button.style.backgroundColor = "gray";

	switch_comfyui_button.disabled = true;
	switch_comfyui_button.style.backgroundColor = "gray";

	restart_stop_button.innerText = 'Stop';
	inprogress_mode = true;
}


async function reset_action_buttons() {
	const isElectron = 'electronAPI' in window;

	if(isElectron) {
		update_all_button.innerText = "Update All Nodepacks";
	}
	else {
		update_all_button.innerText = "Update All";
	}

	update_comfyui_button.innerText = "Update ComfyUI";
	switch_comfyui_button.innerText = "Switch ComfyUI";
	restart_stop_button.innerText = 'Restart';
	inprogress_mode = false;

	update_comfyui_button.disabled = false;
	update_all_button.disabled = false;
	switch_comfyui_button.disabled = false;

	update_comfyui_button.style.backgroundColor = "";
	update_all_button.style.backgroundColor = "";
	switch_comfyui_button.style.backgroundColor = "";
}

async function updateComfyUI() {
	let prev_text = update_comfyui_button.innerText;
	update_comfyui_button.innerText = "Updating ComfyUI...";

	set_inprogress_mode();

	try {
		const response = await managerFetch('/manager/queue/update_comfyui', { method: 'POST', headers: { 'Content-Type': 'application/json' } }, "Update ComfyUI");

		showTerminal();

		update_title = "Update ComfyUI";
		await managerFetch('/manager/queue/start', { method: 'POST', headers: { 'Content-Type': 'application/json' } }, update_title);
	}
	catch(exception) {
		reset_action_buttons();
		show_no_connection(exception);
	}
}

function showVersionSelectorDialog(versions, current, onSelect) {
		const dialog = new ComfyDialog();
		dialog.element.style.zIndex = 1100;
		dialog.element.style.width = "300px";
		dialog.element.style.padding = "0";
		dialog.element.style.backgroundColor = "#2a2a2a";
		dialog.element.style.border = "1px solid #3a3a3a";
		dialog.element.style.borderRadius = "8px";
		dialog.element.style.boxSizing = "border-box";
		dialog.element.style.overflow = "hidden";

		const contentStyle = {
			width: "300px",
			display: "flex",
			flexDirection: "column",
			alignItems: "center",
			padding: "20px",
			boxSizing: "border-box",
			gap: "15px"
		};

		let selectedVersion = versions[0];

		const versionList = $el("select", {
			multiple: true,
			size: Math.min(10, versions.length),
			style: {
				width: "260px",
				height: "auto",
				backgroundColor: "#383838",
				color: "#ffffff",
				border: "1px solid #4a4a4a",
				borderRadius: "4px",
				padding: "5px",
				boxSizing: "border-box"
			}
		},
		versions.map((v, index) => $el("option", {
			value: v,
			textContent: v,
			selected: v === current
		}))
		);

		versionList.addEventListener('change', (e) => {
			selectedVersion = e.target.value;
			Array.from(e.target.options).forEach(opt => {
				opt.selected = opt.value === selectedVersion;
			});
		});

		const content = $el("div", {
			style: contentStyle
		}, [
			$el("h3", {
				textContent: "Select Version",
				style: {
					color: "#ffffff",
					backgroundColor: "#1a1a1a",
					padding: "10px 15px",
					margin: "0 0 10px 0",
					width: "260px",
					textAlign: "center",
					borderRadius: "4px",
					boxSizing: "border-box",
					whiteSpace: "nowrap",
					overflow: "hidden",
					textOverflow: "ellipsis"
				}
			}),
			versionList,
			$el("div", {
				style: {
					display: "flex",
					justifyContent: "space-between",
					width: "260px",
					gap: "10px"
				}
			}, [
				$el("button", {
					textContent: "Cancel",
					onclick: () => dialog.close(),
					style: {
						flex: "1",
						padding: "8px",
						backgroundColor: "#4a4a4a",
						color: "#ffffff",
						border: "none",
						borderRadius: "4px",
						cursor: "pointer",
						whiteSpace: "nowrap",
						overflow: "hidden",
						textOverflow: "ellipsis"
					}
				}),
				$el("button", {
					textContent: "Select",
					onclick: () => {
						if (selectedVersion) {
							onSelect(selectedVersion);
							dialog.close();
						} else {
							customAlert("Please select a version.");
						}
					},
					style: {
						flex: "1",
						padding: "8px",
						backgroundColor: "#4CAF50",
						color: "#ffffff",
						border: "none",
						borderRadius: "4px",
						cursor: "pointer",
						whiteSpace: "nowrap",
						overflow: "hidden",
						textOverflow: "ellipsis"
					}
				}),
			])
		]);

		dialog.show(content);
}

async function switchComfyUI() {
	switch_comfyui_button.disabled = true;
	switch_comfyui_button.style.backgroundColor = "gray";
	
	let res;
	try {
		res = await managerFetch(`/comfyui_manager/comfyui_versions`, { cache: "no-store" }, "Switch ComfyUI");
	}
	catch(exception) {
		show_no_connection(exception);
		return;
	}
	finally {
		switch_comfyui_button.disabled = false;
		switch_comfyui_button.style.backgroundColor = "";
	}

	if(res.status == 200) {
		let obj = await res.json();

		let versions = [];
		let default_version;

		for(let v of obj.versions) {
			default_version = v;
			versions.push(v);
		}

		showVersionSelectorDialog(versions, obj.current, async (selected_version) => {
			let response;
			try {
				response = await managerFetch('/comfyui_manager/comfyui_switch_version', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ver: selected_version }), cache: "no-store" }, "Switch ComfyUI");
			}
			catch(exception) {
				show_no_connection(exception);
				return;
			}
			if (response.status == 200) {
				const update_policy = selected_version == 'nightly' ? 'nightly-comfyui' : 'stable-comfyui';
				update_policy_chosen = true;
				update_policy_combo.saved = update_policy_combo.value = update_policy;
				managerFetch('/manager/policy/update', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ value: update_policy }) }, "Switch ComfyUI");

				infoToast(`ComfyUI version is switched to ${selected_version}`);
			}
			else if (response.status == 403) {
				await handle403Response(response);
			}
			else {
				customAlert('Failed to switch ComfyUI version.');
			}
		});
	}
	else {
		customAlert('Failed to fetch ComfyUI versions.');
	}
}

async function onQueueStatus(event) {
	// The buttons exist once the Manager menu has been created; the queue can run before that.
	if(update_all_button == null) {
		return;
	}

	const isElectron = 'electronAPI' in window;

	if(event.detail.status == 'in_progress') {
		set_inprogress_mode();
		update_all_button.innerText = `in progress.. (${event.detail.done_count}/${event.detail.total_count})`;
	}
	else if(event.detail.status == 'done') {
		reset_action_buttons();

		if(!update_title)  {
			return;
		}

		const title = update_title;
		update_title = null;

		let success_list = [];
		let failed_list = [];
		let comfyui_state = null;

		for(let k in event.detail.nodepack_result){
			let v = event.detail.nodepack_result[k];

			if(k == 'comfyui') {
				comfyui_state = v;
				continue;
			}

			if(v.msg == 'success') {
				success_list.push(k);
			}
			else if(v.msg != 'skip')
				failed_list.push(k);
		}

		const pack = (k) => {
			const { url, title, msg } = event.detail.nodepack_result[k];
			const name = String(title ?? '') || k;
			const reason = msg == 'success' ? undefined : msg;
			return { url, name, reason };
		};

		let summary = null;
		let comfyui_updated = false;
		const failed = failed_list.map(pack);
		if(comfyui_state == 'success-nightly') {
			summary = "ComfyUI was updated to the latest nightly version.";
			comfyui_updated = true;
			infoToast("ComfyUI has been updated to the latest nightly version.");
		}
		else if(comfyui_state?.startsWith('success-stable')) {
			const ver = comfyui_state.split("-").pop();
			summary = `ComfyUI was updated to ${ver}.`;
			comfyui_updated = true;
			infoToast(`ComfyUI has been updated to ${ver}`);
		}
		else if(comfyui_state == 'skip') {
			summary = "ComfyUI is already up to date.";
		}
		else if(comfyui_state != null) {
			failed.unshift({ name: "ComfyUI", reason: comfyui_state });
		}

		const updated = success_list.map(pack);
		const done = updated.length + (comfyui_updated ? 1 : 0);
		const need_restart = done > 0;
		if(!need_restart && failed.length == 0) {
			summary = "You are already up to date.";
		}

		showUpdateResult({ title, kind: done + failed.length == 0 ? "info" : outcomeKind(failed.length, done + failed.length), summary, updated, failed, need_restart });
	}
}

function showUpdateResult({ title, kind, summary, updated, failed, need_restart }) {
	const lists = [];
	if(failed.length > 0) {
		lists.push({ heading: "Not updated", items: failed });
	}
	if(updated.length > 0) {
		lists.push({ heading: "Updated", items: updated });
	}
	show_message({ kind, title, text: summary, lists, restart: need_restart && "Restart ComfyUI to apply the updates." });
}

api.addEventListener("cm-queue-status", onQueueStatus);


async function updateAll(update_comfyui) {
	update_all_button.innerText = "Updating...";

	set_inprogress_mode();

	var mode = manager_instance.datasrc_combo.value;

	showTerminal();

	try {
		if(update_comfyui) {
			update_all_button.innerText = "Updating ComfyUI...";
			await managerFetch('/manager/queue/update_comfyui', { method: 'POST', headers: { 'Content-Type': 'application/json' } }, "Update All");
		}

		const response = await managerFetch('/manager/queue/update_all', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ mode: mode }) }, "Update All");

		if (response.status == 403) {
			await handle403Response(response);
			reset_action_buttons();
		}
		else if (response.status == 401) {
			customAlert('Another task is already in progress. Please stop the ongoing task first.');
			reset_action_buttons();
		}
		else if(response.status == 200) {
			update_title = "Update All";
			await managerFetch('/manager/queue/start', { method: 'POST', headers: { 'Content-Type': 'application/json' } }, update_title);
		}
	}
	catch(exception) {
		reset_action_buttons();
		show_no_connection(exception);
	}
}

function newDOMTokenList(initialTokens) {
	const tmp = document.createElement(`div`);

	const classList = tmp.classList;
	if (initialTokens) {
		initialTokens.forEach(token => {
		classList.add(token);
		});
	}

	return classList;
	}

/**
 * Check whether the node is a potential output node (img, gif or video output)
 */
const isOutputNode = (node) => {
	return SUPPORTED_OUTPUT_NODE_TYPES.includes(node.type);
}

function restartOrStop() {
	if(!inprogress_mode){
		rebootAPI();
	}
	else {
		stopQueue();
	}
}

async function save_setting(combo, request, undo = () => {}) {
	const { value } = combo;
	try {
		const response = await request;
		combo.saved = value;
		return response;
	}
	catch(exception) {
		if(!(exception instanceof NotLoggedIn)) {
			throw exception;
		}
		combo.value = combo.saved;
		undo(combo.saved);
		show_no_connection(exception);
	}
}

// -----------
class ManagerMenuDialog extends ComfyDialog {
	createControlsMid() {
		let self = this;
		const isElectron = 'electronAPI' in window;
		
		update_comfyui_button =
			$el("button.cm-ui-button.cm-button", {
				type: "button",
				textContent: "Update ComfyUI",
				style: {
					display: isElectron ? 'none' : 'block'
				},
				onclick:
					() => updateComfyUI()
			});

		switch_comfyui_button =
			$el("button.cm-ui-button.cm-button", {
				type: "button",
				textContent: "Switch ComfyUI",
				style: {
					display: isElectron ? 'none' : 'block'
				},
				onclick:
					() => switchComfyUI()
			});

		restart_stop_button =
			$el("button.cm-ui-button.cm-button-red", {
				type: "button",
				textContent: "Restart",
				onclick: () => restartOrStop()
			});

		if(isElectron) {
			update_all_button =
				$el("button.cm-ui-button.cm-button", {
					type: "button",
					textContent: "Update All Nodepacks",
					onclick:
						() => updateAll(false)
				});
		}
		else {
			update_all_button =
				$el("button.cm-ui-button.cm-button", {
					type: "button",
					textContent: "Update All",
					onclick:
						() => updateAll(true)
				});
		}

		const res =
			[
				$el("button.cm-ui-button.cm-button", {
					type: "button",
					textContent: "Custom Nodes Manager",
					onclick:
						() => {
							if(!CustomNodesManager.instance) {
								CustomNodesManager.instance = new CustomNodesManager(app, self);
							}
							CustomNodesManager.instance.show(CustomNodesManager.ShowMode.NORMAL);
						}
				}),

				$el("button.cm-ui-button.cm-button", {
					type: "button",
					textContent: "Install Missing Custom Nodes",
					onclick:
						() => {
							if(!CustomNodesManager.instance) {
								CustomNodesManager.instance = new CustomNodesManager(app, self);
							}
							CustomNodesManager.instance.show(CustomNodesManager.ShowMode.MISSING);
						}
				}),

				$el("button.cm-ui-button.cm-button", {
					type: "button",
					textContent: "Custom Nodes In Workflow",
					onclick:
						() => {
							if(!CustomNodesManager.instance) {
								CustomNodesManager.instance = new CustomNodesManager(app, self);
							}
							CustomNodesManager.instance.show(CustomNodesManager.ShowMode.IN_WORKFLOW);
						}
				}),
				$el("button.cm-ui-button.cm-button", {
					type: "button",
					textContent: "Node Usage Analyzer",
					onclick:
						() => {
							if(!NodeUsageAnalyzer.instance) {
								NodeUsageAnalyzer.instance = new NodeUsageAnalyzer(app, self);
							}
							NodeUsageAnalyzer.instance.show(NodeUsageAnalyzer.SortMode.BY_PACKAGE);
						}
				}),
				
				$el("div", {}, []),
				$el("button.cm-ui-button.cm-button", {
					type: "button",
					textContent: "Model Manager",
					onclick:
						() => {
							if(!ModelManager.instance) {
								ModelManager.instance = new ModelManager(app, self);
							}
							ModelManager.instance.show();
						}
				}),

				$el("button.cm-ui-button.cm-button", {
					type: "button",
					textContent: "Install via Git URL",
					onclick: async () => {
						var url = await customPrompt("Please enter the URL of the Git repository to install", "");

						if (url !== null) {
							install_via_git_url(url);
						}
					}
				}),

				$el("div", {}, []),
				update_all_button,
				update_comfyui_button,
				switch_comfyui_button,
				// fetch_updates_button,

				$el("div", {}, []),
				restart_stop_button,
			];

		return res;
	}

	createControlsLeft() {
		const isElectron = 'electronAPI' in window;

		let self = this;

		// db mode

		this.datasrc_combo = document.createElement("select");
		this.datasrc_combo.setAttribute("title", "Configure where to retrieve node/model information. If set to 'local,' the channel is ignored, and if set to 'channel (remote),' it fetches the latest information each time the list is opened.");
		this.datasrc_combo.className = "cm-menu-combo cm-ui-input ";
		this.datasrc_combo.appendChild($el('option', { value: 'cache', text: 'Channel (1day cache)' }, []));
		this.datasrc_combo.appendChild($el('option', { value: 'local', text: 'Local' }, []));
		this.datasrc_combo.appendChild($el('option', { value: 'remote', text: 'Channel (remote)' }, []));

		// a choice made before the stored value arrives is not to be replaced by it
		let db_mode_chosen = false;
		api.fetchApi('/manager/db_mode')
			.then(response => response.text())
			.then(data => {
				this.datasrc_combo.saved ??= data;
				if(!db_mode_chosen) this.datasrc_combo.value = data;
			});

		this.datasrc_combo.addEventListener('change', function (event) {
			db_mode_chosen = true;
			save_setting(this, managerFetch('/manager/db_mode', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ value: event.target.value }) }, "DB"));
		});

		const dbRetrievalSetttingItem = createSettingsCombo("DB", this.datasrc_combo);

		// preview method
		let preview_combo = document.createElement("select");
		preview_combo.setAttribute("title", "Configure how latent variables will be decoded during preview in the sampling process.");
		preview_combo.className = "cm-menu-combo cm-ui-input";

		// Loading state to prevent flash of enabled state
		preview_combo.appendChild($el('option', { value: '', text: 'Loading...', disabled: true }, []));
		preview_combo.appendChild($el('option', { value: 'auto', text: 'Auto' }, []));
		preview_combo.appendChild($el('option', { value: 'taesd', text: 'TAESD (slow)' }, []));
		preview_combo.appendChild($el('option', { value: 'latent2rgb', text: 'Latent2RGB (fast)' }, []));
		preview_combo.appendChild($el('option', { value: 'none', text: 'None (very fast)' }, []));

		// Start disabled to prevent flash
		preview_combo.disabled = true;
		preview_combo.value = '';

		// Fetch current state
		api.fetchApi('/manager/preview_method')
			.then(response => response.text())
			.then(data => {
				// Remove loading option
				preview_combo.querySelector('option[value=""]')?.remove();

				if (data === "DISABLED") {
					// ComfyUI per-queue preview feature is active
					preview_combo.disabled = true;
					preview_combo.value = 'auto';

					// Accessibility attributes
					preview_combo.setAttribute("aria-disabled", "true");
					preview_combo.setAttribute("aria-label",
						"Preview method setting (disabled - managed by ComfyUI). " +
						"Use Settings > Execution > Live preview method instead."
					);

					// Tooltip for mouse users
					preview_combo.setAttribute("title",
						"This feature is now provided natively by ComfyUI. " +
						"Please use 'Settings > Execution > Live preview method' instead."
					);

					// Visual feedback
					preview_combo.style.opacity = '0.6';
					preview_combo.style.cursor = 'not-allowed';
				} else {
					// Manager feature is active
					preview_combo.disabled = false;
					preview_combo.saved = preview_combo.value = data;

					// Accessibility for enabled state
					preview_combo.setAttribute("aria-label",
						"Preview method setting. Select how latent variables are decoded during preview."
					);
				}
			})
			.catch(error => {
				console.error('[ComfyUI-Manager] Failed to fetch preview method status:', error);
				// Error recovery: fallback to enabled
				preview_combo.querySelector('option[value=""]')?.remove();
				preview_combo.disabled = false;
				preview_combo.saved = preview_combo.value = 'auto';
			});

		preview_combo.addEventListener('change', function (event) {
			// Ignore if disabled
			if (preview_combo.disabled) {
				event.preventDefault();
				return;
			}

			// Normal operation
			save_setting(preview_combo, managerFetch('/manager/preview_method', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ value: event.target.value }) }, "Preview method"))
				.then(response => {
					if (response?.status === 403) {
						// Feature transitioned to native
						alert(
							'This feature is now provided natively by ComfyUI.\n' +
							'Please use \'Settings > Execution > Live preview method\' instead.'
						);
						preview_combo.disabled = true;
						preview_combo.style.opacity = '0.6';
						preview_combo.style.cursor = 'not-allowed';

						// Update aria attributes
						preview_combo.setAttribute("aria-disabled", "true");
						preview_combo.setAttribute("aria-label",
							"Preview method setting (disabled - managed by ComfyUI). " +
							"Use Settings > Execution > Live preview method instead."
						);
					}
				})
				.catch(error => {
					console.error('[ComfyUI-Manager] Preview method update failed:', error);
				});
		});

		const previewSetttingItem = createSettingsCombo("Preview method", preview_combo);

		// channel
		let channel_combo = document.createElement("select");
		channel_combo.setAttribute("title", "Configure the channel for retrieving data from the nodepack list (including missing nodes) or the model list.");
		channel_combo.className = "cm-menu-combo cm-ui-input";
		api.fetchApi('/manager/channel_url_list')
			.then(response => response.json())
			.then(async data => {
				try {
					let urls = data.list;
					for (let i in urls) {
						if (urls[i] != '') {
							let name_url = urls[i].split('::');
							channel_combo.appendChild($el('option', { value: name_url[0], text: `${name_url[0]}` }, []));
						}
					}

					channel_combo.addEventListener('change', function (event) {
						save_setting(channel_combo, managerFetch('/manager/channel_url_list', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ value: event.target.value }) }, "Channel"));
					});

					channel_combo.saved = channel_combo.value = data.selected;
				}
				catch (exception) {

				}
			});

		const channelSetttingItem = createSettingsCombo("Channel", channel_combo);


		// share
		let share_combo = document.createElement("select");
		share_combo.setAttribute("title", "Hide the share button in the main menu or set the default action upon clicking it. Additionally, configure the default share site when sharing via the context menu's share button.");
		share_combo.className = "cm-menu-combo cm-ui-input";
		for (const option of share_options) {
			share_combo.appendChild($el('option', { value: option[0], text: `${option[1]}` }, []));
		}

		let share_option_chosen = false;
		api.fetchApi('/manager/share_option')
			.then(response => response.text())
			.then(data => {
				share_combo.saved ??= to_share_option(data);
				if(!share_option_chosen) {
					share_option = to_share_option(data);
					share_combo.value = share_option;
				}
			});

		share_combo.addEventListener('change', function (event) {
			share_option_chosen = true;
			const value = event.target.value;
			share_option = value;
			save_setting(share_combo, managerFetch('/manager/share_option', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ value }) }, "Share"), (saved) => {
				share_option = saved;
				update_share_buttons();
			});
			update_share_buttons();
		});

		const shareSetttingItem = createSettingsCombo("Share", share_combo);

		let component_policy_combo = document.createElement("select");
		component_policy_combo.setAttribute("title", "When loading the workflow, configure which version of the component to use.");
		component_policy_combo.className = "cm-menu-combo cm-ui-input";
		component_policy_combo.appendChild($el('option', { value: 'workflow', text: 'Use workflow version' }, []));
		component_policy_combo.appendChild($el('option', { value: 'higher', text: 'Use higher version' }, []));
		component_policy_combo.appendChild($el('option', { value: 'mine', text: 'Use my version' }, []));
		let component_policy_chosen = false;
		api.fetchApi('/manager/policy/component')
			.then(response => response.text())
			.then(data => {
				component_policy_combo.saved ??= data;
				if(!component_policy_chosen) {
					component_policy_combo.value = data;
					set_component_policy(data);
				}
			});

		component_policy_combo.addEventListener('change', function (event) {
			component_policy_chosen = true;
			save_setting(component_policy_combo, managerFetch('/manager/policy/component', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ value: event.target.value }) }, "Component"), set_component_policy);
			set_component_policy(event.target.value);
		});

		const componentSetttingItem = createSettingsCombo("Component", component_policy_combo);

		update_policy_combo = document.createElement("select");
		
		update_policy_combo.setAttribute("title", "Sets the policy to be applied when performing an update.");
		update_policy_combo.className = "cm-menu-combo cm-ui-input";
		update_policy_combo.appendChild($el('option', { value: 'stable-comfyui', text: 'ComfyUI Stable Version' }, []));
		update_policy_combo.appendChild($el('option', { value: 'nightly-comfyui', text: 'ComfyUI Nightly Version' }, []));
		api.fetchApi('/manager/policy/update')
			.then(response => response.text())
			.then(data => {
				update_policy_combo.saved ??= data;
				if(!update_policy_chosen)
					update_policy_combo.value = data;
			});

		update_policy_combo.addEventListener('change', function (event) {
			update_policy_chosen = true;
			save_setting(update_policy_combo, managerFetch('/manager/policy/update', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ value: event.target.value }) }, "Update"));
		});

		const updateSetttingItem = createSettingsCombo("Update", update_policy_combo);
		
		if(isElectron)
			updateSetttingItem.style.display = 'none';

		let dependency_policy_combo = document.createElement("select");
		dependency_policy_combo.setAttribute("title", "Before an install, check whether it changes Python packages that are already installed.");
		dependency_policy_combo.className = "cm-menu-combo cm-ui-input";
		dependency_policy_combo.appendChild($el('option', { value: 'none', text: 'Do not check' }, []));
		dependency_policy_combo.appendChild($el('option', { value: 'ask', text: 'Ask before changes' }, []));
		let dependency_policy_chosen = false;
		let dependency_policy_before = dependency_policy_combo.value;
		api.fetchApi('/manager/policy/dependency')
			.then(response => response.text())
			.then(data => {
				if(!dependency_policy_chosen)
					dependency_policy_before = dependency_policy_combo.value = data;
			});

		dependency_policy_combo.addEventListener('change', async function (event) {
			dependency_policy_chosen = true;
			const value = event.target.value;
			try {
				const res = await managerFetch('/manager/policy/dependency', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ value }) }, "Dependency");
				if(res.ok) {
					dependency_policy_before = value;
					return;
				}
				show_message({ kind: "error", title: "Setting not saved", text: (await failureOf(res)).reason });
				// the server can run with a value that it could not write to its file
				const saved = await api.fetchApi('/manager/policy/dependency');
				if(saved.ok) {
					dependency_policy_before = await saved.text();
				}
			}
			catch(exception) {
				show_no_connection(exception);
			}
			dependency_policy_combo.value = dependency_policy_before;
		});

		const dependencySetttingItem = createSettingsCombo("Dependency", dependency_policy_combo);

		return [
			dbRetrievalSetttingItem,
			channelSetttingItem,
			previewSetttingItem,
			shareSetttingItem,
			componentSetttingItem,
			updateSetttingItem,
			dependencySetttingItem,
			//[TODO] replace mt-2 with wrapper div with flex column gap
			$el("filedset.cm-experimental.mt-auto", {}, [
					$el("legend.cm-experimental-legend", {}, ["EXPERIMENTAL"]),
					$el("button.cm-ui-button.cm-button.cm-experimental-button", {
						type: "button",
						textContent: "Snapshot Manager",
						onclick:
							() => {
								if(!SnapshotManager.instance)
								SnapshotManager.instance = new SnapshotManager(app, self);
								SnapshotManager.instance.show();
							}
					}),
					$el("button.cm-ui-button.cm-button.cm-experimental-button.mt-2", {
						type: "button",
						textContent: "Install PIP packages",
						onclick:
							async () => {
								var url = await customPrompt("Please enumerate the pip packages to be installed.\n\nExample: insightface opencv-python-headless>=4.1.1\n", "");

								if (url !== null) {
									install_pip(url);
								}
							}
					})
				]),
		];
	}

	createControlsRight() {
		const elts = [
				$el("button.cm-ui-button.cm-button", {
					id: 'cm-manual-button',
					type: "button",
					textContent: "Community Manual",
					onclick: () => { window.open("https://blenderneko.github.io/ComfyUI-docs/", "comfyui-community-manual"); }
				}, [
					$el("div.pysssss-workflow-arrow-2", {
						id: `cm-manual-button-arrow`,
						onclick: (e) => {
							e.preventDefault();
							e.stopPropagation();

							LiteGraph.closeAllContextMenus();
							const menu = new LiteGraph.ContextMenu(
								[
									{
										title: "ComfyUI Docs",
										callback: () => { window.open("https://docs.comfy.org/", "comfyui-official-manual"); },
									},
									{
										title: "Comfy Custom Node How To",
										callback: () => { window.open("https://github.com/chrisgoringe/Comfy-Custom-Node-How-To/wiki/aaa_index", "comfyui-community-manual1"); },
									},
									{
										title: "ComfyUI Guide To Making Custom Nodes",
										callback: () => { window.open("https://github.com/Suzie1/ComfyUI_Guide_To_Making_Custom_Nodes/wiki", "comfyui-community-manual2"); },
									},
									{
										title: "ComfyUI Examples",
										callback: () => { window.open("https://comfyanonymous.github.io/ComfyUI_examples", "comfyui-community-manual3"); },
									},
									{
										title: "Close",
										callback: () => {
											LiteGraph.closeAllContextMenus();
										},
									}
								],
								{
									event: e,
									scale: 1.3,
								},
								window
							);
							// set the id so that we can override the context menu's z-index to be above the comfyui manager menu
							menu.root.id = "cm-manual-button-menu";
							menu.root.classList.add("pysssss-workflow-popup-2");
						},
					})
				]),

				$el("button.cm-ui-button.cm-button", {
					id: 'workflowgallery-button',
					type: "button",
					style: {
						// ...(localStorage.getItem("wg_last_visited") ? {height: '50px'} : {})
					},
					onclick: (e) => {
						const last_visited_site = last_visited_gallery();
						if (!!last_visited_site) {
							window.open(last_visited_site, last_visited_site);
						} else {
							this.handleWorkflowGalleryButtonClick(e)
						}
					},
				}, [
					$el("p", {
						textContent: 'Workflow Gallery',
						style: {
							'text-align': 'center',
							'color': 'var(--input-text)',
							'font-size': '18px',
							'margin': 0,
							'padding': 0,
						}
					}, [
						$el("p", {
							id: 'workflowgallery-button-last-visited-label',
							textContent: `(${last_visited_gallery()?.split('/')[2] ?? 'none selected'})`,
							style: {
								'text-align': 'center',
								'color': 'var(--input-text)',
								'font-size': '12px',
								'margin': 0,
								'padding': 0,
							}
						})
					]),
					$el("div.pysssss-workflow-arrow-2", {
						id: `workflowgallery-button-arrow`,
						onclick: this.handleWorkflowGalleryButtonClick
					})
				]),

				$el("button.cm-ui-button.cm-button", {
					id: 'cm-nodeinfo-button',
					type: "button",
					textContent: "Nodes Info",
					onclick: () => { window.open("https://ltdrdata.github.io/", "comfyui-node-info"); }
				}),
		];

		var textarea = document.createElement("div");
		textarea.className = "cm-notice-board";
		elts.push(textarea);

		init_notice(textarea);

		return elts;
	}

	constructor() {
		super();

		const content =	$el("div.cm-menu-container",
			[
				$el("div.cm-menu-column.gap-2", [...this.createControlsLeft()]),
				$el("div.cm-menu-column.gap-2", [...this.createControlsMid()]),
				$el("div.cm-menu-column.gap-2", [...this.createControlsRight()])
			]
		);

		const frame = buildGuiFrame(
			'cm-manager-dialog', // dialog id
			`ComfyUI Manager ${manager_version}`, // dialog title
			"i.mdi.mdi-puzzle", // dialog icon class to show before title
			content, // dialog content element
			this
		);	// send this so we can attach close functions

		if(canLogOut()) {
			frame.querySelector(".cm-ui-close").before($el("button.cm-ui-button.cm-button.cm-logout", {
				type: "button",
				onclick: () => {
					this.close();
					logOut();
				}
			}, [$el("i.mdi.mdi-logout", { ariaHidden: "true" }), $el("span", { textContent: "Log out" })]));
		}

		this.element = frame;
	}

	get isVisible() {
		return this.element?.style?.display !== "none";
	}

	show() {
		this.element.style.display = "flex";
	}

	handleWorkflowGalleryButtonClick(e) {
		e.preventDefault();
		e.stopPropagation();
		LiteGraph.closeAllContextMenus();

		// Modify the style of the button so that the UI can indicate the last
		// visited site right away.
		const modifyButtonStyle = (url) => {
			const workflowGalleryButton = document.getElementById('workflowgallery-button');
			workflowGalleryButton.style.height = '50px';
			const lastVisitedLabel = document.getElementById('workflowgallery-button-last-visited-label');
			lastVisitedLabel.textContent = `(${url.split('/')[2]})`;
		}

		const menu = new LiteGraph.ContextMenu(
			[
				{
					title: "Share your art",
					callback: open_share,
				},
				{
					title: "Open 'youml.com'",
					callback: () => {
						localStorage.setItem("wg_last_visited", youml_gallery_url);
						window.open(youml_gallery_url, youml_gallery_url);
						modifyButtonStyle(youml_gallery_url);
					},
				},
				{
					title: "Close",
					callback: () => {
						LiteGraph.closeAllContextMenus();
					},
				}
			],
			{
				event: e,
				scale: 1.3,
			},
			window
		);
		// set the id so that we can override the context menu's z-index to be above the comfyui manager menu
		menu.root.id = "workflowgallery-button-menu";
		menu.root.classList.add("pysssss-workflow-popup-2");
	}
}

async function getVersion() {
	let version = await api.fetchApi(`/manager/version`);
	loaded_without_login = await isRefusedByLogin(version);
	return loaded_without_login ? "" : await version.text();
}

app.registerExtension({
	name: "Comfy.ManagerMenu",

	aboutPageBadges: [
		{
			label: `ComfyUI-Manager ${manager_version}`.trimEnd(),
			url: 'https://github.com/ltdrdata/ComfyUI-Manager',
			icon: 'pi pi-th-large'
		}
	],

	commands: [
	{
		id: "Comfy.Manager.Menu.ToggleVisibility",
		label: "Toggle Manager Menu Visibility",
		icon: "mdi mdi-puzzle",
		function: () => {
			if (manager_instance?.isVisible) {
				manager_instance.close();
			} else {
				open_after_login(show_menu);
			}
		},
	},
	{
		id: "Comfy.Manager.CustomNodesManager.ToggleVisibility",
		label: "Toggle Custom Nodes Manager Visibility",
		icon: "pi pi-server",
		function: () => {
			if (CustomNodesManager.instance?.isVisible) {
				CustomNodesManager.instance.close();
				return;
			}

			open_after_login(() => {
				if (!manager_instance) {
					setManagerInstance(new ManagerMenuDialog());
				}
				if (!CustomNodesManager.instance) {
					CustomNodesManager.instance = new CustomNodesManager(app, self);
				}
				CustomNodesManager.instance.show(CustomNodesManager.ShowMode.NORMAL);
			});
		},
	}
	],

	onAuthUserResolved(user) {
		followComfyUser(user);
	},

	onAuthUserLogout() {
		followComfyUser();
	},

	init() {
		$el("style", {
			textContent: style,
			parent: document.head,
		});
	},
	async setup() {
		const graphProto = Object.getPrototypeOf(app.graph);
		const orig_clear = graphProto.clear;
		graphProto.clear = function () {
			orig_clear.apply(this, arguments);
			if (this === app.graph) load_components();
		};

		load_components();

		// Fetch and show startup alerts (critical errors like outdated ComfyUI)
		// Poll until extensionManager.toast is ready (set in Vue onMounted)
		const showStartupAlerts = async () => {
			let toastWaitCount = 0;
			const waitForToast = () => {
				if (window['app']?.extensionManager?.toast) {
					fetch('/manager/startup_alerts')
						.then(response => response.ok ? response.json() : [])
						.then(alerts => {
							for (const alert of alerts) {
								customAlert(alert.message);
							}
						})
						.catch(e => console.warn('[ComfyUI-Manager] Failed to fetch startup alerts:', e));
				} else if (toastWaitCount < 300) {  // Max 30 seconds (300 * 100ms)
					toastWaitCount++;
					setTimeout(waitForToast, 100);
				} else {
					console.warn('[ComfyUI-Manager] Timeout waiting for toast. Startup alerts skipped.');
				}
			};
			waitForToast();
		};
		showStartupAlerts();

		if(loaded_without_login) {
			api.addEventListener("cm-logged-in", () => {
				load_component_policy();
				load_components();
				showStartupAlerts();
			}, { once: true });
		}

		const menu = document.querySelector(".comfy-menu");
		const separator = document.createElement("hr");

		separator.style.margin = "20px 0";
		separator.style.width = "100%";
		menu.append(separator);

		try {
			// new style Manager buttons
			// unload models button into new style Manager button
			let cmGroup = new (await import("../../scripts/ui/components/buttonGroup.js")).ComfyButtonGroup(
				new(await import("../../scripts/ui/components/button.js")).ComfyButton({
					icon: "puzzle",
					action: () => open_after_login(show_menu),
					tooltip: "ComfyUI Manager",
					content: "Manager",
					classList: "comfyui-button comfyui-menu-mobile-collapse primary"
				}).element,
				new(await import("../../scripts/ui/components/button.js")).ComfyButton({
					icon: "star",
					action: () => open_after_login(() => {
						if(!manager_instance)
							setManagerInstance(new ManagerMenuDialog());

                        if(!CustomNodesManager.instance) {
                            CustomNodesManager.instance = new CustomNodesManager(app, self);
                        }
                        CustomNodesManager.instance.show(CustomNodesManager.ShowMode.FAVORITES);
					}),
					tooltip: "Show favorite nodepack list"
				}).element,
				new(await import("../../scripts/ui/components/button.js")).ComfyButton({
					icon: "vacuum-outline",
					action: () => {
						free_models();
					},
					tooltip: "Unload Models"
				}).element,
				new(await import("../../scripts/ui/components/button.js")).ComfyButton({
					icon: "vacuum",
					action: () => {
						free_models(true);
					},
					tooltip: "Free model and node cache"
				}).element,
				new(await import("../../scripts/ui/components/button.js")).ComfyButton({
					icon: "share",
					action: () => open_after_login(open_share),
					tooltip: "Share",
					classList: "comfyui-button cm-share-button"
				}).element
			);

			app.menu?.settingsGroup.element.before(cmGroup.element);
		}
		catch(exception) {
			console.log('ComfyUI is outdated. New style menu based features are disabled.');
		}

		// old style Manager button
		const managerButton = document.createElement("button");
		managerButton.textContent = "Manager";
		managerButton.onclick = () => open_after_login(show_menu);
		menu.append(managerButton);

		const shareButton = document.createElement("button");
		shareButton.id = "shareButton";
		shareButton.textContent = "Share";
		shareButton.onclick = () => open_after_login(open_share);
		// make the background color a gradient of blue to green
		shareButton.style.background = "linear-gradient(90deg, #00C9FF 0%, #92FE9D 100%)";
		shareButton.style.color = "black";
		shareButton.className = "cm-share-button";

		menu.append(shareButton);
	},

	async beforeRegisterNodeDef(nodeType, nodeData, app) {
		this._addExtraNodeContextMenu(nodeType, app);
	},

	_addExtraNodeContextMenu(node, app) {
		const origGetExtraMenuOptions = node.prototype.getExtraMenuOptions;
		node.prototype.cm_menu_added = true;
		node.prototype.getExtraMenuOptions = function (_, options) {
			origGetExtraMenuOptions?.apply?.(this, arguments);

			if (node.category.startsWith('group nodes>')) {
				options.push({
					content: "Save As Component",
					callback: (obj) => {
						if (!ComponentBuilderDialog.instance) {
							ComponentBuilderDialog.instance = new ComponentBuilderDialog();
						}
						ComponentBuilderDialog.instance.target_node = node;
						ComponentBuilderDialog.instance.show();
					}
				}, null);
			}

			if (isOutputNode(node)) {
				const { potential_outputs } = getPotentialOutputsAndOutputNodes([this]);
				const hasOutput = potential_outputs.length > 0;

				// Check if the previous menu option is `null`. If it's not,
				// then we need to add a `null` as a separator.
				if (options[options.length - 1] !== null) {
					options.push(null);
				}

				options.push({
					content: "🏞️ Share Output",
					disabled: !hasOutput,
					callback: (obj) => {
						if (!ShareDialog.instance) {
							ShareDialog.instance = new ShareDialog();
						}
						const shareButton = document.getElementById("shareButton");
						if (shareButton) {
							const currentNode = this;
							ShareDialog.instance.selectedNodeId = currentNode.id;
							shareButton.click();
						}
					}
				}, null);
			}
		}
	},
});
