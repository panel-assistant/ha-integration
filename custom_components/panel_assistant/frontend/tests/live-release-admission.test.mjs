import test from 'node:test';
import assert from 'node:assert/strict';
import { receiveReleaseHandoff } from '../src/release-handoff.mjs';
import { createUsbTransactionPorts } from '../src/usb-transaction-ports.mjs';
import { LEGACY_PACKAGE_ID, PACKAGE_ID } from '../src/app-identity.mjs';
import { githubApkName } from '../src/release-identity.mjs';
import { RESIDUE_PROBES } from '../src/preflight.mjs';
import { startReleaseHandoff } from '../src/ha-release-handoff.mjs';

import { apkOf, buildTag, bundle, document, release, serialise, sign, sha256 } from './signed-feed.mjs';

const TAG = buildTag(772);
const { feed, feedSignature: signature } = await bundle(await document());
const apk = new Blob([apkOf(772)]);
const build = JSON.parse(new TextDecoder().decode(feed)).builds[0];
const key = release.publicKey;
// Preflight frames the old app's sections first, then this app's.
const PROBED = [LEGACY_PACKAGE_ID, PACKAGE_ID];
const metadata = () => ({ id: 'a'.repeat(32), tag: TAG, feed: btoa(String.fromCharCode(...feed)),
  feed_signature: btoa(String.fromCharCode(...signature)), apk_size: apk.size, apk_sha256: build.apkSha256 });
const json = value => new Response(JSON.stringify(value), { headers: { 'Content-Type': 'application/json' } });
const tick = () => new Promise(resolve => setImmediate(resolve));

async function session({ choose = true, rcTag = null, admission = () => json(metadata()), initial = metadata(),
  selectedApk = apk, verificationKey = key } = {}) {
  const haListeners = new Set(), usbListeners = new Set(), calls = [], requests = [], replies = [];
  let hash, search;
  const child = { closed: false, postMessage(data, origin) {
    replies.push(data);
    for (const listener of usbListeners) void listener({ source: opener, origin: 'https://ha.example', data });
  } };
  const opener = { closed: false, postMessage(data, origin) {
    requests.push(data);
    for (const listener of haListeners) listener({ source: child, origin: 'https://installer.example', data });
  } };
  const sender = startReleaseHandoff({ async fetchWithAuth(url, init) {
    calls.push([url, init]);
    if (calls.length === 1) return json(initial);
    if (calls.length === 2) return new Response(selectedApk);
    if (choose && calls.length === 3) return json(initial);
    return admission();
  } }, 'https://installer.example/', { rcTag, windowObject: {
    crypto, location: { origin: 'https://ha.example' },
    addEventListener: (type, fn) => { if (type === 'message') haListeners.add(fn); }, removeEventListener: (_, fn) => haListeners.delete(fn),
    open: url => { ({ hash, search } = new URL(url)); return child; },
  } });
  const windowObject = { crypto, opener, isSecureContext: true, location: { hash, search },
    addEventListener: (_, fn) => usbListeners.add(fn), removeEventListener: (_, fn) => usbListeners.delete(fn) };
  const receiver = receiveReleaseHandoff({ windowObject, verificationKey, timeoutMs: 1000 });
  let accepted;
  try {
    [accepted] = await Promise.all([receiver.completion, sender.completion]);
    if (choose) await accepted.chooseRenderer(adb, panel);
  } catch (error) {
    receiver.cancel();
    sender.cancel();
    throw error;
  }
  return { ...accepted, sender, receiver, opener, calls, requests, replies, usbListeners,
    close() { receiver.cancel(); sender.cancel(); } };
}

