import { rendererPanel } from './shell-session.mjs';
import { verifyApkBundle } from './apk-verifier.mjs';
import { displaySizing } from './display-provisioning.mjs';
import { MAX_FEED_BYTES, MAX_TAG_LENGTH, isBuildTag, isGithubTag } from './release-identity.mjs';
import { exactKeys, newNonce, parseSavedWifi } from './shared.mjs';

// How long a Home Assistant page that answers may take to do so.
const ANSWER_MS = 10000;

const fail = () => { throw new Error('handoff_invalid'); };

export function handoffOptions(hash) {
  if (!hash) return null;
  const query = new URLSearchParams(hash.slice(1));
  if ([...query.keys()].sort().join(',') !== 'ha_origin,nonce,rc') fail();
  const origin = query.get('ha_origin'), nonce = query.get('nonce'), rc = query.get('rc');
  const url = new URL(origin);
  if (!['http:', 'https:'].includes(url.protocol) || url.origin !== origin ||
      !/^[0-9a-f]{32}$/.test(nonce) || nonce.length !== 32 ||
      (rc !== '' && !isGithubTag(rc) && !isBuildTag(rc))) fail();
  return Object.freeze({ origin, nonce, expectedRcTag: rc || null });
}

// A feed build arrives as the signed feed; a GitHub release as its four signed
// files. The authenticated selected tag decides which shape is acceptable.
const GITHUB_BYTES = { checksum: 512, checksumSignature: 256, descriptor: 4096, descriptorSignature: 256 };
const FEED_BYTES = { feed: MAX_FEED_BYTES, feedSignature: 256 };

function snapshot(message) {
  const limits = isBuildTag(message.bundle?.tag) ? FEED_BYTES : GITHUB_BYTES;
  if (!exactKeys(message, ['type', 'nonce', 'bundle', 'apk']) ||
      !exactKeys(message.bundle, ['tag', ...Object.keys(limits)])) fail();
  const bundle = { tag: message.bundle.tag };
  if (typeof bundle.tag !== 'string' || bundle.tag.length > MAX_TAG_LENGTH) fail();
  for (const [key, maximum] of Object.entries(limits)) {
    const value = message.bundle[key];
    if (!(value instanceof Uint8Array) || value.byteLength < 1 || value.byteLength > maximum ||
        (typeof SharedArrayBuffer !== 'undefined' && value.buffer instanceof SharedArrayBuffer)) fail();
    bundle[key] = value.slice();
  }
  if (!(message.apk instanceof Blob)) fail();
  const size = Object.getOwnPropertyDescriptor(Blob.prototype, 'size').get.call(message.apk);
  if (size < 1 || size > 64 * 1024 * 1024) fail();
  const apk = Blob.prototype.slice.call(message.apk, 0, size);
  return { bundle, apk };
}

