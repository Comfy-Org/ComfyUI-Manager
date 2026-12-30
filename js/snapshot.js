import { api } from "../../scripts/api.js"
import { ComfyDialog, $el } from "../../scripts/ui.js";
import { manager_instance, managerFetch, show_message, handle403Response, failureReason, exceptionReason, loadCss, sanitizeHTML } from  "./common.js";
import { buildGuiFrame } from "./comfyui-gui-builder.js";

loadCss("./snapshot.css");

async function restore_snapshot(target) {
	if(SnapshotManager.instance) {
		SnapshotManager.instance.startAction();
		try {
			const response = await managerFetch('/snapshot/restore', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ target: target }), cache: "no-store" }, "Snapshot Manager");

			if(response.status == 403) {
				await handle403Response(response);
				return false;
			}

			if(!response.ok) {
				show_message({ kind: "error", title: "Snapshot not restored", lists: [{ items: [{ name: target, reason: await failureReason(response) }] }] });
				return false;
			}

			show_message({ kind: "done", title: "Snapshot restore scheduled", text: "The snapshot is restored when ComfyUI starts again.", lists: [{ items: [target] }], restart: "Restart ComfyUI to restore it." });
			return true;
		}
		catch(exception) {
			show_message({ kind: "error", title: "Snapshot not restored", lists: [{ items: [{ name: target, reason: exceptionReason(exception) }] }] });
			return false;
		}
		finally {
			await SnapshotManager.instance.readAgain();
		}
	}
}

async function remove_snapshot(target) {
	if(SnapshotManager.instance) {
		SnapshotManager.instance.startAction();
		let removed = false;
		try {
			const response = await managerFetch('/snapshot/remove', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ target: target }), cache: "no-store" }, "Snapshot Manager");

			if(response.status == 403) {
				await handle403Response(response);
				return false;
			}

			if(!response.ok) {
				show_message({ kind: "error", title: "Snapshot not removed", lists: [{ items: [{ name: target, reason: await failureReason(response) }] }] });
				return false;
			}

			removed = true;
			return true;
		}
		catch(exception) {
			show_message({ kind: "error", title: "Snapshot not removed", lists: [{ items: [{ name: target, reason: exceptionReason(exception) }] }] });
			return false;
		}
		finally {
			const reason = await SnapshotManager.instance.readAgain();
			if(reason && removed) {
				SnapshotManager.instance.doneWithoutList("Snapshot removed", reason, [{ items: [target] }]);
			}
		}
	}
}

async function save_current_snapshot() {
	SnapshotManager.instance.startAction();
	let reason = null;
	try {
		const response = await managerFetch('/snapshot/save', { method: 'POST', headers: { 'Content-Type': 'application/json' }, cache: "no-store" }, "Snapshot Manager");
		if(!response.ok) {
			reason = await failureReason(response);
		}
	}
	catch(exception) {
		reason = exceptionReason(exception);
	}

	if(reason) {
		show_message({ kind: "error", title: "Snapshot not saved", detail: reason });
		SnapshotManager.instance.updateMessage("<BR>");
		await SnapshotManager.instance.readAgain();
	}
	else {
		const reason = await SnapshotManager.instance.readAgain();
		if(reason) {
			SnapshotManager.instance.doneWithoutList("Snapshot saved", reason);
		}
		else if(SnapshotManager.instance.opening) {
			SnapshotManager.instance.updateMessage("<BR>Current snapshot saved.");
		}
	}
}

// The snapshots that the server lists, or the reason why the list cannot be read.
async function getSnapshotList(action_label) {
	try {
		const response = await (action_label ? managerFetch(`/snapshot/getlist`, {}, action_label) : api.fetchApi(`/snapshot/getlist`));
		if(!response.ok) {
			return { reason: await failureReason(response) };
		}
		return await response.json();
	}
	catch(exception) {
		return { reason: exceptionReason(exception) };
	}
}

