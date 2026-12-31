import { $el } from "../../scripts/ui.js";
import { buildMessageFrame, messageDetail, messageHint, trapFocus } from "./comfyui-gui-builder.js";
import { LoginClient } from "./login-client.js";

export const NO_ANSWER = "ComfyUI does not answer, so this cannot be done now.";
const ON_ITS_MACHINE = "This is fixed on the machine that runs ComfyUI.";
const ACCOUNTS_FILE = "allowed_comfy_accounts.list";

const PROBLEMS = {
	invalid_password: "The password is wrong.",
	wrong_reset_token: "The reset token is not right.",
	no_reset_token: "config.ini of the Manager has no reset token now.",
	config_not_writable: "The Manager cannot write its config.ini, so the password was not set. Make the file writable, set the password, then lock the file again.",
	login_files_not_writable: "The Manager cannot write a file into the folder of its config.ini, so the password was not set. Check that the folder can be written and that the disk is not full, then try again.",
	login_requires_newer_comfyui: "The login needs a newer ComfyUI. Update ComfyUI first.",
	password_login_off: `The password is not used while ${ACCOUNTS_FILE} exists. Close this and open the Manager again.`,
	no_crypto: "The browser cannot do this at this address. Open ComfyUI at localhost or 127.0.0.1 and set the password there.",
	no_answer: NO_ANSWER,
};

const code = (text) => $el("code", { textContent: text });
const paragraph = (...content) => $el("p", content);
const reasonItem = (name, reason) => $el("li", [$el("span", { textContent: name }), $el("div.cm-message-reason", reason)]);
const step = (name, ...reason) => $el("section.cm-message-list", [$el("ul", [reasonItem(name, reason)])]);
const choices = (heading, ...items) => $el("section.cm-message-list", [
	$el("h3", [$el("span", { textContent: heading }), $el("span.cm-message-count", { textContent: items.length })]),
	$el("ul", items)
]);
const button = (rank, text, onclick) => $el(`button.cm-ui-button.cm-message-${rank}`, { type: "button", textContent: text, onclick });
const field = (label) => {
	const input = $el("input.cm-ui-input", { type: "password", autocomplete: "off" });
	return { input, element: $el("label.cm-login-field", [$el("span", { textContent: label }), input]) };
};

