import test from 'node:test';
import assert from 'node:assert/strict';
import { decodeLines, readSections } from '../src/shell-session.mjs';
import { inspectSessionTarget } from '../src/session-target.mjs';
import { createUsbTransactionPorts } from '../src/usb-transaction-ports.mjs';
import { RESIDUE_PROBES, parsePreflight } from '../src/preflight.mjs';
import { LAUNCH_COMPONENTS, LEGACY_PACKAGE_ID, PACKAGE_ID } from '../src/app-identity.mjs';

const fail = () => { throw new Error('bad'); };
const nonce = 'a'.repeat(32);
const other = 'b'.repeat(32);

test('one decoder keeps each acceptance mode exactly', () => {
  const R = 'reject';
  const cases = [
    ['CRLF', 'a\r\nb\n', ['a', 'b'], ['a', 'b'], ['a', 'b']],
    ['missing trailing newline', 'a\nb', R, R, R],
    ['control char', 'a\x01\n', R, R, ['a\x01']],
    ['lone CR', 'a\rb\n', R, R, R],
    ['U+2028', 'a\u2028b\n', R, R, ['a', 'b']],
    ['lone surrogate', 'a\uD800\n', R, R, R],
    ['non-ASCII letter', 'é\n', ['é'], R, ['é']],
    ['tab', 'a\tb\n', R, ['a\tb'], ['a\tb']],
    ['oversize', `${'a'.repeat(64)}\n`, R, R, R],
    ['empty', '', R, R, R],
    ['bytes', new TextEncoder().encode('a\n'), ['a'], ['a'], ['a']],
    ['invalid UTF-8', new Uint8Array([0xff, 0x0a]), R, R, R],
    ['not text', 7, R, R, R],
  ];
  for (const [name, body, ...expected] of cases) {
    ['unicode', 'ascii', 'splitlines'].forEach((mode, i) => {
      if (expected[i] === R) assert.throws(() => decodeLines(body, 64, fail, mode), /bad/, `${name} ${mode}`);
      else assert.deepEqual(decodeLines(body, 64, fail, mode), expected[i], `${name} ${mode}`);
    });
  }
});

test('section walker refuses wrong nonces, stray frames and missing ends', () => {
  const frame = (n, inner) => [`HAPANELD_X_BEGIN:${n}`, `HAPANELD_X_A_BEGIN:${n}`, ...inner,
    `HAPANELD_X_A_END:${n}:3`, `HAPANELD_X_END:${n}`];
  assert.deepEqual(readSections(frame(nonce, ['v', '']), nonce, 'X', ['A'], fail),
    { A: { values: ['v', ''], status: 3 } });
  assert.throws(() => readSections(frame(other, ['v']), nonce, 'X', ['A'], fail), /bad/);
  assert.throws(() => readSections(frame(nonce, ['HAPANELD_Y']), nonce, 'X', ['A'], fail), /bad/);
  assert.throws(() => readSections(frame(nonce, ['v']), nonce, 'X', ['A', 'B'], fail), /bad/);
  const noEnd = frame(nonce, ['v']).filter(line => !line.includes('_A_END'));
  assert.throws(() => readSections(noEnd, nonce, 'X', ['A'], fail), /bad/);
});

const IDENTITY = { MODEL: 'Test panel', SERIAL: 'serial', ABI: 'arm64-v8a', SDK: '33' };
const LADDER = [
  [{ UID: '2000', SECURE: '1', DEBUGGABLE: '0', SU: 'absent' }, 'rootless'],
  [{ UID: '0', SECURE: '1', DEBUGGABLE: '0', SU: 'absent' }, 'root_adbd'],
  [{ UID: '2000', SECURE: '0', DEBUGGABLE: '1', SU: 'present' }, 'root_su'],
  // An unrooted userdebug build (LineageOS, rooted debugging off): ha-integration #48.
  [{ UID: '2000', SECURE: '1', DEBUGGABLE: '1', SU: 'absent' }, 'rootless'],
  [{ UID: '2000', SECURE: '0', DEBUGGABLE: '0', SU: 'absent' }, 'root_state_ambiguous'],
  [{ UID: '2000', SECURE: '0', DEBUGGABLE: '1', SU: 'absent' }, 'root_state_ambiguous'],
  [{ UID: '1000', SECURE: '1', DEBUGGABLE: '0', SU: 'absent' }, 'root_state_ambiguous'],
  [{ UID: '1000', SECURE: '1', DEBUGGABLE: '1', SU: 'absent' }, 'root_state_ambiguous'],
  [{ UID: '2000', SECURE: '1', DEBUGGABLE: '0', SU: 'abnormal' }, 'target_response_invalid'],
];
function postureBody(n, fields) {
  return [`HAPANELD_POSTURE_BEGIN:${n}`, ...Object.entries(fields).flatMap(([key, value]) =>
    [`HAPANELD_POSTURE_${key}_BEGIN:${n}`, value, `HAPANELD_POSTURE_${key}_END:${n}:0`]),
  `HAPANELD_POSTURE_END:${n}`, ''].join('\n');
}
function fakeAdb(fields) {
  return { async createSocket(command) {
    const n = command.match(/BEGIN:([a-f0-9]{32})/)[1];
    const body = postureBody(n, fields);
    return { readable: new ReadableStream({ start(c) { c.enqueue(new TextEncoder().encode(body)); c.close(); } }),
      close: async () => {} };
  } };
}
const usbDevice = { vendorId: 1, productId: 2, serialNumber: 'usb' };

