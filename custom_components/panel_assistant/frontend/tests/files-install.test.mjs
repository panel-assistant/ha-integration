import test from 'node:test';
import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {createHash} from 'node:crypto';
import {chmodSync, copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createInstallController} from '../src/install-controller.mjs';
import {createUsbTransactionPorts} from '../src/usb-transaction-ports.mjs';
import {PACKAGE_ID} from '../src/app-identity.mjs';
import {OLD_CLASSES, permissionPanel} from './fixtures/permission-panel.mjs';

// The whole USB install on a panel whose firmware lets no ADB shell install
// anything, as a TPA10 on 3.6.023 answers. The installer's own programs run in
// a real shell whose files are this panel's storage; only the app's health and
// its permission readback, which other tests cover, are scripted.
const FILES_APP = 'com.android.documentsui';
const REFUSAL = new URL('./fixtures/shell-not-allowed.txt', import.meta.url).pathname;
const STAND_IN = String.raw`exec 2>&1
getprop() { case "$1" in ro.product.model) echo TPA10;; ro.serialno) echo serial;; ro.product.cpu.abi) echo armeabi-v7a;;
  ro.build.version.sdk) echo 30;; ro.secure) echo 1;; ro.debuggable) echo 0;; esac; }
id() { echo 2000; }
stat() { if [ "$2" = %u ]; then echo 2000; else command stat "$@"; fi; }
pm() { echo "pm $*" >> "$ROOT/calls"; case "$1" in
  path) if [ "$2" = android ]; then echo package:/system/framework/framework-res.apk
    elif [ "$2" = ${PACKAGE_ID} ] && [ -f "$ROOT/data/app/x/base.apk" ]; then echo "package:$ROOT/data/app/x/base.apk"; else return 1; fi ;;
  install) cat "$REFUSAL"; return 255 ;; esac; }
cmd() { echo com.vendor.launcher/.Home; }
appops() { if [ "$1" = get ]; then if [ -f "$ROOT/op.$2" ]; then echo "$3: $(cat "$ROOT/op.$2")"; else echo 'No operations.'; fi
  else echo "$4" > "$ROOT/op.$2"; fi; }
rm() { case "$*" in *ha-paneld-install*.apk) [ ! -e "$ROOT/no-removal" ] || return 1 ;; esac; command rm "$@"; }
input() { echo "input $*" >> "$ROOT/calls"; }
am() { echo "am $*" >> "$ROOT/calls"; case "$*" in broadcast*) echo 'Broadcast completed: result=1' ;;
  *documentsui*) if [ -f "$ROOT/no-files-app" ]; then echo 'Error type 3'; echo 'Error: Activity class {${FILES_APP}/.files.FilesActivity} does not exist.'
    else echo 'Starting: Intent { cmp=${FILES_APP}/.files.FilesActivity }'; fi ;; esac; }
`;

function world(t, apk = 'the signed release') {
  const root = mkdtempSync(join(tmpdir(), 'files-install-'));
  t.after(() => rmSync(root, {recursive: true, force: true}));
  for (const path of ['data/local/tmp', 'data/user/0', 'data/data', 'data/user_de/0', 'data/app/x', 'sdcard/Download']) {
    mkdirSync(join(root, path), {recursive: true});
  }
  const bytes = Buffer.from(apk);
  const descriptor = {apkSize: bytes.length, apkSha256: createHash('sha256').update(bytes).digest('hex'),
    packageId: PACKAGE_ID, versionName: '1.2.3', versionCode: 1, minSdk: 26, supportedAbis: ['arm64-v8a', 'armeabi-v7a'],
    launchComponent: OLD_CLASSES};
  let stored = null;
  const w = {root, uploads: 0, grants: permissionPanel({sdk: 30}),
    release: {kind: 'authenticated-apk-bytes', apk: new Blob([bytes]), descriptor},
    store: {load: async () => stored,
      create: async (target, artifact) => (stored = {id: 'c'.repeat(32), revision: 0, phase: 'prepared', target, artifact}),
      advance: async (key, revision, phase) => {
        assert.equal(revision, stored.revision);
        return (stored = {...stored, revision: revision + 1, phase});
      }},
    calls: () => readFileSync(join(root, 'calls'), 'utf8').split('\n').filter(Boolean),
    // The Files app's install permission, as the panel holds it.
    filesOp: () => (existsSync(join(root, `op.${FILES_APP}`)) ? readFileSync(join(root, `op.${FILES_APP}`), 'utf8').trim() : null),
    leftovers: () => [...readdirSync(join(root, 'sdcard/Download')), ...readdirSync(join(root, 'data/local/tmp'))],
    // What the owner's taps do: the Files app installs the copy it was given.
    tap: () => {
      assert.equal(w.filesOp(), 'allow', 'the Files app may install');
      copyFileSync(join(root, 'sdcard/Download/panel-assistant-setup.apk'), join(root, 'data/app/x/base.apk'));
    }};
  return w;
}

