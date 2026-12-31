import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import {
  WIFI_SETTINGS_ACTIONS,
  buildConnectWifiCommand,
  buildForgetNetworkCommand,
  buildListNetworksCommand,
  buildOpenWifiSettingsCommand,
  buildWifiJoinStatusCommand,
  buildWifiScanCommand,
  joinPanelWifiNetwork,
  openPanelWifiSettings,
  parseConnectWifi,
  parseListNetworks,
  parseOpenWifiSettings,
  parseWifiJoinStatus,
  parseWifiScanResults,
  scanPanelWifiNetworks,
  shellQuote,
  supportsHiddenWifi,
  supportsInBrowserWifi,
  waitForPanelAddress,
} from '../src/panel-wifi.mjs';

const nonce = 'c'.repeat(32);
const framed = ({ enableWifi = false, enableStatus = 0, start = [], startStatus = 0 } = {}) => [
  `HAPANELD_WIFISET_BEGIN:${nonce}`,
  ...(enableWifi ? [
    `HAPANELD_WIFISET_ENABLE_BEGIN:${nonce}`,
    `HAPANELD_WIFISET_ENABLE_END:${nonce}:${enableStatus}`,
  ] : []),
  `HAPANELD_WIFISET_START_BEGIN:${nonce}`,
  ...start,
  `HAPANELD_WIFISET_START_END:${nonce}:${startStatus}`,
  `HAPANELD_WIFISET_END:${nonce}`,
].join('\n') + '\n';

test('open-settings command validates nonce and strict action allowlist', () => {
  assert.throws(() => buildOpenWifiSettingsCommand('bad', WIFI_SETTINGS_ACTIONS[0]), /invalid_nonce/);
  assert.throws(() => buildOpenWifiSettingsCommand(nonce, 'android.settings.WIFI_SETTINGS; rm -rf /'), /invalid_action/);
  assert.throws(() => buildOpenWifiSettingsCommand(nonce, 'android.intent.action.VIEW'), /invalid_action/);
  const first = buildOpenWifiSettingsCommand(nonce, 'android.settings.WIFI_SETTINGS', { enableWifi: true });
  assert.ok(first.includes('svc wifi enable'));
  assert.ok(first.includes('am start -a android.settings.WIFI_SETTINGS'));
  const second = buildOpenWifiSettingsCommand(nonce, 'android.settings.WIRELESS_SETTINGS', { enableWifi: false });
  assert.ok(!second.includes('svc wifi enable'));
  assert.ok(second.includes('am start -a android.settings.WIRELESS_SETTINGS'));
});

test('parser distinguishes real Android am start success from exit-0 resolution errors', () => {
  assert.equal(parseOpenWifiSettings(framed({
    enableWifi: true,
    enableStatus: 1, // radio enable failure never blocks opening the settings page
    start: ['Starting: Intent { act=android.settings.WIFI_SETTINGS }'],
  }), nonce, { enableWifi: true }), true);

  // Android prints this Warning when settings is already open and brought forward.
  assert.equal(parseOpenWifiSettings(framed({
    start: [
      'Starting: Intent { act=android.settings.WIFI_SETTINGS }',
      'Warning: Activity not started, its current task has been brought to the front',
    ],
  }), nonce), true);

  // Real Android output when an intent cannot be resolved: exit status is still 0.
  assert.equal(parseOpenWifiSettings(framed({
    start: [
      'Starting: Intent { act=android.settings.WIFI_SETTINGS }',
      'Error: Activity not started, unable to resolve Intent { act=android.settings.WIFI_SETTINGS flg=0x10000000 }',
    ],
    startStatus: 0,
  }), nonce), false);

  assert.equal(parseOpenWifiSettings(framed({
    start: ['Starting: Intent { act=android.settings.WIFI_SETTINGS }', 'Error type 3'],
    startStatus: 0,
  }), nonce), false);

  assert.equal(parseOpenWifiSettings(framed({
    start: ['java.lang.SecurityException: Permission Denial: starting Intent'],
    startStatus: 0,
  }), nonce), false);

  assert.equal(parseOpenWifiSettings(framed({
    start: ['Starting: Intent { act=android.settings.WIFI_SETTINGS }'],
    startStatus: 1,
  }), nonce), false);

  assert.equal(parseOpenWifiSettings(framed({
    start: ['Starting: Intent { act=android.settings.WIFI_SETTINGS }'],
  }).replaceAll(nonce, 'd'.repeat(32)), nonce), false);
});

function shellAdb(script, calls) {
  return {
    async createSocket(service) {
      assert.ok(service.startsWith('shell:'));
      calls.push(service.slice('shell:'.length));
      const result = spawnSync('/bin/sh', ['-c', `${script}\n${service.slice('shell:'.length)}`],
        { encoding: 'utf8', timeout: 2000 });
      assert.equal(result.status, 0);
      return {
        writable: new WritableStream(),
        close: async () => {},
        readable: new ReadableStream({
          start(c) { c.enqueue(new TextEncoder().encode(result.stdout)); c.close(); },
        }),
      };
    },
  };
}

