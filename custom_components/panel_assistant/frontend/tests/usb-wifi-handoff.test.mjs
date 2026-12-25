import test from 'node:test';
import assert from 'node:assert/strict';
import { webcrypto } from 'node:crypto';
import { startReleaseHandoff } from '../src/ha-release-handoff.mjs';
import { clearSavedWifi, requestSavedWifi, saveSavedWifi } from '../src/release-handoff.mjs';
import { parseSavedWifi } from '../src/shared.mjs';

const json = (value, status = 200) => new Response(JSON.stringify(value),
  { status, headers: { 'Content-Type': 'application/json' } });
const tick = () => new Promise(resolve => setImmediate(resolve));
const metadata = () => ({
  id: 'a'.repeat(32), tag: 'v1.2.3', checksum: btoa('checksum'),
  checksum_signature: btoa('s'.repeat(256)), descriptor: btoa('{}'),
  descriptor_signature: btoa('d'.repeat(256)), apk_size: 3, apk_sha256: 'b'.repeat(64),
});

async function servingOpener(extraResponses, { verify = true } = {}) {
  const listeners = new Set();
  const calls = [];
  const posts = [];
  const responses = [json(metadata()), new Response('apk'), ...extraResponses];
  const child = { closed: false, postMessage: (...args) => posts.push(args) };
  let opened;
  const windowObject = {
    crypto: webcrypto, location: { origin: 'http://ha.example:8123' },
    addEventListener: (type, fn) => { if (type === 'message') listeners.add(fn); },
    removeEventListener: (_, fn) => listeners.delete(fn),
    open: url => { opened = new URL(url); return child; },
  };
  const hass = {
    fetchWithAuth: async (...args) => {
      calls.push(args);
      const next = responses.shift();
      if (next instanceof Error) throw next;
      return next;
    },
  };
  const handle = startReleaseHandoff(hass, 'https://installer.example/', { windowObject });
  const nonce = new URLSearchParams(opened.hash.slice(1)).get('nonce');
  const send = (data, overrides = {}) => {
    for (const listener of listeners) {
      listener({ source: child, origin: 'https://installer.example', data: { nonce, ...data }, ...overrides });
    }
  };
  send({ type: 'ha-paneld/usb-ready', webviewAdmit: 1, rendererAdmit: 1 });
  await tick(); await tick();
  if (verify) { send({ type: 'ha-paneld/usb-verified' }); await handle.completion; }
  return { calls, posts, send, nonce, handle };
}

function installerWindow() {
  const listeners = new Set();
  const sent = [];
  const opener = { closed: false, postMessage: (...args) => sent.push(args) };
  const windowObject = {
    crypto: webcrypto,
    opener,
    addEventListener: (type, fn) => { if (type === 'message') listeners.add(fn); },
    removeEventListener: (_, fn) => listeners.delete(fn),
  };
  const options = { origin: 'http://ha.example:8123', nonce: 'c'.repeat(32) };
  const reply = (data, overrides = {}) => {
    for (const listener of [...listeners]) {
      listener({ source: opener, origin: options.origin, data: { nonce: options.nonce, ...data }, ...overrides });
    }
  };
  return { windowObject, options, sent, reply, listeners };
}

test('parseSavedWifi validates SSID, security allowlist, and WPA/open password bounds', () => {
  assert.deepEqual(parseSavedWifi({ ssid: 'Home IoT', security: 'wpa2', password: 'password123' }),
    { ssid: 'Home IoT', security: 'wpa2', password: 'password123' });
  assert.deepEqual(parseSavedWifi({ ssid: 'Guest', security: 'open', password: '' }),
    { ssid: 'Guest', security: 'open', password: '' });
  for (const bad of [
    null,
    { ssid: '', security: 'open', password: '' },
    { ssid: 'a'.repeat(33), security: 'open', password: '' },
    { ssid: 'bad\nssid', security: 'open', password: '' },
    { ssid: 'Home', security: 'wep', password: 'password123' },
    { ssid: 'Home', security: 'open', password: 'secret123' },
    { ssid: 'Home', security: 'wpa2', password: 'short' },
    { ssid: 'Home', security: 'wpa3', password: 'a'.repeat(64) },
    { ssid: 'Home', security: 'wpa2', password: 'password123', extra: 1 },
  ]) {
    assert.equal(parseSavedWifi(bad), null, JSON.stringify(bad));
  }
});

