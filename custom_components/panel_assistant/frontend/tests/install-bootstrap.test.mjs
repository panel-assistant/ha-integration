import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { FRONTEND_TRANSLATIONS } from '../src/translations/index.mjs';

test('the actual installer bootstrap refuses saved offline files before opening USB', () => {
  const main = new URL('../src/install-main.mjs', import.meta.url).href;
  const script = `
    import assert from 'node:assert/strict';
    const elements = new Map();
    const node = id => {
      if (!elements.has(id)) elements.set(id, { hidden: false, dataset: {}, style: {},
        listeners: new Map(), addEventListener(type, fn) { this.listeners.set(type, fn); },
        querySelector() { return node(id + ":child"); },
        setAttribute() {}, replaceChildren() {} });
      return elements.get(id);
    };
    globalThis.document = { documentElement: {}, getElementById: node, querySelectorAll: () => [],
      createElement: () => ({ setAttribute() {} }) };
    globalThis.window = { isSecureContext: true, opener: null, location: { hash: '' },
      addEventListener() {} };
    Object.defineProperty(globalThis, 'navigator', { value: { locks: {}, usb: {
      addEventListener() {}, requestDevice() { assert.fail('offline bootstrap opened USB'); }
    } }, configurable: true });
    globalThis.indexedDB = {};
    await import(${JSON.stringify(main)});
    assert.equal(node('step-error').hidden, false);
    assert.equal(node('step-connect').hidden, true);
    await node('connect').listeners.get('click')();
    assert.ok(node('error-text').textContent.length > 0);
  `;
  assert.doesNotThrow(() => execFileSync(process.execPath, ['--input-type=module', '-e', script], { stdio: 'pipe' }));
});

for (const locale of ['en', 'de']) test(`a failed handoff explains how to restart from Home Assistant (${locale})`, () => {
  const main = new URL('../src/install-main.mjs', import.meta.url).href;
  const script = `
    import assert from 'node:assert/strict';
    const elements = new Map();
    const node = id => {
      if (!elements.has(id)) elements.set(id, { hidden: false, dataset: {}, style: {}, textContent: '',
        listeners: new Map(), addEventListener(type, fn) { this.listeners.set(type, fn); },
        querySelector() { return node(id + ":child"); },
        setAttribute() {}, replaceChildren() {} });
      return elements.get(id);
    };
    globalThis.document = { documentElement: {}, getElementById: node,
      querySelectorAll: selector => selector === '[data-screen-message]' ? [Object.assign(node('retry'), { dataset: { screenMessage: 'tryAgain' } })] : [],
      createElement: () => ({ setAttribute() {} }) };
    globalThis.location = { search: '?lang=${locale}' };
    // Opened from Home Assistant, whose tab has since closed.
    globalThis.window = { isSecureContext: true, opener: null,
      location: { hash: '#ha_origin=http%3A%2F%2Fha.local%3A8123&nonce=${'0'.repeat(32)}&rc=' },
      addEventListener() {} };
    Object.defineProperty(globalThis, 'navigator', { value: { locks: {}, usb: { addEventListener() {} } }, configurable: true });
    globalThis.indexedDB = {};
    await import(${JSON.stringify(main)});
    assert.equal(node('step-error').hidden, false);
    assert.equal(node('error-text').textContent, ${JSON.stringify(FRONTEND_TRANSLATIONS[locale].installer.handoffFailure)});
    assert.equal(node('retry').hidden, true);
    // The installer's own pending timers (the 15 s slow-preparation notice) would otherwise hold the process open.
    process.exit(0);
  `;
  execFileSync(process.execPath, ['--input-type=module'], { input: script, stdio: ['pipe', 'pipe', 'pipe'] });
});

// Each way the Home Assistant tab gives up, the words this window then shows, and
// the messages that must not stop it.
test('every stop in the Home Assistant tab ends the wait with its reason and next step', () => {
  const main = new URL('../src/install-main.mjs', import.meta.url).href;
  const { installer, haInstall } = FRONTEND_TRANSLATIONS.en;
  for (const [code, text] of [
    ['cancelled', installer.handoffStopped],
    ['no_answer', installer.handoffStopped],
    ['timeout', installer.handoffNotReady],
    ['delivery_failed', installer.handoffNotReady],
    ['invalid_response', installer.handoffNotReady],
    ['unavailable', haInstall.unavailable],
    ['verification_failed', installer.handoffFailure],
    ['expired', installer.handoffFailure],
    ['a_later_reason', installer.handoffFailure],
  ]) {
    const script = `
      import assert from 'node:assert/strict';
      const elements = new Map();
      const node = id => {
        if (!elements.has(id)) elements.set(id, { hidden: false, dataset: {}, style: {}, textContent: '',
          addEventListener() {}, querySelector() { return node(id + ":child"); }, setAttribute() {}, replaceChildren() {} });
        return elements.get(id);
      };
      globalThis.document = { documentElement: {}, getElementById: node, querySelectorAll: () => [],
        createElement: () => ({ setAttribute() {} }) };
      globalThis.location = { search: '?lang=en&renderer=1' };
      const nonce = '0'.repeat(32), sent = [], listeners = new Set();
      const opener = { closed: false, postMessage: data => sent.push(data.type) };
      globalThis.window = { isSecureContext: true, opener,
        location: { search: '?lang=en&renderer=1', hash: '#ha_origin=http%3A%2F%2Fha.local%3A8123&nonce=' + nonce + '&rc=' },
        addEventListener(type, fn) { if (type === 'message') listeners.add(fn); },
        removeEventListener(type, fn) { listeners.delete(fn); } };
      Object.defineProperty(globalThis, 'navigator', { value: { locks: {}, usb: { addEventListener() {} } }, configurable: true });
      globalThis.indexedDB = {};
      await import(${JSON.stringify(main)});
      const settle = () => new Promise(done => setImmediate(done));
      const send = (data, event = {}) => { for (const fn of [...listeners]) fn({ source: opener, origin: 'http://ha.local:8123', data, ...event }); };
      const stop = { type: 'ha-paneld/usb-stopped', nonce, code: ${JSON.stringify(code)} };
      send(stop, { source: {} }); send(stop, { origin: 'https://evil.example' });
      send({ ...stop, nonce: '1'.repeat(32) }); send({ ...stop, extra: true }); for (const code of [7, true, null, ['cancelled']]) send({ ...stop, code }); send({ ...stop, code: 'Raw <text>' });
      await settle();
      assert.equal(node('step-preparing').hidden, false, 'a forged or malformed stop changes nothing');
      send(stop, ${JSON.stringify(code === 'cancelled' ? { source: null } : {})});
      await settle();
      assert.equal(node('step-error').hidden, false);
      assert.equal(node('step-preparing').hidden, true);
      assert.equal(node('error-text').textContent, ${JSON.stringify(text)});
      assert.equal(node('retry').hidden, true);
      assert.ok(node('support-log').textContent.includes(${JSON.stringify(code)}));
      assert.deepEqual(sent, ['ha-paneld/usb-ready']);
      process.exit(0);
    `;
    execFileSync(process.execPath, ['--input-type=module', '-e', script], { stdio: 'pipe' });
  }
});