export class SnapshotManager extends ComfyDialog {
	static instance = null;

	restore_buttons = [];
	message_box = null;
	data = null;

	// The opening that is on the page, or null while the page is closed. The read of the list at an opening is of that opening:
	// after a close, what it finds is not shown.
	opening = null;

	// An action is of the page and not of an opening: it goes on over a close, from its click until the list is read again, and no
	// other one starts before it is done.
	acting = false;

	content = $el("div.snapshot-manager");

	clear() {
		this.restore_buttons = [];
		this.message_box = null;
		this.data = null;
	}

	constructor(app, manager_dialog) {
		super();
		// this.manager_dialog = manager_dialog;
		this.search_keyword = '';

		const frame = buildGuiFrame(
			'snapshot-manager-dialog', // dialog id
			'Snapshot Manager', // title
			'i.mdi.mdi-puzzle', // icon class
			this.content, // dialog content element
			this
		);	// send this so we can attach close functions

		this.element = frame;
	}

	async remove_item() {
		caller.disableButtons();

		await caller.invalidateControl();
	}

	createControls() {
		return [
			$el("button.cm-ui-button", {
				type: "button",
				textContent: "Close",
				onclick: () => { this.close(); }
				})
		];
	}

	startRestore(target) {
		const self = SnapshotManager.instance;

		self.updateMessage(`<BR><font color="green">Restore snapshot '${sanitizeHTML(target.name)}'</font>`);

		for(let i in self.restore_buttons) {
			self.restore_buttons[i].disabled = true;
			self.restore_buttons[i].style.backgroundColor = 'gray';
		}
	}

	// The page does one thing at a time: its buttons are off from a click until the list is shown again.
	setBusy(busy) {
		for(const button of this.content.querySelectorAll("button")) {
			button.disabled = busy;
		}
	}

	startAction() {
		this.acting = true;
		this.setBusy(true);
	}

	// The request of the action is answered, and the action may have changed the list. It ends with the list read again, and the reason
	// is returned when it cannot be read.
	async readAgain() {
		const reason = await this.invalidateControl();
		this.acting = false;
		return reason;
	}

	// Reads the list as the server has it now, and shows it on the page that is open when it is answered.
	async invalidateControl() {
		const list = await getSnapshotList();
		if(this.opening) {
			return await this.showList(list);
		}
	}

	// When the list could not be read, the page keeps what it shows, and the reason is returned.
	async showList({ items, reason }) {
		if(reason) {
			this.setBusy(false);
			return reason;
		}
		this.clear();
		this.data = items;

		while (this.content.children.length) {
			this.content.removeChild(this.content.children[0]);
		}

		await this.createGrid();
		await this.createBottomControls();
	}

	updateMessage(msg) {
		this.message_box.innerHTML = msg;
	}

