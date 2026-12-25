import test from 'node:test';
import assert from 'node:assert/strict';
import { stat } from 'node:fs/promises';
import { tick, timeouts } from './fixtures/sidebar-harness.mjs';
import { ENGLISH_MESSAGES } from '../src/frontend-localization.mjs';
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

async function mount({ rooms = ROOMS, secure = true, open = true } = {}) {
  contexts = [];
  window.isSecureContext = secure;
  document.visibilityState = 'visible';
  const track = { stopped: false, stop() { this.stopped = true; } };
  const microphone = { asked: 0, track };
  const answer = new Promise((resolve, reject) => {
    microphone.open = () => resolve({ getTracks: () => [track] });
    microphone.refuse = () => reject(Error('NotAllowedError'));
  });
  if (open) microphone.open();
  Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: { getUserMedia() { microphone.asked++; return answer; } } });
  const listeners = {};
  const connection = {
    subs: [], sent: [], connected: true,
    socket: { send: bytes => connection.sent.push(bytes) },
    addEventListener(name, fn) { listeners[name] = fn; },
    removeEventListener(name) { delete listeners[name]; },
    async subscribeMessage(callback, message, options) {
      const sub = { callback, message, options, removed: 0 };
      connection.subs.push(sub);
      if (connection.refuse) throw Error('refused');
      return async () => { sub.removed++; };
    },
  };
  const hass = { language: 'en', connection, reads: 0, async callWS(message) {
    assert.deepEqual(message, { type: 'panel_assistant/broadcast/rooms' });
    hass.reads++;
    return structuredClone(rooms);
  } };
  const card = new Card();
  card.setConfig({ type: `custom:${TAG}` });
  card.hass = hass;
  card.isConnected = true;
  card.connectedCallback();
  await tick();
  const $ = id => card.shadowRoot.querySelector(`#${id}`);
  const talk = $('talk');
  talk.setPointerCapture = () => {};
  return {
    card, $, talk, hass, connection, listeners, microphone,
    press: async () => { talk.fire('pointerdown', { button: 0, pointerId: 1, preventDefault() {} }); await tick(); },
    letGo: async (name = 'pointerup') => { talk.fire(name); await tick(); },
    speak: (samples = 4096) => contexts.at(-1).processor.onaudioprocess({ inputBuffer: { getChannelData: () => new Float32Array(samples).fill(0.5) } }),
    ready: () => connection.subs.at(-1).callback({ kind: 'ready', handler: 7, rate: RATE, max_seconds: 60 }),
    end: async (results, heard) => { connection.subs.at(-1).callback({ kind: 'end', rooms: results, heard }); await tick(); },
    results: () => $('results').children.map(line => line.textContent),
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
  page.$('rooms').children[1].fire('click');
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
  assert.equal(page.microphone.asked, 1, 'a press while finishing is ignored');
  await page.end({ k: 'played' });
  assert.equal(page.connection.subs[0].removed, 1);
  assert.equal(page.talk.textContent, M.idle);
  assert.equal(page.hass.reads, 2);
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
  lost.listeners.ready();
  assert.equal(lost.hass.reads, 3);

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
});

test('a room whose panel confirmed the sound says Played, a muted one says so, and an unconfirmed one stays Sent', async () => {
  const page = await mount({ rooms: ['a', 'b', 'c'].map(id => ({ id, name: id, available: true })) });
  await page.press();
  page.speak();
  await page.end({ a: 'played', b: 'muted', c: 'played' }, ['a']);
  assert.deepEqual(page.results(), ['a: Played', 'b: Muted', 'c: Sent']);
});

test('an offline room cannot be chosen, and with no room chosen a press only asks for one', async () => {
  const page = await mount();
  const chips = page.$('rooms').children;
  assert.deepEqual(chips.map(chip => chip.textContent), ['<b>Kitchen</b>', 'Landing', 'Office (offline)']);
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
  const chips = page.$('rooms').children;
  await page.press();
  page.speak();
  await tick();
  chips[1].fire('click');
  // Landing drops and the list is read again mid-broadcast: it is still being spoken to.
  rooms[1].available = false;
  await page.listeners.ready();
  const during = page.$('rooms').children;
  assert.deepEqual(during.map(chip => [chip.getAttribute('aria-pressed'), chip.disabled]), [['true', true], ['true', true], ['false', true]]);
  assert.deepEqual(page.connection.subs[0].message.rooms, ['k', 'l']);
  await page.end({ k: 'played', l: 'interrupted' });
  assert.deepEqual(page.results(), ['<b>Kitchen</b>: Sent', 'Landing: Interrupted']);
  assert.deepEqual(page.$('rooms').children.map(chip => [chip.getAttribute('aria-pressed'), chip.disabled]), [['true', false], ['false', true], ['false', true]]);
});

test('a room that comes back is offered after a press that found none, and when the page returns to the front', async () => {
  const rooms = [{ id: 'k', name: 'Kitchen', available: false }, { id: 'l', name: 'Landing', available: false }];
  const page = await mount({ rooms });
  const pressed = () => page.$('rooms').children.map(chip => chip.getAttribute('aria-pressed'));
  await page.press();
  assert.equal(page.$('status').textContent, M.pickRoom);
  rooms[0].available = true;
  await page.press();
  assert.deepEqual(pressed(), ['true', 'false']);
  assert.equal(page.$('status').textContent, '');
  assert.equal(page.microphone.asked, 0);
  await page.press();
  page.speak();
  assert.deepEqual(page.connection.subs[0].message.rooms, ['k']);
  await page.end({ k: 'played' });
  rooms[1].available = true;
  const reads = page.hass.reads;
  document.dispatchEvent(new Event('visibilitychange'));
  await tick();
  assert.equal(page.hass.reads, reads + 1);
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
      assert.equal(page.$('rooms').children.length, 3);
    } finally { delete window[name]; }
  }
});

test('a card file that runs before the frontend starts defines the card in the registry the frontend put in place', () => {
  assert.deepEqual(definedBeforeTheFrontend, []);
  assert.equal(typeof Card, 'function');
});

test('the card is defined and listed once however often its file loads, and stays small', async () => {
  assert.deepEqual(defined.map(entry => entry[0]), [TAG]);
  assert.deepEqual(window.customCards, [{ type: TAG, name: M.heading, description: M.description, preview: false }]);
  assert.ok((await stat(new URL('../../static/broadcast-card.js', import.meta.url))).size < 40000);
});
