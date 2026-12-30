import { $el } from "../../scripts/ui.js";
import { buildMessageFrame, messageDetail, messageHint, trapFocus } from "./comfyui-gui-builder.js";
import { LoginClient } from "./login-client.js";

export const NO_ANSWER = "ComfyUI does not answer, so this cannot be done now.";

const PROBLEMS = {
	invalid_password: "The password is wrong.",
	wrong_reset_token: "The reset token is not right.",
	no_reset_token: "config.ini of the Manager has no reset token now.",
	config_not_writable: "The Manager cannot write its config.ini, so the password was not set. Make the file writable, set the password, then lock the file again.",
	login_files_not_writable: "The Manager cannot write a file into the folder of its config.ini, so the password was not set. Check that the folder can be written and that the disk is not full, then try again.",
	login_requires_newer_comfyui: "The login needs a newer ComfyUI. Update ComfyUI first.",
	no_crypto: "The browser cannot do this at this address. Open ComfyUI at localhost or 127.0.0.1 and set the password there.",
	no_answer: NO_ANSWER,
};

const code = (text) => $el("code", { textContent: text });
const paragraph = (...content) => $el("p", content);
const reasonItem = (name, reason) => $el("li", [$el("span", { textContent: name }), $el("div.cm-message-reason", reason)]);
const step = (name, ...reason) => $el("section.cm-message-list", [$el("ul", [reasonItem(name, reason)])]);
const button = (rank, text, onclick) => $el(`button.cm-ui-button.cm-message-${rank}`, { type: "button", textContent: text, onclick });
const field = (label) => {
	const input = $el("input.cm-ui-input", { type: "password", autocomplete: "off" });
	return { input, element: $el("label.cm-login-field", [$el("span", { textContent: label }), input]) };
};

function link(text, onclick) {
	const onkeydown = (event) => {
		if(event.key == "Enter") {
			event.preventDefault();
			onclick();
		}
	};
	return $el("a", { role: "button", tabIndex: 0, textContent: text, onclick, onkeydown });
}

function openShell(system) {
	if(system == "windows" || system == "winportable") {
		return ["Press the Windows key, type ", code("powershell"), " and press Enter. Paste this line there and press Enter."];
	}
	return [`Open ${system == "macos" ? "Terminal" : "a terminal"}, paste this line and press Enter.`];
}

export class LoginDialog {
	constructor(client) {
		this.client = client;
	}

	async ask(lead) {
		this.status = await this.client.status();
		if(this.status.logged_in || !this.status.session_required) {
			return true;
		}
		return await this.untilClosed(() => {
			if(this.status.login_session == "invalid") {
				this.showInvalid();
			}
			else if(!this.status.protected) {
				this.showOldComfyUI();
			}
			else if(!this.status.https) {
				this.showBlocked();
			}
			else if(this.status.password_set) {
				this.showLogin(lead);
			}
			else if(this.status.reset_token_set) {
				this.showSetup();
			}
			else {
				this.showNoToken();
			}
		});
	}

	untilClosed(show) {
		const focused = document.activeElement;
		return new Promise((resolve) => {
			this.close = () => {
				this.closeFrame();
				focused?.focus();
				resolve(this.status.logged_in);
			};
			show();
		});
	}

	closeFrame() {
		clearInterval(this.timer);
		this.frame?.remove();
		this.frame = undefined;
	}

	show({ kind = "info", body = [], footer = [button("primary", "Close", () => this.close())], ...message }) {
		this.closeFrame();
		this.frame = buildMessageFrame({ kind, body, footer, ...message, close: () => this.close() });
		trapFocus(this.frame, () => this.close(), "button:enabled, input, a");
		this.frame.querySelector("input, .cm-message-primary").focus();
	}

	showInvalid() {
		const { on_this_machine: here, server } = this.status;
		this.show({
			kind: "error",
			title: "The Manager is off: wrong login_session value",
			body: [
				paragraph(code("login_session"), " in config.ini of the Manager has a value the Manager does not know, so the Manager is off. ",
					...(here ? ["It reads ", code(`login_session = ${server.wrong_value}`), " in ", code(server.config_path), ". "] : []), "The rest of ComfyUI works."),
				$el("section.cm-message-list", [
					$el("h3", [$el("span", { textContent: "Set it to one of these, then restart ComfyUI" }), $el("span.cm-message-count", { textContent: 3 })]),
					$el("ul", [
						reasonItem("disable", ["No login. The Manager works as it always did."]),
						reasonItem("always", ["Every browser needs a login."]),
						reasonItem("non-loopback", ["A browser on the machine that runs ComfyUI needs no login. Every other browser does."])
					])
				]),
				here ? "" : paragraph("This is fixed on the machine that runs ComfyUI.")
			]
		});
	}

