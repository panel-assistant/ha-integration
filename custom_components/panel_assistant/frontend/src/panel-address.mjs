import { decodeLines, frameProgram, readSections, readShell } from './shell-session.mjs';

// Where to send the browser once the app is running: the panel's own setup
// wizard, served by the app on the local network. The address is read over the
// existing USB session with a fixed program that also tells "no network" apart
// from "unusable address" and "probe failed". Only a private IPv4 on a Wi-Fi or
// Ethernet interface becomes a setup URL.

const LINE = /^\d+:\s+([a-z][a-z0-9]{0,14})\s+inet\s+(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})\/(\d{1,2})\s/;
const V6_LINE = /^\d+:\s+(wlan|eth)\d+\s+inet6\s+/;
const PREFERENCE = [/^wlan\d+$/, /^eth\d+$/];
const PROBE_PREFIX = 'ADDR';
const PROBE_SECTIONS = [
  ['IPV4', 'ip -4 -o addr show scope global 2>/dev/null'],
  // Check at most one global IPv6 address on Wi-Fi or Ethernet so an IPv6-only
  // panel is never misreported as having no network, while keeping output tiny.
  ['IPV6', 'ip -6 -o addr show scope global 2>/dev/null | (v=""; while IFS= read -r l; do case "$l" in *wlan*|*eth*) [ -z "$v" ] && v="$l";; esac; done; [ -n "$v" ] && printf "%s\\n" "$v" || true)'],
];
const PROBE_NAMES = ['IPV4', 'IPV6'];
export const SETUP_PORT = 8888;
// The app's own port when the install learnt it; 8888 otherwise.

function isPrivate([a, b]) {
  return a === 10 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168);
}

export function buildAddressProbe(nonce) {
  if (!/^[0-9a-f]{32}$/.test(nonce)) throw new Error('invalid_nonce');
  return frameProgram(PROBE_PREFIX, nonce, PROBE_SECTIONS);
}

export function parsePanelAddress(text, nonce) {
  if (typeof text !== 'string' || !/^[0-9a-f]{32}$/.test(nonce)) {
    return Object.freeze({ status: 'probe_failed', address: null });
  }
  const fail = () => { throw new Error('malformed'); };
  let sections;
  try {
    sections = readSections(decodeLines(text, 8192, fail, 'ascii'), nonce, PROBE_PREFIX, PROBE_NAMES, fail);
  } catch {
    return Object.freeze({ status: 'probe_failed', address: null });
  }
  if (sections.IPV4.status !== 0) {
    return Object.freeze({ status: 'probe_failed', address: null });
  }
  const found = [];
  let anyGlobalIpv4 = false;
  for (const rawLine of sections.IPV4.values) {
    const trimmed = rawLine.trim();
    if (!trimmed) continue;
    anyGlobalIpv4 = true;
    const match = LINE.exec(trimmed + ' ');
    if (!match) continue;
    const octets = match.slice(2, 6).map(Number);
    if (octets.some(value => value > 255) || Number(match[6]) > 32 || !isPrivate(octets)) continue;
    found.push({ iface: match[1], address: octets.join('.') });
  }
  for (const preferred of PREFERENCE) {
    const hit = found.find(entry => preferred.test(entry.iface));
    if (hit) return Object.freeze({ status: 'ready', address: hit.address });
  }
  const hasGlobalIpv6 = sections.IPV6.status === 0 &&
    sections.IPV6.values.some(rawLine => V6_LINE.test(rawLine.trim()));
  if (anyGlobalIpv4 || hasGlobalIpv6) {
    return Object.freeze({ status: 'address_not_found', address: null });
  }
  return Object.freeze({ status: 'no_network', address: null });
}

export function setupUrl(address, port = SETUP_PORT) {
  return address ? `http://${address}:${port}/setup` : null;
}

export async function readSetupAddress(adb, newNonce, port = SETUP_PORT) {
  const nonce = newNonce();
  try {
    const text = await readShell(adb, buildAddressProbe(nonce), { maximum: 8192, timeoutMs: 5000 });
    const parsed = parsePanelAddress(text, nonce);
    return Object.freeze({ ...parsed, url: setupUrl(parsed.address, port) });
  } catch {
    // Not knowing the address is never a failure: setup continues on the panel.
    return Object.freeze({ status: 'probe_failed', address: null, url: null });
  }
}