test('PA default feed admission preserves the original default and binds exact bytes each time', async () => {
  const f = await session();
  try {
    assert.equal(f.release.descriptor.releaseTag, TAG);
    await f.authenticate(); await f.authenticate();
    assert.equal(f.calls.length, 5);
    assert.ok(f.calls.slice(2).every(([, init]) => !JSON.parse(init.body).release_candidate));
    const requests = f.requests.filter(message => message.type === 'ha-paneld/usb-admission');
    assert.equal(requests.length, 2);
    assert.notEqual(requests[0].requestId, requests[1].requestId);
    assert.equal(requests[0].tag, TAG);
    assert.equal(requests[0].apkSha256, build.apkSha256);
    assert.equal(f.calls.filter(([, init]) => init.method === 'GET').length, 1);
  } finally { f.close(); }
});

test('an explicit feed choice remains explicit on fresh live PA admission', async () => {
  const f = await session({ rcTag: TAG });
  try {
    await f.authenticate();
    assert.equal(JSON.parse(f.calls.at(-1)[1].body).release_candidate, TAG);
  } finally { f.close(); }
});

for (const [name, admission] of [
  ['offline PA', () => { throw new Error('offline'); }],
  ['denied PA', () => new Response('{}', { status: 403 })],
  ['changed recommended tag', () => json({ ...metadata(), tag: buildTag(773) })],
  ['changed exact APK', () => json({ ...metadata(), apk_sha256: 'b'.repeat(64) })],
  ['malformed response', () => json({ ...metadata(), extra: true })],
]) test(`cached signed bytes cannot authorize mutation after ${name}`, async () => {
  const f = await session({ admission });
  try { await assert.rejects(f.authenticate(), /handoff_invalid/); }
  finally { f.close(); }
});

test('closed opener and an older opener that never answers fresh admission fail closed', async () => {
  const f = await session();
  try {
    f.opener.closed = true;
    await assert.rejects(f.authenticate(), /handoff_invalid/);
    f.opener.closed = false;
    f.opener.postMessage = () => {};
    await assert.rejects(f.authenticate(), /handoff_invalid/);
  } finally { f.close(); }
});

test('a Home Assistant page that goes away ends the renderer choice at once, waiting or not yet asked', async () => {
  const f = await session({ choose: false, admission: () => new Promise(() => {}) });
  try {
    const waiting = f.chooseRenderer(adb, panel);
    while (!f.requests.some(message => message.type === 'ha-paneld/usb-renderer')) await tick();
    f.sender.cancel();
    await assert.rejects(waiting, /handoff_invalid/);
    const asked = f.requests.length;
    await assert.rejects(f.chooseRenderer(adb, panel), /handoff_invalid/);
    await assert.rejects(f.authenticate(), /handoff_invalid/);
    assert.equal(f.requests.length, asked, 'nothing more is asked of a page that has gone');
  } finally { f.close(); }
});

test('a stop while the panel is still being read asks a page that has gone for nothing', async () => {
  const f = await session({ choose: false });
  try {
    let answer;
    const choosing = f.chooseRenderer({ createSocket: () => new Promise(resolve => { answer = resolve; }) }, panel);
    while (!answer) await tick();
    f.sender.cancel();
    const asked = f.requests.length;
    answer(await adb.createSocket());
    await assert.rejects(choosing, /handoff_invalid/);
    assert.equal(f.requests.length, asked);
  } finally { f.close(); }
});

test('after an ordinary error ends the session, a later stop is still heard and nothing else is', async () => {
  const listeners = new Set(), stops = [], nonce = '0'.repeat(32);
  const opener = { closed: false, postMessage() {} };
  const receiver = receiveReleaseHandoff({ onStop: code => stops.push(code), windowObject: { crypto, opener, isSecureContext: true,
    addEventListener: (_, fn) => listeners.add(fn), removeEventListener: (_, fn) => listeners.delete(fn),
    location: { search: '?renderer=1', hash: `#ha_origin=https%3A%2F%2Fha.example&nonce=${nonce}&rc=` } } });
  receiver.cancel();
  await assert.rejects(receiver.completion, /handoff_cancelled/);
  const send = (data, source = opener) => { for (const fn of [...listeners]) void fn({ source, origin: 'https://ha.example', data: { nonce, ...data } }); };
  send({ type: 'ha-paneld/usb-bundle', bundle: {}, apk: new Blob(['x']) });
  assert.deepEqual(stops, []);
  send({ type: 'ha-paneld/usb-stopped', code: 'cancelled' }, null);
  assert.deepEqual(stops, ['cancelled']);
});

