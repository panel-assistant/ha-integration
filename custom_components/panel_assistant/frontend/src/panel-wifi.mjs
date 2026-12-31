import { decodeLines, frameProgram, readSections, readShell } from './shell-session.mjs';
import { readSetupAddress } from './panel-address.mjs';
import { DEFAULT_PANEL_PORT } from './panel-http.mjs';
import { parseSavedWifi } from './shared.mjs';
import { requestUsbAppJson } from './usb-health.mjs';

// Wi-Fi onboarding over an open USB session:
// - Android 11+ (SDK 30+): scan visible networks and join over USB via rootless
//   `cmd wifi` (with hidden-network `-h` on Android 12+, SDK 31+), never writing
//   passphrases to logs, details, receipts or world-readable storage.
// - Android 8–10 (SDK 26–29): scan and join over the USB ADB loopback TCP socket
//   (`tcp:<port>\0` -> `/api/v1/wifi/*`) so passphrases never enter shell argv,
//   logs, receipts or panel storage; Android 10 adds a credential-free
//   `svc wifi enable` shell call before scan/join because targetSdk 35 cannot
//   toggle Wi-Fi from inside the app. Older APKs returning 404/501 (or
//   Android 10 `suggestions_disallowed`) fall back cleanly.
// - Fallback (older APKs, unavailable `cmd wifi`, or owner choice):
//   open Android's own Wi-Fi settings on the panel and poll for a private LAN address.

export const WIFI_SETTINGS_ACTIONS = Object.freeze([
  'android.settings.WIFI_SETTINGS',
  'android.settings.WIRELESS_SETTINGS',
]);
export const WIFI_POLL_INTERVAL_MS = 2000;
export const MIN_APP_LOOPBACK_WIFI_SDK = 26;
export const MAX_APP_LOOPBACK_WIFI_SDK = 29;
const ANDROID_10_SDK = 29;
export const MIN_IN_BROWSER_WIFI_SDK = 30;
export const MIN_HIDDEN_WIFI_SDK = 31;
export const WIFI_JOIN_TIMEOUT_MS = 30000;
export const WIFI_JOIN_POLL_MS = 1500;

const SETTINGS_PREFIX = 'WIFISET';
const SCAN_PREFIX = 'WIFISCAN';
const LIST_PREFIX = 'WIFILIST';
const CONNECT_PREFIX = 'WIFICONN';
const FORGET_PREFIX = 'WIFIFORG';
const STATUS_PREFIX = 'WIFISTAT';
const MAX_START_BYTES = 4096;
const MAX_SCAN_BYTES = 32768;
const MAX_STATUS_BYTES = 16384;
const START_OK = /^Starting:\s+Intent\b/;
const START_FAIL = /(?:^\s*(?:Error(?::|\s+type\s+\d+)|java\.lang\.|SecurityException|Permission Denial)|unable to resolve Intent|Activity not started,\s*unable to resolve)/i;
// BSSID, frequency, signal (some drivers add each antenna's own), age (its decimal mark follows the panel's language).
const SCAN_LINE = /^\s*[0-9a-fA-F:]{17}\s+\d+\s+(-?\d+)(?:\([^)]*\))?\s+\S+\s+(.*?)\s+((?:\[[^\]]+\])+)\s*$/;
const LIST_LINE = /^\s*(\d+)\s+(.*?)\s+\S+\s*$/;
const CONNECT_OK = /\bConnection initiated\b/i;
const CONNECT_FAIL = /(?:Error|Exception|SecurityException|Permission Denial|Invalid|Failure|not supported|Unknown command)/i;
const WRONG_PASSWORD = /DISABLED_BY_WRONG_PASSWORD|\bWRONG_PASSWORD\b|DISABLED_AUTHENTICATION_FAILURE|\bAUTHENTICATION_FAILURE\b|DISABLED_AUTHENTICATION_NO_CREDENTIALS|\bWRONG_KEY\b/i;
const DISABLE_REASON_LINE = /^\s*(?:m?NetworkSelectionDisableReason|Disable\s*Reason)(?:\s*:\s*|\s+)(.*)$/i;
const CONNECTED_PREFIX = 'Wifi is connected to "';
const DISCONNECTED_STATUS = /^Wifi is (?:not connected|disabled)\b/i;
const SUPPLICANT_STATE = /Supplicant state:\s*([A-Z0-9_]+)/;
const EMPTY_JOIN_STATUS = Object.freeze({
  statusOk: false,
  wrongPassword: false,
  connected: false,
  disconnected: false,
  connectedSsid: null,
  supplicant: null,
});

function parseConnectedSsid(lines) {
  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (line.startsWith(CONNECTED_PREFIX) && line.endsWith('"') && line.length > CONNECTED_PREFIX.length + 1) {
      return line.slice(CONNECTED_PREFIX.length, -1);
    }
  }
  return null;
}

export function usesAppLoopbackWifi(androidSdk) {
  return Number.isSafeInteger(androidSdk) &&
    androidSdk >= MIN_APP_LOOPBACK_WIFI_SDK &&
    androidSdk <= MAX_APP_LOOPBACK_WIFI_SDK;
}

