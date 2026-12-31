import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile, stat } from 'node:fs/promises';
import { tick, timeouts } from './fixtures/sidebar-harness.mjs';
import { ENGLISH_MESSAGES, formatFrontendMessage } from '../src/frontend-localization.mjs';
import { ICON_SVG } from '../src/tokens.mjs';
import { RATE, FRAME_SAMPLES, createDownsampler, createFramer, packet } from '../src/broadcast-audio.mjs';

const M = ENGLISH_MESSAGES.broadcast;
const TAG = 'panel-assistant-broadcast';
// The page starts with one element registry and the frontend puts its own in place when it starts.
const early = [], defined = [];
let frontendStarted;
const started = new Promise(resolve => { frontendStarted = resolve; });
const registry = entries => ({
  get: name => entries.find(entry => entry[0] === name)?.[1],
  define: (...entry) => entries.push(entry),
  whenDefined: name => (name === 'home-assistant' ? started : new Promise(() => {})),
});
globalThis.customElements = registry(early);
globalThis.document = Object.assign(new EventTarget(), { createElement: document.createElement, visibilityState: 'visible' });
const { PANEL_APP_GLOBALS } = await import('../src/broadcast-card.mjs');
await import('../src/broadcast-card.mjs?again');
await tick();
const definedBeforeTheFrontend = early.map(entry => entry[0]);
globalThis.customElements = registry(defined);
frontendStarted();
await tick();
const Card = globalThis.customElements.get(TAG);

const ROOMS = [{ id: 'k', name: '<b>Kitchen</b>', available: true }, { id: 'l', name: 'Landing', available: true }, { id: 'o', name: 'Office', available: false }];

let contexts;
globalThis.AudioContext = class {
  sampleRate = 48000; closed = false;
  constructor() { contexts.push(this); }
  async resume() {}
  async close() { this.closed = true; }
  createGain() { return { gain: {}, connect() {} }; }
  createMediaStreamSource() { return { connect() {} }; }
  createScriptProcessor() { return this.processor = { connect() {}, disconnect() {} }; }
};

// A card on a dashboard, with a microphone the test opens (or refuses) itself.
test('moving while the main button or a finger is still down keeps the hold', async () => {
  const page = await mount();
  await page.press();
  page.speak();
  page.ready();
  for (const event of [
    { pointerType: 'mouse', button: -1, buttons: 1 },
    { pointerType: 'mouse', button: 2, buttons: 3 },
    { pointerType: 'pen', button: -1, buttons: 1 },
    { pointerType: 'touch', button: -1, buttons: 1 },
  ]) page.talk.fire('pointermove', event);
  await tick();
  assert.ok(!page.microphone.track.stopped && !contexts[0].closed);
  page.speak();
  assert.ok(page.connection.sent.at(-1).length > 1, 'speech is still going out');
  await page.letGo();
  assert.ok(page.microphone.track.stopped);
});

async function mount({ rooms = ROOMS, config = {}, secure = true, open = true, legacy = false } = {}) {
  contexts = [];
  window.isSecureContext = secure;
  document.visibilityState = 'visible';
  const track = { stopped: false, stop() { this.stopped = true; } };
  const microphone = { asked: 0, track };
  const answer = new Promise((resolve, reject) => {
    microphone.open = () => resolve({ getTracks: () => [track], getAudioTracks: () => [track] });
    microphone.refuse = () => reject(Error('NotAllowedError'));
  });
  if (open) microphone.open();
  Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: { getUserMedia() { microphone.asked++; return answer; } } });
  const listeners = {};
  const connection = {
    legacy, lists: [], subs: [], sent: [], connected: true,
    socket: { send: bytes => connection.sent.push(bytes) },
    addEventListener(name, fn) { listeners[name] = fn; },
    removeEventListener(name) { delete listeners[name]; },
    async subscribeMessage(callback, message, options) {
      const sub = { callback, message, options, removed: 0 };
      if (message.type === 'panel_assistant/broadcast/rooms') {
        connection.lists.push(sub);
        if (connection.legacy) throw Object.assign(Error('old server'), { code: 'invalid_format' });
        if (connection.failed) throw Error('unavailable');
        callback(structuredClone(rooms));
        return async () => { sub.removed++; };
      }
      connection.subs.push(sub);
      if (connection.refuse) throw Object.assign(Error('refused'), { code: connection.refuse });
      return async () => { sub.removed++; };
    },
  };
  // A panel's entity filter leaves the other panels out of the page's own device list.
  const hass = { language: 'en', connection, devices: {}, areas: {}, reads: 0, async callWS(message) {
    assert.deepEqual(message, { type: 'panel_assistant/broadcast/rooms' });
    hass.reads++;
    return structuredClone(rooms);
  } };
  const card = new Card();
  card.setConfig({ type: `custom:${TAG}`, ...config });
  card.hass = hass;
  card.isConnected = true;
  card.connectedCallback();
  await tick();
  const $ = id => card.shadowRoot.querySelector(`#${id}`);
  const talk = $('talk');
  talk.setPointerCapture = () => {};
  return {
    card, $, talk, hass, connection, listeners, microphone,
    update: () => connection.lists.at(-1)?.callback(structuredClone(rooms)),
    press: async () => { talk.fire('pointerdown', { button: 0, pointerId: 1, preventDefault() {} }); await tick(); },
    letGo: async (name = 'pointerup') => { talk.fire(name); await tick(); },
    speak: (samples = 4096) => contexts.at(-1).processor.onaudioprocess({ inputBuffer: { getChannelData: () => new Float32Array(samples).fill(0.5) } }),
    ready: () => connection.subs.at(-1).callback({ kind: 'ready', handler: 7, rate: RATE, max_seconds: 60 }),
    end: async (results, heard) => { connection.subs.at(-1).callback({ kind: 'end', rooms: results, heard }); await tick(); },
    results: () => $('results').children.map(line => line.textContent),
    // Each tile's name and the line under it.
    tiles: () => $('areas').children.map(tile => [tile.words.children[0].textContent, tile.line.textContent]),
  };
}

for (const rate of [48000, 44100]) test(`${rate} Hz speech becomes 16 kHz across uneven chunks`, () => {
  const downsample = createDownsampler(rate, RATE);
  const output = [];
  for (let left = rate, size = 1; left > 0; left -= size, size = size * 7 % 4093 + 1) {
    output.push(...downsample(new Float32Array(Math.min(left, size)).fill(0.25)));
  }
  assert.equal(output.length, RATE);
  assert.ok(output.every(sample => sample === 8192));
});

test('downsampling averages what it drops, clamps, and passes equal rates through', () => {
  assert.deepEqual([...createDownsampler(48000, RATE)(Float32Array.of(0, 0.75, 0))], [8192]);
  assert.deepEqual([...createDownsampler(RATE, RATE)(Float32Array.of(2, -2, 0.5, 0))], [32767, -32768, 16384, 0]);
});

