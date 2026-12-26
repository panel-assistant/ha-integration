import test from 'node:test';
import assert from 'node:assert/strict';
import {
  joinPanelWifiNetwork,
  scanPanelWifiNetworks,
  supportsHiddenWifi,
  supportsInBrowserWifi,
  usesAppLoopbackWifi,
} from '../src/panel-wifi.mjs';

const nonce = 'c'.repeat(32);

function httpResponse(status, body) {
  const payload = typeof body === 'string' ? body : JSON.stringify(body);
  const bytes = new TextEncoder().encode(payload);
  return `HTTP/1.1 ${status} OK\r\nContent-Type: application/json\r\nCache-Control: no-store\r\nContent-Length: ${bytes.length}\r\n\r\n${payload}`;
}

function loopbackHttpAdb(handler) {
  const requests = [];
  const shellCalls = [];
  const adb = {
    async createSocket(service) {
      if (service.startsWith('shell:')) {
        shellCalls.push(service);
        throw new Error('unexpected_shell_call');
      }
      assert.equal(service, 'tcp:8888\0');
      const written = [];
      let respond;
      const responseReady = new Promise(resolve => { respond = resolve; });
      return {
        writable: new WritableStream({
          write(chunk) {
            written.push(new TextDecoder().decode(chunk));
            const raw = written.join('');
            const split = raw.indexOf('\r\n\r\n');
            if (split < 0) return;
            const head = raw.slice(0, split);
            const [method, path] = head.split('\r\n')[0].split(' ');
            const clMatch = /Content-Length:\s*(\d+)/i.exec(head);
            const need = clMatch ? Number(clMatch[1]) : 0;
            const body = raw.slice(split + 4);
            if (new TextEncoder().encode(body).length < need) return;
            const parsedBody = body ? JSON.parse(body) : null;
            requests.push({ method, path, body: parsedBody });
            respond(handler(method, path, parsedBody));
          },
        }),
        close: async () => {},
        readable: new ReadableStream({
          async start(controller) {
            const reply = await responseReady;
            controller.enqueue(new TextEncoder().encode(reply));
            controller.close();
          },
        }),
      };
    },
  };
  return { adb, requests, shellCalls };
}

test('Android 8-10 SDK capability gates admit SDK 26-29 loopback Wi-Fi and hidden networks while Android 11+ uses cmd wifi', () => {
  assert.equal(usesAppLoopbackWifi(25), false);
  assert.equal(usesAppLoopbackWifi(26), true);
  assert.equal(usesAppLoopbackWifi(27), true);
  assert.equal(usesAppLoopbackWifi(28), true);
  assert.equal(usesAppLoopbackWifi(29), true);
  assert.equal(usesAppLoopbackWifi(30), false);
  assert.equal(supportsInBrowserWifi(25), false);
  assert.equal(supportsInBrowserWifi(26), true);
  assert.equal(supportsInBrowserWifi(27), true);
  assert.equal(supportsInBrowserWifi(28), true);
  assert.equal(supportsInBrowserWifi(29), true);
  assert.equal(supportsInBrowserWifi(30), true);
  assert.equal(supportsHiddenWifi(26), true);
  assert.equal(supportsHiddenWifi(27), true);
  assert.equal(supportsHiddenWifi(28), true);
  assert.equal(supportsHiddenWifi(29), true);
  assert.equal(supportsHiddenWifi(30), false);
});