test('openPanelWifiSettings stops on WIFI_SETTINGS success, falls back on exit-0 resolve error, and never swallows session closure', async () => {
  const firstCalls = [];
  const first = await openPanelWifiSettings(shellAdb(`
svc() { return 0; }
am() { printf 'Starting: Intent { act=%s }\\n' "$3"; return 0; }
`, firstCalls), () => nonce);
  assert.deepEqual(first, { opened: true, action: 'android.settings.WIFI_SETTINGS' });
  assert.equal(firstCalls.length, 1, 'fallback WIRELESS_SETTINGS does not run after WIFI_SETTINGS succeeds');

  const fallbackCalls = [];
  const fallback = await openPanelWifiSettings(shellAdb(`
svc() { return 1; }
cmd() { return 1; }
am() {
  printf 'Starting: Intent { act=%s }\\n' "$3"
  if [ "$3" = "android.settings.WIFI_SETTINGS" ]; then
    printf 'Error: Activity not started, unable to resolve Intent { act=%s flg=0x10000000 }\\n' "$3"
  fi
  return 0
}
`, fallbackCalls), () => nonce);
  assert.deepEqual(fallback, { opened: true, action: 'android.settings.WIRELESS_SETTINGS' });
  assert.equal(fallbackCalls.length, 2);

  const refusedCalls = [];
  const refused = await openPanelWifiSettings(shellAdb(`
svc() { return 1; }
cmd() { return 1; }
am() { printf 'Starting: Intent { act=%s }\\nError: Activity not started, unable to resolve Intent\\n' "$3"; return 0; }
`, refusedCalls), () => nonce);
  assert.deepEqual(refused, { opened: false, action: null });
  assert.equal(refusedCalls.length, 2);

  let attempts = 0;
  const recovered = await openPanelWifiSettings({}, () => nonce, {
    runShell: async () => {
      attempts++;
      if (attempts === 1) throw new Error('shell_output_too_large');
      return framed({ start: ['Starting: Intent { act=android.settings.WIRELESS_SETTINGS }'] });
    },
  });
  assert.deepEqual(recovered, { opened: true, action: 'android.settings.WIRELESS_SETTINGS' });
  assert.equal(attempts, 2);

  let timeoutAttempts = 0;
  const timedOut = await openPanelWifiSettings({}, () => nonce, {
    runShell: async () => { timeoutAttempts++; throw new Error('shell_timeout'); },
  });
  assert.deepEqual(timedOut, { opened: false, action: null });
  assert.equal(timeoutAttempts, 1, 'a timed-out shell does not wait for a second timeout');

  await assert.rejects(
    openPanelWifiSettings({}, () => nonce, { runShell: async () => { throw new Error('session_closed'); } }),
    /session_closed/,
  );
  await assert.rejects(
    openPanelWifiSettings({}, () => nonce, { runShell: async () => { throw new Error('handoff_invalid'); } }),
    /handoff_invalid/,
  );
});

test('waitForPanelAddress survives transient states and IPv6-before-DHCPv4 until ready, and stops immediately on abort', async () => {
  const replies = [
    { status: 'no_network', address: null, url: null },
    { status: 'probe_failed', address: null, url: null },
    { status: 'address_not_found', address: null, url: null },
    { status: 'ready', address: '192.168.1.99', url: 'http://192.168.1.99:8888/setup' },
  ];
  const seen = [];
  let sleeps = 0;
  const result = await waitForPanelAddress({}, () => nonce, 8888, {
    intervalMs: 10,
    sleep: async () => { sleeps++; return true; },
    readAddress: async () => replies.shift(),
    onProbe: value => seen.push(value.status),
  });
  assert.deepEqual(result, { status: 'ready', address: '192.168.1.99', url: 'http://192.168.1.99:8888/setup' });
  assert.deepEqual(seen, ['no_network', 'probe_failed', 'address_not_found', 'ready']);
  assert.equal(sleeps, 4);

  const abort = new AbortController();
  let probesAfterAbort = 0;
  const pending = waitForPanelAddress({}, () => nonce, 8888, {
    intervalMs: 60000,
    signal: abort.signal,
    readAddress: async () => { probesAfterAbort++; return { status: 'no_network', address: null, url: null }; },
  });
  abort.abort();
  assert.equal(await pending, null);
  assert.equal(probesAfterAbort, 0, 'abort cancels the sleep timer without running another probe');

  let active = true;
  let activeProbes = 0;
  const stopped = await waitForPanelAddress({}, () => nonce, 8888, {
    intervalMs: 0,
    isActive: () => active,
    sleep: async () => true,
    readAddress: async () => {
      activeProbes++;
      active = false;
      return { status: 'ready', address: '192.168.1.99', url: 'http://192.168.1.99:8888/setup' };
    },
  });
  assert.equal(stopped, null, 'a late result after the session became inactive is discarded');
  assert.equal(activeProbes, 1);
});

test('aborting openPanelWifiSettings while WIFI_SETTINGS is held never issues fallback WIRELESS_SETTINGS', async () => {
  const abort = new AbortController();
  const commands = [];
  let releaseFirst;
  const pending = openPanelWifiSettings({}, () => nonce, {
    signal: abort.signal,
    runShell: (_adb, command) => {
      commands.push(command);
      return new Promise(resolve => { releaseFirst = resolve; });
    },
  });
  assert.equal(commands.length, 1);
  assert.ok(commands[0].includes('WIFI_SETTINGS'));
  abort.abort();
  const result = await pending;
  assert.deepEqual(result, { opened: false, action: null });
  releaseFirst('');
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(commands.length, 1, 'fallback WIRELESS_SETTINGS must never run after abort');

  const preAborted = [];
  assert.deepEqual(await openPanelWifiSettings({}, () => nonce, {
    signal: abort.signal,
    runShell: async (_adb, command) => { preAborted.push(command); return ''; },
  }), { opened: false, action: null });
  assert.equal(preAborted.length, 0);
});

