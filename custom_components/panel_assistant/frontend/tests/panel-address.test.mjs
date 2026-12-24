import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { buildAddressProbe, parsePanelAddress, readSetupAddress, setupUrl } from '../src/panel-address.mjs';

const nonce = 'a'.repeat(32);
const framed = ({ ipv4 = [], ipv4Status = 0, ipv6 = [], ipv6Status = 0 } = {}) => [
  `HAPANELD_ADDR_BEGIN:${nonce}`,
  `HAPANELD_ADDR_IPV4_BEGIN:${nonce}`,
  ...ipv4,
  `HAPANELD_ADDR_IPV4_END:${nonce}:${ipv4Status}`,
  `HAPANELD_ADDR_IPV6_BEGIN:${nonce}`,
  ...ipv6,
  `HAPANELD_ADDR_IPV6_END:${nonce}:${ipv6Status}`,
  `HAPANELD_ADDR_END:${nonce}`,
].join('\n') + '\n';
const inet = (index, iface, address) =>
  `${index}: ${iface}    inet ${address} brd 0.0.0.0 scope global ${iface}\\       valid_lft forever preferred_lft forever`;
const inet6 = (index, iface, address) =>
  `${index}: ${iface}    inet6 ${address} scope global dynamic \\       valid_lft forever preferred_lft forever`;

test('the panel is found at its private Wi-Fi address', () => {
  assert.deepEqual(parsePanelAddress(framed({ ipv4: [inet(3, 'wlan0', '172.16.5.20/24')] }), nonce),
    { status: 'ready', address: '172.16.5.20' });
  assert.equal(setupUrl('172.16.5.20'), 'http://172.16.5.20:8888/setup');
  assert.equal(setupUrl('172.16.5.20', 8889), 'http://172.16.5.20:8889/setup', 'the port the app took');
});

test('Wi-Fi is preferred over Ethernet, and non-LAN interfaces are reported as address not found', () => {
  const both = framed({ ipv4: [inet(2, 'eth0', '10.20.30.5/24'), inet(3, 'wlan0', '192.168.1.40/24')] });
  assert.deepEqual(parsePanelAddress(both, nonce), { status: 'ready', address: '192.168.1.40' });
  assert.deepEqual(parsePanelAddress(framed({ ipv4: [inet(2, 'eth0', '10.20.30.5/24')] }), nonce),
    { status: 'ready', address: '10.20.30.5' });
  assert.deepEqual(parsePanelAddress(framed({ ipv4: [inet(4, 'tun0', '10.8.0.2/24')] }), nonce),
    { status: 'address_not_found', address: null });
});

test('a clean empty probe reports no network, while IPv6-only reports address not found', () => {
  assert.deepEqual(parsePanelAddress(framed(), nonce), { status: 'no_network', address: null });
  assert.deepEqual(parsePanelAddress(framed({ ipv6: [inet6(3, 'wlan0', 'fd31::1/64')] }), nonce),
    { status: 'address_not_found', address: null });
  assert.deepEqual(parsePanelAddress(framed({ ipv6: [inet6(2, 'eth0', '2a02::1/64')] }), nonce),
    { status: 'address_not_found', address: null });
});

test('a public, reserved or malformed address never becomes a destination or no_network', () => {
  for (const address of ['8.8.8.8/24', '100.64.0.1/32', '169.254.1.2/16', '172.32.0.1/16',
    '172.15.9.9/16', '300.1.1.1/24', '192.168.1.1/40']) {
    assert.deepEqual(parsePanelAddress(framed({ ipv4: [inet(3, 'wlan0', address)] }), nonce),
      { status: 'address_not_found', address: null }, address);
  }
});