test('frames are 40 ms of little-endian sound behind the handler byte, and let go is the byte alone', () => {
  const framer = createFramer();
  assert.equal(framer.push(new Int16Array(FRAME_SAMPLES - 1)).length, 0);
  const [frame] = framer.push(Int16Array.of(0x0102, 5));
  const bytes = packet(200, frame);
  assert.equal(bytes.length, 1 + 2 * RATE * 0.04);
  assert.deepEqual([bytes[0], bytes.at(-2), bytes.at(-1)], [200, 2, 1]);
  const [last] = framer.flush();
  assert.deepEqual([last.length, last[0], last[1]], [FRAME_SAMPLES, 5, 0]);
  assert.deepEqual(framer.flush(), []);
  assert.deepEqual([...packet(200)], [200]);
});

test('a hold sends the selected rooms, then buffered speech once the server is ready, then the let-go', async () => {
  const page = await mount({ open: false });
  page.$('areas').children[1].fire('click');
  await page.press();
  assert.equal(page.talk.textContent, M.starting);
  assert.equal(page.connection.subs.length, 0, 'no room chimes while the browser is still asking');
  assert.equal(contexts.length, 1, 'the sound context is made inside the press, where a touch browser allows it');
  page.microphone.open();
  await tick();
  assert.equal(page.connection.subs.length, 0, 'nor before the microphone gives any sound');
  page.speak();
  assert.deepEqual(page.connection.subs[0].message, { type: 'panel_assistant/broadcast/start', rooms: ['k'] });
  assert.equal(page.connection.subs[0].options.resubscribe, false);
  assert.equal(page.talk.textContent, M.live);
  assert.equal(page.connection.sent.length, 0);
  page.ready();
  assert.equal(page.connection.sent.length, 2);
  await page.letGo();
  assert.equal(page.talk.textContent, M.finishing);
  assert.deepEqual(page.connection.sent.map(bytes => bytes.length), [1281, 1281, 1281, 1]);
  assert.ok(page.connection.sent.every(bytes => bytes[0] === 7));
  assert.ok(page.microphone.track.stopped && contexts[0].closed);
  await page.press();
  assert.equal(page.microphone.asked, 1, 'a press while finishing opens nothing');
  await page.end({ k: 'played' });
  assert.equal(page.connection.subs[0].removed, 1);
  assert.equal(page.talk.textContent, M.idle);
  assert.equal(page.hass.reads, 0);
});

test('a let-go before the server is ready still delivers the words, at most the last three seconds', async () => {
  const page = await mount();
  await page.press();
  page.speak(48000 * 5);
  await page.letGo();
  page.ready();
  // Three seconds of 40 ms frames, then the let-go.
  assert.deepEqual(page.connection.sent.map(bytes => bytes.length), [...Array(75).fill(1281), 1]);
});

test('a let-go before the microphone opens stops it when it does and starts nothing', async () => {
  const page = await mount({ open: false });
  await page.press();
  await page.letGo();
  assert.equal(page.$('status').textContent, M.nothingSent);
  page.microphone.open();
  await tick();
  assert.ok(page.microphone.track.stopped);
  assert.equal(page.connection.subs.length, 0);
});

test('a let-go before any sound starts nothing in the rooms', async () => {
  const page = await mount();
  await page.press();
  await page.letGo();
  assert.equal(page.connection.subs.length, 0);
  assert.equal(page.$('status').textContent, M.nothingSent);
  assert.ok(page.microphone.track.stopped && contexts[0].closed);
});

const LET_GO = {
  pointercancel: page => page.letGo('pointercancel'),
  // With a second mouse button down, letting go of the first arrives as a move alone.
  'the main button let go while another is held': page => page.talk.fire('pointermove', { pointerType: 'mouse', pointerId: 1, button: 0, buttons: 2 }),
  // A second pointer pressing Talk mid-hold starts nothing, so the hold stays the first one's to let go.
  'the main button let go after a finger pressed Talk too': page => {
    page.talk.fire('pointerdown', { pointerType: 'touch', pointerId: 2, button: 0, preventDefault() {} });
    page.talk.fire('pointermove', { pointerType: 'mouse', pointerId: 1, button: 0, buttons: 2 });
  },
  // A key let go while Command is held never reports itself; the next key up is the first news of it.
  'another key coming up': page => page.talk.fire('keyup', { key: 'Meta' }),
  'a lost focus': page => page.letGo('blur'),
  // A browser menu opened mid-hold takes the pointer: the release then arrives as this alone.
  'a lost pointer capture': page => page.letGo('lostpointercapture'),
  'a hidden page': () => { document.visibilityState = 'hidden'; document.dispatchEvent(new Event('visibilitychange')); },
  pagehide: () => window.dispatchEvent(new Event('pagehide')),
  // A button released over another window is never seen here.
  'a window that loses focus': () => window.dispatchEvent(new Event('blur')),
  'leaving the dashboard': page => page.card.disconnectedCallback(),
};
for (const [name, act] of Object.entries(LET_GO)) test(`${name} lets go and closes the microphone`, async () => {
  const page = await mount();
  await page.press();
  page.speak();
  page.ready();
  await act(page);
  assert.ok(page.microphone.track.stopped && contexts[0].closed);
  assert.equal(page.connection.sent.at(-1).length, 1);
  timeouts.at(-1).fn();
  await tick();
  assert.equal(page.connection.subs[0].removed, 1);
  assert.equal(page.$('status').textContent, M.noResult);
});

test('a lost connection, a refused start and a refused microphone each close everything', async () => {
  const lost = await mount();
  await lost.press();
  lost.speak();
  lost.listeners.disconnected();
  await tick();
  assert.ok(lost.microphone.track.stopped && contexts[0].closed);
  assert.equal(lost.connection.subs[0].removed, 1);
  assert.equal(lost.$('status').textContent, M.connectionLost);
  lost.listeners.ready?.();
  assert.equal(lost.hass.reads, 0);

  const refused = await mount();
  refused.connection.refuse = true;
  await refused.press();
  refused.speak();
  await tick();
  assert.ok(refused.microphone.track.stopped && contexts[0].closed);
  assert.equal(refused.$('status').textContent, M.startFailed);

  const denied = await mount({ open: false });
  await denied.press();
  denied.microphone.refuse();
  await tick();
  assert.equal(denied.$('status').textContent, M.microphoneFailed);
  assert.equal(denied.connection.subs.length, 0);
});

test('the server\'s limit lets go by itself and says so', async () => {
  const page = await mount();
  await page.press();
  page.speak(48000);
  page.ready();
  for (let second = 1; second < 60; second++) page.speak(48000);
  assert.equal(page.talk.textContent, M.finishing);
  assert.equal(page.connection.sent.length, 60 * 25 + 1);
  await page.end({ k: 'played', l: 'played' });
  assert.equal(page.$('status').textContent, 'The 60-second limit was reached.');
});

test('an end while holding stops the microphone and gives each room its own result', async () => {
  const page = await mount({ rooms: ['a', 'b', 'c', 'd'].map(id => ({ id, name: id, available: true })) });
  await page.press();
  page.speak();
  await page.end({ d: 'failed', c: 'interrupted', b: 'offline', a: 'played' });
  assert.ok(page.microphone.track.stopped);
  assert.deepEqual(page.results(), ['a: Sent', 'b: Offline', 'c: Interrupted', 'd: Did not play']);
  // Each tile says it too; the rooms it did not reach carry a dot.
  assert.deepEqual(page.tiles(), [['a', 'Sent'], ['b', 'Offline'], ['c', 'Interrupted'], ['d', 'Did not play']]);
  assert.deepEqual(page.$('areas').children.map(tile => tile.line.getAttribute('class')),
    ['result', 'result dot lost', 'result dot lost', 'result dot lost']);
});

