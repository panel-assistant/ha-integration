import { displaySizing } from './display-provisioning.mjs';
import { frontendLocale } from './frontend-localization.mjs';
import { MAX_RENDERER_BYTES, MAX_GECKO_APK, isRendererAbi, MAX_FEED_BYTES, MAX_TAG_LENGTH, isBuildTag, isGithubTag } from './release-identity.mjs';
import { exactKeys, fullMatch, newNonce, parseSavedWifi } from './shared.mjs';

const API = '/api/panel_assistant/usb/release';
// The installer page reads the panel's address over USB but holds no Home
// Assistant credential, so it asks this window to tell the panel Home Assistant
// set it up. The server validates the address; this only refuses obvious junk.
const HANDOVER_API = '/api/panel_assistant/usb/handover';
const ADB_KEY_API = '/api/panel_assistant/usb/adb_key';
const WEBVIEW_ADMIT_API = '/api/panel_assistant/usb/webview_admit';
const WEBVIEW_MIRROR_API = '/api/panel_assistant/usb/webview_mirror';
const WIFI_API = '/api/panel_assistant/usb/wifi';
const HANDOVER_MS = 35000;
const IPV4 = /(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?::[1-9][0-9]{0,4})?/;
const OUTCOME = /[a-z_]{1,48}/;
const MAX_APK = 64 * 1024 * 1024;
// A reloaded installer window (a back button, a refresh) asks again with the
// same nonce. The verified bytes stay available to it this long, and no longer
// than the window stays open.
const SERVE_MS = 30 * 60 * 1000;
const FIELDS = ['id', 'tag', 'checksum', 'checksum_signature', 'descriptor',
  'descriptor_signature', 'apk_size', 'apk_sha256'];
