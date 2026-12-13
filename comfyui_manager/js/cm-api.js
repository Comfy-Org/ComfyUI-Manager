import { api } from "../../scripts/api.js";
import { sleep, customConfirm, customAlert, show_message, generateUUID, md5, failureReason, refusalReason, NOT_ALLOWED } from "./common.js";

// Enable a disabled nodepack as the Enable button of the Custom Nodes Manager does: find the pack
// in the node list, put it in the queue, and wait until the queue has reserved it for the restart.
// Returns { failure }, the reason, when the pack was not enabled, and otherwise { busy }: whether
// the queue still holds other work.
async function enableNodePack(target) {
	const list = await api.fetchApi(`/v2/customnode/getlist?mode=cache&skip_update=true`);
	if(list.status != 200) {
		return { failure: `The nodepack list could not be read: ${await failureReason(list)}` };
	}

	const { channel, node_packs } = await list.json();
	const key = Object.keys(node_packs).find((k) => {
		const pack = node_packs[k];
		return pack.state == 'disabled' && pack.files?.some((url) => target.files.includes(url));
	});
	if(key == undefined) {
		return { failure: 'No disabled nodepack with this address was found. Check it in the Custom Nodes Manager.' };
	}

	// Behind other work the pack would be enabled at some later time, after the wait below has ended.
	const status = await api.fetchApi('/v2/manager/queue/status');
	if((await status.json()).is_processing) {
		return { failure: 'Other tasks are running. Try again when they are done.' };
	}

	const batch_id = generateUUID();
	const ui_id = md5(key);  // the id of this pack's row in the Custom Nodes Manager

	// Once the batch is in the queue, 'all-done' without its report ends the wait: something else,
	// such as another tab, has emptied the queue.
	let listener, queued = false;
	const result = new Promise((resolve) => {
		listener = (event) => {
			const report = event.detail;
			if(report.status == 'batch-done' && report.batch_id == batch_id) {
				resolve(report);
			}
			else if(report.status == 'all-done' && queued) {
				resolve({ nodepack_result: {} });
			}
		};
	});

	// The queue may report the batch before the request below is answered.
	api.addEventListener("cm-queue-status", listener);
	try {
		const response = await api.fetchApi(`/v2/manager/queue/batch`, {
									method: 'POST',
									headers: { 'Content-Type': 'application/json' },
									body: JSON.stringify({
										batch_id,
										install: [{
											...node_packs[key],
											channel,
											mode: 'cache',
											ui_id,
											skip_post_install: true
										}]
									})
								});

		if(response.status != 200) {
			return { failure: await failureReason(response) };
		}

		const { failed, reasons = {} } = await response.json();
		if(failed.length > 0) {
			return { failure: refusalReason(reasons[failed[0]]) };
		}

		// A report that does not reach the page would leave the listener in place, and the batch,
		// run at some later time, would then restart ComfyUI unasked.
		queued = true;
		const report = await Promise.race([result, sleep(60000)]);
		if(report == undefined) {
			return { failure: 'The queue did not report the result. Check the nodepack in the Custom Nodes Manager.' };
		}

		const message = report.nodepack_result[ui_id] ?? 'The queue finished without this nodepack. Check the nodepack in the Custom Nodes Manager.';
		if(message != 'success') {
			return { failure: String(message) };
		}

		return { busy: report.remaining_batch_count > 1 };  // the count includes this batch
	}
	finally {
		api.removeEventListener("cm-queue-status", listener);
	}
}

async function tryInstallCustomNode(event) {
	const target = event.detail.target;

	let msg = '-= [ComfyUI Manager] extension installation request =-\n\n';
	msg += `The '${event.detail.sender}' extension requires the installation of the '${target.title}' extension. `;

	if(target.installed == 'Disabled') {
		msg += 'However, the extension is currently disabled. Would you like to enable it and reboot?'
	}
	else {
		msg += 'However, it seems that the extension is in an import-fail state or is not compatible with the current version. Please address this issue.';
	}

	msg += `\n\nRequest message:\n${event.detail.msg}`;

	// The server sends this request only for a nodepack that is installed: it is disabled, or it failed to load.
	if(target.installed != 'Disabled') {
		customAlert(msg);
		return;
	}

	const res = await customConfirm(msg);
	if(res) {
		const title = String(target.title);

		await sleep(300);
		show_message({ kind: "progress", title: "Enabling nodepack", text: `Scheduling the enable of '${title}'. ComfyUI restarts to carry it out.` });

		const { failure, busy } = await enableNodePack(target).catch((exception) => ({ failure: String(exception) }));
		if(failure != undefined) {
			show_message({ kind: "error", title: "Nodepack not enabled", lists: [{ items: [{ name: title, reason: failure }] }] });
			return false;
		}

		// A restart would cut off the work that was queued behind the pack.
		if(busy) {
			show_message({ kind: "done", title: "Enable scheduled", text: `The enable of '${title}' is scheduled. Other tasks are still running, so ComfyUI did not restart.`, hint: "Restart ComfyUI when they are done to carry it out." });
			return false;
		}

		let response;
		try {
			response = await api.fetchApi("/v2/manager/reboot", { method: 'POST', headers: { 'Content-Type': 'application/json' } });
		}
		catch(exception) {
			// The server restarts without answering.
		}

		if(response?.status == 403) {
			show_message(NOT_ALLOWED);
			return false;
		}

		await sleep(300);

		show_message({ kind: "progress", title: "Restarting ComfyUI", text: "This page reconnects when ComfyUI is back." });
	}
}

api.addEventListener("cm-api-try-install-customnode", tryInstallCustomNode);