export function supportsInBrowserWifi(androidSdk) {
  return usesAppLoopbackWifi(androidSdk) ||
    (Number.isSafeInteger(androidSdk) && androidSdk >= MIN_IN_BROWSER_WIFI_SDK);
}

export function supportsHiddenWifi(androidSdk) {
  return usesAppLoopbackWifi(androidSdk) ||
    (Number.isSafeInteger(androidSdk) && androidSdk >= MIN_HIDDEN_WIFI_SDK);
}

export function shellQuote(value) {
  return `'${value.replaceAll("'", "'\\''")}'`;
}

function assertNonce(nonce) {
  if (!/^[0-9a-f]{32}$/.test(nonce)) throw new Error('invalid_nonce');
}

function raceAbort(promise, signal) {
  if (!signal) return promise;
  if (signal.aborted) {
    void promise.catch(() => {});
    return Promise.resolve(null);
  }
  return new Promise((resolve, reject) => {
    const onAbort = () => {
      void promise.catch(() => {});
      resolve(null);
    };
    signal.addEventListener('abort', onAbort, { once: true });
    promise.then(
      value => { signal.removeEventListener('abort', onAbort); resolve(value); },
      error => { signal.removeEventListener('abort', onAbort); reject(error); },
    );
  });
}

function abortableSleep(ms, signal) {
  if (signal?.aborted) return Promise.resolve(false);
  return new Promise(resolve => {
    const onAbort = () => { clearTimeout(timer); resolve(false); };
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', onAbort);
      resolve(true);
    }, ms);
    signal?.addEventListener('abort', onAbort, { once: true });
  });
}

function rethrowSessionError(error) {
  if (error?.message === 'session_closed' || error?.message === 'handoff_invalid') throw error;
}

// --- Slice 2: On-panel Wi-Fi settings fallback ---

export function buildOpenWifiSettingsCommand(nonce, action, { enableWifi = false } = {}) {
  assertNonce(nonce);
  if (!WIFI_SETTINGS_ACTIONS.includes(action)) throw new Error('invalid_action');
  const sections = [];
  if (enableWifi) {
    // Best effort: Android 8/9 allow svc wifi enable, 11+ allow cmd wifi.
    sections.push(['ENABLE', 'svc wifi enable >/dev/null 2>&1 || cmd wifi set-wifi-enabled enabled >/dev/null 2>&1']);
  }
  sections.push(['START', `am start -a ${action} 2>&1`]);
  return frameProgram(SETTINGS_PREFIX, nonce, sections);
}

export function parseOpenWifiSettings(text, nonce, { enableWifi = false } = {}) {
  if (typeof text !== 'string' || !/^[0-9a-f]{32}$/.test(nonce)) return false;
  const fail = () => { throw new Error('malformed'); };
  const names = enableWifi ? ['ENABLE', 'START'] : ['START'];
  let sections;
  try {
    sections = readSections(decodeLines(text, MAX_START_BYTES, fail, 'ascii'), nonce, SETTINGS_PREFIX, names, fail);
  } catch {
    return false;
  }
  if (sections.START.status !== 0) return false;
  // am start exits 0 even when it cannot resolve an activity, writing Error:
  // to stdout. Require Starting: Intent and reject any Error or refusal line.
  const lines = sections.START.values.map(line => line.trim()).filter(Boolean);
  return lines.some(line => START_OK.test(line)) && !lines.some(line => START_FAIL.test(line));
}

export async function openPanelWifiSettings(adb, newNonce, { runShell = readShell, signal } = {}) {
  for (let i = 0; i < WIFI_SETTINGS_ACTIONS.length; i++) {
    if (signal?.aborted) return Object.freeze({ opened: false, action: null });
    const action = WIFI_SETTINGS_ACTIONS[i];
    const enableWifi = i === 0;
    const nonce = newNonce();
    try {
      const text = await raceAbort(
        runShell(adb, buildOpenWifiSettingsCommand(nonce, action, { enableWifi }),
          { maximum: MAX_START_BYTES, timeoutMs: 10000 }),
        signal,
      );
      if (signal?.aborted) return Object.freeze({ opened: false, action: null });
      if (parseOpenWifiSettings(text, nonce, { enableWifi })) {
        return Object.freeze({ opened: true, action });
      }
    } catch (error) {
      rethrowSessionError(error);
      if (signal?.aborted || error?.message === 'shell_timeout') return Object.freeze({ opened: false, action: null });
    }
  }
  return Object.freeze({ opened: false, action: null });
}