// A feed build is described by the signed feed itself, never by GitHub's files.
const FEED_FIELDS = ['id', 'tag', 'feed', 'feed_signature', 'apk_size', 'apk_sha256'];
const MAX_METADATA = 8192;
const MAX_FEED_METADATA = Math.ceil(MAX_FEED_BYTES / 3) * 4 + MAX_METADATA;
export class HandoffError extends Error {
  constructor(code) { super(code); this.name = 'HandoffError'; this.code = code; }
}
function requireValid(value, code = 'invalid_response') {
  if (!value) throw new HandoffError(code);
}
function decode(value, maximum, exact = false) {
  requireValid(typeof value === 'string' && value.length <= Math.ceil(maximum / 3) * 4 &&
    fullMatch(/(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?/, value));
  const raw = atob(value);
  requireValid(btoa(raw) === value && raw.length > 0 &&
    (exact ? raw.length === maximum : raw.length <= maximum));
  return Uint8Array.from(raw, (character) => character.charCodeAt(0));
}
/** Read one whole 200 response body within a byte limit, or throw HandoffError. */
export async function readBoundedResponse(response, limit, signal, exactSize = null) {
  requireValid(response.status === 200 && !response.redirected && response.body);
  const length = response.headers.get('content-length');
  if (length !== null) {
    requireValid(fullMatch(/0|[1-9][0-9]*/, length));
    const size = Number(length);
    requireValid(Number.isSafeInteger(size) && size <= limit &&
      (exactSize === null || size === exactSize));
  }
  const reader = response.body.getReader();
  const cancel = () => { void reader.cancel().catch(() => {}); };
  signal.addEventListener('abort', cancel, { once: true });
  const chunks = [];
  let size = 0;
  try {
    while (true) {
      requireValid(!signal.aborted, 'cancelled');
      const next = await reader.read();
      requireValid(!signal.aborted, 'cancelled');
      if (next.done) break;
      size += next.value.byteLength;
      requireValid(size <= limit && (exactSize === null || size <= exactSize));
      chunks.push(next.value);
    }
    requireValid(size > 0 && (length === null || size === Number(length)) &&
      (exactSize === null || size === exactSize));
    return new Blob(chunks);
  } finally {
    signal.removeEventListener('abort', cancel);
    cancel();
    reader.releaseLock();
  }
}

// Tell the installer window why this one stopped: now, and again whenever that
// window, still loading or reloaded, announces itself. An older installer copy
// ignores it. Separate from the handoff so nothing of it stays in memory.
function reportStop(windowObject, child, targetOrigin, nonce, code) {
  const post = () => {
    try { child.postMessage({ type: 'ha-paneld/usb-stopped', nonce, code }, targetOrigin); } catch { /* window gone */ }
  };
  windowObject.addEventListener('message', event => {
    if (event.source === child && event.origin === targetOrigin &&
        event.data?.type === 'ha-paneld/usb-ready' && event.data.nonce === nonce) post();
  });
  post();
}

// A hidden tab can get a new panel element. Starting over in that same window
// ends the previous install, even if its element is no longer on the page.
const servedByOpener = new WeakMap();

/** Call directly from a user click with an application-approved installer URL. */
export function startReleaseHandoff(hass, installerUrl, {
  rcTag = null, language = hass?.language, onState = () => {}, windowObject = window, timeoutMs = 300000,
} = {}) {
  servedByOpener.get(windowObject)?.();
  let resolveCompletion;
  let rejectCompletion;
  const completion = new Promise((resolve, reject) => {
    resolveCompletion = resolve; rejectCompletion = reject;
  });
  const controller = new AbortController();
  let finished = false;
  let child;
  let timer;
  let targetOrigin;
  let nonce;
  let acceptedReady = false;
  let sent = false;
  let delivered;
  let deliveredSha256, defaultDigest;
  let sweep;
  let serveTimer;
  let handingOver = false;
  let reported = false;
  const stopServing = code => {
    if (servedByOpener.get(windowObject) === cancel) servedByOpener.delete(windowObject);
    clearInterval(sweep);
    clearTimeout(serveTimer);
    delivered = undefined;
    windowObject.removeEventListener('message', receive);
    windowObject.removeEventListener('pagehide', cancel);
    if (reported || !child || child.closed) return;
    reported = true;
    reportStop(windowObject, child, targetOrigin, nonce, code);
  };
  const state = (status) => { try { onState(status); } catch { /* UI callbacks do not own delivery. */ } };
  const finish = (code = null) => {
    if (finished) return;
    finished = true;
    controller.abort();
    clearTimeout(timer);
    state(code ?? 'verified');
    if (code) { stopServing(code); rejectCompletion(new HandoffError(code)); return; }
    servedByOpener.set(windowObject, cancel);
    sweep = setInterval(() => { if (child.closed) stopServing('window_closed'); }, 2000);
    serveTimer = setTimeout(() => stopServing('expired'), SERVE_MS);
    resolveCompletion();
  };
  const cancel = () => { finish('cancelled'); stopServing('cancelled'); };
  async function deliver() {
    try {
      state('preparing');
      requireValid(!finished, 'cancelled');
      const response = await hass.fetchWithAuth(API, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(rcTag === null ? {} : { release_candidate: rcTag }),
        redirect: 'error', signal: controller.signal,
      });
      requireValid(!finished, 'cancelled');
      requireValid(response.headers.get('content-type')?.split(';')[0].trim() === 'application/json');
      const metadataBytes = await readBoundedResponse(response, MAX_FEED_METADATA, controller.signal);
      let metadata;
      try { metadata = JSON.parse(await metadataBytes.text()); }
      catch { throw new HandoffError('invalid_response'); }
      const feed = isBuildTag(metadata?.tag);
      requireValid(feed || metadataBytes.size <= MAX_METADATA);
      requireValid(!finished, 'cancelled');
      requireValid(exactKeys(metadata, feed ? FEED_FIELDS : FIELDS) && fullMatch(/[0-9a-f]{32}/, metadata.id) &&
        typeof metadata.tag === 'string' && metadata.tag.length <= MAX_TAG_LENGTH &&
        (rcTag === null ? (isGithubTag(metadata.tag) || isBuildTag(metadata.tag)) : metadata.tag === rcTag) &&
        fullMatch(/[0-9a-f]{64}/, metadata.apk_sha256) &&
        Number.isSafeInteger(metadata.apk_size) && metadata.apk_size > 0 && metadata.apk_size <= MAX_APK);
      const bundle = feed ? {
        tag: metadata.tag, feed: decode(metadata.feed, MAX_FEED_BYTES),
        feedSignature: decode(metadata.feed_signature, 256, true),
      } : {
        tag: metadata.tag, checksum: decode(metadata.checksum, 512),
        checksumSignature: decode(metadata.checksum_signature, 256, true),
        descriptor: decode(metadata.descriptor, 4096),
        descriptorSignature: decode(metadata.descriptor_signature, 256, true),
      };
      state('downloading');
      requireValid(!finished, 'cancelled');
      const apkResponse = await hass.fetchWithAuth(`${API}/${metadata.id}/apk`, {
        method: 'GET', redirect: 'error', signal: controller.signal,
      });
      requireValid(!finished, 'cancelled');
      const apk = await readBoundedResponse(apkResponse, MAX_APK, controller.signal, metadata.apk_size);
      requireValid(!finished && !child.closed, 'window_closed');
      sent = true;
      defaultDigest = deliveredSha256 = metadata.apk_sha256;
      delivered = { type: 'ha-paneld/usb-bundle', nonce, bundle, apk };
      child.postMessage(delivered, targetOrigin);
      state('verifying');
    } catch (error) {
      finish(error instanceof HandoffError ? error.code : 'delivery_failed');
    }
  }
  // The device is unknown when the installer first opens. Once USB identifies
  // it, keep the original signed default and transfer only a selected variant.
  let selectedPanel;
  let selectedSize;
  let choosing = false;
  let nextChoice;
  async function choose(data) {
    if (!finished || !delivered || child.closed ||
        !exactKeys(data, ['type', 'nonce', 'requestId', 'panel']) ||
        !fullMatch(/[0-9a-f]{32}/, data.requestId) ||
        !exactKeys(data.panel, ['model', 'device', 'abis', 'sdk', 'available_bytes', 'discovery_id', 'legacy_discovery_id'])) return;
    // A reloaded installer window asks again and ignores the earlier answer.
    if (choosing) { nextChoice = data; return; }
    choosing = true;
    selectedPanel = undefined;
    const reply = { type: 'ha-paneld/usb-renderer-result', nonce, requestId: data.requestId };
    try {
      const signal = AbortSignal.timeout(timeoutMs);
      const metadata = await currentMetadata(data.panel, signal);
      const variant = Object.hasOwn(metadata, 'renderer_manifest');
      requireValid((variant ? metadata.default_sha256 : metadata.apk_sha256) === defaultDigest);
      if (variant) {
        requireValid(isRendererAbi(metadata.renderer_abi) && metadata.renderer_abi === data.panel.abis[0] &&
          fullMatch(/[0-9a-f]{64}/, metadata.apk_sha256) && Number.isSafeInteger(metadata.apk_size) &&
          metadata.apk_size > 0 && metadata.apk_size <= MAX_GECKO_APK);
        const rendererManifest = decode(metadata.renderer_manifest, MAX_RENDERER_BYTES);
        const rendererSignature = decode(metadata.renderer_signature, 256, true);
        const response = await hass.fetchWithAuth(`${API}/${metadata.id}/apk`, {
          method: 'GET', redirect: 'error', signal,
        });
        const apk = await readBoundedResponse(response, MAX_GECKO_APK, signal, metadata.apk_size);
        reply.variant = { rendererManifest, rendererSignature, rendererAbi: metadata.renderer_abi, apk };
      } else {
        requireValid(metadata.apk_size === delivered.apk.size);
        reply.variant = null;
      }
      selectedPanel = data.panel;
      selectedSize = metadata.apk_size;
      deliveredSha256 = metadata.apk_sha256;
    } catch { reply.variant = false; }
    finally { choosing = false; }
    if (nextChoice) {
      const next = nextChoice;
      nextChoice = undefined;
      return choose(next);
    }
    if (delivered && !child.closed) child.postMessage(reply, targetOrigin);
  }
  async function currentMetadata(panel, signal) {
    const response = await hass.fetchWithAuth(API, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...(rcTag === null ? {} : { release_candidate: rcTag }), panel }),
      redirect: 'error', signal,
    });
    requireValid(response.headers.get('content-type')?.split(';')[0].trim() === 'application/json');
    const feed = isBuildTag(delivered.bundle.tag);
    const maximum = feed ? MAX_FEED_METADATA : MAX_METADATA;
    const bytes = await readBoundedResponse(response,
      panel ? maximum + Math.ceil(MAX_RENDERER_BYTES / 3) * 4 : maximum, signal);
    const metadata = JSON.parse(await bytes.text());
    const fields = feed ? FEED_FIELDS : FIELDS;
    const variant = panel && Object.hasOwn(metadata, 'renderer_manifest');
    requireValid(exactKeys(metadata, variant
      ? [...fields, 'renderer_manifest', 'renderer_signature', 'renderer_abi', 'default_sha256'] : fields) &&
      fullMatch(/[0-9a-f]{32}/, metadata.id) && metadata.tag === delivered.bundle.tag);
    return metadata;
  }
  // Historical signed bytes cannot prove that PA still admits this artifact.
  // Keep the original selection: a default RC must not become explicit consent.
  async function admit(data) {
    if (!finished || !delivered || child.closed ||
        !exactKeys(data, ['type', 'nonce', 'requestId', 'tag', 'apkSha256']) ||
        !fullMatch(/[0-9a-f]{32}/, data.requestId)) return;
    let admitted = false;
    try {
      requireValid(selectedPanel && !choosing && data.tag === delivered.bundle.tag && data.apkSha256 === deliveredSha256);
      const signal = AbortSignal.timeout(Math.min(timeoutMs, 10000));
      const metadata = await currentMetadata(selectedPanel, signal);
      requireValid(!choosing && metadata.apk_sha256 === data.apkSha256 &&
        metadata.apk_size === (selectedSize ?? delivered.apk.size) &&
        (metadata.default_sha256 ?? metadata.apk_sha256) === defaultDigest);
      admitted = true;
    } catch { /* Offline PA or changed admission closes the mutation path. */ }
    if (!delivered || child.closed) return;
    try {
      child.postMessage({ type: 'ha-paneld/usb-admission-result', nonce,
        requestId: data.requestId, tag: data.tag, apkSha256: data.apkSha256, admitted }, targetOrigin);
    } catch { /* The installer has gone; no admission is delivered. */ }
  }
  // Only for the window that verified the bundle this one is still serving.
  async function handOver(data) {
    if (handingOver || !finished || !delivered || child.closed ||
      !exactKeys(data, ['type', 'nonce', 'address']) || !fullMatch(IPV4, data.address) ||
      Number(data.address.split(':')[1] ?? 8888) > 65535) return;
    handingOver = true;
    const reply = (type, extra = {}) => {
      try { if (!child.closed) child.postMessage({ type, nonce, ...extra }, targetOrigin); } catch { /* window gone */ }
    };
    // An immediate acknowledgement lets the installer tell this Home Assistant
    // from an older one that ignores the request, without waiting for the panel.
    reply('ha-paneld/usb-handover-accepted');
    let outcome;
    let display = null;
    let registration;
    try {
      const response = await hass.fetchWithAuth(HANDOVER_API, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ address: data.address }), redirect: 'error',
        signal: AbortSignal.timeout(HANDOVER_MS),
      });
      const body = await response.json().catch(() => null);
      const answer = response.status === 200 ? body?.outcome : body?.error;
      outcome = fullMatch(OUTCOME, answer) ? answer : `http_${response.status}`;
      // The display and text size the panel's profile recommends, which the
      // installer applies over its USB session before it opens setup.
      if (response.status === 200) display = displaySizing(body?.display);
      if (response.status === 200 && body?.registration === 'added_to_another_home_assistant') {
        registration = body.registration;
      }
    } catch {
      outcome = 'request_failed';
    } finally {
      handingOver = false;
    }
    reply('ha-paneld/usb-handover-result',
      { outcome, ...(display ? { display: { density: display.density, font_scale: display.fontScale } } : {}),
        ...(registration ? { registration } : {}) });
    // The installer asks only after the app is installed; it opens the panel's
    // setup next, so this window has nothing left to do.
    state('installed');
  }
  // Panel Assistant's public ADB key, which the installer offers at the
  // panel's USB prompt so that approval lets Panel Assistant in afterwards.
  async function sendAdbKey() {
    let key = null;
    try {
      const response = await hass.fetchWithAuth(ADB_KEY_API, {
        method: 'GET', redirect: 'error', signal: AbortSignal.timeout(Math.min(timeoutMs, 10000)),
      });
      const body = response.status === 200 ? await response.json() : null;
      if (typeof body?.public_key === 'string' && body.public_key.length <= 1024) key = body.public_key;
    } catch { /* The installer connects with its own key instead. */ }
    if (!delivered || child.closed) return;
    try { child.postMessage({ type: 'ha-paneld/usb-adb-key-result', nonce, key }, targetOrigin); }
    catch { /* The installer has gone. */ }
  }
  // Check a USB-installed panel's WebView observation against Home Assistant's
  // canonical profile policy (bound to any registered entry for its identity)
  // before the installer posts /api/v1/webview.
  async function admitWebView(data) {
    const validDid = value => value === null || fullMatch(/[0-9a-f]{64}/, value);
    if (!finished || !delivered || child.closed ||
        !exactKeys(data, ['type', 'nonce', 'requestId', 'observation', 'identity']) ||
        !fullMatch(/[0-9a-f]{32}/, data.requestId) ||
        !data.observation || typeof data.observation !== 'object' || Array.isArray(data.observation) ||
        !data.identity || typeof data.identity !== 'object' || Array.isArray(data.identity) ||
        !exactKeys(data.identity, ['discovery_id', 'legacy_discovery_id']) ||
        !validDid(data.identity.discovery_id) || !validDid(data.identity.legacy_discovery_id)) return;
    let admitted = false;
    let reason = 'policy_unavailable';
    try {
      const response = await hass.fetchWithAuth(WEBVIEW_ADMIT_API, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ observation: data.observation, identity: data.identity }),
        redirect: 'error', signal: AbortSignal.timeout(Math.min(timeoutMs, 10000)),
      });
      const body = response.status === 200 ? await response.json().catch(() => null) : null;
      if (body && typeof body.admitted === 'boolean') {
        admitted = body.admitted;
        reason = admitted ? null : (fullMatch(OUTCOME, body.reason) ? body.reason : 'policy_unavailable');
      }
    } catch { /* Offline or older HA fails closed instead of bypassing profile policy. */ }
    if (!delivered || child.closed) return;
    try {
      child.postMessage({ type: 'ha-paneld/usb-webview-admit-result', nonce,
        requestId: data.requestId, admitted, reason }, targetOrigin);
    } catch { /* The installer has gone. */ }
  }
  // Durably mirror a USB-installed panel's WebView rollback ownership record
  // into Home Assistant so Remove from this panel can undo PA's own update.
  async function mirrorWebView(data) {
    const validDid = value => value === null || fullMatch(/[0-9a-f]{64}/, value);
    if (!finished || !delivered || child.closed ||
        !exactKeys(data, ['type', 'nonce', 'requestId', 'observation', 'identity']) ||
        !fullMatch(/[0-9a-f]{32}/, data.requestId) ||
        !data.observation || typeof data.observation !== 'object' || Array.isArray(data.observation) ||
        !data.identity || typeof data.identity !== 'object' || Array.isArray(data.identity) ||
        !exactKeys(data.identity, ['discovery_id', 'legacy_discovery_id']) ||
        !validDid(data.identity.discovery_id) || !validDid(data.identity.legacy_discovery_id)) return;
    let mirrored = false;
    let revision = 0;
    let panelId = null;
    try {
      const response = await hass.fetchWithAuth(WEBVIEW_MIRROR_API, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ observation: data.observation, identity: data.identity }),
        redirect: 'error', signal: AbortSignal.timeout(Math.min(timeoutMs, 10000)),
      });
      const body = response.status === 200 ? await response.json().catch(() => null) : null;
      if (body && body.mirrored === true &&
          Number.isSafeInteger(body.revision) && body.revision >= 1 &&
          typeof body.panel_id === 'string' && fullMatch(/[0-9a-f]{64}/, body.panel_id)) {
        mirrored = true;
        revision = body.revision;
        panelId = body.panel_id;
      }
    } catch { /* Best-effort mirror; HA reconciles when the panel connects. */ }
    if (!delivered || child.closed) return;
    try {
      child.postMessage({ type: 'ha-paneld/usb-webview-mirror-result', nonce,
        requestId: data.requestId, mirrored, revision, panel_id: panelId }, targetOrigin);
    } catch { /* The installer has gone. */ }
  }
  // Remembered Wi-Fi credentials for USB onboarding (admin-only private HA
  // storage). Forwarded only to the verified installer window on matching nonce.
  async function relayWifi(data) {
    const isSave = data.type === 'ha-paneld/usb-wifi-save';
    const expectedKeys = isSave
      ? ['type', 'nonce', 'requestId', 'ssid', 'security', 'password']
      : ['type', 'nonce', 'requestId'];
    if (!finished || !delivered || child.closed ||
        !exactKeys(data, expectedKeys) || !fullMatch(/[0-9a-f]{32}/, data.requestId)) return;
    const method = data.type === 'ha-paneld/usb-wifi-get' ? 'GET' : isSave ? 'POST' : 'DELETE';
    let replyPayload = method === 'GET' ? { supported: false, saved: null } : { ok: false };
    try {
      const init = { method, redirect: 'error', signal: AbortSignal.timeout(Math.min(timeoutMs, 10000)) };
      if (isSave) {
        const wifi = parseSavedWifi({ ssid: data.ssid, security: data.security, password: data.password });
        if (!wifi) throw new Error('invalid_wifi');
        init.headers = { 'Content-Type': 'application/json' };
        init.body = JSON.stringify(wifi);
      }
      const response = await hass.fetchWithAuth(WIFI_API, init);
      if (method === 'GET' && response.status === 200) {
        const body = await response.json().catch(() => null);
        replyPayload = { supported: true, saved: body?.saved ? parseSavedWifi(body.saved) : null };
      } else if (method !== 'GET') {
        replyPayload = { ok: response.status === 200 };
      }
    } catch { /* Older or unavailable Home Assistant falls back cleanly. */ }
    if (!delivered || child.closed) return;
    try {
      child.postMessage({ type: `${data.type}-result`, nonce,
        requestId: data.requestId, ...replyPayload }, targetOrigin);
    } catch { /* The installer has gone. */ }
  }
  function receive(event) {
    if (event.source !== child || event.origin !== targetOrigin) return;
    if (event.data?.type === 'ha-paneld/usb-adb-key' && event.data.nonce === nonce &&
        exactKeys(event.data, ['type', 'nonce'])) {
      if (finished) void sendAdbKey();
      return;
    }
    if ((event.data?.type === 'ha-paneld/usb-wifi-get' ||
         event.data?.type === 'ha-paneld/usb-wifi-save' ||
         event.data?.type === 'ha-paneld/usb-wifi-clear') && event.data.nonce === nonce) {
      void relayWifi(event.data);
      return;
    }
    if (event.data?.type === 'ha-paneld/usb-webview-admit' && event.data.nonce === nonce) {
      void admitWebView(event.data);
      return;
    }
    if (event.data?.type === 'ha-paneld/usb-webview-mirror' && event.data.nonce === nonce) {
      void mirrorWebView(event.data);
      return;
    }
    if (event.data?.type === 'ha-paneld/usb-renderer' && event.data.nonce === nonce) {
      void choose(event.data);
      return;
    }
    if (event.data?.type === 'ha-paneld/usb-admission' && event.data.nonce === nonce) {
      void admit(event.data);
      return;
    }
    if (event.data?.type === 'ha-paneld/usb-handover' && event.data.nonce === nonce) {
      void handOver(event.data);
      return;
    }
    if (event.data?.type === 'ha-paneld/usb-ready' && event.data.nonce === nonce) {
      if (exactKeys(event.data, ['type', 'nonce', 'webviewAdmit', 'rendererAdmit']) &&
          event.data.webviewAdmit === 1 && event.data.rendererAdmit === 1) {
        // Answer at once: silence tells that window this page has gone, whenever it went.
        child.postMessage({ type: 'ha-paneld/usb-answer', nonce }, targetOrigin);
        if (!acceptedReady && !finished) { acceptedReady = true; void deliver(); }
        // The same window reloaded: hand it the same verified bytes again.
        else if (delivered && !child.closed) {
          selectedPanel = undefined;
          child.postMessage(delivered, targetOrigin);
        }
      } else if (!finished && (exactKeys(event.data, ['type', 'nonce']) ||
          exactKeys(event.data, ['type', 'nonce', 'webviewAdmit']))) {
        // An older installer copy without both policy checks must never receive a bundle.
        // It cannot show why either, and has done nothing yet, so close it: this page says what to do.
        finish('unavailable');
        child.close();
      }
      return;
    }
    if (!exactKeys(event.data, ['type', 'nonce']) || event.data.nonce !== nonce) return;
    if (finished) return;
    if (event.data.type === 'ha-paneld/usb-verified' && sent) finish();
    else if (event.data.type === 'ha-paneld/usb-error') finish('verification_failed');
  }
  try {
    requireValid(hass && typeof hass.fetchWithAuth === 'function' &&
      (rcTag === null || isGithubTag(rcTag) || isBuildTag(rcTag)) &&
      Number.isSafeInteger(timeoutMs) && timeoutMs > 0 && timeoutMs <= 300000, 'invalid_request');
    const url = new URL(installerUrl);
    requireValid(!url.username && !url.password && !url.hash &&
      (url.protocol === 'https:' || (url.protocol === 'http:' &&
        ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname))), 'invalid_destination');
    url.searchParams.set('renderer', '1');
    url.searchParams.set('answers', '1');
    url.searchParams.set('lang', frontendLocale(language));
    targetOrigin = url.origin;
    nonce = newNonce(windowObject.crypto);
    url.hash = new URLSearchParams({ ha_origin: windowObject.location.origin, nonce, rc: rcTag ?? '' }).toString();
    windowObject.addEventListener('message', receive);
    windowObject.addEventListener('pagehide', cancel);
    child = windowObject.open(url.href, '_blank');
    requireValid(child, 'popup_blocked');
    timer = setTimeout(() => finish('timeout'), timeoutMs);
    state('waiting');
  } catch (error) {
    finish(error instanceof HandoffError ? error.code : 'invalid_request');
  }
  return { completion, cancel };
}
