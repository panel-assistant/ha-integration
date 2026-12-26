import test from 'node:test';
import assert from 'node:assert/strict';
import { webcrypto } from 'node:crypto';
import { startReleaseHandoff } from '../src/ha-release-handoff.mjs';
import { handoffOptions, receiveReleaseHandoff, requestWebViewAdmission, requestWebViewMirror } from '../src/release-handoff.mjs';
import { provisionUsbWebView } from '../src/webview.mjs';
import { ackUsbWebViewOwnership, readUsbWebView } from '../src/usb-health.mjs';

const state = transaction => ({ schema: 1, supported: true, eligible: true,
  candidate: { sha256: 'c'.repeat(64) }, transaction });
const allowAll = async () => ({ admitted: true, reason: null });
const sampleIdentity = { discovery_id: 'a'.repeat(64), legacy_discovery_id: 'b'.repeat(64) };
const stubIdentity = async () => sampleIdentity;

test('USB uses the existing ADB loopback carrier and sends only the pinned identity', async () => {
  const requests = [];
  const admittedIdentities = [];
  const replies = [state(null), state({state: 'deferred', reason: 'no_privileged_route'})];
  const healthLine = `ha-paneld 1.1.0-rc1 panel=tpa10 build=1.1.0-rc1 cfg=01234567 did=${sampleIdentity.discovery_id} identity=install legacy_did=${sampleIdentity.legacy_discovery_id}\n`;
  const adb = { createSocket: async service => {
    assert.equal(service, 'tcp:8888\0');
    let reqText = '';
    let respond;
    const ready = new Promise(resolve => { respond = resolve; });
    return {
      writable: new WritableStream({
        write(bytes) {
          reqText += new TextDecoder().decode(bytes);
          requests.push(reqText);
          respond(reqText);
        },
      }),
      readable: new ReadableStream({
        async start(controller) {
          const text = await ready;
          const body = text.startsWith('GET /api/v1/health') ? healthLine : JSON.stringify(replies.shift());
          controller.enqueue(new TextEncoder().encode(`HTTP/1.1 200 OK\r\nContent-Length: ${body.length}\r\n\r\n${body}`));
          controller.close();
        },
      }),
      close: async () => {},
    };
  }};
  let quarantined = false;
  assert.equal(await provisionUsbWebView(adb, 'pa-usb-id',
    {
      quarantine: () => {quarantined = true;},
      admit: async (_obs, identity) => { admittedIdentities.push(identity); return { admitted: true, reason: null }; },
    }), 'deferred');
  assert.match(requests[0], /^GET \/api\/v1\/webview/);
  assert.match(requests[1], /^GET \/api\/v1\/health/);
  assert.match(requests[2], /^POST \/api\/v1\/webview/);
  assert.deepEqual(admittedIdentities, [sampleIdentity]);
  assert.deepEqual(JSON.parse(requests[2].split('\r\n\r\n')[1]), {
    request_id: 'pa-usb-id', artifact_sha256: 'c'.repeat(64),
  });
  assert.equal(quarantined, false);
});

test('an old app refusing the optional route keeps its USB session', async () => {
  let quarantined = false;
  const adb = {createSocket: async () => ({
    writable: new WritableStream(), readable: new ReadableStream({start(controller) {
      controller.enqueue(new TextEncoder().encode('HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n'));
      controller.close();
    }}), close: async () => {},
  })};
  assert.equal(await readUsbWebView(adb, {quarantine: () => {quarantined = true;}}), null);
  assert.equal(quarantined, false);
});

test('resumed, unknown, and lost-reply operations are never submitted again', async () => {
  for (const terminal of ['installed', 'deferred', 'rejected', 'submitted_unknown']) {
    const calls = [];
    await provisionUsbWebView({}, 'id', {}, {read: async (_, options) => {
      calls.push(options); return state({state: terminal});
    }});
    assert.equal(calls.length, 1);
    assert.equal(calls[0].request, undefined);
  }
  let submissions = 0;
  assert.equal(await provisionUsbWebView({}, 'id', {admit: allowAll}, {
    read: async (_, options) => {
      if (!options.request) return state(null);
      submissions++; throw new Error('reply lost');
    },
    readIdentity: stubIdentity,
  }), 'unknown');
  assert.equal(submissions, 1);
});