test('session target reads identity and the root ladder from posture', async () => {
  const descriptor = { supportedAbis: ['arm64-v8a', 'armeabi-v7a'], minSdk: 24 };
  for (const [root, expected] of LADDER) {
    const run = inspectSessionTarget(fakeAdb({ ...IDENTITY, ...root }), descriptor, usbDevice);
    if (['rootless', 'root_adbd', 'root_su'].includes(expected)) {
      const target = await run;
      assert.equal(target.rootMode, expected);
      assert.deepEqual([target.model, target.serial, target.primaryAbi, target.androidSdk],
        ['Test panel', 'serial', 'arm64-v8a', 33]);
    }
    else await assert.rejects(run, error => error.code === expected);
  }
  await assert.rejects(inspectSessionTarget(fakeAdb({ ...IDENTITY, SDK: '0', ...LADDER[0][0] }),
    descriptor, usbDevice), error => error.code === 'target_response_invalid');
});

test('posture refuses a changed target through the transaction ports', async () => {
  const target = { model: 'Test panel', serial: 'serial', primaryAbi: 'arm64-v8a', androidSdk: 33,
    rootMode: 'rootless', usbVendorId: 1, usbProductId: 2, usbSerial: 'usb' };
  const artifact = { apkSize: 1, apkSha256: 'a'.repeat(64), packageId: PACKAGE_ID,
    launchComponent: LAUNCH_COMPONENTS[PACKAGE_ID][1] };
  const release = { kind: 'authenticated-apk-bytes', descriptor: artifact };
  for (const [change, root] of [[{ SERIAL: 'other' }, LADDER[0][0]], [{}, LADDER[1][0]]]) {
    const ports = createUsbTransactionPorts({ adb: fakeAdb({ ...IDENTITY, ...change, ...root }), usbDevice,
      authenticate: async () => release, quarantine: () => {} });
    await ports.authenticate();
    await assert.rejects(ports.commissionPermissions({ phase: 'healthy', target, artifact }, release),
      error => error.code === 'target_changed');
  }
});

function section(name, values, status = 0) {
  return [`HAPANELD_PREFLIGHT_${name}_BEGIN:${nonce}`, ...values,
    `HAPANELD_PREFLIGHT_${name}_END:${nonce}:${status}`];
}
function preflightBody(root, unreadable = false) {
  const lines = [`HAPANELD_PREFLIGHT_BEGIN:${nonce}`,
    ...Object.entries({ ...IDENTITY, ...root }).flatMap(([name, value]) => section(name, [value])),
    ...section('LIVE', ['package:/system/framework/framework-res.apk'])];
  // The old app's sections first, then this app's.
  [LEGACY_PACKAGE_ID, PACKAGE_ID].forEach((_, i) => lines.push(...section(`PACKAGE${i}`, [], 1),
    ...section(`RETAINED${i}`, [])));
  for (let i = 0; i < 3; i++) lines.push(...section(`BASE${i}`, [unreadable && i === 1 ? 'unreadable' : 'readable']));
  RESIDUE_PROBES.forEach((_, i) => lines.push(...section(`RESIDUE${i}`, ['absent'])));
  lines.push(`HAPANELD_PREFLIGHT_END:${nonce}`, '');
  return lines.join('\n');
}