// Signed bytes prove the artifact; fresh admission from the live PA opener
// proves current channel and protocol eligibility at transaction boundaries.
// `verificationKey` replaces the embedded release key in tests only.
export function receiveReleaseHandoff({ windowObject = window,
  options = handoffOptions(windowObject.location.hash), timeoutMs = 300000,
  verificationKey = undefined, onStop = () => {} } = {}) {
  if (!options || !windowObject.opener || !windowObject.isSecureContext ||
      !Number.isSafeInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > 300000) fail();
  // An older opener has only the default APK and rejects unknown ready fields.
  const query = new URLSearchParams(windowObject.location.search);
  const rendererAware = query.get('renderer') === '1';
  const source = windowObject.opener;
  let stopped = false, received = false, timer, watch, unanswered, rejectCompletion, pending;
  // Listening goes on: a stop still matters after an ordinary error, while Try again is on screen.
  const cleanup = () => { clearTimeout(timer); clearTimeout(unanswered); clearInterval(watch); };
  const reply = type => source.postMessage({ type, nonce: options.nonce }, options.origin);
  const stop = error => {
    stopped = true;
    cleanup();
    pending?.reject(error);
    pending = undefined;
    rejectCompletion(error);
  };
  const cancel = () => stop(new Error('handoff_cancelled'));
  // Home Assistant's window gave up: say why before anything waiting on it fails.
  const stopFor = code => { onStop(code); stop(new Error('handoff_invalid')); };
  let resolveCompletion;
  const completion = new Promise((resolve, reject) => {
    resolveCompletion = resolve; rejectCompletion = reject;
  });
  void completion.catch(() => {});
  async function receive(event) {
    if (event.origin !== options.origin || event.data?.nonce !== options.nonce) return;
    const stopping = event.data.type === 'ha-paneld/usb-stopped';
    // A page that reloads or closes is gone before its last message arrives, which then has no source.
    if (event.source !== source && !(stopping && event.source === null)) return;
    if (stopping) {
      // Home Assistant's window gave up, so nothing asked of it now or later gets an answer.
      if (!exactKeys(event.data, ['type', 'nonce', 'code']) || typeof event.data.code !== 'string' ||
          !/^[a-z_]{1,48}$/.test(event.data.code)) return;
      stopFor(event.data.code);
      return;
    }
    clearTimeout(unanswered);
    if (stopped) return;
    if (pending?.choosing) {
      if (event.data?.type !== 'ha-paneld/usb-renderer-result' || event.data.requestId !== pending.requestId) return;
      clearTimeout(timer);
      pending.resolve(event.data.variant);
      pending = undefined;
      return;
    }
    if (event.data?.type === 'ha-paneld/usb-admission-result') {
      if (!pending || event.data.requestId !== pending.requestId) return;
      const current = pending;
      pending = undefined;
      clearTimeout(timer);
      if (!exactKeys(event.data, ['type', 'nonce', 'requestId', 'tag', 'apkSha256', 'admitted']) ||
          event.data.tag !== current.tag || event.data.apkSha256 !== current.apkSha256 ||
          event.data.admitted !== true || source.closed) {
        current.reject(new Error('handoff_invalid'));
      } else current.resolve();
      return;
    }
    if (received || event.data?.type !== 'ha-paneld/usb-bundle') return;
    received = true;
    try {
      const selected = snapshot(event.data);
      const verify = async () => {
        if (stopped) fail();
        const release = await verifyApkBundle(selected.bundle, selected.apk,
          { expectedRcTag: options.expectedRcTag ?? selected.bundle.tag }, verificationKey);
        if (stopped) fail();
        return release;
      };
      const release = await verify();
      const chooseRenderer = async (adb, target, identity) => {
        if (source.closed || pending || stopped) fail();
        const panel = await rendererPanel(adb, target, identity);
        if (source.closed || stopped) fail();
        const requestId = newNonce(windowObject.crypto);
        const variant = await new Promise((resolve, reject) => {
          pending = { requestId, resolve, reject, choosing: true };
          timer = setTimeout(() => {
            pending = undefined;
            reject(new Error('handoff_invalid'));
          }, timeoutMs);
          source.postMessage({ type: 'ha-paneld/usb-renderer', nonce: options.nonce,
            requestId, panel }, options.origin);
        });
        if (variant === null) return release;
        if (!exactKeys(variant, ['rendererManifest', 'rendererSignature', 'rendererAbi', 'apk']) ||
            variant.rendererAbi !== target.primaryAbi) fail();
        const { apk, ...companion } = variant;
        selected.bundle = { ...selected.bundle, ...companion };
        selected.apk = apk;
        const verified = await verify();
        if (verified.descriptor.minSdk > target.androidSdk) fail();
        return verified;
      };
      const authenticate = async () => {
        const verified = await verify();
        if (source.closed || pending) fail();
        const requestId = newNonce(windowObject.crypto);
        const { releaseTag: tag, apkSha256 } = verified.descriptor;
        await new Promise((resolve, reject) => {
          pending = { requestId, tag, apkSha256, resolve, reject };
          timer = setTimeout(() => {
            pending = undefined;
            reject(new Error('handoff_invalid'));
          }, Math.min(timeoutMs, 10000));
          try {
            source.postMessage({ type: 'ha-paneld/usb-admission', nonce: options.nonce,
              requestId, tag, apkSha256 }, options.origin);
          } catch {
            clearTimeout(timer);
            pending = undefined;
            reject(new Error('handoff_invalid'));
          }
        });
        if (stopped || source.closed) fail();
        return verified;
      };
      if (stopped) return;
      clearTimeout(timer);
      reply('ha-paneld/usb-verified');
      resolveCompletion(Object.freeze({ release, authenticate, ...(rendererAware ? { chooseRenderer } : {}) }));
    } catch {
      if (stopped) return;
      stopped = true;
      cleanup();
      try { reply('ha-paneld/usb-error'); } catch { /* No credentials or diagnostics are sent. */ }
      rejectCompletion(new Error('handoff_invalid'));
    }
  }
  windowObject.addEventListener('message', receive);
  timer = setTimeout(cancel, timeoutMs);
  // A page that reloaded before this one was listening left no message behind, and the new one
  // never answers. An older Home Assistant page does not say that it answers, so it gets the full wait.
  if (query.get('answers') === '1') unanswered = setTimeout(() => stopFor('no_answer'), Math.min(timeoutMs, ANSWER_MS));
  // A closed tab sends no last message.
  watch = setInterval(() => { if (source.closed) stopFor('cancelled'); }, 1000);
  // Announce WebView policy admission capability so Home Assistant never hands
  // a bundle to an older installer copy that bypasses profile WebView caps.
  try {
    source.postMessage({ type: 'ha-paneld/usb-ready', nonce: options.nonce, webviewAdmit: 1,
      ...(rendererAware ? { rendererAdmit: 1 } : {}) }, options.origin);
  } catch { cancel(); }
  return Object.freeze({ completion, cancel });
}

