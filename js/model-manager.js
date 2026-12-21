import { app } from "../../scripts/app.js";
import { $el } from "../../scripts/ui.js";
import {
	manager_instance, rebootAPI,
	fetchData, md5, icons, show_message, customAlert, infoToast, showTerminal,
	storeColumnWidth, restoreColumnWidth, loadCss, formatSize, sizeToBytes,
	sanitizeHTML, textOfHTML, safeHref, getDialogTheme, failureOf, outcomeKind, NO_CONNECTION, show_no_connection
} from  "./common.js";
import { api } from "../../scripts/api.js";

// https://cenfun.github.io/turbogrid/api.html
import ManagerGrid from "./manager-grid.js";
import { buildGuiFrameCustomHeader,  createSettingsCombo } from "./comfyui-gui-builder.js";

loadCss("./model-manager.css");

const gridId = "model";

// Escape raw cells while preserving empty values.
const escapeCell = (value) => (value === null || value === undefined) ? value : sanitizeHTML(String(value));

// Escape option markup while comparing the original values.
const renderOptions = (list, current) => list.map(item => {
	const selected = item.value === current ? " selected" : "";
	return `<option value="${sanitizeHTML(String(item.value))}"${selected}>${sanitizeHTML(String(item.label))}</option>`;
}).join("");

const pageHtml = `
<div class="cmm-manager cmm-manager-dark">
	<div class="cmm-manager-grid"></div>
	<div class="cmm-manager-selection"></div>
	<div class="cmm-manager-message"></div>
	<div class="cmm-manager-footer">
		<button class="cmm-manager-refresh cm-ui-button">Refresh</button>
		<button class="cmm-manager-stop cm-ui-button">Stop</button>
		<div class="cmm-flex-auto"></div>
	</div>
</div>
`;

export class ModelManager {
	static instance = null;

	constructor(app, manager_dialog) {
		this.app = app;
		this.manager_dialog = manager_dialog;
		this.id = "cmm-manager";

		this.filter = '';
		this.type = '';
		this.base = '';
		this.keywords = '';

		// The installs of this page that the queue has not reported the end of.
		// Each has its button, the rows it waits for a result of, and whether
		// its requests were all sent.
		this.installs = [];

		this.init();

		api.addEventListener("cm-queue-status", this.onQueueStatus);
	}

	init() {
		const header = $el("div.cmm-manager-header", {}, [
			createSettingsCombo("Filter", $el("select.cmm-manager-filter")),
			createSettingsCombo("Type", $el("select.cmm-manager-type")),
			createSettingsCombo("Base", $el("select.cmm-manager-base")),
			$el("input.cmm-manager-keywords.cm-ui-input", { type: "search", placeholder: "Search" }),
			$el("div.cmm-manager-status"),
			$el("div.cmm-flex-auto")
		]);

		const frame = buildGuiFrameCustomHeader(
			'cmm-manager-dialog', // dialog id
			header, // custom header element
			pageHtml, // dialog content element
			this
		);	// send this so we can attach close functions

		this.element = frame;
		this.initFilter();
		this.bindEvents();
		this.initGrid();
	}

	initFilter() {
		
		this.filterList = [{
			label: "All",
			value: ""
		}, {
			label: "Installed",
			value: "installed"
		}, {
			label: "Not Installed",
			value: "not_installed"
		}, {
			label: "In Workflow",
			value: "in_workflow"
		}];

		this.typeList = [{
			label: "All",
			value: ""
		}];

		this.baseList = [{
			label: "All",
			value: ""
		}];

		this.updateFilter();
		
	}

	updateFilter() {
		const $filter  = this.element.querySelector(".cmm-manager-filter");
		$filter.innerHTML = renderOptions(this.filterList, this.filter);

		const $type  = this.element.querySelector(".cmm-manager-type");
		$type.innerHTML = renderOptions(this.typeList, this.type);

		const $base  = this.element.querySelector(".cmm-manager-base");
		$base.innerHTML = renderOptions(this.baseList, this.base);

	}