test('a lost optional reply closes its socket and leaves setup usable; failed close retires the connection', async () => {
  for (const closeFails of [false, true]) {
    let quarantined = false, closed = false;
    const adb = { createSocket: async () => ({
      writable: new WritableStream(), readable: new ReadableStream(),
      close: async () => { closed = true; if (closeFails) throw new Error('close failed'); },
    }) };
    await assert.rejects(readUsbWebView(adb, {
      timeoutMs: 5, quarantine: () => { quarantined = true; },
      request: {request_id: 'id', artifact_sha256: 'c'.repeat(64)},
    }));
    assert.equal(closed, true);
    assert.equal(quarantined, closeFails);
  }
});

test('polling in-progress work stops at its bound without another submission', async () => {
  let reads = 0, submissions = 0;
  const result = await provisionUsbWebView({}, 'id', {}, {
    read: async (_, options) => { reads++; if (options.request) submissions++; return state({state: 'downloading'}); },
    pause: async () => {}, attempts: 2,
  });
  assert.equal(result, 'unknown');
  assert.equal(reads, 3);
  assert.equal(submissions, 0);
});

test('an installing provider can rebind native HTTP while USB only reconnects its read socket', async () => {
  const replies = [state(null), state({state: 'installing'}), new Error('native process restarting'), state({state: 'installed'})];
  const requests = [];
  const result = await provisionUsbWebView({}, 'id', {admit: allowAll}, {
    read: async (_, options) => {
      requests.push(options.request ?? null);
      const next = replies.shift();
      if (next instanceof Error) throw next;
      return next;
    }, readIdentity: stubIdentity, pause: async () => {}, attempts: 3,
  });
  assert.equal(result, 'installed');
  assert.equal(requests.filter(Boolean).length, 1);
  assert.equal(requests.length, 4);
});

test('USB WebView provisioning fails closed without admission and refuses candidates blocked by PA policy', async () => {
  const tpa10Pin156 = {
    schema: 1, supported: true, eligible: true,
    profile_id: 'tpa10', android_sdk: 30, supported_abis: ['armeabi-v7a'],
    provider: { package: 'com.android.webview' },
    candidate: {
      package: 'com.android.webview', abis: ['armeabi-v7a'],
      version_name: '156.0.8078.47', sha256: 'c'.repeat(64),
    },
    transaction: null,
  };
  let posts = 0;
  const read = async (_, options) => { if (options?.request) posts++; return tpa10Pin156; };

  // Without an admission callback, provisionUsbWebView fails closed and never POSTs.
  assert.equal(await provisionUsbWebView({}, 'pa-usb-no-admit', {}, { read, readIdentity: stubIdentity }), 'policy_unavailable');
  assert.equal(posts, 0);

  // If panel identity cannot be read, provisionUsbWebView fails closed and never POSTs.
  assert.equal(await provisionUsbWebView({}, 'pa-usb-no-identity', { admit: allowAll }, {
    read,
    readIdentity: async () => { throw new Error('health_unavailable'); },
  }), 'unknown');
  assert.equal(posts, 0);

  // Full opener <-> installer bridge: Home Assistant refuses the TPA10 Chromium 156 pin under a cap.
  const haListeners = new Set(), installerListeners = new Set();
  const calls = [];
  const metadata = {
    id: 'a'.repeat(32), tag: 'v1.2.3', checksum: btoa('checksum'),
    checksum_signature: btoa('s'.repeat(256)), descriptor: btoa('{}'),
    descriptor_signature: btoa('d'.repeat(256)), apk_size: 3, apk_sha256: 'b'.repeat(64),
  };
  const jsonResp = (value, status = 200) => new Response(JSON.stringify(value),
    { status, headers: { 'Content-Type': 'application/json' } });
  const responses = [
    jsonResp(metadata),
    new Response('apk'),
    jsonResp({ admitted: false, reason: 'unsupported_sdk' }),
  ];
  let opened;
  const child = {
    closed: false,
    postMessage(data) {
      for (const fn of [...installerListeners]) {
        fn({ source: openerProxy, origin: 'http://ha.example:8123', data });
      }
    },
  };
  const openerProxy = {
    closed: false,
    postMessage(data) {
      for (const fn of [...haListeners]) {
        fn({ source: child, origin: 'https://installer.example', data });
      }
    },
  };
  const haWindow = {
    crypto: webcrypto, location: { origin: 'http://ha.example:8123' },
    addEventListener: (type, fn) => { if (type === 'message') haListeners.add(fn); },
    removeEventListener: (_, fn) => haListeners.delete(fn),
    open: url => { opened = new URL(url); return child; },
  };
  const installerWindow = {
    crypto: webcrypto, opener: openerProxy,
    addEventListener: (type, fn) => { if (type === 'message') installerListeners.add(fn); },
    removeEventListener: (_, fn) => installerListeners.delete(fn),
  };
  const hass = {
    fetchWithAuth: async (...args) => { calls.push(args); return responses.shift(); },
  };
  const handoff = startReleaseHandoff(hass, 'https://installer.example/', { windowObject: haWindow });
  const nonce = new URLSearchParams(opened.hash.slice(1)).get('nonce');
  const tick = () => new Promise(resolve => setImmediate(resolve));
  openerProxy.postMessage({ type: 'ha-paneld/usb-ready', nonce, webviewAdmit: 1, rendererAdmit: 1 });
  await tick(); await tick();
  openerProxy.postMessage({ type: 'ha-paneld/usb-verified', nonce });
  await handoff.completion;

  const outcome = await provisionUsbWebView({}, 'pa-usb-tpa10-156', {
    admit: (observation, identity) => requestWebViewAdmission({
      windowObject: installerWindow,
      options: { origin: 'http://ha.example:8123', nonce },
      observation,
      identity,
    }),
  }, { read, readIdentity: stubIdentity });
  assert.equal(outcome, 'unsupported_sdk');
  assert.equal(posts, 0);
  assert.equal(calls.at(-1)[0], '/api/panel_assistant/usb/webview_admit');
  assert.deepEqual(JSON.parse(calls.at(-1)[1].body), { observation: tpa10Pin156, identity: sampleIdentity });
  handoff.cancel();
});

