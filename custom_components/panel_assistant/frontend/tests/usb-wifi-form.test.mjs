import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { joinPanelWifiNetwork } from '../src/panel-wifi.mjs';

const nonce = 'c'.repeat(32);
const framedSections = (prefix, pairs) => [
  `HAPANELD_${prefix}_BEGIN:${nonce}`,
  ...pairs.flatMap(([name, lines, status = 0]) => [
    `HAPANELD_${prefix}_${name}_BEGIN:${nonce}`,
    ...lines,
    `HAPANELD_${prefix}_${name}_END:${nonce}:${status}`,
  ]),
  `HAPANELD_${prefix}_END:${nonce}`,
].join('\n') + '\n';

function runMountedWifiScenario(scenario) {
  const main = new URL('../src/install-main.mjs', import.meta.url).href;
  const script = `
    import assert from 'node:assert/strict';
    import { registerHooks } from 'node:module';

    const scenario = ${JSON.stringify(scenario)};
    const elements = new Map();
    const node = id => {
      if (!elements.has(id)) {
        elements.set(id, {
          hidden: false, disabled: false, value: '',
          type: id === 'wifi-password' ? 'password' : '',
          dataset: {}, style: {}, textContent: '',
          attributes: new Map(), children: [], listeners: new Map(),
          focus() { this.focused = true; },
          addEventListener(type, fn) { this.listeners.set(type, fn); },
          removeEventListener(type, fn) { if (this.listeners.get(type) === fn) this.listeners.delete(type); },
          querySelector() { return node(id + ':child'); },
          setAttribute(name, value) { this.attributes.set(name, value); },
          replaceChildren(...children) { this.children = children; },
        });
      }
      return elements.get(id);
    };
    globalThis.document = {
      documentElement: {},
      getElementById: node,
      querySelectorAll: () => [],
      createElement: tag => ({
        tag, value: '', textContent: '', attributes: new Map(),
        setAttribute(name, value) { this.attributes.set(name, value); },
      }),
    };
    globalThis.location = { search: '?lang=en' };
    globalThis.window = {
      isSecureContext: true,
      opener: { closed: false },
      location: { hash: '#handoff', reload() {}, assign() {} },
      addEventListener() {},
    };
    Object.defineProperty(globalThis, 'navigator', { value: { locks: {}, usb: {} }, configurable: true });
    globalThis.indexedDB = {};

    const calls = { handover: 0, wifiSavedSave: 0, networkAdb: 0 };
    const savedArgs = [];
    const shellCommands = [];
    const httpRequests = [];
    const isAndroid8 = scenario === 'android8_loopback_join' || scenario === 'android8_old_apk_fallback';
    globalThis.calls = calls;
    globalThis.savedArgs = savedArgs;
    globalThis.mockSavedWifi = (scenario === 'refresh_with_saved_network' || scenario === 'refresh_saved_security_change')
      ? { supported: true, saved: { ssid: 'Home_IoT', security: 'wpa2', password: 'SavedSecret123' } }
      : { supported: true, saved: null };

    let addrReads = 0;
    let listCalls = 0;
    let scanCalls = 0;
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

    const httpReply = (status, body) => {
      const payload = JSON.stringify(body);
      const bytes = new TextEncoder().encode(payload);
      return 'HTTP/1.1 ' + status + ' OK\\r\\nContent-Type: application/json\\r\\nCache-Control: no-store\\r\\nContent-Length: ' + bytes.length + '\\r\\n\\r\\n' + payload;
    };

    globalThis.mockSocket = async service => {
      if (service === 'tcp:8888\\0') {
        const written = [];
        let respond;
        const ready = new Promise(resolve => { respond = resolve; });
        return {
          writable: new WritableStream({
            write(chunk) {
              written.push(new TextDecoder().decode(chunk));
              const raw = written.join('');
              const split = raw.indexOf('\\r\\n\\r\\n');
              if (split < 0) return;
              const head = raw.slice(0, split);
              const [method, path] = head.split('\\r\\n')[0].split(' ');
              const cl = /Content-Length:\\s*(\\d+)/i.exec(head);
              const need = cl ? Number(cl[1]) : 0;
              const bodyText = raw.slice(split + 4);
              if (new TextEncoder().encode(bodyText).length < need) return;
              const parsed = bodyText ? JSON.parse(bodyText) : null;
              httpRequests.push({ method, path, body: parsed });
              if (scenario === 'android8_old_apk_fallback') {
                respond(httpReply(404, { error: 'not_found' }));
                return;
              }
              if (method === 'GET' && path === '/api/v1/wifi/status') {
                respond(httpReply(200, { supported: true, sdk: 27, securities: ['open', 'wpa2'], hidden_supported: true }));
              } else if (method === 'POST' && path === '/api/v1/wifi/scan') {
                respond(httpReply(200, {
                  ok: true,
                  scan_restricted: false,
                  networks: [
                    { ssid: 'Home_WPA3', rssi: -45, security: 'wpa3' },
                    { ssid: 'Home_IoT', rssi: -52, security: 'wpa2' },
                  ],
                }));
              } else if (method === 'POST' && path === '/api/v1/wifi/join') {
                if (parsed.security === 'wpa3') {
                  respond(httpReply(400, { error: 'unsupported_security' }));
                } else {
                  respond(httpReply(200, { ok: true, status: 'initiated', net_id: 4, added: true }));
                }
              } else if (method === 'GET' && path === '/api/v1/wifi/status?net_id=4') {
                respond(httpReply(200, {
                  supported: true, sdk: 27, wifi_enabled: true, connected: true,
                  connected_ssid: null, connected_net_id: 4, supplicant_state: 'COMPLETED', wrong_password: false,
                }));
              } else {
                respond(httpReply(404, { error: 'not_found' }));
              }
            },
          }),
          close: async () => {},
          readable: new ReadableStream({
            async start(c) { c.enqueue(new TextEncoder().encode(await ready)); c.close(); },
          }),
        };
      }
      const command = service.slice('shell:'.length);
      shellCommands.push(command);
      const m = /HAPANELD_([A-Z]+)_BEGIN:([0-9a-f]{32})/.exec(command);
      const prefix = m?.[1] ?? '';
      const n = m?.[2] ?? '';
      if (prefix === 'WIFISET') {
        return encode(frame('WIFISET', n, [
          ['ENABLE', [], 0],
          ['START', ['Starting: Intent { act=android.settings.WIFI_SETTINGS }'], 0],
        ]));
      }
      if (prefix === 'ADDR') {
        addrReads++;
        if (addrReads === 1) return encode(frame('ADDR', n, [['IPV4', [], 0], ['IPV6', [], 0]]));
        const ip = scenario === 'status_read_failure_after_join' ? '192.168.1.70'
          : scenario === 'android8_loopback_join' ? '192.168.1.81' : '192.168.1.60';
        return encode(frame('ADDR', n, [
          ['IPV4', ['2: wlan0    inet ' + ip + '/24 brd 192.168.1.255 scope global wlan0'], 0],
          ['IPV6', [], 0],
        ]));
      }
      if (prefix === 'WIFISCAN') {
        scanCalls++;
        const scanLines = (() => {
          if (scenario === 'refresh_selection_and_password') {
            if (scanCalls === 1 || scanCalls === 2) return [
              '  1c:0b:8b:b8:0b:01  2437  -40  1.2  First_Net  [WPA2-PSK-CCMP][ESS]',
              '  1c:0b:8b:b8:0b:02  2437  -50  1.2  Second_Net  [WPA2-PSK-CCMP][ESS]',
            ];
            if (scanCalls === 3) return [
              '  1c:0b:8b:b8:0b:02  2437  -38  1.2  Second_Net  [WPA2-PSK-CCMP][ESS]',
              '  1c:0b:8b:b8:0b:01  2437  -45  1.2  First_Net  [WPA2-PSK-CCMP][ESS]',
            ];
            if (scanCalls === 4) return [
              '  1c:0b:8b:b8:0b:01  2437  -40  1.2  First_Net  [WPA2-PSK-CCMP][ESS]',
              '  1c:0b:8b:b8:0b:02  2437  -48  1.2  Second_Net  [RSN-SAE-CCMP][ESS]',
            ];
            return ['  1c:0b:8b:b8:0b:03  2437  -42  1.2  Third_Net  [WPA2-PSK-CCMP][ESS]'];
          }
          if (scenario === 'refresh_with_saved_network') {
            if (scanCalls === 1) return [
              '  1c:0b:8b:b8:0b:01  2437  -40  1.2  Home_IoT  [WPA2-PSK-CCMP][ESS]',
              '  1c:0b:8b:b8:0b:02  2437  -50  1.2  Second_Net  [WPA2-PSK-CCMP][ESS]',
            ];
            if (scanCalls === 2 || scanCalls === 3) return [
              '  1c:0b:8b:b8:0b:02  2437  -38  1.2  Second_Net  [WPA2-PSK-CCMP][ESS]',
              '  1c:0b:8b:b8:0b:01  2437  -45  1.2  Home_IoT  [WPA2-PSK-CCMP][ESS]',
            ];
            return ['  1c:0b:8b:b8:0b:01  2437  -42  1.2  Home_IoT  [WPA2-PSK-CCMP][ESS]'];
          }
          if (scenario === 'refresh_saved_security_change') {
            if (scanCalls === 1) return [
              '  1c:0b:8b:b8:0b:01  2437  -40  1.2  Home_IoT  [WPA2-PSK-CCMP][ESS]',
            ];
            return [
              '  1c:0b:8b:b8:0b:01  2437  -40  1.2  Home_IoT  [RSN-SAE-CCMP][ESS]',
            ];
          }
          return ['  1c:0b:8b:b8:0b:02  2437  -42  1.2  Home_IoT  [WPA2-PSK-CCMP][ESS]'];
        })();
        return encode(frame('WIFISCAN', n, [['ENABLE', [], 0], ['SCAN', scanLines, 0]]));
      }
      if (prefix === 'WIFILIST') {
        listCalls++;
        const addedName = scenario === 'refresh_selection_and_password' ? 'Manual_SSID' : 'Home_IoT';
        return encode(frame('WIFILIST', n, [['LIST', listCalls === 1
          ? ['0  Existing  wpa2']
          : ['0  Existing  wpa2', '4  ' + addedName + '  wpa2'], 0]]));
      }
      if (prefix === 'WIFICONN') {
        return encode(frame('WIFICONN', n, [['ENABLE', [], 0], ['CONNECT', ['Connection initiated '], 0]]));
      }
      if (prefix === 'WIFISTAT') {
        if (scenario === 'status_read_failure_after_join') {
          return encode(frame('WIFISTAT', n, [['STATUS', [], 255], ['CONFIG', [], 0]]));
        }
        const joinedSsid = scenario === 'refresh_selection_and_password' ? 'Manual_SSID' : 'Home_IoT';
        return encode(frame('WIFISTAT', n, [
          ['STATUS', ['Wifi is enabled', 'Wifi is connected to "' + joinedSsid + '"', 'Supplicant state: COMPLETED'], 0],
          ['CONFIG', ['ID: 4 SSID: "' + joinedSsid + '"', ' NetworkSelectionStatus NETWORK_SELECTION_ENABLED'], 0],
        ]));
      }
      if (prefix === 'WIFIFORG') {
        return encode(frame('WIFIFORG', n, [['FORGET', [], 0]]));
      }
      throw new Error('unexpected command: ' + prefix);
    };

    const stubs = {
      '@yume-chan/adb': 'export const AdbCommand = {}; export class AdbTcpIpService {}; export class Adb { disconnected = new Promise(() => {}); close() {} createSocket(service) { return globalThis.mockSocket(service); } }; export const AdbDaemonTransport = { authenticate: async () => ({}) };',
      '@yume-chan/adb-credential-web': 'export default class Store {}',
      '@yume-chan/adb-daemon-webusb': 'export class AdbDaemonWebUsbDevice { static DeviceBusyError = class extends Error {}; } export class AdbDaemonWebUsbDeviceManager { constructor() {} requestDevice() { return Promise.resolve({ raw: { close() {} }, serial: "panel", connect: async () => ({}) }); } }',
      'usb-bounds.mjs': 'export const boundedUsb = value => value;',
      'session-target.mjs': 'export const inspectSessionTarget = async () => ({ serial: "panel", androidSdk: ' + (isAndroid8 ? 27 : 34) + ' });',
      'job-store.mjs': 'export const openJobStore = async () => ({ close() {} });',
      'usb-transaction-ports.mjs': 'export function createUsbTransactionPorts() { return { appPort: () => 8888 }; }',
      'install-controller.mjs': 'export function createInstallController() { return { preview: async () => ({ receipt: null, adopt: false, discarded: null }), install: async () => ({ receipt: { id: "b".repeat(32) }, permissions: {} }), completeSetup: async () => ({}) }; }',
      'webview.mjs': 'export const provisionUsbWebView = async () => "deferred";',
      'release-handoff.mjs': 'export const handoffOptions = () => ({}); export const requestPanelAssistantKey = async () => null; export const requestWebViewAdmission = async () => ({ admitted: true, reason: null }); export const requestWebViewMirror = async () => ({ mirrored: false, revision: 0, panel_id: null }); export const requestSavedWifi = async () => globalThis.mockSavedWifi; export const saveSavedWifi = async opts => { globalThis.calls.wifiSavedSave++; globalThis.savedArgs.push(opts); return true; }; export const clearSavedWifi = async () => true; export const receiveReleaseHandoff = () => ({ cancel() {}, completion: Promise.resolve({ release: { descriptor: { versionName: "1.2.3", versionCode: 42 } }, authenticate: async () => ({}) }) }); export const requestSetupHandover = async () => {}; export const handOverThenOpen = async (url, options) => { globalThis.calls.handover++; await options.beforeOpen(); options.open(url); };',
      'panel-assistant-adb.mjs': 'export const panelAssistantKeyAuthenticator = () => {}; export const ensureNetworkAdb = async () => { globalThis.calls.networkAdb++; return "already_on"; };',
    };

    registerHooks({
      resolve(specifier, context, next) {
        return Object.hasOwn(stubs, specifier) ? { url: 'stub:' + specifier, shortCircuit: true } : next(specifier, context);
      },
      load(url, context, next) {
        const name = url.startsWith('stub:') ? url.slice(5) : url.split('/').at(-1);
        return Object.hasOwn(stubs, name) ? { format: 'module', source: stubs[name], shortCircuit: true } : next(url, context);
      },
    });

    await import(${JSON.stringify(main)});
    const tick = () => new Promise(resolve => setImmediate(resolve));
    await tick(); await tick();
    await node('connect').listeners.get('click')();
    const pending = node('install').listeners.get('click')();
    for (let i = 0; i < 12; i++) await tick();
    if (scenario === 'android8_old_apk_fallback') {
      assert.equal(node('wifi-form-pane').hidden, true, 'older APK returning 404 must leave form pane hidden');
      assert.equal(node('wifi-panel-pane').hidden, false, 'older APK returning 404 must fall back to on-panel settings pane');
      assert.equal(httpRequests.some(r => r.path === '/api/v1/wifi/scan'), true);
      node('wifi-skip').listeners.get('click')();
      await pending;
      process.exit(0);
    }
    assert.equal(node('wifi-form-pane').hidden, false);

    if (scenario === 'android8_loopback_join') {
      assert.equal(node('wifi-network').value, 'net:0');
      // Try WPA3 first on Android 8 -> app refuses unsupported_security and form shows wifiErrorUnsupported.
      node('wifi-password').value = 'Android8Wpa3Pass!';
      await node('wifi-form').listeners.get('submit')({ preventDefault() {} });
      assert.equal(node('wifi-error').hidden, false, 'unsupported WPA3 on Android 8 must show error');
      // Switch to WPA2 Home_IoT and join cleanly over loopback tcp:8888.
      node('wifi-network').value = 'net:1';
      node('wifi-network').listeners.get('change')();
      node('wifi-password').value = 'Android8Secret!99';
      await node('wifi-form').listeners.get('submit')({ preventDefault() {} });
      await pending;
      assert.equal(node('wifi-password').value, '', 'password cleared on exit');
      assert.equal(node('open-setup').href, 'http://192.168.1.81:8888/setup');
      assert.equal(calls.handover, 1);
      assert.equal(calls.wifiSavedSave, 1);
      assert.equal(shellCommands.some(c => c.includes('Android8Secret!99')), false, 'password must never enter ADB shell');
      assert.equal(node('support-log').textContent.includes('Android8Secret!99'), false);
      assert.equal(node('support-log').textContent.includes('Android8Wpa3Pass!'), false);
      process.exit(0);
    }

    if (scenario === 'status_read_failure_after_join') {
      node('wifi-password').value = 'FreshWifiPass!77';
      await node('wifi-form').listeners.get('submit')({ preventDefault() {} });
      await pending;
      assert.equal(calls.wifiSavedSave, 0, 'inconclusive status read must never save unverified credentials');
      assert.equal(shellCommands.some(c => c.includes('forget-network')), false, 'inconclusive status read must preserve newly added working Wi-Fi');
      assert.equal(node('wifi-password').value, '', 'password cleared on exit');
      assert.equal(node('step-done').hidden, false, 'handover finishes with the ready Wi-Fi address');
      assert.equal(node('open-setup').href, 'http://192.168.1.70:8888/setup');
      assert.equal(calls.handover, 1);
      assert.equal(node('support-log').textContent.includes('FreshWifiPass!77'), false);
      process.exit(0);
    }

    if (scenario === 'refresh_selection_and_password') {
      assert.equal(node('wifi-network').value, 'net:0');
      node('wifi-network').value = 'net:1';
      node('wifi-network').listeners.get('change')();
      node('wifi-password').value = 'SecondSecret!99';
      // Refresh 1: same order -> Second_Net stays selected at net:1 with its password kept.
      await node('wifi-refresh').listeners.get('click')();
      assert.equal(node('wifi-network').value, 'net:1');
      assert.ok(node('wifi-network').children[1].textContent.includes('Second_Net'));
      assert.equal(node('wifi-password').value, 'SecondSecret!99', 'same-order refresh keeps second network selected with its password');
      // Refresh 2: Second_Net moves to net:0 with same SSID and security -> stays selected, password kept.
      await node('wifi-refresh').listeners.get('click')();
      assert.equal(node('wifi-network').value, 'net:0');
      assert.ok(node('wifi-network').children[0].textContent.includes('Second_Net'));
      assert.equal(node('wifi-password').value, 'SecondSecret!99', 'reordered refresh with same SSID and security keeps typed password');
      // Refresh 3: Second_Net changes security from wpa2 to wpa3 -> selection falls back and password is cleared.
      await node('wifi-refresh').listeners.get('click')();
      assert.equal(node('wifi-network').value, 'net:0');
      assert.ok(node('wifi-network').children[0].textContent.includes('First_Net'));
      assert.equal(node('wifi-password').value, '', 'security change on refresh must clear previous network password');
      // Type password for First_Net, then Refresh 4 where First_Net disappears -> password cleared.
      node('wifi-password').value = 'FirstSecret!11';
      await node('wifi-refresh').listeners.get('click')();
      assert.equal(node('wifi-network').value, 'net:0');
      assert.ok(node('wifi-network').children[0].textContent.includes('Third_Net'));
      assert.equal(node('wifi-password').value, '', 'vanished network on refresh must clear previous network password');
      // Manual entry stays selected with its SSID and password across Refresh 5.
      node('wifi-network').value = '__other__';
      node('wifi-network').listeners.get('change')();
      node('wifi-ssid').value = 'Manual_SSID';
      node('wifi-security').value = 'wpa2';
      node('wifi-password').value = 'ManualSecret!22';
      await node('wifi-refresh').listeners.get('click')();
      assert.equal(node('wifi-network').value, '__other__');
      assert.equal(node('wifi-ssid').value, 'Manual_SSID');
      assert.equal(node('wifi-password').value, 'ManualSecret!22');
      await node('wifi-form').listeners.get('submit')({ preventDefault() {} });
      await pending;
      assert.equal(calls.wifiSavedSave, 1);
      assert.equal(savedArgs[0].ssid, 'Manual_SSID');
      assert.equal(node('support-log').textContent.includes('SecondSecret!99'), false);
      assert.equal(node('support-log').textContent.includes('FirstSecret!11'), false);
      assert.equal(node('support-log').textContent.includes('ManualSecret!22'), false);
      process.exit(0);
    }

    if (scenario === 'refresh_with_saved_network') {
      assert.equal(node('wifi-network').value, 'net:0');
      assert.equal(node('wifi-password').value, 'SavedSecret123');
      // Refresh 1: Home_IoT moves to net:1 -> unchanged selection keeps Home_IoT and its password.
      await node('wifi-refresh').listeners.get('click')();
      assert.equal(node('wifi-network').value, 'net:1');
      assert.ok(node('wifi-network').children[1].textContent.includes('Home_IoT'));
      assert.equal(node('wifi-password').value, 'SavedSecret123');
      // Switch to Second_Net, type its password, Refresh 2 -> stays on Second_Net with its password.
      node('wifi-network').value = 'net:0';
      node('wifi-network').listeners.get('change')();
      assert.equal(node('wifi-password').value, '');
      node('wifi-password').value = 'OtherSecret!88';
      await node('wifi-refresh').listeners.get('click')();
      assert.equal(node('wifi-network').value, 'net:0');
      assert.ok(node('wifi-network').children[0].textContent.includes('Second_Net'));
      assert.equal(node('wifi-password').value, 'OtherSecret!88');
      // Refresh 3: Second_Net vanishes -> clears OtherSecret!88 and falls back to saved Home_IoT.
      await node('wifi-refresh').listeners.get('click')();
      assert.equal(node('wifi-network').value, 'net:0');
      assert.ok(node('wifi-network').children[0].textContent.includes('Home_IoT'));
      assert.equal(node('wifi-password').value, 'SavedSecret123');
      await node('wifi-form').listeners.get('submit')({ preventDefault() {} });
      await pending;
      assert.equal(node('support-log').textContent.includes('OtherSecret!88'), false);
      assert.equal(node('support-log').textContent.includes('SavedSecret123'), false);
      process.exit(0);
    }

    if (scenario === 'refresh_saved_security_change') {
      assert.equal(node('wifi-network').value, 'net:0');
      assert.equal(node('wifi-password').value, 'SavedSecret123');
      // Refresh changes saved Home_IoT from WPA2 to WPA3: password must stay cleared, never refilled by SSID alone.
      await node('wifi-refresh').listeners.get('click')();
      assert.equal(node('wifi-network').value, 'net:0');
      assert.equal(node('wifi-password').value, '', 'saved WPA2 password must not refill when Home_IoT changes to WPA3');
      // Pressing Connect without typing a new password must be rejected locally and never send SavedSecret123.
      await node('wifi-form').listeners.get('submit')({ preventDefault() {} });
      assert.equal(shellCommands.some(c => c.includes('connect-network')), false, 'Connect must not send old saved password after security change');
      assert.equal(node('wifi-error').hidden, false);
      // Typing a fresh WPA3 password joins cleanly and saves the updated credentials.
      node('wifi-password').value = 'FreshWpa3Pass!99';
      await node('wifi-form').listeners.get('submit')({ preventDefault() {} });
      await pending;
      assert.equal(shellCommands.some(c => c.includes("connect-network 'Home_IoT' wpa3 'FreshWpa3Pass!99'")), true);
      assert.equal(calls.wifiSavedSave, 1);
      assert.equal(savedArgs[0].security, 'wpa3');
      assert.equal(node('support-log').textContent.includes('SavedSecret123'), false);
      assert.equal(node('support-log').textContent.includes('FreshWpa3Pass!99'), false);
      process.exit(0);
    }
  `;
  execFileSync(process.execPath, ['--input-type=module'], {
    cwd: new URL('..', import.meta.url),
    input: script,
    stdio: 'pipe',
  });
}