const stream = body => ({readable: new ReadableStream({start(controller) {
  controller.enqueue(new TextEncoder().encode(body)); controller.close();
}}), close: async () => {}, writable: new WritableStream()});

function session(w, pause) {
  const target = {model: 'TPA10', serial: 'serial', primaryAbi: 'armeabi-v7a', androidSdk: 30,
    rootMode: 'rootless', usbVendorId: 1, usbProductId: 2, usbSerial: 'usb'};
  const sync = () => {
    let reply, path;
    const parts = [];
    return {close: async () => {}, readable: new ReadableStream({start(controller) {reply = controller;}}),
      writable: new WritableStream({write(chunk) {
        const id = new TextDecoder().decode(chunk.subarray(0, 4));
        if (id === 'SEND') path = new TextDecoder().decode(chunk.subarray(8)).split(',')[0];
        else if (id === 'DATA') parts.push(chunk.slice(8));
        else {
          w.uploads++;
          writeFileSync(join(w.root, path), Buffer.concat(parts));
          reply.enqueue(new Uint8Array([79, 75, 65, 89, 0, 0, 0, 0]));
        }
      }})};
  };
  const adb = {async createSocket(service) {
    if (service === 'sync:') return sync();
    if (service.startsWith('tcp:')) {
      const health = 'ha-paneld 1.2.3 panel=hall_panel build=1 cfg=0123abcd\n';
      return stream(`HTTP/1.1 200 OK\r\nContent-Length: ${health.length}\r\n\r\n${health}`);
    }
    const ready = service.match(/HAPANELD_READY_BEGIN:([a-f0-9]{32})/);
    if (ready) return stream(`HAPANELD_READY_BEGIN:${ready[1]}\n8888\nHAPANELD_READY_END:${ready[1]}:0\n`);
    if (/HAPANELD_(PERMISSIONS|VENDOR)/.test(service)) return w.grants.adb.createSocket(service);
    const program = service.slice('shell:'.length).replaceAll('command -v su', 'false')
      .replaceAll(/\/(data|sdcard)\b/g, `${w.root}/$1`);
    const {stdout} = spawnSync('/bin/sh', ['-c', STAND_IN + program],
      {encoding: 'utf8', env: {PATH: process.env.PATH, ROOT: w.root, REFUSAL}});
    return stream(stdout.replaceAll(w.root, ''));
  }};
  const shown = [];
  const ports = createUsbTransactionPorts({adb, usbDevice: {vendorId: 1, productId: 2, serialNumber: 'usb'},
    authenticate: async () => w.release, quarantine() {}, onInstallOnPanel: () => shown.push('tap'), pause});
  const locks = {request: async (name, options, callback) => callback({})};
  const controller = createInstallController({store: w.store, ports, locks});
  return {shown, install: async () => {
    await controller.preview(target);
    return controller.install(true);
  }};
}

test('a panel that refuses ADB installs is installed by the owner\'s tap in its Files app', async t => {
  const w = world(t);
  let waited = 0;
  const {shown, install} = session(w, async () => { if (++waited === 2) w.tap(); });
  const {receipt, permissions} = await install();

  assert.equal(receipt.phase, 'healthy');
  assert.equal(permissions.permissionsVerified, true);
  assert.deepEqual(shown, ['tap'], 'the owner is asked once');
  assert.equal(waited, 2, 'the wait ends when the app is there');
  const calls = w.calls();
  assert.equal(calls.filter(call => call.startsWith('pm install')).length, 1, 'the ordinary install is tried first');
  assert.ok(calls.indexOf('input keyevent KEYCODE_WAKEUP') < calls.indexOf(`am start -n ${FILES_APP}/.files.FilesActivity`));
  assert.ok(w.grants.shellCalls.includes(`appops set ${PACKAGE_ID} REQUEST_INSTALL_PACKAGES allow`),
    'the app may install its own updates');
  assert.deepEqual(w.leftovers(), [], 'nothing of the install stays on the panel');
  assert.equal(w.filesOp(), 'default', 'the Files app loses the permission it was given');
});