test('missing-version fallback route blocks legacy 1.0.9 popup before handoff and requires gate-capable ready', async () => {
  const haListeners = new Set(), popupListeners = new Set();
  const haCalls = [], popupMessages = [];
  const metadata = {
    id: 'a'.repeat(32), tag: 'v1.2.3', checksum: btoa('checksum'),
    checksum_signature: btoa('s'.repeat(256)), descriptor: btoa('{}'),
    descriptor_signature: btoa('d'.repeat(256)), apk_size: 3, apk_sha256: 'b'.repeat(64),
  };
  const jsonResp = (value, status = 200) => new Response(JSON.stringify(value),
    { status, headers: { 'Content-Type': 'application/json' } });
  const fallbackRoot = 'https://install.panel-assistant.io/';

  let openedUrl;
  let closes = 0;
  const child = {
    closed: false,
    close() { closes++; },
    postMessage(data) {
      popupMessages.push(data);
      for (const fn of [...popupListeners]) {
        fn({ source: openerProxy, origin: 'http://ha.example:8123', data });
      }
    },
  };
  const openerProxy = {
    closed: false,
    postMessage(data) {
      for (const fn of [...haListeners]) {
        fn({ source: child, origin: 'https://install.panel-assistant.io', data });
      }
    },
  };
  const haWindow = {
    crypto: webcrypto, location: { origin: 'http://ha.example:8123' },
    addEventListener: (type, fn) => { if (type === 'message') haListeners.add(fn); },
    removeEventListener: (_, fn) => haListeners.delete(fn),
    open: url => { openedUrl = new URL(url); return child; },
  };
  const tick = () => new Promise(resolve => setImmediate(resolve));

  // 1) Legacy v1.0.9 popup at the fallback root sends usb-ready without webviewAdmit.
  // Home Assistant refuses handoff immediately without fetching or sending any APK.
  const legacyStates = [];
  const legacyHandoff = startReleaseHandoff(
    { fetchWithAuth: async (...args) => { haCalls.push(args); return jsonResp(metadata); } },
    fallbackRoot,
    { windowObject: haWindow, onState: s => legacyStates.push(s) },
  );
  const legacyNonce = new URLSearchParams(openedUrl.hash.slice(1)).get('nonce');
  openerProxy.postMessage({ type: 'ha-paneld/usb-ready', nonce: legacyNonce });
  await assert.rejects(legacyHandoff.completion, { code: 'unavailable' });
  assert.deepEqual(haCalls, []);
  assert.deepEqual(popupMessages, [{ type: 'ha-paneld/usb-stopped', nonce: legacyNonce, code: 'unavailable' }]);
  assert.equal(closes, 1);
  popupMessages.length = 0;
  assert.equal(legacyStates.at(-1), 'unavailable');

  // 2) Real gate-capable popup (receiveReleaseHandoff) announces webviewAdmit: 1, rendererAdmit: 1 on
  // the fallback root, passes the ready gate, and delivers the bundle to the popup.
  const responses = [jsonResp(metadata), new Response('apk')];
  const capableHandoff = startReleaseHandoff(
    { fetchWithAuth: async (...args) => { haCalls.push(args); return responses.shift(); } },
    fallbackRoot,
    { windowObject: haWindow },
  );
  capableHandoff.completion.catch(() => {});
  const popupWindow = {
    isSecureContext: true, crypto: webcrypto, opener: openerProxy,
    location: { hash: openedUrl.hash, search: openedUrl.search },
    addEventListener: (type, fn) => { if (type === 'message') popupListeners.add(fn); },
    removeEventListener: (_, fn) => popupListeners.delete(fn),
  };
  const receiver = receiveReleaseHandoff({
    windowObject: popupWindow,
    options: handoffOptions(openedUrl.hash),
  });
  receiver.completion.catch(() => {});
  await tick(); await tick();
  assert.equal(haCalls.length, 2);
  assert.equal(haCalls[0][0], '/api/panel_assistant/usb/release');
  // The placeholder bytes fail verification, so a stop may already follow the one bundle.
  assert.deepEqual(popupMessages.slice(0, 2).map(({ type }) => type), ['ha-paneld/usb-answer', 'ha-paneld/usb-bundle']);
  assert.equal(popupMessages.filter(message => message.type === 'ha-paneld/usb-bundle').length, 1);
  receiver.cancel();
  capableHandoff.cancel();
  await assert.rejects(capableHandoff.completion, err => ['cancelled', 'verification_failed'].includes(err.code));
});

