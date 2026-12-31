// Pure helpers the installer modules share, so each rule has one definition.
export const hex = bytes => Array.from(new Uint8Array(bytes), byte => byte.toString(16).padStart(2, '0')).join('');
export const newNonce = (source = crypto) => hex(source.getRandomValues(new Uint8Array(16)));
export const fullMatch = (pattern, value) => typeof value === 'string' && pattern.exec(value)?.[0] === value;
export const exactKeys = (value, expected) => value !== null && typeof value === 'object' &&
  !Array.isArray(value) && Object.keys(value).length === expected.length &&
  expected.every(key => Object.hasOwn(value, key));

export const WIFI_SECURITIES = Object.freeze(['open', 'owe', 'wpa2', 'wpa3']);
const WIFI_OPEN_SECURITIES = new Set(['open', 'owe']);
const WIFI_CONTROL = /[\x00-\x1f\x7f]/;
const WIFI_ASCII = /^[\x20-\x7e]{8,63}$/;

export function parseSavedWifi(value) {
  if (!exactKeys(value, ['ssid', 'security', 'password'])) return null;
  const { ssid, security, password } = value;
  if (typeof ssid !== 'string' || !ssid || WIFI_CONTROL.test(ssid)) return null;
  if (new TextEncoder().encode(ssid).length > 32) return null;
  if (typeof security !== 'string' || !WIFI_SECURITIES.includes(security)) return null;
  if (typeof password !== 'string') return null;
  if (WIFI_OPEN_SECURITIES.has(security)) {
    if (password !== '') return null;
  } else if (!WIFI_ASCII.test(password)) {
    return null;
  }
  return Object.freeze({ ssid, security, password });
}
