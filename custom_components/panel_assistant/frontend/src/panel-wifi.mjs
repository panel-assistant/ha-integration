import { decodeLines, frameProgram, readSections, readShell } from './shell-session.mjs';
import { readSetupAddress } from './panel-address.mjs';

// Fallback Wi-Fi onboarding over an open USB session: turn the radio on when
// allowed, open Android's own Wi-Fi settings screen on the panel, and poll for
// a private LAN address until the panel connects, the owner skips, or USB ends.

export const WIFI_SETTINGS_ACTIONS = Object.freeze([
  'android.settings.WIFI_SETTINGS',
  'android.settings.WIRELESS_SETTINGS',
]);
export const WIFI_POLL_INTERVAL_MS = 2000;

const PROBE_PREFIX = 'WIFISET';
const MAX_START_BYTES = 4096;
const START_OK = /^Starting:\s+Intent\b/;
const START_FAIL = /(?:^\s*(?:Error(?::|\s+type\s+\d+)|java\.lang\.|SecurityException|Permission Denial)|unable to resolve Intent|Activity not started,\s*unable to resolve)/i;

export function buildOpenWifiSettingsCommand(nonce, action, { enableWifi = false } = {}) {
  if (!/^[0-9a-f]{32}$/.test(nonce)) throw new Error('invalid_nonce');
  if (!WIFI_SETTINGS_ACTIONS.includes(action)) throw new Error('invalid_action');
  const sections = [];
  if (enableWifi) {
    // Best effort: Android 8/9 allow svc wifi enable, 11+ allow cmd wifi.
    sections.push(['ENABLE', 'svc wifi enable >/dev/null 2>&1 || cmd wifi set-wifi-enabled enabled >/dev/null 2>&1']);
  }
  sections.push(['START', `am start -a ${action} 2>&1`]);
  return frameProgram(PROBE_PREFIX, nonce, sections);
}

export function parseOpenWifiSettings(text, nonce, { enableWifi = false } = {}) {
  if (typeof text !== 'string' || !/^[0-9a-f]{32}$/.test(nonce)) return false;
  const fail = () => { throw new Error('malformed'); };
  const names = enableWifi ? ['ENABLE', 'START'] : ['START'];
  let sections;
  try {
    sections = readSections(decodeLines(text, MAX_START_BYTES, fail, 'ascii'), nonce, PROBE_PREFIX, names, fail);
  } catch {
    return false;
  }
  if (sections.START.status !== 0) return false;
  // am start exits 0 even when it cannot resolve an activity, writing Error:
  // to stdout. Require Starting: Intent and reject any Error or refusal line.
  const lines = sections.START.values.map(line => line.trim()).filter(Boolean);
  return lines.some(line => START_OK.test(line)) && !lines.some(line => START_FAIL.test(line));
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
      if (error?.message === 'session_closed' || error?.message === 'handoff_invalid') throw error;
      if (signal?.aborted || error?.message === 'shell_timeout') return Object.freeze({ opened: false, action: null });
    }
  }
  return Object.freeze({ opened: false, action: null });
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