// Before the browser leaves for the panel's own setup, ask the Home Assistant
// window that opened this page to tell the panel Home Assistant set it up, so
// its wizard skips the steps Home Assistant answers. Never rejects: whatever
// happens, setup still opens, and the outcome goes to the support log. An older
// Home Assistant ignores the request, so a missing acknowledgement ends the
// wait quickly; an acknowledged one waits for the panel's own answer.
export function requestSetupHandover({ windowObject = window, options, address,
  ackMs = 3000, resultMs = 40000, onDisplay = () => {}, onRegistration = () => {} } = {}) {
  return new Promise(resolve => {
    const source = windowObject.opener;
    if (!options || !source || source.closed) { resolve('no_home_assistant_window'); return; }
    let timer;
    const done = outcome => {
      clearTimeout(timer);
      windowObject.removeEventListener('message', receive);
      resolve(outcome);
    };
    function receive(event) {
      if (event.source !== source || event.origin !== options.origin ||
          event.data?.nonce !== options.nonce) return;
      if (event.data.type === 'ha-paneld/usb-handover-accepted') {
        clearTimeout(timer);
        timer = setTimeout(() => done('no_result'), resultMs);
      } else if (event.data.type === 'ha-paneld/usb-handover-result') {
        const outcome = event.data.outcome;
        // A Home Assistant that knows the panel's recommended display size
        // says so here; an older one sends the outcome alone.
        if (displaySizing(event.data.display)) onDisplay(event.data.display);
        if (event.data.registration === 'added_to_another_home_assistant') {
          onRegistration(event.data.registration);
        }
        done(typeof outcome === 'string' && /^[a-z0-9_]{1,48}$/.test(outcome) ? outcome : 'invalid_result');
      }
    }
    windowObject.addEventListener('message', receive);
    timer = setTimeout(() => done('no_reply'), ackMs);
    try {
      source.postMessage({ type: 'ha-paneld/usb-handover', nonce: options.nonce, address }, options.origin);
    } catch { done('no_home_assistant_window'); }
  });
}

// Android's adbkey.pub layout: 524 bytes (64 modulus words, n0inv, modulus,
// R^2, exponent), which is exactly 699 base64 characters and one pad, then one
// space and a printable name.
const KEY = /^([A-Za-z0-9+/]{699}=) ([\x21-\x7e]{1,64})$/;

export function parsePanelAssistantKey(value) {
  const match = typeof value === 'string' ? KEY.exec(value) : null;
  if (!match) return null;
  let raw;
  try { raw = atob(match[1]); } catch { return null; }
  if (new DataView(Uint8Array.from(raw, c => c.charCodeAt(0)).buffer).getUint32(0, true) !== 64) return null;
  return value;
}