// The Home Assistant page reloaded before this window was listening: its last message is lost, and
// the page there now knows nothing of this window.
for (const [name, search, answers, ends] of [
  ['a reloaded Home Assistant page', '?renderer=1&answers=1', false, 'no_answer'],
  ['a Home Assistant page still downloading the app', '?renderer=1&answers=1', true, null],
  ['an older Home Assistant page, which never answers,', '?renderer=1', false, null],
]) test(`${name} ${ends ? 'ends the wait in ten seconds' : 'keeps the full wait'}`, async t => {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  const nonce = '0'.repeat(32), stops = [];
  let listener;
  const opener = { closed: false, postMessage() {
    if (answers) void listener({ source: opener, origin: 'https://ha.example', data: { type: 'ha-paneld/usb-answer', nonce } });
  } };
  let ended = false;
  const receiver = receiveReleaseHandoff({ onStop: code => stops.push(code), windowObject: { crypto, opener, isSecureContext: true,
    addEventListener(_, fn) { listener = fn; }, removeEventListener() {},
    location: { search, hash: `#ha_origin=https%3A%2F%2Fha.example&nonce=${nonce}&rc=` } } });
  receiver.completion.catch(() => { ended = true; });
  t.mock.timers.tick(9999); await tick();
  assert.equal(ended, false);
  t.mock.timers.tick(1); await tick();
  assert.deepEqual([ended, stops], ends ? [true, [ends]] : [false, []]);
  t.mock.timers.tick(289999); await tick();
  assert.equal(ended, Boolean(ends));
  t.mock.timers.tick(1); await tick();
  assert.deepEqual([ended, stops], [true, ends ? [ends] : []]);
});

test('closing the Home Assistant tab ends the wait for the app', async t => {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  const opener = { closed: false, postMessage() {} };
  const stops = [];
  const receiver = receiveReleaseHandoff({ onStop: code => stops.push(code), windowObject: { crypto, opener, isSecureContext: true, addEventListener() {}, removeEventListener() {},
    location: { search: '?renderer=1&answers=1', hash: `#ha_origin=https%3A%2F%2Fha.example&nonce=${'0'.repeat(32)}&rc=` } } });
  opener.closed = true;
  t.mock.timers.tick(1000);
  await assert.rejects(receiver.completion, /handoff_invalid/);
  t.mock.timers.tick(300000);
  assert.deepEqual(stops, ['cancelled'], 'no later deadline replaces the reason');
});

test('saved signed bundle without a live HA opener cannot enter the production handoff', () => {
  assert.throws(() => receiveReleaseHandoff({ windowObject: { isSecureContext: true, opener: null,
    location: { hash: '' } } }), /handoff_invalid/);
});

for (const changed of [{ tag: buildTag(773) }, { apkSha256: 'b'.repeat(64) }, { admitted: false }, { extra: true }])
  test(`stale, wrong-origin, wrong-source and malformed replies cannot admit the next request: ${Object.keys(changed)[0]}`, async () => {
  let releaseAdmission;
  const f = await session({ admission: () => new Promise(resolve => { releaseAdmission = resolve; }) });
  try {
    const pending = f.authenticate();
    while (!releaseAdmission) await tick();
    const request = f.requests.at(-1);
    const result = { ...request, type: 'ha-paneld/usb-admission-result', admitted: true };
    for (const listener of f.usbListeners) {
      listener({ source: {}, origin: 'https://ha.example', data: result });
      listener({ source: f.opener, origin: 'https://evil.example', data: result });
      listener({ source: f.opener, origin: 'https://ha.example', data: { ...result, requestId: '0'.repeat(32) } });
    }
    let settled = false;
    void pending.finally(() => { settled = true; }).catch(() => {});
    await tick(); assert.equal(settled, false);
    for (const listener of f.usbListeners) listener({ source: f.opener, origin: 'https://ha.example',
      data: { ...result, ...changed } });
    await assert.rejects(pending, /handoff_invalid/);
    releaseAdmission(json(metadata()));
    await tick();
  } finally { f.close(); }
});