// Poll until the panel acquires a private LAN setup URL (surviving IPv6-before-
// DHCPv4 address_not_found and transient probe errors), or until aborted/inactive.
export async function waitForPanelAddress(adb, newNonce, port, {
  intervalMs = WIFI_POLL_INTERVAL_MS,
  signal,
  isActive = () => true,
  readAddress = readSetupAddress,
  sleep = abortableSleep,
  onProbe = () => {},
} = {}) {
  if (!Number.isSafeInteger(intervalMs) || intervalMs < 0 || intervalMs > 60000) {
    throw new Error('invalid_interval');
  }
  while (isActive() && !signal?.aborted) {
    const waited = await sleep(intervalMs, signal);
    if (!waited || !isActive() || signal?.aborted) return null;
    const result = await raceAbort(readAddress(adb, newNonce, port), signal);
    if (!isActive() || signal?.aborted) return null;
    onProbe(result);
    if (result?.status === 'ready' && result.url) return result;
  }
  return null;
}

// --- Slice 3: In-Chrome Wi-Fi scan and join over USB (Android 11+) ---

function classifyScanSecurity(flags) {
  if (/WPA2?-PSK|RSN-PSK|\bPSK\b/i.test(flags)) return 'wpa2';
  if (/\bSAE\b/i.test(flags)) return 'wpa3';
  if (/\bOWE\b/i.test(flags)) return 'owe';
  if (/\bEAP\b|\bWEP\b/i.test(flags)) return 'unsupported';
  return 'open';
}

export function buildWifiScanCommand(nonce, { triggerScan = true } = {}) {
  assertNonce(nonce);
  const sections = [];
  if (triggerScan) {
    sections.push(['ENABLE', 'cmd wifi set-wifi-enabled enabled >/dev/null 2>&1; cmd wifi start-scan >/dev/null 2>&1']);
  }
  sections.push(['SCAN', 'cmd wifi list-scan-results 2>/dev/null']);
  return frameProgram(SCAN_PREFIX, nonce, sections);
}

export function parseWifiScanResults(text, nonce, { triggerScan = true } = {}) {
  if (typeof text !== 'string' || !/^[0-9a-f]{32}$/.test(nonce)) {
    return Object.freeze({ ok: false, networks: Object.freeze([]) });
  }
  const fail = () => { throw new Error('malformed'); };
  const names = triggerScan ? ['ENABLE', 'SCAN'] : ['SCAN'];
  let sections;
  try {
    sections = readSections(decodeLines(text, MAX_SCAN_BYTES, fail, 'unicode'), nonce, SCAN_PREFIX, names, fail);
  } catch {
    return Object.freeze({ ok: false, networks: Object.freeze([]) });
  }
  if (sections.SCAN.status !== 0) {
    return Object.freeze({ ok: false, networks: Object.freeze([]) });
  }
  const bySsid = new Map();
  const encoder = new TextEncoder();
  for (const rawLine of sections.SCAN.values) {
    const match = SCAN_LINE.exec(rawLine);
    if (!match) continue;
    const rssi = Number(match[1]);
    const ssid = match[2].trim();
    const flags = match[3];
    if (!ssid || encoder.encode(ssid).length > 32) continue;
    const security = classifyScanSecurity(flags);
    const existing = bySsid.get(ssid);
    if (!existing) {
      bySsid.set(ssid, { ssid, rssi, security });
    } else {
      if (rssi > existing.rssi) existing.rssi = rssi;
      // Prefer WPA2 when a mesh advertises both WPA2/WPA3 transition and WPA3-only BSSIDs.
      if (existing.security === 'wpa3' && security === 'wpa2') existing.security = 'wpa2';
    }
  }
  const networks = [...bySsid.values()]
    .sort((a, b) => (b.rssi - a.rssi) || a.ssid.localeCompare(b.ssid))
    .map(entry => Object.freeze(entry));
  return Object.freeze({ ok: true, networks: Object.freeze(networks) });
}

const APP_WIFI_SECURITIES = new Set(['open', 'wpa2', 'wpa3', 'owe', 'unsupported']);

function normalizeAppWifiNetworks(rawList) {
  if (!Array.isArray(rawList)) return null;
  const encoder = new TextEncoder();
  const bySsid = new Map();
  for (const item of rawList) {
    if (!item || typeof item !== 'object') continue;
    const ssid = typeof item.ssid === 'string' ? item.ssid : '';
    const rssi = Number(item.rssi);
    const security = typeof item.security === 'string' && APP_WIFI_SECURITIES.has(item.security)
      ? item.security : 'unsupported';
    if (!ssid || encoder.encode(ssid).length > 32 || !Number.isFinite(rssi)) continue;
    const existing = bySsid.get(ssid);
    if (!existing) {
      bySsid.set(ssid, { ssid, rssi: Math.trunc(rssi), security });
    } else {
      if (rssi > existing.rssi) existing.rssi = Math.trunc(rssi);
      if (existing.security === 'wpa3' && security === 'wpa2') existing.security = 'wpa2';
    }
  }
  const networks = [...bySsid.values()]
    .sort((a, b) => (b.rssi - a.rssi) || a.ssid.localeCompare(b.ssid))
    .map(entry => Object.freeze(entry));
  return Object.freeze(networks);
}

async function enableWifiViaUsbShell(adb, newNonce, { runShell = readShell, signal } = {}) {
  if (signal?.aborted) return;
  const nonce = newNonce();
  assertNonce(nonce);
  try {
    await raceAbort(
      runShell(adb, frameProgram(SETTINGS_PREFIX, nonce, [['ENABLE', 'svc wifi enable']]),
        { maximum: MAX_START_BYTES, timeoutMs: 5000 }),
      signal,
    );
  } catch (error) {
    rethrowSessionError(error);
  }
}