test('a room whose panel confirmed the sound says Played, a muted one says so, and an unconfirmed one stays Sent', async () => {
  const page = await mount({ rooms: ['a', 'b', 'c'].map(id => ({ id, name: id, available: true })) });
  await page.press();
  page.speak();
  await page.end({ a: 'played', b: 'muted', c: 'played' }, ['a']);
  assert.deepEqual(page.results(), ['a: Played', 'b: Muted', 'c: Sent']);
  assert.deepEqual(page.$('areas').children.map(tile => tile.line.getAttribute('class')), ['result', 'result dot', 'result']);
});

for (const [name, seconds, message] of [['a press too short to say a word', 0.5, 'nothingSent'], ['a microphone that gave no sound', 2, 'microphoneFailed']]) {
  test(`${name} says so and claims no result for any area`, async () => {
    const page = await mount({ rooms: ['a', 'b'].map(id => ({ id, name: id, available: true })) });
    await page.press();
    page.speak(48000 * seconds);
    page.ready();
    await page.letGo();
    await page.end({ a: 'unheard', b: 'offline' });
    assert.equal(page.$('status').textContent, M[message]);
    assert.deepEqual(page.results(), []);
    assert.deepEqual(page.tiles(), [['a', '1 panel'], ['b', '1 panel']]);
    assert.equal(page.talk.textContent, M.idle);
  });
}

test('an offline room cannot be chosen, and with no room chosen a press only asks for one', async () => {
  const page = await mount();
  const chips = page.$('areas').children;
  assert.deepEqual(page.tiles(), [['<b>Kitchen</b>', '1 panel'], ['Landing', '1 panel'], ['Office', 'Offline']]);
  for (const chip of chips) chip.fire('click');
  assert.deepEqual(chips.map(chip => chip.getAttribute('aria-pressed')), ['false', 'false', 'false']);
  assert.equal(chips[2].disabled, true);
  await page.press();
  assert.equal(page.$('status').textContent, M.pickRoom);
  assert.equal(page.microphone.asked, 0);
});

test('while speaking, the chips show where the broadcast is going and cannot be changed', async () => {
  const rooms = structuredClone(ROOMS);
  const page = await mount({ rooms });
  const chips = page.$('areas').children;
  await page.press();
  page.speak();
  await tick();
  chips[1].fire('click');
  // Two lists arrive during the hold. Only the last should take effect, after release.
  rooms[2].available = true;
  page.update();
  rooms[2].available = false;
  rooms[1].available = false;
  page.update();
  assert.equal(page.tiles()[1][1], '1 panel');
  const during = page.$('areas').children;
  assert.deepEqual(during.map(chip => [chip.getAttribute('aria-pressed'), chip.disabled]), [['true', true], ['true', true], ['false', true]]);
  assert.deepEqual(page.connection.subs[0].message.rooms, ['k', 'l']);
  await page.end({ k: 'played', l: 'interrupted' });
  assert.deepEqual(page.results(), ['<b>Kitchen</b>: Sent', 'Landing: Interrupted']);
  assert.deepEqual(page.$('areas').children.map(chip => [chip.getAttribute('aria-pressed'), chip.disabled]), [['true', false], ['false', true], ['false', true]]);
});

test('a room that comes back is offered after a press that found none, and when the page returns to the front', async () => {
  const rooms = [{ id: 'k', name: 'Kitchen', available: false }, { id: 'l', name: 'Landing', available: false }];
  const page = await mount({ rooms });
  const pressed = () => page.$('areas').children.map(chip => chip.getAttribute('aria-pressed'));
  await page.press();
  assert.equal(page.$('status').textContent, `Kitchen, Landing: ${M.resultOffline}`, 'there is nothing to choose');
  rooms[0].available = true;
  page.update();
  assert.deepEqual(pressed(), ['true', 'false']);
  assert.equal(page.$('status').textContent, '');
  assert.equal(page.microphone.asked, 0);
  await page.press();
  page.speak();
  assert.deepEqual(page.connection.subs[0].message.rooms, ['k']);
  await page.end({ k: 'played' });
  rooms[1].available = true;
  page.update();
  document.dispatchEvent(new Event('visibilitychange'));
  await tick();
  assert.equal(page.hass.reads, 0);
  assert.equal(page.connection.lists.length, 1);
  assert.deepEqual(pressed(), ['true', 'true']);
});

test('Space and Enter hold to talk, and a repeating key starts nothing', async () => {
  const page = await mount();
  const key = (name, value, repeat = false) => page.talk.fire(name, { key: value, repeat, preventDefault() {} });
  key('keydown', ' ', true);
  assert.equal(page.microphone.asked, 0);
  for (const [index, value] of [' ', 'Enter'].entries()) {
    key('keydown', value);
    await tick();
    page.speak();
    assert.equal(page.connection.subs.length, index + 1);
    // A mouse passing over the button holds nothing down, so it lets nothing go.
    for (const pointerId of [1, undefined]) page.talk.fire('pointermove', { pointerType: 'mouse', pointerId, button: -1, buttons: 0 });
    assert.ok(!contexts.at(-1).closed, 'the key is still down');
    key('keyup', value);
    await page.end({});
    assert.equal(page.connection.subs[index].removed, 1);
  }
});

test('a pointer that has let go no longer ends a later keyboard hold by moving', async () => {
  const page = await mount();
  const key = name => page.talk.fire(name, { key: ' ', repeat: false, preventDefault() {} });
  const lets = [
    () => page.letGo(),
    async () => { page.talk.fire('pointermove', { pointerType: 'mouse', pointerId: 1, button: 0, buttons: 2 }); await tick(); },
  ];
  for (const [index, letGo] of lets.entries()) {
    await page.press();
    page.speak();
    await letGo();
    await page.end({});
    key('keydown');
    await tick();
    page.speak();
    // The same mouse, still over the button, with nothing or only its other button down.
    for (const buttons of [0, 2]) page.talk.fire('pointermove', { pointerType: 'mouse', pointerId: 1, button: -1, buttons });
    assert.ok(!contexts.at(-1).closed, 'the key is still down');
    key('keyup');
    await page.end({});
    assert.equal(contexts.length, 2 * index + 2);
    assert.ok(contexts.every(context => context.closed));
  }
});

test('an insecure page and the panel app never ask for the microphone', async () => {
  const insecure = await mount({ secure: false });
  await insecure.press();
  assert.equal(insecure.microphone.asked, 0);
  assert.equal(insecure.$('status').textContent, M.needsHttps);
  for (const name of PANEL_APP_GLOBALS) {
    window[name] = undefined;
    try {
      const page = await mount();
      await page.press();
      assert.equal(page.microphone.asked, 0, name);
      assert.equal(page.$('status').textContent, M.panelApp);
      assert.equal(page.talk.disabled, true);
      assert.equal(page.$('areas').children.length, 3);
    } finally { delete window[name]; }
  }
});

