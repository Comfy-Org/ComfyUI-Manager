import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import { $el, ComfyDialog } from "../../scripts/ui.js";
import { getBestPosition, getPositionStyle, getRect } from './popover-helper.js';
import { buildGuiFrame } from "./comfyui-gui-builder.js";
export { loadCss } from "./css-loader.js";


function internalCustomConfirm(message, confirmMessage, cancelMessage) {
	return new Promise((resolve) => {
		// transparent bg
		const modalOverlay = document.createElement('div');
		modalOverlay.style.position = 'fixed';
		modalOverlay.style.top = 0;
		modalOverlay.style.left = 0;
		modalOverlay.style.width = '100%';
		modalOverlay.style.height = '100%';
		modalOverlay.style.backgroundColor = 'rgba(0, 0, 0, 0.8)';
		modalOverlay.style.display = 'flex';
		modalOverlay.style.alignItems = 'center';
		modalOverlay.style.justifyContent = 'center';
		modalOverlay.style.zIndex = '1101';

		// Modal window container (dark bg)
		const modalDialog = document.createElement('div');
		modalDialog.style.backgroundColor = '#333';
		modalDialog.style.padding = '20px';
		modalDialog.style.borderRadius = '4px';
		modalDialog.style.maxWidth = '400px';
		modalDialog.style.width = '80%';
		modalDialog.style.boxShadow = '0 2px 8px rgba(0, 0, 0, 0.5)';
		modalDialog.style.color = '#fff';

		// Display message
		const modalMessage = document.createElement('p');
		modalMessage.textContent = message;
		modalMessage.style.margin = '0';
		modalMessage.style.padding = '0 0 20px';
		modalMessage.style.wordBreak = 'keep-all';

		// Button container
		const modalButtons = document.createElement('div');
		modalButtons.style.display = 'flex';
		modalButtons.style.justifyContent = 'flex-end';

		// Confirm button (green)
		const confirmButton = document.createElement('button');
		if(confirmMessage)
			confirmButton.textContent = confirmMessage;
		else
			confirmButton.textContent = 'Confirm';
		confirmButton.style.marginLeft = '10px';
		confirmButton.style.backgroundColor = '#28a745'; // green
		confirmButton.style.color = '#fff';
		confirmButton.style.border = 'none';
		confirmButton.style.padding = '6px 12px';
		confirmButton.style.borderRadius = '4px';
		confirmButton.style.cursor = 'pointer';
		confirmButton.style.fontWeight = 'bold';

		// Cancel button (red)
		const cancelButton = document.createElement('button');
		if(cancelMessage)
			cancelButton.textContent = cancelMessage;
		else
			cancelButton.textContent = 'Cancel';

		cancelButton.style.marginLeft = '10px';
		cancelButton.style.backgroundColor = '#dc3545'; // red
		cancelButton.style.color = '#fff';
		cancelButton.style.border = 'none';
		cancelButton.style.padding = '6px 12px';
		cancelButton.style.borderRadius = '4px';
		cancelButton.style.cursor = 'pointer';
		cancelButton.style.fontWeight = 'bold';

		const closeModal = () => {
			document.body.removeChild(modalOverlay);
		};

		confirmButton.addEventListener('click', () => {
			closeModal();
			resolve(true);
		});

		cancelButton.addEventListener('click', () => {
			closeModal();
			resolve(false);
		});

		modalButtons.appendChild(confirmButton);
		modalButtons.appendChild(cancelButton);
		modalDialog.appendChild(modalMessage);
		modalDialog.appendChild(modalButtons);
		modalOverlay.appendChild(modalDialog);
		document.body.appendChild(modalOverlay);
	});
}

const MESSAGE_ICONS = {
	error: "mdi-alert-circle-outline",
	warning: "mdi-alert-outline",
	done: "mdi-check-circle-outline",
	info: "mdi-information-outline",
	progress: "mdi-loading",
};

let close_message = () => {};

// With `confirm`, the message is a question: its buttons are Cancel and one named by `confirm`, and it
// returns a promise that is true for that one and false for any other way the message goes.
// A question takes the keys: the focus goes to Cancel and stays in the message, Tab goes round its buttons,
// and Escape pressed in the message answers no.
// A message that asks nothing returns nothing and leaves the focus where it is.
// A message that goes gives the focus back to where it was, unless something outside it has the focus by then.
export function show_message({ title, kind = "info", text, lists = [], detail, hint, restart, confirm }) {
	close_message();

	const body = [];
	if(text) {
		body.push(...text.split("\n").map((line) => $el("p", { textContent: line })));
	}
	for(const { heading, kind: listKind = kind, items } of lists) {
		body.push($el(`section.cm-message-list.cm-message-${listKind}`, [
			heading ? $el("h3", [$el("span", { textContent: heading }), $el("span.cm-message-count", { textContent: items.length })]) : "",
			$el("ul", items.map((item) => {
				const { name, url, reason } = typeof item == "object" ? item : { name: item };
				const href = url ? sanitizeUrl(url) : "#";
				return $el("li", [
					href != "#" ? $el("a", { href, target: "_blank", rel: "noopener noreferrer", textContent: name }) : $el("span", { textContent: name }),
					reason ? $el("div.cm-message-reason", { textContent: reason }) : ""
				]);
			}))
		]));
	}
	if(detail) {
		const lines = detail.trimEnd().split("\n");
		const icon = $el("i.mdi.mdi-content-copy", { ariaHidden: "true" });
		const copy = $el("button.cm-ui-button.cm-message-copy", { type: "button", title: "Copy", ariaLabel: "Copy" }, [icon]);
		copy.onclick = async () => {
			if(await copyText(detail)) {
				icon.className = "mdi mdi-check";
				setTimeout(() => icon.className = "mdi mdi-content-copy", 1500);
			}
		};
		const block = $el("div.cm-message-from-end", [$el("pre", { textContent: lines.join("\n") })]);
		body.push($el("div.cm-message-detail", lines.length > 1
			? [$el("div.cm-message-detail-head", [$el("div.cm-message-last-line", { textContent: lines.at(-1).trim() }), copy]), block]
			: [$el("div.cm-message-detail-line", [block, copy])]));
	}
	if(hint) {
		body.push($el("p.cm-message-hint", [$el("i.mdi.mdi-information-outline", { ariaHidden: "true" }), $el("span", { textContent: hint })]));
	}

	let answer = () => {};
	const answered = confirm && new Promise((resolve) => answer = resolve);
	const focused = document.activeElement;
	const close = () => {
		if(frame.contains(document.activeElement) || document.activeElement == document.body) {
			focused?.focus();
		}
		frame.remove();
		answer(false);
	};
	close_message = close;
	const footer = [];
	if(restart) {
		askAfterRestart();
		const reboot = async () => {
			if(await rebootAPI()) {
				close();
				manager_instance.close();
			}
		};
		footer.push(
			$el("span.cm-message-restart", { textContent: restart }),
			$el("button.cm-ui-button.cm-message-secondary", { type: "button", textContent: "Close", onclick: close }),
			$el("button.cm-ui-button.cm-message-primary", { type: "button", onclick: reboot }, [$el("i.mdi.mdi-restart", { ariaHidden: "true" }), $el("span", { textContent: "Restart" })])
		);
	}
	else if(confirm) {
		const agree = () => {
			answer(true);
			close();
		};
		footer.push(
			$el("button.cm-ui-button.cm-message-secondary", { type: "button", textContent: "Cancel", onclick: close }),
			$el("button.cm-ui-button.cm-message-primary", { type: "button", textContent: confirm, onclick: agree })
		);
	}
	else {
		footer.push($el(kind == "progress" ? "button.cm-ui-button.cm-message-secondary" : "button.cm-ui-button.cm-message-primary", { type: "button", textContent: "Close", onclick: close }));
	}

	const frame = buildGuiFrame(
		"cm-message-dialog",
		title,
		`i.mdi.${MESSAGE_ICONS[kind]}.cm-message-icon`,
		[body.length ? $el("div.cm-message-body", body) : "", $el("div.cm-message-footer", footer)],
		{ close }
	);
	frame.style.zIndex = 1100;
	frame.firstChild.classList.add(`cm-message-${kind}`);
	if(detail?.trimEnd().includes("\n")) {
		frame.firstChild.classList.add("cm-message-wide");
	}
	if(confirm) {
		const box = frame.firstChild;
		// A click on the text of the question leaves the focus in the question.
		box.tabIndex = -1;
		frame.addEventListener("keydown", (event) => {
			if(event.key == "Escape") {
				close();
			}
			else if(event.key == "Tab") {
				const buttons = [...box.querySelectorAll("button")];
				const [last, next] = event.shiftKey ? [buttons[0], buttons.at(-1)] : [buttons.at(-1), buttons[0]];
				if(document.activeElement == last || event.shiftKey && document.activeElement == box) {
					event.preventDefault();
					next.focus();
				}
			}
		});
		footer[0].focus();
	}
	return answered;
}