test('aborting waitForPanelAddress during a silent USB read exits immediately without waiting for timeout', async () => {
  const abort = new AbortController();
  let readStarted = false;
  let releaseRead;
  let probes = 0;
  const pending = waitForPanelAddress({}, () => nonce, 8888, {
    intervalMs: 0,
    signal: abort.signal,
    sleep: async () => true,
    readAddress: () => {
      readStarted = true;
      return new Promise((_resolve, reject) => { releaseRead = reject; });
    },
    onProbe: () => { probes++; },
  });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(readStarted, true);
  const startedAt = performance.now();
  abort.abort();
  assert.equal(await pending, null);
  assert.ok(performance.now() - startedAt < 250, 'abort returns immediately instead of waiting on silent USB read');
  assert.equal(probes, 0);
  // A late rejection from the abandoned read must not surface as unhandled.
  releaseRead(new Error('shell_timeout'));
  await new Promise(resolve => setImmediate(resolve));
});

const framedSections = (prefix, pairs) => [
  `HAPANELD_${prefix}_BEGIN:${nonce}`,
  ...pairs.flatMap(([name, lines, status = 0]) => [
    `HAPANELD_${prefix}_${name}_BEGIN:${nonce}`,
    ...lines,
    `HAPANELD_${prefix}_${name}_END:${nonce}:${status}`,
  ]),
  `HAPANELD_${prefix}_END:${nonce}`,
].join('\n') + '\n';

test('SDK capability gates allow Chrome Wi-Fi on Android 8-10 loopback and Android 11+, and hidden networks on Android 8-10 and 12+', () => {
  assert.equal(supportsInBrowserWifi(27), true);
  assert.equal(supportsInBrowserWifi(28), true);
  assert.equal(supportsInBrowserWifi(29), true);
  assert.equal(supportsInBrowserWifi(30), true);
  assert.equal(supportsInBrowserWifi(34), true);
  assert.equal(supportsInBrowserWifi(undefined), false);

  assert.equal(supportsHiddenWifi(30), false);
  assert.equal(supportsHiddenWifi(31), true);
  assert.equal(supportsHiddenWifi(34), true);
});

test('parseWifiScanResults deduplicates real Android 11 and 14 scan output, classifies security, and preserves spaces and UTF-8', () => {
  const output = framedSections('WIFISCAN', [
    ['ENABLE', [], 0],
    ['SCAN', [
      '    BSSID              Frequency      RSSI           Age(sec)     SSID                                 Flags',
      '  d8:b3:70:ff:92:94       2462        -48            >1000.0    Home IoT                          [WPA2-PSK-CCMP][RSN-PSK-CCMP][ESS]',
      '  1c:0b:8b:b8:0b:02       2437        -35              2.850    Home IoT                          [WPA2-PSK-CCMP][RSN-PSK-CCMP][ESS]',
      '  de:b3:70:fd:55:22       2462        -57              2.619    Café Mesh                         [WPA2-PSK-CCMP][RSN-PSK+SAE+FT/SAE-CCMP][ESS][MFPC]',
      '  22:0b:8b:b8:05:b0       5200        -52              2.400    WPA3 Only                         [RSN-SAE-CCMP][ESS][MFPC]',
      '  f6:3c:3b:5c:fb:22       2412        -69              2.630                                      [ESS]',
      '  34:19:4d:7b:04:4f       5180        -62              2.432    Guest Open                        [ESS]',
      '  74:12:13:2e:e5:c4       5200        -70              2.422    CorpNet                           [WPA2-EAP+FT/EAP-CCMP][ESS]',
      '  74:12:13:30:c1:fe       5180        -66              2.465    OweNet                            [RSN-OWE-CCMP][ESS]',
      // A panel set to German, and a driver that reports the signal of one or two antennas.
      '  1c:0b:8b:b8:0b:03       2437        -71              2,850    Decimal comma                     [WPA2-PSK-CCMP][ESS]',
      '  1c:0b:8b:b8:0b:04       5180    -72(0:-73)           1.200    One antenna                       [WPA2-PSK-CCMP][ESS]',
      '  1c:0b:8b:b8:0b:05       5180  -74(0:-76/1:-75)       1.200    Two antennas                      [WPA2-PSK-CCMP][ESS]',
    ], 0],
  ]);
  const parsed = parseWifiScanResults(output, nonce, { triggerScan: true });
  assert.equal(parsed.ok, true);
  assert.deepEqual(parsed.networks, [
    { ssid: 'Home IoT', rssi: -35, security: 'wpa2' },
    { ssid: 'WPA3 Only', rssi: -52, security: 'wpa3' },
    { ssid: 'Café Mesh', rssi: -57, security: 'wpa2' },
    { ssid: 'Guest Open', rssi: -62, security: 'open' },
    { ssid: 'OweNet', rssi: -66, security: 'owe' },
    { ssid: 'CorpNet', rssi: -70, security: 'unsupported' },
    { ssid: 'Decimal comma', rssi: -71, security: 'wpa2' },
    { ssid: 'One antenna', rssi: -72, security: 'wpa2' },
    { ssid: 'Two antennas', rssi: -74, security: 'wpa2' },
  ]);

  assert.equal(parseWifiScanResults(framedSections('WIFISCAN', [['ENABLE', [], 0], ['SCAN', [], 255]]), nonce, { triggerScan: true }).ok, false);
});