function renderedJourney(scenario, locale = 'de', realCatalogue = false) {
  const target = realCatalogue ? FRONTEND_TRANSLATIONS[locale] : Object.fromEntries(Object.entries(FRONTEND_TRANSLATIONS.en).map(([group, values]) => [group, Object.fromEntries(Object.entries(values).map(([key, text]) => [key, text ? '★ ' + text : text]))]));
  const main = new URL('../src/install-main.mjs', import.meta.url).href;
  const english = new URL('../src/translations/en.json', import.meta.url).href;
  const actualHandover = new URL('../src/release-handoff.mjs?actual', import.meta.url).href;
  const script = `
    import assert from 'node:assert/strict';
    import { registerHooks } from 'node:module';
    const scenario = ${JSON.stringify(scenario)};
    const FRONTEND_WARNING = ${JSON.stringify(FRONTEND_TRANSLATIONS.en.installer.doneAnotherHomeAssistant)};
    const target = ${JSON.stringify(target)};
    const targetLanguage = ${JSON.stringify(locale)};
    const calls = { chooser: 0, authenticate: 0, preview: 0, install: 0, handover: 0, wifiOpen: 0, wifiWait: 0, wifiScan: 0, wifiJoin: 0, wifiSavedGet: 0, wifiSavedSave: 0, wifiSavedClear: 0, networkAdb: 0 };
    const elements = new Map(), handlers = new Map();
    const node = id => {
      if (!elements.has(id)) elements.set(id, { hidden: false, disabled: false, value: '', type: id === 'wifi-password' ? 'password' : '', dataset: {}, style: {}, textContent: '', attributes: new Map(), children: [],
        listeners: new Map(),
        focus() { this.focused = true; },
        addEventListener(type, fn) { this.listeners.set(type, fn); },
        removeEventListener(type, fn) { if (this.listeners.get(type) === fn) this.listeners.delete(type); },
        querySelector() { return node(id + ':child'); }, setAttribute(name, value) { this.attributes.set(name, value); }, replaceChildren(...children) { this.children = children; } });
      return elements.get(id);
    };
    globalThis.document = { documentElement: {}, getElementById: node, querySelectorAll: selector => selector === '[data-screen-message]' ? [Object.assign(node('retry'), { dataset: { screenMessage: 'tryAgain' } })] : [], createElement: tag => ({ tag, value: '', textContent: '', attributes: new Map(), setAttribute(name, value) { this.attributes.set(name, value); } }) };
    globalThis.location = { search: '?lang=en' };
    let navigations = 0, navigatedUrl = null, reloads = 0;
    const scheduled = [];
    const originalSetTimeout = globalThis.setTimeout;
    globalThis.setTimeout = (fn, ms, ...args) => { scheduled.push(ms); return originalSetTimeout(fn, ms, ...args); };
    globalThis.window = { isSecureContext: true, opener: { closed: false }, location: { hash: '#handoff', reload() { reloads++; }, assign(url) { navigations++; navigatedUrl = url; } },
      addEventListener(name, fn) { handlers.set(name, fn); } };
    Object.defineProperty(globalThis, 'navigator', { value: { locks: {}, usb: {} }, configurable: true });
    globalThis.indexedDB = {};
    globalThis.calls = calls;
    globalThis.authenticateRelease = async () => {
      if (scenario === 'handoff_lost') throw new Error('handoff_cancelled');
      if (scenario === 'stopped_admission') { globalThis.homeStops('cancelled'); throw new Error('handoff_invalid'); }
      return {};
    };
    globalThis.chooseRenderer = !scenario.startsWith('renderer_') ? undefined : async () => {
      throw scenario === 'renderer_timeout' ? Object.assign(new Error('shell_timeout'), { code: 'shell_timeout' }) : new Error('handoff_invalid');
    };
    if (scenario === 'stopped_choosing') globalThis.chooseRenderer = async () => { globalThis.homeStops('cancelled'); throw new Error('handoff_invalid'); };
    // The Home Assistant tab has reloaded: still open, but nothing there answers this window.
    const showsStop = () => {
      assert.equal(node('step-error').hidden, false);
      assert.equal(node('error-text').textContent, ${JSON.stringify(FRONTEND_TRANSLATIONS.en.installer.handoffStopped)});
      assert.equal(node('retry').hidden, true);
      assert.match(node('support-log').textContent, /cancelled/);
      assert.equal(reloads, 0);
    };
    globalThis.portOptions = null;
    globalThis.controllerOptions = null;
    globalThis.installResolve = null;
    globalThis.installReject = null;
    globalThis.settlementHold = scenario === 'settlement_interrupted' || scenario === 'wifi_skip_reopen_race' || scenario === 'wifi_s3_skip_during_join';
    globalThis.wifiWaitResolve = null;
    globalThis.wifiWaitSignal = null;
    globalThis.wifiWaitOptions = null;
    globalThis.wifiJoinArgs = [];
    globalThis.wifiSavedArgs = [];
    globalThis.wifiJoinSignal = null;
    globalThis.wifiJoinResolve = null;
    globalThis.shellCommands = [];
    globalThis.reopenHoldResolve = null;
    globalThis.silentProbeStarted = false;
    const mockAndroidSdk = scenario === 'wifi_s3_android8_direct_fallback' ? 27
      : (scenario === 'wifi_s3_wrong_password_then_retry' || scenario === 'wifi_s3_forget_and_panel_fallback') ? 30
      : scenario.startsWith('wifi_s3_') ? 34 : undefined;
    const stubs = {
      '@yume-chan/adb': 'export const AdbCommand = {}; export class AdbTcpIpService {}; export class Adb { disconnected = new Promise(() => {}); close() {} createSocket(service) { if (!globalThis.mockSocket) throw new Error("unexpected socket"); return globalThis.mockSocket(service); } }; export const AdbDaemonTransport = { authenticate: async () => { globalThis.calls.authenticate++; return {}; } };',
      '@yume-chan/adb-credential-web': 'export default class Store {}',
      '@yume-chan/adb-daemon-webusb': 'export class AdbDaemonWebUsbDevice { static DeviceBusyError = class extends Error {}; } export class AdbDaemonWebUsbDeviceManager { constructor() {} requestDevice() { globalThis.calls.chooser++; return Promise.resolve({ raw: { close() {} }, serial: "panel", connect: async () => ({}) }); } }',
      'usb-bounds.mjs': 'export const boundedUsb = value => value;',
      'session-target.mjs': 'export const inspectSessionTarget = async () => ({ serial: "RAW_SERIAL"' + (mockAndroidSdk !== undefined ? ', androidSdk: ' + mockAndroidSdk : '') + ' });',
      'job-store.mjs': 'export const openJobStore = async () => ({ close() {} });',
      'usb-transaction-ports.mjs': 'export function createUsbTransactionPorts(options) { globalThis.portOptions = options; return { appPort: () => 8888 }; }',
      'install-controller.mjs': 'export function createInstallController(options) { globalThis.controllerOptions = options; return { preview: async () => { globalThis.calls.preview++; return '+JSON.stringify({receipt:null,adopt:scenario==='adopt',discarded:scenario==='adopt'?{reason:'RAW_REASON'}:null})+'; }, install: async () => { globalThis.calls.install++; return new Promise((resolve, reject) => { globalThis.installResolve = resolve; globalThis.installReject = reject; }); }, completeSetup: async () => { globalThis.settlementStarted = true; if (globalThis.settlementHold) return new Promise(resolve => { globalThis.settlementResolve = resolve; }); return {}; } }; }',
      'release-handoff.mjs': 'export const handoffOptions = () => ({}); export const requestPanelAssistantKey = async () => null; export const requestWebViewAdmission = async () => ({ admitted: true, reason: null }); export const requestWebViewMirror = async () => ({ mirrored: false, revision: 0, panel_id: null }); export const requestSavedWifi = async () => { globalThis.calls.wifiSavedGet++; return globalThis.mockSavedWifi ?? { supported: true, saved: null }; }; export const saveSavedWifi = async opts => { globalThis.calls.wifiSavedSave++; globalThis.wifiSavedArgs.push(opts); return true; }; export const clearSavedWifi = async () => { globalThis.calls.wifiSavedClear++; return true; }; export const receiveReleaseHandoff = ({ onStop }) => { globalThis.homeStops = onStop; return { cancel() {}, completion: Promise.resolve({ release: { descriptor: { versionName: "1.2.3", versionCode: 42 } }, authenticate: globalThis.authenticateRelease, chooseRenderer: globalThis.chooseRenderer }) }; }; export const requestSetupHandover = async () => {}; export const handOverThenOpen = async (url, options) => { globalThis.calls.handover++; options.support("Setup handover", "RAW_OUTCOME"); await options.beforeOpen(); options.open(url); };',
      'panel-assistant-adb.mjs': 'export const panelAssistantKeyAuthenticator = () => {}; export const ensureNetworkAdb = async () => { globalThis.calls.networkAdb++; return "already_on"; };',
      'panel-address.mjs': 'export const readSetupAddress = async () => { if (globalThis.silentReadMode) { globalThis.silentProbeStarted = true; return new Promise(() => {}); } return { status: ' + JSON.stringify(scenario === 'wifi_s3_connected_skips_all' ? 'ready' : (scenario.startsWith('wifi_') || scenario === 'no_network') ? 'no_network' : scenario === 'probe_failed' ? 'probe_failed' : 'address_not_found') + ', address: ' + JSON.stringify(scenario === 'wifi_s3_connected_skips_all' ? '192.168.1.40' : null) + ', url: ' + JSON.stringify(scenario === 'wifi_s3_connected_skips_all' ? 'http://192.168.1.40:8888/setup' : null) + ' }; };',
      'panel-wifi.mjs': 'export const supportsInBrowserWifi = sdk => Number.isSafeInteger(sdk) && sdk >= 30; export const supportsHiddenWifi = sdk => Number.isSafeInteger(sdk) && sdk >= 31; export const scanPanelWifiNetworks = async () => { globalThis.calls.wifiScan++; return { ok: true, networks: [{ ssid: "Home_IoT", rssi: -42, security: "wpa2" }, { ssid: "Guest_Open", rssi: -60, security: "open" }] }; }; export const joinPanelWifiNetwork = async (_adb, _nonce, _port, opts) => { globalThis.calls.wifiJoin++; globalThis.wifiJoinArgs.push(opts); globalThis.wifiJoinSignal = opts.signal; if (globalThis.mockJoinHandler) return globalThis.mockJoinHandler(opts); return { status: "ready", wifiVerified: true, addressResult: { status: "ready", address: "192.168.1.99", url: "http://192.168.1.99:8888/setup" } }; }; export const openPanelWifiSettings = async () => { globalThis.calls.wifiOpen++; return { opened: true, action: "android.settings.WIFI_SETTINGS" }; }; export const waitForPanelAddress = async (_adb, _nonce, _port, options = {}) => { globalThis.calls.wifiWait++; globalThis.wifiWaitSignal = options.signal; globalThis.wifiWaitOptions = options; if (globalThis.wifiWaitMode === "hold") return new Promise(resolve => { globalThis.wifiWaitResolve = resolve; options.signal?.addEventListener("abort", () => resolve(null), { once: true }); }); return null; };',
    };
    if (scenario === 'wifi_s3_join_and_save' || scenario === 'wifi_s3_forget_and_panel_fallback' || scenario === 'wifi_s3_ethernet_during_failed_join') {
      globalThis.mockSavedWifi = { supported: true, saved: { ssid: 'Home_IoT', security: 'wpa2', password: 'SavedSecret123' } };
    }
    if (scenario === 'wifi_s3_ethernet_during_failed_join') {
      // Real panel-wifi.mjs + real panel-address.mjs: Ethernet DHCP arrives while a mistyped Wi-Fi password fails.
      delete stubs['panel-wifi.mjs'];
      delete stubs['panel-address.mjs'];
      stubs['webview.mjs'] = 'export const provisionUsbWebView = async () => "deferred";';
      let addrReads = 0;
      let listCalls = 0;
      const encode = text => ({
        writable: new WritableStream(),
        close: async () => {},
        readable: new ReadableStream({
          start(c) { if (text) c.enqueue(new TextEncoder().encode(text)); c.close(); },
        }),
      });
      const frame = (prefix, n, pairs) => [
        'HAPANELD_' + prefix + '_BEGIN:' + n,
        ...pairs.flatMap(([name, lines, status = 0]) => [
          'HAPANELD_' + prefix + '_' + name + '_BEGIN:' + n,
          ...lines,
          'HAPANELD_' + prefix + '_' + name + '_END:' + n + ':' + status,
        ]),
        'HAPANELD_' + prefix + '_END:' + n,
      ].join('\\n') + '\\n';
      globalThis.mockSocket = async service => {
        const command = service.slice('shell:'.length);
        globalThis.shellCommands.push(command);
        const m = /HAPANELD_([A-Z]+)_BEGIN:([0-9a-f]{32})/.exec(command);
        const prefix = m?.[1] ?? '';
        const n = m?.[2] ?? '';
        if (prefix === 'ADDR') {
          addrReads++;
          if (addrReads === 1) return encode(frame('ADDR', n, [['IPV4', [], 0], ['IPV6', [], 0]]));
          return encode(frame('ADDR', n, [
            ['IPV4', ['2: eth0    inet 192.168.1.60/24 brd 192.168.1.255 scope global eth0'], 0],
            ['IPV6', [], 0],
          ]));
        }
        if (prefix === 'WIFISCAN') {
          return encode(frame('WIFISCAN', n, [
            ['ENABLE', [], 0],
            ['SCAN', ['  1c:0b:8b:b8:0b:02  2437  -42  1.2  Home_IoT  [WPA2-PSK-CCMP][ESS]'], 0],
          ]));
        }
        if (prefix === 'WIFILIST') {
          listCalls++;
          return encode(frame('WIFILIST', n, [['LIST', listCalls === 1
            ? ['0  Existing  wpa2']
            : ['0  Existing  wpa2', '4  Home_IoT  wpa2'], 0]]));
        }
        if (prefix === 'WIFICONN') {
          return encode(frame('WIFICONN', n, [['ENABLE', [], 0], ['CONNECT', ['Connection initiated '], 0]]));
        }
        if (prefix === 'WIFISTAT') {
          return encode(frame('WIFISTAT', n, [
            ['STATUS', ['Wifi is enabled', 'Wifi is not connected'], 0],
            ['CONFIG', ['ID: 4 SSID: "Home_IoT"', ' NetworkSelectionDisableReason: NETWORK_SELECTION_DISABLED_BY_WRONG_PASSWORD'], 0],
          ]));
        }
        if (prefix === 'WIFIFORG') {
          return encode(frame('WIFIFORG', n, [['FORGET', [], 0]]));
        }
        throw new Error('unexpected command: ' + prefix);
      };
    }
    if (scenario === 'wifi_s3_wrong_password_then_retry') {
      globalThis.mockJoinHandler = async opts => {
        if (globalThis.calls.wifiJoin === 1) return { status: 'wrong_password', wifiVerified: false, addressResult: null };
        opts.onPhase?.('waiting_address');
        return { status: 'ready', wifiVerified: true, addressResult: { status: 'ready', address: '192.168.1.99', url: 'http://192.168.1.99:8888/setup' } };
      };
    }
    if (scenario === 'wifi_s3_skip_during_join') {
      globalThis.mockJoinHandler = async opts => new Promise(resolve => {
        globalThis.wifiJoinResolve = resolve;
        opts.signal?.addEventListener('abort', () => resolve({ status: 'aborted', addressResult: null }), { once: true });
      });
    }
    if (scenario === 'wifi_skip_reopen_race' || scenario === 'wifi_opener_closed') {
      // Exercise the real panel-wifi.mjs with held Reopen, silent USB address poll, and held completeSetup.
      delete stubs['panel-wifi.mjs'];
      stubs['webview.mjs'] = 'export const provisionUsbWebView = async () => "deferred";';
      let pollTimerCallback = null;
      const realSetTimeout = globalThis.setTimeout;
      globalThis.setTimeout = (fn, ms, ...args) => {
        if (ms === 2000 && node('step-wifi').hidden === false && !pollTimerCallback) {
          pollTimerCallback = fn;
          return { fakePoll: true };
        }
        return realSetTimeout(fn, ms, ...args);
      };
      globalThis.firePollTimer = () => { const fn = pollTimerCallback; pollTimerCallback = null; fn?.(); };
      globalThis.mockSocket = async service => {
        const command = service.slice('shell:'.length);
        globalThis.shellCommands.push(command);
        const nonceMatch = /HAPANELD_WIFISET_BEGIN:([0-9a-f]{32})/.exec(command);
        const n = nonceMatch?.[1] ?? '';
        const encode = text => ({
          writable: new WritableStream(),
          close: async () => {},
          readable: new ReadableStream({
            start(c) { if (text) c.enqueue(new TextEncoder().encode(text)); c.close(); },
          }),
        });
        if (globalThis.shellCommands.length === 1) {
          return encode([
            'HAPANELD_WIFISET_BEGIN:' + n,
            'HAPANELD_WIFISET_ENABLE_BEGIN:' + n,
            'HAPANELD_WIFISET_ENABLE_END:' + n + ':0',
            'HAPANELD_WIFISET_START_BEGIN:' + n,
            'Starting: Intent { act=android.settings.WIFI_SETTINGS }',
            'HAPANELD_WIFISET_START_END:' + n + ':0',
            'HAPANELD_WIFISET_END:' + n,
          ].join('\\n') + '\\n');
        }
        return new Promise(resolve => {
          globalThis.reopenHoldResolve = text => resolve(encode(text));
        });
      };
    }
    if (scenario === 'wifi_manual_retry') {
      stubs['panel-wifi.mjs'] = 'export const supportsInBrowserWifi = () => false; export const supportsHiddenWifi = () => false; export const scanPanelWifiNetworks = async () => ({ ok: false, networks: [] }); export const joinPanelWifiNetwork = async () => ({ status: "unsupported", addressResult: null }); export const openPanelWifiSettings = async () => { globalThis.calls.wifiOpen++; return globalThis.calls.wifiOpen === 1 ? { opened: false, action: null } : { opened: true, action: "android.settings.WIRELESS_SETTINGS" }; }; export const waitForPanelAddress = async (_adb, _nonce, _port, options = {}) => { globalThis.calls.wifiWait++; globalThis.wifiWaitSignal = options.signal; globalThis.wifiWaitOptions = options; return new Promise(resolve => { globalThis.wifiWaitResolve = resolve; options.signal?.addEventListener("abort", () => resolve(null), { once: true }); }); };';
    }
    globalThis.wifiWaitMode = scenario.startsWith('wifi_') ? 'hold' : 'immediate';
    if (scenario === 'foreign' || scenario === 'settlement_interrupted') {
      stubs['panel-assistant-adb.mjs'] = 'export const panelAssistantKeyAuthenticator = () => {}; export const ensureNetworkAdb = async () => { globalThis.calls.networkAdb++; return "already_on"; };';
      stubs['panel-address.mjs'] = 'export const readSetupAddress = async () => ({ status: "ready", address: "192.168.1.20", url: "http://192.168.1.20:8080/setup" });';
      stubs['release-handoff.mjs'] = 'import { handOverThenOpen as actualOpen } from '+JSON.stringify(${JSON.stringify(actualHandover)})+'; export const handoffOptions = () => ({}); export const receiveReleaseHandoff = () => ({ cancel() {}, completion: Promise.resolve({ release: { descriptor: { versionName: "1.2.3", versionCode: 42 } }, authenticate: async () => ({}) }) }); export const requestPanelAssistantKey = async () => null; export const requestWebViewAdmission = async () => ({ admitted: true, reason: null }); export const requestWebViewMirror = async () => ({ mirrored: false, revision: 0, panel_id: null }); export const requestSavedWifi = async () => ({ supported: false, saved: null }); export const saveSavedWifi = async () => false; export const clearSavedWifi = async () => false; export const requestSetupHandover = async options => { options.onRegistration("added_to_another_home_assistant"); return "handed_over"; }; export const handOverThenOpen = async (url, options) => { globalThis.calls.handover++; return actualOpen(url, options); };';
    }
    registerHooks({
      resolve(specifier, context, next) { if (Object.hasOwn(stubs, specifier)) return { url: 'stub:' + specifier, shortCircuit: true }; return next(specifier, context); },
      load(url, context, next) {
        if (url.startsWith('stub:')) return { format: 'module', source: stubs[url.slice(5)], shortCircuit: true };
        const name = url.split('/').at(-1);
        if (Object.hasOwn(stubs, name)) return { format: 'module', source: stubs[name], shortCircuit: true };
        if (${!realCatalogue} && url.endsWith('/translations/index.mjs')) return { format: 'module', shortCircuit: true, source: 'import en from '+JSON.stringify(${JSON.stringify(english)})+' with { type: "json" }; const de = Object.fromEntries(Object.entries(en).map(([group, keys]) => [group, Object.fromEntries(Object.entries(keys).map(([key, text]) => [key, text ? "★ " + text : text]))])); export const FRONTEND_TRANSLATIONS = { en, [${JSON.stringify(locale)}]: de };' };
        return next(url, context);
      },
    });
    const tick = () => new Promise(resolve => setImmediate(resolve));
    await import(${JSON.stringify(main)});
    await tick();
    await node('connect').listeners.get('click')();
    if (scenario.startsWith('renderer_')) {
      assert.equal(node('step-error').hidden, false);
      assert.equal(node('error-text').textContent, scenario === 'renderer_timeout'
        ? ${JSON.stringify(FRONTEND_TRANSLATIONS.en.errors.installErrorConnection)} : ${JSON.stringify(FRONTEND_TRANSLATIONS.en.installer.handoffFailure)});
      assert.equal(node('retry').hidden, scenario !== 'renderer_timeout');
      assert.equal(calls.preview, 0);
      process.exit(0);
    }
    if (scenario === 'stopped_choosing') { assert.equal(calls.preview, 0); showsStop(); process.exit(0); }
    assert.deepEqual(calls, { chooser: 1, authenticate: 1, preview: 1, install: 0, handover: 0, wifiOpen: 0, wifiWait: 0, wifiScan: 0, wifiJoin: 0, wifiSavedGet: 0, wifiSavedSave: 0, wifiSavedClear: 0, networkAdb: 0 });
    if (scenario === 'stopped_admission') {
      await assert.rejects(portOptions.authenticate(), /handoff_invalid/);
      showsStop(); process.exit(0);
    }
    if (scenario === 'handoff_lost') {
      await assert.rejects(portOptions.authenticate(), /handoff_cancelled/);
      portOptions.quarantine();
      assert.equal(node('step-error').hidden, false);
      assert.equal(node('error-text').textContent, ${JSON.stringify(FRONTEND_TRANSLATIONS.en.installer.handoffFailure)});
      assert.equal(node('retry').hidden, true);
      process.exit(0);
    }
    assert.equal(node('journey').children.findIndex(item => item.attributes.has('aria-current')), 2);
    if (scenario === 'adopt') {
      assert.equal(node('step-confirm').hidden, false);
      assert.equal(node('step-confirm:child').textContent, 'Already installed');
      assert.equal(node('install').textContent, 'Continue');
      assert.match(node('confirm-body').textContent, /different version.*already on your panel/);
    }
    const before = { ...calls };
    globalThis.location.search = '?lang=' + targetLanguage; handlers.get('popstate')();
    assert.deepEqual(calls, before);
    if (scenario === 'adopt') {
      assert.equal(node('step-confirm:child').textContent, target.installer.alreadyInstalledHeading);
      assert.equal(node('install').textContent, target.installer.continueSetup);
      assert.equal(node('confirm-body').textContent, target.installer.restartedDifferentVersion + ' ' + target.installer.alreadyInstalledBody);
    }
    const pending = node('install').listeners.get('click')();
    await tick();
    const refusals = { launch_refused: 'installErrorHealth', target_installed: 'installErrorGeneric' };
    if (Object.hasOwn(refusals, scenario)) {
      installReject(Object.assign(new Error(scenario), { code: scenario })); await pending;
      assert.equal(node('step-error').hidden, false);
      assert.equal(node('error-text').textContent, target.errors[refusals[scenario]]);
      assert.equal(node('retry').hidden, false);
      process.exit(0);
    }
    const progressBefore = { ...calls };
    controllerOptions.onReceipt({ phase: 'installed', revision: 7, raw: 'RAW_RECEIPT', messageKey: 'RAW_KEY'  });
    portOptions.onUploadProgress(42, 42);
    globalThis.location.search = '?lang=en'; handlers.get('languagechange')();
    assert.equal(node('activity').textContent, 'Finishing the copy…');
    assert.deepEqual(calls, progressBefore);
    globalThis.location.search = '?lang=' + targetLanguage; handlers.get('languagechange')();
    assert.equal(node('activity').textContent, target.installer.stepFinishingCopy);
    assert.equal(node('journey').children.findIndex(item => item.attributes.has('aria-current')), 2);
    assert.ok(node('support-log').textContent.includes(target.support.copied));
    assert.ok(node('support-log').textContent.includes(target.support.copiedDetail.replace('{bytes}', '42')));
    assert.match(node('support-log').textContent, /RAW_RECEIPT/);
    assert.match(node('support-log').textContent, /RAW_KEY/);
    controllerOptions.onSetAside({ job: 'RAW_SET_ASIDE' });
    controllerOptions.onStagedCopy({ removed: 'RAW_STAGED_COPY' });
    assert.match(node('support-log').textContent, /RAW_SET_ASIDE[^]*RAW_STAGED_COPY/, 'the set-aside job and its file are logged');
    assert.deepEqual(calls, progressBefore);
    if (scenario === 'stopped_retry') {
      homeStops('cancelled');
      const error = new Error('RAW_DIAGNOSTIC'); error.code = 'shell_timeout'; installReject(error); await pending;
      assert.equal(node('error-text').textContent, target.errors.installErrorConnection, 'the panel fault is still named first');
      globalThis.location.search = '?lang=en'; handlers.get('languagechange')();
      node('retry').listeners.get('click')();
      showsStop(); process.exit(0);
    }
    if (scenario === 'error') {
      const error = new Error('RAW_DIAGNOSTIC'); error.code = 'shell_timeout'; installReject(error); await pending;
      assert.equal(node('step-error').hidden, false);
      assert.equal(node('error-text').textContent, target.errors.installErrorConnection);
      assert.equal(node('retry').textContent, target.installer.tryAgain, 'the only error button matches the message: press Try again');
      const errorBefore = { ...calls };
      globalThis.location.search = '?lang=en'; handlers.get('languagechange')();
      assert.equal(node('error-text').textContent, 'The installer couldn’t complete this step with the panel. If the panel is showing a question, answer it. Keep it plugged in and press Try again.');
      assert.equal(node('retry').textContent, 'Try again');
      assert.match(node('support-log').textContent, /shell_timeout/);
      assert.deepEqual(calls, errorBefore);
    } else {
    installResolve({ receipt: {id: 'b'.repeat(32)}, permissions: { raw: 'RAW_PERMISSION' } });
    if (scenario === 'settlement_interrupted') {
      await tick(); await tick();
      assert.equal(globalThis.settlementStarted, true);
      assert.equal(node('step-done').hidden, true);
      assert.equal(node('step-progress').hidden, false);
      portOptions.quarantine();
      globalThis.settlementResolve({});
      await pending;
      assert.equal(node('step-done').hidden, true, 'a late settlement cannot complete the interrupted session');
      assert.equal(node('step-error').hidden, false, 'retry remains available');
      assert.equal(scheduled.includes(1200), false);
      assert.equal(navigations, 0);
      process.exit(0);
    }
    if (scenario === 'wifi_s3_connected_skips_all') {
      await pending;
      assert.equal(calls.wifiSavedGet, 0, 'connected panel never fetches saved Wi-Fi');
      assert.equal(calls.wifiScan, 0, 'connected panel never scans Wi-Fi');
      assert.equal(calls.wifiOpen, 0, 'connected panel never opens Wi-Fi settings');
      assert.equal(node('step-done').hidden, false);
      assert.equal(node('open-setup').href, 'http://192.168.1.40:8888/setup');
      process.exit(0);
    }
    if (scenario === 'wifi_s3_android8_direct_fallback') {
      for (let i = 0; i < 6; i++) await tick();
      assert.equal(calls.wifiSavedGet, 0, 'Android 8.1 skips Chrome Wi-Fi form completely');
      assert.equal(calls.wifiScan, 0);
      assert.equal(node('wifi-form-pane').hidden, true);
      assert.equal(node('wifi-panel-pane').hidden, false);
      assert.equal(calls.wifiOpen, 1);
      globalThis.wifiWaitResolve({ status: 'ready', address: '192.168.1.99', url: 'http://192.168.1.99:8888/setup' });
      await pending;
      assert.equal(node('step-done').hidden, false);
      process.exit(0);
    }
    if (scenario === 'wifi_s3_ethernet_during_failed_join') {
      for (let i = 0; i < 10; i++) await tick();
      assert.equal(node('wifi-form-pane').hidden, false);
      assert.equal(node('wifi-password').value, 'SavedSecret123');
      // Owner mistypes a new password; meanwhile Ethernet DHCP gives eth0 an IPv4 address while Wi-Fi fails.
      node('wifi-password').value = 'MistypedPass!99';
      await node('wifi-form').listeners.get('submit')({ preventDefault() {} });
      await pending;
      assert.equal(calls.wifiSavedSave, 0, 'mistyped password must never overwrite remembered credentials when Ethernet answers');
      assert.equal(globalThis.shellCommands.some(c => c.includes('forget-network 4')), true, 'failed Wi-Fi entry is forgotten');
      assert.equal(globalThis.shellCommands.some(c => c.includes('forget-network 0')), false, 'pre-existing entry is preserved');
      assert.equal(node('wifi-password').value, '', 'password input cleared on exit');
      assert.equal(node('step-done').hidden, false, 'Ethernet setup stays available');
      assert.equal(node('open-setup').href, 'http://192.168.1.60:8888/setup');
      assert.equal(calls.handover, 1);
      assert.ok(node('support-log').textContent.includes('connected_other_network'));
      assert.equal(node('support-log').textContent.includes('MistypedPass!99'), false);
      assert.equal(node('support-log').textContent.includes('SavedSecret123'), false);
      process.exit(0);
    }
    if (scenario === 'wifi_s3_join_and_save') {
      for (let i = 0; i < 8; i++) await tick();
      assert.equal(node('step-wifi').hidden, false);
      assert.equal(node('wifi-form-pane').hidden, false);
      assert.equal(node('wifi-panel-pane').hidden, true);
      assert.equal(node('wifi-saved-bar').hidden, false);
      assert.ok(node('wifi-saved-text').textContent.includes('Home_IoT'));
      assert.equal(node('wifi-network').value, 'net:0');
      assert.equal(node('wifi-password').value, 'SavedSecret123');
      // Live language switch updates saved banner without re-scanning or leaking password.
      const beforeLang = { ...calls };
      globalThis.location.search = '?lang=en'; handlers.get('languagechange')();
      assert.equal(node('wifi-saved-text').textContent, 'Remembered Wi-Fi: Home_IoT');
      assert.deepEqual(calls, beforeLang);
      globalThis.location.search = '?lang=' + targetLanguage; handlers.get('languagechange')();
      // Change password and submit: joins, saves updated password to HA, clears DOM password, never logs password.
      node('wifi-password').value = 'NewPassWord!99';
      await node('wifi-form').listeners.get('submit')({ preventDefault() {} });
      await pending;
      assert.equal(calls.wifiJoin, 1);
      assert.equal(globalThis.wifiJoinArgs[0].ssid, 'Home_IoT');
      assert.equal(globalThis.wifiJoinArgs[0].password, 'NewPassWord!99');
      assert.equal(calls.wifiSavedSave, 1);
      assert.equal(globalThis.wifiSavedArgs[0].password, 'NewPassWord!99');
      assert.equal(node('wifi-password').value, '', 'password input is cleared on exit');
      assert.equal(node('support-log').textContent.includes('SavedSecret123'), false, 'old password never reaches Details pane');
      assert.equal(node('support-log').textContent.includes('NewPassWord!99'), false, 'new password never reaches Details pane');
      assert.equal(node('step-done').hidden, false);
      assert.equal(node('open-setup').href, 'http://192.168.1.99:8888/setup');
      assert.equal(node('wifi-form').listeners.size, 0, 'form listeners cleaned up');
      process.exit(0);
    }
    if (scenario === 'wifi_s3_wrong_password_then_retry') {
      for (let i = 0; i < 8; i++) await tick();
      assert.equal(node('wifi-form-pane').hidden, false);
      node('wifi-password').value = 'WrongSecret!11';
      await node('wifi-form').listeners.get('submit')({ preventDefault() {} });
      assert.equal(calls.wifiJoin, 1);
      assert.equal(calls.wifiSavedSave, 0, 'wrong password is never saved');
      assert.equal(node('wifi-error').hidden, false);
      assert.equal(node('wifi-error').textContent, target.installer.wifiErrorWrongPassword.replace('{ssid}', 'Home_IoT'));
      assert.equal(node('wifi-password').value, '', 'wrong password is cleared for retry');
      assert.equal(node('support-log').textContent.includes('WrongSecret!11'), false);
      node('wifi-password').value = 'RightSecret!22';
      await node('wifi-form').listeners.get('submit')({ preventDefault() {} });
      await pending;
      assert.equal(calls.wifiJoin, 2);
      assert.equal(calls.wifiSavedSave, 1);
      assert.equal(node('support-log').textContent.includes('RightSecret!22'), false);
      assert.equal(node('step-done').hidden, false);
      process.exit(0);
    }
    if (scenario === 'wifi_s3_forget_and_panel_fallback') {
      for (let i = 0; i < 8; i++) await tick();
      assert.equal(node('wifi-saved-bar').hidden, false);
      await node('wifi-forget').listeners.get('click')();
      assert.equal(calls.wifiSavedClear, 1);
      assert.equal(node('wifi-saved-bar').hidden, true);
      assert.equal(node('wifi-password').value, '');
      // Manual entry on Android 11 joins without -h (so typed broadcast names still work).
      node('wifi-network').value = '__other__';
      node('wifi-network').listeners.get('change')();
      node('wifi-ssid').value = 'Manual_Net';
      node('wifi-security').value = 'wpa2';
      node('wifi-password').value = 'ManualPass123';
      globalThis.mockJoinHandler = async () => ({ status: 'failed', addressResult: null });
      await node('wifi-form').listeners.get('submit')({ preventDefault() {} });
      assert.equal(calls.wifiJoin, 1);
      assert.equal(globalThis.wifiJoinArgs[0].ssid, 'Manual_Net');
      assert.equal(globalThis.wifiJoinArgs[0].hidden, false, 'Android 11 manual entry never passes -h');
      assert.equal(node('wifi-error').hidden, false);
      assert.equal(node('wifi-error').textContent, target.installer.wifiErrorJoinFailed.replace('{ssid}', 'Manual_Net'));
      // Switch to Slice 2 on-panel walkthrough cleanly.
      node('wifi-use-panel').listeners.get('click')();
      for (let i = 0; i < 6; i++) await tick();
      assert.equal(node('wifi-form-pane').hidden, true);
      assert.equal(node('wifi-panel-pane').hidden, false);
      assert.equal(node('wifi-password').value, '', 'password cleared when leaving form for panel');
      assert.equal(calls.wifiOpen, 1);
      globalThis.wifiWaitResolve({ status: 'ready', address: '192.168.1.99', url: 'http://192.168.1.99:8888/setup' });
      await pending;
      assert.equal(node('step-done').hidden, false);
      process.exit(0);
    }
    if (scenario === 'wifi_s3_skip_during_join') {
      for (let i = 0; i < 8; i++) await tick();
      node('wifi-password').value = 'SecretDuringSkip9';
      const joining = node('wifi-form').listeners.get('submit')({ preventDefault() {} });
      await tick();
      assert.equal(calls.wifiJoin, 1);
      node('wifi-form-skip').listeners.get('click')();
      await joining;
      for (let i = 0; i < 8; i++) await tick();
      assert.equal(globalThis.wifiJoinSignal.aborted, true, 'skip aborts active join immediately');
      assert.equal(node('wifi-password').value, '', 'password cleared on skip');
      assert.equal(node('step-wifi').hidden, true, 'step-wifi hidden while completeSetup holds');
      assert.equal(node('step-progress').hidden, false, 'progress shown while completeSetup holds');
      assert.equal(node('support-log').textContent.includes('SecretDuringSkip9'), false);
      globalThis.settlementResolve({});
      await pending;
      assert.equal(node('step-done').hidden, false);
      assert.equal(node('done-text').textContent, target.installer.doneNoWifi);
      process.exit(0);
    }
    if (scenario === 'wifi_opener_closed' || scenario === 'wifi_s3_opener_closed') {
      // The Home Assistant tab closes: its last message never arrives, and no USB command is due that would notice.
      for (let i = 0; i < 8; i++) await tick();
      const controls = scenario === 'wifi_opener_closed' ? ['wifi-open', 'wifi-skip'] : ['wifi-form', 'wifi-form-skip'];
      if (scenario === 'wifi_opener_closed') {
        globalThis.silentReadMode = true;
        globalThis.firePollTimer();
        await tick();
        assert.equal(globalThis.silentProbeStarted, true, 'poll entered silent USB read');
      } else assert.equal(node('wifi-form-pane').hidden, false, 'the form waits for its owner');
      await new Promise(resolve => originalSetTimeout(resolve, 1500));
      assert.equal(node('step-wifi').hidden, false, 'an open Home Assistant tab keeps the step');
      for (const id of controls) assert.notEqual(node(id).listeners.size, 0);
      window.opener.closed = true;
      await Promise.race([pending, new Promise((_, reject) => originalSetTimeout(() => reject(new Error('the Wi-Fi step outlived the Home Assistant tab')), 1500))]);
      assert.equal(node('step-wifi').hidden, true);
      assert.equal(node('step-error').hidden, false);
      assert.equal(node('error-text').textContent, target.installer.handoffFailure);
      assert.equal(node('retry').hidden, true);
      assert.equal(calls.handover, 0);
      assert.equal(globalThis.settlementStarted, undefined);
      for (const id of controls) assert.equal(node(id).listeners.size, 0, id + ' listeners cleaned up');
      process.exit(0);
    }
    if (scenario === 'wifi_skip_reopen_race') {
      for (let i = 0; i < 8; i++) await tick();
      assert.equal(node('step-wifi').hidden, false);
      assert.equal(globalThis.shellCommands.length, 1);
      // Enter a silent USB read in waitForPanelAddress, hold Reopen WIFI_SETTINGS, then press Skip while completeSetup holds.
      globalThis.silentReadMode = true;
      globalThis.firePollTimer();
      await tick();
      assert.equal(globalThis.silentProbeStarted, true, 'poll entered silent USB read');
      const reopenPending = node('wifi-open').listeners.get('click')();
      await tick();
      assert.equal(globalThis.shellCommands.length, 2, 'Reopen issued WIFI_SETTINGS');
      assert.ok(globalThis.shellCommands[1].includes('WIFI_SETTINGS'));
      const skipStarted = performance.now();
      node('wifi-skip').listeners.get('click')();
      for (let i = 0; i < 8; i++) await tick();
      assert.ok(performance.now() - skipStarted < 250, 'Skip leaves silent USB poll immediately');
      assert.equal(node('step-wifi').hidden, true, 'Skip hides step-wifi while completeSetup is held');
      assert.equal(node('step-progress').hidden, false, 'Skip shows progress while completeSetup is held');
      assert.equal(globalThis.settlementStarted, true, 'completeSetup started without waiting on silent read');
      // Release held Reopen with empty response: fallback WIRELESS_SETTINGS must NOT be issued after Skip.
      globalThis.reopenHoldResolve('');
      await reopenPending;
      for (let i = 0; i < 6; i++) await tick();
      assert.equal(globalThis.shellCommands.length, 2, 'aborted Reopen never issues fallback WIRELESS_SETTINGS');
      assert.equal(globalThis.shellCommands.some(c => c.includes('WIRELESS_SETTINGS')), false);
      // Release held completeSetup: finishes cleanly on doneNoWifi.
      globalThis.settlementResolve({});
      await pending;
      assert.equal(node('step-done').hidden, false);
      assert.equal(node('done-text').textContent, target.installer.doneNoWifi);
      process.exit(0);
    }
    if (scenario.startsWith('wifi_')) {
      for (let i = 0; i < 6; i++) await tick();
      assert.equal(node('step-wifi').hidden, false, 'offline panel enters the Wi-Fi walkthrough step');
      assert.equal(node('journey').children.findIndex(item => item.attributes.has('aria-current')), 3);
      assert.equal(calls.wifiOpen, 1);
      assert.equal(calls.wifiWait, 1);
      const expectedWifiBody = scenario === 'wifi_manual_retry'
        ? target.installer.wifiManualBody : target.installer.wifiOpenedBody;
      assert.equal(node('wifi-text').textContent, expectedWifiBody);
      const wifiBefore = { ...calls };
      globalThis.location.search = '?lang=en'; handlers.get('languagechange')();
      assert.equal(node('wifi-text').textContent, scenario === 'wifi_manual_retry'
        ? ${JSON.stringify(FRONTEND_TRANSLATIONS.en.installer.wifiManualBody)}
        : ${JSON.stringify(FRONTEND_TRANSLATIONS.en.installer.wifiOpenedBody)});
      assert.deepEqual(calls, wifiBefore, 'switching language on step-wifi never replays settings open or poll');
      globalThis.location.search = '?lang=' + targetLanguage; handlers.get('languagechange')();
      if (scenario === 'wifi_manual_retry') {
        await node('wifi-open').listeners.get('click')();
        assert.equal(calls.wifiOpen, 2);
        assert.equal(node('wifi-text').textContent, target.installer.wifiOpenedBody);
        assert.ok(node('support-log').textContent.includes('WIRELESS_SETTINGS'));
      }
      if (scenario === 'wifi_disconnect') {
        portOptions.quarantine();
        await tick();
        assert.equal(globalThis.wifiWaitSignal.aborted, true, 'USB disconnect aborts the Wi-Fi poll immediately');
        globalThis.wifiWaitResolve({ status: 'ready', address: '192.168.1.99', url: 'http://192.168.1.99:8888/setup' });
        await pending;
        assert.equal(node('step-done').hidden, true);
        assert.equal(node('step-error').hidden, false);
        assert.equal(calls.handover, 0);
        assert.equal(navigations, 0);
        assert.equal(node('wifi-open').listeners.size, 0, 'step-wifi listeners are cleaned up on exit');
        assert.equal(node('wifi-skip').listeners.size, 0);
        process.exit(0);
      }
      if (scenario === 'wifi_skip' || scenario === 'wifi_skip_ipv6') {
        if (scenario === 'wifi_skip_ipv6') {
          globalThis.wifiWaitOptions.onProbe({ status: 'address_not_found', address: null, url: null });
        }
        node('wifi-skip').listeners.get('click')();
        assert.equal(globalThis.wifiWaitSignal.aborted, true, 'skipping aborts the Wi-Fi poll immediately');
        await pending;
        assert.equal(node('step-done').hidden, false);
        assert.equal(node('done-text').textContent, scenario === 'wifi_skip_ipv6'
          ? target.installer.doneManual : target.installer.doneNoWifi);
        assert.ok(node('support-log').textContent.includes('skipped'));
        assert.equal(node('wifi-open').listeners.size, 0);
        assert.equal(node('wifi-skip').listeners.size, 0);
        process.exit(0);
      }
      // wifi_joins and wifi_manual_retry: panel acquires an address and setup carries on in the same tab.
      globalThis.wifiWaitResolve({ status: 'ready', address: '192.168.1.99', url: 'http://192.168.1.99:8888/setup' });
      await pending;
      assert.equal(node('step-done').hidden, false);
      assert.equal(node('done-text').textContent, target.installer.doneOpening);
      assert.equal(node('open-setup').hidden, false);
      assert.equal(node('open-setup').href, 'http://192.168.1.99:8888/setup');
      assert.equal(calls.handover, 1);
      assert.equal(calls.networkAdb, 1);
      assert.equal(scheduled.includes(1200), true, 'same-tab handover schedules navigation to setup');
      assert.equal(node('wifi-open').listeners.size, 0);
      assert.equal(node('wifi-skip').listeners.size, 0);
      process.exit(0);
    }
    await pending;
    assert.equal(node('step-done').hidden, false);
    assert.equal(node('journey').children.findIndex(item => item.attributes.has('aria-current')), 3);
    const expectedDone = scenario === 'foreign' ? target.installer.doneAnotherHomeAssistant
      : scenario === 'no_network' ? target.installer.doneNoWifi : target.installer.doneManual;
    assert.equal(node('done-text').textContent, expectedDone);
    if (scenario === 'no_network') assert.ok(node('support-log').textContent.includes(target.support.setupNoNetwork));
    if (scenario === 'probe_failed') assert.ok(node('support-log').textContent.includes(target.support.setupProbeFailed));
    assert.ok(node('support-log').textContent.includes(target.support.setupHandover));
    assert.match(node('support-log').textContent, scenario === 'foreign' ? /handed_over/ : /RAW_OUTCOME/);
    const doneBefore = { ...calls };
    globalThis.location.search = '?lang=en'; handlers.get('popstate')();
    const expectedEnglishDone = scenario === 'foreign' ? FRONTEND_WARNING
      : scenario === 'no_network' ? ${JSON.stringify(FRONTEND_TRANSLATIONS.en.installer.doneNoWifi)}
      : 'Finish setting up on the panel’s screen.';
    assert.equal(node('done-text').textContent, expectedEnglishDone);
    if (scenario === 'foreign') {
      assert.match(node('done-text').textContent, /signed in to another Home Assistant/);
      assert.equal(node('open-setup').hidden, false);
      assert.equal(node('open-setup').href, 'http://192.168.1.20:8080/setup');
      assert.equal(scheduled.includes(1200), false, 'the warning is not replaced by scheduled navigation');
      assert.equal(navigations, 0);
    }
    assert.deepEqual(calls, doneBefore);
    const expectedWifi = scenario === 'no_network' ? 1 : 0;
    assert.deepEqual(calls, { chooser: 1, authenticate: 1, preview: 1, install: 1, handover: 1,
      wifiOpen: expectedWifi, wifiWait: expectedWifi, wifiScan: 0, wifiJoin: 0, wifiSavedGet: 0, wifiSavedSave: 0, wifiSavedClear: 0, networkAdb: 1 });
    // Closing USB after success is not a failure: the done screen stays.
    portOptions.quarantine();
    assert.equal(node('step-done').hidden, false);
    assert.equal(node('step-error').hidden, true);
    }
  `;
  execFileSync(process.execPath, ['--input-type=module'], { input: script, stdio: ['pipe', 'pipe', 'pipe'] });
}