export const NO_CONNECTION = "No connection to ComfyUI";

// For a request of a click that got no answer: ComfyUI is stopped, or this page cannot reach it.
export function show_no_connection(exception) {
	show_message({ kind: "error", title: NO_CONNECTION, text: "ComfyUI does not answer, so this cannot be done now.", hint: "Check that ComfyUI is running, then try again.", detail: exception.message });
}

const REFUSED_BY = {
	comfyui_outdated: { kind: "error", title: "ComfyUI is outdated", reason: "Update ComfyUI to use the Manager." },
	security_level: { kind: "warning", reason: "The security level of the Manager does not allow this action.", hint: "security_level in config.ini of the Manager decides what is allowed." },
	allow_git_url_install: flagRefusal("Install via Git URL", "allow_git_url_install"),
	allow_pip_install: flagRefusal("Install PIP packages", "allow_pip_install"),
};

export async function failureOf(res) {
	const type = res.headers.get('Content-Type') || '';
	if(res.status == 403 && type.startsWith('application/json')) {
		const refusal = (await res.json().catch(() => null))?.error;
		if(Object.hasOwn(REFUSED_BY, refusal)) {
			return REFUSED_BY[refusal];
		}
	}
	const text = type.startsWith('text/plain') ? await res.text().catch(() => '') : '';
	return { kind: "error", reason: text || `HTTP ${res.status} ${res.statusText}`.trim() };
}

export async function failureReason(res) {
	return (await failureOf(res)).reason;
}

export async function handle403Response(res) {
	const { reason, ...refusal } = await failureOf(res);
	show_message({ title: "Not allowed", text: reason, ...refusal });
}

export function outcomeKind(failed, total) {
	return failed == 0 ? "done" : failed < total ? "warning" : "error";
}

function flagRefusal(feature, flag) {
	return {
		kind: "warning",
		title: `${feature} is turned off`,
		reason: `${feature} is turned off.`,
		text: "It needs both of these:",
		lists: [{ kind: "info", items: [
			{ name: `${flag} = true`, reason: "in config.ini of the Manager, in the [default] section" },
			{ name: "--listen 127.0.0.1 or ::1", reason: "ComfyUI listens on 127.0.0.1 when it starts without --listen" }
		] }],
		hint: "ComfyUI reads both when it starts. Stop ComfyUI, change them, then start it again."
	};
}

export async function sleep(ms) {
	return new Promise(resolve => setTimeout(resolve, ms));
}

export async function customConfirm(message) {
	try {
		let res = await
			window['app'].extensionManager.dialog
			.confirm({
			title: 'Confirm',
			message: message
		});

		return res;
	}
	catch {
		let res = await internalCustomConfirm(message);
		return res;
	}
}


export function customAlert(message) {
	try {
		window['app'].extensionManager.toast.addAlert(message);
	}
	catch {
		alert(message);
	}
}

export function infoToast(summary, message) {
	try {
		app.extensionManager.toast.add({
			severity: 'info',
			summary: summary,
			detail: message,
			life: 3000
		})
	}
	catch {
		// do nothing
	}
}


export async function customPrompt(title, message) {
	try {
		let res = await
				window['app'].extensionManager.dialog
				.prompt({
			title: title,
			message: message
		});

		return res;
	}
	catch {
		return prompt(title, message)
	}
}


export async function rebootAPI() {
	if ('electronAPI' in window) {
			window.electronAPI.restartApp();
			return true;
	}

	const isConfirmed = await customConfirm("Are you sure you'd like to reboot the server?");
	if (isConfirmed) {
		try {
			const response = await api.fetchApi("/manager/reboot", { method: 'POST', headers: { 'Content-Type': 'application/json' } });
			if (response.status == 403) {
				await handle403Response(response);
				return false;
			}
		}
		catch(exception) {}
	}

	return false;
}


export var manager_instance = null;

export function setManagerInstance(obj) {
	manager_instance = obj;
}

export function showToast(message, duration = 3000) {
	const toast = $el("div.comfy-toast", {textContent: message});
	document.body.appendChild(toast);
	setTimeout(() => {
		toast.classList.add("comfy-toast-fadeout");
		setTimeout(() => toast.remove(), 500);
	}, duration);
}