test('Android 8 USB route scans and joins over loopback tcp:8888 without shell password exposure and falls back on older APKs', async () => {
  // 1. Older APK returning 404 on /api/v1/wifi/status falls back cleanly without quarantining.
  let quarantined = 0;
  const oldApk = loopbackHttpAdb(() => httpResponse(404, { error: 'not_found' }));
  const oldScan = await scanPanelWifiNetworks(oldApk.adb, () => nonce, {
    androidSdk: 27,
    port: 8888,
    quarantine: () => { quarantined++; },
  });
  assert.deepEqual(oldScan, { ok: false, networks: [] });
  assert.equal(quarantined, 0);

  // 2. Scan-restricted (location off on Android 8.1) returns immediately with empty list so manual entry works.
  let slept = 0;
  const restricted = loopbackHttpAdb((method, path) => {
    if (method === 'GET' && path === '/api/v1/wifi/status') {
      return httpResponse(200, { supported: true, sdk: 27, securities: ['open', 'wpa2'], hidden_supported: true });
    }
    if (method === 'POST' && path === '/api/v1/wifi/scan') {
      return httpResponse(200, { ok: true, scan_restricted: true, networks: [] });
    }
    return httpResponse(404, {});
  });
  const restrictedScan = await scanPanelWifiNetworks(restricted.adb, () => nonce, {
    androidSdk: 27,
    port: 8888,
    sleep: async () => { slept++; return true; },
  });
  assert.equal(restrictedScan.ok, true);
  assert.equal(restrictedScan.scanRestricted, true);
  assert.deepEqual(restrictedScan.networks, []);
  assert.equal(slept, 0);

  // 3. Full happy path on Android 8.1 with redacted <unknown ssid> verified by connected_net_id.
  const secret = 'Android8Secret!';
  const happy = loopbackHttpAdb((method, path, body) => {
    if (method === 'GET' && path === '/api/v1/wifi/status') {
      return httpResponse(200, { supported: true, sdk: 27, securities: ['open', 'wpa2'], hidden_supported: true });
    }
    if (method === 'POST' && path === '/api/v1/wifi/scan') {
      return httpResponse(200, {
        ok: true,
        scan_restricted: false,
        networks: [{ ssid: 'Home_IoT', rssi: -50, security: 'wpa2' }],
      });
    }
    if (method === 'POST' && path === '/api/v1/wifi/join') {
      assert.equal(body.ssid, 'Home_IoT');
      assert.equal(body.security, 'wpa2');
      assert.equal(body.password, secret);
      assert.equal(body.hidden, true);
      return httpResponse(200, { ok: true, status: 'initiated', net_id: 4, added: true });
    }
    if (method === 'GET' && path === '/api/v1/wifi/status?net_id=4') {
      return httpResponse(200, {
        supported: true,
        sdk: 27,
        wifi_enabled: true,
        connected: true,
        connected_ssid: null,
        connected_net_id: 4,
        supplicant_state: 'COMPLETED',
        wrong_password: false,
      });
    }
    return httpResponse(404, {});
  });
  const scanRes = await scanPanelWifiNetworks(happy.adb, () => nonce, { androidSdk: 27, port: 8888 });
  assert.equal(scanRes.ok, true);
  assert.equal(scanRes.networks[0].ssid, 'Home_IoT');

  let addrStep = 0;
  const phases = [];
  const joined = await joinPanelWifiNetwork(happy.adb, () => nonce, 8888, {
    ssid: 'Home_IoT',
    security: 'wpa2',
    password: secret,
    hidden: true,
    androidSdk: 27,
    pollIntervalMs: 0,
    sleep: async () => true,
    onPhase: p => phases.push(p),
    readAddress: async () => {
      addrStep++;
      if (addrStep === 1) return { status: 'no_network', address: null, url: null };
      return { status: 'ready', address: '192.168.1.81', url: 'http://192.168.1.81:8888/setup' };
    },
  });
  assert.equal(joined.status, 'ready');
  assert.equal(joined.wifiVerified, true);
  assert.equal(joined.addressResult.url, 'http://192.168.1.81:8888/setup');
  assert.deepEqual(phases, ['connecting', 'waiting_address']);
  assert.equal(happy.shellCalls.length, 0, 'Android 8 join must never send password over ADB shell');
});