// The panel app around the dashboard: it answers a query with `room`, or with nothing while that is undefined.
async function inPanel(t, room, options) {
  const listeners = new Set();
  const app = {
    room, heard: [], listeners,
    say: async message => { for (const listener of listeners) listener({ data: JSON.stringify(message) }); await tick(); },
  };
  window.__panelAssistantWebView = true;
  window.haPaneldV2 = {
    postMessage(raw) {
      const { type } = JSON.parse(raw);
      app.heard.push(type);
      if (type === 'broadcastQuery' && app.room !== undefined) queueMicrotask(() => app.say({ type: 'broadcastState', room: app.room }));
    },
    addEventListener: (_name, listener) => listeners.add(listener),
    removeEventListener: (_name, listener) => listeners.delete(listener),
  };
  // Most panels open Home Assistant over plain HTTP, where a page has no microphone of its own.
  const page = await mount({ secure: false, ...options });
  // Cards share one page-wide press, so a test never leaves one behind.
  t.after(() => { page.card.disconnectedCallback(); delete window.haPaneldV2; delete window.__panelAssistantWebView; });
  page.ready = async () => { page.connection.subs.at(-1).callback({ kind: 'ready', rate: RATE, max_seconds: 60 }); await tick(); };
  page.accept = async () => { await page.press(); await page.ready(); await app.say({ type: 'broadcastTalk', ok: true }); };
  page.asked = () => app.heard.filter(type => type === 'broadcastTalk').length;
  page.untouched = () => assert.deepEqual([page.microphone.asked, contexts.length], [0, 0], 'the page never opens a microphone');
  return { app, page };
}

test('on a panel the app speaks for the card: its own room is left out and the page never has the microphone', async t => {
  // Even where the page could have one.
  const { app, page } = await inPanel(t, 'k', { secure: true });
  assert.deepEqual(app.heard, ['broadcastQuery']);
  assert.deepEqual(page.tiles(), [['Landing', '1 panel'], ['Office', 'Offline']]);
  assert.equal(page.talk.disabled, false);
  assert.equal(page.$('status').textContent, '');
  await page.accept();
  assert.equal(page.talk.textContent, M.live);
  await page.letGo();
  assert.deepEqual(app.heard, ['broadcastQuery', 'broadcastTalk', 'broadcastStop']);
  assert.equal(page.talk.textContent, M.finishing);
  await page.end({ l: 'played' }, ['l']);
  assert.deepEqual(page.results(), ['Landing: Played']);
  assert.equal(page.talk.textContent, M.idle);
  assert.equal(page.connection.sent.length, 0);
  page.untouched();
  page.card.disconnectedCallback();
  assert.equal(app.listeners.size, 0);
});

test('a press asks the app to talk only after Panel Assistant has taken its start', async t => {
  const { app, page } = await inPanel(t, 'k');
  await page.press();
  assert.deepEqual(page.connection.subs[0].message, { type: 'panel_assistant/broadcast/start', rooms: ['l'], source: 'k' });
  assert.equal(page.asked(), 0, 'the panel is not heard before its rooms are settled');
  // Not this press's answer: it has not asked yet.
  await app.say({ type: 'broadcastTalk', ok: true });
  assert.equal(page.talk.textContent, M.starting);
  await page.ready();
  assert.equal(page.asked(), 1);
  assert.equal(page.talk.textContent, M.starting);
  await app.say({ type: 'broadcastTalk', ok: true });
  assert.equal(page.talk.textContent, M.live);
  assert.equal(page.connection.subs.length, 1);
});

test('two cards on one panel: one press, one start', async t => {
  const { app, page } = await inPanel(t, 'k');
  const other = new Card();
  other.setConfig({});
  other.hass = page.hass;
  other.isConnected = true;
  other.connectedCallback();
  t.after(() => other.disconnectedCallback());
  await tick();
  const talk = other.shadowRoot.querySelector('#talk');
  talk.setPointerCapture = () => {};
  const pressOther = async () => { talk.fire('pointerdown', { button: 0, pointerId: 2, preventDefault() {} }); await tick(); };
  assert.equal(talk.disabled, false, 'both cards know the panel can speak');
  // While the first press waits for its start, for the app's answer, and speaks.
  await page.press();
  await pressOther();
  await page.ready();
  await pressOther();
  await app.say({ type: 'broadcastTalk', ok: true });
  await pressOther();
  assert.deepEqual([page.connection.subs.length, page.asked()], [1, 1]);
  assert.deepEqual([page.talk.textContent, talk.textContent], [M.live, M.idle], 'only the card that was pressed is live');
  await app.say({ type: 'broadcastEnded' });
  assert.deepEqual([page.talk.textContent, talk.textContent], [M.finishing, M.idle]);
  await page.letGo();
  await page.end({ l: 'played' });
  // The next press may be the other card's.
  await pressOther();
  await page.ready();
  await app.say({ type: 'broadcastTalk', ok: true });
  assert.deepEqual([page.connection.subs.length, page.asked()], [2, 2]);
  assert.deepEqual([page.talk.textContent, talk.textContent], [M.idle, M.live]);
});

test('on a panel that works over plain HTTP the card can speak', async t => {
  const { page } = await inPanel(t, 'k');
  assert.equal(page.talk.disabled, false);
  assert.equal(page.$('status').textContent, '');
  await page.accept();
  assert.equal(page.connection.subs.length, 1);
});

for (const room of [null, undefined]) test(`a panel that answers ${room} cannot send until it says so, asked again when the page or the card returns`, async t => {
  const { app, page } = await inPanel(t, room);
  const cannot = () => {
    assert.equal(page.talk.disabled, true);
    assert.equal(page.$('status').textContent, M.panelApp);
    assert.equal(page.tiles().length, 3);
  };
  cannot();
  await page.press();
  assert.ok(!app.heard.includes('broadcastTalk'));
  page.untouched();
  app.room = 'k';
  document.dispatchEvent(new Event('visibilitychange'));
  await tick();
  assert.equal(page.talk.disabled, false);
  assert.equal(page.tiles().length, 2);
  app.room = null;
  page.card.disconnectedCallback();
  page.card.connectedCallback();
  await tick();
  cannot();
});

test('a panel that cannot send yet is asked again by itself, until it can or the card leaves the page', async t => {
  // Other tests' cards may still be waiting; only this card's own waits are counted.
  const again = () => timeouts.filter(handle => !handle.cleared && handle.ms === 10000);
  const others = again().length;
  const { app, page } = await inPanel(t, null);
  assert.equal(page.talk.disabled, true);
  assert.equal(again().length, others + 1, 'a wall panel nobody reopens still asks');
  app.room = 'k';
  again().at(-1).fn();
  await tick();
  assert.deepEqual(app.heard, ['broadcastQuery', 'broadcastQuery']);
  assert.equal(page.talk.disabled, false);
  assert.equal(again().length, others, 'a panel that can send is not asked again');
  app.room = null;
  document.dispatchEvent(new Event('visibilitychange'));
  await tick();
  assert.equal(page.talk.disabled, true);
  assert.equal(again().length, others + 1);
  page.card.disconnectedCallback();
  assert.equal(again().length, others, 'and the asking stops with the card');
});