	async createGrid(models_json) {
		var grid = document.createElement('table');
		grid.setAttribute('id', 'snapshot-list-grid');

		var thead = document.createElement('thead');
		var tbody = document.createElement('tbody');

		var headerRow = document.createElement('tr');
		thead.style.position = "sticky";
		thead.style.top = "0px";
		thead.style.borderCollapse = "collapse";
		thead.style.tableLayout = "fixed";

		var header1 = document.createElement('th');
		header1.innerHTML = '&nbsp;&nbsp;ID&nbsp;&nbsp;';
		header1.style.width = "20px";
		var header2 = document.createElement('th');
		header2.innerHTML = 'Datetime';
		header2.style.width = "100%";
		var header_button = document.createElement('th');
		header_button.innerHTML = 'Action';
		header_button.style.width = "100px";

		thead.appendChild(headerRow);
		headerRow.appendChild(header1);
		headerRow.appendChild(header2);
		headerRow.appendChild(header_button);

		headerRow.style.backgroundColor = "Black";
		headerRow.style.color = "White";
		headerRow.style.textAlign = "center";
		headerRow.style.width = "100%";
		headerRow.style.padding = "0";

		grid.appendChild(thead);
		grid.appendChild(tbody);

		this.grid_rows = {};

		if(this.data)
			for (var i = 0; i < this.data.length; i++) {
				const data = this.data[i];
				var dataRow = document.createElement('tr');
				var data1 = document.createElement('td');
				data1.style.textAlign = "center";
				data1.innerHTML = i+1;
				var data2 = document.createElement('td');
				data2.innerHTML = `&nbsp;${sanitizeHTML(data)}`;
				var data_button = document.createElement('td');
				data_button.style.textAlign = "center";
				data_button.className = "data-btns";

				var restoreBtn = document.createElement('button');
				restoreBtn.className = "snapshot-restore-btn cm-ui-button";
				restoreBtn.innerHTML = 'Restore';
				restoreBtn.style.width = "100px";

				restoreBtn.addEventListener('click', function() {
					restore_snapshot(data);
				});

				var removeBtn = document.createElement('button');
				removeBtn.className = "snapshot-remove-btn cm-ui-button";
				removeBtn.innerHTML = 'Remove';
				removeBtn.style.width = "100px";

				removeBtn.addEventListener('click', function() {
					remove_snapshot(data);
				});

				data_button.appendChild(restoreBtn);
				data_button.appendChild(removeBtn);

				dataRow.style.backgroundColor = "var(--bg-color)";
				dataRow.style.color = "var(--fg-color)";
				dataRow.style.textAlign = "left";

				dataRow.appendChild(data1);
				dataRow.appendChild(data2);
				dataRow.appendChild(data_button);
				tbody.appendChild(dataRow);

				this.grid_rows[i] = {data:data, control:dataRow};
			}

		let self = this;
		const panel = document.createElement('div');
		panel.style.width = "100%";
		panel.style.height = "100%";
		panel.appendChild(grid);

		function handleResize() {
		  const parentHeight = self.element.clientHeight;
		  const gridHeight = parentHeight - 200;

		//   grid.style.height = gridHeight + "px";
		}
		window.addEventListener("resize", handleResize);

		grid.style.position = "relative";
		grid.style.display = "inline-block";
		grid.style.width = "100%";
		grid.style.height = "100%";
		grid.style.overflowY = "scroll";

		this.content.appendChild(panel);

		handleResize();
	}

	async createBottomControls() {
		var save_button = document.createElement("button");
		save_button.className = "cm-ui-button";
		save_button.innerHTML = "Save snapshot";
		save_button.onclick = () => { save_current_snapshot(); }
		save_button.style.horizontalAlign = "right";
		save_button.style.width = "170px";

		this.message_box = $el('div', {id:'custom-download-message'}, [$el('br'), '']);
		this.message_box.style.height = '60px';
		this.message_box.style.verticalAlign = 'middle';

		const footer = $el("div.snapshot-footer");
		const spacer = $el("div.cn-flex-auto");
		footer.appendChild(spacer);
		footer.appendChild(save_button);

		this.content.appendChild(this.message_box);
		this.content.appendChild(footer);
	}

	async show() {
		this.element.style.display = "flex";
		this.element.style.zIndex = 1099;
		const opening = this.opening = {};
		this.setBusy(true);
		// An action that is not done reads the list when it is, and the buttons stay off until then.
		if(this.acting) {
			return;
		}
		const list = await getSnapshotList("Snapshot Manager");
		if(opening != this.opening) {
			return;
		}
		const reason = await this.showList(list);
		if(reason) {
			this.close();
			show_message({ kind: "error", title: "Snapshot list not loaded", detail: reason });
		}
	}

	close() {
		this.opening = null;
		super.close();
	}

	// An action was done and the list cannot be read as the action left it. A list that is out of date does not stay open.
	doneWithoutList(title, reason, lists) {
		this.close();
		show_message({ kind: "warning", title, text: "The list of snapshots could not be read again, so the Snapshot Manager was closed.", lists, detail: reason });
	}
}
