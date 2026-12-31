import test from 'node:test';
import assert from 'node:assert/strict';
import { webcrypto } from 'node:crypto';

class Element {
  attributes = new Map();
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  getAttribute(name) { return this.attributes.get(name); }
  listeners = {}; children = []; disabled = false; hidden = false; textContent = '';
  // Like a <select>, an element with option children reports the first option until one is chosen.
  #value;
  get value() { return this.#value ?? this.children[0]?.value ?? ''; }
  set value(value) { this.#value = value; }
  addEventListener(name, callback) { this.listeners[name] = callback; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; this.#value = undefined; }
}
globalThis.HTMLElement = class {
  isConnected = false;
  attachShadow() {
    const elements = new Map();
    this.shadowRoot = {
      querySelectorAll: () => [],
      querySelector: key => { if (!elements.has(key)) elements.set(key, new Element()); return elements.get(key); },
    };
  }
};
// Every element the panel builds, so a test can see what kind of control it rendered.
const created = [];
globalThis.document = { createElement: tag => { const element = Object.assign(new Element(), { tagName: tag }); created.push(element); return element; } };
globalThis.customElements = { get: () => true };
const { HaPaneldUsbInstallPanel } = await import('../src/ha-install-panel.mjs');
const { ENGLISH_MESSAGES: { haInstall: HA_INSTALL_MESSAGES } } = await import('../src/frontend-localization.mjs');
const tick = () => new Promise(resolve => setImmediate(resolve));
const stable = { tag: 'v1.2.3', prerelease: false };
const rc = { tag: 'v1.2.4-rc1', prerelease: true };
const response = releases => new Response(JSON.stringify({ releases }), { headers: { 'Content-Type': 'application/json' } });
function fixture(fetchWithAuth) {
  const panel = new HaPaneldUsbInstallPanel();
  const hass = { user: { id: 'admin', is_admin: true }, connection: {}, auth: {}, fetchWithAuth };
  panel.hass = hass;
  panel.panel = { config: { installer_url: 'https://installer.example/' } };
  panel.isConnected = true;
  panel.connectedCallback();
  return { panel, hass, element: id => panel.shadowRoot.querySelector(`#${id}`) };
}
function options(f) { return f.element('release-choices').children; }
function selected(f) { return f.element('release-choices').value; }
function choose(f, value) { f.element('release-choices').value = value; }

test('the release choice is a pop-up menu of options, never radio buttons', async () => {
  created.length = 0;
  const f = fixture(async () => response([rc, stable]));
  await tick();
  assert.deepEqual(options(f).map(option => option.tagName), ['option', 'option', 'option']);
  assert.deepEqual(created.filter(element => element.tagName === 'input' && element.type === 'radio'), []);
  f.panel.disconnectedCallback();
});

test('PA channel default stays implicit while explicit first RC and stable selections keep exact tags', async () => {
  const f = fixture(async () => response([rc, stable]));
  assert.equal(f.element('start').disabled, true);
  assert.equal(f.element('catalog-status').textContent, HA_INSTALL_MESSAGES.loading);
  await tick();
  assert.equal(selected(f), '');
  assert.equal(f.element('start').disabled, false);
  assert.equal(options(f)[0].disabled, false);
  assert.deepEqual(options(f).map(option => option.textContent), [HA_INSTALL_MESSAGES.choose, '1.2.4-rc1 (test version)', '1.2.3']);
  let opened;
  globalThis.window = { crypto: webcrypto, location: { origin: 'http://ha.example' }, addEventListener() {}, removeEventListener() {}, open(url) { opened = new URL(url); return { closed: false }; } };
  f.element('start').listeners.click();
  assert.equal(new URLSearchParams(opened.hash.slice(1)).get('rc'), '');
  f.element('cancel').listeners.click();
  await tick();
  choose(f, rc.tag);
  f.element('release').listeners.change();
  f.element('start').listeners.click();
  assert.equal(new URLSearchParams(opened.hash.slice(1)).get('rc'), rc.tag);
  f.element('cancel').listeners.click();
  await tick();
  choose(f, stable.tag);
  f.element('release').listeners.change();
  f.element('start').listeners.click();
  assert.equal(new URLSearchParams(opened.hash.slice(1)).get('rc'), stable.tag);
  assert.equal(f.element('release').disabled, true);
  f.panel.disconnectedCallback();
  await tick();
});
test('RC-only catalogue keeps the PA channel default and permits an explicit first RC only', async () => {
  const f = fixture(async () => response([rc]));
  await tick();
  assert.equal(selected(f), '');
  assert.equal(f.element('start').disabled, false);
  choose(f, 'v9.9.9-rc1');
  f.element('release').listeners.change();
  assert.equal(f.element('start').disabled, true);
  choose(f, rc.tag);
  f.element('release').listeners.change();
  assert.equal(f.element('start').disabled, false);
});
test('error and empty states offer Retry and disable starting', async () => {
  const responses = [new Response('Forbidden', { status: 403 }), response([]), response([stable])];
  const f = fixture(async () => responses.shift());
  await tick();
  assert.equal(f.element('catalog-status').textContent, HA_INSTALL_MESSAGES.catalogError);
  assert.equal(f.element('retry').hidden, false);
  assert.equal(f.element('start').disabled, true);
  f.element('retry').listeners.click(); await tick();
  assert.equal(f.element('catalog-status').textContent, HA_INSTALL_MESSAGES.empty);
  assert.equal(f.element('retry').hidden, false);
  assert.equal(f.element('start').disabled, true);
  f.element('retry').listeners.click(); await tick();
  assert.equal(f.element('retry').hidden, true);
  assert.equal(f.element('start').disabled, false);
});
test('disconnect and identity changes abort pending requests and ignore late catalogues', async () => {
  const pending = [];
  const f = fixture((_, init) => new Promise(resolve => pending.push({ resolve, signal: init.signal })));
  f.panel.hass = { ...f.hass };
  assert.equal(pending.length, 1, 'ordinary state refresh does not refetch');
  f.panel.hass = { ...f.hass, user: { id: 'other', is_admin: true } };
  assert.equal(pending[0].signal.aborted, true);
  assert.equal(pending.length, 2);
  pending[0].resolve(response([stable])); await tick();
  assert.equal(f.element('start').disabled, true);
  f.panel.isConnected = false;
  f.panel.disconnectedCallback();
  assert.equal(pending[1].signal.aborted, true);
  pending[1].resolve(response([rc])); await tick();
  assert.equal(f.element('release-choices').children.length, 0);
});
test('installer destination changes invalidate selection and non-admin users never fetch', async () => {
  let calls = 0;
  const f = fixture(async () => { calls++; return response([stable]); });
  await tick();
  f.panel.panel = { config: { installer_url: 'https://other.example/' } };
  assert.equal(f.element('start').disabled, true);
  await tick();
  assert.equal(calls, 2);
  f.panel.hass = { ...f.hass, user: { id: 'regular', is_admin: false } };
  assert.equal(calls, 2);
  assert.equal(f.element('start').disabled, true);
});
test('dev builds are labelled by name, PA channel defaults, and an explicit build keeps its exact tag', async () => {
  const feed = { tag: 'build-772', prerelease: true, name: '0.9.7-rc4 build 772' };
  const f = fixture(async () => response([stable, rc, feed]));
  await tick();
  assert.deepEqual(options(f).map(option => option.textContent),
    [HA_INSTALL_MESSAGES.choose, '1.2.3', '1.2.4-rc1 (test version)', '0.9.7-rc4 build 772 (dev build)']);
  assert.deepEqual(options(f).map(option => option.value), ['', stable.tag, rc.tag, feed.tag]);
  assert.equal(selected(f), '');
  let opened;
  globalThis.window = { crypto: webcrypto, location: { origin: 'http://ha.example' }, addEventListener() {}, removeEventListener() {}, open(url) { opened = new URL(url); return { closed: false }; } };
  choose(f, feed.tag);
  f.element('release').listeners.change();
  f.element('start').listeners.click();
  assert.equal(new URLSearchParams(opened.hash.slice(1)).get('rc'), feed.tag);
  f.panel.disconnectedCallback();
  await tick();
});
test('compatible feed-only catalogue retains PA channel default and exact build choice', async () => {
  const f = fixture(async () => response([{ tag: 'build-772', prerelease: true, name: '0.9.7-rc4 build 772' }]));
  await tick();
  assert.deepEqual(options(f).map(option => option.textContent),
    [HA_INSTALL_MESSAGES.choose, '0.9.7-rc4 build 772 (dev build)']);
  assert.equal(selected(f), '');
  assert.equal(f.element('start').disabled, false);
});

test('picker default never invents prerelease consent when running PA policy changes', async () => {
  const requests = [];
  const posts = [];
  const listeners = new Set();
  let testing = true;
  let opened;
  const child = { closed: false, postMessage: (message) => { if (message.type !== 'ha-paneld/usb-answer') posts.push(message); } };
  globalThis.window = {
    crypto: webcrypto, location: { origin: 'http://ha.example' },
    addEventListener: (type, listener) => { if (type === 'message') listeners.add(listener); },
    removeEventListener: (_, listener) => listeners.delete(listener),
    open(url) { opened = new URL(url); return child; },
  };
  const f = fixture(async (url, options) => {
    if (url.endsWith('/releases')) return response([rc, stable]);
    if (url.endsWith('/apk')) return new Response('apk');
    const selection = JSON.parse(options.body);
    requests.push(selection);
    // PA allows an explicit test-panel choice, but its implicit default follows
    // the version actually running when this admission request arrives.
    const tag = selection.release_candidate ?? (testing ? rc.tag : stable.tag);
    return new Response(JSON.stringify({
      id: 'a'.repeat(32), tag, checksum: btoa('checksum'),
      checksum_signature: btoa('s'.repeat(256)), descriptor: btoa('{}'),
      descriptor_signature: btoa('d'.repeat(256)), apk_size: 3,
      apk_sha256: 'b'.repeat(64),
    }), { headers: { 'Content-Type': 'application/json' } });
  });
  await tick();
  f.element('start').listeners.click();
  const nonce = new URLSearchParams(opened.hash.slice(1)).get('nonce');
  const send = (type, extra = {}) => {
    for (const listener of listeners) listener({
      source: child, origin: 'https://installer.example',
      data: { type: `ha-paneld/usb-${type}`, nonce, ...extra },
    });
  };
  try {
    send('ready');
    await tick(); await tick();
    assert.equal(posts[0].type, 'ha-paneld/usb-bundle');
    assert.equal(posts[0].bundle.tag, rc.tag);
    send('verified');
    await tick();
    testing = false;
    send('admission', { requestId: 'c'.repeat(32), tag: rc.tag, apkSha256: 'b'.repeat(64) });
    await tick(); await tick();
    assert.deepEqual(requests, [{}, {}]);
    assert.equal(posts.at(-1).type, 'ha-paneld/usb-admission-result');
    assert.equal(posts.at(-1).admitted, false);
  } finally {
    child.closed = true; // what ends a served install
    f.panel.disconnectedCallback();
    await tick();
  }
});

for (const [signal, language] of [['de-DE', 'de'], ['cs-CZ', 'cs'], ['pt_br-u-nu-latn', 'pt-BR'], ['pt', 'en'], ['pt-PT', 'en']]) test(`${signal}: language switching preserves explicit selection and active transfer without another fetch or popup`, async () => {
  const { frontendMessages } = await import('../src/frontend-localization.mjs');
  let requests = 0, opens = 0;
  const f = fixture(async () => { requests++; return response([rc, stable]); });
  await tick();
  try {
  choose(f, rc.tag);
  f.element('release').listeners.change();
  let opened;
  globalThis.window = { crypto: webcrypto, location: { origin: 'http://ha.example' }, addEventListener() {}, removeEventListener() {},
    open(url) { opens++; opened = new URL(url); return { closed: false }; } };
  f.panel.hass = { ...f.hass, language: signal };
  assert.equal(selected(f), rc.tag);
  assert.equal(requests, 1);
  assert.equal(options(f)[0].textContent, frontendMessages('haInstall', language).choose);
  f.element('start').listeners.click();
  assert.equal(opened.searchParams.get('lang'), language);
  assert.equal(new URLSearchParams(opened.hash.slice(1)).get('rc'), rc.tag);
  const childOptions = f.element('release-choices').children;
  f.panel.hass = { ...f.hass, language: 'fr' };
  assert.equal(f.element('release-choices').children, childOptions);
  assert.equal(selected(f), rc.tag);
  assert.equal(f.element('release').disabled, true);
  assert.equal(f.element('cancel').disabled, false);
  assert.equal(f.element('status').textContent, frontendMessages('haInstall', 'fr').waiting);
  assert.deepEqual([requests, opens], [1, 1]);
  } finally { f.panel.disconnectedCallback(); await tick(); }
});

test('a release installer copy opens at its own path and answers only its origin', async () => {
  const f = fixture(async () => response([stable]));
  f.panel.panel = { config: { installer_url: 'https://installer.example/0.9.1/' } };
  await tick();
  let opened;
  globalThis.window = { crypto: webcrypto, location: { origin: 'http://ha.example' }, addEventListener() {}, removeEventListener() {}, open(url) { opened = new URL(url); return { closed: false }; } };
  f.element('start').listeners.click();
  assert.equal(opened.origin, 'https://installer.example');
  assert.equal(opened.pathname, '/0.9.1/');
  f.element('cancel').listeners.click();
  f.panel.disconnectedCallback();
  await tick();
});

test('the brand caption names the running integration build, and nothing when the config has none', async () => {
  const { panel, element } = fixture(async () => response([stable]));
  assert.equal(element('brand-version').textContent, '');
  panel.panel = { config: { installer_url: 'https://installer.example/', version: '1.0.0-rc1', build: 485 } };
  assert.equal(element('brand-version').textContent, '1.0.0-rc1 build 485');
  panel.disconnectedCallback();
});

test('the page says the install is finished once the installer hands the panel over', async () => {
  const metadata = {
    id: 'a'.repeat(32), tag: 'v1.2.3', checksum: btoa('checksum'),
    checksum_signature: btoa('s'.repeat(256)), descriptor: btoa('{}'),
    descriptor_signature: btoa('d'.repeat(256)), apk_size: 3, apk_sha256: 'b'.repeat(64),
  };
  const json = value => new Response(JSON.stringify(value), { headers: { 'Content-Type': 'application/json' } });
  const answers = [response([stable]), json(metadata), new Response('apk'), json({ outcome: 'handed_over', registration: 'added' })];
  const f = fixture(async () => answers.shift());
  await tick();
  const listeners = new Set();
  const child = { closed: false, postMessage() {} };
  let opened;
  globalThis.window = {
    crypto: webcrypto, location: { origin: 'http://ha.example' },
    addEventListener: (type, fn) => { if (type === 'message') listeners.add(fn); }, removeEventListener: (_, fn) => listeners.delete(fn),
    open(url) { opened = new URL(url); return child; },
  };
  f.element('start').listeners.click();
  const nonce = new URLSearchParams(opened.hash.slice(1)).get('nonce');
  const send = data => { for (const listener of listeners) listener({ source: child, origin: 'https://installer.example', data: { nonce, ...data } }); };
  send({ type: 'ha-paneld/usb-ready' });
  await tick(); await tick();
  send({ type: 'ha-paneld/usb-verified' });
  await tick(); await tick();
  assert.equal(f.element('status').textContent, HA_INSTALL_MESSAGES.verified);

  send({ type: 'ha-paneld/usb-handover', address: '192.168.1.20' });
  await tick(); await tick(); await tick();

  assert.notEqual(f.element('status').textContent, HA_INSTALL_MESSAGES.failed);
  assert.equal(f.element('status').textContent, HA_INSTALL_MESSAGES.installed);
  // The installer window becomes the panel's own setup page, so the text names no installer.
  assert.doesNotMatch(f.element('status').textContent, /installer window/);
  assert.equal(f.element('status').hidden, false);
  assert.equal(f.element('start').hidden, true);
  assert.equal(f.element('versions').hidden, true);
  child.closed = true; // what ends a served install
  f.panel.disconnectedCallback();
});

// The window loads an installer copy this version does not know and is closed: whatever this page
// said before, it now holds the next step itself.
for (const [when, steps, shown, startHidden] of [
  ['after the app was handed over', ['serve'], 'unavailable', false],
  ['after the window stopped being served', ['serve', 'expire'], 'unavailable', false],
  ['while the panel is told', ['serve', 'handover'], 'installedClosed', true],
  ['once the page said installed', ['serve', 'handover', 'answer'], 'installedClosed', true],
  ['after a cancel', ['cancel'], 'cancelled', false],
]) test(`the page never points at a window it has closed: ${when}`, async t => {
  const metadata = {
    id: 'a'.repeat(32), tag: 'v1.2.3', checksum: btoa('checksum'),
    checksum_signature: btoa('s'.repeat(256)), descriptor: btoa('{}'),
    descriptor_signature: btoa('d'.repeat(256)), apk_size: 3, apk_sha256: 'b'.repeat(64),
  };
  const json = value => new Response(JSON.stringify(value), { headers: { 'Content-Type': 'application/json' } });
  let answerHandover;
  const answers = [response([stable]), json(metadata), new Response('apk'), new Promise(resolve => { answerHandover = resolve; })];
  const f = fixture(async () => answers.shift());
  const settle = async () => { for (let i = 0; i < 5; i++) await tick(); };
  await settle();
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  const listeners = new Set();
  const child = { closed: false, postMessage() {}, close() { this.closed = true; } };
  let opened;
  globalThis.window = {
    crypto: webcrypto, location: { origin: 'http://ha.example' },
    addEventListener: (type, fn) => { if (type === 'message') listeners.add(fn); }, removeEventListener: (_, fn) => listeners.delete(fn),
    open(url) { opened = new URL(url); return child; },
  };
  f.element('start').listeners.click();
  const nonce = new URLSearchParams(opened.hash.slice(1)).get('nonce');
  const send = data => { for (const listener of [...listeners]) listener({ source: child, origin: 'https://installer.example', data: { nonce, ...data } }); };
  const answer = async () => { answerHandover(json({ outcome: 'handed_over' })); await settle(); };
  for (const step of steps) {
    if (step === 'serve') { send({ type: 'ha-paneld/usb-ready' }); await settle(); send({ type: 'ha-paneld/usb-verified' }); }
    if (step === 'expire') t.mock.timers.tick(30 * 60 * 1000);
    if (step === 'handover') send({ type: 'ha-paneld/usb-handover', address: '192.168.1.20' });
    if (step === 'answer') await answer();
    if (step === 'cancel') f.element('cancel').listeners.click();
    await settle();
  }
  send({ type: 'ha-paneld/usb-ready', webviewAdmit: 1 });
  await answer();
  assert.equal(child.closed, true);
  assert.equal(f.element('status').textContent, HA_INSTALL_MESSAGES[shown]);
  assert.equal(f.element('start').hidden, startHidden);
  if (!startHidden) assert.equal(f.element('start').disabled, false);
  f.panel.disconnectedCallback();
});

test('a replaced install\'s late handover answer does not report the new one finished', async () => {
  const metadata = {
    id: 'a'.repeat(32), tag: 'v1.2.3', checksum: btoa('checksum'),
    checksum_signature: btoa('s'.repeat(256)), descriptor: btoa('{}'),
    descriptor_signature: btoa('d'.repeat(256)), apk_size: 3, apk_sha256: 'b'.repeat(64),
  };
  const json = value => new Response(JSON.stringify(value), { headers: { 'Content-Type': 'application/json' } });
  let answerHandover;
  const handover = new Promise(resolve => { answerHandover = resolve; });
  const answers = [response([stable]), json(metadata), new Response('apk'), handover];
  const f = fixture(async () => answers.shift() ?? new Promise(() => {}));
  await tick();
  const listeners = new Set();
  const child = { closed: false, postMessage() {} };
  let opened;
  globalThis.window = {
    crypto: webcrypto, location: { origin: 'http://ha.example' },
    addEventListener: (type, fn) => { if (type === 'message') listeners.add(fn); }, removeEventListener: (_, fn) => listeners.delete(fn),
    open(url) { opened = new URL(url); return child; },
  };
  f.element('start').listeners.click();
  const nonce = new URLSearchParams(opened.hash.slice(1)).get('nonce');
  const send = data => { for (const listener of listeners) listener({ source: child, origin: 'https://installer.example', data: { nonce, ...data } }); };
  send({ type: 'ha-paneld/usb-ready' });
  await tick(); await tick();
  send({ type: 'ha-paneld/usb-verified' });
  await tick(); await tick();
  send({ type: 'ha-paneld/usb-handover', address: '192.168.1.20' });
  await tick();

  f.element('start').listeners.click();
  assert.equal(f.element('status').textContent, HA_INSTALL_MESSAGES.waiting);
  answerHandover(json({ outcome: 'handed_over', registration: 'added' }));
  await tick(); await tick(); await tick();

  assert.equal(f.element('status').textContent, HA_INSTALL_MESSAGES.waiting);
  assert.equal(f.element('start').hidden, false);
  f.element('cancel').listeners.click();
  f.panel.disconnectedCallback();
});


test('a valid catalogue arriving after fifteen seconds still enables Start', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  let answer;
  const f = fixture(() => new Promise(resolve => { answer = resolve; }));
  t.mock.timers.tick(18000);
  await tick();
  assert.equal(f.element('catalog-status').textContent, HA_INSTALL_MESSAGES.loading);
  assert.equal(f.element('start').disabled, true);
  answer(response([stable]));
  await tick();
  assert.equal(f.element('start').disabled, false);
  f.panel.disconnectedCallback();
});