test('scanPanelWifiNetworks retries once when initial scan is empty and aborts cleanly', async () => {
  let calls = 0;
  let slept = 0;
  const result = await scanPanelWifiNetworks({}, () => nonce, {
    rescanDelayMs: 50,
    sleep: async () => { slept++; return true; },
    runShell: async () => {
      calls++;
      if (calls === 1) return framedSections('WIFISCAN', [['ENABLE', [], 0], ['SCAN', ['    BSSID  Frequency  RSSI  Age(sec)  SSID  Flags'], 0]]);
      return framedSections('WIFISCAN', [['SCAN', ['  1c:0b:8b:b8:0b:02  2437  -40  1.2  HomeNet  [WPA2-PSK-CCMP][ESS]'], 0]]);
    },
  });
  assert.equal(calls, 2);
  assert.equal(slept, 1);
  assert.equal(result.ok, true);
  assert.deepEqual(result.networks, [{ ssid: 'HomeNet', rssi: -40, security: 'wpa2' }]);

  assert.equal(buildWifiScanCommand(nonce).includes('cmd wifi start-scan'), true);
});

test('buildConnectWifiCommand safely shell-quotes metacharacters and enforces Android 12+ for hidden networks', () => {
  assert.equal(shellQuote("O'Brien $(rm -rf /) `id`"), "'O'\\''Brien $(rm -rf /) `id`'");
  const cmd = buildConnectWifiCommand(nonce, {
    ssid: "O'Brien Home",
    security: 'wpa2',
    password: "p'a$s`w;o|r&d",
    hidden: false,
    androidSdk: 30,
  });
  assert.ok(cmd.includes("cmd wifi connect-network 'O'\\''Brien Home' wpa2 'p'\\''a$s`w;o|r&d' 2>&1"));
  assert.ok(!cmd.includes(' -h'));

  const hidden12 = buildConnectWifiCommand(nonce, {
    ssid: 'HiddenNet',
    security: 'wpa3',
    password: 'StrongPassword99',
    hidden: true,
    androidSdk: 31,
  });
  assert.ok(hidden12.includes("cmd wifi connect-network 'HiddenNet' wpa3 'StrongPassword99' -h 2>&1"));

  assert.throws(() => buildConnectWifiCommand(nonce, {
    ssid: 'HiddenNet', security: 'wpa2', password: 'StrongPassword99', hidden: true, androidSdk: 30,
  }), /hidden_unsupported/);
  assert.throws(() => buildConnectWifiCommand(nonce, {
    ssid: 'Net', security: 'wpa2', password: 'short', androidSdk: 34,
  }), /invalid_wifi/);
  assert.throws(() => buildForgetNetworkCommand(nonce, -1), /invalid_net_id/);

  assert.equal(parseConnectWifi(framedSections('WIFICONN', [['ENABLE', [], 0], ['CONNECT', ['Connection initiated '], 0]]), nonce), true);
  assert.equal(parseConnectWifi(framedSections('WIFICONN', [['ENABLE', [], 0], ['CONNECT', ['SecurityException: Uid 2000'], 255]]), nonce), false);
});

test('parseListNetworks handles Android 11 single-row and Android 14 multi-row entries', () => {
  assert.ok(buildListNetworksCommand(nonce).includes('cmd wifi list-networks'));
  const parsed = parseListNetworks(framedSections('WIFILIST', [['LIST', [
    'Network Id      SSID                         Security type',
    '0            CheesyPeas                       wpa2-psk',
    '0            CheesyPeas                       wpa3-sae^',
    '3            HomeNet                          wpa2-psk',
  ], 0]]), nonce);
  assert.equal(parsed.ok, true);
  assert.deepEqual([...parsed.ids], [0, 3]);
});