const REFUSALS = { busy: M.panelBusy, muted: M.panelMuted, touch: M.nothingSent, unavailable: M.startFailed };
for (const [reason, text] of Object.entries(REFUSALS)) test(`a press the panel refuses as ${reason} says why, takes its start back and is not repeated`, async t => {
  const { app, page } = await inPanel(t, 'k');
  await page.press();
  await page.ready();
  await app.say({ type: 'broadcastTalk', ok: false, reason });
  assert.equal(page.connection.subs[0].removed, 1, 'the start nobody will speak into is taken back');
  await app.say({ type: 'broadcastEnded' });
  await page.letGo();
  assert.ok(text);
  assert.equal(page.$('status').textContent, text);
  assert.equal(page.asked(), 1);
  await page.accept();
  assert.equal(page.talk.textContent, M.live, 'the next press is a new one');
  page.untouched();
});

test('a press at a panel that nobody was heard in says nothing was sent', async t => {
  const { page } = await inPanel(t, 'k');
  await page.accept();
  await page.letGo();
  await page.end({ l: 'unheard' });
  assert.equal(page.$('status').textContent, M.nothingSent);
  assert.deepEqual(page.results(), []);
});

test('a panel that closes its microphone itself ends the broadcast like a let-go, once, and the card never asks again', async t => {
  const { app, page } = await inPanel(t, 'k');
  await page.accept();
  // The app sees the finger lift before the page does, so this comes with nearly every let-go.
  await app.say({ type: 'broadcastEnded' });
  assert.equal(page.talk.textContent, M.finishing);
  await page.letGo();
  await app.say({ type: 'broadcastEnded' });
  assert.equal(page.connection.subs[0].removed, 0, 'the result is still to come');
  await page.end({ l: 'played' });
  await app.say({ type: 'broadcastEnded' });
  assert.deepEqual(page.results(), ['Landing: Sent']);
  assert.equal(page.$('status').textContent, '');
  assert.equal(page.asked(), 1);
});

test('a let-go before Panel Assistant takes the start takes it back and never asks the app to talk', async t => {
  const { app, page } = await inPanel(t, 'k');
  await page.press();
  await page.letGo();
  assert.equal(page.connection.subs[0].removed, 1);
  assert.equal(page.$('status').textContent, M.nothingSent);
  await page.ready();
  assert.deepEqual(app.heard, ['broadcastQuery']);
});

test('a let-go before the panel answers tells the app and takes the start back, even if the answer was yes', async t => {
  const { app, page } = await inPanel(t, 'k');
  await page.press();
  await page.ready();
  await page.letGo();
  assert.equal(app.heard.at(-1), 'broadcastStop');
  assert.equal(page.connection.subs[0].removed, 1);
  assert.equal(page.$('status').textContent, M.nothingSent);
  await app.say({ type: 'broadcastTalk', ok: true });
  assert.equal(page.talk.textContent, M.idle);
});

for (const [code, text] of [['busy', M.panelBusy], ['not_found', M.startFailed]]) test(`a start refused as ${code} says so and never asks the app to talk`, async t => {
  const { app, page } = await inPanel(t, 'k');
  page.connection.refuse = code;
  await page.press();
  assert.equal(page.$('status').textContent, text);
  assert.equal(page.talk.textContent, M.idle);
  await page.letGo();
  assert.deepEqual(app.heard, ['broadcastQuery']);
  page.connection.refuse = undefined;
  await page.accept();
  assert.equal(page.talk.textContent, M.live, 'the next press is a new one');
});

test('a lost connection, and an end from Panel Assistant while the button is held, each have the panel close its microphone', async t => {
  const { app, page } = await inPanel(t, 'k');
  await page.accept();
  page.listeners.disconnected();
  assert.equal(page.$('status').textContent, M.connectionLost);
  assert.equal(app.heard.at(-1), 'broadcastStop');
  await page.letGo();
  await page.accept();
  assert.equal(app.heard.at(-1), 'broadcastTalk');
  await page.end({ l: 'offline' });
  assert.deepEqual(page.results(), ['Landing: Offline']);
  assert.equal(app.heard.at(-1), 'broadcastStop');
  page.untouched();
});

test('a card file that runs before the frontend starts defines the card in the registry the frontend put in place', () => {
  assert.deepEqual(definedBeforeTheFrontend, []);
  assert.equal(typeof Card, 'function');
});

test('the card is defined and listed once however often its file loads, and stays small', async () => {
  assert.deepEqual(defined.map(entry => entry[0]), [TAG]);
  assert.deepEqual(window.customCards, [{ type: TAG, name: M.heading, description: M.description, preview: true }]);
  // It carries its texts in 19 languages, the mark and its look; the limit only catches a library or the
  // sidebar being pulled in.
  assert.ok((await stat(new URL('../../static/broadcast-card.js', import.meta.url))).size < 90000);
});

test('the shipped card carries the shared mark, and not the sheet it comes from', async () => {
  const shipped = await readFile(new URL('../../static/broadcast-card.js', import.meta.url), 'utf8');
  // The bundler may write the mark as a quoted string or as a template, so compare it without the escapes.
  assert.ok(shipped.replaceAll('\\"', '"').replaceAll('\\n', '\n').includes(ICON_SVG.slice(0, 200)));
  assert.ok(!shipped.includes('.topbar{'), 'a rule only the sidebar uses');
});

test('editing the card shows a form: the title, the areas that have a panel, compact and icons only, each explained', async () => {
  const { schema, computeLabel, computeHelper } = Card.getConfigForm();
  assert.deepEqual(schema.map(({ name, selector }) => [name, selector]), [['title', { text: {} }],
    ['areas', { area: { multiple: true, device: { integration: 'panel_assistant' } } }], ['compact', { boolean: {} }], ['icons_only', { boolean: {} }]]);
  assert.deepEqual(schema.map(computeLabel), [undefined, M.shownAreas, M.compact, M.iconsOnly]);
  assert.deepEqual(schema.map(computeHelper), [undefined, M.shownAreasHelp, M.compactHelp, M.iconsOnlyHelp]);
  const page = await mount();
  assert.equal(page.$('title').textContent, M.heading);
  page.card.setConfig({ type: `custom:${TAG}`, title: 'Call the kids' });
  assert.equal(page.$('title').textContent, 'Call the kids');
});

// Bedroom holds two panels, Hall one, and Loose is in no area.
const BED = { id: 'bed', name: 'Bedroom' }, HALL = { id: 'hall', name: 'Hall' };
const HOME = () => ({
  rooms: [['h', 'Stairs', HALL], ['d', 'Door', BED], ['x', 'Loose', null], ['b', 'Bedside', BED]]
    .map(([id, name, area]) => ({ id, name, area, available: true })),
});