	bindEvents() {
		const eventsMap = {
			".cmm-manager-filter": {
				change: (e) => {
					this.filter = e.target.value;
					this.updateGrid();
				}
			},
			".cmm-manager-type": {
				change: (e) => {
					this.type = e.target.value;
					this.updateGrid();
				}
			},
			".cmm-manager-base": {
				change: (e) => {
					this.base = e.target.value;
					this.updateGrid();
				}
			},

			".cmm-manager-keywords": {
				input: (e) => {
					const keywords = `${e.target.value}`.trim();
					if (keywords !== this.keywords) {
						this.keywords = keywords;
						this.updateGrid();
					}
				},
				focus: (e) => e.target.select()
			},

			".cmm-manager-selection": {
				click: (e) => {
					const target = e.target;
					const mode = target.getAttribute("mode");
					if (mode === "install") {
						this.installModels(this.selectedModels, target);
					}
				}
			},

			".cmm-manager-refresh": {
				click: () => {
					app.refreshComboInNodes();
				}
			},

			".cmm-manager-stop": {
				click: () => {
					api.fetchApi('/manager/queue/reset', { method: 'POST', headers: { 'Content-Type': 'application/json' } });
					infoToast('Cancel', 'Remaining tasks will stop after completing the current task.');
				}
			},

			".cmm-manager-back": {
				click: (e) => {
				    this.close()
				    manager_instance.show();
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
		const container = this.element.querySelector(".cmm-manager-grid");
		const grid = new ManagerGrid(container);
		this.grid = grid;
		
		grid.bind('onUpdated', (e, d) => {

			this.showStatus(`${grid.viewRows.length.toLocaleString()} external models`);

        });

		grid.bind('onSelectChanged', (e, changes) => {
            this.renderSelected();
        });

		grid.bind("onColumnWidthChanged", (e, columnItem) => {
			storeColumnWidth(gridId, columnItem)
		});

		grid.bind('onClick', (e, d) => {
			const { rowItem } = d;
			const target = d.e.target;
			const mode = target.getAttribute("mode");
			if (mode === "install") {
				this.installModels([rowItem], target);
			}

        });

		grid.setOption({
			highlightKeywords: {
				textGenerator: (row, column) => ['name', 'description'].includes(column) ? row[column] : escapeCell(row[column])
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
				const autoHeightColumns = ['name', 'description'];
				return autoHeightColumns.includes(columnItem.id)
			},

			// updateGrid handler for filter and keywords
			rowFilter: (rowItem) => {

				const searchableColumns = ["name", "type", "base", "description", "filename", "save_path"];

				let shouldShown = grid.highlightKeywordsFilter(rowItem, searchableColumns, this.keywords);

				if (shouldShown) {
					if(this.filter == "installed" && rowItem.installed !== "True") {
						return false;
					}

					if(this.filter == "not_installed" && rowItem.installed !== "False") {
						return false;
					}

					if(this.filter == "in_workflow" && !app.graph._nodes.some(node => Array.isArray(node.widgets_values) && node.widgets_values.some(value => String(value).split(/[\\/]/).pop() === rowItem.filename))) {
						return false;
					}

					if(this.type && rowItem.type !== this.type) {
						return false;
					}

					if(this.base && rowItem.base !== this.base) {
						return false;
					}

				}

				return shouldShown;
			}
		});

	}

	renderGrid() {

		// update theme
		const theme = getDialogTheme(this.app);
		Array.from(this.element.classList).forEach(cn => {
			if (cn.startsWith("cmm-manager-")) {
				this.element.classList.remove(cn);
			}
		});
		this.element.classList.add(`cmm-manager-${theme}`);

		const options = {
			theme: theme === "light" ? "" : "dark"
		};

		const rows = this.modelList || [];

		const columns = [{
			id: 'id',
			name: 'ID',
			width: 50,
			align: 'center'
		}, {
			id: 'name',
			name: 'Name',
			width: 200,
			minWidth: 100,
			maxWidth: 500,
			classMap: 'cmm-node-name',
			formatter: function(name, rowItem, columnItem, cellNode) {
				// Names are server-escaped; raw references need URL and attribute handling.
				return `<a href="${safeHref(rowItem.reference)}" target="_blank" rel="noopener noreferrer"><b>${name}</b></a>`;
			}
		}, {
			id: 'installed',
			name: 'Install',
			width: 130,
			minWidth: 110,
			maxWidth: 200,
			sortable: false,
			align: 'center',
			formatter: (installed, rowItem, columnItem) => {
				if (rowItem.refresh) {
					return `<font color="red">Refresh Required</span>`;
				}
				if (installed === "True") {
					return `<div class="cmm-icon-passed">${icons.passed}</div>`;
				}
				return `<button class="cmm-btn-install cm-ui-button" mode="install">Install</button>`;
			}
		}, {
			id: 'url',
			name: '',
			width: 50,
			sortable: false,
			align: 'center',
			formatter: (url, rowItem, columnItem) => {
				return `<a class="cmm-btn-download" title="Download file" href="${safeHref(url)}" target="_blank" rel="noopener noreferrer">${icons.download}</a>`;
			}
		}, {
			id: 'size',
			name: 'Size',
			width: 100,
			formatter: (size) => {
				if (typeof size === "number") {
					return formatSize(size);
				}
				return size;
			}
		}, {
			id: 'type',
			name: 'Type',
			width: 100,
			formatter: escapeCell
		}, {
			id: 'base',
			name: 'Base',
			formatter: escapeCell
		}, {
			// Descriptions are formatted HTML from the server.
			id: 'description',
			name: 'Description',
			width: 400,
			maxWidth: 5000,
			classMap: 'cmm-node-desc'
		}, {
			id: "save_path",
			name: 'Save Path',
			width: 200,
			formatter: escapeCell
		}, {
			id: 'filename',
			name: 'Filename',
			width: 200,
			formatter: escapeCell
		}];

		restoreColumnWidth(gridId, columns);

		this.grid.setData({
			options,
			rows,
			columns
		});

		this.grid.render();
		
	}

	updateGrid() {
		if (this.grid) {
			this.grid.update();
		}
	}

	// ===========================================================================================

	renderSelected() {
		const selectedList = this.grid.getSelectedRows();
		if (!selectedList.length) {
			this.showSelection("");
			this.selectedModels = [];
			return;
		}

		this.selectedModels = selectedList;
		this.showSelection(`<span>Selected <b>${selectedList.length}</b> models <button class="cmm-btn-install cm-ui-button" mode="install">Install</button>`);
	}

	focusInstall(item) {
		const cellNode = this.grid.getCellNode(item, "installed");
		if (cellNode) {
			const cellBtn = cellNode.querySelector(`button[mode="install"]`);
			if (cellBtn) {
				cellBtn.classList.add("cmm-btn-loading");
				return true
			}
		}
	}

	async installModels(list, btn) {
		let install;

		try {
			let stats = await api.fetchApi('/manager/queue/status');

			stats = await stats.json();
			if(stats.is_processing) {
				customAlert(`[ComfyUI-Manager] There are already tasks in progress. Please try again after it is completed. (${stats.done_count}/${stats.total_count})`);
				return;
			}

			btn.classList.add("cmm-btn-loading");
			this.showError("");

			let needRefresh = false;
			let errorMsg = "";
			let failure;

			await api.fetchApi('/manager/queue/reset', { method: 'POST', headers: { 'Content-Type': 'application/json' } });

			// The queue reports to every page, and it can report a row of this
			// install while the requests for the others are still sent. So each
			// row is on record before its request.
			install = {btn: btn, targets: [], sent: false};
			this.installs.push(install);

			let refused;

			for (const item of list) {
				this.grid.scrollRowIntoView(item);
				install.targets.push(item);

				if (!this.focusInstall(item)) {
					this.grid.onNextUpdated(() => {
						this.focusInstall(item);
					});
				}

				// Model names are already escaped by the server.
				this.showStatus(`Install ${item.name} ...`);

				const data = item.originalData;
				data.ui_id = item.hash;

				const res = await api.fetchApi(`/manager/queue/install_model`, {
					method: 'POST',
					headers: { 'Content-Type': 'application/json' },
					body: JSON.stringify(data)
				});

				if (res.status != 200) {
					const { kind, reason } = await failureOf(res);
					failure = { name: textOfHTML(item.name), kind, reason };
					errorMsg = `'${item.name}': ${sanitizeHTML(failure.reason)}\n`;
					// The queue does not have the row it refused.
					install.targets = install.targets.filter((target) => target !== item);
					refused = item;
					break;
				}
			}

			// A queue that is at work can have reported every row by now.
			install.sent = true;
			this.endInstalls();

			if(errorMsg) {
				this.showError(errorMsg);
				show_message({ kind: failure.kind, title: "Model not installed", lists: [{ items: [failure] }] });

				// reset
				for(const item of [...install.targets, refused]) {
					this.grid.updateCell(item, "installed");
				}
			}
			else {
				await api.fetchApi('/manager/queue/start', { method: 'POST', headers: { 'Content-Type': 'application/json' } });
				// The queue can end before this request is answered.
				if(this.installs.includes(install)) {
					this.showStop();
				}
				showTerminal();
			}
		}
		catch(exception) {
			this.showError(NO_CONNECTION);
			show_no_connection(exception);
			this.element.querySelectorAll(".cmm-btn-loading").forEach(button => button.classList.remove("cmm-btn-loading"));

			// What was asked for before the connection failed is the queue's to report,
			// and it can have reported all of it by now.
			if(install) {
				install.sent = true;
				this.endInstalls();
			}
		}
	}

	// An install is over when its requests were sent and it waits for no row.
	endInstalls() {
		const over = this.installs.filter((install) => install.sent && install.targets.length == 0);
		if(over.length == 0) {
			return;
		}

		this.installs = this.installs.filter((install) => !over.includes(install));
		if(this.installs.length == 0) {
			this.hideStop();
			this.hideLoading();
		}

		over.forEach((install) => install.btn.classList.remove("cmm-btn-loading"));
	}

	async onQueueStatus(event) {
		let self = ModelManager.instance;

		if(event.detail.status == 'in_progress' && event.detail.ui_target == 'model_manager') {
			const hash = event.detail.target;

			// A report is of this page when an install of it waits for the row.
			if(!self.installs.some((install) => install.targets.some((item) => item.hash == hash))) {
				return;
			}

			for(const item of self.rowsOf(hash)) {
				item.refresh = true;
				self.grid.setRowSelected(item, false);
				item.selectable = false;
				self.grid.updateRow(item);
			}
		}
		else if(event.detail.status == 'done') {
			self.onQueueCompleted(event.detail);
		}
	}

	async onQueueCompleted(info) {
		let self = ModelManager.instance;

		// model_result is a dict (model hash -> outcome) of the whole queue;
		// the results of this page are those of the rows its installs wait for.
		const result = info.model_result ?? {};
		const waited = new Map(self.installs.flatMap((install) => install.targets).map((item) => [item.hash, textOfHTML(item.name)]));
		const outcomes = [...waited].filter(([hash]) => hash in result);

		for(const install of self.installs) {
			install.targets = install.targets.filter((item) => !(item.hash in result));
		}
		self.endInstalls();

		if(outcomes.length > 0) {
			let errorMsg = "";
			const failures = [];

			for(const [hash, name] of outcomes) {
				const v = result[hash];

				if(v != 'success') {
					errorMsg += sanitizeHTML(String(v)) + '\n';
					failures.push({ name, reason: String(v) });
					self.rowsOf(hash).forEach((item) => item.refresh = false);
				}

				self.rowsOf(hash).forEach((item) => self.grid.updateCell(item, "installed"));
			}

			const total = outcomes.length;
			if (errorMsg) {
				self.showError(errorMsg);
				const installed = total - failures.length;
				show_message({
					kind: outcomeKind(failures.length, total),
					title: failures.length > 1 ? "Models not installed" : "Model not installed",
					text: installed > 0 ? `${installed} of ${total} models were installed.` : undefined,
					lists: [{ items: failures }]
				});
			} else {
				self.showStatus(`Install ${outcomes.length} models successfully`);
			}

			if(failures.length < total) {
				self.showRefresh();
				self.showMessage(`To apply the installed model, please click the 'Refresh' button.`, "red")
			}

			infoToast('Tasks done', `[ComfyUI-Manager] All model downloading tasks in the queue have been completed.\n${info.done_count}/${info.total_count}`);
		}

		// A queue that ends without a row an install waits for, such as a
		// nodepack install or the install of another page, is not that
		// install's while tasks are left. With none left, the install is over
		// without a result of the row, as after a queue that was reset. An
		// install that still sends its requests has tasks to come.
		const sent = self.installs.filter((install) => install.sent);
		if(sent.length == 0) {
			return;
		}

		const stats = await (await api.fetchApi('/manager/queue/status')).json();
		if(stats.total_count > stats.done_count) {
			return;
		}

		// A later queue can have reported rows while the server was asked: these are left.
		const left = sent.flatMap((install) => install.targets);
		sent.forEach((install) => install.targets = []);
		self.endInstalls();

		for(const item of left) {
			self.rowsOf(item.hash).forEach((row) => self.grid.updateCell(row, "installed"));
		}
	}

	// The rows of the list as it is shown now: the list is read again each time the dialog is shown.
	rowsOf(hash) {
		return this.modelList.filter((item) => item.hash == hash);
	}

	getModelList(models) {
		const typeMap = new Map();
		const baseMap = new Map();

		models.forEach((item, i) => {
			const { type, base, installed } = item;
			item.originalData = JSON.parse(JSON.stringify(item));
			item.size = sizeToBytes(item.size);
			item.hash = md5(JSON.stringify([item.url, type, item.save_path, item.filename]));
			item.id = i + 1;

			if (installed === "True") {
				item.selectable = false;
			}

			typeMap.set(type, type);
			baseMap.set(base, base);

		});

		const typeList = [];
		typeMap.forEach(type => {
			typeList.push({
				label: type,
				value: type
			});
		});
		typeList.sort((a,b)=> {
			const au = a.label.toUpperCase();
        	const bu = b.label.toUpperCase();
        	if (au !== bu) {
            	return au > bu ? 1 : -1;
			}
			return 0;
		});
		this.typeList = [{
			label: "All",
			value: ""
		}].concat(typeList);


		const baseList = [];
		baseMap.forEach(base => {
			baseList.push({
				label: base,
				value: base
			});
		});
		baseList.sort((a,b)=> {
			const au = a.label.toUpperCase();
        	const bu = b.label.toUpperCase();
        	if (au !== bu) {
            	return au > bu ? 1 : -1;
			}
			return 0;
		});
		this.baseList = [{
			label: "All",
			value: ""
		}].concat(baseList);

		return models;
	}

	// ===========================================================================================

	async loadData() {

		this.showLoading();

		this.showStatus(`Loading external model list ...`);

		const mode = manager_instance.datasrc_combo.value;

		const res = await fetchData(`/externalmodel/getlist?mode=${mode}`);
		if (res.error) {
			this.showError("Failed to get external model list.");
			this.hideLoading();
			return
		}
		
		const { models } = res.data;

		this.modelList = this.getModelList(models);

		this.updateFilter();
		
		this.renderGrid();

		this.hideLoading();
		
	}

	// ===========================================================================================

	// Messages accept HTML; see createUIStateManager in common.js.
	showSelection(msg) {
		this.element.querySelector(".cmm-manager-selection").innerHTML = msg;
	}

	showError(err) {
		this.showMessage(err, "red");
	}

	showMessage(msg, color) {
		if (color) {
			msg = `<font color="${color}">${msg}</font>`;
		}
		this.element.querySelector(".cmm-manager-message").innerHTML = msg;
	}

	showStatus(msg, color) {
		if (color) {
			msg = `<font color="${color}">${msg}</font>`;
		}
		this.element.querySelector(".cmm-manager-status").innerHTML = msg;
	}

	showLoading() {
//		this.setDisabled(true);
		if (this.grid) {
			this.grid.showLoading();
			this.grid.showMask({
				opacity: 0.05
			});
		}
	}

	hideLoading() {
//		this.setDisabled(false);
		if (this.grid) {
			this.grid.hideLoading();
			this.grid.hideMask();
		}
	}

	setDisabled(disabled) {
		const $close = this.element.querySelector(".cmm-manager-close");
		const $refresh = this.element.querySelector(".cmm-manager-refresh");
		const $stop = this.element.querySelector(".cmm-manager-stop");

		const list = [
			".cmm-manager-header input",
			".cmm-manager-header select",
			".cmm-manager-footer button",
			".cmm-manager-selection button"
		].map(s => {
			return Array.from(this.element.querySelectorAll(s));
		})
		.flat()
		.filter(it => {
			return it !== $close && it !== $refresh && it !== $stop;
		});
		
		list.forEach($elem => {
			if (disabled) {
				$elem.setAttribute("disabled", "disabled");
			} else {
				$elem.removeAttribute("disabled");
			}
		});

		Array.from(this.element.querySelectorAll(".cmm-btn-loading")).forEach($elem => {
			$elem.classList.remove("cmm-btn-loading");
		});

	}

	showRefresh() {
		this.element.querySelector(".cmm-manager-refresh").style.display = "block";
	}

	showStop() {
		this.element.querySelector(".cmm-manager-stop").style.display = "block";
	}

	hideStop() {
		this.element.querySelector(".cmm-manager-stop").style.display = "none";
	}

	setKeywords(keywords = "") {
		this.keywords = keywords;
		this.element.querySelector(".cmm-manager-keywords").value = keywords;
	}

	show() {
		this.element.style.display = "flex";
		this.setKeywords("");
		this.showSelection("");
		this.showMessage("");
		this.loadData();
	}

	close() {
		this.element.style.display = "none";
	}
}