test('Android 8 USB route forgets only session-added ID on wrong password or Ethernet mismatch, preserves on inconclusive status, and reports unsupported security', async () => {
  // 1. Wrong password forgets added net_id=6.
  const wrongForgots = [];
  const wrong = await joinPanelWifiNetwork({}, () => nonce, 8888, {
    ssid: 'Home_IoT',
    security: 'wpa2',
    password: 'WrongPassword1',
    androidSdk: 27,
    pollIntervalMs: 0,
    sleep: async () => true,
    readAddress: async () => ({ status: 'no_network', address: null, url: null }),
    requestJson: async (_adb, path, opts) => {
      if (path === '/api/v1/wifi/join') return { status: 200, data: { ok: true, net_id: 6, added: true } };
      if (path === '/api/v1/wifi/status?net_id=6') {
        return { status: 200, data: { connected: false, connected_ssid: null, connected_net_id: null, wrong_password: true } };
      }
      if (path === '/api/v1/wifi/forget') {
        wrongForgots.push(opts.request);
        return { status: 200, data: { ok: true, removed: true } };
      }
      return { status: 404, data: {} };
    },
  });
  assert.equal(wrong.status, 'wrong_password');
  assert.deepEqual(wrongForgots, [{ net_id: 6 }]);

  // 2. Pre-existing network (added: false) is NEVER forgotten on wrong password.
  const preExistingForgots = [];
  const preWrong = await joinPanelWifiNetwork({}, () => nonce, 8888, {
    ssid: 'Home_IoT',
    security: 'wpa2',
    password: 'WrongPassword1',
    androidSdk: 27,
    pollIntervalMs: 0,
    sleep: async () => true,
    readAddress: async () => ({ status: 'no_network', address: null, url: null }),
    requestJson: async (_adb, path, opts) => {
      if (path === '/api/v1/wifi/join') return { status: 200, data: { ok: true, net_id: 1, added: false } };
      if (path === '/api/v1/wifi/status?net_id=1') {
        return { status: 200, data: { connected: false, connected_ssid: null, connected_net_id: null, wrong_password: true } };
      }
      if (path === '/api/v1/wifi/forget') {
        preExistingForgots.push(opts.request);
        return { status: 200, data: { ok: true, removed: true } };
      }
      return { status: 404, data: {} };
    },
  });
  assert.equal(preWrong.status, 'wrong_password');
  assert.deepEqual(preExistingForgots, []);

  // 3. Ready address with failed/inconclusive final status preserves added network and does not verify credentials.
  const incForgots = [];
  const inc = await joinPanelWifiNetwork({}, () => nonce, 8888, {
    ssid: 'Home_IoT',
    security: 'wpa2',
    password: 'GoodPassword1',
    androidSdk: 27,
    pollIntervalMs: 0,
    sleep: async () => true,
    readAddress: async () => ({ status: 'ready', address: '192.168.1.82', url: 'http://192.168.1.82:8888/setup' }),
    requestJson: async (_adb, path, opts) => {
      if (path === '/api/v1/wifi/join') return { status: 200, data: { ok: true, net_id: 7, added: true } };
      if (path === '/api/v1/wifi/forget') {
        incForgots.push(opts.request);
        return { status: 200, data: { ok: true, removed: true } };
      }
      throw new Error('health_unavailable');
    },
  });
  assert.equal(inc.status, 'ready');
  assert.equal(inc.wifiVerified, false);
  assert.deepEqual(incForgots, []);

  // 4. Ready address while Wi-Fi is disconnected (e.g. Ethernet): keep setup available,
  // never call /forget once a ready LAN address arrived, and never verify unconfirmed credentials.
  const ethForgots = [];
  const eth = await joinPanelWifiNetwork({}, () => nonce, 8888, {
    ssid: 'Home_IoT',
    security: 'wpa2',
    password: 'WrongPassword1',
    androidSdk: 27,
    pollIntervalMs: 0,
    sleep: async () => true,
    readAddress: async () => ({ status: 'ready', address: '192.168.1.83', url: 'http://192.168.1.83:8888/setup' }),
    requestJson: async (_adb, path, opts) => {
      if (path === '/api/v1/wifi/join') return { status: 200, data: { ok: true, net_id: 8, added: true } };
      if (path === '/api/v1/wifi/status?net_id=8') {
        return {
          status: 200,
          data: {
            connected: false,
            supplicant_state: 'DISCONNECTED',
            connected_ssid: null,
            connected_net_id: null,
            wrong_password: false,
          },
        };
      }
      if (path === '/api/v1/wifi/forget') {
        ethForgots.push(opts.request);
        return { status: 200, data: { ok: true, removed: true } };
      }
      return { status: 404, data: {} };
    },
  });
  assert.equal(eth.status, 'ready');
  assert.equal(eth.wifiVerified, false);
  assert.deepEqual(ethForgots, []);

  // 5. Timeout with no ready address forgets ONLY newly added net_id=11.
  const timeoutForgots = [];
  let ticks = 0;
  const timedOut = await joinPanelWifiNetwork({}, () => nonce, 8888, {
    ssid: 'Home_IoT',
    security: 'wpa2',
    password: 'TimedOutPass1',
    androidSdk: 27,
    timeoutMs: 10,
    pollIntervalMs: 0,
    now: () => { ticks += 20; return ticks; },
    sleep: async () => true,
    readAddress: async () => ({ status: 'no_network', address: null, url: null }),
    requestJson: async (_adb, path, opts) => {
      if (path === '/api/v1/wifi/join') return { status: 200, data: { ok: true, net_id: 11, added: true } };
      if (path === '/api/v1/wifi/status?net_id=11') {
        return { status: 200, data: { connected: false, supplicant_state: 'SCANNING', connected_ssid: null, connected_net_id: null, wrong_password: false } };
      }
      if (path === '/api/v1/wifi/forget') {
        timeoutForgots.push(opts.request);
        return { status: 200, data: { ok: true, removed: true } };
      }
      return { status: 404, data: {} };
    },
  });
  assert.equal(timedOut.status, 'failed');
  assert.deepEqual(timeoutForgots, [{ net_id: 11 }]);

  // 5b. Timeout while connected (e.g. COMPLETED on added net_id=4 during slow DHCP)
  // preserves the joined network without calling /forget and keeps credentials unsaved.
  const slowDhcpForgots = [];
  let slowTicks = 0;
  const slowDhcp = await joinPanelWifiNetwork({}, () => nonce, 8888, {
    ssid: 'Home_IoT',
    security: 'wpa2',
    password: 'SlowDhcpPass1',
    androidSdk: 27,
    timeoutMs: 10,
    pollIntervalMs: 0,
    now: () => { slowTicks += 20; return slowTicks; },
    sleep: async () => true,
    readAddress: async () => ({ status: 'no_network', address: null, url: null }),
    requestJson: async (_adb, path, opts) => {
      if (path === '/api/v1/wifi/join') return { status: 200, data: { ok: true, net_id: 4, added: true } };
      if (path === '/api/v1/wifi/status?net_id=4') {
        return {
          status: 200,
          data: {
            wifi_enabled: true,
            connected: true,
            supplicant_state: 'COMPLETED',
            connected_ssid: null,
            connected_net_id: 4,
            wrong_password: false,
          },
        };
      }
      if (path === '/api/v1/wifi/forget') {
        slowDhcpForgots.push(opts.request);
        return { status: 200, data: { ok: true, removed: true } };
      }
      return { status: 404, data: {} };
    },
  });
  assert.equal(slowDhcp.status, 'failed');
  assert.equal(slowDhcp.wifiVerified, false);
  assert.deepEqual(slowDhcpForgots, []);

  // 6. WPA3 on Android 8 maps cleanly to unsupported_security.
  const wpa3 = await joinPanelWifiNetwork({}, () => nonce, 8888, {
    ssid: 'Home_WPA3',
    security: 'wpa3',
    password: 'Wpa3Password1',
    androidSdk: 27,
    requestJson: async () => ({ status: 400, data: { error: 'unsupported_security' } }),
  });
  assert.equal(wpa3.status, 'unsupported_security');
});