test('parseWifiJoinStatus detects wrong password in bounded dumpsys section without false positives', () => {
  assert.ok(buildWifiJoinStatusCommand(nonce, 3).includes('awk -v id=3'));
  const wrong = parseWifiJoinStatus(framedSections('WIFISTAT', [
    ['STATUS', ['Wifi is enabled', 'Wifi is not connected'], 0],
    ['CONFIG', [
      'ID: 3 SSID: "HomeNet" PROVIDER-NAME: null',
      ' NetworkSelectionStatus NETWORK_SELECTION_PERMANENTLY_DISABLED',
      ' NetworkSelectionDisableReason: NETWORK_SELECTION_DISABLED_BY_WRONG_PASSWORD',
    ], 0],
  ]), nonce, { hasConfig: true });
  assert.equal(wrong.wrongPassword, true);
  assert.equal(wrong.connected, false);
  assert.equal(wrong.connectedSsid, null);
  assert.equal(wrong.statusOk, true);

  // Real AOSP WifiConfiguration.toString() uses leading `m` and whitespace without a colon.
  const wrongAosp = parseWifiJoinStatus(framedSections('WIFISTAT', [
    ['STATUS', ['Wifi is enabled', 'Wifi is not connected'], 0],
    ['CONFIG', [
      'ID: 3 SSID: "HomeNet" PROVIDER-NAME: null',
      ' NetworkSelectionStatus NETWORK_SELECTION_PERMANENTLY_DISABLED',
      ' mNetworkSelectionDisableReason NETWORK_SELECTION_DISABLED_BY_WRONG_PASSWORD',
    ], 0],
  ]), nonce, { hasConfig: true });
  assert.equal(wrongAosp.wrongPassword, true);
  assert.equal(wrongAosp.statusOk, true);

  const ok = parseWifiJoinStatus(framedSections('WIFISTAT', [
    ['STATUS', ['Wifi is enabled', 'Wifi is connected to "HomeNet"', 'WifiInfo: SSID: HomeNet, Supplicant state: COMPLETED, RSSI: -45'], 0],
    ['CONFIG', ['ID: 3 SSID: "HomeNet"', ' NetworkSelectionStatus NETWORK_SELECTION_ENABLED'], 0],
  ]), nonce, { hasConfig: true });
  assert.equal(ok.wrongPassword, false);
  assert.equal(ok.connected, true);
  assert.equal(ok.connectedSsid, 'HomeNet');
  assert.equal(ok.supplicant, 'COMPLETED');
  assert.equal(ok.statusOk, true);

  const quoted = parseWifiJoinStatus(framedSections('WIFISTAT', [
    ['STATUS', ['Wifi is enabled', 'Wifi is connected to "Bob\'s "Wi-Fi""'], 0],
  ]), nonce, { hasConfig: false });
  assert.equal(quoted.connected, true);
  assert.equal(quoted.connectedSsid, 'Bob\'s "Wi-Fi"');
  assert.equal(quoted.statusOk, true);

  const disabled = parseWifiJoinStatus(framedSections('WIFISTAT', [
    ['STATUS', ['Wifi is disabled'], 0],
  ]), nonce, { hasConfig: false });
  assert.equal(disabled.connected, false);
  assert.equal(disabled.connectedSsid, null);
  assert.equal(disabled.statusOk, true);

  const blank = parseWifiJoinStatus(framedSections('WIFISTAT', [
    ['STATUS', ['Wifi is enabled', 'Wifi is connected to '], 0],
  ]), nonce, { hasConfig: false });
  assert.equal(blank.connected, false);
  assert.equal(blank.connectedSsid, null);
  assert.equal(blank.statusOk, false);

  const unknownSsid = parseWifiJoinStatus(framedSections('WIFISTAT', [
    ['STATUS', ['Wifi is enabled', 'Wifi is connected to <unknown ssid>'], 0],
  ]), nonce, { hasConfig: false });
  assert.equal(unknownSsid.connected, false);
  assert.equal(unknownSsid.connectedSsid, null);
  assert.equal(unknownSsid.statusOk, false);

  const failedStatus = parseWifiJoinStatus(framedSections('WIFISTAT', [
    ['STATUS', [], 255],
  ]), nonce, { hasConfig: false });
  assert.equal(failedStatus.statusOk, false);

  // SSID or non-disable-reason CONFIG lines mentioning WRONG_PASSWORD must not trigger false wrongPassword.
  const ssidNamedWrongPassword = parseWifiJoinStatus(framedSections('WIFISTAT', [
    ['STATUS', ['Wifi is enabled', 'Wifi is connected to "WRONG_PASSWORD"', 'Supplicant state: COMPLETED'], 0],
    ['CONFIG', [
      'ID: 4 SSID: "WRONG_PASSWORD" PROVIDER-NAME: null',
      ' NetworkSelectionStatus NETWORK_SELECTION_ENABLED',
      ' mNetworkSelectionDisableReason NETWORK_SELECTION_ENABLE',
      ' NetworkSelectionDisableReason: NETWORK_SELECTION_ENABLE',
      ' NETWORK_SELECTION_DISABLED_BY_WRONG_PASSWORD: 0',
    ], 0],
  ]), nonce, { hasConfig: true });
  assert.equal(ssidNamedWrongPassword.statusOk, true);
  assert.equal(ssidNamedWrongPassword.connectedSsid, 'WRONG_PASSWORD');
  assert.equal(ssidNamedWrongPassword.wrongPassword, false);
});