for (const locale of ['de', 'cs', 'pt-BR']) {
  test(`${locale}: already-installed and set-aside guidance translates in the real bootstrap without another consent or install`, () => renderedJourney('adopt', locale));
  test(`${locale}: live copy progress, support framing and completion switch language without replaying any action`, () => renderedJourney('clean', locale));
  test(`${locale}: a live connection refusal keeps its recovery instruction and raw diagnostic when language changes`, () => renderedJourney('error', locale));
}

test('every admitted catalogue redraws consent, progress, completion and refusal without replaying actions', () => {
  for (const locale of Object.keys(FRONTEND_TRANSLATIONS).filter(locale => locale !== 'en')) {
    for (const scenario of ['adopt', 'clean', 'error']) renderedJourney(scenario, locale, true);
  }
});

for (const locale of ['de', 'nb', 'pt']) {
  test(`${locale}: a foreign-server completion translates with a setup link and switches back to English`, () => renderedJourney('foreign', locale, true));
}

for (const locale of ['de', 'cs', 'zh-Hans']) {
  test(`${locale}: a panel with no network opens Wi-Fi settings and carries on into setup once it gets an address`, () => {
    renderedJourney('wifi_joins', locale, true);
    renderedJourney('wifi_skip', locale, true);
    renderedJourney('probe_failed', locale, true);
  });
}