// Panel Assistant's public ADB key, from the Home Assistant window that opened
// this page, for the installer to offer at the panel's USB prompt. Never
// rejects: an older Home Assistant ignores the request, and null means connect
// as before, with this browser's own key. The wait outlasts Home Assistant's
// own 10-second fetch, which may be creating the key for the first time; it
// runs while the person plugs the panel in, before Connect needs it.
export function requestPanelAssistantKey({ windowObject = window, options, timeoutMs = 12000 } = {}) {
  return new Promise(resolve => {
    const source = windowObject.opener;
    if (!options || !source || source.closed) { resolve(null); return; }
    let timer;
    const done = key => {
      clearTimeout(timer);
      windowObject.removeEventListener('message', receive);
      resolve(key);
    };
    function receive(event) {
      if (event.source !== source || event.origin !== options.origin ||
          event.data?.nonce !== options.nonce || event.data.type !== 'ha-paneld/usb-adb-key-result') return;
      done(parsePanelAssistantKey(event.data.key));
    }
    windowObject.addEventListener('message', receive);
    timer = setTimeout(() => done(null), timeoutMs);
    try {
      source.postMessage({ type: 'ha-paneld/usb-adb-key', nonce: options.nonce }, options.origin);
    } catch { done(null); }
  });
}

const DISCOVERY_ID = /^[0-9a-f]{64}$/;
function isPanelIdentity(value) {
  return Boolean(value && typeof value === 'object' && !Array.isArray(value) &&
    exactKeys(value, ['discovery_id', 'legacy_discovery_id']) &&
    (value.discovery_id === null || (typeof value.discovery_id === 'string' && DISCOVERY_ID.test(value.discovery_id))) &&
    (value.legacy_discovery_id === null || (typeof value.legacy_discovery_id === 'string' && DISCOVERY_ID.test(value.legacy_discovery_id))));
}

// Ask the Home Assistant window that opened this installer whether the panel's
// observed WebView candidate passes its profile ABI, provider and Chromium cap.
// Fails closed when Home Assistant is gone, older or refuses the candidate.
export function requestWebViewAdmission({ windowObject = window, options, observation, identity, timeoutMs = 10000 } = {}) {
  return new Promise(resolve => {
    const source = windowObject.opener;
    if (!options || !source || source.closed || !observation || typeof observation !== 'object' || !isPanelIdentity(identity)) {
      resolve({ admitted: false, reason: 'policy_unavailable' });
      return;
    }
    const requestId = newNonce(windowObject.crypto);
    let timer;
    const done = verdict => {
      clearTimeout(timer);
      windowObject.removeEventListener('message', receive);
      resolve(verdict);
    };
    function receive(event) {
      if (event.source !== source || event.origin !== options.origin ||
          event.data?.nonce !== options.nonce ||
          event.data?.type !== 'ha-paneld/usb-webview-admit-result' ||
          event.data?.requestId !== requestId) return;
      if (!exactKeys(event.data, ['type', 'nonce', 'requestId', 'admitted', 'reason']) ||
          typeof event.data.admitted !== 'boolean') {
        done({ admitted: false, reason: 'policy_unavailable' });
        return;
      }
      if (event.data.admitted === true) {
        done({ admitted: true, reason: null });
        return;
      }
      const reason = typeof event.data.reason === 'string' && /^[a-z0-9_]{1,48}$/.test(event.data.reason)
        ? event.data.reason : 'policy_unavailable';
      done({ admitted: false, reason });
    }
    windowObject.addEventListener('message', receive);
    timer = setTimeout(() => done({ admitted: false, reason: 'policy_unavailable' }), timeoutMs);
    try {
      source.postMessage({ type: 'ha-paneld/usb-webview-admit', nonce: options.nonce,
        requestId, observation, identity }, options.origin);
    } catch { done({ admitted: false, reason: 'policy_unavailable' }); }
  });
}