function isValidURL(url) {
	if(url.includes('&'))
		return false;

	const http_pattern = /^(https?|ftp):\/\/[^\s$?#]+$/;
	const ssh_pattern = /^(.+@|ssh:\/\/).+:.+$/;
	return http_pattern.test(url) || ssh_pattern.test(url);
}

export async function install_pip(packages) {
	if(packages.includes('&')) {
		show_message({ kind: "error", title: "Invalid package list", text: "A package list cannot contain '&'.", detail: packages });
		return;
	}

	let res;
	try {
		res = await api.fetchApi("/customnode/install/pip", {
			method: "POST",
			headers: { 'Content-Type': 'application/json' },
			body: JSON.stringify({ packages: packages }),
		});
	}
	catch(exception) {
		show_no_connection(exception);
		return;
	}

	if(res.status == 403) {
		await handle403Response(res);
		return;
	}

	if(res.status == 200) {
		show_message({ kind: "done", title: "Pip packages scheduled", text: "They are installed when ComfyUI starts again.", detail: packages, restart: "Restart ComfyUI to install them." });
	}
	else {
		show_message({ kind: "error", title: "Pip packages not scheduled", lists: [{ items: [{ name: packages, reason: await failureReason(res) }] }] });
	}
}

function addressWithoutLogin(url) {
	return url.replace(/^(https?:\/\/)[^/]*@/i, "$1");
}

export async function install_via_git_url(url) {
	if(!url) {
		return;
	}

	const shown = addressWithoutLogin(url);
	if(!isValidURL(url)) {
		show_message({ kind: "error", title: "Invalid Git URL", text: "Enter the address of a Git repository, such as https://github.com/owner/repo.", detail: shown });
		return;
	}

	show_message({ kind: "progress", title: "Scheduling install", text: "Checking the address before the install is scheduled.", detail: shown });

	let res;
	try {
		res = await api.fetchApi("/customnode/install/git_url", {
			method: "POST",
			headers: { 'Content-Type': 'application/json' },
			body: JSON.stringify({ url: url }),
		});
	}
	catch(exception) {
		show_no_connection(exception);
		return;
	}

	if(res.status == 403) {
		await handle403Response(res);
		return;
	}

	if(res.status == 200) {
		const answer = await res.json().catch(() => null);
		if(answer?.canceled) {
			show_message({ kind: "info", title: "Nodepack already installed", text: `The nodepack is already installed. Its scheduled ${RESERVED_KINDS[answer.canceled].toLowerCase()} was canceled.`, detail: shown });
		}
		else if(answer?.changed === false) {
			show_message({ kind: "info", title: "Nodepack already installed", text: "The nodepack is already installed, so nothing was changed.", detail: shown });
		}
		else {
			show_message({ kind: "done", title: "Install scheduled", text: "The nodepack is installed from its Git URL when ComfyUI starts again.", detail: shown, restart: "Restart ComfyUI to install it." });
		}
	}
	else {
		show_message({ kind: "error", title: "Nodepack not installed", lists: [{ items: [{ name: shown, reason: await failureReason(res) }] }] });
	}
}

export async function free_models(free_execution_cache) {
	try {
		let mode = "";
		if(free_execution_cache) {
			mode = '{"unload_models": true, "free_memory": true}';
		}
		else {
			mode = '{"unload_models": true}';
		}

		let res = await api.fetchApi(`/free`, {
			method: 'POST',
			headers: { 'Content-Type': 'application/json' },
			body: mode
		});

		if (res.status == 200) {
			if(free_execution_cache) {
				showToast("'Models' and 'Execution Cache' have been cleared.", 3000);
			}
			else {
				showToast("Models' have been unloaded.", 3000);
			}
		} else {
			showToast('Unloading of models failed. Installed ComfyUI may be an outdated version.', 5000);
		}
	} catch (error) {
		showToast('An error occurred while trying to unload models.', 5000);
	}
}

export function md5(inputString) {
	const hc = '0123456789abcdef';
	const rh = n => {let j,s='';for(j=0;j<=3;j++) s+=hc.charAt((n>>(j*8+4))&0x0F)+hc.charAt((n>>(j*8))&0x0F);return s;}
	const ad = (x,y) => {let l=(x&0xFFFF)+(y&0xFFFF);let m=(x>>16)+(y>>16)+(l>>16);return (m<<16)|(l&0xFFFF);}
	const rl = (n,c) => (n<<c)|(n>>>(32-c));
	const cm = (q,a,b,x,s,t) => ad(rl(ad(ad(a,q),ad(x,t)),s),b);
	const ff = (a,b,c,d,x,s,t) => cm((b&c)|((~b)&d),a,b,x,s,t);
	const gg = (a,b,c,d,x,s,t) => cm((b&d)|(c&(~d)),a,b,x,s,t);
	const hh = (a,b,c,d,x,s,t) => cm(b^c^d,a,b,x,s,t);
	const ii = (a,b,c,d,x,s,t) => cm(c^(b|(~d)),a,b,x,s,t);
	const sb = x => {
	let i;const nblk=((x.length+8)>>6)+1;const blks=[];for(i=0;i<nblk*16;i++) { blks[i]=0 };
	for(i=0;i<x.length;i++) {blks[i>>2]|=x.charCodeAt(i)<<((i%4)*8);}
		blks[i>>2]|=0x80<<((i%4)*8);blks[nblk*16-2]=x.length*8;return blks;
	}
	let i,x=sb(inputString),a=1732584193,b=-271733879,c=-1732584194,d=271733878,olda,oldb,oldc,oldd;
	for(i=0;i<x.length;i+=16) {olda=a;oldb=b;oldc=c;oldd=d;
		a=ff(a,b,c,d,x[i+ 0], 7, -680876936);d=ff(d,a,b,c,x[i+ 1],12, -389564586);c=ff(c,d,a,b,x[i+ 2],17,  606105819);
		b=ff(b,c,d,a,x[i+ 3],22,-1044525330);a=ff(a,b,c,d,x[i+ 4], 7, -176418897);d=ff(d,a,b,c,x[i+ 5],12, 1200080426);
		c=ff(c,d,a,b,x[i+ 6],17,-1473231341);b=ff(b,c,d,a,x[i+ 7],22,  -45705983);a=ff(a,b,c,d,x[i+ 8], 7, 1770035416);
		d=ff(d,a,b,c,x[i+ 9],12,-1958414417);c=ff(c,d,a,b,x[i+10],17,     -42063);b=ff(b,c,d,a,x[i+11],22,-1990404162);
		a=ff(a,b,c,d,x[i+12], 7, 1804603682);d=ff(d,a,b,c,x[i+13],12,  -40341101);c=ff(c,d,a,b,x[i+14],17,-1502002290);
		b=ff(b,c,d,a,x[i+15],22, 1236535329);a=gg(a,b,c,d,x[i+ 1], 5, -165796510);d=gg(d,a,b,c,x[i+ 6], 9,-1069501632);
		c=gg(c,d,a,b,x[i+11],14,  643717713);b=gg(b,c,d,a,x[i+ 0],20, -373897302);a=gg(a,b,c,d,x[i+ 5], 5, -701558691);
		d=gg(d,a,b,c,x[i+10], 9,   38016083);c=gg(c,d,a,b,x[i+15],14, -660478335);b=gg(b,c,d,a,x[i+ 4],20, -405537848);
		a=gg(a,b,c,d,x[i+ 9], 5,  568446438);d=gg(d,a,b,c,x[i+14], 9,-1019803690);c=gg(c,d,a,b,x[i+ 3],14, -187363961);
		b=gg(b,c,d,a,x[i+ 8],20, 1163531501);a=gg(a,b,c,d,x[i+13], 5,-1444681467);d=gg(d,a,b,c,x[i+ 2], 9,  -51403784);
		c=gg(c,d,a,b,x[i+ 7],14, 1735328473);b=gg(b,c,d,a,x[i+12],20,-1926607734);a=hh(a,b,c,d,x[i+ 5], 4,    -378558);
		d=hh(d,a,b,c,x[i+ 8],11,-2022574463);c=hh(c,d,a,b,x[i+11],16, 1839030562);b=hh(b,c,d,a,x[i+14],23,  -35309556);
		a=hh(a,b,c,d,x[i+ 1], 4,-1530992060);d=hh(d,a,b,c,x[i+ 4],11, 1272893353);c=hh(c,d,a,b,x[i+ 7],16, -155497632);
		b=hh(b,c,d,a,x[i+10],23,-1094730640);a=hh(a,b,c,d,x[i+13], 4,  681279174);d=hh(d,a,b,c,x[i+ 0],11, -358537222);
		c=hh(c,d,a,b,x[i+ 3],16, -722521979);b=hh(b,c,d,a,x[i+ 6],23,   76029189);a=hh(a,b,c,d,x[i+ 9], 4, -640364487);
		d=hh(d,a,b,c,x[i+12],11, -421815835);c=hh(c,d,a,b,x[i+15],16,  530742520);b=hh(b,c,d,a,x[i+ 2],23, -995338651);
		a=ii(a,b,c,d,x[i+ 0], 6, -198630844);d=ii(d,a,b,c,x[i+ 7],10, 1126891415);c=ii(c,d,a,b,x[i+14],15,-1416354905);
		b=ii(b,c,d,a,x[i+ 5],21,  -57434055);a=ii(a,b,c,d,x[i+12], 6, 1700485571);d=ii(d,a,b,c,x[i+ 3],10,-1894986606);
		c=ii(c,d,a,b,x[i+10],15,   -1051523);b=ii(b,c,d,a,x[i+ 1],21,-2054922799);a=ii(a,b,c,d,x[i+ 8], 6, 1873313359);
		d=ii(d,a,b,c,x[i+15],10,  -30611744);c=ii(c,d,a,b,x[i+ 6],15,-1560198380);b=ii(b,c,d,a,x[i+13],21, 1309151649);
		a=ii(a,b,c,d,x[i+ 4], 6, -145523070);d=ii(d,a,b,c,x[i+11],10,-1120210379);c=ii(c,d,a,b,x[i+ 2],15,  718787259);
		b=ii(b,c,d,a,x[i+ 9],21, -343485551);a=ad(a,olda);b=ad(b,oldb);c=ad(c,oldc);d=ad(d,oldd);
	}
	return rh(a)+rh(b)+rh(c)+rh(d);
}

const levenArray = [];
const levenCodeCache = [];
export const leven = (first, second) => {
	if (first === second) {
		return 0;
	}
	const swap = first;
	if (first.length > second.length) {
		first = second;
		second = swap;
	}
	let firstLength = first.length;
	let secondLength = second.length;
	while (firstLength > 0 && (first.charCodeAt(~-firstLength) === second.charCodeAt(~-secondLength))) {
		firstLength--;
		secondLength--;
	}
	let start = 0;
	while (start < firstLength && (first.charCodeAt(start) === second.charCodeAt(start))) {
		start++;
	}
	firstLength -= start;
	secondLength -= start;
	if (firstLength === 0) {
		return secondLength;
	}
	let bCharacterCode;
	let result;
	let temporary;
	let temporary2;
	let index = 0;
	let index2 = 0;
	while (index < firstLength) {
		levenCodeCache[index] = first.charCodeAt(start + index);
		levenArray[index] = ++index;
	}
	while (index2 < secondLength) {
		bCharacterCode = second.charCodeAt(start + index2);
		temporary = index2++;
		result = index2;
		for (index = 0; index < firstLength; index++) {
			temporary2 = bCharacterCode === levenCodeCache[index] ? temporary : temporary + 1;
			temporary = levenArray[index];
			result = levenArray[index] = temporary > result ? (temporary2 > result ? result + 1 : temporary2) : (temporary2 > temporary ? temporary + 1 : temporary2);
		}
	}
	return result;
}

export function generateUUID() {
	return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, function(c) {
		const r = Math.random() * 16 | 0;
		const v = c === 'x' ? r : (r & 0x3 | 0x8);
		return v.toString(16);
	});
}