test('joinPanelWifiNetwork joins on happy path, forgets ONLY newly added network on wrong password or timeout, preserves pre-existing networks, and stops cleanly on abort', async () => {
  // 1. Happy path: reaches ready, never forgets.
  const happyCmds = [];
  let addrCalls = 0;
  const phases = [];
  const happy = await joinPanelWifiNetwork({}, () => nonce, 8888, {
    ssid: 'Home IoT',
    security: 'wpa2',
    password: 'CorrectPassword99',
    androidSdk: 34,
    pollIntervalMs: 0,
    sleep: async () => true,
    onPhase: p => phases.push(p),
    readAddress: async () => {
      addrCalls++;
      return addrCalls >= 2
        ? { status: 'ready', address: '192.168.1.50', url: 'http://192.168.1.50:8888/setup' }
        : { status: 'no_network', address: null, url: null };
    },
    runShell: async (_adb, cmd) => {
      happyCmds.push(cmd);
      if (cmd.includes('list-networks')) {
        return framedSections('WIFILIST', [['LIST', happyCmds.length === 1 ? ['0  SavedNet  wpa2'] : ['0  SavedNet  wpa2', '4  Home IoT  wpa2'], 0]]);
      }
      if (cmd.includes('connect-network')) {
        return framedSections('WIFICONN', [['ENABLE', [], 0], ['CONNECT', ['Connection initiated '], 0]]);
      }
      return framedSections('WIFISTAT', [
        ['STATUS', ['Wifi is connected to "Home IoT"', 'Supplicant state: COMPLETED'], 0],
        ['CONFIG', ['ID: 4 SSID: "Home IoT"', ' NetworkSelectionStatus NETWORK_SELECTION_ENABLED'], 0],
      ]);
    },
  });
  assert.equal(happy.status, 'ready');
  assert.equal(happy.wifiVerified, true);
  assert.equal(happy.addressResult.url, 'http://192.168.1.50:8888/setup');
  assert.deepEqual(phases, ['connecting', 'waiting_address']);
  assert.equal(happyCmds.some(c => c.includes('forget-network')), false);

  // 2. Wrong password: detects WRONG_PASSWORD on new netId 4, forgets ONLY 4 (never 0).
  const wrongForgotten = [];
  let listCount = 0;
  const wrong = await joinPanelWifiNetwork({}, () => nonce, 8888, {
    ssid: 'Home IoT',
    security: 'wpa2',
    password: 'WrongPassword99',
    androidSdk: 34,
    timeoutMs: 50,
    pollIntervalMs: 0,
    sleep: async () => true,
    readAddress: async () => ({ status: 'no_network', address: null, url: null }),
    runShell: async (_adb, cmd) => {
      if (cmd.includes('list-networks')) {
        listCount++;
        return framedSections('WIFILIST', [['LIST', listCount === 1 ? ['0  Existing  wpa2'] : ['0  Existing  wpa2', '4  Home IoT  wpa2'], 0]]);
      }
      if (cmd.includes('connect-network')) {
        return framedSections('WIFICONN', [['ENABLE', [], 0], ['CONNECT', ['Connection initiated '], 0]]);
      }
      if (cmd.includes('forget-network')) {
        wrongForgotten.push(cmd);
        return framedSections('WIFIFORG', [['FORGET', [], 0]]);
      }
      return framedSections('WIFISTAT', [
        ['STATUS', ['Wifi is not connected'], 0],
        ['CONFIG', ['ID: 4 SSID: "Home IoT"', ' NetworkSelectionDisableReason: NETWORK_SELECTION_DISABLED_BY_WRONG_PASSWORD'], 0],
      ]);
    },
  });
  assert.equal(wrong.status, 'wrong_password');
  assert.equal(wrongForgotten.length, 1);
  assert.ok(wrongForgotten[0].includes('forget-network 4'));
  assert.equal(wrongForgotten[0].includes('forget-network 0'), false);

  // 2b. Wrong password on a pre-existing saved network still reports wrong_password, but NEVER forgets it.
  const preExistingForgotten = [];
  const wrongPreExisting = await joinPanelWifiNetwork({}, () => nonce, 8888, {
    ssid: 'Existing',
    security: 'wpa2',
    password: 'WrongPassword99',
    androidSdk: 34,
    timeoutMs: 50,
    pollIntervalMs: 0,
    sleep: async () => true,
    readAddress: async () => ({ status: 'no_network', address: null, url: null }),
    runShell: async (_adb, cmd) => {
      if (cmd.includes('list-networks')) return framedSections('WIFILIST', [['LIST', ['0  Existing  wpa2'], 0]]);
      if (cmd.includes('connect-network')) return framedSections('WIFICONN', [['ENABLE', [], 0], ['CONNECT', ['Connection initiated '], 0]]);
      if (cmd.includes('forget-network')) { preExistingForgotten.push(cmd); return framedSections('WIFIFORG', [['FORGET', [], 0]]); }
      return framedSections('WIFISTAT', [
        ['STATUS', ['Wifi is not connected'], 0],
        ['CONFIG', ['ID: 0 SSID: "Existing"', ' NetworkSelectionDisableReason: NETWORK_SELECTION_DISABLED_BY_WRONG_PASSWORD'], 0],
      ]);
    },
  });
  assert.equal(wrongPreExisting.status, 'wrong_password');
  assert.equal(preExistingForgotten.length, 0, 'a pre-existing saved network must never be forgotten');

  // 2c. Timeout on unreachable network forgets newly added netId; IPv6-only connected preserves it.
  const timeoutForgotten = [];
  let tList = 0;
  const timedOut = await joinPanelWifiNetwork({}, () => nonce, 8888, {
    ssid: 'FarAway',
    security: 'open',
    password: '',
    androidSdk: 34,
    timeoutMs: 10,
    pollIntervalMs: 0,
    now: (() => { let t = 0; return () => { t += 20; return t; }; })(),
    sleep: async () => true,
    readAddress: async () => ({ status: 'no_network', address: null, url: null }),
    runShell: async (_adb, cmd) => {
      if (cmd.includes('list-networks')) {
        tList++;
        return framedSections('WIFILIST', [['LIST', tList === 1 ? ['0  Existing  wpa2'] : ['0  Existing  wpa2', '5  FarAway  open'], 0]]);
      }
      if (cmd.includes('connect-network')) return framedSections('WIFICONN', [['ENABLE', [], 0], ['CONNECT', ['Connection initiated '], 0]]);
      if (cmd.includes('forget-network')) { timeoutForgotten.push(cmd); return framedSections('WIFIFORG', [['FORGET', [], 0]]); }
      return framedSections('WIFISTAT', [['STATUS', ['Wifi is not connected'], 0], ['CONFIG', ['ID: 5 SSID: "FarAway"'], 0]]);
    },
  });
  assert.equal(timedOut.status, 'failed');
  assert.equal(timeoutForgotten.length, 1);
  assert.ok(timeoutForgotten[0].includes('forget-network 5'));

  const ipv6Forgotten = [];
  let vList = 0;
  const ipv6Only = await joinPanelWifiNetwork({}, () => nonce, 8888, {
    ssid: 'Ipv6Only',
    security: 'open',
    password: '',
    androidSdk: 34,
    timeoutMs: 10,
    pollIntervalMs: 0,
    now: (() => { let t = 0; return () => { t += 20; return t; }; })(),
    sleep: async () => true,
    readAddress: async () => ({ status: 'address_not_found', address: null, url: null }),
    runShell: async (_adb, cmd) => {
      if (cmd.includes('list-networks')) {
        vList++;
        return framedSections('WIFILIST', [['LIST', vList === 1 ? [] : ['6  Ipv6Only  open'], 0]]);
      }
      if (cmd.includes('connect-network')) return framedSections('WIFICONN', [['ENABLE', [], 0], ['CONNECT', ['Connection initiated '], 0]]);
      if (cmd.includes('forget-network')) { ipv6Forgotten.push(cmd); return framedSections('WIFIFORG', [['FORGET', [], 0]]); }
      return framedSections('WIFISTAT', [['STATUS', ['Wifi is connected to "Ipv6Only"'], 0], ['CONFIG', ['ID: 6 SSID: "Ipv6Only"'], 0]]);
    },
  });
  assert.equal(ipv6Only.status, 'address_not_found');
  assert.equal(ipv6Forgotten.length, 0, 'connected IPv6-only Wi-Fi is preserved');

  // 3. Abort during silent USB read exits immediately and never issues forget-network.
  const abort = new AbortController();
  const postAbortCmds = [];
  let aborted = false;
  const pendingAbort = joinPanelWifiNetwork({}, () => nonce, 8888, {
    ssid: 'Home IoT',
    security: 'wpa2',
    password: 'SomePassword99',
    androidSdk: 34,
    signal: abort.signal,
    pollIntervalMs: 0,
    readAddress: () => new Promise(() => {}),
    runShell: async (_adb, cmd) => {
      if (aborted) postAbortCmds.push(cmd);
      if (cmd.includes('list-networks')) return framedSections('WIFILIST', [['LIST', ['0  Existing  wpa2'], 0]]);
      return framedSections('WIFICONN', [['ENABLE', [], 0], ['CONNECT', ['Connection initiated '], 0]]);
    },
  });
  for (let i = 0; i < 6; i++) await new Promise(resolve => setImmediate(resolve));
  const t0 = performance.now();
  aborted = true;
  abort.abort();
  const abortRes = await pendingAbort;
  assert.equal(abortRes.status, 'aborted');
  assert.ok(performance.now() - t0 < 250);
  assert.equal(postAbortCmds.length, 0, 'no shell command may run after abort');

  // 4. Hidden network on Android 11 refuses cleanly without touching USB.
  let hiddenCalls = 0;
  const hidden11 = await joinPanelWifiNetwork({}, () => nonce, 8888, {
    ssid: 'SecretNet',
    security: 'wpa2',
    password: 'SomePassword99',
    hidden: true,
    androidSdk: 30,
    runShell: async () => { hiddenCalls++; return ''; },
  });
  assert.equal(hidden11.status, 'hidden_unsupported');
  assert.equal(hiddenCalls, 0);
});