test('Android 8 USB route never calls /forget after a ready LAN address arrives and keeps unverified states unsaved', async () => {
  const runCase = async statusData => {
    const forgots = [];
    const result = await joinPanelWifiNetwork({}, () => nonce, 8888, {
      ssid: 'Home_IoT',
      security: 'wpa2',
      password: 'GoodPassword1',
      androidSdk: 27,
      pollIntervalMs: 0,
      sleep: async () => true,
      readAddress: async () => ({ status: 'ready', address: '192.168.1.84', url: 'http://192.168.1.84:8888/setup' }),
      requestJson: async (_adb, path, opts) => {
        if (path === '/api/v1/wifi/join') return { status: 200, data: { ok: true, net_id: 9, added: true } };
        if (path === '/api/v1/wifi/status?net_id=9') return { status: 200, data: statusData };
        if (path === '/api/v1/wifi/forget') {
          forgots.push(opts.request);
          return { status: 200, data: { ok: true, removed: true } };
        }
        return { status: 404, data: {} };
      },
    });
    return { result, forgots };
  };

  for (const [label, statusData] of [
    ['200 UNKNOWN', { wifi_enabled: false, connected: false, supplicant_state: 'UNKNOWN', connected_ssid: null, connected_net_id: null, wrong_password: false }],
    ['COMPLETED no identities', { wifi_enabled: true, connected: true, supplicant_state: 'COMPLETED', connected_ssid: null, connected_net_id: null, wrong_password: false }],
    ['COMPLETED no identities + latched wrong_password', { wifi_enabled: true, connected: true, supplicant_state: 'COMPLETED', connected_ssid: null, connected_net_id: null, wrong_password: true }],
    ['COMPLETED target + latched wrong_password', { wifi_enabled: true, connected: true, supplicant_state: 'COMPLETED', connected_ssid: 'Home_IoT', connected_net_id: 9, wrong_password: true }],
    ['COMPLETED net_id + latched wrong_password', { wifi_enabled: true, connected: true, supplicant_state: 'COMPLETED', connected_ssid: null, connected_net_id: 9, wrong_password: true }],
    ['ASSOCIATING', { wifi_enabled: true, connected: false, supplicant_state: 'ASSOCIATING', connected_ssid: null, connected_net_id: null, wrong_password: false }],
    ['FOUR_WAY_HANDSHAKE', { wifi_enabled: true, connected: false, supplicant_state: 'FOUR_WAY_HANDSHAKE', connected_ssid: null, connected_net_id: null, wrong_password: false }],
    ['different SSID', { wifi_enabled: true, connected: true, supplicant_state: 'COMPLETED', connected_ssid: 'Guest_Net', connected_net_id: 1, wrong_password: false }],
    ['different net_id', { wifi_enabled: true, connected: true, supplicant_state: 'COMPLETED', connected_ssid: null, connected_net_id: 1, wrong_password: false }],
  ]) {
    const out = await runCase(statusData);
    assert.equal(out.result.status, 'ready', label);
    assert.equal(out.result.wifiVerified, false, `${label} must stay unverified`);
    assert.deepEqual(out.forgots, [], `${label} must never call /forget after ready address`);
  }

  // Poll loop before DHCP arrives with connected=true + null identities + latched wrong_password
  // must preserve the working connection without calling /forget.
  const loopForgots = [];
  let addrCalls = 0;
  const loopContra = await joinPanelWifiNetwork({}, () => nonce, 8888, {
    ssid: 'Home_IoT',
    security: 'wpa2',
    password: 'GoodPassword1',
    androidSdk: 27,
    pollIntervalMs: 0,
    sleep: async () => true,
    readAddress: async () => {
      addrCalls++;
      return addrCalls === 1
        ? { status: 'no_network', address: null, url: null }
        : { status: 'ready', address: '192.168.1.85', url: 'http://192.168.1.85:8888/setup' };
    },
    requestJson: async (_adb, path, opts) => {
      if (path === '/api/v1/wifi/join') return { status: 200, data: { ok: true, net_id: 9, added: true } };
      if (path === '/api/v1/wifi/status?net_id=9') {
        return {
          status: 200,
          data: {
            wifi_enabled: true,
            connected: true,
            supplicant_state: 'COMPLETED',
            connected_ssid: null,
            connected_net_id: null,
            wrong_password: true,
          },
        };
      }
      if (path === '/api/v1/wifi/forget') {
        loopForgots.push(opts.request);
        return { status: 200, data: { ok: true, removed: true } };
      }
      return { status: 404, data: {} };
    },
  });
  assert.equal(loopContra.status, 'ready');
  assert.equal(loopContra.wifiVerified, false);
  assert.deepEqual(loopForgots, []);
});