async function scanPanelWifiNetworksViaApp(adb, newNonce, {
  androidSdk = MIN_APP_LOOPBACK_WIFI_SDK,
  port = DEFAULT_PANEL_PORT,
  requestJson = requestUsbAppJson,
  ensureCurrent = () => {},
  quarantine = () => {},
  runShell = readShell,
  sleep = abortableSleep,
  signal,
  rescanDelayMs = 2500,
} = {}) {
  if (signal?.aborted) return Object.freeze({ ok: false, networks: Object.freeze([]) });
  const appOpts = { port, ensureCurrent, quarantine, signal };
  try {
    if (androidSdk === ANDROID_10_SDK) {
      await enableWifiViaUsbShell(adb, newNonce, { runShell, signal });
      if (signal?.aborted) return Object.freeze({ ok: false, networks: Object.freeze([]) });
    }
    const scanOnce = async () => {
      const resp = await raceAbort(
        requestJson(adb, '/api/v1/wifi/scan', {
          ...appOpts,
          request: {},
          timeoutMs: 8000,
          acceptedStatuses: [200, 403, 404, 405, 501, 502],
        }),
        signal,
      );
      if (signal?.aborted || !resp || resp.status !== 200 || resp.data?.ok !== true) {
        return Object.freeze({ ok: false, networks: Object.freeze([]) });
      }
      const networks = normalizeAppWifiNetworks(resp.data.networks);
      if (!networks) return Object.freeze({ ok: false, networks: Object.freeze([]) });
      return Object.freeze({ ok: true, networks, scanRestricted: resp.data.scan_restricted === true });
    };
    const first = await scanOnce();
    if (!first.ok || first.networks.length > 0 || first.scanRestricted || rescanDelayMs <= 0 || signal?.aborted) {
      return first;
    }
    const waited = await sleep(rescanDelayMs, signal);
    if (!waited || signal?.aborted) return Object.freeze({ ok: false, networks: Object.freeze([]) });
    return await scanOnce();
  } catch (error) {
    rethrowSessionError(error);
    return Object.freeze({ ok: false, networks: Object.freeze([]) });
  }
}

export async function scanPanelWifiNetworks(adb, newNonce, {
  androidSdk = MIN_IN_BROWSER_WIFI_SDK,
  port = DEFAULT_PANEL_PORT,
  requestJson = requestUsbAppJson,
  ensureCurrent = () => {},
  quarantine = () => {},
  runShell = readShell,
  sleep = abortableSleep,
  signal,
  rescanDelayMs = 2500,
} = {}) {
  if (usesAppLoopbackWifi(androidSdk)) {
    return scanPanelWifiNetworksViaApp(adb, newNonce, {
      androidSdk, port, requestJson, ensureCurrent, quarantine, runShell, sleep, signal, rescanDelayMs,
    });
  }
  if (signal?.aborted) return Object.freeze({ ok: false, networks: Object.freeze([]) });
  const runOnce = async triggerScan => {
    const nonce = newNonce();
    const text = await raceAbort(
      runShell(adb, buildWifiScanCommand(nonce, { triggerScan }),
        { maximum: MAX_SCAN_BYTES, timeoutMs: 10000 }),
      signal,
    );
    if (signal?.aborted) return Object.freeze({ ok: false, networks: Object.freeze([]) });
    return parseWifiScanResults(text, nonce, { triggerScan });
  };
  try {
    const first = await runOnce(true);
    if (!first.ok || first.networks.length > 0 || rescanDelayMs <= 0 || signal?.aborted) return first;
    const waited = await sleep(rescanDelayMs, signal);
    if (!waited || signal?.aborted) return Object.freeze({ ok: false, networks: Object.freeze([]) });
    return await runOnce(false);
  } catch (error) {
    rethrowSessionError(error);
    return Object.freeze({ ok: false, networks: Object.freeze([]) });
  }
}

export function buildListNetworksCommand(nonce) {
  assertNonce(nonce);
  return frameProgram(LIST_PREFIX, nonce, [['LIST', 'cmd wifi list-networks 2>/dev/null']]);
}

export function parseListNetworks(text, nonce) {
  if (typeof text !== 'string' || !/^[0-9a-f]{32}$/.test(nonce)) {
    return Object.freeze({ ok: false, ids: new Set(), bySsid: new Map(), byId: new Map() });
  }
  const fail = () => { throw new Error('malformed'); };
  let sections;
  try {
    sections = readSections(decodeLines(text, MAX_STATUS_BYTES, fail, 'unicode'), nonce, LIST_PREFIX, ['LIST'], fail);
  } catch {
    return Object.freeze({ ok: false, ids: new Set(), bySsid: new Map(), byId: new Map() });
  }
  if (sections.LIST.status !== 0) {
    return Object.freeze({ ok: false, ids: new Set(), bySsid: new Map(), byId: new Map() });
  }
  const ids = new Set();
  const bySsid = new Map();
  const byId = new Map();
  for (const rawLine of sections.LIST.values) {
    const match = LIST_LINE.exec(rawLine);
    if (!match) continue;
    const id = Number(match[1]);
    ids.add(id);
    const listedSsid = match[2].trim();
    if (listedSsid) {
      if (!bySsid.has(listedSsid)) bySsid.set(listedSsid, id);
      if (!byId.has(id)) byId.set(id, listedSsid);
    }
  }
  return Object.freeze({ ok: true, ids, bySsid, byId });
}