// Relay the panel's bounded WebView ownership observation to Home Assistant
// so it survives app removal. Never rejects: an older HA ignores it quietly.
export function requestWebViewMirror({ windowObject = window, options, observation, identity, timeoutMs = 10000 } = {}) {
  const fallback = { mirrored: false, revision: 0, panel_id: null };
  return new Promise(resolve => {
    const source = windowObject.opener;
    if (!options || !source || source.closed || !observation || typeof observation !== 'object' || !isPanelIdentity(identity)) {
      resolve(fallback);
      return;
    }
    const requestId = newNonce(windowObject.crypto);
    let timer;
    const done = result => {
      clearTimeout(timer);
      windowObject.removeEventListener('message', receive);
      resolve(result);
    };
    function receive(event) {
      if (event.source !== source || event.origin !== options.origin ||
          event.data?.nonce !== options.nonce ||
          event.data?.type !== 'ha-paneld/usb-webview-mirror-result' ||
          event.data?.requestId !== requestId) return;
      if (!exactKeys(event.data, ['type', 'nonce', 'requestId', 'mirrored', 'revision', 'panel_id']) ||
          event.data.mirrored !== true ||
          !Number.isSafeInteger(event.data.revision) || event.data.revision < 1 ||
          typeof event.data.panel_id !== 'string' || !DISCOVERY_ID.test(event.data.panel_id)) {
        done(fallback);
        return;
      }
      done({ mirrored: true, revision: event.data.revision, panel_id: event.data.panel_id });
    }
    windowObject.addEventListener('message', receive);
    timer = setTimeout(() => done(fallback), timeoutMs);
    try {
      source.postMessage({ type: 'ha-paneld/usb-webview-mirror', nonce: options.nonce,
        requestId, observation, identity }, options.origin);
    } catch { done(fallback); }
  });
}

// Remembered Wi-Fi credentials relayed from the admin's Home Assistant tab.
// Never rejects: an older Home Assistant ignores the message and times out quietly.
function wifiRequest({ windowObject = window, options, type, payload = {}, parseReply, fallback, timeoutMs }) {
  return new Promise(resolve => {
    const source = windowObject.opener;
    if (!options || !source || source.closed) { resolve(fallback); return; }
    const requestId = newNonce(windowObject.crypto);
    let timer;
    const done = value => {
      clearTimeout(timer);
      windowObject.removeEventListener('message', receive);
      resolve(value);
    };
    function receive(event) {
      if (event.source !== source || event.origin !== options.origin ||
          event.data?.nonce !== options.nonce ||
          event.data?.type !== `${type}-result` ||
          event.data?.requestId !== requestId) return;
      done(parseReply(event.data));
    }
    windowObject.addEventListener('message', receive);
    timer = setTimeout(() => done(fallback), timeoutMs);
    try {
      source.postMessage({ type, nonce: options.nonce, requestId, ...payload }, options.origin);
    } catch { done(fallback); }
  });
}

export function requestSavedWifi({ windowObject = window, options, timeoutMs = 4000 } = {}) {
  const fallback = { supported: false, saved: null };
  return wifiRequest({
    windowObject, options, type: 'ha-paneld/usb-wifi-get', fallback, timeoutMs,
    parseReply: data => (exactKeys(data, ['type', 'nonce', 'requestId', 'supported', 'saved']) &&
      typeof data.supported === 'boolean'
      ? { supported: data.supported, saved: data.saved ? parseSavedWifi(data.saved) : null }
      : fallback),
  });
}

export function saveSavedWifi({ windowObject = window, options, ssid, security, password, timeoutMs = 5000 } = {}) {
  const valid = parseSavedWifi({ ssid, security, password });
  if (!valid) return Promise.resolve(false);
  return wifiRequest({
    windowObject, options, type: 'ha-paneld/usb-wifi-save', payload: valid, fallback: false, timeoutMs,
    parseReply: data => exactKeys(data, ['type', 'nonce', 'requestId', 'ok']) && data.ok === true,
  });
}

export function clearSavedWifi({ windowObject = window, options, timeoutMs = 5000 } = {}) {
  return wifiRequest({
    windowObject, options, type: 'ha-paneld/usb-wifi-clear', fallback: false, timeoutMs,
    parseReply: data => exactKeys(data, ['type', 'nonce', 'requestId', 'ok']) && data.ok === true,
  });
}

// The order that matters: the handover lands before the panel's setup page is
// opened, because the wizard decides its steps when it loads. The final app
// acceptance must succeed even when the best-effort handover fails.
export async function handOverThenOpen(url, { handover, support, beforeOpen = () => {}, open }) {
  if (url) {
    const outcome = await Promise.resolve().then(() => {
      const endpoint = new URL(url);
      return handover(endpoint.port === '8888' ? endpoint.hostname : endpoint.host);
    })
      .catch(() => 'failed');
    support('Setup handover', outcome);
  }
  await beforeOpen();
  open(url);
}