	showOldComfyUI() {
		const others = this.status.login_session == "non-loopback";
		this.show({
			kind: "warning",
			title: "The Manager login needs a newer ComfyUI",
			body: [
				paragraph(others
					? "The Manager login is on for other machines, but this ComfyUI lets every browser read the files of the login. So for now the Manager works only in a browser on the machine that runs ComfyUI, at localhost or 127.0.0.1. The rest of ComfyUI works."
					: "The Manager login is on, but this ComfyUI lets every browser read the files of the login. So the Manager is off for now. The rest of ComfyUI works."),
				paragraph("Update ComfyUI on the machine that runs it, then start it again."),
				messageHint("To use the Manager without a login instead, set ", code("login_session = disable"), " in config.ini of the Manager.")
			]
		});
	}

	showBlocked() {
		const { login_session, on_this_machine: here, server } = this.status;
		const others = login_session == "non-loopback";
		const what = paragraph(others
			? "The Manager login is on for other machines, and it works only over HTTPS. This ComfyUI was started over HTTP, so for now the Manager works only in a browser on the machine that runs ComfyUI, at localhost or 127.0.0.1. The rest of ComfyUI works."
			: "The Manager login is on, and it works only over HTTPS. This ComfyUI was started over HTTP, so the Manager is off for now. The rest of ComfyUI works.");
		const off = messageHint("To use the Manager without a login instead, set ", code("login_session = disable"), " in config.ini of the Manager.");
		if(!here) {
			const where = others ? [code("/api/manager/auth/page"), " of ComfyUI"] : ["the Manager"];
			const elsewhere = paragraph("This is done on the machine that runs ComfyUI. Open ", ...where, " in a browser on that machine: it shows the lines to paste.");
			this.show({ kind: "warning", title: "The Manager needs HTTPS", body: [what, elsewhere, off] });
			return;
		}

		const warns = "The browser warns once about a certificate you made yourself. Choose to go on.";
		const [add, start] = server.system == "winportable"
			? [step("2. Add this to the .bat file", "Open the .bat file you start ComfyUI with in Notepad, for example run_nvidia_gpu.bat. Find the line that begins with ", code(".\\python_embeded\\python.exe"), ". Go to the end of that line, type a space, paste this and save."),
				step("3. Start ComfyUI with that file again", `Then open ComfyUI as https://… ${warns}`)]
			: [step("2. Add this to the command you start ComfyUI with", "Stop ComfyUI. Start it the way you always do, with this added at the end of the command."),
				step("3. Open ComfyUI as https://…", warns)];
		this.show({
			kind: "warning",
			title: "The Manager needs HTTPS",
			wide: true,
			body: [
				what,
				paragraph(others ? "To let other machines use the Manager:" : "To get the Manager back:"),
				step("1. Make a certificate", ...openShell(server.system), " ", link("Another way", () => this.showCertificateLine())),
				messageDetail(server.make_cert),
				add,
				messageDetail(server.tls_options),
				start,
				off
			]
		});
	}

	showCertificateLine() {
		const { server } = this.status;
		this.show({
			title: "Make a certificate with one line",
			wide: true,
			body: [paragraph("This line makes the same two files without cm-cli. ", ...openShell(server.system)), messageDetail(server.certificate), messageHint("Then go on with step 2.")],
			footer: [button("primary", "Back", () => this.showBlocked())]
		});
	}

	async startSetup(back) {
		const frame = this.frame;
		const status = await this.client.status().catch(() => this.status);
		if(this.frame != frame) {
			return;
		}
		this.status = status;
		if(this.status.reset_token_set) {
			this.showSetup();
		}
		else {
			this.showNoToken(back);
		}
	}