export function buildConnectWifiCommand(nonce, {
  ssid,
  security,
  password = '',
  hidden = false,
  androidSdk = MIN_IN_BROWSER_WIFI_SDK,
}) {
  assertNonce(nonce);
  const valid = parseSavedWifi({ ssid, security, password });
  if (!valid) throw new Error('invalid_wifi');
  if (hidden && !supportsHiddenWifi(androidSdk)) throw new Error('hidden_unsupported');
  const passArg = valid.password ? ` ${shellQuote(valid.password)}` : '';
  const hiddenArg = hidden ? ' -h' : '';
  return frameProgram(CONNECT_PREFIX, nonce, [
    ['ENABLE', 'cmd wifi set-wifi-enabled enabled >/dev/null 2>&1'],
    ['CONNECT', `cmd wifi connect-network ${shellQuote(valid.ssid)} ${valid.security}${passArg}${hiddenArg} 2>&1`],
  ]);
}

export function parseConnectWifi(text, nonce) {
  if (typeof text !== 'string' || !/^[0-9a-f]{32}$/.test(nonce)) return false;
  const fail = () => { throw new Error('malformed'); };
  let sections;
  try {
    sections = readSections(decodeLines(text, MAX_START_BYTES, fail, 'unicode'), nonce, CONNECT_PREFIX, ['ENABLE', 'CONNECT'], fail);
  } catch {
    return false;
  }
  if (sections.CONNECT.status !== 0) return false;
  const body = sections.CONNECT.values.join('\n');
  return CONNECT_OK.test(body) && !CONNECT_FAIL.test(body);
}

export function buildForgetNetworkCommand(nonce, netId) {
  assertNonce(nonce);
  if (!Number.isSafeInteger(netId) || netId < 0 || netId > 999999) throw new Error('invalid_net_id');
  return frameProgram(FORGET_PREFIX, nonce, [['FORGET', `cmd wifi forget-network ${netId} >/dev/null 2>&1`]]);
}

export function buildWifiJoinStatusCommand(nonce, netId = null) {
  assertNonce(nonce);
  const sections = [['STATUS', 'cmd wifi status 2>/dev/null']];
  if (Number.isSafeInteger(netId) && netId >= 0 && netId <= 999999) {
    sections.push([
      'CONFIG',
      `dumpsys wifi 2>/dev/null | awk -v id=${netId} '/^ID: /{show=($2==id)} /WifiConfigManager - Configured networks End/{show=0} show{print}'`,
    ]);
  }
  return frameProgram(STATUS_PREFIX, nonce, sections);
}

export function parseWifiJoinStatus(text, nonce, { hasConfig = false } = {}) {
  if (typeof text !== 'string' || !/^[0-9a-f]{32}$/.test(nonce)) return EMPTY_JOIN_STATUS;
  const fail = () => { throw new Error('malformed'); };
  const names = hasConfig ? ['STATUS', 'CONFIG'] : ['STATUS'];
  let sections;
  try {
    sections = readSections(decodeLines(text, MAX_STATUS_BYTES, fail, 'unicode'), nonce, STATUS_PREFIX, names, fail);
  } catch {
    return EMPTY_JOIN_STATUS;
  }
  const statusLines = sections.STATUS.status === 0 ? sections.STATUS.values : [];
  const statusBody = statusLines.join('\n');
  const connectedSsid = parseConnectedSsid(statusLines);
  const disconnected = connectedSsid === null && statusLines.some(line => DISCONNECTED_STATUS.test(line.trim()));
  const statusOk = sections.STATUS.status === 0 && (connectedSsid !== null || disconnected);
  const supplicant = SUPPLICANT_STATE.exec(statusBody)?.[1] ?? null;
  const configLines = hasConfig && sections.CONFIG.status === 0 ? sections.CONFIG.values : [];
  const wrongPassword = configLines.some(rawLine => {
    const match = DISABLE_REASON_LINE.exec(rawLine);
    return Boolean(match && WRONG_PASSWORD.test(match[1]));
  });
  return Object.freeze({
    statusOk,
    wrongPassword,
    connected: connectedSsid !== null,
    disconnected,
    connectedSsid,
    supplicant,
  });
}

