import test from 'node:test';
import assert from 'node:assert/strict';
import { frontendMessages } from '../src/frontend-localization.mjs';
import { FRONTEND_TRANSLATIONS } from '../src/translations/index.mjs';
import { receiveReleaseHandoff } from '../src/release-handoff.mjs';
import { apkOf, buildTag, bundle, document as feedDocument, release as signingKey, sha256 } from './signed-feed.mjs';

class Element {
  attributes = new Map(); children = []; listeners = new Map(); dataset = {};
  value = ''; textContent = ''; hidden = false; disabled = false;
  setAttribute(key, value) { this.attributes.set(key, value); }
  addEventListener(key, fn) { this.listeners.set(key, fn); }
  append(child) { this.children.push(child); }
  replaceChildren(...children) { this.children = children; this.value = ''; }
  fire(key) { this.listeners.get(key)?.({ target: this }); }
}
globalThis.document = { createElement: () => new Element() };
globalThis.customElements = { get() {}, define() {} };
globalThis.HTMLElement = class extends Element {
  isConnected = true;
  attachShadow() {
    const nodes = [];
    this.shadowRoot = {
      set innerHTML(html) {
        for (const [, attrs] of html.replace(/<style>[^]*?<\/style>/g, '').matchAll(/<[a-z][a-z0-9-]*([^>]*)>/g)) {
          const node = new Element();
          for (const [, key, value] of attrs.matchAll(/([a-z-]+)="([^"]*)"/g)) {
            node.setAttribute(key, value);
            if (key === 'data-message') node.dataset.message = value;
          }
          nodes.push(node);
        }
      },
      querySelector: selector => nodes.find(node => '#' + node.attributes.get('id') === selector),
      querySelectorAll: () => nodes.filter(node => node.dataset.message),
    };
  }
};
const { HaPaneldUsbInstallPanel } = await import('../src/ha-install-panel.mjs');
const tick = () => new Promise(resolve => setImmediate(resolve));
const releases = [{ tag: 'v1.2.4-rc1', prerelease: true }, { tag: 'v1.2.3', prerelease: false },
  { tag: 'build-999', prerelease: true, name: '1.2.5 build 999' }];