test('manual Wi-Fi fallback retries opening settings, IPv6-only skip uses manual wording, and USB disconnect aborts cleanly', () => {
  renderedJourney('wifi_manual_retry', 'de', true);
  renderedJourney('wifi_skip_ipv6', 'de', true);
  renderedJourney('wifi_disconnect', 'de', true);
});

test('a Home Assistant tab closed during the Wi-Fi step ends it within moments, with no handover', () => {
  renderedJourney('wifi_opener_closed', 'de', true);
  renderedJourney('wifi_s3_opener_closed', 'de', true);
});

test('skip leaves a silent USB poll immediately, shows progress during held settlement, and stops held Reopen fallback', () => {
  renderedJourney('wifi_skip_reopen_race', 'de', true);
});

test('Android 11+ Chrome Wi-Fi joins, saves credentials, handles wrong password retry, forgets, falls back cleanly, and never leaks passwords', () => {
  renderedJourney('wifi_s3_join_and_save', 'de', true);
  renderedJourney('wifi_s3_wrong_password_then_retry', 'de', true);
  renderedJourney('wifi_s3_forget_and_panel_fallback', 'de', true);
  renderedJourney('wifi_s3_android8_direct_fallback', 'de', true);
  renderedJourney('wifi_s3_connected_skips_all', 'de', true);
  renderedJourney('wifi_s3_skip_during_join', 'de', true);
  renderedJourney('wifi_s3_ethernet_during_failed_join', 'de', true);
});