test('mounted USB Wi-Fi form preserves selection by SSID and security on refresh and clears password on change', () => {
  runMountedWifiScenario('refresh_selection_and_password');
  runMountedWifiScenario('refresh_with_saved_network');
  runMountedWifiScenario('refresh_saved_security_change');
});

test('mounted USB Wi-Fi form preserves working network on failed final status read without saving unverified credentials', () => {
  runMountedWifiScenario('status_read_failure_after_join');
});

test('mounted USB Wi-Fi form joins Android 8 over loopback HTTP without shell password exposure and falls back on older APKs', () => {
  runMountedWifiScenario('android8_loopback_join');
  runMountedWifiScenario('android8_old_apk_fallback');
});

test('joinPanelWifiNetwork forgets only a uniquely added ID for the requested SSID on timeout, leaving other, ambiguous, and pre-existing IDs alone', async () => {
  const runTimeout = async ({ beforeList, afterList }) => {
    const forgotten = [];
    let lists = 0;
    const result = await joinPanelWifiNetwork({}, () => nonce, 8888, {
      ssid: 'Home',
      security: 'wpa2',
      password: 'SomePassword99',
      androidSdk: 34,
      timeoutMs: 10,
      pollIntervalMs: 0,
      now: (() => { let t = 0; return () => { t += 20; return t; }; })(),
      sleep: async () => true,
      readAddress: async () => ({ status: 'no_network', address: null, url: null }),
      runShell: async (_adb, cmd) => {
        if (cmd.includes('list-networks')) {
          lists++;
          return framedSections('WIFILIST', [['LIST', lists === 1 ? beforeList : afterList, 0]]);
        }
        if (cmd.includes('connect-network')) {
          return framedSections('WIFICONN', [['ENABLE', [], 0], ['CONNECT', ['Connection initiated '], 0]]);
        }
        if (cmd.includes('forget-network')) {
          forgotten.push(cmd);
          return framedSections('WIFIFORG', [['FORGET', [], 0]]);
        }
        return framedSections('WIFISTAT', [['STATUS', ['Wifi is enabled', 'Wifi is not connected'], 0], ['CONFIG', [], 0]]);
      },
    });
    return { result, forgotten };
  };

  // New IDs 3 Other and 4 Home: forget ONLY 4, never 3 or pre-existing 0.
  const mixed = await runTimeout({
    beforeList: ['0  Existing  wpa2'],
    afterList: ['0  Existing  wpa2', '3  Other  wpa2', '4  Home  wpa2'],
  });
  assert.equal(mixed.result.status, 'failed');
  assert.equal(mixed.forgotten.length, 1);
  assert.ok(mixed.forgotten[0].includes('forget-network 4'));
  assert.equal(mixed.forgotten[0].includes('forget-network 3'), false);
  assert.equal(mixed.forgotten[0].includes('forget-network 0'), false);

  // Ambiguous new IDs 3 Home and 4 Home: leave both alone.
  const ambiguous = await runTimeout({
    beforeList: ['0  Existing  wpa2'],
    afterList: ['0  Existing  wpa2', '3  Home  wpa2', '4  Home  wpa2'],
  });
  assert.equal(ambiguous.result.status, 'failed');
  assert.equal(ambiguous.forgotten.length, 0, 'ambiguous new IDs for the requested SSID must not be forgotten');

  // Pre-existing 0 Home with no new ID: leave 0 alone.
  const preExisting = await runTimeout({
    beforeList: ['0  Home  wpa2'],
    afterList: ['0  Home  wpa2'],
  });
  assert.equal(preExisting.result.status, 'failed');
  assert.equal(preExisting.forgotten.length, 0, 'pre-existing network ID must never be forgotten on timeout');

  // Pre-existing 0 Home plus unique new 4 Home: forget ONLY 4.
  const prePlusNew = await runTimeout({
    beforeList: ['0  Home  wpa2'],
    afterList: ['0  Home  wpa2', '4  Home  wpa2'],
  });
  assert.equal(prePlusNew.result.status, 'failed');
  assert.equal(prePlusNew.forgotten.length, 1);
  assert.ok(prePlusNew.forgotten[0].includes('forget-network 4'));
  assert.equal(prePlusNew.forgotten[0].includes('forget-network 0'), false);
});