export async function fetchData(route, options) {
	let err;
	const res = await api.fetchApi(route, options).catch(e => {
		err = e;
	});

	if (!res) {
		return {
			status: 400,
			error: new Error("Unknown Error")
		}
	}

	const { status, statusText } = res;
	if (err) {
		return {
			status,
			error: err
		}
	}

	if (status !== 200) {
		return {
			status,
			error: new Error(statusText || "Unknown Error"),
			detail: await res.text().catch(() => "")
		}
	}

	const data = await res.json();
	if (!data) {
		return {
			status,
			error: new Error(`Failed to load data: ${route}`)
		}
	}
	return {
		status,
		data
	}
}

// https://cenfun.github.io/open-icons/
export const icons = {
	search: '<svg viewBox="0 0 24 24" width="100%" height="100%" pointer-events="none" xmlns="http://www.w3.org/2000/svg"><path fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="m21 21-4.486-4.494M19 10.5a8.5 8.5 0 1 1-17 0 8.5 8.5 0 0 1 17 0"/></svg>',
	conflicts: '<svg viewBox="0 0 400 400" width="100%" height="100%" pointer-events="none" xmlns="http://www.w3.org/2000/svg"><path fill="currentColor" d="m397.2 350.4.2-.2-180-320-.2.2C213.8 24.2 207.4 20 200 20s-13.8 4.2-17.2 10.4l-.2-.2-180 320 .2.2c-1.6 2.8-2.8 6-2.8 9.6 0 11 9 20 20 20h360c11 0 20-9 20-20 0-3.6-1.2-6.8-2.8-9.6M220 340h-40v-40h40zm0-60h-40V120h40z"/></svg>',
	passed: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 426.667 426.667"><path fill="#6AC259" d="M213.333,0C95.518,0,0,95.514,0,213.333s95.518,213.333,213.333,213.333c117.828,0,213.333-95.514,213.333-213.333S331.157,0,213.333,0z M174.199,322.918l-93.935-93.931l31.309-31.309l62.626,62.622l140.894-140.898l31.309,31.309L174.199,322.918z"/></svg>',
	download: '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" aria-hidden="true" width="100%" height="100%" viewBox="0 0 32 32"><path fill="currentColor" d="M26 24v4H6v-4H4v4a2 2 0 0 0 2 2h20a2 2 0 0 0 2-2v-4zm0-10l-1.41-1.41L17 20.17V2h-2v18.17l-7.59-7.58L6 14l10 10l10-10z"></path></svg>',
	close: '<svg xmlns="http://www.w3.org/2000/svg" pointer-events="none" width="100%" height="100%" viewBox="0 0 16 16"><g fill="currentColor"><path fill-rule="evenodd" clip-rule="evenodd" d="m7.116 8-4.558 4.558.884.884L8 8.884l4.558 4.558.884-.884L8.884 8l4.558-4.558-.884-.884L8 7.116 3.442 2.558l-.884.884L7.116 8z"/></g></svg>',
	arrowRight: '<svg xmlns="http://www.w3.org/2000/svg" pointer-events="none" width="100%" height="100%" viewBox="0 0 20 20"><path fill="currentColor" fill-rule="evenodd" d="m2.542 2.154 7.254 7.26c.136.14.204.302.204.483a.73.73 0 0 1-.204.5l-7.575 7.398c-.383.317-.724.317-1.022 0-.299-.317-.299-.643 0-.98l7.08-6.918-6.754-6.763c-.237-.343-.215-.654.066-.935.281-.28.598-.295.951-.045Zm9 0 7.254 7.26c.136.14.204.302.204.483a.73.73 0 0 1-.204.5l-7.575 7.398c-.383.317-.724.317-1.022 0-.299-.317-.299-.643 0-.98l7.08-6.918-6.754-6.763c-.237-.343-.215-.654.066-.935.281-.28.598-.295.951-.045Z"/></svg>'
}