async function joinPanelWifiNetworkViaApp(adb, newNonce, port, valid, {
  androidSdk = MIN_APP_LOOPBACK_WIFI_SDK,
  hidden = false,
  signal,
  isActive = () => true,
  requestJson = requestUsbAppJson,
  ensureCurrent = () => {},
  quarantine = () => {},
  runShell = readShell,
  readAddress = readSetupAddress,
  sleep = abortableSleep,
  now = () => performance.now(),
  timeoutMs = WIFI_JOIN_TIMEOUT_MS,
  pollIntervalMs = WIFI_JOIN_POLL_MS,
  onPhase = () => {},
} = {}) {
  const appOpts = { port, ensureCurrent, quarantine, signal };
  if (androidSdk === ANDROID_10_SDK) {
    await enableWifiViaUsbShell(adb, newNonce, { runShell, signal });
    if (!isActive() || signal?.aborted) {
      return Object.freeze({ status: 'aborted', addressResult: null, wifiVerified: false });
    }
  }

  let joinResp;
  try {
    joinResp = await raceAbort(
      requestJson(adb, '/api/v1/wifi/join', {
        ...appOpts,
        request: {
          ssid: valid.ssid,
          security: valid.security,
          password: valid.password,
          hidden: Boolean(hidden),
        },
        timeoutMs: 8000,
        acceptedStatuses: [200, 400, 403, 404, 405, 409, 501, 502],
      }),
      signal,
    );
  } catch (error) {
    rethrowSessionError(error);
    return Object.freeze({ status: 'unsupported', addressResult: null, wifiVerified: false });
  }
  if (!isActive() || signal?.aborted) {
    return Object.freeze({ status: 'aborted', addressResult: null, wifiVerified: false });
  }
  if (!joinResp || joinResp.status === 404 || joinResp.status === 405 || joinResp.status === 501 ||
      (joinResp.status === 502 && joinResp.data?.error === 'suggestions_disallowed')) {
    return Object.freeze({ status: 'unsupported', addressResult: null, wifiVerified: false });
  }
  if (joinResp.status === 400 && joinResp.data?.error === 'unsupported_security') {
    return Object.freeze({ status: 'unsupported_security', addressResult: null, wifiVerified: false });
  }
  if (joinResp.status !== 200 || joinResp.data?.ok !== true) {
    return Object.freeze({ status: 'failed', addressResult: null, wifiVerified: false });
  }

  const isSuggestion = joinResp.data.mode === 'suggestion';
  const netId = Number.isSafeInteger(joinResp.data.net_id) ? joinResp.data.net_id : null;
  const canForget = joinResp.data.added === true && (isSuggestion || netId !== null);
  const forgetAdded = async () => {
    if (!canForget || !isActive() || signal?.aborted) return;
    try {
      await raceAbort(
        requestJson(adb, '/api/v1/wifi/forget', {
          ...appOpts,
          request: isSuggestion ? {} : { net_id: netId },
          acceptedStatuses: [200, 400, 403, 404, 501, 502],
        }),
        signal,
      );
    } catch (error) {
      rethrowSessionError(error);
    }
  };
  onPhase('connecting');
  const deadline = now() + timeoutMs;
  let lastAddress = null;

  const readAppStatus = async () => {
    try {
      const path = netId === null ? '/api/v1/wifi/status' : `/api/v1/wifi/status?net_id=${netId}`;
      const resp = await raceAbort(
        requestJson(adb, path, { ...appOpts, acceptedStatuses: [200, 400, 403, 404, 501] }),
        signal,
      );
      if (!isActive() || signal?.aborted) return null;
      if (!resp || resp.status !== 200 || !resp.data || typeof resp.data !== 'object') {
        return EMPTY_JOIN_STATUS;
      }
      const d = resp.data;
      const connected = d.connected === true;
      const disconnected = d.connected === false;
      const connectedSsid = typeof d.connected_ssid === 'string' && d.connected_ssid ? d.connected_ssid : null;
      const connectedNetId = Number.isSafeInteger(d.connected_net_id) ? d.connected_net_id : null;
      const wrongPassword = d.wrong_password === true;
      const supplicant = typeof d.supplicant_state === 'string' && d.supplicant_state ? d.supplicant_state : null;
      return Object.freeze({
        statusOk: true,
        wrongPassword,
        connected,
        disconnected,
        connectedSsid,
        connectedNetId,
        supplicant,
      });
    } catch (error) {
      rethrowSessionError(error);
      return EMPTY_JOIN_STATUS;
    }
  };

  const connectedToTarget = status => {
    if (!status?.statusOk || !status.connected) return false;
    if (status.connectedSsid !== null) return status.connectedSsid === valid.ssid;
    return netId !== null && status.connectedNetId === netId;
  };

  const matchesTarget = status => connectedToTarget(status) && !status.wrongPassword;

  // Once a ready LAN address has arrived, never call /forget: preserving the
  // panel's working connection avoids stranding setup on any inconclusive,
  // pending, or contradictory status, while wifiVerified still requires
  // positive uncontradicted association before saving credentials.
  const finalizeReady = async addressResult => {
    const status = await readAppStatus();
    if (!status) {
      return Object.freeze({ status: 'aborted', addressResult: null, wifiVerified: false });
    }
    const wifiVerified = matchesTarget(status);
    return Object.freeze({ status: 'ready', addressResult, wifiVerified });
  };

  while (isActive() && !signal?.aborted) {
    const addressResult = await raceAbort(readAddress(adb, newNonce, port), signal);
    if (!isActive() || signal?.aborted) {
      return Object.freeze({ status: 'aborted', addressResult: null, wifiVerified: false });
    }
    if (addressResult?.status === 'ready' && addressResult.url) {
      return finalizeReady(addressResult);
    }
    if (addressResult) lastAddress = addressResult;

    const status = await readAppStatus();
    if (!status) return Object.freeze({ status: 'aborted', addressResult: null, wifiVerified: false });
    if (status.statusOk && status.wrongPassword && status.disconnected) {
      await forgetAdded();
      return Object.freeze({ status: 'wrong_password', addressResult: null, wifiVerified: false });
    }
    if (connectedToTarget(status)) {
      onPhase('waiting_address');
    }

    if (now() >= deadline) break;
    const waited = await sleep(pollIntervalMs, signal);
    if (!waited || !isActive() || signal?.aborted) {
      return Object.freeze({ status: 'aborted', addressResult: null, wifiVerified: false });
    }
  }

  if (!isActive() || signal?.aborted) {
    return Object.freeze({ status: 'aborted', addressResult: null, wifiVerified: false });
  }
  const finalAddress = await raceAbort(readAddress(adb, newNonce, port), signal);
  if (!isActive() || signal?.aborted) {
    return Object.freeze({ status: 'aborted', addressResult: null, wifiVerified: false });
  }
  if (finalAddress?.status === 'ready' && finalAddress.url) {
    return finalizeReady(finalAddress);
  }
  const finalStatus = await readAppStatus();
  if (!finalStatus) {
    return Object.freeze({ status: 'aborted', addressResult: null, wifiVerified: false });
  }
  if ((finalAddress ?? lastAddress)?.status === 'address_not_found' && connectedToTarget(finalStatus)) {
    return Object.freeze({
      status: 'address_not_found',
      addressResult: finalAddress ?? lastAddress,
      wifiVerified: matchesTarget(finalStatus),
    });
  }
  if (finalStatus.statusOk && finalStatus.disconnected &&
      Boolean(finalStatus.supplicant) && finalStatus.supplicant !== 'UNKNOWN') {
    await forgetAdded();
  }
  return Object.freeze({ status: 'failed', addressResult: null, wifiVerified: false });
}