	showNoToken(back) {
		const { on_this_machine: here, password_set, server, session_required } = this.status;
		const cm_cli = link("Let cm-cli do it", () => this.showResetLogin(() => this.showNoToken(back)));
		const first = session_required
			? "The Manager login is on, but no password is set yet. To set the first password, set a reset token in config.ini of the Manager. The Manager is off until then. The rest of ComfyUI works."
			: "No password is set yet, so other machines cannot log in to the Manager. To set the first password, set a reset token in config.ini of the Manager.";
		this.show({
			kind: "warning",
			title: "Set a reset token first",
			wide: here,
			body: [
				paragraph(password_set ? "To set a new password, set a reset token in config.ini of the Manager first." : first),
				step("1. Set the token in config.ini",
					...(here ? ["Open ", code(server.config_path), "."] : ["On the machine that runs ComfyUI, open config.ini of the Manager."]),
					" Find the line that begins with ", code("# login_reset_token ="), ", take the ", code("#"), ` away and type a ${password_set ? "new token" : "token of your own"} after the `, code("="),
					": 8 or more letters and digits. The line then reads like this.", ...(here ? [" ", cm_cli] : [])),
				messageDetail("login_reset_token = YOUR-TOKEN"),
				step(session_required ? "2. Open the Manager again" : '2. Close this and choose "Set a password" again', "It asks for the token and a new password. No restart is needed. Once the password is set, the Manager empties the line and puts the # back in front of it.")
			],
			footer: [back ? button("primary", "Back", back) : button("primary", "Close", () => this.close())]
		});
	}

	showResetLogin(back) {
		const { server, session_required } = this.status;
		this.show({
			title: "Set a reset token with cm-cli",
			wide: true,
			body: [paragraph(...openShell(server.system), " It asks you for a token of 8 or more letters and digits and writes it to config.ini."), messageDetail(server.reset_login),
				messageHint(session_required ? "Then open the Manager again. No restart is needed." : 'Then close this and choose "Set a password" again. No restart is needed.')],
			footer: [button("primary", "Back", back)]
		});
	}

	showLogin(lead) {
		const password = field("Password");
		this.showForm({
			title: "Log in to the Manager",
			lead,
			fields: [password],
			after: messageHint("Forgot it? ", link("Set a new password", () => this.startSetup(() => this.showLogin(lead))), " with a reset token."),
			submit: "Log in",
			check: () => password.input.value ? "" : "Fill in the password.",
			send: async () => {
				const typed = password.input.value;
				password.input.value = "";
				return await this.client.logIn(typed);
			},
			done: () => this.close()
		});
	}

	showSetup() {
		const { password_set, session_required } = this.status;
		const token = field("Reset token"), password = field("New password"), repeated = field("New password again");
		this.showForm({
			title: password_set ? "Set a new Manager password" : "Set the Manager password",
			lead: password_set ? "Set a new password for the Manager. Everyone who is logged in will have to log in again."
				: `The Manager of this ComfyUI asks ${session_required ? "" : "other machines "}for a password, and none is set yet. Set it here.`,
			fields: [token, password, repeated],
			hint: messageHint("The reset token is the value of ", code("login_reset_token"), " in config.ini of the Manager. Once the password is set, the Manager empties that line and puts the # back in front of it."),
			submit: "Set password",
			check: () => {
				if(!token.input.value.trim() || !password.input.value || !repeated.input.value) {
					return "Fill in the three fields.";
				}
				return password.input.value == repeated.input.value ? "" : "The two passwords differ.";
			},
			// config.ini keeps no spaces around a value
			send: () => this.client.setPassword(token.input.value.trim(), password.input.value),
			done: () => this.showPasswordSet()
		});
	}