export function textOfHTML(html) {
	return new DOMParser().parseFromString(html, "text/html").body.textContent;
}

export function sanitizeHTML(str) {
	return str
		.replace(/&/g, "&amp;")
		.replace(/</g, "&lt;")
		.replace(/>/g, "&gt;")
		.replace(/"/g, "&quot;")
		.replace(/'/g, "&#039;");
}

// Keep URL handling aligned with glob/manager_util.py; covered by shared cases.
export const SAFE_URL_SCHEMES = ['http', 'https'];
const URL_SCHEME_NOISE = /[\x00-\x20\x7f]/g;
const URL_HEAD_DELIMITERS = ['/', '?', '#'];
// Match Python str.strip(); JavaScript trim() uses different Unicode whitespace.
const URL_TRIM = /^[\t-\r\x1c-\x20\x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+|[\t-\r\x1c-\x20\x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+$/g;
const trimUrl = (value) => value.replace(URL_TRIM, '');

export function sanitizeUrl(url) {
	const raw = (url === null || url === undefined) ? '' : String(url);
	const probe = raw.replace(URL_SCHEME_NOISE, '');
	if (!probe) {
		return '#';
	}

	let cut = probe.length;
	for (const delimiter of URL_HEAD_DELIMITERS) {
		const found = probe.indexOf(delimiter);
		if (found !== -1) {
			cut = Math.min(cut, found);
		}
	}
	const head = probe.slice(0, cut);

	if (head.includes(':')) {
		return SAFE_URL_SCHEMES.includes(head.split(':', 1)[0].toLowerCase()) ? trimUrl(raw) : '#';
	}

	return trimUrl(raw);
}

// Validate the URL, then escape it for a quoted href attribute.
export const safeHref = (url) => sanitizeHTML(sanitizeUrl(url));

export function showTerminal() {
	try {
		const panel = app.extensionManager.bottomPanel;
		const isTerminalVisible = panel.bottomPanelVisible && panel.activeBottomPanelTab.id === 'logs-terminal';
		if (!isTerminalVisible)
			panel.toggleBottomPanelTab('logs-terminal');
	}
	catch(exception) {
		// do nothing
	}
}

// The start of ComfyUI that answers, or nothing when it cannot be read.
// A Manager from before this route answers 404: that is a start too, one that the start after an update differs from.
async function bootId() {
	try {
		const response = await api.fetchApi("/manager/boot_id");
		if(response.status == 404) {
			return "";
		}
		const id = await response.text();
		return /^[0-9a-f]{32}$/.test(id) ? id : undefined;
	}
	catch(exception) {
		return undefined;
	}
}

let boot = bootId();
let after_restart;

async function askToRefresh() {
	if(await customConfirm("To apply the changes to the nodepack's installation status, you need to refresh the browser. Would you like to refresh?")) {
		window.location.reload(true);
	}
}

// A change waits for a restart of ComfyUI: once it has restarted, the page asks with `ask` to be loaded again.
// It asks once, with the question of the change made last: the message of an earlier change can say what a
// later one undid.
// The change takes its place behind the connections that came back before it, so that the restart one of them
// tells is not taken for the one this change waits for.
// The start is read here when it could not be read before: ComfyUI has just answered. The promise ends when
// that read has ended, for a caller that restarts ComfyUI itself.
export function askAfterRestart(ask = askToRefresh) {
	boot = boot.then((known) => {
		after_restart = ask;
		return known ?? bootId();
	});
	return boot;
}

// A connection that came back is not a restart: ComfyUI has restarted when another start of it answers.
api.addEventListener("reconnected", () => {
	boot = boot.then(async (before) => {
		const now = await bootId();
		if(before != undefined && now != undefined && now != before) {
			const ask = after_restart;
			after_restart = undefined;
			ask?.();
		}
		return now ?? before;
	});
});

const RESERVED_KINDS = {install: 'Install', reinstall: 'Reinstall', uninstall: 'Uninstall', update: 'Update', fix: 'Fix', enable: 'Enable', disable: 'Disable', 'update-comfyui': 'Update', 'switch-comfyui': 'Switch'};

export const COMFYUI_KEY = '/comfyui';

export const RESERVED_MESSAGE = "The actions are scheduled. Restart ComfyUI to carry them out, then refresh the browser.";

export function reservationKey(pack) {
	return pack.version == 'unknown' ? pack.files[0].split('/').pop() : pack.id;
}

export function reservedLabel(reserved, pack) {
	if((reserved.kind == 'install' || reserved.kind == 'enable') && reserved.version != 'unknown' && pack.state == 'enabled') {
		return `Switch to ${sanitizeHTML(String(reserved.version))} scheduled`;
	}
	return `${RESERVED_KINDS[reserved.kind]} scheduled`;
}

export async function getReserved() {
	const res = await fetchData('/manager/reserved');
	return res.error ? null : { ...res.data, reserved: Object.assign(Object.create(null), res.data.reserved) };
}

export function announceReserved(data) {
	if(!data) {
		return;
	}

	if(Object.keys(data.reserved).length > 0) {
		askAfterRestart();
	}
	showFailedReservedActions(data);
}

// True when nothing is scheduled for the key any more, false when the server refused, null when ComfyUI did not answer.
export async function cancelReservation(key, title) {
	let res;
	try {
		res = await api.fetchApi('/manager/reserved/cancel', {
			method: 'POST',
			headers: { 'Content-Type': 'application/json' },
			body: JSON.stringify({ id: key })
		});
	}
	catch(exception) {
		show_no_connection(exception);
		return null;
	}

	if(res.status == 200 || res.status == 404) {
		return true;
	}
	if(res.status == 403) {
		await handle403Response(res);
	}
	else {
		show_message({ kind: "error", title: "Scheduled action not canceled", lists: [{ items: [{ name: title, reason: await failureReason(res) }] }] });
	}
	return false;
}

const SHOWN_APPLY = "comfyui-manager.reserved-actions-shown";

async function nodepackTitles() {
	const res = await fetchData('/customnode/getlist?mode=cache&skip_update=true');
	return new Map(Object.values(res.data?.node_packs ?? {}).map((pack) => [reservationKey(pack), textOfHTML(pack.title)]));
}

async function showFailedReservedActions({ last_result, last_applied_at, last_unreadable }) {
	if(!last_applied_at || localStorage.getItem(SHOWN_APPLY) == last_applied_at) {
		return;
	}

	const failed = Object.entries(last_result).filter(([key, result]) => result.status == 'error');
	if(failed.length == 0 && !last_unreadable) {
		return;
	}

	const titles = await nodepackTitles().catch((error) => {
		console.warn("[ComfyUI-Manager] The titles of the nodepacks could not be read, so their names are shown:", error);
		return new Map();
	});
	const items = failed.map(([key, result]) => ({
		name: key == COMFYUI_KEY ? "ComfyUI" : titles.get(key) ?? key,
		reason: `The scheduled ${RESERVED_KINDS[result.kind].toLowerCase()} failed${result.msg ? `: ${result.msg}` : "."}`
	}));
	if(last_unreadable) {
		items.push({ name: last_unreadable.file, reason: `The scheduled actions could not be read, so they were not carried out: ${last_unreadable.reason}` });
	}
	show_message({
		kind: last_unreadable ? "error" : outcomeKind(failed.length, Object.keys(last_result).length),
		title: items.length > 1 ? "Scheduled actions failed" : "Scheduled action failed",
		text: "These failed when ComfyUI last started.",
		lists: [{ items }],
		hint: failed.some(([key, result]) => result.git_url) ? "If git asks for a login, check the address: the repository does not exist or is private." : undefined
	});
	localStorage.setItem(SHOWN_APPLY, last_applied_at);
}

const storeId = "comfyui-manager-grid";
let timeId;
export function storeColumnWidth(gridId, columnItem) {
	clearTimeout(timeId);
	timeId = setTimeout(() => {
		let data = {};
		const dataStr = localStorage.getItem(storeId);
		if (dataStr) {
			try {
				data = JSON.parse(dataStr);
			} catch (e) {}
		}

		if (!data[gridId]) {
			data[gridId] =  {};
		}

		data[gridId][columnItem.id] = columnItem.width;

		localStorage.setItem(storeId, JSON.stringify(data));

	}, 200)
}

export function restoreColumnWidth(gridId, columns) {
	const dataStr = localStorage.getItem(storeId);
	if (!dataStr) {
		return;
	}
	let data;
	try {
		data = JSON.parse(dataStr);
	} catch (e) {}
	if(!data) {
		return;
	}
	const widthMap = data[gridId];
	if (!widthMap) {
		return;
	}

	columns.forEach(columnItem => {
		const w = widthMap[columnItem.id];
		if (w) {
			columnItem.width = w;
		}
	});

}

export function getTimeAgo(dateStr) {
	const date = new Date(dateStr);

	if (!date || !(date instanceof Date) || isNaN(date.getTime())) {
		return "";
	}

	const units = [
		{ max: 2760000, value: 60000, name: 'minute', past: 'a minute ago', future: 'in a minute' },
		{ max: 72000000, value: 3600000, name: 'hour', past: 'an hour ago', future: 'in an hour' },
		{ max: 518400000, value: 86400000, name: 'day', past: 'yesterday', future: 'tomorrow' },
		{ max: 2419200000, value: 604800000, name: 'week', past: 'last week', future: 'in a week' },
		{ max: 28512000000, value: 2592000000, name: 'month', past: 'last month', future: 'in a month' }
	];
    const diff = Date.now() - date.getTime();
    // less than a minute
    if (Math.abs(diff) < 60000)
        return 'just now';
    for (let i = 0; i < units.length; i++) {
        if (Math.abs(diff) < units[i].max) {
            return format(diff, units[i].value, units[i].name, units[i].past, units[i].future, diff < 0);
        }
    }
    function format(diff, divisor, unit, past, future, isInTheFuture) {
		const val = Math.round(Math.abs(diff) / divisor);
		if (isInTheFuture)
			return val <= 1 ? future : 'in ' + val + ' ' + unit + 's';
		return val <= 1 ? past : val + ' ' + unit + 's ago';
	}
    return format(diff, 31536000000, 'year', 'last year', 'in a year', diff < 0);
};

export function getDialogTheme(app) {
	const settings = app.ui.settings.settingsValues;
	const id = settings['Comfy.ColorPalette'];
	const light = id === "light" || settings['Comfy.CustomColorPalettes']?.[id]?.light_theme === true;
	return light ? "light" : "dark";
}

export async function copyText(text) {
	try {
		await navigator.clipboard.writeText(text);
		return true;
	} catch {
		return false;
	}
}

function renderPopover($elem, target, options = {}) {
	// async microtask
	queueMicrotask(() => {
		
		const containerRect = getRect(window);
		const targetRect = getRect(target);
		const elemRect = getRect($elem);

		const positionInfo = getBestPosition(
			containerRect,
			targetRect,
			elemRect,
			options.positions
		);
		const style = getPositionStyle(positionInfo, {
			bgColor: options.bgColor,
			borderColor: options.borderColor,
			borderRadius: options.borderRadius
		});

		$elem.style.top = positionInfo.top + "px";
		$elem.style.left = positionInfo.left + "px";
		$elem.style.background = style.background;
	
	});
}

let $popover;
export function hidePopover() {
	if ($popover) {
		$popover.remove();
		$popover = null;
	}
}
export function showPopover(target, text, className, options) {
	hidePopover();
	$popover = document.createElement("div");
	$popover.className = ['cn-popover', className].filter(it => it).join(" ");
	document.body.appendChild($popover);
	$popover.innerHTML = text;
	$popover.style.display = "block";
	renderPopover($popover, target, {
		borderRadius: 10,
		... options
	});
}

export async function uninstallNodes(nodeList, options = {}) {
	const {
		title = nodeList.length === 1 ? "1 nodepack" : `${nodeList.length} nodepacks`,
		onProgress = () => {},
		onError = () => {},
		onSuccess = () => {},
		channel = 'default',
		mode = 'default'
	} = options;

	try {
		// Check if queue is busy
		let stats = await api.fetchApi('/manager/queue/status');
		stats = await stats.json();
		if (stats.is_processing) {
			customAlert(`[ComfyUI-Manager] There are already tasks in progress. Please try again after it is completed. (${stats.done_count}/${stats.total_count})`);
			return { success: false, error: 'Queue is busy' };
		}

		// Confirmation dialog for uninstall
		const confirmed = await customConfirm(`Are you sure uninstall ${title}?`);
		if (!confirmed) {
			return { success: false, error: 'User cancelled' };
		}

		let errorMsg = "";
		let failure;
		let target_items = [];

		await api.fetchApi('/manager/queue/reset', { method: 'POST', headers: { 'Content-Type': 'application/json' } });

		for (const nodeItem of nodeList) {
			target_items.push(nodeItem);

			// Titles are escaped by the caller; the name fallback is a raw pack key.
			const displayTitle = nodeItem.title || sanitizeHTML(String(nodeItem.name));
			onProgress(`Uninstall ${displayTitle} ...`);

			const data = nodeItem.originalData || nodeItem;
			data.channel = channel;
			data.mode = mode;
			data.ui_id = nodeItem.hash || md5(nodeItem.name || nodeItem.title);

			const res = await api.fetchApi(`/manager/queue/uninstall`, {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify(data)
			});

			if (res.status != 200) {
				const { kind, reason } = await failureOf(res);
				failure = { name: textOfHTML(displayTitle), kind, reason };
				errorMsg = `'${displayTitle}': ${sanitizeHTML(failure.reason)}\n`;
				break;
			}
		}

		if (errorMsg) {
			onError(errorMsg);
			show_message({ kind: failure.kind, title: "Nodepack not uninstalled", lists: [{ items: [failure] }] });
			return { success: false, error: errorMsg, targets: target_items };
		} else {
			// the queue endpoints are POST-only - a GET here silently fails to start the
			// worker, leaving every queued uninstall sitting untouched in the queue
			// 200 = worker started, 201 = a worker was already running and will pick up
			// the items just queued - both mean the uninstall is under way
			const startRes = await api.fetchApi('/manager/queue/start', { method: 'POST', headers: { 'Content-Type': 'application/json' } });
			if (startRes.status !== 200 && startRes.status !== 201) {
				errorMsg = `Couldn't start the uninstall queue (HTTP ${startRes.status}). Nothing was uninstalled.\n`;
				onError(errorMsg);
				show_message({ kind: "error", title: "Nodepack not uninstalled", text: "The queue did not start, so nothing was uninstalled.", detail: await failureReason(startRes) });
				return { success: false, error: errorMsg, targets: target_items };
			}

			onSuccess(target_items);
			showTerminal();
			return { success: true, targets: target_items };
		}
	}
	catch(exception) {
		onError(NO_CONNECTION);
		show_no_connection(exception);
		return { success: false, error: NO_CONNECTION };
	}
}

// ===========================================================================================
// Workflow Utilities Consolidation

export async function getWorkflowNodeTypes() {
	try {
		const res = await fetchData('/customnode/get_node_types_in_workflows');
		
		if (res.status === 200) {
			return { success: true, data: res.data };
		} else if (res.status === 204) {
			// No workflows found - return empty list
			return { success: true, data: [] };
		} else {
			return { success: false, error: res.error };
		}
	} catch (error) {
		return { success: false, error: error };
	}
}

export function findPackageByCnrId(cnrId, nodePackages, installedOnly = true) {
	if (!cnrId || !nodePackages) {
		return null;
	}
	
	// Tier 1: Direct key match
	if (nodePackages[cnrId]) {
		const pack = nodePackages[cnrId];
		if (!installedOnly || pack.state !== "not-installed") {
			return { key: cnrId, pack: pack };
		}
	}
	
	// Tier 2: Case-insensitive match
	const cnrIdLower = cnrId.toLowerCase();
	for (const packKey of Object.keys(nodePackages)) {
		if (packKey.toLowerCase() === cnrIdLower) {
			const pack = nodePackages[packKey];
			if (!installedOnly || pack.state !== "not-installed") {
				return { key: packKey, pack: pack };
			}
		}
	}
	
	// Tier 3: URL/reference contains match
	for (const packKey of Object.keys(nodePackages)) {
		const pack = nodePackages[packKey];
		
		// Skip non-installed packages if installedOnly is true
		if (installedOnly && pack.state === "not-installed") {
			continue;
		}
		
		// Check if reference URL contains cnr_id
		if (pack.reference && pack.reference.includes(cnrId)) {
			return { key: packKey, pack: pack };
		}
		
		// Check if any file URL contains cnr_id
		if (pack.files && Array.isArray(pack.files)) {
			for (const fileUrl of pack.files) {
				if (fileUrl.includes(cnrId)) {
					return { key: packKey, pack: pack };
				}
			}
		}
	}
	
	return null;
}

export async function analyzeWorkflowUsage(nodePackages) {
	const result = await getWorkflowNodeTypes();
	
	if (!result.success) {
		return { success: false, error: result.error };
	}
	
	const workflowNodeList = result.data;
	const usageMap = new Map();
	const workflowDetailsMap = new Map();
	
	if (workflowNodeList && Array.isArray(workflowNodeList)) {
		const cnrIdCounts = new Map();
		const cnrIdToWorkflows = new Map();
		
		// Process each workflow
		workflowNodeList.forEach((workflowObj, workflowIndex) => {
			if (workflowObj.node_types && Array.isArray(workflowObj.node_types)) {
				const workflowCnrIds = new Set();
				
				// Get workflow filename
				const workflowFilename = workflowObj.workflow_file_name ||
										 workflowObj.filename ||
										 workflowObj.file ||
										 workflowObj.name ||
										 workflowObj.path ||
										 `Workflow ${workflowIndex + 1}`;
				
				// Count nodes per cnr_id in this workflow
				const workflowCnrIdCounts = new Map();
				workflowObj.node_types.forEach(nodeTypeObj => {
					const cnrId = nodeTypeObj.cnr_id;
					
					if (cnrId && cnrId !== "comfy-core") {
						// Track unique cnr_ids per workflow
						workflowCnrIds.add(cnrId);
						
						// Count nodes per cnr_id in this specific workflow
						const workflowNodeCount = workflowCnrIdCounts.get(cnrId) || 0;
						workflowCnrIdCounts.set(cnrId, workflowNodeCount + 1);
					}
				});
				
				// Record workflow details for each unique cnr_id found in this workflow
				workflowCnrIds.forEach(cnrId => {
					// Count occurrences of this cnr_id across all workflows
					const currentCount = cnrIdCounts.get(cnrId) || 0;
					cnrIdCounts.set(cnrId, currentCount + 1);
					
					// Track workflow details
					if (!cnrIdToWorkflows.has(cnrId)) {
						cnrIdToWorkflows.set(cnrId, []);
					}
					cnrIdToWorkflows.get(cnrId).push({
						filename: workflowFilename,
						nodeCount: workflowCnrIdCounts.get(cnrId) || 0
					});
				});
			}
		});
		
		// Map cnr_id to installed packages with workflow details
		cnrIdCounts.forEach((count, cnrId) => {
			const workflowDetails = cnrIdToWorkflows.get(cnrId) || [];
			
			const foundPackage = findPackageByCnrId(cnrId, nodePackages, true);
			if (foundPackage) {
				usageMap.set(foundPackage.key, count);
				workflowDetailsMap.set(foundPackage.key, workflowDetails);
			}
		});
	}
	
	return {
		success: true,
		usageMap: usageMap,
		workflowDetailsMap: workflowDetailsMap
	};
}

// Size formatting utilities - consolidated from model-manager.js and node-usage-analyzer.js
export function formatSize(v) {
	const base = 1000;
	const units = ['', 'K', 'M', 'G', 'T', 'P'];
	const space = '';
	const postfix = 'B';
	if (v <= 0) {
		return `0${space}${postfix}`;
	}
	for (let i = 0, l = units.length; i < l; i++) {
		const min = Math.pow(base, i);
		const max = Math.pow(base, i + 1);
		if (v > min && v <= max) {
			const unit = units[i];
			if (unit) {
				const n = v / min;
				const nl = n.toString().split('.')[0].length;
				const fl = Math.max(3 - nl, 1);
				v = n.toFixed(fl);
			}
			v = v + space + unit + postfix;
			break;
		}
	}
	return v;
}

// for size sort
export function sizeToBytes(v) {
	if (typeof v === "number") {
		return v;
	}
	if (typeof v === "string") {
		const n = parseFloat(v);
		const unit = v.replace(/[0-9.B]+/g, "").trim().toUpperCase();
		if (unit === "K") {
			return n * 1000;
		}
		if (unit === "M") {
			return n * 1000 * 1000;
		}
		if (unit === "G") {
			return n * 1000 * 1000 * 1000;
		}
		if (unit === "T") {
			return n * 1000 * 1000 * 1000 * 1000;
		}
	}
	return v;
}

// Flyover component - consolidated from custom-nodes-manager.js and node-usage-analyzer.js
export function createFlyover(container, options = {}) {
	const {
		enableHover = false,
		hoverHandler = null,
		context = null
	} = options;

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
			if (context && context.element) {
				context.element.removeEventListener("click", closeHandler);
			}
			$flyoverTitle.innerHTML = titleHtml;
			$flyoverBody.innerHTML = bodyHtml;
			$flyover.style.display = "block";
			$flyover.style.width = width;
			if(!visible) {
				$flyover.classList.add("cn-slide-in-right");
			}
			visible = true;
			setTimeout(() => {
				if (context && context.element) {
					context.element.addEventListener("click", closeHandler);
				}
			}, 100);
		},
		hide: (now) => {
			visible = false;
			if (context && context.element) {
				context.element.removeEventListener("click", closeHandler);
			}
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

	// Add hover handlers if enabled
	if (enableHover && hoverHandler) {
		$flyover.addEventListener("mouseenter", hoverHandler, true);
		$flyover.addEventListener("mouseleave", hoverHandler, true);
	}

	$flyover.addEventListener("click", (e) => {
		if(e.target.classList.contains("cn-flyover-close")) {
			flyover.hide();
			return;
		}
		
		// Forward other click events to the provided handler or context
		if (context && context.handleFlyoverClick) {
			context.handleFlyoverClick(e);
		}
	});

	return flyover;
}

// Message methods accept HTML; callers escape raw data and preserve formatted content.
export function createUIStateManager(element, selectors) {
	return {
		showSelection: (msg) => {
			const el = element.querySelector(selectors.selection);
			if (el) el.innerHTML = msg;
		},

		showError: (err) => {
			const el = element.querySelector(selectors.message);
			if (el) {
				const msg = err ? `<font color="red">${err}</font>` : "";
				el.innerHTML = msg;
			}
		},

		showMessage: (msg, color) => {
			const el = element.querySelector(selectors.message);
			if (el) {
				if (color) {
					msg = `<font color="${color}">${msg}</font>`;
				}
				el.innerHTML = msg;
			}
		},

		showStatus: (msg, color) => {
			const el = element.querySelector(selectors.status);
			if (el) {
				if (color) {
					msg = `<font color="${color}">${msg}</font>`;
				}
				el.innerHTML = msg;
			}
		},
		
		showLoading: (grid) => {
			if (grid) {
				grid.showLoading();
				grid.showMask({
					opacity: 0.05
				});
			}
		},
		
		hideLoading: (grid) => {
			if (grid) {
				grid.hideLoading();
				grid.hideMask();
			}
		},
		
		showRefresh: () => {
			const el = element.querySelector(selectors.refresh);
			if (el) el.style.display = "block";
		},
		
		showStop: () => {
			const el = element.querySelector(selectors.stop);
			if (el) el.style.display = "block";
		},
		
		hideStop: () => {
			const el = element.querySelector(selectors.stop);
			if (el) el.style.display = "none";
		}
	};
}
