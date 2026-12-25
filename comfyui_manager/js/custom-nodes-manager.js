import { app } from "../../scripts/app.js";
import { ComfyDialog, $el } from "../../scripts/ui.js";
import { api } from "../../scripts/api.js";
import { buildGuiFrameCustomHeader,  createSettingsCombo } from "./comfyui-gui-builder.js";

import {
	manager_instance, rebootAPI, install_via_git_url,
	fetchData, md5, icons, show_message, show_no_connection, NO_CONNECTION, customConfirm, customAlert, customPrompt,
	sanitizeHTML, infoToast, showTerminal, askAfterRestart,
	storeColumnWidth, restoreColumnWidth, getTimeAgo, copyText, loadCss,
	showPopover, hidePopover, generateUUID, sanitizeUrl, leven, getDialogTheme, textOfHTML, failureOf, failureReason, outcomeKind, refusedMessage, COMFYUI_KEY
} from  "./common.js";

// Registry titles, names and descriptions are server-escaped; other fields are raw.

// https://cenfun.github.io/turbogrid/api.html
import ManagerGrid from "./manager-grid.js";

loadCss("./custom-nodes-manager.css");

const gridId = "node";

const ACTION_DONE = { install: "installed", enable: "enabled", disable: "disabled", update: "updated", fix: "fixed", reinstall: "reinstalled", uninstall: "uninstalled" };
function notDoneTitle(mode, count) {
	if(mode == "switch") {
		return count > 1 ? "Versions not switched" : "Version not switched";
	}
	return `${count > 1 ? "Nodepacks" : "Nodepack"} not ${ACTION_DONE[mode]}`;
}

function dependencyQuestion(checks) {
	const asked = checks.filter(({ changes, notChecked }) => changes?.length || notChecked?.length);
	const changed = asked.filter(({ changes }) => changes.length);
	const failed = checks.filter(({ failure }) => failure);
	const failures = failed.map(({ name, failure }) => ({ name, reason: failure.reason }));
	if(!asked.length) {
		return failed.length ? {
			kind: failed[0].failure.kind, title: "Dependencies not checked", lists: [{ items: failures }],
			hint: `The ${failed.length > 1 ? "nodepacks" : "nodepack"} can be installed without the check.`, confirm: "Install anyway"
		} : undefined;
	}

	const unknown = ({ version }) => version == null;
	const items = (changes) => changes.map(({ name, installed, version }) => ({ name, reason: `${installed} → ${version ?? "a file or a URL, version not known"}` }));
	const lines = (notChecked) => notChecked.map(({ requirement, reason }) => ({ name: requirement, reason }));
	const lists = asked.length > 1
		? asked.flatMap(({ name, changes, notChecked }) => [
			{ heading: name, items: items(changes) },
			{ heading: `${name}: lines not checked`, items: lines(notChecked) },
		]).filter((list) => list.items.length)
		: [
			{ heading: "Downgrade", items: items(asked[0].changes.filter((change) => change.downgrade)) },
			{ heading: "Upgrade", items: items(asked[0].changes.filter((change) => !change.downgrade && !unknown(change))) },
			{ heading: "Version not known", items: items(asked[0].changes.filter(unknown)) },
			{ heading: "Lines not checked", items: lines(asked[0].notChecked) },
		].filter((list) => list.items.length);
	if(failed.length) {
		lists.push({ heading: "Not checked", kind: "error", items: failures });
	}
	if(!changed.length) {
		return {
			kind: "warning", title: "Dependencies not checked",
			text: `What some requirements of ${asked.length > 1 ? "these nodepacks" : `'${asked[0].name}'`} install is not known.`,
			lists, hint: "They can change Python packages that are already installed.", confirm: "Install anyway"
		};
	}
	return {
		kind: "warning", title: "Change installed packages?",
		text: changed.length > 1 ? "Installing these nodepacks changes Python packages that are already installed." : `Installing '${changed[0].name}' changes Python packages that are already installed.`,
		lists, hint: "Other nodepacks that use these packages can stop working.", confirm: "Install"
	};
}

const INVALID_INSTALLATION_GUIDANCE = "This nodepack was not installed through ComfyUI-Manager, or its installation is damaged, so the Manager cannot update it. Reinstalling deletes its folder and installs the nodepack again.";

function compareVersionSpecs(a, b) {
	const pa = String(a).split(".").map((x) => /^\d+$/.test(x) ? parseInt(x, 10) : NaN);
	const pb = String(b).split(".").map((x) => /^\d+$/.test(x) ? parseInt(x, 10) : NaN);
	if (pa.some(Number.isNaN) || pb.some(Number.isNaN)) {
		return null;
	}
	const len = Math.max(pa.length, pb.length);
	for (let i = 0; i < len; i++) {
		const x = pa[i] || 0;
		const y = pb[i] || 0;
		if (x > y) return 1;
		if (x < y) return -1;
	}
	return 0;
}

const pageHtml = `
<div class="cn-manager cn-manager-dark">
	<div class="cn-manager-grid"></div>
	<div class="cn-manager-selection"></div>
	<div class="cn-manager-message"></div>
	<div class="cn-manager-reserved"></div>
	<div class="cn-manager-reserved-unlisted"></div>
	<div class="cn-manager-footer">
		<button class="cn-manager-restart cm-ui-button">Restart</button>
		<button class="cn-manager-stop cm-ui-button">Stop</button>
		<div class="cn-flex-auto"></div>
		<button class="cn-manager-used-in-workflow cm-ui-button">Used In Workflow</button>
		<button class="cn-manager-check-update cm-ui-button">Check Update</button>
		<button class="cn-manager-check-missing cm-ui-button">Check Missing</button>
		<button class="cn-manager-install-url cm-ui-button">Install via Git URL</button>
	</div>
</div>
`;

const ShowMode = {
	NORMAL: "Normal",
	UPDATE: "Update",
	MISSING: "Missing",
	FAVORITES: "Favorites",
	IN_WORKFLOW: "In Workflow",
};

const RESERVED_MESSAGE = "The actions are scheduled. Restart ComfyUI to carry them out, then refresh the browser.";

function reservedLabel(rowItem) {
	const { kind, version } = rowItem.reserved;
	if ((kind === "install" || kind === "enable") && version && version !== "unknown" && rowItem.state === "enabled") {
		return `Switch to ${version} scheduled`;
	}
	return `${kind.charAt(0).toUpperCase()}${kind.slice(1)} scheduled`;
}

export class CustomNodesManager {
	static instance = null;
	static ShowMode = ShowMode;

	constructor(app, manager_dialog) {
		this.app = app;
		this.manager_dialog = manager_dialog;
		this.id = "cn-manager";

		app.registerExtension({
			name: "Comfy.Legacy.CustomNodesManager",
			afterConfigureGraph: (missingNodeTypes) => {
				const item = this.getFilterItem(ShowMode.MISSING);
				if (item) {
					item.hasData = false;
					item.hashMap = null;
				}
			}
		});

		this.filter = '';
		this.keywords = '';
		this.reserved = {};

		this.init();

        api.addEventListener("cm-queue-status", this.onQueueStatus);
        api.addEventListener("cm-check-update", this.onCheckUpdate);
        api.addEventListener("reconnected", this.onReconnected);
		api.getNodeDefs().then(objs => {
			this.nodeMap = objs;
		})
	}

	init() {
		const header = $el("div.cn-manager-header.px-2", {}, [
			// $el("label", {}, [
			// 	$el("span", { textContent: "Filter" }),
			// 	$el("select.cn-manager-filter")
			// ]),
			createSettingsCombo("Filter", $el("select.cn-manager-filter")),
			$el("input.cn-manager-keywords.cm-ui-input", { type: "search", placeholder: "Search" }),
			$el("div.cn-manager-status"),
			$el("div.cn-flex-auto"),
			$el("div.cn-manager-channel")
		]);

		const frame = buildGuiFrameCustomHeader(
			'cn-manager-dialog', // dialog id
			header, // custom header element
			pageHtml, // dialog content element
			this
		);	// send this so we can attach close functions

		this.element = frame;
		this.element.setAttribute("tabindex", 0);
		this.element.focus();

		this.initFilter();
		this.bindEvents();
		this.initGrid();
	}