for (const phase of ['staging', 'installing']) for (const changedArtifact of [false, true])
  test(`${changedArtifact ? 'Artifact change' : 'PA loss'} after the final observation prevents ${phase} APK mutation`, async () => {
  let online = true;
  const f = await session({ admission: () => online || changedArtifact ? json(metadata()) : new Response('{}', { status: 403 }) });
  const target = { model: 'Test Panel', serial: 'SERIAL-1', primaryAbi: 'arm64-v8a', androidSdk: 34,
    rootMode: 'rootless', usbVendorId: 1, usbProductId: 2, usbSerial: 'usb' };
  const receipt = { id: 'a'.repeat(32), phase, target };
  const commands = [];
  const adb = { async createSocket(command) {
    commands.push(command);
    const n = command.match(/BEGIN:([a-f0-9]{32})/)?.[1];
    const section = (prefix, name, values, status = 0) =>
      [`${prefix}_${name}_BEGIN:${n}`, ...values, `${prefix}_${name}_END:${n}:${status}`];
    let body;
    const identity = { MODEL: target.model, SERIAL: target.serial, ABI: target.primaryAbi, SDK: '34',
      UID: '2000', SECURE: '1', DEBUGGABLE: '0', SU: 'absent' };
    if (command.includes('HAPANELD_POSTURE_BEGIN:')) {
      body = [`HAPANELD_POSTURE_BEGIN:${n}`, ...Object.entries(identity).flatMap(([name, value]) =>
        section('HAPANELD_POSTURE', name, [value])), `HAPANELD_POSTURE_END:${n}`, ''].join('\n');
    } else if (command.includes('HAPANELD_PREFLIGHT_BEGIN:')) {
      const lines = [`HAPANELD_PREFLIGHT_BEGIN:${n}`, ...Object.entries(identity).flatMap(([name, value]) =>
        section('HAPANELD_PREFLIGHT', name, [value])),
        ...section('HAPANELD_PREFLIGHT', 'LIVE', ['package:/system/framework/framework-res.apk'])];
      PROBED.forEach((_, index) => lines.push(
        ...section('HAPANELD_PREFLIGHT', `PACKAGE${index}`, [], 1),
        ...section('HAPANELD_PREFLIGHT', `RETAINED${index}`, [])));
      for (let index = 0; index < 3; index++) lines.push(...section('HAPANELD_PREFLIGHT', `BASE${index}`, ['readable']));
      RESIDUE_PROBES.forEach((_, index) => lines.push(...section('HAPANELD_PREFLIGHT', `RESIDUE${index}`, ['absent'])));
      body = [...lines, `HAPANELD_PREFLIGHT_END:${n}`, ''].join('\n');
    } else if (command.includes('HAPANELD_PATH_BEGIN:')) {
      online = false;
      body = `HAPANELD_PATH_BEGIN:${n}\nabsent\nHAPANELD_PATH_END:${n}:0\n`;
    } else if (command.includes('HAPANELD_PREPARE_BEGIN:')) {
      body = `HAPANELD_PREPARE_BEGIN:${n}\nHAPANELD_PREPARE_END:${n}:0\n`;
    } else if (command.includes('HAPANELD_STAGED_BEGIN:')) {
      online = false;
      body = [`HAPANELD_STAGED_BEGIN:${n}`, ...section('HAPANELD_STAGED', 'MODE', ['81a4']),
        ...section('HAPANELD_STAGED', 'SIZE', [String(apk.size)]),
        ...section('HAPANELD_STAGED', 'SHA', [`${build.apkSha256}  /data/local/tmp/ha-paneld-install-${receipt.id}.apk`]),
        `HAPANELD_STAGED_END:${n}`, ''].join('\n');
    } else { assert.fail(`APK mutation reached: ${command}`); }
    return { readable: new ReadableStream({ start(controller) {
      controller.enqueue(new TextEncoder().encode(body)); controller.close();
    } }), close: async () => {} };
  } };
  const ports = createUsbTransactionPorts({ adb, usbDevice: { vendorId: 1, productId: 2, serialNumber: 'usb' },
    authenticate: async () => {
      const current = await f.authenticate();
      return !online && changedArtifact ? { ...current, descriptor: { ...current.descriptor,
        versionCode: current.descriptor.versionCode + 1 } } : current;
    }, quarantine() {} });
  try {
    const authenticated = await ports.authenticate();
    await assert.rejects(ports[phase === 'staging' ? 'stage' : 'install'](receipt, authenticated),
      changedArtifact ? /artifact_changed/ : /handoff_invalid/);
    assert.ok(!commands.some(command => command === 'sync:' || command.includes('HAPANELD_INSTALL_BEGIN:')));
    assert.equal(f.calls.length, 5, 'fresh PA admission occurred after the final panel read');
  } finally { f.close(); }
});