function mount(language = 'en', extra = {}) {
  let resolve;
  const pending = new Promise(done => { resolve = done; });
  const panel = new HaPaneldUsbInstallPanel();
  panel.panel = { config: { installer_url: 'https://installer.example/', version: '9.8.7', build: 654 } };
  const hass = { user: { id: 'admin', is_admin: true }, language, fetchWithAuth: () => pending, ...extra };
  panel.hass = hass;
  return { panel, hass, $: selector => panel.shadowRoot.querySelector(selector),
    answer: async value => { resolve(new Response(JSON.stringify(value), { headers: { 'Content-Type': 'application/json' } })); await tick(); } };
}
for (const language of Object.keys(FRONTEND_TRANSLATIONS)) test(`${language}: the visible app version follows the recommended or explicit release`, async t => {
  const { panel, $, answer } = mount(language);
  t.after(() => panel.disconnectedCallback());
  await answer({ releases });
  const messages = frontendMessages('haInstall', language);
  assert.equal($('#selected-release')?.hidden, false, 'Continue must name the app version outside the disclosure');
  assert.equal($('#selected-release-label')?.textContent, messages.choose);
  assert.equal($('#selected-release-version')?.textContent, '1.2.4-rc1');
  assert.equal($('#start').disabled, false);
  assert.notEqual($('#brand-version').textContent, $('#selected-release-version').textContent);
  assert.equal($('#versions').attributes.has('open'), false);
  for (const [tag, version] of [['v1.2.3', '1.2.3'], ['build-999', '1.2.5 build 999'], ['', '1.2.4-rc1']]) {
    $('#release-choices').value = tag;
    $('#release').fire('change');
    assert.equal($('#selected-release-label').textContent, tag ? messages.release : messages.choose);
    assert.equal($('#selected-release-version').textContent, version);
  }
});
for (const [state, response] of [['loading', null], ['empty', { releases: [] }], ['catalogError', {}]]) test(`${state}: no version is promised and Continue stays disabled`, async t => {
  const { panel, $, answer } = mount();
  t.after(() => panel.disconnectedCallback());
  if (response) await answer(response);
  assert.equal($('#selected-release')?.hidden, true);
  assert.equal($('#start').disabled, true);
  assert.equal($('#catalog-status').textContent, frontendMessages('haInstall', 'en')[state]);
});
test('Continue waits for Home Assistant to say which installer copy to open', async t => {
  let reply;
  const { panel, $, answer } = mount('en', { callWS: () => new Promise(done => { reply = done; }) });
  t.after(() => panel.disconnectedCallback());
  await answer({ releases });
  assert.equal($('#selected-release').hidden, false);
  assert.equal($('#start').disabled, true, 'Continue must not open a copy before the lookup answers');
  const opened = [];
  const previous = globalThis.window;
  globalThis.window = { open: url => { opened.push(url); return null; }, addEventListener() {}, removeEventListener() {}, location: { origin: 'http://ha.local' } };
  t.after(() => { globalThis.window = previous; });
  $('#start').fire('click');
  assert.deepEqual(opened, []);
  reply({ url: 'https://installer.example/root/' });
  await tick();
  assert.equal($('#start').disabled, false);
  $('#start').fire('click');
  assert.equal(opened.length, 1);
  assert.ok(opened[0].startsWith('https://installer.example/root/'), opened[0]);
});
test('missing-version root fallback rejects an older popup without WebView admission before release handoff', async t => {
  const fetched = [];
  let resolveCatalog;
  const catalogPending = new Promise(done => { resolveCatalog = done; });
  const { panel, $, answer: _unused } = mount('en', {
    callWS: async message => {
      assert.equal(message.type, 'panel_assistant/installer_url');
      return { url: 'https://install.panel-assistant.io/' };
    },
    fetchWithAuth: url => {
      fetched.push(url);
      if (url.endsWith('/releases')) return catalogPending;
      throw new Error(`unexpected release fetch ${url}`);
    },
  });
  void _unused;
  t.after(() => panel.disconnectedCallback());
  resolveCatalog(new Response(JSON.stringify({ releases }), { headers: { 'Content-Type': 'application/json' } }));
  await tick();
  await tick();
  const opened = [];
  const posted = [];
  let onMessage;
  const popup = { closed: false, postMessage(data, origin) { posted.push({ data, origin }); }, close() { this.closed = true; } };
  const previous = globalThis.window;
  globalThis.window = {
    open: url => { opened.push(url); return popup; },
    addEventListener(type, fn) { if (type === 'message') onMessage = fn; },
    removeEventListener(type, fn) { if (type === 'message' && onMessage === fn) onMessage = undefined; },
    location: { origin: 'http://ha.local' },
  };
  t.after(() => { globalThis.window = previous; });
  $('#start').fire('click');
  assert.equal(opened.length, 1);
  assert.ok(opened[0].startsWith('https://install.panel-assistant.io/'), opened[0]);
  const nonce = new URLSearchParams(new URL(opened[0]).hash.slice(1)).get('nonce');
  onMessage({ origin: 'https://install.panel-assistant.io', source: popup, data: { type: 'ha-paneld/usb-ready', nonce } });
  await tick();
  assert.equal($('#status').textContent, frontendMessages('haInstall', 'en').unavailable);
  assert.deepEqual(fetched, ['/api/panel_assistant/usb/releases']);
  assert.deepEqual(posted, [{ data: { type: 'ha-paneld/usb-stopped', nonce, code: 'unavailable' }, origin: 'https://install.panel-assistant.io' }]);
  assert.equal(popup.closed, true, 'the older copy cannot show why, so it does not stay open');
});

// Home Assistant's own rule for a tab nobody is looking at: after five hidden
// minutes it takes the open page out of the document, unless that page asked
// it not to with hass-suspend-when-hidden.
const HIDDEN_MS = 300000;
function homeAssistantTab(panel) {
  let suspends = true, timer;
  panel.dispatchEvent = event => {
    if (event.type === 'hass-suspend-when-hidden') suspends = event.detail.suspend;
    return true;
  };
  return {
    hide() {
      timer = setTimeout(() => {
        if (!suspends) return;
        panel.isConnected = false;
        panel.disconnectedCallback();
      }, HIDDEN_MS);
    },
    show() { clearTimeout(timer); },
  };
}
const usbPanel = { model: 'Test panel', primaryAbi: 'arm64-v8a', androidSdk: 30 };
const usbAdb = { createSocket: async () => ({ close: async () => {},
  readable: new Response('test\nFilesystem 1K-blocks Used Available Use% Mounted on\n/data 700000 100000 600000 14% /data\n').body }) };

