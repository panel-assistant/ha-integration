import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';

// The real installer bootstrap, with USB and the transaction stubbed: what a USB
// install leaves for Panel Assistant's own ADB access, through the page that runs it.
function journey({ key, runsTheApp = false, networkAdb = 'turned_on', adopted = false, savedPhase = null, webView = 'deferred', failure = null }) {
  const main = new URL('../src/install-main.mjs', import.meta.url).href;
  const actualHandover = new URL('../src/release-handoff.mjs?actual', import.meta.url).href;
  const script = `
    import assert from 'node:assert/strict';
    import { registerHooks } from 'node:module';
    const order = [];
    globalThis.order = order;
    const elements = new Map(), handlers = new Map();
    const node = id => {
      if (!elements.has(id)) elements.set(id, { hidden: false, dataset: {}, style: {}, textContent: '', attributes: new Map(), children: [],
        listeners: new Map(), addEventListener(type, fn) { this.listeners.set(type, fn); },
        querySelector() { return node(id + ':child'); }, setAttribute(name, value) { this.attributes.set(name, value); }, replaceChildren(...children) { this.children = children; } });
      if (id === 'activity' && !elements.get(id).shown) {
        const shown = elements.get(id).shown = [];
        Object.defineProperty(elements.get(id), 'textContent', { get() { return shown.at(-1) ?? ''; }, set(value) { shown.push(value); } });
      }
      return elements.get(id);
    };
    globalThis.document = { documentElement: {}, getElementById: node, querySelectorAll: () => [],
      createElement: () => ({ attributes: new Map(), setAttribute(name, value) { this.attributes.set(name, value); }, append() {}, replaceChildren() {} }),
      createTextNode: text => ({ text }) };
    globalThis.location = { search: '?lang=en' };
    globalThis.window = { isSecureContext: true, opener: { closed: false }, location: { hash: '#handoff', reload() {}, assign() { order.push('navigate'); } },
      addEventListener(name, fn) { handlers.set(name, fn); } };
    Object.defineProperty(globalThis, 'navigator', { value: { locks: {}, usb: {} }, configurable: true });
    globalThis.indexedDB = {};
    const adopted = ${adopted}, savedPhase = ${JSON.stringify(savedPhase)};
    const target = {model: 'Test', serial: 'serial', primaryAbi: 'arm64-v8a', androidSdk: 33,
      rootMode: 'rootless', usbVendorId: 1, usbProductId: 2, usbSerial: 'usb'};
    const artifact = {versionName: '1.2.3', versionCode: 42};
    let stored = savedPhase ? {id: 'b'.repeat(32), revision: 0, phase: savedPhase, target, artifact} : null;
    globalThis.testStore = {close() {}, load: async () => stored,
      adopt: async () => (stored = {id: 'b'.repeat(32), revision: 0, phase: 'installed', target, artifact}),
      create: async () => { throw Error('must adopt without a new install'); },
      advance: async (key, revision, phase) => (stored = {...stored, revision: revision + 1, phase})};
    globalThis.testPorts = {appPort: () => 8888, authenticate: async () => ({kind: 'authenticated-apk-bytes', descriptor: artifact}),
      inspect: async receipt => { assert.ok(['installed', 'launching', 'healthy'].includes(receipt.phase)); return {target, installed: true, healthy: true}; },
      launch: async () => { order.push('launch'); }, removeSetAside: async () => 'absent',
      commissionPermissions: async () => { order.push('commission'); return {permissionsVerified: true}; },
      completeSetup: async () => { order.push('completeSetup'); return {}; }};
    navigator.locks.request = async (name, options, callback) => callback({});
    const stubs = {
      '@yume-chan/adb': 'export class Adb { constructor() { this.disconnected = new Promise(resolve => { globalThis.unplug = resolve; }); } close() {} getProp(name) { return Promise.resolve(name === "service.adb.tcp.port" ? "0" : ""); } createSocketAndWait(service) { globalThis.order.push(service); return Promise.resolve("restarting in TCP mode port: 5555"); } }; export class AdbTcpIpService { constructor(adb) { this.adb = adb; } async setPort(port) { return this.adb.createSocketAndWait("tcpip:" + port); } }; export const AdbCommand = {Auth: 1}; export const AdbDaemonTransport = { authenticate: async options => { globalThis.authOptions = options; globalThis.order.push("authenticate"); return {}; } };',
      '@yume-chan/adb-credential-web': 'export default class Store {}',
      '@yume-chan/adb-daemon-webusb': 'export class AdbDaemonWebUsbDevice { static DeviceBusyError = class extends Error {}; } export class AdbDaemonWebUsbDeviceManager { requestDevice() { return Promise.resolve({ raw: { close() {} }, serial: "panel", connect: async () => ({}) }); } }',
      'usb-bounds.mjs': 'export const boundedUsb = value => value;',
      'session-target.mjs': 'export const inspectSessionTarget = async () => ({ serial: "RAW_SERIAL" });',
      'job-store.mjs': 'export const openJobStore = async () => ({ close() {} });',
      'usb-transaction-ports.mjs': 'export function createUsbTransactionPorts(options) { return { appPort: () => 8888 }; }',
      'install-controller.mjs': 'export function createInstallController() { return { preview: async () => { if (${runsTheApp}) throw Object.assign(new Error("target_installed"), { code: "target_installed" }); return { receipt: null }; }, install: async () => { globalThis.order.push("install"); const failure = ${JSON.stringify(failure)}; if (failure) { if (failure.unplugged) { globalThis.unplug(); await new Promise(resolve => setImmediate(resolve)); } throw Object.assign(new Error(failure.code), { code: failure.code }); } return { receipt: {id: "b".repeat(32)}, permissions: {} }; }, completeSetup: async () => { globalThis.order.push("completeSetup"); return {}; } }; }',
      'webview.mjs': 'export const provisionUsbWebView = async () => { globalThis.order.push("webview"); globalThis.during = document.getElementById("activity").textContent; return ${JSON.stringify(webView)}; };',
      'panel-address.mjs': 'export const readSetupAddress = async () => ({ status: "ready", address: "192.168.1.20", url: "http://192.168.1.20:8080/setup" });',
            'panel-assistant-adb.mjs': 'export const panelAssistantKeyAuthenticator = key => "authenticator for " + key; export const ensureNetworkAdb = async (adb, { beforeRestart }) => { globalThis.order.push("networkAdb"); beforeRestart(); globalThis.unplug(); await new Promise(resolve => setImmediate(resolve)); return ${JSON.stringify(networkAdb)}; };',
      'release-handoff.mjs': 'import { handOverThenOpen as actualOpen } from ' + JSON.stringify(${JSON.stringify(actualHandover)}) + '; export const handoffOptions = () => ({}); export const receiveReleaseHandoff = () => ({ cancel() {}, completion: Promise.resolve({ release: { descriptor: { versionName: "1.2.3", versionCode: 42 } }, authenticate: async () => ({kind: "authenticated-apk-bytes", descriptor: {versionName: "1.2.3", versionCode: 42}}) }) }); export const requestPanelAssistantKey = async () => ${JSON.stringify(key)}; export const requestWebViewAdmission = async () => ({ admitted: true, reason: null }); export const requestWebViewMirror = async () => ({ mirrored: false, revision: 0, panel_id: null }); export const requestSavedWifi = async () => ({ supported: false, saved: null }); export const saveSavedWifi = async () => false; export const clearSavedWifi = async () => false; export const requestSetupHandover = async () => { globalThis.order.push("handover"); return "handed_over"; }; export const handOverThenOpen = actualOpen;',
    };
    if (adopted || savedPhase) {
      delete stubs['install-controller.mjs'];
      delete stubs['panel-assistant-adb.mjs'];
      stubs['job-store.mjs'] = 'export const openJobStore = async () => globalThis.testStore; export const deviceKeyForIdentity = async () => "a".repeat(64);';
      stubs['usb-transaction-ports.mjs'] = 'export const createUsbTransactionPorts = () => globalThis.testPorts;';
    }
    registerHooks({
      resolve(specifier, context, next) { if (Object.hasOwn(stubs, specifier)) return { url: 'stub:' + specifier, shortCircuit: true }; return next(specifier, context); },
      load(url, context, next) {
        if (url.startsWith('stub:')) return { format: 'module', source: stubs[url.slice(5)], shortCircuit: true };
        const name = url.split('/').at(-1);
        if (Object.hasOwn(stubs, name)) return { format: 'module', source: stubs[name], shortCircuit: true };
        return next(url, context);
      },
    });
    const tick = () => new Promise(resolve => setImmediate(resolve));
    await import(${JSON.stringify(main)});
    await tick();
    await node('connect').listeners.get('click')();
    if (!${runsTheApp} && !savedPhase) await node('install').listeners.get('click')();
    await tick();
    process.stdout.write(JSON.stringify({ order, authenticators: globalThis.authOptions.authenticators ?? null,
      done: node('step-done').hidden === false, error: node('step-error').hidden === false,
      during: globalThis.during ?? null, after: node('activity').shown.at(-2) ?? null,
      support: node('support-log').textContent, heading: node('step-done:child').textContent,
      text: node('done-text').textContent + node('error-text').textContent }),
      // The installer's pending navigation timer (1.2 s) would otherwise hold the process open.
      () => process.exit(0));
  `;
  return JSON.parse(execFileSync(process.execPath, ['--input-type=module', '-e', script], { encoding: 'utf8' }));
}