test('Android 8 USB route never writes a password-bearing join when Skip aborts during a delayed createSocket', async () => {
  const abort = new AbortController();
  let resolveSocket;
  let writes = 0;
  let closed = 0;
  let quarantined = 0;
  const adb = {
    createSocket(service) {
      assert.equal(service, 'tcp:8888\0');
      return new Promise(resolve => { resolveSocket = resolve; });
    },
  };
  const pending = joinPanelWifiNetwork(adb, () => nonce, 8888, {
    ssid: 'Home_IoT',
    security: 'wpa2',
    password: 'DoNotSendAfterSkip!',
    androidSdk: 27,
    signal: abort.signal,
    quarantine: () => { quarantined++; },
  });
  await new Promise(resolve => setImmediate(resolve));
  abort.abort();
  const outcome = await pending;
  assert.equal(outcome.status, 'aborted');

  // Now the delayed ADB socket finally opens after Skip already aborted.
  resolveSocket({
    writable: new WritableStream({
      write() { writes++; },
    }),
    close: async () => { closed++; },
    readable: new ReadableStream({ start(c) { c.close(); } }),
  });
  await new Promise(resolve => setTimeout(resolve, 20));
  assert.equal(writes, 0, 'aborted join must never write password-bearing request to late socket');
  assert.equal(closed, 1, 'late socket must be closed cleanly');
  assert.equal(quarantined, 0, 'owner abort must not quarantine USB session');
});