test('USB WebView provisioning mirrors committed ownership to Home Assistant and acknowledges the panel over USB', async () => {
  const haListeners = new Set(), installerListeners = new Set();
  const haCalls = [], usbRequests = [];
  const metadata = {
    id: 'a'.repeat(32), tag: 'v1.2.3', checksum: btoa('checksum'),
    checksum_signature: btoa('s'.repeat(256)), descriptor: btoa('{}'),
    descriptor_signature: btoa('d'.repeat(256)), apk_size: 3, apk_sha256: 'b'.repeat(64),
  };
  const jsonResp = (value, status = 200) => new Response(JSON.stringify(value),
    { status, headers: { 'Content-Type': 'application/json' } });
  const responses = [
    jsonResp(metadata),
    new Response('apk'),
    jsonResp({ admitted: true, reason: null }),
    jsonResp({ mirrored: true, revision: 2, panel_id: sampleIdentity.discovery_id }),
  ];
  let opened;
  const child = {
    closed: false,
    postMessage(data) {
      for (const fn of [...installerListeners]) {
        fn({ source: openerProxy, origin: 'http://ha.example:8123', data });
      }
    },
  };
  const openerProxy = {
    closed: false,
    postMessage(data) {
      for (const fn of [...haListeners]) {
        fn({ source: child, origin: 'https://installer.example', data });
      }
    },
  };
  const haWindow = {
    crypto: webcrypto, location: { origin: 'http://ha.example:8123' },
    addEventListener: (type, fn) => { if (type === 'message') haListeners.add(fn); },
    removeEventListener: (_, fn) => haListeners.delete(fn),
    open: url => { opened = new URL(url); return child; },
  };
  const installerWindow = {
    crypto: webcrypto, opener: openerProxy,
    addEventListener: (type, fn) => { if (type === 'message') installerListeners.add(fn); },
    removeEventListener: (_, fn) => installerListeners.delete(fn),
  };
  const hass = {
    fetchWithAuth: async (...args) => { haCalls.push(args); return responses.shift(); },
  };
  const handoff = startReleaseHandoff(hass, 'https://installer.example/', { windowObject: haWindow });
  const nonce = new URLSearchParams(opened.hash.slice(1)).get('nonce');
  const tick = () => new Promise(resolve => setImmediate(resolve));
  openerProxy.postMessage({ type: 'ha-paneld/usb-ready', nonce, webviewAdmit: 1, rendererAdmit: 1 });
  await tick(); await tick();
  openerProxy.postMessage({ type: 'ha-paneld/usb-verified', nonce });
  await handoff.completion;

  const committedObservation = {
    ...state({ state: 'installed' }),
    ownership: {
      schema: 1,
      state: 'committed',
      revision: 2,
      mirror_acked_revision: 0,
      mirror_pending: true,
      panel_id: sampleIdentity.discovery_id,
    },
  };
  const healthLine = `ha-paneld 1.1.0-rc2 panel=sonoff build=1.1.0-rc2 cfg=01234567 did=${sampleIdentity.discovery_id} identity=install legacy_did=${sampleIdentity.legacy_discovery_id}\n`;
  const replies = [state(null), committedObservation];
  const adb = {
    createSocket: async () => {
      let reqText = '';
      let respond;
      const ready = new Promise(resolve => { respond = resolve; });
      return {
        writable: new WritableStream({
          write(bytes) {
            reqText += new TextDecoder().decode(bytes);
            usbRequests.push(reqText);
            respond(reqText);
          },
        }),
        readable: new ReadableStream({
          async start(controller) {
            const text = await ready;
            let body;
            if (text.startsWith('GET /api/v1/health')) body = healthLine;
            else if (text.startsWith('POST /api/v1/webview/ownership-ack')) body = JSON.stringify({ ok: true });
            else body = JSON.stringify(replies.shift());
            controller.enqueue(new TextEncoder().encode(`HTTP/1.1 200 OK\r\nContent-Length: ${body.length}\r\n\r\n${body}`));
            controller.close();
          },
        }),
        close: async () => {},
      };
    },
  };

  let quarantined = false;
  const outcome = await provisionUsbWebView(adb, 'pa-usb-mirror-1', {
    quarantine: () => { quarantined = true; },
    admit: (observation, identity) => requestWebViewAdmission({
      windowObject: installerWindow,
      options: { origin: 'http://ha.example:8123', nonce },
      observation,
      identity,
    }),
    mirror: (observation, identity) => requestWebViewMirror({
      windowObject: installerWindow,
      options: { origin: 'http://ha.example:8123', nonce },
      observation,
      identity,
    }),
  }, { ack: ackUsbWebViewOwnership });
  assert.equal(outcome, 'installed');
  assert.equal(quarantined, false);
  assert.equal(haCalls.at(-1)[0], '/api/panel_assistant/usb/webview_mirror');
  assert.deepEqual(JSON.parse(haCalls.at(-1)[1].body), {
    observation: committedObservation,
    identity: sampleIdentity,
  });
  const ackReq = usbRequests.find(req => req.startsWith('POST /api/v1/webview/ownership-ack'));
  assert.ok(ackReq, 'expected USB ownership-ack POST after mirror succeeded');
  assert.deepEqual(JSON.parse(ackReq.split('\r\n\r\n')[1]), {
    revision: 2,
    panel_id: sampleIdentity.discovery_id,
  });
  handoff.cancel();
});

