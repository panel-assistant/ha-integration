// src/translations/index.mjs
var e = Object.freeze({
	en: { broadcast: {
		heading: "Broadcast",
		description: "Hold a button and speak to the panels in your home.",
		rooms: "Rooms",
		roomOffline: "{room} (offline)",
		noRooms: "There are no panels to broadcast to yet.",
		roomsFailed: "The rooms could not be loaded. Press the button to try again.",
		pickRoom: "Choose at least one room first.",
		idle: "Hold to talk",
		starting: "Starting…",
		live: "Speak now",
		finishing: "Finishing…",
		needsHttps: "The microphone only works when Home Assistant is opened over HTTPS.",
		panelApp: "Sending from this panel is not available yet.",
		microphoneFailed: "The microphone could not be used. Check that one is connected and that this browser is allowed to use it.",
		nothingSent: "Nothing was sent. Keep holding the button while you speak.",
		startFailed: "The broadcast could not start. Try again.",
		connectionLost: "The connection to Home Assistant was lost. Try again when it is back.",
		limitReached: "The {seconds}-second limit was reached.",
		noResult: "No result came back from the rooms.",
		result: "{room}: {result}",
		resultPlayed: "Sent",
		resultOffline: "Offline",
		resultInterrupted: "Interrupted",
		resultFailed: "Did not play"
	} },
	cs: {},
	da: {},
	de: {},
	es: {},
	fi: {},
	fr: {},
	hu: {},
	it: {},
	nb: {},
	nl: {},
	pl: {},
	pt: {},
	"pt-BR": {},
	ro: {},
	sv: {},
	uk: {},
	"zh-Hans": {},
	"zh-Hant": {}
}), t = e.en, n = Object.keys(e);
function r(e) {
	if (typeof e != "string") return "en";
	let t = e.trim().replaceAll("_", "-").toLowerCase(), r = t.split("-")[0];
	return r === "pt" ? /^pt-br(?:-|$)/.test(t) ? "pt-BR" : t === "pt" || /^pt-pt(?:-|$)/.test(t) ? "pt" : "en" : r === "zh" ? /^zh-hans(?:-|$)/.test(t) ? "zh-Hans" : /^zh-(?:hant|tw|hk|mo)(?:-|$)/.test(t) ? "zh-Hant" : t === "zh" || /^zh-(?:cn|sg)(?:-|$)/.test(t) ? "zh-Hans" : "en" : t === "no" || /^no-no(?:-|$)/.test(t) ? "nb" : n.includes(r) ? r : "en";
}
var i = /* @__PURE__ */ new WeakMap();
function a(e) {
	return [...e.matchAll(/\{([A-Za-z_]+)\}/g)].map((e) => e[1]).sort().join(",");
}
function o(n, o, s = e) {
	let c = t[n], l = r(o), u = s[l]?.[n], d = {}, f = {};
	for (let [e, t] of Object.entries(c)) {
		let n = u?.[e], r = typeof n == "string" && (n || !t) && a(n) === a(t);
		r && (d[e] = n), (r || !e.includes(".")) && (f[e] = r ? n : t);
	}
	return i.set(f, {
		english: c,
		locale: l,
		available: d
	}), f;
}
function s(e, t) {
	return e.replace(/\{([A-Za-z_]+)\}/g, (e, n) => Object.hasOwn(t, n) ? String(t[n]) : e);
}
// src/dom-update.mjs
function c(e, t) {
	let n = String(t ?? "");
	e.textContent !== n && (e.textContent = n);
}
function l(e, t, n) {
	n == null || n === !1 ? e.getAttribute(t) !== null && e.removeAttribute(t) : e.getAttribute(t) !== String(n) && e.setAttribute(t, String(n));
}
function u(e, t) {
	e.disabled !== !!t && (e.disabled = !!t);
}
function d(e, t, n, r, i) {
	let a = /* @__PURE__ */ new Map();
	for (let t of e.children) t.rowKey !== void 0 && a.set(t.rowKey, t);
	let o = t.map((e) => {
		let t = n(e), o = r(e), s = a.get(t);
		return a.delete(t), s && s.rowSignature === o || (s = i(e, () => s.item), s.rowKey = t, s.rowSignature = o), s.item = e, s;
	}), s = new Set(o);
	for (let t of Array.from(e.children)) s.has(t) || e.removeChild(t);
	return o.forEach((t, n) => {
		e.children[n] !== t && e.insertBefore(t, e.children[n] ?? null);
	}), o;
}
// src/dom-build.mjs
function f(e, t, n) {
	let r = document.createElement(e);
	return t !== void 0 && (r.textContent = t), n && r.setAttribute("class", n), r;
}
// src/broadcast-audio.mjs
var p = 16e3;
p * .04;
function m(e, t) {
	let n = 0, r = 0, i = 0;
	return (a) => {
		let o = [];
		for (let s of a) {
			if (n += s, r += 1, i += t, i < e) continue;
			let a = Math.max(-32768, Math.min(32767, Math.round(n / r * 32768)));
			for (; i >= e; i -= e) o.push(a);
			n = 0, r = 0;
		}
		return Int16Array.from(o);
	};
}
function h(e = 640) {
	let t = new Int16Array(e), n = 0;
	return {
		push(r) {
			let i = [];
			for (let a of r) t[n++] = a, n === e && (i.push(t), t = new Int16Array(e), n = 0);
			return i;
		},
		flush() {
			let r = n ? [t] : [];
			return t = new Int16Array(e), n = 0, r;
		}
	};
}
function g(e, t = /* @__PURE__ */ new Int16Array()) {
	let n = new Uint8Array(1 + t.length * 2);
	n[0] = e;
	let r = new DataView(n.buffer);
	return t.forEach((e, t) => r.setInt16(1 + t * 2, e, !0)), n;
}
// src/broadcast-card.mjs
var _ = "panel-assistant-broadcast", v = [
	"__panelAssistantWebView",
	"__panelMicrophone",
	"__panelMicrophoneState",
	"__panelNotifications",
	"__panelNotificationAdmission"
], y = 3 * p / 640, b = 1e4, x = {
	played: "resultPlayed",
	offline: "resultOffline",
	interrupted: "resultInterrupted",
	failed: "resultFailed"
}, S = "<style>\n  .box{padding:0 16px 16px;color:var(--primary-text-color)}\n  button{font:inherit;min-height:48px;border-radius:12px;cursor:pointer}\n  button:disabled{opacity:.5;cursor:default}\n  #rooms button[aria-pressed=true]:disabled{opacity:1}\n  button:focus-visible{outline:2px solid var(--primary-text-color);outline-offset:2px}\n  #rooms{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:12px}\n  #rooms button{padding:0 16px;background:none;border:1px solid var(--divider-color);color:var(--secondary-text-color);overflow-wrap:anywhere}\n  #rooms button[aria-pressed=true]{border-color:var(--primary-color);color:var(--primary-text-color)}\n  #rooms button[aria-pressed=true]::before{content:\"✓ \";color:var(--primary-color)}\n  #talk{width:100%;min-height:72px;border:0;font-weight:600;background:var(--primary-color);color:var(--text-primary-color,#fff);touch-action:none;user-select:none;-webkit-user-select:none;-webkit-touch-callout:none}\n  #talk.live{background:var(--error-color)}\n  #status{margin:12px 0 0}\n  #status:empty{display:none}\n  #status.spoken{position:absolute;width:1px;height:1px;margin:0;overflow:hidden;clip-path:inset(50%)}\n  #results{list-style:none;margin:12px 0 0;padding:0;color:var(--secondary-text-color)}\n  #results:empty{display:none}\n</style>\n<ha-card id=\"card\"><div class=\"box\">\n  <div id=\"rooms\" role=\"group\"></div>\n  <button id=\"talk\" type=\"button\"></button>\n  <div aria-live=\"polite\"><p id=\"status\"></p><ul id=\"results\"></ul></div>\n</div></ha-card>", C = () => v.some((e) => e in window), w = () => window.isSecureContext && !!navigator.mediaDevices?.getUserMedia;
function T(e) {
	e.processor && (e.processor.onaudioprocess = null, e.processor.disconnect());
	for (let t of e.stream?.getTracks() ?? []) t.stop();
	e.context?.close().catch(() => {}), e.processor = e.stream = e.context = null;
}
var E = class extends HTMLElement {
	#e;
	#t;
	#n;
	#r = o("broadcast", "en");
	#i = null;
	#a = !1;
	#o = /* @__PURE__ */ new Set();
	#s = null;
	#c = null;
	#l = null;
	#u = [];
	#d = !1;
	#f = (e) => this.shadowRoot.querySelector(`#${e}`);
	static getStubConfig() {
		return {};
	}
	constructor() {
		super(), this.attachShadow({ mode: "open" }), this.shadowRoot.innerHTML = S;
		let e = this.#f("talk");
		e.addEventListener("pointerdown", (t) => {
			t.button === 0 && (t.preventDefault(), e.setPointerCapture(t.pointerId), this.#c = t.pointerId, this.#y());
		});
		for (let t of [
			"pointerup",
			"pointercancel",
			"lostpointercapture",
			"blur"
		]) e.addEventListener(t, this.#T);
		e.addEventListener("keydown", (e) => {
			(e.key === " " || e.key === "Enter") && (e.preventDefault(), e.repeat || this.#y());
		}), e.addEventListener("pointermove", (e) => {
			e.pointerType !== "touch" && !(e.buttons & 1) && e.pointerId === this.#c && this.#T();
		}), e.addEventListener("keyup", this.#T), e.addEventListener("contextmenu", (e) => e.preventDefault());
	}
	setConfig(e) {
		this.#t = typeof e?.title == "string" ? e.title : void 0, this.#O();
	}
	getCardSize() {
		return 3;
	}
	set hass(e) {
		this.#e = e;
		let t = e.locale?.language ?? e.language;
		t !== this.#n && (this.#n = t, this.#r = o("broadcast", t), this.#O()), this.#p();
	}
	connectedCallback() {
		this.#p();
	}
	disconnectedCallback() {
		this.#T(), this.#d && this.#m("removeEventListener"), this.#d = !1;
	}
	#p() {
		this.#d || !this.#e || !this.isConnected || (this.#d = !0, this.#m("addEventListener"), this.#_());
	}
	#m(e) {
		this.#e.connection[e]("ready", this.#_), this.#e.connection[e]("disconnected", this.#g), document[e]("visibilitychange", this.#h);
		for (let t of ["pagehide", "blur"]) window[e](t, this.#T);
	}
	#h = () => {
		document.visibilityState === "hidden" ? this.#T() : this.#s || this.#_();
	};
	#g = () => {
		this.#s && this.#E(["connectionLost"]);
	};
	#_ = async () => {
		try {
			this.#i = await this.#e.callWS({ type: "panel_assistant/broadcast/rooms" }), this.#a = !1;
		} catch {
			this.#a = !0;
		}
		this.#l?.[0] === "pickRoom" && this.#i?.some((e) => this.#v(e)) && (this.#l = null), this.#O();
	};
	#v(e) {
		return e.available && !this.#o.has(e.id);
	}
	#y() {
		if (this.#s || !this.#e || C() || !w()) return;
		if (!this.#i?.length) {
			this.#_();
			return;
		}
		let e = this.#i.filter((e) => this.#v(e)), { connection: t } = this.#e;
		this.#u = [], this.#l = e.length ? t.connected === !1 ? ["connectionLost"] : null : ["pickRoom"], this.#l ? e.length || this.#_() : (this.#s = {
			phase: "starting",
			rooms: e,
			connection: t,
			pending: [],
			framer: h(),
			frames: 0,
			maxSeconds: 60
		}, this.#s.context = new AudioContext(), this.#s.context.resume().catch(() => {}), this.#b(this.#s)), this.#O();
	}
	async #b(e) {
		try {
			if (e.stream = await navigator.mediaDevices.getUserMedia({ audio: {
				channelCount: 1,
				echoCancellation: !0,
				noiseSuppression: !0,
				autoGainControl: !0
			} }), this.#s !== e) {
				T(e);
				return;
			}
			let { context: t } = e, n = m(t.sampleRate, p), r = e.processor = t.createScriptProcessor(4096, 1, 1), i = t.createGain();
			i.gain.value = 0, r.onaudioprocess = (t) => this.#S(e, n(t.inputBuffer.getChannelData(0))), t.createMediaStreamSource(e.stream).connect(r), r.connect(i), i.connect(t.destination);
		} catch {
			this.#s === e && this.#E(["microphoneFailed"]);
		}
	}
	#x(e) {
		e.subscription = e.connection.subscribeMessage((t) => this.#w(e, t), {
			type: "panel_assistant/broadcast/start",
			rooms: e.rooms.map((e) => e.id)
		}, { resubscribe: !1 }), e.subscription.catch(() => {
			this.#s === e && this.#E(["startFailed"]);
		});
	}
	#S(e, t) {
		e.phase === "starting" && (e.phase = "live", this.#x(e), this.#O());
		let n = e.framer.push(t);
		e.frames += n.length, e.pending.push(...n), this.#C(e), e.pending.length > y && e.pending.splice(0, e.pending.length - y), e.frames * 640 >= e.maxSeconds * 16e3 && (this.#l = ["limitReached", { seconds: e.maxSeconds }], this.#T());
	}
	#C(e) {
		if (e.handler === void 0) return;
		let { socket: t } = e.connection;
		for (let n of e.pending.splice(0)) t.send(g(e.handler, n));
		e.phase === "finishing" && t.send(g(e.handler));
	}
	#w(e, t) {
		this.#s === e && (t.kind === "ready" ? (e.handler = t.handler, e.maxSeconds = t.max_seconds, this.#C(e)) : t.kind === "end" && (this.#u = e.rooms.map((e) => ({
			id: e.id,
			name: e.name,
			result: t.rooms[e.id]
		})), this.#E(this.#l)));
	}
	#T = () => {
		this.#c = null;
		let e = this.#s;
		e && e.phase !== "finishing" && (e.phase === "starting" ? this.#E(["nothingSent"]) : (e.phase = "finishing", T(e), e.pending.push(...e.framer.flush()), e.timer = setTimeout(() => this.#E(["noResult"]), b), this.#C(e), this.#O()));
	};
	#E(e) {
		let t = this.#s;
		this.#s = null, this.#l = e, clearTimeout(t.timer), T(t), t.subscription?.then((e) => e()).catch(() => {}), this.#O(), this.#_();
	}
	#D() {
		let e = this.#r;
		if (!this.#s) {
			if (C()) return e.panelApp;
			if (!w()) return e.needsHttps;
			if (!this.#l && !this.#i && this.#a) return e.roomsFailed;
			if (!this.#l && this.#i?.length === 0) return e.noRooms;
		}
		return this.#l ? s(e[this.#l[0]], this.#l[1] ?? {}) : "";
	}
	#O() {
		let e = this.#r;
		l(this.#f("card"), "header", this.#t ?? e.heading), l(this.#f("rooms"), "aria-label", e.rooms);
		let t = d(this.#f("rooms"), this.#i ?? [], (e) => e.id, (e) => JSON.stringify([e, this.#n]), (t) => {
			let n = f("button", t.available ? t.name : s(e.roomOffline, { room: t.name }));
			return n.setAttribute("type", "button"), n.addEventListener("click", () => {
				!t.available || this.#s || (this.#o.delete(t.id) || this.#o.add(t.id), this.#s || (this.#l = null), this.#O());
			}), n;
		}), n = this.#s?.rooms;
		for (let e of t) l(e, "aria-pressed", String(n ? n.some((t) => t.id === e.item.id) : this.#v(e.item))), u(e, !!n || !e.item.available);
		let r = this.#f("talk"), i = this.#s?.phase;
		c(r, e[i ?? "idle"]), l(r, "class", i), u(r, C() || !w());
		let a = this.#D();
		c(this.#f("status"), a || e[i]), l(this.#f("status"), "class", !a && i ? "spoken" : null), d(this.#f("results"), this.#u, (e) => e.id, (e) => JSON.stringify([e, this.#n]), (t) => f("li", s(e.result, {
			room: t.name,
			result: e[x[t.result] ?? x.failed]
		})));
	}
};
if (customElements.get(_) || customElements.define(_, E), window.customCards ??= [], !window.customCards.some((e) => e.type === _)) {
	let { heading: e, description: t } = o("broadcast", document.documentElement?.lang);
	window.customCards.push({
		type: _,
		name: e,
		description: t,
		preview: !1
	});
}
export { v as PANEL_APP_GLOBALS };