test('cached explicit signed bytes cannot authorize mutation after offline PA', async () => {
  const f = await session({ rcTag: TAG, admission: () => { throw new Error('offline'); } });
  try { await assert.rejects(f.authenticate(), /handoff_invalid/); }
  finally { f.close(); }
});

for (const [tag, rcTag] of [['v0.9.8', 'v0.9.8'], ['v0.9.8-rc2', null]]) {
  test(`live handoff admits ${tag} while preserving its original selection`, async () => {
    const pair = await crypto.subtle.generateKey({ name: 'RSASSA-PKCS1-v1_5', modulusLength: 2048,
      publicExponent: new Uint8Array([1, 0, 1]), hash: 'SHA-256' }, false, ['sign', 'verify']);
    const encoder = new TextEncoder();
    const descriptor = { ...build, releaseTag: tag, versionName: tag.slice(1),
      apkName: githubApkName(tag, build.packageId), schema: 'io.github.maxlyth.hapaneld.install.v1' };
    for (const field of ['apkPath', 'commit', 'published']) delete descriptor[field];
    const bytes = encoder.encode(`${JSON.stringify(Object.fromEntries(Object.keys(descriptor).sort()
      .map(field => [field, descriptor[field]])))}\n`);
    const checksum = encoder.encode(`${build.apkSha256}  ${descriptor.apkName}\n`);
    const sign = async value => btoa(String.fromCharCode(...new Uint8Array(await crypto.subtle.sign(
      'RSASSA-PKCS1-v1_5', pair.privateKey, value))));
    const initial = { id: 'a'.repeat(32), tag, checksum: btoa(String.fromCharCode(...checksum)),
      checksum_signature: await sign(checksum), descriptor: btoa(String.fromCharCode(...bytes)),
      descriptor_signature: await sign(bytes), apk_size: apk.size, apk_sha256: build.apkSha256 };
    const payload = apkOf(43);
    const variant = await variantResponse(payload, doc => {
      doc.channel = 'release';
      doc.builds[0].versionName = tag.slice(1);
      for (const asset of doc.builds[0].variants) asset.apkPath = `ha-paneld-${tag}-${asset.abi}.gecko.bin`;
    }, initial, pair.privateKey);
    const responses = [json(variant), new Response(payload), json(variant)];
    const f = await session({ choose: false, rcTag, initial, verificationKey: pair.publicKey, admission: () => responses.shift() });
    try {
      assert.equal(f.release.descriptor.releaseTag, tag);
      await assert.rejects(f.authenticate(), /handoff_invalid/);
      const chosen = await f.chooseRenderer(adb, panel);
      assert.equal(JSON.parse(f.calls[2][1].body).release_candidate ?? null, rcTag);
      assert.equal(chosen.descriptor.apkName, `ha-paneld-${tag}-arm64-v8a.gecko.bin`);
      assert.equal((await f.authenticate()).descriptor.apkSha256, variant.apk_sha256);
    } finally { f.close(); }
  });
}