	showForm({ title, lead, fields, hint = "", after = "", submit, check, send, done }) {
		const problem = $el("span");
		const problem_line = $el("p.cm-message-hint.cm-login-problem", { role: "alert" }, [$el("i.mdi.mdi-alert-circle-outline", { ariaHidden: "true" }), problem]);
		const place = $el("div.cm-login-note", [hint]);

		const say = (text) => {
			problem.textContent = text;
			place.replaceChildren(text ? problem_line : hint);
			this.frame.firstChild.classList.toggle("cm-message-error", text != "");
			this.frame.firstChild.classList.toggle("cm-message-info", text == "");
		};
		const lock = (seconds, text) => {
			const until = Date.now() + seconds * 1000;
			const tick = () => {
				const left = Math.ceil((until - Date.now()) / 1000);
				submit_button.disabled = left > 0;
				say(left > 0 ? `Too many wrong tries. Try again in ${left} second${left == 1 ? "" : "s"}.` : text);
				if(left <= 0) {
					clearInterval(this.timer);
				}
			};
			clearInterval(this.timer);
			this.timer = setInterval(tick, 250);
			tick();
		};
		const submit_form = async () => {
			if(submit_button.disabled) {
				return;
			}
			const missing = check();
			if(missing) {
				say(missing);
				return;
			}

			const frame = this.frame;
			submit_button.disabled = true;
			const { error, retry_after = 0 } = await send().catch((exception) => {
				console.error(exception);
				return { error: "no_answer" };
			});
			if(!error) {
				this.status.logged_in = true;
			}
			if(this.frame != frame) {
				return;
			}
			if(!error) {
				done();
				return;
			}
			const text = error == "too_many_attempts" ? "" : PROBLEMS[error] ?? `That did not work (${error}). Try again.`;
			lock(retry_after, text);
			(fields.find(({ input }) => !input.value) ?? fields[0]).input.focus();
		};

		const submit_button = button("primary", submit, submit_form);
		for(const { input } of fields) {
			input.addEventListener("keydown", (event) => {
				if(event.key == "Enter") {
					// without this the Enter also presses the button that gets the focus next
					event.preventDefault();
					submit_form();
				}
			});
		}
		this.show({
			icon: "mdi-lock-outline",
			title,
			body: [lead ? paragraph(lead) : "", ...fields.map(({ element }) => element), place, after],
			footer: [button("secondary", "Cancel", () => this.close()), submit_button]
		});
	}

	showPasswordSet() {
		this.show({
			kind: "done",
			title: "The password is set",
			body: [
				paragraph(this.status.session_required ? "You are logged in. Every earlier session has ended."
					: "Other machines log in to the Manager with it. Every earlier session has ended."),
				messageHint("The Manager emptied ", code("login_reset_token"), " in config.ini and put the # back in front of it, so the token does not work again. To set another password later, take the # away there and type a new token.")
			]
		});
	}
}

// the page can be below a path of its own, and its address with or without /api
const openComfyUI = () => location.href = location.pathname.replace(/(\/api)?\/manager\/auth\/page$/, "/");

class LoginPageDialog extends LoginDialog {
	showNoLoginNeeded() {
		return this.untilClosed(() => {
			const { protected: usable, https, password_set } = this.status;
			this.show({
				title: "You need no login here",
				body: [
					paragraph("This browser is on the machine that runs ComfyUI, so the Manager works in it without a login.",
						!usable ? "" : password_set ? " The password for other machines is set." : " Other machines need a password, and none is set yet."),
					!usable ? paragraph("Other machines cannot use the Manager yet. The login needs a newer ComfyUI.")
						: https ? "" : paragraph("Other machines cannot use the Manager yet. The login works only over HTTPS, and this ComfyUI was started over HTTP. ",
							link("Show the lines to paste", () => this.showBlocked()))
				],
				footer: [...(usable ? [button("secondary", "Set a password", () => this.startSetup())] : []), button("primary", "Open ComfyUI", openComfyUI)]
			});
		});
	}

	showLoggedIn() {
		return this.untilClosed(() => {
			const log_out = async () => {
				await this.client.logOut();
				this.close();
			};
			this.show({
				kind: "done",
				title: "You are logged in",
				body: [paragraph("Go back to ComfyUI. The Manager works now."), messageHint("The session ends when you log out, when the password is set again, or when ComfyUI restarts.")],
				footer: [button("secondary", "Log out", log_out), button("primary", "Open ComfyUI", openComfyUI)]
			});
		});
	}

	showNoAnswer() {
		return this.untilClosed(() => this.show({
			kind: "error",
			title: "No connection to ComfyUI",
			body: [paragraph(NO_ANSWER), messageHint("Check that ComfyUI is running, then try again.")],
			footer: [button("primary", "Try again", () => this.close())]
		}));
	}
}

export async function showLoginPage() {
	const dialog = new LoginPageDialog(new LoginClient((path, options) => fetch(path, options)));
	for(;;) {
		try {
			if(await dialog.ask()) {
				await (dialog.status.session_required ? dialog.showLoggedIn() : dialog.showNoLoginNeeded());
			}
		}
		catch(exception) {
			await dialog.showNoAnswer();
		}
	}
}