test('a non-zero exit status, forged nonce or unframed output reports probe_failed', () => {
  assert.deepEqual(parsePanelAddress(framed({ ipv4Status: 1 }), nonce), { status: 'probe_failed', address: null });
  assert.deepEqual(parsePanelAddress(framed({ ipv6Status: 2 }), nonce), { status: 'probe_failed', address: null });
  assert.deepEqual(parsePanelAddress(framed({ ipv4: [inet(3, 'wlan0', '192.168.1.40/24')], ipv6Status: 2 }), nonce),
    { status: 'ready', address: '192.168.1.40' }, 'a ready private IPv4 still wins if IPv6 is unavailable');
  const other = 'b'.repeat(32);
  const forged = framed({ ipv4: [inet(3, 'wlan0', '192.168.1.40/24')] }).replaceAll(nonce, other);
  assert.deepEqual(parsePanelAddress(forged, nonce), { status: 'probe_failed', address: null });
  assert.deepEqual(parsePanelAddress(inet(3, 'wlan0', '192.168.1.40/24'), nonce),
    { status: 'probe_failed', address: null });
  assert.deepEqual(parsePanelAddress('x'.repeat(33000), nonce), { status: 'probe_failed', address: null });
});

test('the probe refuses an unexpected nonce and no address offers no setup URL', () => {
  assert.throws(() => buildAddressProbe('; rm -rf /'), /invalid_nonce/);
  assert.equal(setupUrl(null), null);
});

function shellAdb(ipScript) {
  return {
    async createSocket(service) {
      assert.ok(service.startsWith('shell:'), 'the existing shell service runs the probe');
      const result = spawnSync('/bin/sh', ['-c', `${ipScript}\n${service.slice('shell:'.length)}`],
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

test('the live shell probe distinguishes ready, no_network, IPv6-only and probe_failed', async () => {
  const ready = await readSetupAddress(shellAdb(`
ip() {
  if [ "$*" = "-4 -o addr show scope global" ]; then printf '%s\\n' '${inet(3, 'wlan0', '192.168.1.40/24')}'; return 0; fi
  if [ "$*" = "-6 -o addr show scope global" ]; then return 0; fi
  return 1
}`), () => nonce);
  assert.deepEqual(ready, { status: 'ready', address: '192.168.1.40', url: 'http://192.168.1.40:8888/setup' });

  const noNet = await readSetupAddress(shellAdb(`
ip() {
  [ "$*" = "-4 -o addr show scope global" ] && return 0
  [ "$*" = "-6 -o addr show scope global" ] && return 0
  return 1
}`), () => nonce);
  assert.deepEqual(noNet, { status: 'no_network', address: null, url: null });

  const ipv6Only = await readSetupAddress(shellAdb(`
ip() {
  [ "$*" = "-4 -o addr show scope global" ] && return 0
  [ "$*" = "-6 -o addr show scope global" ] && { printf '%s\\n' '${inet6(3, 'wlan0', 'fd31::1/64')}'; return 0; }
  return 1
}`), () => nonce);
  assert.deepEqual(ipv6Only, { status: 'address_not_found', address: null, url: null });

  const ipv6OnlyAfterVeth = await readSetupAddress(shellAdb(`
ip() {
  [ "$*" = "-4 -o addr show scope global" ] && return 0
  if [ "$*" = "-6 -o addr show scope global" ]; then
    printf '%s\\n' '${inet6(2, 'veth0', 'fd31::9/64')}'
    printf '%s\\n' '${inet6(3, 'wlan0', 'fd31::1/64')}'
    return 0
  fi
  return 1
}`), () => nonce);
  assert.deepEqual(ipv6OnlyAfterVeth, { status: 'address_not_found', address: null, url: null });

  const ipv6Failed = await readSetupAddress(shellAdb(`
ip() {
  [ "$*" = "-4 -o addr show scope global" ] && return 0
  [ "$*" = "-6 -o addr show scope global" ] && return 2
  return 1
}`), () => nonce);
  assert.deepEqual(ipv6Failed, { status: 'probe_failed', address: null, url: null });

  const failed = await readSetupAddress(shellAdb('ip() { return 1; }'), () => nonce);
  assert.deepEqual(failed, { status: 'probe_failed', address: null, url: null });

  const broken = await readSetupAddress({ async createSocket() { throw new Error('usb_gone'); } }, () => nonce);
  assert.deepEqual(broken, { status: 'probe_failed', address: null, url: null });
});