const panel = { model: 'KFTRWI', primaryAbi: 'arm64-v8a', androidSdk: 30 };
const adb = { async createSocket() {
  return { readable: new Response('trona\nFilesystem 1K-blocks Used Available Use% Mounted on\n/data 700000 100000 600000 14% /data\n').body,
    async close() {} };
} };
async function variantResponse(payload, mutate = () => {}, initial = metadata(), signingKey = release.privateKey) {
  const variants = await Promise.all(build.supportedAbis.map(async (abi, i) => {
    const apkSha256 = await sha256(i ? apkOf(2) : payload);
    return { renderer: 'gecko', abi, apkPath: `apks/${apkSha256}.apk`, apkSha256,
      apkSize: payload.length, signerCertificateSha256: build.signerCertificateSha256,
      minSdk: 26, protocolMin: 1, protocolMax: 2 };
  }));
  const { packageId, versionCode, versionName, commit } = build;
  const doc = { schema: 'panel-assistant-renderers-v1', channel: 'maintainer',
    builds: [{ defaultSha256: build.apkSha256, packageId, versionCode, versionName, commit, variants }] };
  mutate(doc);
  const raw = serialise(doc);
  return { ...initial, renderer_manifest: btoa(String.fromCharCode(...raw)),
    renderer_signature: btoa(String.fromCharCode(...await sign(raw, signingKey))),
    renderer_abi: panel.primaryAbi, default_sha256: build.apkSha256,
    apk_size: payload.length, apk_sha256: variants[0].apkSha256 };
}
test('USB preview selects the signed matching ABI and every admission retains that panel and digest', async () => {
  const payload = new Uint8Array(64 * 1024 * 1024 + 1);
  const variant = await variantResponse(payload);
  const responses = [json(variant), new Response(payload), json(variant), json(metadata())];
  const f = await session({ choose: false, admission: () => responses.shift() });
  try {
    const selected = await f.chooseRenderer(adb, panel);
    assert.equal(selected.descriptor.renderer, 'gecko');
    assert.deepEqual(selected.descriptor.supportedAbis, [panel.primaryAbi]);
    assert.equal((await f.authenticate()).descriptor.apkSha256, variant.apk_sha256);
    assert.deepEqual(JSON.parse(f.calls[2][1].body), { panel: { model: panel.model, device: 'trona',
      abis: [panel.primaryAbi], sdk: 30, available_bytes: 600000 * 1024,
      discovery_id: null, legacy_discovery_id: null } });
    assert.equal(f.calls[2][1].body, f.calls[4][1].body);
    await assert.rejects(f.authenticate(), /handoff_invalid/);
  } finally { f.close(); }
});
test('a different renderer build under the same default cannot be admitted', async () => {
  const payload = apkOf(43);
  const variant = await variantResponse(payload);
  const responses = [json(variant), new Response(payload), json({ ...variant, apk_sha256: 'b'.repeat(64) })];
  const f = await session({ choose: false, admission: () => responses.shift() });
  try {
    await f.chooseRenderer(adb, panel);
    await assert.rejects(f.authenticate(), /handoff_invalid/);
  } finally { f.close(); }
});
for (const [name, mutate] of [
  ['wrong channel', doc => { doc.channel = 'beta'; }],
  ['wrong revision', doc => { doc.builds[0].commit = 'a'.repeat(40); }],
  ['wrong default', doc => { doc.builds[0].defaultSha256 = 'a'.repeat(64); }],
  ['duplicate ABI', doc => { doc.builds[0].variants[1].abi = panel.primaryAbi; }],
  ['oversized', doc => { doc.builds[0].variants[0].apkSize = 256 * 1024 * 1024 + 1; }],
]) test(`USB refuses even a signed renderer manifest with ${name}`, async () => {
  const payload = apkOf(43);
  const responses = [json(await variantResponse(payload, mutate)), new Response(payload)];
  const f = await session({ choose: false, admission: () => responses.shift() });
  try { await assert.rejects(f.chooseRenderer(adb, panel), /authenticated/); }
  finally { f.close(); }
});
