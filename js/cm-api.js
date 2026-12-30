import { api } from "../../scripts/api.js";
import { managerFetch, NotLoggedIn, show_no_connection, sleep, handle403Response, show_message, md5, failureOf, exceptionReason, askAfterRestart } from "./common.js";

// Enable a disabled nodepack as the Enable button of the Custom Nodes Manager does: find the pack
// in the node list, put it in the queue, and wait until the queue has finished it.
// Returns undefined when the pack was enabled, or the kind and the reason of the failure when it was not.
async function enableNodePack(target) {
	const list = await managerFetch(`/customnode/getlist?mode=cache&skip_update=true`, {}, "Enable nodepack");
	if(list.status != 200) {
		const { kind, reason } = await failureOf(list);
		return { kind, reason: `The nodepack list could not be read: ${reason}` };
	}

	const { channel, node_packs } = await list.json();
	const key = Object.keys(node_packs).find((k) => {
		const pack = node_packs[k];
		return pack.state == 'disabled' && pack.files?.some((url) => target.files.includes(url));
	});
	if(key == undefined) {
		return { kind: "error", reason: "No disabled nodepack with this address was found. Check it in the Custom Nodes Manager." };
	}

	const ui_id = md5(key);  // the id of this pack's row in the Custom Nodes Manager

	const status = await managerFetch('/manager/queue/status', {}, "Enable nodepack");
	if((await status.json()).is_processing) {
		return { kind: "error", reason: "Other tasks are running. Try again when they are done." };
	}

	// Once the queue is started its next report ends the wait; it is without the pack when
	// something else has emptied the queue.
	let listener, started = false;
	const result = new Promise((resolve) => {
		listener = (event) => {
			if(event.detail.status != 'done') {
				return;
			}

			if(ui_id in event.detail.nodepack_result) {
				resolve(event.detail.nodepack_result[ui_id]);
			}
			else if(started) {
				resolve('The queue finished without this nodepack. Try again.');
			}
		};
	});

	// A nodepack from the registry is enabled while the install request is handled, and reported then.
	api.addEventListener("cm-queue-status", listener);
	try {
		await managerFetch('/manager/queue/reset', { method: 'POST', headers: { 'Content-Type': 'application/json' } }, "Enable nodepack");

		const response = await managerFetch(`/manager/queue/install`, {
									method: 'POST',
									headers: { 'Content-Type': 'application/json' },
									body: JSON.stringify({
										...node_packs[key],
										channel,
										mode: 'cache',
										ui_id,
										skip_post_install: true
									})
								}, "Enable nodepack");

		if(response.status != 200) {
			return await failureOf(response);
		}

		started = true;
		await managerFetch('/manager/queue/start', { method: 'POST', headers: { 'Content-Type': 'application/json' } }, "Enable nodepack");

		// A report that does not reach the page would leave the listener in place, and a later report
		// for the same row, such as its Disable, would then restart ComfyUI unasked.
		const message = await Promise.race([result, sleep(60000).then(() =>
			'The queue did not report the result. Check the nodepack in the Custom Nodes Manager.')]);
		if(message != 'success') {
			return { kind: "error", reason: String(message) };
		}
	}
	finally {
		api.removeEventListener("cm-queue-status", listener);
	}
}

async function tryInstallCustomNode(event) {
	const target = event.detail.target;
	const { sender, msg } = event.detail;
	const says = msg ? `\n'${sender}' says: ${msg}` : "";

	// The server sends this request only for a nodepack that is installed: it is disabled, or it is enabled and does not work.
	if(target.installed != 'Disabled') {
		show_message({ kind: "warning", title: "Nodepack not working", text: `'${sender}' needs the nodepack '${target.title}'. It is installed and enabled, so it may have failed to load, or it does not fit this version of ComfyUI.${says}`, hint: "Look for IMPORT FAILED on its row in the Custom Nodes Manager." });
		return;
	}

	const agreed = await show_message({ kind: "info", title: "Enable nodepack?", text: `'${sender}' needs the nodepack '${target.title}', which is disabled.${says}`, hint: "ComfyUI restarts after it is enabled.", confirm: "Enable and restart" });
	if(agreed) {
		const title = String(target.title);

		show_message({ kind: "progress", title: "Enabling nodepack", text: `Enabling '${title}'. ComfyUI restarts when it is done.` });

		const failure = await enableNodePack(target).catch((exception) => ({ kind: "error", reason: exceptionReason(exception) }));
		if(failure != undefined) {
			show_message({ kind: failure.kind, title: "Nodepack not enabled", lists: [{ items: [{ name: title, reason: failure.reason }] }] });
			return false;
		}

		// The nodepack is enabled and waits for a restart, whoever restarts ComfyUI. That restart is also the one
		// that an earlier install or update waits for: the page is asked once, with this message.
		// The restart is requested after the start was read: ComfyUI answers nothing once it restarts.
		await askAfterRestart(async () => {
			if(await show_message({ kind: "done", title: "Nodepack enabled", text: `'${title}' is enabled, and ComfyUI is back.`, hint: "Reload this page to load what it adds to the page.", confirm: "Reload" })) {
				window.location.reload();
			}
		});

		let response;
		try {
			response = await managerFetch("/manager/reboot", { method: 'POST', headers: { 'Content-Type': 'application/json' } }, "Restart");
		}
		catch(exception) {
			if(exception instanceof NotLoggedIn) {
				show_no_connection(exception);
				return false;
			}
			// The server restarts without answering.
		}

		if(response?.status == 403) {
			await handle403Response(response);
			return false;
		}

		await sleep(300);

		show_message({ kind: "progress", title: "Restarting ComfyUI", text: "This page reconnects when ComfyUI is back." });
	}
}

api.addEventListener("cm-api-try-install-customnode", tryInstallCustomNode);
