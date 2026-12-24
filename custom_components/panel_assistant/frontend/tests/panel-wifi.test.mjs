import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import {
  WIFI_SETTINGS_ACTIONS,
  buildOpenWifiSettingsCommand,
  openPanelWifiSettings,
  parseOpenWifiSettings,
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