test('Android 9 USB route scans, verifies redacted SSID by net_id, refuses WPA3, and falls back cleanly on older APKs', async () => {
  // 1. Older APK returning 501 on Android 9 falls back cleanly without quarantining.
  let quarantined = 0;
  const oldApk = loopbackHttpAdb(() => httpResponse(501, { error: 'unsupported' }));
  const scanOld = await scanPanelWifiNetworks(oldApk.adb, () => nonce, {
    androidSdk: 28,
    port: 8888,
    quarantine: () => { quarantined++; },
  });
  assert.equal(scanOld.ok, false);
  assert.deepEqual(scanOld.networks, []);
  assert.equal(quarantined, 0);
  assert.deepEqual(oldApk.shellCalls, []);

  // 2. Android 9 scan + join over real loopback socket verifies redacted <unknown ssid> by net_id.
  const secret = 'Android9Secret!88';
  const happy = loopbackHttpAdb((method, path, body) => {
    if (method === 'POST' && path === '/api/v1/wifi/scan') {
      return httpResponse(200, {
        ok: true,
        scan_restricted: false,
        networks: [{ ssid: 'PieNet', rssi: -55, security: 'wpa2' }],
      });
    }
    if (method === 'POST' && path === '/api/v1/wifi/join') {
      assert.equal(body.ssid, 'PieNet');
      assert.equal(body.password, secret);
      assert.equal(body.hidden, true);
      return httpResponse(200, { ok: true, status: 'initiated', net_id: 6, added: true });
    }
    if (method === 'GET' && path === '/api/v1/wifi/status?net_id=6') {
      return httpResponse(200, {
        supported: true,
        sdk: 28,
        wifi_enabled: true,
        connected: true,
        connected_ssid: null,
        connected_net_id: 6,
        supplicant_state: 'COMPLETED',
        wrong_password: false,
      });
    }
    return httpResponse(404, { error: 'not_found' });
  });

  const scanned = await scanPanelWifiNetworks(happy.adb, () => nonce, { androidSdk: 28, port: 8888 });
  assert.equal(scanned.ok, true);
  assert.deepEqual(scanned.networks, [{ ssid: 'PieNet', rssi: -55, security: 'wpa2' }]);

  const joined = await joinPanelWifiNetwork(happy.adb, () => nonce, 8888, {
    ssid: 'PieNet',
    security: 'wpa2',
    password: secret,
    hidden: true,
    androidSdk: 28,
    pollIntervalMs: 0,
    sleep: async () => true,
    readAddress: async () => ({ status: 'ready', address: '192.168.1.91', url: 'http://192.168.1.91:8888/setup' }),
  });
  assert.equal(joined.status, 'ready');
  assert.equal(joined.wifiVerified, true);
  assert.deepEqual(happy.shellCalls, []);

  // 3. WPA3 on Android 9 maps cleanly to unsupported_security.
  const wpa3 = await joinPanelWifiNetwork({}, () => nonce, 8888, {
    ssid: 'PieWpa3',
    security: 'wpa3',
    password: 'Wpa3Password1',
    androidSdk: 28,
    requestJson: async () => ({ status: 400, data: { error: 'unsupported_security' } }),
  });
  assert.equal(wpa3.status, 'unsupported_security');

  // 4. Slow DHCP whose final status poll is unavailable must preserve the added
  // network whether the earlier poll saw COMPLETED or DISCONNECTED (only current
  // explicit disconnection evidence allows timeout /forget).
  for (const firstPoll of [
    {
      wifi_enabled: true,
      connected: true,
      supplicant_state: 'COMPLETED',
      connected_ssid: null,
      connected_net_id: 6,
      wrong_password: false,
    },
    {
      wifi_enabled: true,
      connected: false,
      supplicant_state: 'DISCONNECTED',
      connected_ssid: null,
      connected_net_id: null,
      wrong_password: false,
    },
  ]) {
    const lateUnavailableForgots = [];
    let pollIdx = 0;
    let clock = 0;
    const lateUnavailable = await joinPanelWifiNetwork({}, () => nonce, 8888, {
      ssid: 'PieNet',
      security: 'wpa2',
      password: 'SlowDhcpPass9',
      androidSdk: 28,
      timeoutMs: 15,
      pollIntervalMs: 0,
      now: () => { clock += 10; return clock; },
      sleep: async () => true,
      readAddress: async () => ({ status: 'no_network', address: null, url: null }),
      requestJson: async (_adb, path, opts) => {
        if (path === '/api/v1/wifi/join') return { status: 200, data: { ok: true, net_id: 6, added: true } };
        if (path === '/api/v1/wifi/status?net_id=6') {
          pollIdx++;
          return pollIdx === 1 ? { status: 200, data: firstPoll } : null;
        }
        if (path === '/api/v1/wifi/forget') {
          lateUnavailableForgots.push(opts.request);
          return { status: 200, data: { ok: true, removed: true } };
        }
        return { status: 404, data: {} };
      },
    });
    assert.equal(lateUnavailable.status, 'failed');
    assert.equal(lateUnavailable.wifiVerified, false);
    assert.deepEqual(lateUnavailableForgots, []);
  }

  // 5. Timeout with only unavailable or 200 UNKNOWN status also preserves added network
  // (requires explicit disconnection before calling /forget).
  for (const statusReply of [
    null,
    { status: 200, data: { wifi_enabled: false, connected: false, supplicant_state: 'UNKNOWN', connected_ssid: null, connected_net_id: null, wrong_password: false } },
  ]) {
    const forgots = [];
    let t = 0;
    const res = await joinPanelWifiNetwork({}, () => nonce, 8888, {
      ssid: 'PieNet',
      security: 'wpa2',
      password: 'SlowDhcpPass9',
      androidSdk: 28,
      timeoutMs: 10,
      pollIntervalMs: 0,
      now: () => { t += 20; return t; },
      sleep: async () => true,
      readAddress: async () => ({ status: 'no_network', address: null, url: null }),
      requestJson: async (_adb, path, opts) => {
        if (path === '/api/v1/wifi/join') return { status: 200, data: { ok: true, net_id: 7, added: true } };
        if (path === '/api/v1/wifi/status?net_id=7') return statusReply;
        if (path === '/api/v1/wifi/forget') {
          forgots.push(opts.request);
          return { status: 200, data: { ok: true, removed: true } };
        }
        return { status: 404, data: {} };
      },
    });
    assert.equal(res.status, 'failed');
    assert.deepEqual(forgots, []);
  }
});