test('joinPanelWifiNetwork preserves a newly added working network on inconclusive final status reads and ignores non-disable-reason CONFIG lines', async () => {
  const runFinalReady = async statusHandler => {
    const forgotten = [];
    let lists = 0;
    const result = await joinPanelWifiNetwork({}, () => nonce, 8888, {
      ssid: 'Home IoT',
      security: 'wpa2',
      password: 'CorrectPassword99',
      androidSdk: 34,
      pollIntervalMs: 0,
      sleep: async () => true,
      readAddress: async () => ({ status: 'ready', address: '192.168.1.70', url: 'http://192.168.1.70:8888/setup' }),
      runShell: async (_adb, cmd) => {
        if (cmd.includes('list-networks')) {
          lists++;
          return framedSections('WIFILIST', [['LIST', lists === 1 ? ['0  Existing  wpa2'] : ['0  Existing  wpa2', '4  Home IoT  wpa2'], 0]]);
        }
        if (cmd.includes('connect-network')) {
          return framedSections('WIFICONN', [['ENABLE', [], 0], ['CONNECT', ['Connection initiated '], 0]]);
        }
        if (cmd.includes('forget-network')) {
          forgotten.push(cmd);
          return framedSections('WIFIFORG', [['FORGET', [], 0]]);
        }
        return statusHandler(cmd);
      },
    });
    return { result, forgotten };
  };

  // Non-zero status command exit after Wi-Fi got an address: preserve netId 4, do not verify.
  const exitFail = await runFinalReady(() => framedSections('WIFISTAT', [['STATUS', [], 255], ['CONFIG', [], 0]]));
  assert.equal(exitFail.result.status, 'ready');
  assert.equal(exitFail.result.wifiVerified, false);
  assert.equal(exitFail.result.addressResult.url, 'http://192.168.1.70:8888/setup');
  assert.equal(exitFail.forgotten.length, 0, 'failed status read must preserve newly added working network');

  // Shell timeout on final status read: preserve netId 4, do not verify.
  const timeoutFail = await runFinalReady(() => { throw new Error('shell_timeout'); });
  assert.equal(timeoutFail.result.status, 'ready');
  assert.equal(timeoutFail.result.wifiVerified, false);
  assert.equal(timeoutFail.forgotten.length, 0, 'status read timeout must preserve newly added working network');

  // Unreadable/redacted SSID line: preserve netId 4, do not verify.
  const unknownSsid = await runFinalReady(() => framedSections('WIFISTAT', [
    ['STATUS', ['Wifi is enabled', 'Wifi is connected to <unknown ssid>'], 0],
    ['CONFIG', ['ID: 4 SSID: "Home IoT"'], 0],
  ]));
  assert.equal(unknownSsid.result.status, 'ready');
  assert.equal(unknownSsid.result.wifiVerified, false);
  assert.equal(unknownSsid.forgotten.length, 0, 'unknown SSID status must preserve newly added working network');

  // Conclusive WRONG_PASSWORD in CONFIG even when STATUS fails: still forgets netId 4.
  const wrongWithStatusFail = await runFinalReady(() => framedSections('WIFISTAT', [
    ['STATUS', [], 255],
    ['CONFIG', ['ID: 4 SSID: "Home IoT"', ' NetworkSelectionDisableReason: NETWORK_SELECTION_DISABLED_BY_WRONG_PASSWORD'], 0],
  ]));
  assert.equal(wrongWithStatusFail.result.status, 'ready');
  assert.equal(wrongWithStatusFail.result.wifiVerified, false);
  assert.equal(wrongWithStatusFail.forgotten.length, 1);
  assert.ok(wrongWithStatusFail.forgotten[0].includes('forget-network 4'));

  // Conclusive Wifi is disabled (e.g. Ethernet panel): still forgets netId 4.
  const wifiDisabled = await runFinalReady(() => framedSections('WIFISTAT', [
    ['STATUS', ['Wifi is disabled'], 0],
    ['CONFIG', ['ID: 4 SSID: "Home IoT"'], 0],
  ]));
  assert.equal(wifiDisabled.result.status, 'ready');
  assert.equal(wifiDisabled.result.wifiVerified, false);
  assert.equal(wifiDisabled.forgotten.length, 1);
  assert.ok(wifiDisabled.forgotten[0].includes('forget-network 4'));

  // Connected SSID literally named WRONG_PASSWORD must verify and never be forgotten.
  const wrongNameForgotten = [];
  let wrongNameLists = 0;
  const wrongNameJoin = await joinPanelWifiNetwork({}, () => nonce, 8888, {
    ssid: 'WRONG_PASSWORD',
    security: 'wpa2',
    password: 'CorrectPassword99',
    androidSdk: 34,
    pollIntervalMs: 0,
    sleep: async () => true,
    readAddress: async () => ({ status: 'ready', address: '192.168.1.71', url: 'http://192.168.1.71:8888/setup' }),
    runShell: async (_adb, cmd) => {
      if (cmd.includes('list-networks')) {
        wrongNameLists++;
        return framedSections('WIFILIST', [['LIST', wrongNameLists === 1
          ? ['0  Existing  wpa2']
          : ['0  Existing  wpa2', '4  WRONG_PASSWORD  wpa2'], 0]]);
      }
      if (cmd.includes('connect-network')) {
        return framedSections('WIFICONN', [['ENABLE', [], 0], ['CONNECT', ['Connection initiated '], 0]]);
      }
      if (cmd.includes('forget-network')) {
        wrongNameForgotten.push(cmd);
        return framedSections('WIFIFORG', [['FORGET', [], 0]]);
      }
      return framedSections('WIFISTAT', [
        ['STATUS', ['Wifi is enabled', 'Wifi is connected to "WRONG_PASSWORD"', 'Supplicant state: COMPLETED'], 0],
        ['CONFIG', [
          'ID: 4 SSID: "WRONG_PASSWORD" PROVIDER-NAME: null',
          ' NetworkSelectionStatus NETWORK_SELECTION_ENABLED',
          ' NetworkSelectionDisableReason: NETWORK_SELECTION_ENABLE',
          ' NETWORK_SELECTION_DISABLED_BY_WRONG_PASSWORD: 0',
        ], 0],
      ]);
    },
  });
  assert.equal(wrongNameJoin.status, 'ready');
  assert.equal(wrongNameJoin.wifiVerified, true);
  assert.equal(wrongNameForgotten.length, 0, 'connected SSID named WRONG_PASSWORD must never be forgotten');
});