test('a failed handoff stays visible after the transaction stops', () => renderedJourney('handoff_lost'));

test('an app Home Assistant could not supply for this panel sends the person back to Home Assistant', () => renderedJourney('renderer_refused'));

test('a panel that stops answering while the app is chosen keeps Try again', () => renderedJourney('renderer_timeout'));

test('an installed app that did not start asks for it to be opened, not for a new install', () => renderedJourney('launch_refused'));

test('an app found during the install offers Try again, which reconnects it', () => renderedJourney('target_installed'));

test('a USB chooser closed first and a Home Assistant page reloaded after it: Try again names the stop', () => {
  const main = new URL('../src/install-main.mjs', import.meta.url).href;
  const script = `
    import assert from 'node:assert/strict';
    import { registerHooks } from 'node:module';
    const elements = new Map();
    const node = id => {
      if (!elements.has(id)) elements.set(id, { hidden: false, dataset: {}, style: {}, textContent: '',
        listeners: new Map(), addEventListener(type, fn) { this.listeners.set(type, fn); },
        querySelector() { return node(id + ':child'); }, setAttribute() {}, replaceChildren() {} });
      return elements.get(id);
    };
    globalThis.document = { documentElement: {}, getElementById: node, querySelectorAll: () => [], createElement: () => ({ setAttribute() {} }) };
    globalThis.location = { search: '?lang=en&renderer=1' };
    const nonce = '0'.repeat(32), listeners = new Set();
    let reloads = 0;
    const opener = { closed: false, postMessage() {} };
    globalThis.window = { isSecureContext: true, opener, crypto,
      location: { search: '?lang=en&renderer=1', hash: '#ha_origin=http%3A%2F%2Fha.local%3A8123&nonce=' + nonce + '&rc=', reload() { reloads++; } },
      addEventListener(type, fn) { if (type === 'message') listeners.add(fn); }, removeEventListener(type, fn) { listeners.delete(fn); } };
    Object.defineProperty(globalThis, 'navigator', { value: { locks: {}, usb: {} }, configurable: true });
    globalThis.indexedDB = {};
    // Only the browser's chooser and the signature check are stood in for.
    const stubs = {
      '@yume-chan/adb-daemon-webusb': 'export class AdbDaemonWebUsbDevice { static DeviceBusyError = class extends Error {}; } export class AdbDaemonWebUsbDeviceManager { async requestDevice() { throw new DOMException("No device selected.", "NotFoundError"); } }',
      'usb-bounds.mjs': 'export const boundedUsb = value => value;',
      'apk-verifier.mjs': 'export const verifyApkBundle = async () => ({ descriptor: { versionName: "1.2.3", versionCode: 42 } });',
    };
    registerHooks({
      resolve(specifier, context, next) { return Object.hasOwn(stubs, specifier) ? { url: 'stub:' + specifier, shortCircuit: true } : next(specifier, context); },
      load(url, context, next) {
        const name = url.startsWith('stub:') ? url.slice(5) : url.split('/').at(-1);
        return Object.hasOwn(stubs, name) ? { format: 'module', source: stubs[name], shortCircuit: true } : next(url, context);
      },
    });
    await import(${JSON.stringify(main)});
    const settle = async () => { for (let i = 0; i < 5; i++) await new Promise(done => setImmediate(done)); };
    const send = (data, source) => { for (const fn of [...listeners]) fn({ source, origin: 'http://ha.local:8123', data: { nonce, ...data } }); };
    const bytes = new Uint8Array(1);
    send({ type: 'ha-paneld/usb-bundle', apk: new Blob(['x']), bundle: { tag: 'v1.2.3', checksum: bytes, checksumSignature: bytes, descriptor: bytes, descriptorSignature: bytes } }, opener);
    await settle();
    assert.equal(node('step-connect').hidden, false);
    await node('connect').listeners.get('click')();
    await settle();
    assert.equal(node('step-error').hidden, false);
    assert.notEqual(node('retry').hidden, true, 'closing the chooser is an ordinary error');
    send({ type: 'ha-paneld/usb-stopped', code: 'cancelled' }, null);
    node('retry').listeners.get('click')();
    assert.equal(reloads, 0);
    assert.equal(node('error-text').textContent, ${JSON.stringify(FRONTEND_TRANSLATIONS.en.installer.handoffStopped)});
    assert.equal(node('retry').hidden, true);
    process.exit(0);
  `;
  execFileSync(process.execPath, ['--input-type=module', '-e', script], { stdio: 'pipe' });
});