test('panels in one area share a tile that starts and leaves out all of them; a panel in no area has its own', async () => {
  const page = await mount(HOME());
  assert.deepEqual(page.tiles(), [['Bedroom', '2 panels'], ['Hall', '1 panel'], ['Loose', '1 panel']]);
  const [bedroom] = page.$('areas').children;
  bedroom.fire('click');
  assert.deepEqual(page.$('areas').children.map(tile => tile.getAttribute('aria-pressed')), ['false', 'true', 'true']);
  await page.press();
  page.speak();
  assert.deepEqual(page.connection.subs[0].message.rooms, ['h', 'x']);
  await page.end({ h: 'played', x: 'played' });
  assert.deepEqual(page.tiles()[0], ['Bedroom', '2 panels'], 'nothing is claimed for an area that was left out');
  bedroom.fire('click');
  assert.deepEqual(page.tiles()[1], ['Hall', '1 panel'], 'the next choice clears the last results');
  await page.press();
  page.speak();
  assert.deepEqual(page.connection.subs[1].message.rooms, ['h', 'd', 'x', 'b']);
});

test('an area whose panels ended differently names the ones that missed it, and gives one answer when they agree', async () => {
  const say = async (d, b, heard) => {
    const page = await mount(HOME());
    await page.press();
    page.speak();
    await page.end({ h: 'played', d, b, x: 'played' }, heard);
    assert.equal(page.results()[0], `Bedroom: ${page.tiles()[0][1]}`);
    return page.tiles()[0][1];
  };
  assert.equal(await say('muted', 'played', ['b']), 'Door: Muted');
  assert.equal(await say('muted', 'offline'), 'Door: Muted, Bedside: Offline');
  assert.equal(await say('muted', 'muted'), 'Muted');
  assert.equal(await say('played', 'played', ['d', 'b']), 'Played');
  assert.equal(await say('played', 'played', ['d']), 'Sent', 'one unconfirmed panel leaves the area unconfirmed');
});

test('an area with one panel offline names it, still works, and is spoken to through the other', async () => {
  const home = HOME();
  home.rooms[1].available = false;
  const page = await mount(home);
  assert.deepEqual(page.tiles()[0], ['Bedroom', 'Door: Offline']);
  assert.equal(page.$('areas').children[0].disabled, false);
  await page.press();
  page.speak();
  assert.deepEqual(page.connection.subs[0].message.rooms, ['h', 'x', 'b']);
  await page.end({ h: 'played', x: 'played', b: 'played' }, ['b']);
  assert.deepEqual(page.tiles()[0], ['Bedroom', 'Door: Offline']);
});

test('a panel that was offline at the press still counts as missed once it is back', async () => {
  const home = HOME();
  home.rooms[1].available = false;
  const page = await mount(home);
  await page.press();
  page.speak();
  home.rooms[1].available = true;
  page.update();
  await page.end({ h: 'played', x: 'played', b: 'played' }, ['h', 'x', 'b']);
  assert.deepEqual(page.tiles(), [['Bedroom', 'Door: Offline'], ['Hall', 'Played'], ['Loose', 'Played']]);
  await page.press();
  page.speak();
  await page.end({ h: 'played', d: 'played', x: 'played', b: 'played' }, ['h', 'd', 'x', 'b']);
  assert.deepEqual(page.tiles()[0], ['Bedroom', 'Played'], 'the next broadcast reaches it');
});

test('an area whose panels change after a broadcast claims no result; the others keep theirs', async () => {
  const home = HOME();
  const page = await mount(home);
  page.$('areas').children[1].fire('click');
  await page.press();
  page.speak();
  await page.end({ d: 'played', b: 'played', x: 'played' }, ['d', 'b', 'x']);
  assert.deepEqual(page.tiles(), [['Bedroom', 'Played'], ['Hall', '1 panel'], ['Loose', 'Played']]);
  const move = async (d, h) => {
    home.rooms[1].area = d;
    home.rooms[0].area = h;
    page.update();
    await tick();
  };
  await move(HALL, HALL);
  assert.deepEqual(page.tiles(), [['Bedroom', '1 panel'], ['Hall', '2 panels'], ['Loose', 'Played']], 'Hall was left out and Bedroom lost a panel');
  assert.deepEqual(page.results(), ['Loose: Played']);
  await move(BED, BED);
  assert.deepEqual(page.tiles(), [['Bedroom', '3 panels'], ['Loose', 'Played']], 'a panel that heard nothing joined Bedroom');
  await move(HALL, BED);
  assert.deepEqual(page.tiles(), [['Bedroom', '2 panels'], ['Hall', '1 panel'], ['Loose', 'Played']], 'as many panels as before, but not the same ones');
});

test('a returning panel is offered and hears the next broadcast on an open card', async () => {
  const rooms = structuredClone(ROOMS);
  rooms[1].available = false;
  const page = await mount({ rooms });
  const landing = () => [page.tiles()[1][1], page.$('areas').children[1].disabled];
  assert.deepEqual(landing(), ['Offline', true]);
  rooms[1].available = true;
  page.update();
  assert.deepEqual(landing(), ['1 panel', false]);
  await page.press();
  page.speak();
  const spokenTo = page.connection.subs[0].message.rooms;
  page.ready();
  await page.letGo();
  await page.end(Object.fromEntries(spokenTo.map(id => [id, 'played'])), spokenTo);
  assert.deepEqual(spokenTo, ['k', 'l']);
  assert.equal(page.tiles()[1][1], 'Played');
});

test('a panel moving into the only chosen area appears without a page event', async () => {
  const rooms = [{ id: 'h', name: 'Hall', available: true, area: HALL }];
  const page = await mount({ rooms, config: { areas: ['bed'] } });
  assert.deepEqual(page.tiles(), []);
  rooms[0].area = BED;
  page.update();
  assert.deepEqual(page.tiles(), [['Bedroom', '1 panel']]);
});

test('the room list follows reconnects and a subscription ended by Core, until the card leaves', async () => {
  const rooms = structuredClone(ROOMS);
  const page = await mount({ rooms });
  const { lists } = page.connection;
  page.card.hass = { ...page.hass };
  assert.equal(lists.length, 1);
  page.listeners.disconnected();
  rooms.pop();
  page.listeners.ready?.();
  await tick();
  assert.equal(lists.length, 2);
  assert.equal(lists[0].options.resubscribe, false);
  assert.equal(page.tiles().length, 2);
  rooms.pop();
  lists[1].callback({ kind: 'ended' });
  await tick();
  assert.equal(lists.length, 3);
  assert.equal(page.tiles().length, 1);
  assert.equal(lists[1].removed, 0);
  page.card.disconnectedCallback();
  await tick();
  assert.equal(lists[2].removed, 1);
  lists[2].callback({ kind: 'ended' });
  await tick();
  assert.equal(lists.length, 3);
  assert.equal(page.hass.reads, 0);
});

test('a failed subscription on reconnect drops old rooms and can be retried on a press', async () => {
  const rooms = structuredClone(ROOMS);
  const page = await mount({ rooms });
  page.listeners.disconnected();
  page.connection.failed = true;
  page.listeners.ready();
  await tick();
  assert.deepEqual(page.tiles(), []);
  assert.equal(page.$('status').textContent, M.roomsFailed);
  page.connection.failed = false;
  rooms.pop();
  await page.press();
  assert.equal(page.microphone.asked, 0);
  assert.equal(page.tiles().length, 2);
  assert.equal(page.connection.lists.length, 3);
});