test('Android 10 USB route runs credential-free svc wifi enable, uses suggestion mode, forgets with {}, and falls back when disallowed', async () => {
  // 1. Scan + join WPA3 over loopback runs credential-free svc wifi enable and verifies matching SSID.
  const secret = 'Android10Wpa3!Secret';
  const shellCommands = [];
  const runShell = async (_adb, cmd) => {
    shellCommands.push(cmd);
    assert.ok(cmd.includes('svc wifi enable'));
    assert.equal(cmd.includes(secret), false, 'Wi-Fi password must never enter ADB shell');
    assert.equal(cmd.includes('QNet'), false, 'SSID must never enter Android 10 svc wifi enable');
    return '';
  };

  const happy = loopbackHttpAdb((method, path, body) => {
    if (method === 'POST' && path === '/api/v1/wifi/scan') {
      return httpResponse(200, {
        ok: true,
        scan_restricted: false,
        networks: [{ ssid: 'QNet', rssi: -50, security: 'wpa3' }],
      });
    }
    if (method === 'POST' && path === '/api/v1/wifi/join') {
      assert.equal(body.ssid, 'QNet');
      assert.equal(body.security, 'wpa3');
      assert.equal(body.password, secret);
      assert.equal(body.hidden, true);
      return httpResponse(200, { ok: true, status: 'initiated', mode: 'suggestion', net_id: null, added: true });
    }
    if (method === 'GET' && path === '/api/v1/wifi/status') {
      return httpResponse(200, {
        supported: true,
        sdk: 29,
        wifi_enabled: true,
        connected: true,
        connected_ssid: 'QNet',
        connected_net_id: null,
        supplicant_state: 'COMPLETED',
        wrong_password: false,
      });
    }
    return httpResponse(404, { error: 'not_found' });
  });

  const scanned = await scanPanelWifiNetworks(happy.adb, () => nonce, { androidSdk: 29, port: 8888, runShell });
  assert.equal(scanned.ok, true);
  assert.deepEqual(scanned.networks, [{ ssid: 'QNet', rssi: -50, security: 'wpa3' }]);
  assert.equal(shellCommands.length, 1);

  const joined = await joinPanelWifiNetwork(happy.adb, () => nonce, 8888, {
    ssid: 'QNet',
    security: 'wpa3',
    password: secret,
    hidden: true,
    androidSdk: 29,
    runShell,
    pollIntervalMs: 0,
    sleep: async () => true,
    readAddress: async () => ({ status: 'ready', address: '192.168.1.92', url: 'http://192.168.1.92:8888/setup' }),
  });
  assert.equal(joined.status, 'ready');
  assert.equal(joined.wifiVerified, true);
  assert.equal(shellCommands.length, 2);

  // 2. Disconnected timeout in suggestion mode calls /api/v1/wifi/forget with {} (empty object).
  const suggestionForgots = [];
  let t1 = 0;
  const timedOut = await joinPanelWifiNetwork({}, () => nonce, 8888, {
    ssid: 'QNet',
    security: 'wpa3',
    password: 'BadPassword10',
    androidSdk: 29,
    runShell: async () => '',
    timeoutMs: 10,
    pollIntervalMs: 0,
    now: () => { t1 += 20; return t1; },
    sleep: async () => true,
    readAddress: async () => ({ status: 'no_network', address: null, url: null }),
    requestJson: async (_adb, path, opts) => {
      if (path === '/api/v1/wifi/join') return { status: 200, data: { ok: true, mode: 'suggestion', net_id: null, added: true } };
      if (path === '/api/v1/wifi/status') {
        return { status: 200, data: { wifi_enabled: true, connected: false, supplicant_state: 'DISCONNECTED', connected_ssid: null, connected_net_id: null, wrong_password: false } };
      }
      if (path === '/api/v1/wifi/forget') {
        suggestionForgots.push(opts.request);
        return { status: 200, data: { ok: true, removed: true } };
      }
      return { status: 404, data: {} };
    },
  });
  assert.equal(timedOut.status, 'failed');
  assert.deepEqual(suggestionForgots, [{}]);

  // 3. Slow-DHCP timeout while connected in suggestion mode preserves the live suggestion.
  const slowForgots = [];
  let t2 = 0;
  const slow = await joinPanelWifiNetwork({}, () => nonce, 8888, {
    ssid: 'QNet',
    security: 'wpa3',
    password: 'GoodPassword10',
    androidSdk: 29,
    runShell: async () => '',
    timeoutMs: 10,
    pollIntervalMs: 0,
    now: () => { t2 += 20; return t2; },
    sleep: async () => true,
    readAddress: async () => ({ status: 'no_network', address: null, url: null }),
    requestJson: async (_adb, path, opts) => {
      if (path === '/api/v1/wifi/join') return { status: 200, data: { ok: true, mode: 'suggestion', net_id: null, added: true } };
      if (path === '/api/v1/wifi/status') {
        return { status: 200, data: { wifi_enabled: true, connected: true, supplicant_state: 'COMPLETED', connected_ssid: null, connected_net_id: null, wrong_password: false } };
      }
      if (path === '/api/v1/wifi/forget') {
        slowForgots.push(opts.request);
        return { status: 200, data: { ok: true, removed: true } };
      }
      return { status: 404, data: {} };
    },
  });
  assert.equal(slow.status, 'failed');
  assert.deepEqual(slowForgots, []);

  // 4. Disconnected on last loop poll, then connects DURING the final address probe while DHCP is still pending:
  // a fresh post-probe status check sees COMPLETED and preserves the live suggestion (no /forget).
  const lateConnectForgots = [];
  let addrCalls = 0;
  let connectedNow = false;
  let t3 = 0;
  const lateConnect = await joinPanelWifiNetwork({}, () => nonce, 8888, {
    ssid: 'QNet',
    security: 'wpa3',
    password: 'GoodPassword10',
    androidSdk: 29,
    runShell: async () => '',
    timeoutMs: 10,
    pollIntervalMs: 0,
    now: () => { t3 += 20; return t3; },
    sleep: async () => true,
    readAddress: async () => {
      addrCalls++;
      if (addrCalls >= 2) connectedNow = true; // Association completes during the final address probe.
      return { status: 'no_network', address: null, url: null };
    },
    requestJson: async (_adb, path, opts) => {
      if (path === '/api/v1/wifi/join') return { status: 200, data: { ok: true, mode: 'suggestion', net_id: null, added: true } };
      if (path === '/api/v1/wifi/status') {
        return connectedNow
          ? { status: 200, data: { wifi_enabled: true, connected: true, supplicant_state: 'COMPLETED', connected_ssid: null, connected_net_id: null, wrong_password: false } }
          : { status: 200, data: { wifi_enabled: true, connected: false, supplicant_state: 'DISCONNECTED', connected_ssid: null, connected_net_id: null, wrong_password: false } };
      }
      if (path === '/api/v1/wifi/forget') {
        lateConnectForgots.push(opts.request);
        return { status: 200, data: { ok: true, removed: true } };
      }
      return { status: 404, data: {} };
    },
  });
  assert.equal(lateConnect.status, 'failed');
  assert.deepEqual(lateConnectForgots, []);

  // 5. Partial 200 {} status (missing connected / supplicant_state) must NOT be treated as disconnected
  // and must never trigger timeout /forget.
  const partialForgots = [];
  let t4 = 0;
  const partial = await joinPanelWifiNetwork({}, () => nonce, 8888, {
    ssid: 'QNet',
    security: 'wpa3',
    password: 'GoodPassword10',
    androidSdk: 29,
    runShell: async () => '',
    timeoutMs: 10,
    pollIntervalMs: 0,
    now: () => { t4 += 20; return t4; },
    sleep: async () => true,
    readAddress: async () => ({ status: 'no_network', address: null, url: null }),
    requestJson: async (_adb, path, opts) => {
      if (path === '/api/v1/wifi/join') return { status: 200, data: { ok: true, mode: 'suggestion', net_id: null, added: true } };
      if (path === '/api/v1/wifi/status') return { status: 200, data: {} };
      if (path === '/api/v1/wifi/forget') {
        partialForgots.push(opts.request);
        return { status: 200, data: { ok: true, removed: true } };
      }
      return { status: 404, data: {} };
    },
  });
  assert.equal(partial.status, 'failed');
  assert.deepEqual(partialForgots, []);

  // 6. suggestions_disallowed (502) falls back cleanly to unsupported so Android Wi-Fi settings opens.
  const disallowed = await joinPanelWifiNetwork({}, () => nonce, 8888, {
    ssid: 'QNet',
    security: 'wpa2',
    password: 'GoodPassword10',
    androidSdk: 29,
    runShell: async () => '',
    requestJson: async () => ({ status: 502, data: { error: 'suggestions_disallowed' } }),
  });
  assert.equal(disallowed.status, 'unsupported');
});