test('a USB install offers Panel Assistant’s key at the panel’s prompt and turns network ADB on last', () => {
  const result = journey({ key: 'PA_KEY' });
  assert.deepEqual(result.authenticators, ['authenticator for PA_KEY']);
  // Network ADB comes after everything else the session does, because adbd
  // restarts to turn it on and the USB session ends with it.
  assert.deepEqual(result.order.filter(step => step !== 'navigate'),
    ['authenticate', 'install', 'webview', 'handover', 'completeSetup', 'networkAdb']);
  // That ending is the install finishing, not the cable being pulled: nothing
  // says the session stopped.
  assert.equal(result.done, true);
  assert.equal(result.error, false);
  assert.doesNotMatch(result.support, /Stopped/);
  assert.match(result.support, /turned_on/);
});

test('an older Home Assistant that sends no key leaves the browser’s own key in use', () => {
  const result = journey({ key: null });
  assert.equal(result.authenticators, null);
  assert.equal(result.done, true);
  assert.equal(result.order.at(-1), 'networkAdb');
});

test('a panel that already runs the app gets nothing installed, only Panel Assistant’s route back', () => {
  const result = journey({ key: 'PA_KEY', runsTheApp: true });
  // The owner's Allow trusts Panel Assistant's key; then network ADB, and nothing else.
  assert.deepEqual(result.authenticators, ['authenticator for PA_KEY']);
  assert.deepEqual(result.order, ['authenticate', 'networkAdb']);
  assert.equal(result.done, true);
  assert.equal(result.error, false);
  assert.match(result.heading, /reach this panel again/);
  assert.match(result.text, /nothing was installed/);
  assert.doesNotMatch(result.support, /Stopped/);
});