	showVersionSelectorDialog(versions, onSelect) {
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
			selected: index === 0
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

	initFilter() {
		const $filter  = this.element.querySelector(".cn-manager-filter");
		const filterList = [{
			label: "All",
			value: "",
			hasData: true
		}, {
			label: "Installed",
			value: "installed",
			hasData: true
		}, {
			label: "Enabled",
			value: "enabled",
			hasData: true
		}, {
			label: "Disabled",
			value: "disabled",
			hasData: true
		}, {
			label: "Import Failed",
			value: "import-fail",
			hasData: true
		}, {
			label: "Invalid Installation",
			value: "invalid-installation",
			hasData: true
		}, {
			label: "Not Installed",
			value: "not-installed",
			hasData: true
		}, {
			label: "ComfyRegistry",
			value: "cnr",
			hasData: true
		}, {
			label: "Non-ComfyRegistry",
			value: "unknown",
			hasData: true
		}, {
			label: "Update",
			value: ShowMode.UPDATE,
			hasData: false
		}, {
			label: "In Workflow",
			value: ShowMode.IN_WORKFLOW,
			hasData: false
		}, {
			label: "Missing",
			value: ShowMode.MISSING,
			hasData: false
		}, {
			label: "Favorites",
			value: ShowMode.FAVORITES,
			hasData: false
		}];
		this.filterList = filterList;
		$filter.innerHTML = filterList.map(item => {
			return `<option value="${item.value}">${item.label}</option>`
		}).join("");
	}

	getFilterItem(filter) {
		return this.filterList.find(it => it.value === filter)
	}

	getActionButtons(action, rowItem, is_selected_button) {
		const buttons = {
			"enable": {
				label: "Enable",
				mode: "enable"
			},
			"disable": {
				label: "Disable",
				mode: "disable"
			},

			"update": {
				label: "Update",
				mode: "update"
			},
			"try-update": {
				label: "Try update",
				mode: "update"
			},

			"try-fix": {
				label: "Try fix",
				mode: "fix"
			},

			"reinstall": {
				label: "Reinstall",
				mode: "reinstall",
				title: INVALID_INSTALLATION_GUIDANCE
			},

			"install": {
				label: "Install",
				mode: "install"
			},

			"try-install": {
				label: "Try install",
				mode: "install"
			},

			"uninstall": {
				label: "Uninstall",
				mode: "uninstall"
			},

			"switch": {
				label: "Switch Ver",
				mode: "switch"
			},

			"cancel": {
				label: "Cancel",
				mode: "cancel"
			}
		}

		const installGroups = {
			"disabled": ["enable", "switch", "uninstall"],
			"updatable": ["update", "switch", "disable", "uninstall"],
			"import-fail": ["try-fix", "switch", "disable", "uninstall"],
			"enabled": ["try-update", "switch", "disable", "uninstall"],
			"not-installed": ["install"],
			'unknown': ["try-install"],
			"invalid-installation": ["reinstall"],
			"scheduled": ["cancel"],
		}

		if (!installGroups.updatable) {
			installGroups.enabled = installGroups.enabled.filter(it => it !== "try-update");
		}

		if (rowItem?.title === "ComfyUI-Manager") {
			installGroups.enabled = installGroups.enabled.filter(it => it !== "disable" && it !== "uninstall" && it !== "switch");
		}

		const list = installGroups[action];

		if (!Array.isArray(list)) {
			return "";
		}

		const shown = (is_selected_button || rowItem?.version === "unknown")
			? list.filter(it => it !== "switch")
			: list;

		return shown.map(id => {
			const bt = buttons[id];
			const tooltip = bt.title ? ` title="${sanitizeHTML(bt.title)}"` : "";
			// `action` is registry-derived and lands in an attribute.
			return `<button class="cn-btn-${id} cm-ui-button" group="${sanitizeHTML(String(action ?? ''))}" mode="${bt.mode}"${tooltip}>${bt.label}</button>`;
		}).join("");
	}

	getButton(target) {
		if(!target) {
			return;
		}
		const mode = target.getAttribute("mode");
		if (!mode) {
			return;
		}
		const group = target.getAttribute("group");
		if (!group) {
			return;
		}
		return {
			group,
			mode,
			target,
			label: target.innerText
		}
	}

	bindEvents() {
		const eventsMap = {
			".cn-manager-filter": {
				change: (e) => {

					if (this.grid) {
						this.grid.selectAll(false);
					}

					const value = e.target.value
					this.filter = value;
					const item = this.getFilterItem(value);
					if (item && (!item.hasData)) {
						this.loadData(value);
						return;
					}
					this.updateGrid();
				}
			},

			".cn-manager-keywords": {
				input: (e) => {
					this.onKeywordsChange(e);
				},
				focus: (e) => e.target.select()
			},

			".cn-manager-selection": {
				click: (e) => {
					const btn = this.getButton(e.target);
					if (btn) {
						const nodes = this.selectedMap[btn.group];
						if (nodes && btn.mode == "cancel") {
							this.cancelRows(nodes);
						}
						else if (nodes) {
							this.installNodes(nodes, btn);
						}
					}
				}
			},

			".cn-manager-back": {
				click: (e) => {
					this.flyover.hide(true);
					this.removeHighlight();
					hidePopover();
				    this.close()
				    manager_instance.show();
				}
			},

			".cn-manager-reserved-unlisted": {
				click: (e) => {
					if (e.target.getAttribute("mode") == "cancel") {
						this.cancelReservations([[e.target.dataset.key, e.target.dataset.key]]);
					}
				}
			},

			".cn-manager-restart": {
				click: () => {
					this.close();
					this.manager_dialog.close();
					rebootAPI();
				}
			},

			".cn-manager-stop": {
				click: () => {
					api.fetchApi('/v2/manager/queue/reset', { method: 'POST', headers: { 'Content-Type': 'application/json' } });
					infoToast('Cancel', 'Remaining tasks will stop after completing the current task.');
				}
			},

			".cn-manager-used-in-workflow": {
				click: (e) => {
					e.target.classList.add("cn-btn-loading");
					this.setFilter(ShowMode.IN_WORKFLOW);
					this.loadData(ShowMode.IN_WORKFLOW);
				}
			},

			".cn-manager-check-update": {
				click: (e) => {
					e.target.classList.add("cn-btn-loading");
					this.setFilter(ShowMode.UPDATE);
					this.loadData(ShowMode.UPDATE);
				}
			},

			".cn-manager-check-missing": {
				click: (e) => {
					e.target.classList.add("cn-btn-loading");
					this.setFilter(ShowMode.MISSING);
					this.loadData(ShowMode.MISSING);
				}
			},

			".cn-manager-install-url": {
				click: async (e) => {
					const url = await customPrompt("Please enter the URL of the Git repository to install", "");
					if (url !== null) {
						install_via_git_url(url);
					}
				}
			}
		};
		Object.keys(eventsMap).forEach(selector => {
			const target = this.element.querySelector(selector);
			if (target) {
				const events = eventsMap[selector];
				if (events) {
					Object.keys(events).forEach(type => {
						target.addEventListener(type, events[type]);
					});
				}
			}
		});

	}

	// ===========================================================================================

	initGrid() {
		const container = this.element.querySelector(".cn-manager-grid");
		const grid = new ManagerGrid(container);
		this.grid = grid;

		this.flyover = this.createFlyover(container);
		
		grid.bind('onSelectChanged', (e, changes) => {
			this.renderSelected();
		});

		grid.bind("onColumnWidthChanged", (e, columnItem) => {
			storeColumnWidth(gridId, columnItem)
		});

		grid.bind('onClick', (e, d) => {

			this.addHighlight(d.rowItem);

			if (d.columnItem && d.columnItem.id === "nodes") {
				this.showNodes(d);
				return;
			}

			const btn = this.getButton(d.e.target);
			if (btn) {
				const item = this.grid.getRowItemBy("hash", d.rowItem.hash);

				const { target, label, mode} = btn;
				if(mode === "cancel") {
					this.cancelRows([item.hash]);
				}
				else if((mode === "install" || mode === "switch" || mode == "enable") && item.originalData.version != 'unknown') {
					// install after select version via dialog if item is cnr node
					this.installNodeWithVersion(d.rowItem, btn, mode == 'enable');
				} else {
					this.installNodes([d.rowItem.hash], btn, d.rowItem.title);
				}
				return;
			}

		});

		// iteration events
		this.element.addEventListener("click", (e) => {
			if (container === e.target || container.contains(e.target)) {
                return;
            }
			this.removeHighlight();
		});
		// proxy keyboard events
		this.element.addEventListener("keydown", (e) => {
			if (e.target === this.element) {
				grid.containerKeyDownHandler(e);
			}
		}, true);


		grid.setOption({
			highlightKeywords: {
				textGenerator: (row, column) => column === 'author' ? sanitizeHTML(String(row[column] ?? '')) : row[column]
			},
			theme: 'dark',
			selectVisible: true,
			selectMultiple: true,
			selectAllVisible: true,

			textSelectable: true,
			scrollbarRound: true,

			frozenColumn: 1,
			rowNotFound: "No Results",

			rowHeight: 40,
			bindWindowResize: true,
			bindContainerResize: true,

			cellResizeObserver: (rowItem, columnItem) => {
				const autoHeightColumns = ['title', 'action', 'description'];
				return autoHeightColumns.includes(columnItem.id)
			},

			rowFilteredSort: () => {
				if (this.keywords) {
					return {
						id: 'sort_score',
						// rows with the same score stay in the listed order, whatever was searched before
						comparer: (a, b) => ((b.sort_score ?? 0) - (a.sort_score ?? 0)) || (a.id - b.id)
					};
				}
			},

			// updateGrid handler for filter and keywords
			rowFilter: (rowItem) => {

				const searchableColumns = ["title", "author", "description"];

				let shouldShown = grid.highlightKeywordsFilter(rowItem, searchableColumns, this.keywords);

				if (shouldShown) {
					if(this.filter && rowItem.filterTypes) {
						shouldShown = rowItem.filterTypes.includes(this.filter);
					}
				}

				// calculate sort score
				if (shouldShown && this.keywords) {
					rowItem.sort_score = this.calculateSortScore(rowItem, searchableColumns);
				}

				return shouldShown;
			}
		});

	}

	onKeywordsChange(e) {
		this.grid.showLoading();
		// debounce for performance
		clearTimeout(this.timeKeywords);
		this.timeKeywords = setTimeout(() => {
			if (!this.loading) {
				this.grid.hideLoading();
			}
			const keywords = `${e.target.value}`.trim();
			if (keywords !== this.keywords) {
				this.keywords = keywords;
				if (keywords) {
					this.grid.removeSortColumn();
				} else if (!this.grid.sortColumn) {
					this.grid.sortRows("id", {
						sortAsc: true
					});
				}
				this.updateGrid();
			}
		}, 300);
	}

	calculateSortScore(rowItem, searchableColumns) {
		const keywords = this.keywords.split(/\s+/g).filter((s) => s);
		const lowerKeywords = keywords.map(k => k.toLowerCase());
		const matchedList = searchableColumns.map(id => {
			const { highlightKey, textKey } = this.grid.options.highlightKeywords;
			const highlight = rowItem[`${highlightKey}${id}`];
			if (!highlight) {
				return;
			}
			const text = `${rowItem[`${textKey}${id}`] || rowItem[id]}`;
			const lowerText = text.toLowerCase();
			const matchedItems = keywords.map((key, i) => {
				// multiple matched
				const lowerKey = lowerKeywords[i];
				const len = lowerKey.length;
				const matches  = [];
				let index = lowerText.indexOf(lowerKey);
				while (index !== -1) {
					matches.push(index);
					index = lowerText.indexOf(lowerKey, index + len);
				}
				if (!matches.length) {
					return
				}
				const distances = matches.map(start => {
					const end = start + len
					const str = text.slice(start, end);
					// the case of all keywords together weighs less than one penalty below, so whole words in another case stay above a match inside a word
					let distance = 0.4 * leven(key, str) / len / keywords.length;
					const prev = text.slice(start - 1, start);
					if (prev) {
						if (/[A-Za-z]/.test(prev)) {
							distance += 1;
						} else if (/[0-9]/.test(prev)) {
							distance += 0.8;
						} 
					}
					const next = text.slice(end, end + 1);
					if (next) {
						if (/[A-Za-z]/.test(next)) {
							distance += 0.8;
						} else if (/[0-9]/.test(next)) {
							distance += 0.5;
						} 
					}
					return distance;
				});
				return {
					// min
					distance: Math.min.apply(null, distances)
				}
			}).filter(it => it);
			if (matchedItems.length < keywords.length) {
				return;
			}
			return {
				// avg
				distance: matchedItems.map(it => it.distance).reduce((p, v) => p + v, 0) / matchedItems.length
			}
		}).filter(it => it);
		// by distance
		let distance = Math.min.apply(null, matchedList.map(it => it.distance));
		// by matched count
		distance += 1 - matchedList.length / searchableColumns.length;
		// by stars, up to the top of the scale
		const stars = Math.min(Number(rowItem.stars) || 0, 10000);
		distance += 1 - stars / 10000;
		// score
		return 1 / distance;
	}

	async handleImportFail(rowItem) {
		var info;
		if(rowItem.version == 'unknown'){
			info = {
				'url': rowItem.originalData.files[0]
			};
		}
		else{
			info = {
				'cnr_id': rowItem.originalData.id
			};
		}

		let response;
		try {
			response = await api.fetchApi(`/v2/customnode/import_fail_info`, {
										method: 'POST',
										headers: { 'Content-Type': 'application/json' },
										body: JSON.stringify(info)
									});
		}
		catch(exception) {
			show_no_connection(exception);
			return;
		}

		const name = textOfHTML(rowItem.title ?? '');
		if(response.status == 400) {
			show_message({ kind: "error", title: "Import failed", text: `'${name}' failed to load when ComfyUI started. No error message was recorded.` });
			return;
		}
		if(!response.ok) {
			show_message({ kind: "error", title: "Import failed", text: "The error message could not be read.", lists: [{ items: [{ name, reason: await failureReason(response) }] }] });
			return;
		}
		const res = await response.json();
		show_message({ kind: "error", title: "Import failed", text: `'${name}' failed to load when ComfyUI started.`, detail: res['msg'] });
	}

	renderGrid() {
		// update theme
		const globalStyle = window.getComputedStyle(document.body);
		this.colorVars = {
			bgColor: globalStyle.getPropertyValue('--comfy-menu-bg'),
			borderColor: globalStyle.getPropertyValue('--border-color')
		}

		const theme = getDialogTheme(this.app);
		Array.from(this.element.classList).forEach(cn => {
			if (cn.startsWith("cn-manager-")) {
				this.element.classList.remove(cn);
			}
		});
		this.element.classList.add(`cn-manager-${theme}`);

		const options = {
			theme: theme === "light" ? "" : "dark"
		};


		let self = this;
		const columns = [{
			id: 'id',
			name: 'ID',
			width: 50,
			align: 'center'
		}, {
			id: 'title',
			name: 'Title',
			width: 200,
			minWidth: 100,
			maxWidth: 500,
			classMap: 'cn-pack-name',
			formatter: (title, rowItem, columnItem) => {
				const container = document.createElement('div');

				if (rowItem.action === 'invalid-installation') {
					const button = document.createElement('button');
					button.className = 'cn-btn-invalid-installation';
					button.innerText = 'INVALID INSTALLATION ↗';
					button.title = INVALID_INSTALLATION_GUIDANCE;
					button.onclick = () => show_message({
						kind: "warning",
						title: "Invalid installation",
						lists: [{ items: [{ name: textOfHTML(rowItem.title ?? ''), reason: INVALID_INSTALLATION_GUIDANCE }] }],
						hint: "To fix it, click Reinstall in the Action column of its row."
					});
					container.appendChild(button);
					container.appendChild(document.createElement('br'));
				} else if (rowItem.action === 'import-fail') {
					const button = document.createElement('button');
					button.className = 'cn-btn-import-failed';
					button.innerText = 'IMPORT FAILED ↗';
					button.onclick = () => self.handleImportFail(rowItem);
					container.appendChild(button);
					container.appendChild(document.createElement('br'));
				}

				const link = document.createElement('a');
				if(rowItem.originalData.repository)
					link.href = sanitizeUrl(rowItem.originalData.repository);
				else
					link.href = sanitizeUrl(rowItem.reference);
				link.target = '_blank';
				link.rel = 'noopener noreferrer';
				link.innerHTML = `<b>${String(title ?? '')}</b>`;
				link.title = rowItem.originalData.id;
				container.appendChild(link);

				return container;
			}
		}, {
			id: 'version',
			name: 'Version',
			width: 100,
			minWidth: 80,
			maxWidth: 300,
			classMap: 'cn-pack-version',
			formatter: (version, rowItem, columnItem) => {
				if(!version) {
					return;
				}
				if(rowItem.cnr_latest && version != rowItem.cnr_latest) {
					if(version == 'nightly') {
						return `<div>${sanitizeHTML(String(version))}</div><div>[${sanitizeHTML(String(rowItem.cnr_latest))}]</div>`;
					}
					const cmp = compareVersionSpecs(rowItem.cnr_latest, version);
					const serverChecked = rowItem.state === 'enabled';
					const newer = cmp === null && serverChecked ? rowItem['update-state'] === 'true' : cmp === null || cmp === 1;
					if(newer) {
						return `<div>${sanitizeHTML(String(version))}</div><div>[↑${sanitizeHTML(String(rowItem.cnr_latest))}]</div>`;
					}
				}
				return sanitizeHTML(String(version));
			}
		}, {
			id: 'action',
			name: 'Action',
			width: 130,
			minWidth: 110,
			maxWidth: 200,
			sortable: false,
			align: 'center',
			formatter: (action, rowItem, columnItem) => {
				if (rowItem.reserved) {
					return `<div class="cn-install-buttons"><span class="cn-reserved">${sanitizeHTML(reservedLabel(rowItem))}</span>`
						+ `<button class="cn-btn-cancel cm-ui-button" group="reserved" mode="cancel">Cancel</button></div>`;
				}
				const buttons = this.getActionButtons(action, rowItem);
				return `<div class="cn-install-buttons">${buttons}</div>`;
			}
		}, {
			id: "nodes",
			name: "Nodes",
			width: 100,
			sortAsc: false,
			formatter: (v, rowItem, columnItem) => {
				if (!rowItem.nodes) {
					return '';
				}
				const list = [`<div class="cn-pack-nodes">`];
				list.push(`<div>${rowItem.nodes} node${(rowItem.nodes>1?'s':'')}</div>`);
				if (rowItem.conflicts) {
					list.push(`<div class="cn-pack-conflicts">${rowItem.conflicts} conflict${(rowItem.conflicts>1?'s':'')}</div>`);
				}
				if (rowItem.potentialConflicts) {
					list.push(`<div class="cn-pack-conflicts">${rowItem.potentialConflicts} potential conflict${(rowItem.potentialConflicts>1?'s':'')}</div>`);
				}
				list.push('</div>');
				return list.join("");
			}
		}, {
			id: 'description',
			name: 'Description',
			width: 400,
			maxWidth: 5000,
			classMap: 'cn-pack-desc'  // composed HTML from the server (convert_markdown_to_html)
		}, {
			id: 'author',
			name: 'Author',
			width: 120,
			classMap: "cn-pack-author", 
			formatter: (author, rowItem, columnItem) => {
				if (rowItem.trust) {
					return `<span tooltip="This author has been active for more than six months in GitHub">✅ ${sanitizeHTML(String(author ?? ''))}</span>`;
				}
				return sanitizeHTML(String(author ?? ''));
			}
		}, {
			id: 'stars',
			name: '★',
			align: 'center',
			sortAsc: false,
			classMap: "cn-pack-stars",
			formatter: (stars) => {
				if (stars < 0) {
					return 'N/A';
				}
				if (typeof stars === 'number') {
					return stars.toLocaleString();
				}
				return sanitizeHTML(String(stars ?? ''));
			}
		}, {
			id: 'last_update',
			name: 'Last Update',
			align: 'center',
			type: 'date',
			sortAsc: false,
			width: 100,
			classMap: "cn-pack-last-update",
			formatter: (last_update) => {
				if (last_update < 0) {
					return 'N/A';
				}
				const ago = getTimeAgo(last_update);
				const short = `${last_update}`.split(' ')[0];
				return `<span tooltip="${ago}">${sanitizeHTML(String(short))}</span>`;
			}
		}];

		restoreColumnWidth(gridId, columns);

		const rows_values = Object.values(this.custom_nodes);
		rows_values.sort((a, b) => {
			if (a.version == 'unknown' && b.version != 'unknown') return 1;
			if (a.version != 'unknown' && b.version == 'unknown') return -1;

			if (a.stars !== b.stars) {
				return b.stars - a.stars;
			}

			if (a.last_update !== b.last_update) {
				return new Date(b.last_update) - new Date(a.last_update);
			}

			return 0;
		});

		rows_values.forEach((it, i) => {
			it.id = i + 1;
		});

		this.grid.setData({
			options: options,
			rows: rows_values,
			columns: columns
		});

		this.showRowCount();
		this.grid.render();
	}

	updateGrid() {
		if (this.grid) {
			this.showRowCount();
			this.grid.update();
		}
	}

	showRowCount() {
		this.grid.onNextUpdated(() => this.writeRowCount());
	}

	writeRowCount() {
		const count = this.grid.viewRows.length;
		this.showStatus(count === 1 ? "1 nodepack" : `${count.toLocaleString()} nodepacks`);
	}

	addHighlight(rowItem) {
		this.removeHighlight();
		if (this.grid && rowItem) {
			this.grid.setRowState(rowItem, 'highlight', true);
			this.highlightRow = rowItem;
		}
	}
	
	removeHighlight() {
		if (this.grid && this.highlightRow) {
			this.grid.setRowState(this.highlightRow, 'highlight', false);
			this.highlightRow = null;
		}
	}

	// ===========================================================================================

	getWidgetType(type, inputName) {
		if (type === 'COMBO') {
		  	return 'COMBO'
		}
		const widgets = app.widgets;
		if (`${type}:${inputName}` in widgets) {
		  	return `${type}:${inputName}`
		}
		if (type in widgets) {
		  	return type
		}
	}
	
	createNodePreview(nodeItem) {
		// console.log(nodeItem);
		const list = [`<div class="cn-preview-header">
			<div class="cn-preview-dot"></div>
			<div class="cn-preview-name">${sanitizeHTML(String(nodeItem.name ?? ""))}</div>
			<div class="cn-pack-badge">Preview</div>
		</div>`];

		// Node slot I/O
		const inputList = [];
		nodeItem.input_order.required?.map(name => {
			inputList.push({
				name
			});
		})
		nodeItem.input_order.optional?.map(name => {
			inputList.push({
				name,
				optional: true
			});
		});

		const slotInputList = [];
		const widgetInputList = [];
		const inputMap = Object.assign({}, nodeItem.input.optional, nodeItem.input.required);
		inputList.forEach(it => {
			const inputName = it.name;
			const _inputData = inputMap[inputName];
			let type = _inputData[0];
			let options = _inputData[1] || {};
			if (Array.isArray(type)) {
				options.default = type[0];
				type = 'COMBO';
			}
			it.type = type;
			it.options = options;

			// convert force/default inputs
			if (options.forceInput || options.defaultInput) {
				slotInputList.push(it);
				return;
			}

			const widgetType = this.getWidgetType(type, inputName);
			if (widgetType) {
				it.default = options.default;
				widgetInputList.push(it);
			} else {
				slotInputList.push(it);
			}
		});

		const outputList = nodeItem.output.map((type, i) => {
			return {
				type,
				name: nodeItem.output_name[i],
				list: nodeItem.output_is_list[i]
			}
		});

		// dark
		const colorMap = {
			"CLIP": "#FFD500",
			"CLIP_VISION": "#A8DADC",
			"CLIP_VISION_OUTPUT": "#ad7452",
			"CONDITIONING": "#FFA931",
			"CONTROL_NET": "#6EE7B7",
			"IMAGE": "#64B5F6",
			"LATENT": "#FF9CF9",
			"MASK": "#81C784",
			"MODEL": "#B39DDB",
			"STYLE_MODEL": "#C2FFAE",
			"VAE": "#FF6E6E",
			"NOISE": "#B0B0B0",
			"GUIDER": "#66FFFF",
			"SAMPLER": "#ECB4B4",
			"SIGMAS": "#CDFFCD",
			"TAESD": "#DCC274"
		}

		const inputHtml = slotInputList.map(it => {
			const color = colorMap[it.type] || "gray";
			const optional = it.optional ? " cn-preview-optional" : ""
			return `<div class="cn-preview-input">
				<div class="cn-preview-dot${optional}" style="background-color:${color}"></div>
				${sanitizeHTML(String(it.name ?? ""))}
			</div>`;
		}).join("");

		const outputHtml = outputList.map(it => {
			const color = colorMap[it.type] || "gray";
			const grid = it.list ? " cn-preview-grid" : "";
			return `<div class="cn-preview-output">
				${sanitizeHTML(String(it.name ?? ""))}
				<div class="cn-preview-dot${grid}" style="background-color:${color}"></div>
			</div>`;
		}).join("");

		list.push(`<div class="cn-preview-io">
			<div class="cn-preview-column">${inputHtml}</div>
			<div class="cn-preview-column">${outputHtml}</div>
		</div>`);

		// Node widget inputs
		if (widgetInputList.length) {
			list.push(`<div class="cn-preview-list">`);

			// console.log(widgetInputList);
			widgetInputList.forEach(it => {

				let value = it.default;
				if (typeof value === "object" && value && Object.prototype.hasOwnProperty.call(value, "content")) {
					value = value.content;
				}
				if (typeof value === "undefined" || value === null) {
					value = "";
				} else {
					value = `${value}`;
				}
	
				if (
					(it.type === "STRING" && (value || it.options.multiline))
					|| it.type === "MARKDOWN"
				) {
					if (value) {
						// escape first, then allow the <br> this branch adds
						value = sanitizeHTML(String(value)).replace(/\r?\n/g, "<br>")
					}
					list.push(`<div class="cn-preview-string">${value || sanitizeHTML(String(it.name ?? ""))}</div>`);
					return;
				}

				list.push(`<div class="cn-preview-switch">
					<div>${sanitizeHTML(String(it.name ?? ""))}</div>
					<div class="cn-preview-value">${sanitizeHTML(String(value))}</div>
				</div>`);
			});
			list.push(`</div>`);
		}

		if (nodeItem.description) {
			list.push(`<div class="cn-preview-description">${sanitizeHTML(String(nodeItem.description))}</div>`)
		}

		return list.join("");
	}
	
	showNodePreview(target) {
		const nodeName = target.innerText;
		const nodeItem = this.nodeMap[nodeName];
		if (!nodeItem) {
			this.hideNodePreview();
			return;
		}
		const html = this.createNodePreview(nodeItem);
		showPopover(target, html, "cn-preview", {
			positions: ['left'],
			bgColor: this.colorVars.bgColor,
			borderColor: this.colorVars.borderColor
		})
	}

	hideNodePreview() {
		hidePopover();
	}

	createFlyover(container) {
		const $flyover = document.createElement("div");
		$flyover.className = "cn-flyover";
		$flyover.innerHTML = `<div class="cn-flyover-header">
			<div class="cn-flyover-close">${icons.arrowRight}</div>
			<div class="cn-flyover-title"></div>
			<div class="cn-flyover-close">${icons.close}</div>
			</div>
			<div class="cn-flyover-body"></div>`
		container.appendChild($flyover);

		const $flyoverTitle = $flyover.querySelector(".cn-flyover-title");
		const $flyoverBody = $flyover.querySelector(".cn-flyover-body");
		
		let width = '50%';
		let visible = false;

		let timeHide;
		const closeHandler = (e) => {
            if ($flyover === e.target || $flyover.contains(e.target)) {
                return;
            }
			clearTimeout(timeHide);
			timeHide = setTimeout(() => {
				flyover.hide();
			}, 100);
		}

		const hoverHandler = (e) => {
			if(e.type === "mouseenter") {
				if(e.target.classList.contains("cn-nodes-name")) {
					this.showNodePreview(e.target);
				}
				return;
			}
			this.hideNodePreview();
		}

		const displayHandler = () => {
			if (visible) {
				$flyover.classList.remove("cn-slide-in-right");
			} else {
				$flyover.classList.remove("cn-slide-out-right");
				$flyover.style.width = '0px';
				$flyover.style.display = "none";
			}
		}

		const flyover = {
			show: (titleHtml, bodyHtml) => {
				clearTimeout(timeHide);
				this.element.removeEventListener("click", closeHandler);
				$flyoverTitle.innerHTML = titleHtml;
				$flyoverBody.innerHTML = bodyHtml;
				$flyover.style.display = "block";
				$flyover.style.width = width;
				if(!visible) {
					$flyover.classList.add("cn-slide-in-right");
				}
				visible = true;
				setTimeout(() => {
					this.element.addEventListener("click", closeHandler);
				}, 100);
			},
			hide: (now) => {
				visible = false;
				this.element.removeEventListener("click", closeHandler);
				if(now) {
					displayHandler();
					return;
				}
				$flyover.classList.add("cn-slide-out-right");
			}
		}

		$flyover.addEventListener("animationend", (e) => {
			displayHandler();
		});

		$flyover.addEventListener("mouseenter", hoverHandler, true);
		$flyover.addEventListener("mouseleave", hoverHandler, true);

		$flyover.addEventListener("click", (e) => {

			if(e.target.classList.contains("cn-nodes-name")) {
				const nodeName = e.target.innerText;
				const nodeItem = this.nodeMap[nodeName];
				if (!nodeItem) {
					copyText(nodeName).then((res) => {
						if (res) {
							e.target.setAttribute("action", "Copied");
							e.target.classList.add("action");
							setTimeout(() => {
								e.target.classList.remove("action");
								e.target.removeAttribute("action");
							}, 1000);
						}
					});
					return;
				}

				const [x, y, w, h] = app.canvas.ds.visible_area;
				const dpi = Math.max(window.devicePixelRatio ?? 1, 1);
				const node = window.LiteGraph?.createNode(
					nodeItem.name,
					nodeItem.display_name,
					{
						pos: [x + (w-300) / dpi / 2, y]
					}
				);
				if (node) {
					app.graph.add(node);
					e.target.setAttribute("action", "Added to Workflow");
					e.target.classList.add("action");
					setTimeout(() => {
						e.target.classList.remove("action");
						e.target.removeAttribute("action");
					}, 1000);
				}
				
				return;
			}
			if(e.target.classList.contains("cn-nodes-pack")) {
				const hash = e.target.getAttribute("hash");
				const rowItem = this.grid.getRowItemBy("hash", hash);
				//console.log(rowItem);
				this.grid.scrollToRow(rowItem);
				this.addHighlight(rowItem);
				return;
			}
			if(e.target.classList.contains("cn-flyover-close")) {
				flyover.hide();
				return;
			}
		});

		return flyover;
	}

	showNodes(d) {
		const nodesList = d.rowItem.nodesList;
		if (!nodesList) {
			return;
		}

		const rowItem = d.rowItem;
		const isNotInstalled = rowItem.action == "not-installed";

		let titleHtml = `<div class="cn-nodes-pack" hash="${rowItem.hash}">${String(rowItem.title ?? '')}</div>`;
		if (isNotInstalled) {
			titleHtml += '<div class="cn-pack-badge">Not Installed</div>'
		}

		const list = [];
		list.push(`<div class="cn-nodes-list">`);
	
		nodesList.forEach((it, i) => {
			const conflicts = it.conflicts || it.potentialConflicts;
			let rowClass = 'cn-nodes-row'
			if (conflicts) {
				rowClass += ' cn-nodes-conflict';
			}

			list.push(`<div class="${rowClass}">`);
			list.push(`<div class="cn-nodes-sn">${i+1}</div>`);
			// `it.name` is a raw node name from getmappings (not the pack name)
			list.push(`<div class="cn-nodes-name">${sanitizeHTML(String(it.name ?? ''))}</div>`);

			if (conflicts) {
				const label = it.conflicts ? 'Conflict with enabled packs' : 'Potential conflict if installed/enabled with';
				list.push(`<div class="cn-conflicts-list"><div class="cn-nodes-conflict cn-icon">${icons.conflicts}</div><b>${label}</b>${conflicts.map(c => {
					return `<div class="cn-nodes-pack" hash="${c.hash}">${String(c.title ?? '')}</div>`;
				}).join("<b>,</b>")}</div>`);
			}
			list.push(`</div>`);
		});

		list.push("</div>");
		const bodyHtml = list.join("");

		this.flyover.show(titleHtml, bodyHtml);
	}

	async loadNodes(node_packs) {
		const mode = manager_instance.datasrc_combo.value;
		this.showStatus(`Loading node mappings (${mode}) ...`);
		const res = await fetchData(`/v2/customnode/getmappings?mode=${mode}`);
		if (res.error) {
			console.log(res.error);
			return;
		}
	
		const data = res.data;

		const findNode = (k, metadata) => node_packs[k] ?? node_packs[metadata?.id] ?? node_packs[metadata?.title_aux];

		const repositoryKey = (url) => url.toLowerCase().replace(/\/+$/, "").replace(/\.git$/, "");
		const isOwnMapping = (k, item) => k == item.key || (item.repository && repositoryKey(item.repository) == repositoryKey(k));

		const packsWithOwnMapping = new Set();
		Object.keys(data).forEach(k => {
			const [nodes, metadata] = data[k];
			const nodeItem = nodes?.length && findNode(k, metadata);
			if (nodeItem && isOwnMapping(k, nodeItem)) {
				packsWithOwnMapping.add(nodeItem);
			}
		});

		const conflictsMap = {};
		const nodesMapByPack = new Map();

		// add nodes data
		Object.keys(data).forEach(k => {
			const [nodes, metadata] = data[k];
			if (nodes?.length) {
				const nodeItem = findNode(k, metadata);
				if (nodeItem && (isOwnMapping(k, nodeItem) || !packsWithOwnMapping.has(nodeItem))) {

					// deduped
					const eList = Array.from(new Set(nodes));

					const nodesMap = nodesMapByPack.get(nodeItem) || {};
					nodesMapByPack.set(nodeItem, nodesMap);
					eList.forEach(extName => {
						if (nodesMap[extName]) {
							return;
						}
						nodesMap[extName] = {
							name: extName
						};
						let cList = conflictsMap[extName];
						if(!cList) {
							cList = [];
							conflictsMap[extName] = cList;
						}
						cList.push(nodeItem.key);
					});
					nodeItem.nodesMap = nodesMap;
					nodeItem.nodes = Object.keys(nodesMap).length;
				} else {
					// should be removed
					// console.log("not found", k, title, nodes)
				}
			}
		});

		// calculate conflicts data
		Object.keys(conflictsMap).forEach(extName => {
			const cList = conflictsMap[extName];
			if(cList.length <= 1) {
				return;
			}
			cList.forEach(key => {
				const nodeItem = node_packs[key];
				const extItem = nodeItem.nodesMap[extName];
				const conflictsList = cList.filter(k => k !== key && node_packs[k].state === 'enabled');
				if (!conflictsList.length) {
					return;
				}
				const field = nodeItem.state === 'enabled' ? 'conflicts' : 'potentialConflicts';
				extItem[field] = [];
				conflictsList.forEach(k => {
					const nItem = node_packs[k];
					extItem[field].push({
						key: k,
						title: nItem.title, 
						hash: nItem.hash
					})

				})
			})
		})

		Object.values(node_packs).forEach(nodeItem => {
			if (nodeItem.nodesMap) {
				nodeItem.nodesList = Object.values(nodeItem.nodesMap);
				nodeItem.conflicts = nodeItem.nodesList.filter(it => it.conflicts).length;
				nodeItem.potentialConflicts = nodeItem.nodesList.filter(it => it.potentialConflicts).length;
			}
		})
	
	}

	// ===========================================================================================

	renderSelected() {
		const selectedList = this.grid.getSelectedRows();
		if (!selectedList.length) {
			this.showSelection("");
			return;
		}

		const selectedMap = Object.create(null);
		selectedList.forEach(item => {
			let type = item.action;
			if (item.reserved) {
				type = "scheduled";
			}
			if (selectedMap[type]) {
				selectedMap[type].push(item.hash);
			} else {
				selectedMap[type] = [item.hash];
			}
		});

		this.selectedMap = selectedMap;

		const list = [];
		Object.keys(selectedMap).forEach(v => {
			const filterItem = this.getFilterItem(v);
			// `v` is a registry-supplied `state`; escape it when no filter label matches.
			const typeLabel = filterItem ? filterItem.label : sanitizeHTML(String(v ?? ''));
			list.push(`<div class="cn-selected-buttons">
				<span>Selected <b>${selectedMap[v].length}</b> ${typeLabel}</span>
				${this.grid.hasMask ? "" : this.getActionButtons(v, null, true)}
			</div>`);
		});

		this.showSelection(list.join(""));
	}

	focusInstall(item, mode) {
		const cellNode = this.grid.getCellNode(item, "action");
		if (cellNode) {
			const cellBtn = cellNode.querySelector(`button[mode="${mode}"]`);
			if (cellBtn) {
				cellBtn.classList.add("cn-btn-loading");
				return true
			}
		}
	}

	async installNodeWithVersion(rowItem, btn, is_enable) {
		let hash = rowItem.hash;
		let title = rowItem.title;

		const item = this.grid.getRowItemBy("hash", hash);

		let node_id = item.originalData.id;

		this.showLoading();
		let res;
		try {
			if(is_enable) {
				res = await api.fetchApi(`/v2/customnode/disabled_versions/${node_id}`, { cache: "no-store" });
			}
			else {
				res = await api.fetchApi(`/v2/customnode/versions/${node_id}`, { cache: "no-store" });
			}
		}
		catch(exception) {
			show_no_connection(exception);
			return;
		}
		finally {
			this.hideLoading();
		}

		if(res.status == 200) {
			let obj = await res.json();

			let versions = [];
			let default_version;
			let version_cnt = 0;

			if(!is_enable) {

				if(rowItem.cnr_latest != rowItem.originalData.active_version && obj.length > 0) {
					versions.push('latest');
				}

				if(rowItem.originalData.active_version != 'nightly') {
					versions.push('nightly');
					default_version = 'nightly';
					version_cnt++;
				}
			}

			for(let v of obj) {
				if(rowItem.originalData.active_version != v.version) {
					default_version = v.version;
					versions.push(v.version);
					version_cnt++;
				}
			}

            this.showVersionSelectorDialog(versions, (selected_version) => {
                this.installNodes([hash], btn, title, selected_version);
            });
		}
		else {
			show_message({ kind: "error", title: "Versions not loaded", text: "The versions of the nodepack could not be read from ComfyRegistry.", lists: [{ items: [{ name: textOfHTML(title), reason: await failureReason(res) }] }] });
		}
	}

	async installNodes(list, btn, title, selected_version) {
		const { target, label, mode} = btn;

		if(mode === "uninstall") {
			title = title || `${list.length} nodepacks`;

			const confirmed = await customConfirm(`Are you sure uninstall ${title}?`);
			if (!confirmed) {
				return;
			}
		}

		if(mode === "reinstall") {
			title = title || `${list.length} nodepacks`;

			const what = list.length > 1 ? "their folders and installs the nodepacks" : "its folder and installs the nodepack";
			const confirmed = await customConfirm(`Reinstall ${title}? This deletes ${what} again.`);
			if (!confirmed) {
				return;
			}
		}

		target.classList.add("cn-btn-loading");
		this.showError("");

		if(mode == "install" || mode == "switch") {
			const status = this.element.querySelector(".cn-manager-status").innerHTML;
			let question;
			try {
				const policy = await api.fetchApi('/v2/manager/policy/dependency');
				// a setting that the server does not tell is taken as "ask"
				if(!policy.ok || await policy.text() == "ask") {
					question = dependencyQuestion(await this.checkDependencies(list, selected_version));
				}
			}
			catch(exception) {
				show_no_connection(exception);
				this.showError(NO_CONNECTION);
				target.classList.remove("cn-btn-loading");
				return;
			}
			if(question && !await show_message(question)) {
				target.classList.remove("cn-btn-loading");
				this.showStatus(status);
				return;
			}
		}

		let errorMsg = "";
		let failure;

		let target_items = [];

		let batch = {};

		for (const hash of list) {
			const item = this.grid.getRowItemBy("hash", hash);

			if (!item) {
				errorMsg = `Not found nodepack: ${sanitizeHTML(String(hash))}`;
				failure = { name: hash, reason: "This nodepack is not in the list." };
				break;
			}

			target_items.push(item);
			this.grid.scrollRowIntoView(item);

			if (!this.focusInstall(item, mode)) {
				this.grid.onNextUpdated(() => {
					this.focusInstall(item, mode);
				});
			}

			this.showStatus(`${label} ${item.title} ...`);

			const data = item.originalData;
			data.selected_version = selected_version;
			data.channel = this.channel;
			data.mode = this.mode;
			data.ui_id = hash;

			let install_mode = mode;
			if(mode == 'switch') {
				install_mode = 'install';
			}

			// don't post install if install_mode == 'enable'
			data.skip_post_install = install_mode == 'enable';
			let api_mode = install_mode;
			if(install_mode == 'enable') {
				api_mode = 'install';
			}

			if(install_mode == 'reinstall') {
				api_mode = 'reinstall';
			}

			if(batch[api_mode]) {
				batch[api_mode].push(data);
			}
			else {
				batch[api_mode] = [data];
			}
		}

		const context = {btn: btn, targets: target_items};
		this.install_context = context;

		if(errorMsg) {
			this.showError(errorMsg);
			show_message({ kind: "error", title: notDoneTitle(mode, 1), lists: [{ items: [failure] }] });

			// reset
			for(let k in target_items) {
				const item = target_items[k];
				this.grid.updateCell(item, "action");
			}
		}
		else {
			this.batch_id = generateUUID();
			batch['batch_id'] = this.batch_id;

			let failed, reasons, answered;
			try {
				const res = await api.fetchApi(`/v2/manager/queue/batch`, {
					method: 'POST',
					headers: { 'Content-Type': 'application/json' },
					body: JSON.stringify(batch)
				});
				answered = true;
				if (res.status != 200) throw new Error(await failureReason(res));
				const data = await res.json();
				if (!Array.isArray(data?.failed)) throw new Error('Invalid batch response.');
				({ failed, reasons = {} } = data);
			} catch (error) {
				if (answered) {
					errorMsg = `Request to the queue failed: ${sanitizeHTML(error.message)}`;
					show_message({ kind: "error", title: "Request to the queue failed", text: "The queue may still have taken it.", hint: "Check the list before you try again.", detail: error.message });
				}
				else {
					errorMsg = NO_CONNECTION;
					show_no_connection(error);
				}
				this.showError(errorMsg);
				target.classList.remove("cn-btn-loading");
				this.element.querySelectorAll(".cn-btn-loading").forEach(button => {
					button.classList.remove("cn-btn-loading");
				});
				this.hideLoading();
				this.hideStop();
				this.install_context = undefined;
				return;
			}
			const refused = [];
			for (const id of failed) {
				const item = target_items.find(item => item.originalData.id === id);
				errorMsg += `[FAIL] ${item?.title ?? sanitizeHTML(String(id))}\n`;
				refused.push({ name: item ? textOfHTML(item.title) : id, refusal: reasons[id] });
			}
			if (errorMsg) {
				this.showError(errorMsg);
				show_message(refusedMessage(notDoneTitle(mode, refused.length), refused, target_items.length));
			}

			showTerminal();

			// No queued work means the server will not send batch-done.
			if (target_items.every(item => failed.includes(item.originalData.id))) {
				this.hideLoading();
				this.hideStop();
				this.install_context = undefined;
				return;
			}

			context.queued = true;
			this.showStop();
		}
	}

	async checkDependencies(list, selected_version) {
		const checks = [];
		for(const hash of list) {
			const item = this.grid.getRowItemBy("hash", hash);
			if(!item) {
				continue;
			}

			this.showStatus(`Checking dependencies of ${item.title} ...`);

			const res = await api.fetchApi('/v2/customnode/dependency_changes', {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({ ...item.originalData, selected_version, channel: this.channel, mode: this.mode, ui_id: hash, skip_post_install: false })
			});

			const name = textOfHTML(item.title);
			const refusedAsTheInstallIs = [400, 403, 404].includes(res.status);
			if(res.status == 200) {
				const { changes, not_checked: notChecked } = await res.json().catch(() => null) ?? {};
				checks.push(Array.isArray(changes) && Array.isArray(notChecked) ? { name, changes, notChecked }
					: { name, failure: { kind: "error", reason: "The answer of the check has no list of changes and of lines that were not checked." } });
			}
			else if(!refusedAsTheInstallIs) {
				checks.push({ name, failure: await failureOf(res) });
			}
		}
		return checks;
	}

	async checkUpdate(mode) {
		infoToast('Fetching updated information. This may take some time if many nodepacks are installed.');
		this.showStatus("Checking updates ...");

		this.checkId = generateUUID();
		const checked = new Promise(resolve => {
			this.resumeLoad = resolve;
		});
		await this.askForCheck(mode);

		const updatable = await checked;
		if(!updatable) {
			this.showError("Failed to check updates.");
		}
		return updatable;
	}

	async askForCheck(mode) {
		const ui_id = this.checkId;
		const { error } = await fetchData('/v2/customnode/check_update', {
			method: 'POST',
			headers: { 'Content-Type': 'application/json' },
			body: JSON.stringify({ mode, ui_id })
		});
		// the answer to a request of an earlier check says nothing about the check that is waited for now
		if(error && ui_id == this.checkId) {
			this.resumeLoad?.();
			this.resumeLoad = undefined;
		}
	}

	onCheckUpdate(event) {
		let self = CustomNodesManager.instance;
		if(!self.resumeLoad) {
			return;
		}

		const { status, done_count, total_count, updatable, ui_ids } = event.detail;
		if(status == 'in_progress') {
			self.showStatus(`Checking updates (${sanitizeHTML(String(done_count))}/${sanitizeHTML(String(total_count))}) ...`);
		}
		// a check that ended before the request of this page reached it does not name the request
		else if(status == 'done' && ui_ids.includes(self.checkId)) {
			self.resumeLoad(updatable);
			self.resumeLoad = undefined;
		}
	}

	onReconnected() {
		let self = CustomNodesManager.instance;
		if(self.resumeLoad) {
			// the events of a check are not sent again once the connection was lost
			self.askForCheck(manager_instance.datasrc_combo.value);
		}
	}

	async onQueueStatus(event) {
		let self = CustomNodesManager.instance;
		// If legacy manager front is not open, return early (using new manager front)
		if (self.element?.style.display === 'none') return

		if(event.detail.status == 'in_progress' && event.detail.ui_target == 'nodepack_manager') {
			await self.showReserved();
		}
		else if(event.detail.status == 'batch-done' && event.detail.batch_id == self.batch_id) {
			self.hideStop();
			self.onQueueCompleted(event.detail);
		}
		else if(event.detail.status == 'all-done') {
			self.endDroppedInstall();
		}
	}

	// The end of the queue was reported and the install did not get the end of its batch: Stop dropped
	// the batch. The report can also be that of a queue that ran before the batch was added, so the
	// install is ended only if the queue is not running now.
	async endDroppedInstall() {
		const context = this.install_context;
		if(!context?.queued) {
			return;
		}

		// Without an answer the queue may still be running.
		const { data } = await fetchData('/v2/manager/queue/status');
		if(!data || data.is_processing) {
			return;
		}

		context.btn.target.classList.remove("cn-btn-loading");
		for(const item of context.targets) {
			this.grid.updateCell(item, "action");
		}
		this.hideStop();
		this.install_context = undefined;

		await this.showReserved();
	}

	async onQueueCompleted(info) {
		// nodepack_result is an object keyed by the id of each task, not an array
		let result = info.nodepack_result;

		let self = CustomNodesManager.instance;

		if(!self.install_context) {
			return;
		}

		const { target, mode } = self.install_context.btn;
		target.classList.remove("cn-btn-loading");

		let errorMsg = "";
		const failures = [];

		for(let hash in result){
			let v = result[hash];

			if(v != 'success' && v != 'skip') {
				errorMsg += sanitizeHTML(String(v))+'\n';
				const item = self.install_context.targets.find((target) => target.hash == hash);
				failures.push({ name: item ? textOfHTML(item.title) : hash, reason: String(v) });
			}
		}

		for(let k in self.install_context.targets) {
			let item = self.install_context.targets[k];
			self.grid.updateCell(item, "action");
		}

		const canceled = Object.entries(info.canceled ?? {}).map(([hash, kind]) => {
			const item = self.install_context.targets.find((target) => target.hash == hash);
			return { name: item ? textOfHTML(item.title) : hash, reason: `Its scheduled ${kind} was canceled.` };
		});

		if (errorMsg) {
			self.showError(errorMsg);
			show_message({ kind: outcomeKind(failures.length, Object.keys(result).length), title: notDoneTitle(mode, failures.length),
				lists: [{ items: failures }, ...(canceled.length ? [{ items: canceled }] : [])] });
		} else {
			const scheduled = Object.values(result).filter((v) => v == 'success');
			self.showStatus(scheduled.length == 1 ? "1 action scheduled" : `${scheduled.length} actions scheduled`);
			if (canceled.length) {
				show_message({ kind: "info", title: canceled.length > 1 ? "Scheduled actions canceled" : "Scheduled action canceled",
					text: "The nodepack is already as asked.", lists: [{ items: canceled }] });
			}
		}

		infoToast(`[ComfyUI-Manager] All nodepack tasks in the queue have been completed.\n${info.done_count}/${info.total_count}`);
		self.install_context = undefined;

		await self.showReserved();
	}

	// ===========================================================================================

	getNodesInWorkflow() {
		let usedGroupNodes = new Set();
		let allUsedNodes = {};
		const visitedGraphs = new Set();

		const visitGraph = (graph) => {
			if (!graph || visitedGraphs.has(graph)) return;
			visitedGraphs.add(graph);

			const nodes = graph._nodes || graph.nodes || [];
			for(let k in nodes) {
				let node = nodes[k];
				if (!node) continue;

				// If it's a SubgraphNode, recurse into its graph and continue searching
				if (node.isSubgraphNode?.() && node.subgraph) {
					visitGraph(node.subgraph);
				}

				if (!node.type) continue;

				// Group nodes / components
				if(typeof node.type === 'string' && node.type.startsWith('workflow>')) {
					usedGroupNodes.add(node.type.slice(9));
					continue;
				}

				allUsedNodes[node.type] = node;
			}
		};

		visitGraph(app.graph);

		for(let k of usedGroupNodes) {
			let subnodes = app.graph.extra.groupNodes[k]?.nodes;

			if(subnodes) {
				for(let k2 in subnodes) {
					let node = subnodes[k2];
					allUsedNodes[node.type] = node;
				}
			}
		}

		return allUsedNodes;
	}

	getNodepackByCnrId(cnr_id) {
		let item = this.custom_nodes[cnr_id];
		// comfy-core is ComfyUI itself, not a nodepack that is named so in another case
		if(item || cnr_id == 'comfy-core') {
			return item;
		}

		const normalized_id = String(cnr_id).toLowerCase();
		for(let k in this.custom_nodes) {
			if(k.toLowerCase() == normalized_id) {
				return this.custom_nodes[k];
			}
		}
	}

	async getMissingNodes() {
		let unresolved_missing_nodes = new Set();
		let hashMap = {};
		let allUsedNodes = this.getNodesInWorkflow();
		
		const registered_nodes = new Set();
		for (let i in LiteGraph.registered_node_types) {
			registered_nodes.add(LiteGraph.registered_node_types[i].type);
		}

		let unresolved_aux_ids = {};
		let outdated_comfyui = false;
		let unresolved_cnr_list = [];

		for(let k in allUsedNodes) {
			let node = allUsedNodes[k];

			if(!registered_nodes.has(node.type)) {
				// missing node
				if(node.properties.cnr_id) {
					if(node.properties.cnr_id == 'comfy-core') {
						outdated_comfyui = true;
					}

					let item = this.getNodepackByCnrId(node.properties.cnr_id);
					if(item) {
						hashMap[item.hash] = true;
					}
					else {
						console.log(`CM: cannot find '${node.properties.cnr_id}' from cnr list.`);
						unresolved_aux_ids[node.properties.cnr_id] = node.type;
						unresolved_cnr_list.push(node.properties.cnr_id);
					}
				}
				else if(node.properties.aux_id) {
					unresolved_aux_ids[node.properties.aux_id] = node.type;
				}
				else {
					unresolved_missing_nodes.add(node.type);
				}
			}
		}


		if(unresolved_cnr_list.length > 0) {
			show_message({
				kind: "warning",
				title: "Nodepacks not found",
				text: "The workflow uses nodepacks that ComfyRegistry does not list.",
				lists: [{ items: unresolved_cnr_list.map(String) }],
				hint: "The cache may be outdated, or the nodepacks were removed from ComfyRegistry."
			});
		}

		if(outdated_comfyui) {
			customAlert('ComfyUI is outdated, so some built-in nodes cannot be used.');
		}

		if(Object.keys(unresolved_aux_ids).length > 0) {
			// building aux_id to nodepack map
			let aux_id_to_pack = {};
			for(let k in this.custom_nodes) {
				let nodepack = this.custom_nodes[k];
				if(nodepack.aux_id) {
					aux_id_to_pack[nodepack.aux_id] = nodepack;
				}
			}

			// resolving aux_id
			for(let k in unresolved_aux_ids) {
				let nodepack = aux_id_to_pack[k];
				if(nodepack) {
					hashMap[nodepack.hash] = true;
				}
				else {
					unresolved_missing_nodes.add(unresolved_aux_ids[k]);
				}
			}
		}

		if(unresolved_missing_nodes.size > 0) {
			await this.getMissingNodesLegacy(hashMap, unresolved_missing_nodes);
		}

		return hashMap;
	}

	async getMissingNodesLegacy(hashMap, missing_nodes) {
		const mode = manager_instance.datasrc_combo.value;
		this.showStatus(`Loading missing nodes (${mode}) ...`);
		const res = await fetchData(`/v2/customnode/getmappings?mode=${mode}`);
		if (res.error) {
			this.showError(`Failed to get custom node mappings: ${sanitizeHTML(String(res.error))}`);
			return;
		}

		const mappings = res.data;

		// build regex->url map
		const regex_to_pack = [];
		for(let k in this.custom_nodes) {
			let node = this.custom_nodes[k];

			if(node.nodename_pattern) {
				regex_to_pack.push({
					regex: new RegExp(node.nodename_pattern),
					url: node.files[0]
				});
			}
		}

		// build name->url map
		const name_to_packs = {};
		for (const url in mappings) {
			const names = mappings[url];

			for(const name in names[0]) {
				let v = name_to_packs[names[0][name]];
				if(v == undefined) {
					v = [];
					name_to_packs[names[0][name]] = v;
				}
				v.push(url);
			}
		}

		let unresolved_missing_nodes = new Set();
		for (let node_type of missing_nodes) {
			const packs = name_to_packs[node_type.trim()];
			if(packs)
				packs.forEach(url => {
					unresolved_missing_nodes.add(url);
				});
			else {
				for(let j in regex_to_pack) {
					if(regex_to_pack[j].regex.test(node_type)) {
						unresolved_missing_nodes.add(regex_to_pack[j].url);
					}
				}
			}
		}

		for(let k in this.custom_nodes) {
			let item = this.custom_nodes[k];

			if(unresolved_missing_nodes.has(item.id)) {
				hashMap[item.hash] = true;
			}
			else if (item.files?.some(file => unresolved_missing_nodes.has(file))) {
				hashMap[item.hash] = true;
			}
		}

		return hashMap;
	}

	async getFavorites() {
		const hashMap = {};
		for(let k in this.custom_nodes) {
			let item = this.custom_nodes[k];
			if(item.is_favorite)
			    hashMap[item.hash] = true;
		}

		return hashMap;
	}

	async getNodepackInWorkflow() {
		let allUsedNodes = this.getNodesInWorkflow();

		// building aux_id to nodepack map
		let aux_id_to_pack = {};
		for(let k in this.custom_nodes) {
			let nodepack = this.custom_nodes[k];
			if(nodepack.aux_id) {
				aux_id_to_pack[nodepack.aux_id] = nodepack;
			}
		}

		const hashMap = {};
		for(let k in allUsedNodes) {
			var item;
			if(allUsedNodes[k].properties.cnr_id) {
				item = this.getNodepackByCnrId(allUsedNodes[k].properties.cnr_id);
			}
			else if(allUsedNodes[k].properties.aux_id) {
				item = aux_id_to_pack[allUsedNodes[k].properties.aux_id];
			}

			if(item)
			    hashMap[item.hash] = true;
		}

		return hashMap;
	}

	async loadData(show_mode = ShowMode.NORMAL) {
		const isElectron = 'electronAPI' in window;

		this.show_mode = show_mode;
		console.log("Show mode:", show_mode);

		this.resumeLoad = undefined;

		this.showLoading();

		const mode = manager_instance.datasrc_combo.value;

		let updatable = [];
		if(show_mode === ShowMode.UPDATE) {
			updatable = await this.checkUpdate(mode);
			if(!updatable) {
				this.hideLoading();
				return;
			}
		}

		this.showStatus(`Loading nodepacks (${mode}) ...`);

		// a server that was not restarted since its update still fetches every repository without skip_update
		const res = await fetchData(`/v2/customnode/getlist?mode=${mode}&skip_update=true`);
		if (res.error) {
			this.showError(res.status === 403 && res.detail ? sanitizeHTML(res.detail) : "Failed to get nodepack list.");
			this.hideLoading();
			return;
		}
		
		const { channel, node_packs } = res.data;

		for(const k of updatable) {
			if(node_packs[k]) {
				node_packs[k]['update-state'] = "true";
			}
		}

		if(isElectron) {
			delete node_packs['comfyui-manager'];
		}

		this.channel = channel;
		this.mode = mode;
		this.custom_nodes = node_packs;

		if(this.channel !== 'default') {
			this.element.querySelector(".cn-manager-channel").innerHTML = `Channel: ${sanitizeHTML(String(this.channel))} (Incomplete list)`;
		}

		for (const k in node_packs) {
			let item = node_packs[k];
			item.originalData = JSON.parse(JSON.stringify(item));
			if(item.originalData.id == undefined) {
				item.originalData.id = k;
			}
			item.key = k;
			item.hash = md5(k);
		}

		await this.loadNodes(node_packs);

		const filterItem = this.getFilterItem(this.show_mode);
		if(filterItem) {
			let hashMap;
			if(this.show_mode == ShowMode.UPDATE) {
				hashMap = {};
				for (const k in node_packs) {
					let it = node_packs[k];
					if (it['update-state'] === "true") {
						hashMap[it.hash] = true;
					}
				}
			} else if(this.show_mode == ShowMode.MISSING) {
				hashMap = await this.getMissingNodes();
			} else if(this.show_mode == ShowMode.FAVORITES) {
				hashMap = await this.getFavorites();
			} else if(this.show_mode == ShowMode.IN_WORKFLOW) {
				hashMap = await this.getNodepackInWorkflow();
			}
			filterItem.hashMap = hashMap;

			if(this.show_mode != ShowMode.IN_WORKFLOW) {
				filterItem.hasData = true;
			}
		}

		for(let k in node_packs) {
			let nodeItem = node_packs[k];

			if(nodeItem['update-state'] == "true") {
				nodeItem.action = 'updatable';
			}
			else if(nodeItem['import-fail']) {
				nodeItem.action = 'import-fail';
			}
			else {
				nodeItem.action = nodeItem.state;
			}

            if(nodeItem['invalid-installation']) {
                nodeItem.action = 'invalid-installation';
            }

			const filterTypes = new Set();
			this.filterList.forEach(filterItem => {
				const { value, hashMap } = filterItem;
				if (hashMap) {
					const hashData = hashMap[nodeItem.hash]
					if (hashData) {
						filterTypes.add(value);
						if (value === ShowMode.UPDATE) {
							nodeItem['update-state'] = "true";
						}
						if (value === ShowMode.MISSING) {
							nodeItem['missing-node'] = "true";
						}
					}
				} else {
					if (nodeItem.state === value) {
						filterTypes.add(value);
					}

					switch(nodeItem.state) {
						case "enabled":
							filterTypes.add("enabled");
						case "disabled":
							filterTypes.add("installed");
							break;
						case "not-installed":
							filterTypes.add("not-installed");
							break;
					}

					if(nodeItem.version != 'unknown') {
						filterTypes.add("cnr");
					}
					else {
						filterTypes.add("unknown");
					}

					if(nodeItem['update-state'] == 'true') {
						filterTypes.add("updatable");
					}

					if(nodeItem['import-fail']) {
						filterTypes.add("import-fail");
					}

					if(nodeItem['invalid-installation']) {
						filterTypes.add("invalid-installation");
					}
				}
			});

			nodeItem.filterTypes = Array.from(filterTypes);
		}

		this.renderGrid();

		this.hideLoading();

		await this.showReserved();
	}

	// ===========================================================================================

	showSelection(msg) {
		// Takes composed HTML (buttons included); ingredients are escaped in renderSelected.
		this.element.querySelector(".cn-manager-selection").innerHTML = msg;
	}

	showError(err) {
		this.showMessage(err, "red");
	}

	// Messages contain HTML: preserve server-escaped names and escape raw values at the caller.
	showMessage(msg, color) {
		const element = this.element.querySelector(".cn-manager-message");
		element.style.color = color || "";
		element.innerHTML = msg ?? "";
	}

	showStatus(msg, color) {
		const element = this.element.querySelector(".cn-manager-status");
		element.style.color = color || "";
		element.innerHTML = msg ?? "";
	}

	showLoading() {
		this.loading = true;
		this.setDisabled(true);
		if (this.grid) {
			this.grid.showLoading();
			this.grid.showMask({
				opacity: 0.05
			});
		}
	}

	hideLoading() {
		this.loading = false;
		this.setDisabled(false);
		if (this.grid) {
			this.grid.hideLoading();
			this.grid.hideMask();
		}
	}

	setDisabled(disabled) {
		const $close = this.element.querySelector(".cn-manager-close");
		const $restart = this.element.querySelector(".cn-manager-restart");
		const $stop = this.element.querySelector(".cn-manager-stop");

		const list = [
			".cn-manager-header input",
			".cn-manager-header select",
			".cn-manager-footer button",
			".cn-manager-selection button"
		].map(s => {
			return Array.from(this.element.querySelectorAll(s));
		})
		.flat()
		.filter(it => {
			return it !== $close && it !== $restart && it !== $stop;
		});
		
		list.forEach($elem => {
			if (disabled) {
				$elem.setAttribute("disabled", "disabled");
			} else {
				$elem.removeAttribute("disabled");
			}
		});

		Array.from(this.element.querySelectorAll(".cn-btn-loading")).forEach($elem => {
			$elem.classList.remove("cn-btn-loading");
		});

	}

	showRestart() {
		this.element.querySelector(".cn-manager-restart").style.display = "block";
		askAfterRestart();
	}

	anyReserved() {
		return Object.keys(this.reserved).length > 0;
	}

	reservationKey(item) {
		return item.version === "unknown" ? item.key : item.key.toLowerCase();
	}

	async showReserved() {
		const { data } = await fetchData('/v2/manager/reserved', { cache: "no-store" });
		if (!data) {
			return;
		}

		this.reserved = Object.assign(Object.create(null), data.reserved);
		for (const item of Object.values(this.custom_nodes ?? {})) {
			const action = this.reserved[this.reservationKey(item)];
			if (item.reserved?.kind !== action?.kind || item.reserved?.version !== action?.version) {
				item.reserved = action;
				const row = this.grid.getRowItemBy("hash", item.hash);
				if (row) {
					row.reserved = action;
					this.grid.updateCell(row, "action");
				}
			}
		}

		const listed = new Set(Object.values(this.custom_nodes ?? {}).map((item) => this.reservationKey(item)));
		this.element.querySelector(".cn-manager-reserved-unlisted").innerHTML = Object.entries(this.reserved)
			.filter(([key]) => key != COMFYUI_KEY && !listed.has(key))
			.map(([key, action]) => `<div class="cn-selected-buttons"><span>${sanitizeHTML(key)}</span><span class="cn-reserved">${sanitizeHTML(reservedLabel({ reserved: action }))}</span>`
				+ `<button class="cn-btn-cancel cm-ui-button" mode="cancel" data-key="${sanitizeHTML(key)}">Cancel</button></div>`)
			.join("");

		const restart = this.anyReserved();
		if (restart) {
			this.showRestart();
		}
		else {
			this.element.querySelector(".cn-manager-restart").style.display = "none";
		}
		this.element.querySelector(".cn-manager-reserved").textContent = restart ? RESERVED_MESSAGE : "";
		this.renderSelected();
	}

	async cancelRows(hashes) {
		await this.cancelReservations(hashes.map((hash) => {
			const item = this.grid.getRowItemBy("hash", hash);
			const key = this.reservationKey(item);
			return [key, textOfHTML(item.title ?? '') || key];
		}));
	}

	async cancelReservations(scheduled) {
		let canceled = true;
		for (const [id, title] of scheduled) {
			let res;
			try {
				res = await api.fetchApi('/v2/manager/reserved/cancel', {
					method: 'POST',
					headers: { 'Content-Type': 'application/json' },
					body: JSON.stringify({ id })
				});
			}
			catch (exception) {
				canceled = false;
				show_no_connection(exception);
				break;
			}
			if (res.status != 200 && res.status != 404) {
				canceled = false;
				show_message({ kind: "error", title: "Scheduled action not canceled", lists: [{ items: [{ name: title, reason: await failureReason(res) }] }] });
			}
		}
		await this.showReserved();
		if (canceled) {
			this.writeRowCount();
		}
	}

	showStop() {
		this.element.querySelector(".cn-manager-stop").style.display = "block";
	}

	hideStop() {
		this.element.querySelector(".cn-manager-stop").style.display = "none";
	}

	setFilter(filterValue) {
		let filter = "";
		const filterItem = this.getFilterItem(filterValue);
		if(filterItem) {
			filter = filterItem.value;
		}
		this.filter = filter;
		this.element.querySelector(".cn-manager-filter").value = filter;
	}

	setKeywords(keywords = "") {
		this.keywords = keywords;
		this.element.querySelector(".cn-manager-keywords").value = keywords;
	}

	show(show_mode) {
		this.element.style.display = "flex";
		this.element.focus();
		this.setFilter(show_mode);
		this.setKeywords("");
		this.showSelection("");
		this.showMessage("");
		this.loadData(show_mode);
	}

	close() {
		this.element.style.display = "none";
	}

	get isVisible() {
		return this.element?.style?.display !== "none";
	}
}