export async function joinPanelWifiNetwork(adb, newNonce, port, {
  ssid,
  security,
  password = '',
  hidden = false,
  androidSdk = MIN_IN_BROWSER_WIFI_SDK,
  signal,
  isActive = () => true,
  requestJson = requestUsbAppJson,
  ensureCurrent = () => {},
  quarantine = () => {},
  runShell = readShell,
  readAddress = readSetupAddress,
  sleep = abortableSleep,
  now = () => performance.now(),
  timeoutMs = WIFI_JOIN_TIMEOUT_MS,
  pollIntervalMs = WIFI_JOIN_POLL_MS,
  onPhase = () => {},
} = {}) {
  const valid = parseSavedWifi({ ssid, security, password });
  if (!valid) return Object.freeze({ status: 'invalid', addressResult: null });
  if (hidden && !supportsHiddenWifi(androidSdk)) {
    return Object.freeze({ status: 'hidden_unsupported', addressResult: null });
  }
  if (!isActive() || signal?.aborted) return Object.freeze({ status: 'aborted', addressResult: null });
  if (usesAppLoopbackWifi(androidSdk)) {
    return joinPanelWifiNetworkViaApp(adb, newNonce, port, valid, {
      androidSdk, hidden, signal, isActive, requestJson, ensureCurrent, quarantine,
      runShell, readAddress, sleep, now, timeoutMs, pollIntervalMs, onPhase,
    });
  }

  const listIds = async () => {
    const nonce = newNonce();
    try {
      const text = await raceAbort(
        runShell(adb, buildListNetworksCommand(nonce), { maximum: MAX_STATUS_BYTES, timeoutMs: 8000 }),
        signal,
      );
      if (!isActive() || signal?.aborted) return null;
      return parseListNetworks(text, nonce);
    } catch (error) {
      rethrowSessionError(error);
      return Object.freeze({ ok: false, ids: new Set() });
    }
  };

  const forgetAdded = async netId => {
    if (!Number.isSafeInteger(netId) || !isActive() || signal?.aborted) return;
    try {
      await raceAbort(
        runShell(adb, buildForgetNetworkCommand(newNonce(), netId), { maximum: MAX_START_BYTES, timeoutMs: 8000 }),
        signal,
      );
    } catch (error) {
      rethrowSessionError(error);
    }
  };

  const before = await listIds();
  if (!before) return Object.freeze({ status: 'aborted', addressResult: null });
  if (!before.ok) return Object.freeze({ status: 'unsupported', addressResult: null });

  let initiated = false;
  try {
    const nonce = newNonce();
    const text = await raceAbort(
      runShell(adb, buildConnectWifiCommand(nonce, { ...valid, hidden, androidSdk }),
        { maximum: MAX_START_BYTES, timeoutMs: 10000 }),
      signal,
    );
    if (!isActive() || signal?.aborted) return Object.freeze({ status: 'aborted', addressResult: null });
    initiated = parseConnectWifi(text, nonce);
  } catch (error) {
    rethrowSessionError(error);
    return Object.freeze({ status: 'unsupported', addressResult: null });
  }
  if (!initiated) return Object.freeze({ status: 'unsupported', addressResult: null });

  onPhase('connecting');
  const deadline = now() + timeoutMs;
  let addedNetId = null;
  let trackedNetId = before.bySsid.get(valid.ssid) ?? null;
  let lastAddress = null;
  let lastStatus = null;

  const discoverAddedNetId = async () => {
    if (addedNetId !== null) return true;
    const after = await listIds();
    if (!after) return false;
    if (after.ok) {
      const addedForSsid = [...after.ids].filter(id => !before.ids.has(id) && after.byId.get(id) === valid.ssid);
      if (addedForSsid.length === 1) {
        addedNetId = addedForSsid[0];
        trackedNetId = addedNetId;
      } else if (trackedNetId === null && after.bySsid.has(valid.ssid)) {
        trackedNetId = after.bySsid.get(valid.ssid);
      }
    }
    return true;
  };

  const readJoinStatus = async () => {
    try {
      const statusNonce = newNonce();
      const hasConfig = trackedNetId !== null;
      const statusText = await raceAbort(
        runShell(adb, buildWifiJoinStatusCommand(statusNonce, trackedNetId),
          { maximum: MAX_STATUS_BYTES, timeoutMs: 8000 }),
        signal,
      );
      if (!isActive() || signal?.aborted) return null;
      return parseWifiJoinStatus(statusText, statusNonce, { hasConfig });
    } catch (error) {
      rethrowSessionError(error);
      return EMPTY_JOIN_STATUS;
    }
  };

  // A LAN address can arrive from Ethernet or another Wi-Fi network while this
  // attempt fails. Keep setup available, prove association to the selected SSID
  // before marking credentials verified, and forget the newly added entry only
  // on conclusive evidence that the panel is not joined to it.
  const finalizeReady = async addressResult => {
    if (!await discoverAddedNetId()) {
      return Object.freeze({ status: 'aborted', addressResult: null, wifiVerified: false });
    }
    const status = await readJoinStatus();
    if (!status) {
      return Object.freeze({ status: 'aborted', addressResult: null, wifiVerified: false });
    }
    const wifiVerified = status.statusOk && status.connectedSsid === valid.ssid && !status.wrongPassword;
    const confirmedMismatch = status.wrongPassword || (status.statusOk && status.connectedSsid !== valid.ssid);
    if (confirmedMismatch) {
      await forgetAdded(addedNetId);
    }
    return Object.freeze({ status: 'ready', addressResult, wifiVerified });
  };

  while (isActive() && !signal?.aborted) {
    const addressResult = await raceAbort(readAddress(adb, newNonce, port), signal);
    if (!isActive() || signal?.aborted) return Object.freeze({ status: 'aborted', addressResult: null, wifiVerified: false });
    if (addressResult?.status === 'ready' && addressResult.url) {
      return finalizeReady(addressResult);
    }
    if (addressResult) lastAddress = addressResult;

    if (!await discoverAddedNetId()) {
      return Object.freeze({ status: 'aborted', addressResult: null, wifiVerified: false });
    }

    const status = await readJoinStatus();
    if (!status) return Object.freeze({ status: 'aborted', addressResult: null, wifiVerified: false });
    lastStatus = status;
    if (lastStatus.wrongPassword) {
      await forgetAdded(addedNetId);
      return Object.freeze({ status: 'wrong_password', addressResult: null, wifiVerified: false });
    }
    if (lastStatus.connectedSsid === valid.ssid) {
      onPhase('waiting_address');
    }

    if (now() >= deadline) break;
    const waited = await sleep(pollIntervalMs, signal);
    if (!waited || !isActive() || signal?.aborted) {
      return Object.freeze({ status: 'aborted', addressResult: null, wifiVerified: false });
    }
  }

  if (!isActive() || signal?.aborted) return Object.freeze({ status: 'aborted', addressResult: null, wifiVerified: false });
  const finalAddress = await raceAbort(readAddress(adb, newNonce, port), signal);
  if (!isActive() || signal?.aborted) return Object.freeze({ status: 'aborted', addressResult: null, wifiVerified: false });
  if (finalAddress?.status === 'ready' && finalAddress.url) {
    return finalizeReady(finalAddress);
  }
  if ((finalAddress ?? lastAddress)?.status === 'address_not_found' &&
      lastStatus?.connectedSsid === valid.ssid && !lastStatus?.wrongPassword) {
    return Object.freeze({ status: 'address_not_found', addressResult: finalAddress ?? lastAddress, wifiVerified: true });
  }
  await forgetAdded(addedNetId);
  return Object.freeze({ status: 'failed', addressResult: null, wifiVerified: false });
}
