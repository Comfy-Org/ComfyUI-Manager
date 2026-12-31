const utf8 = new TextEncoder();
const hex = (bytes) => Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
const toBase64 = (bytes) => btoa(String.fromCharCode(...bytes));
const fromBase64 = (text) => Uint8Array.from(atob(text), (char) => char.charCodeAt(0));

async function sha256(data) {
	return new Uint8Array(await crypto.subtle.digest("SHA-256", data));
}

async function hmac(key, message) {
	const imported = await crypto.subtle.importKey("raw", key, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
	return new Uint8Array(await crypto.subtle.sign("HMAC", imported, message));
}

async function pbkdf2(password, salt, iterations) {
	const imported = await crypto.subtle.importKey("raw", password, "PBKDF2", false, ["deriveBits"]);
	return new Uint8Array(await crypto.subtle.deriveBits({ name: "PBKDF2", hash: "SHA-256", salt, iterations }, imported, 256));
}

// What SCRAM takes as the password. The same letters can come as different bytes from another system, so they are normalized.
export async function firstHash(hashKey, typed) {
	const key = Uint8Array.from(hashKey.replaceAll("-", "").match(/../g), (byte) => parseInt(byte, 16));
	return hex(await hmac(key, utf8.encode(typed.normalize("NFKC"))));
}

export async function scramKeys(password, salt, rounds) {
	const salted = await pbkdf2(utf8.encode(password), fromBase64(salt), rounds);
	const clientKey = await hmac(salted, utf8.encode("Client Key"));
	return { clientKey, storedKey: await sha256(clientKey), serverKey: await hmac(salted, utf8.encode("Server Key")) };
}

export async function scramProof({ clientKey, storedKey, serverKey }, authMessage) {
	const signature = await hmac(storedKey, utf8.encode(authMessage));
	return {
		proof: toBase64(clientKey.map((byte, i) => byte ^ signature[i])),
		serverFinal: `v=${toBase64(await hmac(serverKey, utf8.encode(authMessage)))}`
	};
}

export class LoginClient {
	constructor(fetchAuth, comfyAccount) {
		this.fetchAuth = fetchAuth;
		this.comfyAccount = comfyAccount;
	}

	async status() {
		const response = await this.fetchAuth("status", { cache: "no-store" });
		if(!response.ok) {
			throw new Error(`HTTP ${response.status} ${response.statusText}`.trim());
		}
		return await response.json();
	}

	async post(path, body) {
		const response = await this.fetchAuth(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
		return await response.json().catch(() => ({ error: `HTTP ${response.status}` }));
	}

	async logIn(typed) {
		const clientFirst = `n=manager,r=${toBase64(crypto.getRandomValues(new Uint8Array(18)))}`;
		const { server_first, ...refused } = await this.post("challenge", { client_first_bare: clientFirst });
		if(refused.error) {
			return refused;
		}

		const { r, s, i, k } = Object.fromEntries(server_first.split(",").map((part) => [part[0], part.slice(2)]));
		const clientFinal = `c=biws,r=${r}`;
		const keys = await scramKeys(await firstHash(k, typed), s, Number(i));
		const { proof, serverFinal } = await scramProof(keys, `${clientFirst},${server_first},${clientFinal}`);
		const answer = await this.post("login", { client_final_no_proof: clientFinal, proof });
		if(!answer.error && answer.server_final != serverFinal) {
			return { error: "unknown_server" };
		}
		return answer;
	}

	async proveComfyAccount() {
		const { nonce, ...refused } = await this.post("comfy/nonce", {});
		return refused.error ? refused : await this.comfyAccount.requestInstanceToken(nonce);
	}

	async logInWithComfyAccount() {
		if(!this.comfyAccount.canRequestInstanceToken()) {
			return { error: "frontend_too_old" };
		}

		let proof = await this.proveComfyAccount();
		if(proof.status == "sign_in_required") {
			await this.comfyAccount.openSignInDialog();
			proof = await this.proveComfyAccount();
		}
		if(proof.status == "ok") {
			return await this.post("comfy/login", { token: proof.token });
		}
		if(proof.status == "sign_in_required") {
			return { error: this.comfyAccount.isLoggedIn() ? "signed_in_with_api_key" : "not_signed_in" };
		}
		return { error: proof.status, ...proof };
	}

	async setPassword(resetToken, typed) {
		// browsers have it only over HTTPS and at localhost, and a browser that needs no login can be at http://0.0.0.0:8188
		if(!crypto.subtle) {
			return { error: "no_crypto" };
		}

		const { k, s, i, ...refused } = await this.post("setup/begin", {});
		if(refused.error) {
			return refused;
		}

		const keys = await scramKeys(await firstHash(k, typed), s, i);
		const record = { hash_key: k, stored_key: toBase64(keys.storedKey), server_key: toBase64(keys.serverKey) };
		const signature = await hmac(utf8.encode(resetToken), utf8.encode(`setup,${k},${s},${i},${record.stored_key},${record.server_key}`));
		return await this.post("setup/finish", { ...record, signature: toBase64(signature) });
	}

	logOut() {
		return this.post("logout", {});
	}
}