const AGAIN = "Then open the Manager again.";
const SIGN_IN_IS_OVER = `Comfy Cloud no longer accepts the sign-in of this page. Sign out in ComfyUI and sign in again. ${AGAIN}`;
const REFUSED_BY_CLOUD = {
	UNAUTHORIZED: SIGN_IN_IS_OVER,
	TOKEN_REVOKED: SIGN_IN_IS_OVER,
	rate_limited: "Your account has logged in too many times within an hour. Try again later.",
};
const COMFY_PROBLEMS = {
	refused: ({ code: reason, httpStatus }) => ["Comfy Cloud refused the login", REFUSED_BY_CLOUD[reason] ?? `Comfy Cloud did not confirm your Comfy account (${reason ?? `HTTP ${httpStatus}`}). Sign out in ComfyUI and sign in again. ${AGAIN}`],
	unavailable: () => ["Comfy Cloud does not answer", "The Manager needs Comfy Cloud to confirm your Comfy account, and this browser got no answer from it. Check the connection to the internet, then open the Manager again."],
	signed_in_with_api_key: () => ["An API key cannot log in to the Manager", `ComfyUI is signed in with an API key here. Sign in to ComfyUI with your Comfy account instead. ${AGAIN}`],
	comfy_cloud_unreachable: () => ["The Manager cannot reach Comfy Cloud", "The machine that runs ComfyUI needs the public keys of Comfy Cloud to check a login, and it cannot reach Comfy Cloud. Check its connection to the internet, then open the Manager again."],
	network_mode_offline: () => ["No login with network_mode = offline", "The Manager needs the public keys of Comfy Cloud to check a login, and with network_mode = offline in its config.ini it does not ask for them. Set network_mode to public and restart ComfyUI."],
	no_nonce: () => ["The login took too long", "This login was not finished in time. Open the Manager again."],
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
		if(this.isReadyForComfyAccount()) {
			return await this.logInWithComfyAccount();
		}
		return await this.untilClosed(() => {
			if(this.status.login_session == "invalid") {
				this.showInvalid();
			}
			else if(this.status.login_session == "disable") {
				this.showCannotBeDisabled();
			}
			else if(this.status.allowed_accounts == "unreadable") {
				this.showAccountsUnreadable();
			}
			else if(!this.status.protected) {
				this.showOldComfyUI();
			}
			else if(this.status.missing_packages) {
				this.showPackagesNotInstalled();
			}
			else if(!this.status.https) {
				this.showBlocked();
			}
			else if(this.status.allowed_accounts) {
				this.showNoAccount();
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

	isReadyForComfyAccount() {
		const { allowed_accounts, https, login_session, missing_packages, protected: usable } = this.status;
		return allowed_accounts == "some" && usable && !missing_packages && https && ["always", "non-loopback"].includes(login_session);
	}

	async logInWithComfyAccount() {
		const answer = await this.client.logInWithComfyAccount();
		this.status.logged_in = !answer.error;
		if(this.status.logged_in || answer.error == "not_signed_in") {
			return this.status.logged_in;
		}
		return await this.untilClosed(() => this.showComfyProblem(answer));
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

	show({ kind = "info", body = [], footer = [button("primary", "Close", () => this.close())], wide, withLockAdvice, ...message }) {
		this.closeFrame();
		const lockAdvice = withLockAdvice ? this.lockAdvice() : [];
		this.frame = buildMessageFrame({ kind, body: [...body, ...lockAdvice], footer, wide: wide || lockAdvice.length > 0, ...message, close: () => this.close() });
		trapFocus(this.frame, () => this.close(), "button:enabled, input, a");
		this.frame.querySelector("input, .cm-message-primary").focus();
	}

	showComfyProblem(answer) {
		if(answer.error == "frontend_too_old") {
			this.showFrontendTooOld();
		}
		else if(answer.error == "account_not_allowed") {
			this.showAccountNotAllowed(answer.account);
		}
		else {
			const [title, text] = COMFY_PROBLEMS[answer.error]?.(answer) ?? ["The login did not work", `The Manager did not accept the login (${answer.error}). The terminal of ComfyUI says more. Reload the page, then open the Manager again.`];
			this.show({ kind: "error", title, body: [paragraph(text)] });
		}
	}

	showFrontendTooOld() {
		const { on_this_machine: here, server } = this.status;
		this.show({
			kind: "warning",
			title: "The ComfyUI frontend is too old for this login",
			body: [
				paragraph("The Manager login uses the Comfy account that is signed in to ComfyUI in this browser. The frontend of this ComfyUI cannot tell the Manager which account that is, so the Manager is off for now. The rest of ComfyUI works."),
				paragraph("Update ComfyUI together with its requirements, which include the frontend. Restart it, then reload this page."),
				messageHint("To log in with the password instead, take ", code(here ? server.accounts_path : ACCOUNTS_FILE), " away and restart ComfyUI."),
				here ? "" : paragraph(ON_ITS_MACHINE)
			]
		});
	}

	showAccountNotAllowed(account) {
		const { on_this_machine: here, server } = this.status;
		this.show({
			kind: "warning",
			title: "This Comfy account may not use the Manager",
			body: [
				paragraph("You are signed in to ComfyUI as ", code(account), ", and ", code(ACCOUNTS_FILE), " of this ComfyUI does not name this account. The rest of ComfyUI works."),
				choices("Do one of these, then open the Manager again",
					reasonItem("Use another account", ["Sign out in ComfyUI and sign in with an account that may use the Manager."]),
					reasonItem("Allow this account", here ? ["Add it to ", code(server.accounts_path), " and restart ComfyUI."] : [`Ask the owner of this ComfyUI to add it to ${ACCOUNTS_FILE} and restart ComfyUI.`]))
			]
		});
	}

	lockAdvice() {
		const { server } = this.status;
		if(!server?.accounts_writable) {
			return [];
		}
		return [
			messageHint("Recommended: lock the permissions of ", code(ACCOUNTS_FILE), ", so that the account that runs ComfyUI can read it and cannot change it.",
				server.lock_accounts ? "" : " On Windows this is done in the Properties of the file, under Security."),
			server.lock_accounts ? messageDetail(server.lock_accounts) : ""
		];
	}

	showCannotBeDisabled() {
		const { on_this_machine: here, server } = this.status;
		this.show({
			kind: "error",
			title: "The Manager is off: the login cannot be disabled",
			wide: here,
			withLockAdvice: true,
			body: [
				paragraph("The login cannot be disabled while ", code(ACCOUNTS_FILE), " exists. The Manager is off until this is put right. The rest of ComfyUI works."),
				here ? paragraph(...(server.wrong_value ? [code(`login_session = ${server.wrong_value}`), " is"] : [code("login_session"), " is not set, which means ", code("disable"), ","]),
					" in ", code(server.config_path), ". The allowed accounts are in ", code(server.accounts_path), ".") : "",
				choices("Do one of these, then restart ComfyUI",
					reasonItem("Keep the login", ["In config.ini of the Manager, set login_session to always or non-loopback."]),
					reasonItem("Use the Manager with no login", [`Take ${ACCOUNTS_FILE} away.`])),
				here ? "" : paragraph(ON_ITS_MACHINE)
			]
		});
	}

	showAccountsUnreadable() {
		const { on_this_machine: here, server } = this.status;
		this.show({
			kind: "error",
			title: `The Manager is off: ${ACCOUNTS_FILE} cannot be read`,
			wide: here,
			withLockAdvice: true,
			body: [
				paragraph(code(ACCOUNTS_FILE), " names the Comfy accounts that may log in to the Manager. It cannot be read, so the Manager is off until this is put right. The rest of ComfyUI works."),
				step("Put the file right, then restart ComfyUI", ...(here ? ["It is ", code(server.accounts_path), ". "] : []),
					"It has to be a text file in UTF-8 with one Comfy account on a line, and the account that runs ComfyUI has to be able to read it."),
				here ? "" : paragraph(ON_ITS_MACHINE)
			]
		});
	}

	showNoAccount() {
		const { login_session, on_this_machine: here, server } = this.status;
		this.show({
			kind: "warning",
			title: "Allow a Comfy account first",
			wide: here,
			withLockAdvice: true,
			body: [
				paragraph(code(ACCOUNTS_FILE), " names the Comfy accounts that may log in to the Manager, and it names no account yet. ",
					`So the Manager is off${login_session == "non-loopback" ? " for other machines" : ""}. The rest of ComfyUI works.`),
				step("1. Put an account into the file", ...(here ? ["Open ", code(server.accounts_path), "."] : ["On the machine that runs ComfyUI, open ", code(ACCOUNTS_FILE), " next to config.ini of the Manager."]),
					" Write the e-mail address of the Comfy account, one account on a line. The file then reads like this."),
				messageDetail("you@example.com"),
				step("2. Restart ComfyUI", "The file is read when ComfyUI starts."),
				paragraph("To log in with the password, take ", code(here ? server.accounts_path : ACCOUNTS_FILE), " away and restart ComfyUI."),
				here ? "" : paragraph(ON_ITS_MACHINE)
			]
		});
	}

	showInvalid() {
		const { allowed_accounts, on_this_machine: here, server } = this.status;
		this.show({
			kind: "error",
			title: "The Manager is off: wrong login_session value",
			withLockAdvice: true,
			body: [
				paragraph(code("login_session"), " in config.ini of the Manager has a value the Manager does not know, so the Manager is off. ",
					...(here ? ["It reads ", code(`login_session = ${server.wrong_value}`), " in ", code(server.config_path), ". "] : []), "The rest of ComfyUI works."),
				choices("Set it to one of these, then restart ComfyUI",
					reasonItem("disable", [allowed_accounts ? `No login. Possible only when there is no ${ACCOUNTS_FILE}.` : "No login. The Manager works as it always did."]),
					reasonItem("always", ["Every browser needs a login."]),
					reasonItem("non-loopback", ["A browser on the machine that runs ComfyUI needs no login. Every other browser does."])),
				here ? "" : paragraph(ON_ITS_MACHINE)
			]
		});
	}

	showOldComfyUI() {
		const others = this.status.login_session == "non-loopback";
		this.show({
			kind: "warning",
			title: "The Manager login needs a newer ComfyUI",
			withLockAdvice: true,
			body: [
				paragraph(others
					? "The Manager login is on for other machines, but this ComfyUI lets every browser read the files of the login. So for now the Manager works only in a browser on the machine that runs ComfyUI, at localhost or 127.0.0.1. The rest of ComfyUI works."
					: "The Manager login is on, but this ComfyUI lets every browser read the files of the login. So the Manager is off for now. The rest of ComfyUI works."),
				paragraph("Update ComfyUI on the machine that runs it, then start it again."),
				this.howToTurnOff()
			]
		});
	}

	showPackagesNotInstalled() {
		const { login_session, missing_packages, on_this_machine: here, server } = this.status;
		const others = login_session == "non-loopback";
		this.show({
			kind: "warning",
			title: "The Manager login needs a Python package",
			wide: here,
			withLockAdvice: true,
			body: [
				paragraph(`The Manager login is on${others ? " for other machines" : ""}, but the login with a Comfy account needs `, ...missing_packages.flatMap((name, i) => [i ? " and " : "", code(name)]), ", which this ComfyUI does not have. ",
					others ? "So for now the Manager works only in a browser on the machine that runs ComfyUI, at localhost or 127.0.0.1." : "So the Manager is off for now.", " The rest of ComfyUI works."),
				...(here ? [
					step("1. Install it", ...openShell(server.system)),
					messageDetail(server.install_packages),
					step("2. Restart ComfyUI", "Then open the Manager again.")
				] : [paragraph("This is done on the machine that runs ComfyUI. Open ", ...this.placeOfTheLines(), " in a browser on that machine: it shows the line to paste.")]),
				this.howToTurnOff()
			]
		});
	}

	howToTurnOff() {
		return messageHint("To use the Manager without a login instead, ", ...(this.status.allowed_accounts ? ["take ", code(ACCOUNTS_FILE), " away and "] : []), "set ", code("login_session = disable"), " in config.ini of the Manager.");
	}

	placeOfTheLines() {
		return this.status.login_session == "non-loopback" ? [code("/api/manager/auth/page"), " of ComfyUI"] : ["the Manager"];
	}

	showBlocked() {
		const { login_session, on_this_machine: here, server } = this.status;
		const others = login_session == "non-loopback";
		const what = paragraph(others
			? "The Manager login is on for other machines, and it works only over HTTPS. This ComfyUI was started over HTTP, so for now the Manager works only in a browser on the machine that runs ComfyUI, at localhost or 127.0.0.1. The rest of ComfyUI works."
			: "The Manager login is on, and it works only over HTTPS. This ComfyUI was started over HTTP, so the Manager is off for now. The rest of ComfyUI works.");
		const off = this.howToTurnOff();
		if(!here) {
			const elsewhere = paragraph("This is done on the machine that runs ComfyUI. Open ", ...this.placeOfTheLines(), " in a browser on that machine: it shows the lines to paste.");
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
			withLockAdvice: true,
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
	logInWithComfyAccount() {
		return this.untilClosed(() => this.show({
			icon: "mdi-lock-outline",
			title: "Open the Manager in ComfyUI",
			withLockAdvice: true,
			body: [
				paragraph("The Manager login uses the Comfy account that is signed in to ComfyUI in this browser. Open ComfyUI, sign in there and open the Manager.")
			],
			footer: [button("primary", "Open ComfyUI", openComfyUI)]
		}));
	}

	loginOfOthers() {
		const { allowed_accounts, password_set } = this.status;
		if(allowed_accounts == "none") {
			return ["Other machines need a Comfy account that ", code(ACCOUNTS_FILE), " names, and it names none yet. ", link("Show what to do", () => this.showNoAccount())];
		}
		if(allowed_accounts) {
			return ["Other machines log in with a Comfy account that ", code(ACCOUNTS_FILE), " names."];
		}
		return [password_set ? "The password for other machines is set." : "Other machines need a password, and none is set yet."];
	}

	whyOthersAreOff() {
		const { https, missing_packages, protected: usable } = this.status;
		if(!usable) {
			return paragraph("Other machines cannot use the Manager yet. The login needs a newer ComfyUI.");
		}
		if(missing_packages) {
			return paragraph("Other machines cannot use the Manager yet. The login with a Comfy account needs a Python package that this ComfyUI does not have. ",
				link("Show the line to paste", () => this.showPackagesNotInstalled()));
		}
		return https ? "" : paragraph("Other machines cannot use the Manager yet. The login works only over HTTPS, and this ComfyUI was started over HTTP. ",
			link("Show the lines to paste", () => this.showBlocked()));
	}

	showNoLoginNeeded() {
		return this.untilClosed(() => {
			const { allowed_accounts, https, protected: usable } = this.status;
			this.show({
				title: "You need no login here",
				withLockAdvice: true,
				body: [
					paragraph("This browser is on the machine that runs ComfyUI, so the Manager works in it without a login.", ...(usable ? [" ", ...this.loginOfOthers()] : [])),
					this.whyOthersAreOff()
				],
				footer: [...(usable && !allowed_accounts ? [button("secondary", "Set a password", () => this.startSetup())] : []), button("primary", "Open ComfyUI", openComfyUI)]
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
				body: [paragraph("Go back to ComfyUI. The Manager works now."), messageHint(`The session ends when you log out, ${this.status.allowed_accounts ? "" : "when the password is set again, "}or when ComfyUI restarts.`)],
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