test('before Core restarts the card gets one list, then follows changes after reconnect', async () => {
  const rooms = structuredClone(ROOMS);
  const page = await mount({ rooms, legacy: true });
  assert.equal(page.tiles().length, 3);
  assert.equal(page.hass.reads, 1);
  assert.deepEqual(page.connection.lists[0].message, { type: 'panel_assistant/broadcast/rooms', subscribe: true });
  page.listeners.disconnected();
  page.connection.legacy = false;
  page.listeners.ready();
  await tick();
  rooms.pop();
  page.update();
  assert.equal(page.tiles().length, 2);
  assert.equal(page.hass.reads, 1);
});

test('the tiles follow a panel that moves to another area and an area that is renamed', async () => {
  const home = HOME();
  const page = await mount(home);
  home.rooms[2].area = HALL;
  page.update();
  await tick();
  assert.deepEqual(page.tiles(), [['Bedroom', '2 panels'], ['Hall', '2 panels']]);
  for (const room of [home.rooms[1], home.rooms[3]]) room.area = { id: 'bed', name: 'Loft' };
  page.update();
  await tick();
  assert.deepEqual(page.tiles().map(([name]) => name), ['Hall', 'Loft']);
});

test('a card shows and speaks to only the areas chosen for it', async () => {
  const page = await mount({ ...HOME(), config: { areas: ['bed'] } });
  assert.deepEqual(page.tiles(), [['Bedroom', '2 panels']]);
  assert.equal(page.$('card').getAttribute('class'), null, 'one area is one line only when asked for');
  await page.press();
  page.speak();
  assert.deepEqual(page.connection.subs[0].message.rooms, ['d', 'b']);
  assert.equal((await mount({ ...HOME(), config: { areas: [] } })).tiles().length, 3, 'none chosen shows every area');
  const none = await mount({ ...HOME(), config: { areas: ['gone'] } });
  assert.deepEqual([none.tiles(), none.$('status').textContent], [[], M.noneShown]);
  assert.equal((await mount({ rooms: [], config: { areas: ['bed'] } })).$('status').textContent, M.noRooms);
});

test('compact puts an only area on one line, always spoken to, and changes nothing for several', async () => {
  const page = await mount({ ...HOME(), config: { compact: true } });
  assert.equal(page.$('card').getAttribute('class'), null);
  // Bedroom was left out before it became the card's only area.
  page.$('areas').children[0].fire('click');
  page.card.setConfig({ compact: true, areas: ['bed'] });
  const [tile] = page.$('areas').children;
  assert.deepEqual([page.$('card').getAttribute('class'), tile.getAttribute('aria-pressed'), tile.disabled], ['compact', 'true', true]);
  assert.equal(page.card.getCardSize(), 2);
  tile.fire('click');
  await page.press();
  page.speak();
  assert.deepEqual(page.connection.subs[0].message.rooms, ['d', 'b']);
  await page.end({ d: 'played', b: 'muted' }, ['d']);
  assert.deepEqual(page.tiles(), [['Bedroom', 'Bedside: Muted']]);
});

test('icons only keeps the button\'s words for a screen reader and has the title say when to speak', async () => {
  const page = await mount({ config: { icons_only: true, title: 'Call the kids' } });
  const now = () => [page.$('card').getAttribute('class'), page.$('title').textContent, page.talk.textContent, page.talk.getAttribute('title')];
  assert.deepEqual(now(), ['icons', 'Call the kids', M.idle, M.idle]);
  await page.press();
  assert.deepEqual(now().slice(1, 3), [M.starting, M.starting]);
  page.speak();
  assert.deepEqual(now().slice(1, 3), [M.live, M.live]);
  page.card.setConfig({ title: 'Call the kids' });
  assert.deepEqual(now(), [null, 'Call the kids', M.live, null]);
  await page.letGo();
});

test('compact stays one line, with the reason below it, when the card has no panel to show', async () => {
  for (const [rooms, areas, reason] of [[HOME().rooms, ['gone'], M.noneShown], [[], [], M.noRooms]]) {
    const page = await mount({ rooms, config: { compact: true, areas } });
    assert.deepEqual([page.tiles(), page.$('card').getAttribute('class'), page.$('status').textContent], [[], 'compact', reason]);
    assert.equal(page.card.getCardSize(), 2);
  }
});

test('after a press that found the only area offline, the card says what is true now', async () => {
  const { rooms } = HOME();
  for (const room of rooms) room.available = false;
  const page = await mount({ rooms, config: { compact: true, areas: ['hall'] } });
  const now = async area => { rooms[0].area = area; page.update(); await tick(); return page.$('status').textContent; };
  await page.press();
  assert.equal(page.$('status').textContent, `Hall: ${M.resultOffline}`);
  assert.equal(await now({ ...HALL, name: 'Stairway' }), `Stairway: ${M.resultOffline}`);
  assert.equal(await now(BED), M.noneShown, 'its last panel moved away');
  await page.press();
  assert.equal(page.$('status').textContent, M.noneShown);
});

// A call: one browser connection to Home Assistant's WebRTC, whose state the test sets itself.
let peer;
globalThis.RTCPeerConnection = class {
  constructor() { peer = this; }
  addTransceiver() { return {}; }
  async setLocalDescription() { this.localDescription = { sdp: 'offer' }; }
  now(state) { this.connectionState = state; this.onconnectionstatechange(); }
  close() { this.closed = true; }
};
globalThis.Audio = class { srcObject = null; async play() {} };

async function calling(options) {
  const page = await mount(options);
  page.microphone.track.getAudioTracks = undefined;
  page.connection.sendMessagePromise = async message => (message.type === 'camera/webrtc/get_client_config' ? { configuration: {} } : null);
  page.call = page.$('call');
  page.dial = async () => { page.call.fire('click'); await tick(); await tick(); };
  page.rung = () => page.connection.subs.filter(sub => sub.message.type === 'panel_assistant/call/start');
  page.say = async event => { page.rung().at(-1).callback(event); await tick(); await tick(); };
  page.shows = () => [page.$('title').textContent, page.call.textContent, page.talk.hidden, page.$('areas').hidden, page.$('status').textContent];
  return page;
}
const ANSWERED = { kind: 'answered', room: 'k', name: 'Kitchen', intercom: 'camera.kitchen_intercom', camera: null };

test('a call from a phone rings the chosen rooms, talks with the one that answers, and hangs up', async t => {
  const page = await calling({ ...HOME() });
  t.after(() => page.card.disconnectedCallback());
  page.microphone.track.stopped = false;
  assert.deepEqual([page.call.textContent, page.call.disabled, page.call.hidden], [M.call, false, false]);
  page.$('areas').children[1].fire('click'); // Hall is left out
  await page.dial();
  assert.equal(page.microphone.asked, 1);
  const { message, options } = page.rung()[0];
  assert.deepEqual([message, options], [{ type: 'panel_assistant/call/start', rooms: ['d', 'x', 'b'] }, { resubscribe: false }]);
  assert.deepEqual(page.shows(), [M.heading, M.cancelCall, true, false, M.calling]);
  // The other button waits, and so do the tiles.
  await page.press();
  page.$('areas').children[0].fire('click');
  assert.equal(page.connection.subs.length, 1);

  await page.say({ kind: 'ringing', rooms: { d: 'ringing', b: 'ringing', x: 'busy' } });
  assert.deepEqual(page.tiles().map(([, line]) => line), [M.ringing, '1 panel', M.resultBusy]);
  await page.say({ ...ANSWERED, room: 'b', name: 'Bedside' });
  assert.deepEqual(page.shows(), [M.connecting, M.hangUp, true, true, M.connecting]);
  const offer = page.connection.subs.at(-1).message;
  assert.deepEqual(offer, { type: 'camera/webrtc/offer', entity_id: 'camera.kitchen_intercom', offer: 'offer' });
  peer.now('connected');
  assert.deepEqual(page.shows(), ['Bedside', M.hangUp, true, true, M.talking]);

  await page.dial();
  assert.ok(peer.closed && page.microphone.track.stopped);
  assert.deepEqual(page.connection.subs.map(sub => sub.removed), [1, 1]);
  assert.deepEqual(page.shows(), [M.heading, M.call, false, false, '']);
});