test('provisionUsbWebView skips mirror and ACK when discovery_id is absent or mirror fails', async () => {
  const committed = {
    ...state({ state: 'installed' }),
    ownership: {
      schema: 1,
      state: 'committed',
      revision: 2,
      mirror_acked_revision: 0,
      mirror_pending: true,
      panel_id: sampleIdentity.discovery_id,
    },
  };
  let mirrorCalls = 0;
  let ackCalls = 0;
  const outcomeNullId = await provisionUsbWebView({}, 'pa-usb-no-did', {
    quarantine: () => {},
    admit: async () => ({ admitted: true, reason: null }),
    mirror: async () => { mirrorCalls += 1; return { mirrored: true, revision: 2, panel_id: sampleIdentity.discovery_id }; },
  }, {
    read: async () => committed,
    readIdentity: async () => ({ discovery_id: null, legacy_discovery_id: null }),
    ack: async () => { ackCalls += 1; return true; },
  });
  assert.equal(outcomeNullId, 'installed');
  assert.equal(mirrorCalls, 0);
  assert.equal(ackCalls, 0);

  const outcomeFailedMirror = await provisionUsbWebView({}, 'pa-usb-mirror-503', {
    quarantine: () => {},
    admit: async () => ({ admitted: true, reason: null }),
    mirror: async () => { mirrorCalls += 1; return { mirrored: false, revision: 0, panel_id: null }; },
  }, {
    read: async () => committed,
    readIdentity: async () => sampleIdentity,
    ack: async () => { ackCalls += 1; return true; },
  });
  assert.equal(outcomeFailedMirror, 'installed');
  assert.equal(mirrorCalls, 1);
  assert.equal(ackCalls, 0);
});