for (const scenario of ['stopped_choosing', 'stopped_admission', 'stopped_retry'])
  test(`a Home Assistant tab that stopped after delivery is named, never offered a reload: ${scenario}`, () => renderedJourney(scenario));

test('losing USB while display settlement is pending cannot mark finished or open setup', () => renderedJourney('settlement_interrupted'));

// The cable timer bounds a silent cable, not the person: it starts once the
// panel has allowed this computer, never while the chooser or Allow prompt waits.
// The Allow instruction is shown only to a panel still asking after a moment:
// one that trusts this computer, or never asks, answers at once.
function cableTimer(leg) {
  const main = new URL('../src/install-main.mjs', import.meta.url).href;
  const script = `
    import assert from 'node:assert/strict';
    import { registerHooks } from 'node:module';
    const leg = ${JSON.stringify(leg)};
    const elements = new Map(), handlers = new Map();
    const node = id => {
      if (!elements.has(id)) elements.set(id, { hidden: false, dataset: {}, style: {}, textContent: '', attributes: new Map(), children: [],
        listeners: new Map(), addEventListener(type, fn) { this.listeners.set(type, fn); },
        querySelector() { return node(id + ':child'); }, setAttribute(name, value) { this.attributes.set(name, value); }, replaceChildren(...children) { this.children = children; } });
      return elements.get(id);
    };
    globalThis.document = { documentElement: {}, getElementById: node, querySelectorAll: () => [], createElement: () => ({ attributes: new Map(), setAttribute(name, value) { this.attributes.set(name, value); } }) };
    globalThis.location = { search: '?lang=en' };
    const cable = [];
    const originalSetTimeout = globalThis.setTimeout, originalClearTimeout = globalThis.clearTimeout;
    const prompt = [];
    globalThis.setTimeout = (fn, ms, ...args) => {
      const held = ms === 45000 ? cable : ms === 1500 ? prompt : null;
      if (!held) return originalSetTimeout(fn, ms, ...args);
      const timer = { fn, cleared: false }; held.push(timer); return timer;
    };
    globalThis.clearTimeout = timer => { if (cable.includes(timer) || prompt.includes(timer)) timer.cleared = true; else originalClearTimeout(timer); };
    let allowHidden = true, allowShown = false;
    Object.defineProperty(node('step-allow'), 'hidden', { get: () => allowHidden, set: value => { allowHidden = value; if (!value) allowShown = true; } });
    globalThis.window = { isSecureContext: true, opener: { closed: false }, location: { hash: '#handoff', reload() {}, assign() {} },
      addEventListener(name, fn) { handlers.set(name, fn); } };
    Object.defineProperty(globalThis, 'navigator', { value: { locks: {}, usb: {} }, configurable: true });
    globalThis.indexedDB = {};
    globalThis.calls = { authenticate: 0, preview: 0 };
    let allow = () => {};
    globalThis.authenticated = leg !== 'silent' ? new Promise(resolve => { allow = resolve; }) : Promise.resolve({});
    const stubs = {
      '@yume-chan/adb': 'export class Adb { disconnected = new Promise(() => {}); close() {} }; export const AdbDaemonTransport = { authenticate: () => { globalThis.calls.authenticate++; return globalThis.authenticated; } };',
      '@yume-chan/adb-credential-web': 'export default class Store {}',
      '@yume-chan/adb-daemon-webusb': 'export class AdbDaemonWebUsbDevice { static DeviceBusyError = class extends Error {}; } export class AdbDaemonWebUsbDeviceManager { requestDevice() { return Promise.resolve({ raw: { close() {} }, serial: "panel", connect: async () => ({}) }); } }',
      'usb-bounds.mjs': 'export const boundedUsb = value => value;',
      'session-target.mjs': leg === 'allow' ? 'export const inspectSessionTarget = async () => ({ serial: "panel" });' : 'export const inspectSessionTarget = () => new Promise(() => {});',
      'job-store.mjs': 'export const openJobStore = async () => ({ close() {} });',
      'usb-transaction-ports.mjs': 'export function createUsbTransactionPorts() { return { appPort: () => 8888 }; }',
      'install-controller.mjs': 'export function createInstallController() { return { preview: async () => { globalThis.calls.preview++; return { receipt: null, adopt: false, discarded: null }; } }; }',
      'release-handoff.mjs': 'export const requestPanelAssistantKey = async () => null; export const requestWebViewAdmission = async () => ({ admitted: true, reason: null }); export const requestWebViewMirror = async () => ({ mirrored: false, revision: 0, panel_id: null }); export const requestSavedWifi = async () => ({ supported: false, saved: null }); export const saveSavedWifi = async () => false; export const clearSavedWifi = async () => false; export const handoffOptions = () => ({}); export const receiveReleaseHandoff = () => ({ cancel() {}, completion: Promise.resolve({ release: { descriptor: { versionName: "1.2.3", versionCode: 42 } }, authenticate: async () => ({}) }) }); export const requestSetupHandover = async () => {}; export const handOverThenOpen = async () => {};',
      'panel-address.mjs': 'export const readSetupAddress = async () => ({ status: "address_not_found", address: null, url: null });',
      'panel-assistant-adb.mjs': 'export const panelAssistantKeyAuthenticator = () => {}; export const ensureNetworkAdb = async () => "already_on";',
    };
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
    const expire = () => { for (const timer of cable) if (!timer.cleared) timer.fn(); };
    const promptDue = () => { for (const timer of prompt) if (!timer.cleared) timer.fn(); };
    const timeout = 'The panel took too long to answer. Check the cable is firmly in, wake the panel’s screen and answer any question it is showing. If Panel Assistant is already installed on the panel, open it there. Then press Try again.';
    await import(${JSON.stringify(main)});
    await tick();
    const clicked = node('connect').listeners.get('click')();
    for (let i = 0; i < 5; i++) await tick();
    assert.equal(calls.authenticate, 1);
    if (leg === 'stopped') {
      // The window closes while the panel is still asking; the error stays on screen.
      handlers.get('pagehide')();
      promptDue();
      assert.equal(node('step-error').hidden, false);
      assert.equal(allowShown, false, 'a stopped session is never told to tap Allow');
      process.exit(0);
    }
    if (leg === 'allow') {
      assert.equal(allowShown, false, 'nothing tells the person to tap Allow before the panel has had a moment');
      assert.equal(node('step-checking').hidden, false);
      promptDue();
      assert.equal(node('step-allow').hidden, false, 'a panel still asking gets the Allow instruction');
    } else {
      promptDue();
      assert.equal(allowShown, false, 'a panel that answered at once is never told to tap Allow');
      assert.equal(node('step-checking').hidden, false);
    }
    expire();
    if (leg === 'allow') {
      assert.equal(node('step-error').hidden, true, 'waiting for Allow is not a cable timeout');
      assert.notEqual(node('error-text').textContent, timeout);
      assert.equal(node('step-allow').hidden, false);
      allow({});
      await clicked;
      assert.equal(calls.preview, 1);
      assert.equal(node('step-confirm').hidden, false);
    } else {
      assert.equal(node('error-text').textContent, timeout, 'a panel that allowed and then went silent still times out');
      assert.equal(node('step-error').hidden, false);
    }
    process.exit(0);
  `;
  execFileSync(process.execPath, ['--input-type=module'], { input: script, stdio: ['pipe', 'pipe', 'pipe'] });
}

test('a panel that waits for Allow is asked for it, and the cable timer waits too', () => cableTimer('allow'));
test('a panel that answers at once is never asked for Allow, and still times out if it goes silent', () => cableTimer('silent'));
test('a session stopped while the panel is still asking never shows the Allow instruction', () => cableTimer('stopped'));