test('verified opener relays GET, POST, and DELETE for /api/panel_assistant/usb/wifi and refuses unverified or forged callers', async () => {
  const reqId1 = '1'.repeat(32);
  const reqId2 = '2'.repeat(32);
  const reqId3 = '3'.repeat(32);
  const saved = { ssid: 'Home IoT', security: 'wpa2', password: 'SuperPassword99' };
  const f = await servingOpener([json({ saved }), json({ saved: true }), json({ saved: false })]);
  try {
    f.send({ type: 'ha-paneld/usb-wifi-get', requestId: reqId1 });
    await tick(); await tick();
    assert.equal(f.calls[2][0], '/api/panel_assistant/usb/wifi');
    assert.equal(f.calls[2][1].method, 'GET');
    assert.deepEqual(f.posts.at(-1), [
      { type: 'ha-paneld/usb-wifi-get-result', nonce: f.nonce, requestId: reqId1, supported: true, saved },
      'https://installer.example',
    ]);

    f.send({ type: 'ha-paneld/usb-wifi-save', requestId: reqId2, ...saved });
    await tick(); await tick();
    assert.equal(f.calls[3][0], '/api/panel_assistant/usb/wifi');
    assert.equal(f.calls[3][1].method, 'POST');
    assert.deepEqual(JSON.parse(f.calls[3][1].body), saved);
    assert.deepEqual(f.posts.at(-1)[0],
      { type: 'ha-paneld/usb-wifi-save-result', nonce: f.nonce, requestId: reqId2, ok: true });

    f.send({ type: 'ha-paneld/usb-wifi-clear', requestId: reqId3 });
    await tick(); await tick();
    assert.equal(f.calls[4][0], '/api/panel_assistant/usb/wifi');
    assert.equal(f.calls[4][1].method, 'DELETE');
    assert.deepEqual(f.posts.at(-1)[0],
      { type: 'ha-paneld/usb-wifi-clear-result', nonce: f.nonce, requestId: reqId3, ok: true });

    // Forged origin, wrong nonce, or extra keys are ignored and never hit HA.
    const callsBefore = f.calls.length;
    f.send({ type: 'ha-paneld/usb-wifi-get', requestId: reqId1 }, { origin: 'https://evil.example' });
    f.send({ type: 'ha-paneld/usb-wifi-get', requestId: reqId1, nonce: 'f'.repeat(32) });
    f.send({ type: 'ha-paneld/usb-wifi-get', requestId: reqId1, extra: 1 });
    await tick();
    assert.equal(f.calls.length, callsBefore);
  } finally {
    f.handle.cancel();
  }

  const unverified = await servingOpener([json({ saved })], { verify: false });
  unverified.handle.completion.catch(() => {});
  try {
    unverified.send({ type: 'ha-paneld/usb-wifi-get', requestId: reqId1 });
    await tick();
    assert.equal(unverified.calls.length, 2, 'unverified installer never receives saved Wi-Fi');
  } finally {
    unverified.handle.cancel();
  }
});

test('installer window accepts only matching origin, source, nonce, and requestId for Wi-Fi storage replies', async () => {
  const w = installerWindow();
  const pendingGet = requestSavedWifi({ windowObject: w.windowObject, options: w.options, timeoutMs: 2000 });
  const reqId = w.sent[0][0].requestId;
  w.reply({ type: 'ha-paneld/usb-wifi-get-result', requestId: reqId, supported: true, saved: { ssid: 'Evil', security: 'open', password: '' } },
    { origin: 'https://evil.example' });
  w.reply({ type: 'ha-paneld/usb-wifi-get-result', requestId: '0'.repeat(32), supported: true, saved: null });
  w.reply({ type: 'ha-paneld/usb-handover-result', requestId: reqId, supported: true, saved: { ssid: 'WrongType', security: 'open', password: '' } });
  assert.equal(w.listeners.size, 1);
  const saved = { ssid: 'Studio', security: 'wpa3', password: 'ValidPassword123' };
  w.reply({ type: 'ha-paneld/usb-wifi-get-result', requestId: reqId, supported: true, saved });
  assert.deepEqual(await pendingGet, { supported: true, saved });
  assert.equal(w.listeners.size, 0);

  // Invalid credentials are rejected locally without posting to opener.
  assert.equal(await saveSavedWifi({ windowObject: w.windowObject, options: w.options, ssid: 'Studio', security: 'wpa2', password: 'short' }), false);
  assert.equal(w.sent.length, 1);

  const pendingSave = saveSavedWifi({ windowObject: w.windowObject, options: w.options, ...saved, timeoutMs: 2000 });
  const saveReqId = w.sent[1][0].requestId;
  w.reply({ type: 'ha-paneld/usb-wifi-save-result', requestId: saveReqId, ok: true });
  assert.equal(await pendingSave, true);

  const pendingClear = clearSavedWifi({ windowObject: w.windowObject, options: w.options, timeoutMs: 2000 });
  const clearReqId = w.sent[2][0].requestId;
  w.reply({ type: 'ha-paneld/usb-wifi-clear-result', requestId: clearReqId, ok: true });
  assert.equal(await pendingClear, true);

  // Older Home Assistant that never answers times out cleanly without rejecting.
  const older = installerWindow();
  assert.deepEqual(await requestSavedWifi({ windowObject: older.windowObject, options: older.options, timeoutMs: 10 }),
    { supported: false, saved: null });
});