// The real page and the real installer end of the handoff, joined by two fake windows.
async function openInstaller(t) {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  const tag = buildTag(772);
  const signed = await bundle(await feedDocument());
  const apk = apkOf(772);
  const base64 = bytes => btoa(String.fromCharCode(...bytes));
  const json = value => new Response(JSON.stringify(value), { headers: { 'Content-Type': 'application/json' } });
  const metadata = { id: 'a'.repeat(32), tag, feed: base64(signed.feed), feed_signature: base64(signed.feedSignature),
    apk_size: apk.length, apk_sha256: await sha256(apk) };
  const { panel, $, hass } = mount('en', { fetchWithAuth: async url => url.endsWith('/releases')
    ? json({ releases: [{ tag, prerelease: true, name: '0.9.7 build 772' }] })
    : url.endsWith('/apk') ? new Response(apk) : json(metadata) });
  const tab = homeAssistantTab(panel);
  while ($('#start').disabled) await tick();

  const pageListeners = new Set(), installerListeners = new Set(), asked = [];
  let opened;
  const popup = { closed: false, postMessage: data => {
    for (const listener of [...installerListeners]) void listener({ source: opener, origin: 'http://ha.local', data });
  } };
  const opener = { closed: false, postMessage: data => {
    asked.push(data.type);
    for (const listener of [...pageListeners]) listener({ source: popup, origin: 'https://installer.example', data });
  } };
  const previous = globalThis.window;
  globalThis.window = { crypto, location: { origin: 'http://ha.local' },
    open: url => { opened = new URL(url); tab.hide(); return popup; },
    addEventListener: (type, fn) => { if (type === 'message') pageListeners.add(fn); },
    removeEventListener: (type, fn) => { if (type === 'message') pageListeners.delete(fn); } };
  t.after(() => { panel.disconnectedCallback(); globalThis.window = previous; });
  $('#start').fire('click');
  const receiver = receiveReleaseHandoff({ verificationKey: signingKey.publicKey, windowObject: { crypto, opener,
    isSecureContext: true, location: { hash: opened.hash, search: opened.search },
    addEventListener: (_, fn) => installerListeners.add(fn), removeEventListener: (_, fn) => installerListeners.delete(fn) } });
  t.after(() => receiver.cancel());
  const installer = await receiver.completion;
  await tick();

  // One installer request: answered, refused at once after a stop, or still
  // unanswered when its own limit ends it.
  const request = async (start, limitMs) => {
    const before = asked.length;
    let outcome;
    start().then(() => { outcome = 'answered'; }, error => { outcome = error.message; });
    while (!outcome && asked.length === before) await tick();
    for (const until = performance.now() + 500; !outcome && performance.now() < until;) await tick();
    if (!outcome) { t.mock.timers.tick(limitMs); await tick(); }
    return outcome;
  };
  const startAgain = async () => {
    assert.equal(panel.isConnected, false, 'Home Assistant has removed the previous panel');
    const next = mount('en', { fetchWithAuth: hass.fetchWithAuth });
    while (next.$('#start').disabled) await tick();
    let openedAgain = false;
    window.open = () => { openedAgain = true; return { closed: false, postMessage() {} }; };
    next.$('#start').fire('click');
    assert.equal(openedAgain, true);
    next.panel.disconnectedCallback();
    await tick();
  };
  return { tab, opener, startAgain, pass: ms => t.mock.timers.tick(ms),
    findPanel: () => request(() => installer.chooseRenderer(usbAdb, usbPanel, null), 300000),
    installStep: () => request(() => installer.authenticate(), 10000) };
}

for (const [name, lookBack] of [
  ['the owner looks back at the Home Assistant tab within five minutes', true],
  ['the Home Assistant tab stays in the background for five minutes', false],
]) {
  test(`an install under way is still answered when ${name}`, async t => {
    const f = await openInstaller(t);
    assert.equal(await f.findPanel(), 'answered');
    assert.equal(await f.installStep(), 'answered');
    f.pass(HIDDEN_MS - 1000);
    if (lookBack) { f.tab.show(); f.tab.hide(); }
    f.pass(1000);
    assert.equal(f.opener.closed, false);
    assert.equal(await f.installStep(), 'answered', 'the installer stops with "The app couldn\'t be fetched from Home Assistant"');
  });
  test(`Find my panel is still answered when ${name}`, async t => {
    const f = await openInstaller(t);
    f.pass(HIDDEN_MS - 1000);
    if (lookBack) { f.tab.show(); f.tab.hide(); }
    f.pass(1000);
    assert.equal(await f.findPanel(), 'answered', 'the installer stops looking for the panel');
  });
}

test('starting over on a remounted page ends the first installer in that tab', async t => {
  const f = await openInstaller(t);
  assert.equal(await f.findPanel(), 'answered');
  f.pass(HIDDEN_MS);
  assert.equal(await f.installStep(), 'answered');
  await f.startAgain();
  assert.equal(await f.installStep(), 'handoff_invalid');
});