test('when network ADB cannot be turned on, the owner is told to keep it plugged in and try again', () => {
  const result = journey({ key: 'PA_KEY', runsTheApp: true, networkAdb: 'failed' });
  assert.deepEqual(result.order, ['authenticate', 'networkAdb']);
  assert.equal(result.done, false);
  assert.equal(result.error, true);
  assert.match(result.text, /press Try again/);
});


for (const savedPhase of [null, 'installed', 'launching', 'healthy']) {
  test(`same-build continuation leaves network ADB off (${savedPhase ?? 'new adoption'})`, () => {
    const result = journey({key: 'PA_KEY', adopted: true, savedPhase});
    assert.equal(result.done, true, result.support);
    assert.equal(result.error, false, result.support);
    assert.equal(result.order.filter(value => value === 'commission').length, 1);
    assert.equal(result.order.filter(value => value === 'completeSetup').length, 1);
    assert.ok(!result.order.includes('tcpip:5555'), JSON.stringify(result.order));
  });
}

for (const [webView, line] of [['installed', /is up to date/], ['deferred', /left as it is/], ['failed', /left as it is/]]) {
  test(`a USB install says it is updating the browser engine, then what happened (${webView})`, () => {
    const result = journey({ key: 'PA_KEY', webView });
    assert.match(result.during, /Updating the panel’s browser engine/);
    assert.match(result.after, line);
    assert.match(result.support, new RegExp(webView));
  });
}

// The cut-off step answers after the cable is out, with a code of its own.
for (const code of ['target_response_invalid', 'upload_failed', 'shell_cleanup_failed']) {
  test(`pulling the cable during an install keeps saying the panel was disconnected (${code})`, () => {
    const result = journey({ key: 'PA_KEY', failure: { code, unplugged: true } });
    assert.equal(result.error, true);
    assert.equal(result.done, false);
    assert.match(result.text, /The panel was disconnected\. Plug it back in/);
    assert.doesNotMatch(result.text, /Keep (the panel|it) plugged in/);
    assert.match(result.support, new RegExp(code), 'support still records what the step reported');
  });
}

test('an install step that fails with the cable in still asks to keep the panel plugged in', () => {
  const result = journey({ key: 'PA_KEY', failure: { code: 'target_response_invalid', unplugged: false } });
  assert.equal(result.error, true);
  assert.match(result.text, /Something went wrong\. Keep the panel plugged in/);
});