test('preflight root ladder and admission', () => {
  const descriptor = { minSdk: 24, supportedAbis: ['arm64-v8a', 'armeabi-v7a'], packageId: PACKAGE_ID };
  for (const [root, expected] of LADDER) {
    if (['rootless', 'root_adbd', 'root_su'].includes(expected)) {
      const result = parsePreflight(preflightBody(root), nonce, descriptor);
      assert.equal(result.rootMode, expected);
      assert.equal(result.installationAdmission,
        expected === 'root_su' ? 'delegated_root_proof_required' : 'clean_preflight');
    } else assert.throws(() => parsePreflight(preflightBody(root), nonce, descriptor), error => error.code === expected);
  }
  assert.throws(() => parsePreflight(preflightBody(LADDER[1][0], true), nonce, descriptor),
    error => error.code === 'root_state_ambiguous');
  assert.equal(parsePreflight(preflightBody(LADDER[0][0], true), nonce, descriptor).rootMode, 'rootless');
});

// A root_su panel whose `su 0` waits on stdin, as Magisk's does, and whose
// next forms answer the delegated proof.
function hangingSuZeroAdb(hangs = ['su 0']) {
  const forms = [];
  const adb = { async createSocket(command) {
    const n = command.match(/BEGIN:([a-f0-9]{32})/)[1];
    let body;
    if (command.includes('HAPANELD_POSTURE_BEGIN:')) {
      body = postureBody(n, { ...IDENTITY, ...LADDER[2][0] });
    } else if (command.includes('HAPANELD_PREFLIGHT_BEGIN:')) {
      body = preflightBody(LADDER[2][0]).replaceAll(nonce, n);
    } else {
      const form = command.split('; ')[1].split(" '")[0];
      forms.push(form);
      if (hangs.includes(form)) return { readable: new ReadableStream(), close: async () => {} };
      const values = { UID: '0', BASE0: 'readable', BASE1: 'readable', BASE2: 'readable',
        ...Object.fromEntries(RESIDUE_PROBES.map((_, i) => [`RESIDUE${i}`, 'absent'])) };
      body = [`HAPANELD_DELEGATE_BEGIN:${n}`, `HAPANELD_SU_BEGIN:${n}`,
        ...Object.entries(values).flatMap(([key, value]) =>
          [`HAPANELD_SU_${key}_BEGIN:${n}`, value, `HAPANELD_SU_${key}_END:${n}:0`]),
        `HAPANELD_SU_END:${n}`, `HAPANELD_DELEGATE_END:${n}:0`, ''].join('\n');
    }
    return { readable: new ReadableStream({ start(c) { c.enqueue(new TextEncoder().encode(body)); c.close(); } }),
      close: async () => {} };
  } };
  return { adb, forms };
}

function suReceipt() {
  const target = { model: 'Test panel', serial: 'serial', primaryAbi: 'arm64-v8a', androidSdk: 33,
    rootMode: 'root_su', usbVendorId: 1, usbProductId: 2, usbSerial: 'usb' };
  const artifact = { apkSize: 1, apkSha256: 'a'.repeat(64), packageId: PACKAGE_ID,
    launchComponent: LAUNCH_COMPONENTS[PACKAGE_ID][1], minSdk: 24,
    supportedAbis: ['arm64-v8a', 'armeabi-v7a'] };
  return { receipt: { phase: 'prepared', target, artifact },
    release: { kind: 'authenticated-apk-bytes', descriptor: artifact } };
}

test('USB install proves root through the next su form when su 0 hangs', async () => {
  const { adb, forms } = hangingSuZeroAdb();
  const { receipt, release } = suReceipt();
  const ports = createUsbTransactionPorts({ adb, usbDevice, authenticate: async () => release,
    quarantine: () => {} });
  await ports.authenticate();
  const result = await ports.inspect(receipt, release);
  assert.equal(result.clean, true);
  assert.deepEqual(forms, ['su 0', 'su 0 sh -c']);
});

test('USB install reports a silent panel when no su form answers', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const { adb, forms } = hangingSuZeroAdb(['su 0', 'su 0 sh -c', 'su root', 'su root sh -c', 'su -c']);
  const { receipt, release } = suReceipt();
  const ports = createUsbTransactionPorts({ adb, usbDevice, authenticate: async () => release,
    quarantine: () => {} });
  await ports.authenticate();
  let settled = false;
  const run = ports.inspect(receipt, release).finally(() => { settled = true; });
  run.catch(() => {});
  while (!settled) {
    await new Promise(resolve => setImmediate(resolve));
    t.mock.timers.tick(3000);
  }
  await assert.rejects(run, error => error.code === 'shell_timeout');
  assert.equal(forms.length, 5);
});