test('how a call ended shows on the tiles, and only for the room that answered once one has', async t => {
  const page = await calling({ ...HOME() });
  t.after(() => page.card.disconnectedCallback());
  await page.dial();
  await page.say({ kind: 'end', rooms: { d: 'no_answer', b: 'declined', h: 'unsupported', x: 'offline' } });
  const missed = (room, result) => formatFrontendMessage(M.result, { room, result });
  assert.deepEqual(page.tiles(), [['Bedroom', `${missed('Door', M.resultNoAnswer)}, ${missed('Bedside', M.resultDeclined)}`], ['Hall', M.resultUnsupported], ['Loose', M.resultOffline]]);
  assert.ok(page.microphone.track.stopped);
  await page.dial();
  await page.say(ANSWERED);
  peer.now('connected');
  await page.say({ kind: 'end', rooms: { d: 'no_answer', b: 'answered', h: 'no_answer', x: 'no_answer' } });
  assert.deepEqual(page.tiles().map(([, line]) => line), [M.resultEnded, '1 panel', '1 panel']);
  assert.ok(peer.closed);
});

test('a lost link, a lost connection, a refused start and a card that leaves each end the call', async () => {
  const ways = {
    lost: [async page => { await page.say(ANSWERED); peer.now('connected'); peer.now('failed'); }, M.callLost],
    never: [async page => { await page.say(ANSWERED); peer.now('failed'); }, M.callFailed],
    connection: [async page => page.listeners.disconnected(), M.connectionLost],
    leaves: [async page => page.card.disconnectedCallback(), null],
  };
  for (const [name, [end, text]] of Object.entries(ways)) {
    const page = await calling();
    await page.dial();
    await end(page);
    await tick();
    assert.deepEqual([page.rung()[0].removed, page.microphone.track.stopped], [1, true], name);
    if (text) assert.equal(page.$('status').textContent, text);
    page.card.disconnectedCallback();
  }
  const page = await calling();
  page.connection.refuse = 'busy';
  await page.dial();
  assert.equal(page.$('status').textContent, M.callBusy);
  page.card.disconnectedCallback();
});

test('a microphone the browser refuses, and one that opens after the call was called off, ring nobody', async () => {
  const page = await calling({ open: false });
  await page.dial();
  page.microphone.refuse();
  await tick();
  assert.deepEqual([page.rung().length, page.$('status').textContent], [0, M.microphoneFailed]);
  page.card.disconnectedCallback();
  const late = await calling({ open: false });
  await late.dial();
  await late.dial();
  late.microphone.open();
  await tick();
  assert.deepEqual([late.rung().length, late.microphone.track.stopped, late.call.textContent], [0, true, M.call]);
  late.card.disconnectedCallback();
});

test('on a panel the app keeps the press, and talks to the Intercom of the room that answers', async t => {
  const { app, page } = await inPanel(t, 'k');
  const call = page.$('call'), sent = [];
  const post = window.haPaneldV2.postMessage;
  window.haPaneldV2.postMessage = raw => { sent.push(JSON.parse(raw)); post(raw); };
  assert.ok(call.hidden, 'an app that cannot call offers none');
  await app.say({ type: 'broadcastState', room: 'k', calls: true });
  assert.deepEqual([call.hidden, call.disabled], [false, false]);
  call.fire('click');
  await tick();
  assert.deepEqual(sent.splice(0), [{ type: 'callStart' }]);
  assert.equal(page.connection.subs.length, 0, 'nobody rings before the app has a microphone to open');
  await app.say({ type: 'callStart', ok: true });
  const { callback, message } = page.connection.subs[0];
  assert.deepEqual(message, { type: 'panel_assistant/call/start', rooms: ['l'], source: 'k' });
  callback({ ...ANSWERED, room: 'l', name: 'Landing', intercom: 'camera.landing_intercom' });
  await tick();
  assert.deepEqual(sent.splice(0), [{ type: 'callTalk', payload: { camera: 'camera.landing_intercom' } }]);
  await app.say({ type: 'callConnected' });
  assert.equal(page.$('title').textContent, 'Landing');
  await app.say({ type: 'callEnded', reason: 'muted' });
  assert.deepEqual([page.$('status').textContent, page.connection.subs[0].removed, call.textContent], [M.panelMuted, 1, M.call]);
  assert.deepEqual(sent.splice(0), [{ type: 'callStop' }]);
  page.untouched();

  // A muted panel rings nobody.
  call.fire('click');
  await app.say({ type: 'callStart', ok: false, reason: 'muted' });
  assert.deepEqual([page.connection.subs.length, page.$('status').textContent], [1, M.panelMuted]);
});

test('a press while another card on the page calls says that it came to nothing', async t => {
  for (const onPanel of [false, true]) {
    const { page, app } = onPanel ? await inPanel(t, 'k') : { page: await calling() };
    const other = new Card();
    other.setConfig({});
    other.hass = page.hass;
    other.isConnected = true;
    other.connectedCallback();
    t.after(() => { other.disconnectedCallback(); page.card.disconnectedCallback(); });
    await tick();
    if (onPanel) await app.say({ type: 'broadcastState', room: 'k', calls: true });
    await page.press();
    if (onPanel) { await page.ready(); await app.say({ type: 'broadcastTalk', ok: true }); } else { page.speak(); page.ready(); }
    await page.letGo();
    const last = page.connection.subs.at(-1), refused = onPanel ? M.panelBusy : M.nothingSent;
    other.shadowRoot.querySelector('#call').fire('click');
    await tick();
    // While its own last broadcast finishes, and once that is over.
    await page.press();
    assert.deepEqual([page.talk.textContent, page.$('status').textContent], [M.finishing, refused]);
    last.callback({ kind: 'end', rooms: { k: 'played', l: 'played' } });
    await tick();
    assert.deepEqual([page.talk.textContent, page.$('status').textContent], [M.idle, refused]);
    await page.letGo();
    await page.press();
    assert.deepEqual([page.talk.textContent, page.$('status').textContent], [M.idle, refused]);
    assert.ok(contexts.every(context => context.closed));
    assert.equal(page.connection.subs.filter(sub => sub.message.type === 'panel_assistant/broadcast/start').length, 1);
    other.disconnectedCallback();
    page.card.disconnectedCallback();
  }
});