test('joinPanelWifiNetwork proves the selected Wi-Fi network before setting wifiVerified, keeps Ethernet setup available, and forgets only the requested SSID', async () => {
  // 1. Ethernet DHCP arrives on tick 1 during a failed Wi-Fi join: setup stays available,
  //    wifiVerified is false so credentials are never saved, and ONLY Home IoT's new ID (4) is forgotten.
  const ethForgotten = [];
  let ethLists = 0;
  const ethRes = await joinPanelWifiNetwork({}, () => nonce, 8888, {
    ssid: 'Home IoT',
    security: 'wpa2',
    password: 'MistypedPassword99',
    androidSdk: 34,
    pollIntervalMs: 0,
    sleep: async () => true,
    readAddress: async () => ({ status: 'ready', address: '192.168.1.60', url: 'http://192.168.1.60:8888/setup' }),
    runShell: async (_adb, cmd) => {
      if (cmd.includes('list-networks')) {
        ethLists++;
        return framedSections('WIFILIST', [['LIST', ethLists === 1
          ? ['0  Existing  wpa2']
          : ['0  Existing  wpa2', '3  OtherNet  wpa2', '4  Home IoT  wpa2'], 0]]);
      }
      if (cmd.includes('connect-network')) {
        return framedSections('WIFICONN', [['ENABLE', [], 0], ['CONNECT', ['Connection initiated '], 0]]);
      }
      if (cmd.includes('forget-network')) {
        ethForgotten.push(cmd);
        return framedSections('WIFIFORG', [['FORGET', [], 0]]);
      }
      return framedSections('WIFISTAT', [
        ['STATUS', ['Wifi is enabled', 'Wifi is not connected'], 0],
        ['CONFIG', ['ID: 4 SSID: "Home IoT"', ' NetworkSelectionDisableReason: NETWORK_SELECTION_DISABLED_BY_WRONG_PASSWORD'], 0],
      ]);
    },
  });
  assert.equal(ethRes.status, 'ready');
  assert.equal(ethRes.wifiVerified, false, 'Ethernet address without selected SSID association never verifies Wi-Fi');
  assert.equal(ethRes.addressResult.url, 'http://192.168.1.60:8888/setup');
  assert.equal(ethForgotten.length, 1);
  assert.ok(ethForgotten[0].includes('forget-network 4'));
  assert.equal(ethForgotten[0].includes('forget-network 3'), false);
  assert.equal(ethForgotten[0].includes('forget-network 0'), false);

  // 2. Ethernet DHCP arrives on the final post-loop probe after timeout: same unverified ready contract.
  let finalAddrCalls = 0;
  const finalForgotten = [];
  let finalLists = 0;
  const finalEth = await joinPanelWifiNetwork({}, () => nonce, 8888, {
    ssid: 'Home IoT',
    security: 'wpa2',
    password: 'MistypedPassword99',
    androidSdk: 34,
    timeoutMs: 10,
    pollIntervalMs: 0,
    now: (() => { let t = 0; return () => { t += 20; return t; }; })(),
    sleep: async () => true,
    readAddress: async () => {
      finalAddrCalls++;
      return finalAddrCalls >= 2
        ? { status: 'ready', address: '192.168.1.61', url: 'http://192.168.1.61:8888/setup' }
        : { status: 'no_network', address: null, url: null };
    },
    runShell: async (_adb, cmd) => {
      if (cmd.includes('list-networks')) {
        finalLists++;
        return framedSections('WIFILIST', [['LIST', finalLists === 1 ? [] : ['5  Home IoT  wpa2'], 0]]);
      }
      if (cmd.includes('connect-network')) {
        return framedSections('WIFICONN', [['ENABLE', [], 0], ['CONNECT', ['Connection initiated '], 0]]);
      }
      if (cmd.includes('forget-network')) {
        finalForgotten.push(cmd);
        return framedSections('WIFIFORG', [['FORGET', [], 0]]);
      }
      return framedSections('WIFISTAT', [
        ['STATUS', ['Wifi is enabled', 'Wifi is not connected'], 0],
        ['CONFIG', ['ID: 5 SSID: "Home IoT"'], 0],
      ]);
    },
  });
  assert.equal(finalEth.status, 'ready');
  assert.equal(finalEth.wifiVerified, false);
  assert.equal(finalEth.addressResult.url, 'http://192.168.1.61:8888/setup');
  assert.equal(finalForgotten.length, 1);
  assert.ok(finalForgotten[0].includes('forget-network 5'));

  // 3. A different Wi-Fi network ("Guest") connects instead of "Home IoT": setup opens, credentials NOT verified.
  const otherForgotten = [];
  let otherLists = 0;
  const otherWifi = await joinPanelWifiNetwork({}, () => nonce, 8888, {
    ssid: 'Home IoT',
    security: 'wpa2',
    password: 'WrongPassword99',
    androidSdk: 34,
    pollIntervalMs: 0,
    sleep: async () => true,
    readAddress: async () => ({ status: 'ready', address: '192.168.2.20', url: 'http://192.168.2.20:8888/setup' }),
    runShell: async (_adb, cmd) => {
      if (cmd.includes('list-networks')) {
        otherLists++;
        return framedSections('WIFILIST', [['LIST', otherLists === 1 ? ['0  Guest  open'] : ['0  Guest  open', '6  Home IoT  wpa2'], 0]]);
      }
      if (cmd.includes('connect-network')) {
        return framedSections('WIFICONN', [['ENABLE', [], 0], ['CONNECT', ['Connection initiated '], 0]]);
      }
      if (cmd.includes('forget-network')) {
        otherForgotten.push(cmd);
        return framedSections('WIFIFORG', [['FORGET', [], 0]]);
      }
      return framedSections('WIFISTAT', [
        ['STATUS', ['Wifi is enabled', 'Wifi is connected to "Guest"', 'Supplicant state: COMPLETED'], 0],
        ['CONFIG', ['ID: 6 SSID: "Home IoT"'], 0],
      ]);
    },
  });
  assert.equal(otherWifi.status, 'ready');
  assert.equal(otherWifi.wifiVerified, false, 'association to a different SSID must not verify requested credentials');
  assert.equal(otherWifi.addressResult.url, 'http://192.168.2.20:8888/setup');
  assert.equal(otherForgotten.length, 1);
  assert.ok(otherForgotten[0].includes('forget-network 6'));

  // 4. Status command fails while ready arrives: fails closed (wifiVerified=false), still opens setup.
  const statusFail = await joinPanelWifiNetwork({}, () => nonce, 8888, {
    ssid: 'Home IoT',
    security: 'wpa2',
    password: 'SomePassword99',
    androidSdk: 34,
    pollIntervalMs: 0,
    sleep: async () => true,
    readAddress: async () => ({ status: 'ready', address: '192.168.1.70', url: 'http://192.168.1.70:8888/setup' }),
    runShell: async (_adb, cmd) => {
      if (cmd.includes('list-networks')) return framedSections('WIFILIST', [['LIST', [], 0]]);
      if (cmd.includes('connect-network')) return framedSections('WIFICONN', [['ENABLE', [], 0], ['CONNECT', ['Connection initiated '], 0]]);
      return framedSections('WIFISTAT', [['STATUS', [], 255]]);
    },
  });
  assert.equal(statusFail.status, 'ready');
  assert.equal(statusFail.wifiVerified, false);
  assert.equal(statusFail.addressResult.url, 'http://192.168.1.70:8888/setup');

  // 5. IPv6-only on a DIFFERENT SSID does not falsely preserve the failed requested SSID.
  const otherV6Forgotten = [];
  let v6Lists = 0;
  const otherV6 = await joinPanelWifiNetwork({}, () => nonce, 8888, {
    ssid: 'Home IoT',
    security: 'wpa2',
    password: 'SomePassword99',
    androidSdk: 34,
    timeoutMs: 10,
    pollIntervalMs: 0,
    now: (() => { let t = 0; return () => { t += 20; return t; }; })(),
    sleep: async () => true,
    readAddress: async () => ({ status: 'address_not_found', address: null, url: null }),
    runShell: async (_adb, cmd) => {
      if (cmd.includes('list-networks')) {
        v6Lists++;
        return framedSections('WIFILIST', [['LIST', v6Lists === 1 ? ['0  Guest  open'] : ['0  Guest  open', '7  Home IoT  wpa2'], 0]]);
      }
      if (cmd.includes('connect-network')) return framedSections('WIFICONN', [['ENABLE', [], 0], ['CONNECT', ['Connection initiated '], 0]]);
      if (cmd.includes('forget-network')) {
        otherV6Forgotten.push(cmd);
        return framedSections('WIFIFORG', [['FORGET', [], 0]]);
      }
      return framedSections('WIFISTAT', [
        ['STATUS', ['Wifi is enabled', 'Wifi is connected to "Guest"'], 0],
        ['CONFIG', ['ID: 7 SSID: "Home IoT"'], 0],
      ]);
    },
  });
  assert.equal(otherV6.status, 'failed');
  assert.equal(otherV6Forgotten.length, 1);
  assert.ok(otherV6Forgotten[0].includes('forget-network 7'));
});