test('a Files app its owner already allowed keeps that permission', async t => {
  const w = world(t);
  writeFileSync(join(w.root, `op.${FILES_APP}`), 'allow\n');
  await session(w, async () => w.tap()).install();
  assert.equal(w.filesOp(), 'allow');
  assert.deepEqual(w.leftovers(), []);
});

test('another build of the app is not taken for the one the owner was asked to install', async t => {
  const w = world(t);
  const {install} = session(w, async () => writeFileSync(join(w.root, 'data/app/x/base.apk'), 'an older download'));
  await assert.rejects(install(), {code: 'panel_tap_missing'});
  assert.ok(!w.calls().some(call => call.includes(OLD_CLASSES)), 'it is never started');
  assert.deepEqual(w.leftovers(), []);
  assert.equal(w.filesOp(), 'default');
});

test('a panel whose Files app does not open says so, with what the panel answered', async t => {
  const w = world(t);
  writeFileSync(join(w.root, 'no-files-app'), '');
  const {shown, install} = session(w, () => assert.fail('nothing to wait for'));
  await assert.rejects(install(), error => {
    assert.equal(error.code, 'adb_install_blocked');
    assert.match(error.detail, /Activity class .* does not exist/);
    return true;
  });
  assert.deepEqual(shown, []);
  assert.deepEqual(w.leftovers(), []);
  assert.equal(w.filesOp(), 'default');
});

test('a copy that cannot be removed is reported, not passed over', async t => {
  const w = world(t);
  writeFileSync(join(w.root, 'no-files-app'), '');
  writeFileSync(join(w.root, 'no-removal'), '');
  await assert.rejects(session(w, () => {}).install(), {code: 'cleanup_refused'});
});

test('a tap in the last pause still counts', async t => {
  const w = world(t);
  let pauses = 0;
  const {install} = session(w, async () => { if (++pauses === 300) w.tap(); });
  assert.equal((await install()).receipt.phase, 'healthy');
  assert.equal(pauses, 300);
});

test('an app installed after the window was closed is picked up by the next attempt', async t => {
  const w = world(t);
  await assert.rejects(session(w, async () => { throw new Error('session_closed'); }).install(), /session_closed/);
  w.tap();
  const {shown, install} = session(w, () => assert.fail('already installed'));
  assert.equal((await install()).receipt.phase, 'healthy');
  assert.deepEqual(shown, []);
  assert.equal(w.uploads, 1, 'the app is not copied again');
  assert.deepEqual(w.leftovers(), []);
  assert.equal(w.filesOp(), 'default');
});

for (const [phase, next] of [['staging', 'staged'], ['staged', 'installing']]) {
  for (const damage of ['damaged', 'missing']) {
    test(`a ${damage} copy left at ${phase} is replaced by the next attempt`, async t => {
      const w = world(t);
      const {advance} = w.store;
      // The session ends before the job can record its next step.
      w.store.advance = async (key, revision, to) => {
        if (to === next) throw new Error('session_closed');
        return advance(key, revision, to);
      };
      await assert.rejects(session(w, () => {}).install(), /session_closed/);
      w.store.advance = advance;
      const tmp = join(w.root, 'data/local/tmp');
      const copy = join(tmp, `ha-paneld-install-${'c'.repeat(32)}.apk`);
      const other = `ha-paneld-install-${'e'.repeat(32)}.apk`;
      writeFileSync(join(tmp, other), 'another job');
      if (damage === 'missing') rmSync(copy);
      else { writeFileSync(copy, Buffer.alloc(w.release.descriptor.apkSize)); chmodSync(copy, 0o644); }

      const {receipt} = await session(w, async () => w.tap()).install();
      assert.equal(receipt.phase, 'healthy');
      assert.equal(w.uploads, 2, 'the app is copied once more');
      assert.deepEqual(w.leftovers(), [other], 'only this job\'s own copy is removed');
    });
  }
}
