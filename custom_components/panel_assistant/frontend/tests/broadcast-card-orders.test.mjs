// The Broadcast card in random orders of what people, browsers, panels and Home Assistant do, on a pretend clock.
// The rules are the owner's, checked after every single event: see `check()`. A failing order is shortened and
// printed. The default run is fixed; BROADCAST_CARD_ORDERS=20000 (and BROADCAST_CARD_SEED) searches further.
import test from 'node:test';
import assert from 'node:assert/strict';
import { tick } from './fixtures/sidebar-harness.mjs';
import { ENGLISH_MESSAGES } from '../src/frontend-localization.mjs';
import { RATE, FRAME_SAMPLES } from '../src/broadcast-audio.mjs';

const M = ENGLISH_MESSAGES.broadcast;
const ORDERS = Number(process.env.BROADCAST_CARD_ORDERS ?? 400);
const SEED = Number(process.env.BROADCAST_CARD_SEED ?? 1);

let clock = 0, timers = [], serial = 0;
globalThis.setTimeout = (fn, ms = 0) => { const timer = { fn, due: clock + ms, serial: serial++ }; timers.push(timer); return timer; };
globalThis.clearTimeout = timer => { timers = timers.filter(item => item !== timer); };
const later = (ms, fn) => setTimeout(fn, ms);

const defined = [];
globalThis.document = Object.assign(new EventTarget(), { createElement: document.createElement, visibilityState: 'visible' });
globalThis.customElements = { get: name => defined.find(entry => entry[0] === name)?.[1], define: (...entry) => defined.push(entry), whenDefined: async () => {} };
await import('../src/broadcast-card.mjs');
await tick();
const Card = globalThis.customElements.get('panel-assistant-broadcast');

// One microphone callback of a browser: 4096 samples at 48 kHz.
const SOUND_MS = 85, SOUND = RATE * SOUND_MS / 1000;
const KEPT = 3 * RATE, LIMIT = 60 * RATE, UNHEARD_MS = 5000, RING_MS = 30000, CONNECT_MS = 12000, DROPPED_MS = 5000, RESULT_WAIT_MS = 15000;
const HOME = [['k', 'Kitchen', 'kit'], ['l', 'Landing', 'hall'], ['b', 'Bedside', 'bed'], ['d', 'Door', 'bed']];
const AREAS = { bed: 'Bedroom', hall: 'Hall', kit: 'Kitchens' };
const WORDS = { heard: M.resultPlayed, played: M.resultSent, muted: M.resultMuted, interrupted: M.resultInterrupted, failed: M.resultFailed, offline: M.resultOffline,
  ringing: M.ringing, answered: M.resultEnded, declined: M.resultDeclined, no_answer: M.resultNoAnswer, busy: M.resultBusy };
const REACHED = ['heard', 'played', 'ringing', 'answered'];
const APP_REFUSES = { muted: M.panelMuted, busy: M.panelBusy, touch: M.nothingSent, unavailable: M.startFailed };

let w; // The world of the order being played.

globalThis.AudioContext = class {
  sampleRate = RATE; closed = false;
  constructor() { this.n = w.press?.n; w.contexts.push(this); }
  async resume() {}
  async close() { this.closed = true; }
  createGain() { return { gain: {}, connect() {} }; }
  createMediaStreamSource(stream) { return { connect: processor => { processor.stream = stream; } }; }
  createScriptProcessor() {
    const context = this, processor = { connect() {}, disconnect() { this.gone = true; } };
    const run = () => {
      if (processor.gone || context.closed) return;
      const track = processor.stream?.track;
      if (track) {
        // Each press has its own sound, so what arrives anywhere names the press it was said in.
        const level = track.stopped || track.lost ? 0 : track.level;
        const press = w.press;
        if (press?.n === track.n && press.held && !press.done) {
          press.said.push({ samples: SOUND, ready: Boolean(press.started?.ready) });
          if (press.said.length * SOUND >= LIMIT) { press.limit = true; letGo(); }
        }
        if (level) w.count.spoken++;
        processor.onaudioprocess?.({ inputBuffer: { getChannelData: () => new Float32Array(SOUND).fill(level / 32768) } });
      }
      later(SOUND_MS, run);
    };
    later(SOUND_MS, run);
    return processor;
  }
};
Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: { getUserMedia: () => {
  const talk = w.press && !w.press.done ? w.press : null, owner = talk ?? w.call;
  assert.ok(owner && !owner.over, 'the microphone is asked for only by a press or a call');
  const track = { n: owner.n, talk: Boolean(talk), level: (owner.n % 200 + 1) * 64, stopped: false, stop() { this.stopped = true; } };
  const mode = w.microphone;
  return new Promise((resolve, reject) => later(mode === 'slow' ? 1500 : 30, () => {
    if (mode === 'refuse') {
      if (owner === w.press && owner.held && !owner.done) end(owner, M.microphoneFailed);
      if (owner === w.call && !owner.over) end(owner, M.microphoneFailed);
      reject(Error('NotAllowedError'));
      return;
    }
    if (mode === 'silent') track.lost = true;
    w.tracks.push(track);
    resolve({ track, getTracks: () => [track], getAudioTracks: () => [track] });
  }));
} } });
globalThis.Audio = class { srcObject = null; constructor() { w.call.player = this; } async play() { if (w.link === 'unheard') { lose(w.call, M.callFailed); throw Error('NotAllowedError'); } } };
globalThis.MediaStream = class { constructor(tracks) { this.tracks = tracks; } };
globalThis.RTCPeerConnection = class {
  constructor() { this.call = w.call; w.call.peer = this; w.peers.push(this); }
  addTransceiver() { return {}; }
  async setLocalDescription() {
    this.localDescription = { sdp: `offer ${this.call.n}` };
    this.onicecandidate({ candidate: { candidate: 'here', toJSON: () => 'here' } });
  }
  async setRemoteDescription() {
    if (this.closed) throw Error('closed');
    this.ontrack({ track: {} });
    const link = w.link;
    later(200, () => { if (link === 'ok') this.now('connected'); else if (link === 'fails') this.now('failed'); });
  }
  async addIceCandidate() {}
  now(state) {
    if (this.closed) return;
    const { call } = this;
    if (state === 'connected') { if (!call.linked) w.count.talked++; call.linked = true; call.stage = 'talking'; delete call.dropped; }
    if (state === 'disconnected') call.dropped = clock + DROPPED_MS;
    if (state === 'failed') lose(call, call.stage === 'talking' ? M.callLost : M.callFailed);
    this.connectionState = state;
    this.onconnectionstatechange();
  }
  close() { this.closed = true; }
};
window.loadCardHelpers = () => new Promise(resolve => later(300, () => resolve({ createCardElement: async () => ({ picture: true }) })));

// What the owner knows: an attempt (a press or a call) is over, and why.
function end(attempt, why) {
  if (attempt.done || attempt.over) return;
  attempt.done = attempt.over = true;
  attempt.why = why;
  if (attempt === w.newest) w.status = why || (attempt.unsent ? M.nothingSent : '');
}
function lose(call, why) { if (call && !call.over) end(call, why); }

// Home Assistant's end of the connection: everything arrives in order, after `w.lag`.
class Connection {
  connected = true; listeners = {}; up = 0; down = 0; epoch = 0; handler = 0;
  addEventListener(name, fn) { this.listeners[name] = fn; }
  removeEventListener(name, fn) { if (this.listeners[name] === fn) delete this.listeners[name]; }
  toServer(fn) { this.#carry('up', fn); }
  toPage(fn) { this.#carry('down', fn); }
  #carry(way, fn) {
    if (!this.connected) return;
    const { epoch } = this;
    this[way] = Math.max(this[way], clock + w.lag);
    later(this[way] - clock, () => { if (epoch === this.epoch) fn(); });
  }
  socket = { send: bytes => {
    const cast = w.casts.find(item => item.handler === bytes[0] && item.ready);
    assert.ok(cast, 'sound goes to a broadcast of this page');
    assert.ok(cast.press === w.press && !cast.press.done, 'a press that ended sends nothing more');
    assert.ok(!cast.letGo, 'nothing follows the let-go');
    if (bytes.length === 1) { this.#letGo(cast); return; }
    const view = new DataView(bytes.buffer);
    for (let at = 1; at < bytes.length; at += 2) {
      const value = view.getInt16(at, true);
      assert.ok(value === 0 || value === (cast.press.n % 200 + 1) * 64, 'only what was said in this press goes out');
      if (value) cast.heard++;
    }
    cast.received += (bytes.length - 1) / 2;
  } };
  #letGo(cast) {
    assert.ok(!cast.press.held, 'the let-go is told once the button is let go');
    const { said } = cast.press, sum = ready => said.filter(item => item.ready === ready).reduce((total, item) => total + item.samples, 0);
    const wanted = Math.min(KEPT, sum(false)) + sum(true);
    assert.ok(cast.received >= wanted - FRAME_SAMPLES && cast.received < sum(false) + sum(true) + FRAME_SAMPLES, `what was said arrives whole: ${cast.received} of ${wanted}`);
    if (cast.heard) w.count.sent++;
    cast.letGo = true;
    this.toServer(() => finish(cast));
  }
  roomsChanged(sub = this.rooms) {
    const list = w.rooms();
    if (!sub?.listening) return;
    this.toPage(() => {
      if (sub !== this.rooms || sub.removed || !w.added) return;
      w.list = list;
      w.stale = false;
      if (w.press && !w.press.done && ids(list) !== w.press.rooms.join()) w.count[w.press.held ? 'whileHeld' : 'whileFinishing']++;
      sub.callback(structuredClone(list));
    });
  }
  sendMessagePromise(message) {
    if (message.type === 'camera/webrtc/candidate') assert.ok(w.call.session && message.session_id === w.call.session && w.call.kept, 'an address is told only to a session Home Assistant keeps');
    return new Promise((resolve, reject) => {
      if (!this.connected) { reject(Error('lost')); return; }
      this.toServer(() => this.toPage(() => resolve({ configuration: {} })));
    });
  }
  subscribeMessage(callback, message, options) {
    assert.deepEqual(options, { resubscribe: false }, 'nothing is repeated after a reconnect');
    if (!this.connected) return Promise.reject(Object.assign(Error('lost'), { code: 3 }));
    const sub = { callback, message, removed: 0 };
    w.subs.push(sub);
    const answer = new Promise((resolve, reject) => { sub.resolve = () => { sub.taken = true; resolve(async () => { sub.removed++; this.toServer(() => { sub.stop?.(); this.toPage(() => { sub.gone = true; }); }); }); }; sub.reject = reject; });
    if (message.type === 'panel_assistant/broadcast/start') startBroadcast(sub);
    else if (message.type === 'panel_assistant/call/start') { try { startCall(sub); } catch (error) { w.broken = error; } } // The card would swallow it.
    else if (message.type === 'camera/webrtc/offer') startLink(sub);
    else if (message.type === 'panel_assistant/broadcast/rooms') {
      assert.equal(message.subscribe, true);
      this.rooms = sub;
      this.toServer(() => {
        sub.listening = true;
        this.toPage(() => sub.resolve());
        this.roomsChanged(sub);
      });
    } else assert.fail(message.type);
    return answer;
  }
  drop() {
    if (!this.connected) return;
    this.connected = false; this.epoch++; this.up = this.down = 0;
    for (const cast of w.casts) cast.over = true;
    for (const ring of w.rings) ring.over = true;
    for (const sub of w.subs) { if (!sub.taken) sub.reject(Error('lost')); }
    this.rooms = null;
    if (w.added) {
      if (w.press && !w.press.done) end(w.press, M.connectionLost);
      lose(w.call, M.connectionLost);
      this.listeners.disconnected?.();
      // A card that is off the page hears only that its start was not taken.
    } else if (w.press?.started && !w.press.started.sub.taken) end(w.press, M.startFailed);
  }
  back() { if (!this.connected) { this.connected = true; this.listeners.ready?.(); } }
}
const connection = () => w.connection;
// Home Assistant's own client goes on hearing a subscription until the server has confirmed its end.
const deliver = (sub, event, first) => connection().toPage(() => { if (!sub.gone) { first?.(); sub.callback(event); } });

function startBroadcast(sub) {
  const { press } = w;
  assert.ok(press?.held && !press.done && !press.started, 'a start belongs to a press that is held, once');
  assert.deepEqual([...sub.message.rooms].sort(), press.rooms, 'it goes to the areas that were chosen');
  assert.equal(sub.message.source, w.own ?? undefined);
  const cast = press.started = { press, sub, received: 0, heard: 0 };
  sub.stop = () => { cast.over = true; };
  w.casts.push(cast);
  const refusal = w.refusal;
  connection().toServer(() => {
    if (refusal) {
      connection().toPage(() => { if (press === w.press) end(press, refusal === 'busy' ? M.panelBusy : M.startFailed); sub.reject(Object.assign(Error('refused'), { code: refusal })); });
      return;
    }
    connection().toPage(() => sub.resolve());
    const handler = sub.message.source ? undefined : 1 + w.casts.length % 200;
    deliver(sub, { kind: 'ready', handler, rate: RATE, max_seconds: 60 }, () => { cast.handler = handler; cast.ready = true; });
    if (!sub.message.source) later(UNHEARD_MS, () => { if (cast.heard < RATE * 0.2) finish(cast); });
    else later(UNHEARD_MS, () => { if (!cast.taken) finish(cast); });
  });
}
// The rooms play out what was said and each has its own result, never the same twice running.
function finish(cast, now = false) {
  if (cast.over || cast.ending || w.silent) return;
  cast.ending = true;
  const { press } = cast, kinds = ['heard', 'played', 'muted', 'interrupted', 'failed'];
  const heard = cast.sub.message.source ? cast.spoke > 200 : cast.heard >= RATE * 0.2;
  later(!heard || now ? 0 : 1400 + press.n % 3 * 600, () => {
    if (cast.over) return;
    cast.over = true;
    const online = w.rooms().filter(room => room.available).map(room => room.id);
    const results = Object.fromEntries(press.rooms.map((room, index) => [room, !online.includes(room) ? 'offline' : !heard ? 'unheard' : kinds[(press.n + index) % kinds.length]]));
    const rooms = Object.fromEntries(Object.entries(results).map(([room, result]) => [room, result === 'heard' ? 'played' : result]));
    deliver(cast.sub, { kind: 'end', rooms, heard: Object.keys(results).filter(room => results[room] === 'heard') }, () => {
      if (press.done) return;
      const unheard = Object.values(results).includes('unheard');
      end(press, unheard ? 'some' : press.limit ? M.limitReached.replace('{seconds}', '60') : '');
      if (!unheard) { press.results = claims(press, results); w.count.results++; }
    });
  });
}
// What each area may claim: every panel it had at the press, the ones that were not asked as offline.
const claims = (attempt, results) => new Map(attempt.areas.map(area => [area.id, area.rooms.map(room => [room, results[room] ?? 'offline'])]));

function startCall(sub) {
  const { call } = w;
  assert.ok(call && !call.over && !call.ring, 'a call rings once, and only while it lasts');
  assert.deepEqual([...sub.message.rooms].sort(), call.rooms);
  const ring = call.ring = { call, sub, rooms: {} };
  sub.stop = () => { ring.over = true; };
  w.rings.push(ring);
  const refusal = w.refusal;
  connection().toServer(() => {
    if (refusal) {
      ring.over = true;
      connection().toPage(() => { lose(call, refusal === 'busy' ? M.callBusy : M.callFailed); sub.reject(Object.assign(Error('refused'), { code: refusal })); });
      return;
    }
    connection().toPage(() => sub.resolve());
    const known = w.rooms();
    for (const id of call.rooms) ring.rooms[id] = !known.find(room => room.id === id)?.available ? 'offline' : w.busy === id ? 'busy' : 'ringing';
    tellCaller(ring);
    later(RING_MS, () => { if (!ring.answered) endCall(ring); });
  });
}
function tellCaller(ring) {
  if (!Object.values(ring.rooms).includes('ringing')) { endCall(ring); return; }
  const results = { ...ring.rooms };
  deliver(ring.sub, { kind: 'ringing', rooms: results }, () => { if (!ring.call.over) { ring.call.results = claims(ring.call, results); w.count.rang++; } });
}
function endCall(ring) {
  if (ring.over) return;
  ring.over = true;
  for (const id of Object.keys(ring.rooms)) if (ring.rooms[id] === 'ringing') ring.rooms[id] = 'no_answer';
  const results = { ...ring.rooms };
  deliver(ring.sub, { kind: 'end', rooms: results }, () => {
    if (ring.call.over) return;
    end(ring.call, '');
    ring.call.results = ring.answered ? new Map([...claims(ring.call, results)].filter(([, rooms]) => rooms.some(([, result]) => result === 'answered')).map(([area, rooms]) => [area, rooms.map(([room]) => [room, 'answered'])]))
      : claims(ring.call, results);
  });
}
function answerCall(index) {
  const ring = w.rings.at(-1);
  if (!ring || ring.over || ring.answered) return;
  const ringing = Object.keys(ring.rooms).filter(id => ring.rooms[id] === 'ringing');
  if (!ringing.length) return;
  const room = ring.answered = ringing[index % ringing.length];
  for (const id of ringing) ring.rooms[id] = id === room ? 'answered' : 'no_answer';
  const name = HOME.find(([id]) => id === room)[1];
  deliver(ring.sub, { kind: 'answered', room, name, intercom: `camera.${room}_intercom`, camera: index % 2 ? `camera.${room}` : null }, () => {
    if (ring.call.over) return;
    Object.assign(ring.call, { stage: 'connecting', name, answered: clock, results: null });
    w.count.answered++;
  });
}
function startLink(sub) {
  const { call } = w;
  assert.ok(call && !call.over && call.stage === 'connecting' && !call.offer, 'the link is opened once, to the room that answered');
  assert.equal(sub.message.entity_id, `camera.${call.ring.answered}_intercom`);
  assert.equal(sub.message.offer, `offer ${call.n}`);
  call.offer = sub;
  w.offers.push({ sub, call });
  connection().toServer(() => {
    connection().toPage(() => sub.resolve());
    deliver(sub, { type: 'session', session_id: `s${call.n}` }, () => { call.session = `s${call.n}`; });
    if (w.link === 'error') deliver(sub, { type: 'error' }, () => lose(call, M.callFailed));
    else deliver(sub, { type: 'answer', answer: 'answer' }, () => { call.kept = true; });
  });
}

// The panel app around the page, as PanelBroadcast.kt and SoundLink.kt behave: in order both ways, after `w.appLag`.
const app = {
  reset() { Object.assign(this, { fingers: new Set(), finger: false, touched: false, talk: null, call: null, up: 0, down: 0, waiting: 0, listeners: new Set(), muted: false, away: false }); },
  carry(way, fn) { this[way] = Math.max(this[way], clock + w.appLag); this.waiting++; later(this[way] - clock, () => { this.waiting--; fn(); }); },
  say(message, first) { this.carry('down', () => { first?.(); for (const listener of [...this.listeners]) listener({ data: JSON.stringify(message) }); }); },
  postMessage(raw) {
    const { type, payload } = JSON.parse(raw), { press, call } = w;
    if (type === 'broadcastTalk') assert.ok(press?.held && !press.done && press.started?.ready, 'the app is asked only for a held press that Panel Assistant has taken');
    if (type === 'callTalk') assert.equal(payload.camera, `camera.${call.ring.answered}_intercom`);
    app.carry('up', () => app.hear(type, press, call));
  },
  hear(type, press, call) {
    if (type === 'broadcastQuery') { const room = app.away ? null : 'k'; app.say({ type: 'broadcastState', room, calls: true }, () => { w.own = room; }); }
    if (type === 'broadcastTalk') {
      const reason = !app.finger ? 'touch' : app.talk ? 'busy' : app.muted ? 'muted' : null;
      if (reason) { app.refuse(press, reason); return; }
      const talk = app.talk = { press, since: clock };
      press.started.taken = true;
      later(2 * w.lag, () => { if (app.talk === talk) { talk.answered = true; app.accept(press); } });
    }
    if (type === 'broadcastStop') app.close(false);
    if (type === 'callStart') {
      if (!app.touched || app.muted) { app.callOver(call, app.muted ? 'muted' : 'no_touch'); return; }
      if (app.call) app.callOver(app.call, 'left');
      app.call = call; app.touched = false;
      app.say({ type: 'callStart', ok: true });
    }
    if (type === 'callTalk' && app.call === call) {
      app.microphone = call;
      const link = w.link;
      later(400, () => {
        if (app.call !== call) return;
        if (link === 'ok') app.say({ type: 'callConnected' }, () => { if (!call.over) { call.stage = 'talking'; w.count.talked++; } });
        else { app.call = app.microphone = null; app.callOver(call, 'unavailable'); }
      });
    }
    if (type === 'callStop' && app.call) { const ended = app.call; app.call = app.microphone = null; app.callOver(ended, 'left'); }
  },
  callOver(call, reason) { app.say({ type: 'callEnded', reason }, () => lose(call, reason === 'muted' ? M.panelMuted : call.stage === 'talking' ? M.callLost : M.callFailed)); },
  accept(press) { app.say({ type: 'broadcastTalk', ok: true }, () => { if (!press.done) { press.live = true; w.count.spoken++; } }); },
  refuse(press, reason) { app.say({ type: 'broadcastTalk', ok: false, reason }, () => { if (!press.done && !press.live) end(press, APP_REFUSES[reason]); }); },
  close(byPanel, reason = 'touch') {
    const { talk } = app;
    if (!talk) return;
    app.talk = null; app.finger = false;
    const cast = talk.press.started;
    cast.spoke = clock - talk.since;
    if (!talk.answered) app.refuse(talk.press, reason); else if (cast.spoke > 200) w.count.sent++;
    later(w.lag, () => finish(cast));
    if (byPanel) app.say({ type: 'broadcastEnded' }, () => { if (talk.press === w.press && talk.press.held && talk.press.live) letGo(); });
  },
  touch(id) { if (!app.fingers.size) app.finger = true; app.fingers.add(id); app.touched = true; },
  lift(id) { if (!app.fingers.delete(id)) return; app.finger = false; app.touched = true; app.close(true); },
};
app.addEventListener = (_name, fn) => app.listeners.add(fn);
app.removeEventListener = (_name, fn) => app.listeners.delete(fn);

// The owner's side of the button.
const busyNow = () => (w.press && !w.press.done) || (w.call && !w.call.over);
const choices = (list = busyNow() ? w.newest.list : w.list) => (list ?? []).filter(room => room.id !== w.own);
const chosen = (list) => choices(list).filter(room => room.available && !w.unticked.has(room.area.id));
const ids = list => chosen(list).map(room => room.id).sort().join();
const canSpeak = () => !w.panel || Boolean(w.own);
const usable = element => w.added && !element.disabled && !element.hidden;
function attempt(by) {
  if (busyNow()) return null;
  w.skipTiles = false;
  const rooms = chosen().map(room => room.id).sort();
  w.press = w.press?.done ? null : w.press;
  w.newest = null;
  if (!w.list) { w.status = by === 'call' ? M.callFailed : M.nothingSent; return null; }
  if (!rooms.length || !w.connection.connected) { w.status = rooms.length ? M.connectionLost : 'choose'; return null; }
  const areas = Object.keys(AREAS).filter(id => choices().some(room => room.area.id === id && rooms.includes(room.id)))
    .map(id => ({ id, rooms: choices().filter(room => room.area.id === id).map(room => room.id) }));
  w.status = '';
  return w.newest = { n: ++w.attempts, by, rooms, areas, list: w.list, said: [] };
}
function hold(by) {
  if (w.press && !w.press.done && !w.press.held) {
    // The last broadcast still finishes: this press starts nothing, now or later, and the card says so.
    w.count.refused++;
    if (ids(w.list) !== w.press.rooms.join()) w.count.changed++;
    w.press.unsent = true;
    w.press.limit = false;
    return;
  }
  const last = w.press, press = attempt(by);
  if (press && last?.done && ids(last.list) !== press.rooms.join()) w.count.betweenPresses++;
  if (press) { w.press = Object.assign(press, { held: true }); w.count.presses++; }
}
function letGo() {
  const { press } = w;
  if (!press?.held) return;
  press.held = false;
  if (press.done) return;
  if (!w.panel) press.live = press.said.length > 0;
  if (press.live) press.waits = clock + RESULT_WAIT_MS;
  else end(press, M.nothingSent);
}
const fire = (element, name, event = {}) => element.fire(name, { preventDefault() {}, ...event });
function pointerDown(id) {
  if (w.down.has(id)) return;
  w.down.add(id);
  if (w.panel) app.touch(id);
  if (!usable(w.talk)) return;
  w.onTalk.add(id);
  hold(id);
  fire(w.talk, 'pointerdown', { button: 0, pointerId: id, pointerType: 'touch' });
}
function pointerGone(id, names) {
  if (!w.down.delete(id)) return;
  if (w.panel) app.lift(id);
  if (!w.onTalk.delete(id) || !w.added) return;
  // Any finger that leaves Talk ends the hold, on purpose: the panel's app closes for any finger too.
  letGo();
  for (const name of names) fire(w.talk, name, { pointerId: id });
}
const allGone = () => { for (const id of [...w.down]) { w.down.delete(id); w.onTalk.delete(id); if (w.panel) app.lift(id); } };
function hangUp() { end(w.call, ''); w.skipTiles = true; }

const STEPS = {
  down: pointerDown,
  up: id => pointerGone(id, ['pointerup', 'lostpointercapture']),
  cancel: id => pointerGone(id, ['pointercancel', 'lostpointercapture']),
  // The browser took the pointer, or it was let go outside: this alone is heard of it.
  taken: id => pointerGone(id, ['lostpointercapture']),
  key(name) {
    if (!w.added || w.talk.hidden || w.talk.disabled) { w.keyDown = false; return; }
    if (name === 'down') { const repeat = w.keyDown; w.keyDown = true; if (!repeat) hold('key'); fire(w.talk, 'keydown', { key: ' ', repeat }); }
    else if (w.keyDown) { w.keyDown = false; letGo(); fire(w.talk, 'keyup', { key: ' ' }); }
  },
  call() {
    if (!usable(w.dial)) return;
    if (w.panel) { app.touch('call'); app.lift('call'); }
    if (w.call && !w.call.over) { hangUp(); w.count.hungUp++; } else {
      const call = attempt('call');
      if (call) { w.call = Object.assign(call, { stage: 'calling' }); w.count.calls++; }
    }
    fire(w.dial, 'click');
  },
  tile(index) {
    const tiles = w.$('areas').children, tile = tiles[index % (tiles.length || 1)];
    if (!tile || !usable(tile)) return;
    const area = tile.rowKey.slice(5);
    if (!busyNow()) { if (!w.unticked.delete(area)) w.unticked.add(area); w.newest = null; w.status = ''; w.skipTiles = false; }
    fire(tile, 'click');
  },
  wait: () => {},
  see: look => look(),
  microphone: mode => { w.microphone = mode; },
  lost: () => { for (const track of w.tracks) track.lost = true; },
  lag: ms => { w.lag = ms; },
  appLag: ms => { w.appLag = ms; },
  refusal: code => { w.refusal = code; },
  silent: on => { w.silent = on; },
  cut: () => { const cast = w.casts.at(-1); if (cast && (cast.received || cast.taken)) finish(cast, true); },
  answer: answerCall,
  decline(index) {
    const ring = w.rings.at(-1);
    const ringing = !ring || ring.over || ring.answered ? [] : Object.keys(ring.rooms).filter(id => ring.rooms[id] === 'ringing');
    if (ringing.length) { ring.rooms[ringing[index % ringing.length]] = 'declined'; tellCaller(ring); }
  },
  busy: room => { w.busy = room; },
  theyHangUp: () => { const ring = w.rings.at(-1); if (ring?.answered) endCall(ring); },
  link: mode => { w.link = mode; },
  peer(state) {
    const { call } = w;
    if (call?.peer && call.linked) call.peer.now(state);
    else if (state === 'failed' && app.microphone && app.call?.stage === 'talking') { const ended = app.call; app.call = app.microphone = null; app.callOver(ended, 'lost'); }
  },
  connection: state => w.connection[state](),
  move: ([id, area]) => { w.homes[id] = area; w.connection.roomsChanged(); },
  read: () => w.connection.roomsChanged(),
  room(id) { if (!w.offline.delete(id)) w.offline.add(id); w.connection.roomsChanged(); },
  // A panel that is taken out of Home Assistant, or added to it.
  gone(id) { if (!w.gone.delete(id)) w.gone.add(id); w.connection.roomsChanged(); },
  replace: () => { w.hass = { ...w.hass }; if (w.added) w.card.hass = w.hass; },
  remove() {
    if (!w.added) return;
    // A card taken away during a call comes back with the rooms it showed then, until the new list is in.
    if (w.call && !w.call.over) w.list = w.call.list;
    w.keyDown = false; allGone();
    letGo(); w.onTalk.clear();
    if (w.call && !w.call.over) hangUp();
    w.added = w.card.isConnected = false;
    w.card.disconnectedCallback();
  },
  add() { if (!w.added) { w.added = w.card.isConnected = true; w.stale = true; w.card.connectedCallback(); } },
  hide() {
    if (document.visibilityState === 'hidden') return;
    document.visibilityState = 'hidden';
    allGone(); w.keyDown = false;
    if (w.added) letGo();
    document.dispatchEvent(new Event('visibilitychange'));
  },
  show() { if (document.visibilityState === 'hidden') { document.visibilityState = 'visible'; document.dispatchEvent(new Event('visibilitychange')); } },
  leave(name) { if (w.added) letGo(); window.dispatchEvent(new Event(name)); },
  mute(on) { app.muted = on; if (on && w.panel) { app.close(true, 'muted'); if (app.microphone) { const ended = app.call; app.call = app.microphone = null; app.callOver(ended, 'muted'); } } },
  away: on => { app.away = on; },
};

// The rules, as the owner would say them.
function check() {
  if (w.broken) throw w.broken;
  const { press, call } = w, holding = Boolean(press?.held && !press.done);
  // The microphone is open only during a press or a call, and is always let go.
  for (const track of w.tracks) {
    if (track.stopped) continue;
    assert.ok(track.talk ? holding && press.n === track.n : call && !call.over && call.n === track.n, `the microphone is let go (${track.talk ? 'talk' : 'call'} ${track.n})`);
  }
  for (const context of w.contexts) assert.ok(context.closed || (holding && context.n === press.n), 'the sound context is closed');
  for (const peer of w.peers) assert.ok(peer.closed || (!peer.call.over && peer.call === call), 'the link of a call that is over is closed');
  if (w.panel) assert.equal(w.tracks.length + w.contexts.length, 0, 'on a panel the page never has the microphone');
  if (app.talk && !app.waiting) assert.ok(holding && app.talk.press === press, 'the panel is told to close its microphone');
  if (app.call && !app.waiting) assert.ok(call === app.call && !call.over, 'the panel is told that the call is over');
  // A let-go is told to Home Assistant as soon as it listens.
  const cast = press?.started;
  if (cast?.handler && !press.held && !press.done) assert.ok(cast.letGo, 'a let-go is told');
  // What is over is taken back, once.
  for (const { sub, press: owner, call: caller } of [...w.casts, ...w.rings, ...w.offers]) {
    assert.ok(sub.removed <= 1, 'a subscription is taken back once');
    if (sub.taken && (owner ?? caller).done) assert.equal(sub.removed, 1, 'and always');
  }
  if (!w.added) return;

  // The card says what is true.
  const talk = w.talk.textContent, dial = w.dial.textContent, status = w.$('status').textContent, title = w.$('title').textContent;
  const calling = Boolean(call) && !call.over;
  if (holding) {
    assert.ok([M.starting, M.live].includes(talk), `a held press goes on: ${talk} (${status})`);
    assert.equal(talk === M.live, w.panel ? Boolean(press.live) : press.said.length > 0, 'it says to speak once it listens, not before');
  } else assert.equal(talk, press && !press.done ? M.finishing : M.idle, `nothing is held (${status})`);
  if (!w.stale) {
    assert.equal(w.talk.disabled, !canSpeak());
    assert.equal(w.dial.disabled, !calling && (!canSpeak() || Boolean(press && !press.done)), 'Call can be pressed only while nothing else runs');
  }
  if (!w.stale) {
    assert.equal(dial, !calling ? M.call : call.stage === 'calling' ? M.cancelCall : M.hangUp, 'the Call button says how the call stands');
    assert.equal(w.talk.hidden, calling, 'Call and Hold to talk never run at once');
    assert.equal(title, !calling || call.stage === 'calling' ? M.heading : call.stage === 'talking' ? call.name : M.connecting);
  }
  if (!calling) { assert.equal(w.$('picture').children.length, 0, 'no picture is left behind'); assert.ok(!call?.player?.srcObject, 'nobody is heard any more'); }
  if (press?.unsent && !press.done) assert.equal(status, M.nothingSent, 'a press while the last broadcast finishes says so');
  // Asked for an area, the card is quiet again once there was one.
  if (w.status === 'choose' && chosen().length) w.status = null;
  if (!busyNow() && w.status !== null && canSpeak() && !w.stale && w.list) {
    if (w.status === 'some') assert.ok(status, 'a press that nobody was heard in says so');
    else if (w.status === 'choose') assert.ok(status, 'a press with no area to go to says so');
    else assert.equal(status, w.status || (choices().length ? '' : M.noRooms), 'the card says how the newest attempt ended');
  }
  // The tiles show where a broadcast or call goes, or where the next one would.
  const going = busyNow() ? (calling ? call : press).rooms : null;
  if (!w.stale && w.list) for (const tile of w.$('areas').children) {
    const to = choices().filter(room => room.area.id === tile.rowKey.slice(5)).some(room => (going ? going.includes(room.id) : chosen().includes(room)));
    assert.equal(tile.getAttribute('aria-pressed'), String(to), 'a tile shows whether its area is spoken to');
  }
  // One true result per area, for the newest press only.
  // Known and filed: the provisional results of a call that was called off locally stay (`skipTiles`).
  if (w.stale || w.skipTiles || !w.list) return;
  if (w.newest?.by === 'call' && w.newest.over && !w.newest.ring?.over) return;
  const tiles = new Map(w.$('areas').children.map(tile => [tile.rowKey.slice(5), tile.line.textContent]));
  for (const area of Object.keys(AREAS)) {
    const rooms = choices().filter(room => room.area.id === area);
    assert.equal(tiles.has(area), rooms.length > 0);
    if (!rooms.length) continue;
    // An area that gained or lost a panel since claims nothing.
    const claimed = w.newest?.results?.get(area), known = claimed?.map(([id]) => id).sort().join() === rooms.map(room => room.id).sort().join() ? claimed : undefined;
    assert.equal(tiles.get(area), line(rooms, known), `${AREAS[area]} shows the newest press's own result`);
  }
}
function line(rooms, known) {
  const missed = (known ?? rooms.filter(room => !room.available).map(room => [room.id, 'offline'])).filter(([, result]) => !REACHED.includes(result));
  if (missed.length === rooms.length && missed.every(([, result]) => result === missed[0][1])) return WORDS[missed[0][1]];
  if (missed.length) return rooms.filter(room => missed.some(([id]) => id === room.id)).map(room => `${room.name}: ${WORDS[missed.find(([id]) => id === room.id)[1]]}`).join(', ');
  if (known) return WORDS[['ringing', 'answered', 'played', 'heard'].find(result => known.some(item => item[1] === result))];
  return rooms.length === 1 ? '1 panel' : `${rooms.length} panels`;
}

async function pass(ms) {
  const until = clock + ms;
  for (;;) {
    const next = timers.reduce((first, timer) => (!first || timer.due < first.due || (timer.due === first.due && timer.serial < first.serial) ? timer : first), null);
    if (!next || next.due > until) break;
    clock = next.due;
    timers = timers.filter(timer => timer !== next);
    // What only time ends: a result that never came, a call that never connects or stays dropped.
    if (w.press && !w.press.done && w.press.waits <= clock) end(w.press, M.noResult);
    const { call } = w;
    if (call && !call.over && !w.panel && ((call.stage === 'connecting' && clock >= call.answered + CONNECT_MS) || clock >= call.dropped)) lose(call, call.stage === 'talking' ? M.callLost : M.callFailed);
    next.fn();
    await tick();
    // Of what falls on the same moment, the order is nobody's promise.
    if (!timers.some(timer => timer.due === clock)) check();
  }
  clock = until;
}

async function play(order, panel, lag = 20) {
  clock = 0; timers = []; app.reset(); app.microphone = null;
  w = { panel, lag, appLag: 10, microphone: 'grant', link: 'ok', refusal: null, silent: false, busy: null, offline: new Set(), gone: new Set(), homes: {}, unticked: new Set(), own: null,
    list: null, stale: true, attempts: w?.attempts ?? 0, contexts: [], tracks: [], peers: [], casts: [], rings: [], offers: [], subs: [], down: new Set(), onTalk: new Set(),
    press: null, call: null, newest: null, status: '', added: true, count: w?.count ?? {} };
  for (const name of ['presses', 'sent', 'spoken', 'results', 'refused', 'changed', 'whileHeld', 'whileFinishing', 'betweenPresses', 'calls', 'rang', 'answered', 'talked', 'hungUp']) w.count[name] ??= 0;
  w.rooms = () => HOME.filter(([id]) => !w.gone.has(id)).map(([id, name, home]) => { const area = w.homes[id] ?? home; return { id, name, area: { id: area, name: AREAS[area] }, available: !w.offline.has(id) }; });
  w.connection = new Connection();
  document.visibilityState = 'visible';
  window.isSecureContext = !panel;
  if (panel) { window.__panelAssistantWebView = true; window.haPaneldV2 = app; } else { delete window.__panelAssistantWebView; delete window.haPaneldV2; }
  const card = w.card = new Card();
  w.$ = id => card.shadowRoot.querySelector(`#${id}`);
  w.talk = w.$('talk'); w.dial = w.$('call');
  w.talk.setPointerCapture = () => {};
  w.hass = { language: 'en', states: {}, connection: w.connection, callApi: async () => ({}) };
  card.setConfig({});
  card.hass = w.hass;
  card.isConnected = true;
  card.connectedCallback();
  let at = -1;
  try {
    await pass(200);
    for (const [index, [name, value, ms = 0]] of order.entries()) {
      at = index;
      // A touch or key reaches the page through the app, behind whatever the app has already answered: its answers
      // carry no name of the press they belong to, so the card relies on that.
      while (panel && app.waiting && ['down', 'key', 'call'].includes(name)) await pass(10);
      STEPS[name](value);
      await tick();
      check();
      await pass(ms);
    }
    at = 'the end';
    await settle();
  } catch (error) {
    error.at = at;
    throw error;
  } finally {
    card.isConnected = false;
    try { card.disconnectedCallback(); await tick(); } catch { /* The order already failed. */ }
  }
}

// Everything is let go and working again: the card comes to rest, and the next press and the next call work.
async function settle() {
  STEPS.show(); STEPS.add();
  for (const id of [...w.down]) STEPS.up(id);
  if (w.keyDown) STEPS.key('up');
  await tick(); check();
  Object.assign(w, { lag: 20, appLag: 10, microphone: 'grant', link: 'ok', refusal: null, silent: false, busy: null });
  app.muted = app.away = false;
  w.connection.back();
  await pass(20000);
  assert.ok(!w.press || w.press.done, 'a press comes to its end');
  if (w.call && !w.call.over) {
    if (w.call.stage === 'talking') { await pass(120000); assert.ok(!w.call.over, 'an untouched call stays up'); }
    STEPS.call();
    await tick(); check();
    await pass(500);
  }
  w.offline.clear(); w.gone.clear(); w.homes = {};
  w.connection.roomsChanged();
  await pass(100);
  for (const [index, tile] of w.$('areas').children.entries()) if (w.unticked.has(tile.rowKey.slice(5))) STEPS.tile(index);
  await pass(100);
  assert.equal(w.talk.disabled, false);
  assert.deepEqual([app.talk, app.call, app.microphone ?? null], [null, null, null]);
  const count = w.count, { sent, results } = w.count = { ...count };
  for (let again = 0; again < 2; again++) {
    STEPS.down(1); await tick(); check(); await pass(1000);
    assert.equal(w.talk.textContent, M.live, 'a new press works');
    STEPS.up(1); await tick(); check(); await pass(5000);
  }
  assert.deepEqual([w.count.sent - sent, w.count.results - results], [2, 2], 'is heard, and shows its result');
  STEPS.call(); await tick(); check(); await pass(500);
  STEPS.answer(1); await tick(); check(); await pass(1500);
  assert.equal(w.call.stage, 'talking', 'a new call works');
  STEPS.theyHangUp(); await pass(500);
  assert.ok(w.call.over && !busyNow());
  w.count = count; // Only what the order itself held is counted.
}

// A fixed generator: the same seed is the same order on every machine.
function random(seed) {
  let state = seed >>> 0;
  return () => { state = state + 0x6D2B79F5 | 0; let t = Math.imul(state ^ state >>> 15, 1 | state); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; };
}
// [how often, step, its values]
const DECK = [[16, 'down', [1, 1, 1, 2]], [13, 'up', [1, 1, 1, 2]], [2, 'cancel', [1]], [2, 'taken', [1]], [5, 'key', ['down', 'down', 'up', 'up']], [11, 'call', [null]], [4, 'tile', [0, 1, 2]], [9, 'wait', [null]],
  [5, 'microphone', ['grant', 'grant', 'slow', 'slow', 'refuse', 'silent']], [1, 'lost', [null]], [3, 'lag', [20, 300, 900]], [2, 'appLag', [10, 150, 400]], [3, 'refusal', [null, 'busy', 'not_found']], [1, 'silent', [false, true]],
  [2, 'cut', [null]], [12, 'answer', [0, 1, 2]], [4, 'decline', [0, 1]], [1, 'busy', [null, 'l']], [3, 'theyHangUp', [null]], [5, 'link', ['ok', 'ok', 'fails', 'never', 'error', 'unheard']], [4, 'peer', ['disconnected', 'connected', 'failed']],
  [4, 'connection', ['drop', 'back', 'back']], [4, 'room', ['l', 'b', 'd']], [3, 'gone', ['l', 'b', 'd']], [2, 'move', [['l', 'bed'], ['l', 'hall'], ['b', 'hall'], ['b', 'bed']]], [2, 'read', [null]], [2, 'replace', [null]], [2, 'remove', [null]], [3, 'add', [null]], [2, 'hide', [null]], [3, 'show', [null]], [1, 'leave', ['blur', 'pagehide']], [3, 'mute', [true, false]], [1, 'away', [true, false, false]]]
  .flatMap(([times, ...card]) => Array(times).fill(card));
const WAITS = [0, 0, 5, 40, 120, 400, 400, 1300, 1300, 1900, 3500, 6000, 13000];
// Most presses are spoken into, and most calls ring before the next thing happens.
const HELD = { down: [40, 400, 1300, 1300, 1900, 3500], up: [5, 40, 120, 400, 1900, 3500, 6000], room: [0, 40], gone: [0, 40], move: [0, 40], key: [40, 400, 1300], call: [40, 400, 1300, 1300], answer: [40, 400, 1300, 3500] };
function shuffle(seed) {
  const next = random(seed), pick = list => list[Math.floor(next() * list.length)];
  // Some homes begin with a panel that is off.
  const off = pick([null, null, 'l', 'd']), order = off ? [['room', off, 0], ['read', null, 40]] : [];
  for (let left = 15 + Math.floor(next() * 11); left > 0; left--) {
    // What usually follows: a finger that is down lifts, one that lifted presses again, a call that rings is answered.
    const [last, value] = order.at(-1) ?? [], usual = next() < 0.5 && ({ down: ['up', [value]], up: ['down', [value]], key: ['key', ['up']], call: ['answer', [0, 1, 2]], answer: ['peer', ['disconnected']], peer: ['peer', ['connected']], room: ['read', [null]], move: ['read', [null]] })[last];
    // A panel comes or goes while a broadcast finishes, and Talk is pressed again.
    if (last === 'down' && next() < 0.1) order.push([pick(['room', 'gone']), pick(['l', 'b', 'd']), pick(HELD.room)]);
    if (last === 'up' && next() < 0.15) order.push(['room', off ?? 'l', 0], ['read', null, 40], ['down', 1, pick(HELD.down)]);
    const [name, values] = usual || pick(DECK);
    order.push([name, pick(values), pick(HELD[name] ?? WAITS)]);
  }
  return order;
}
async function failure(order, panel) { try { await play(order, panel); return null; } catch (error) { return error; } }
async function shorten(order, panel) {
  for (let changed = true; changed;) {
    changed = false;
    for (let index = 0; index < order.length; index++) {
      const shorter = order.toSpliced(index, 1);
      if (await failure(shorter, panel)) { order = shorter; index--; changed = true; }
    }
  }
  return order;
}

for (const panel of [false, true]) test(`every order of ${panel ? 'a panel\'s own dashboard' : 'a phone or computer'} keeps the owner's rules`, async t => {
  w = undefined;
  for (let seed = SEED; seed < SEED + ORDERS; seed++) {
    const order = shuffle(panel ? seed + 0x40000000 : seed), error = await failure(order, panel);
    if (!error) continue;
    const short = await shorten(order, panel), last = await failure(short, panel);
    assert.fail(`order ${seed}, at ${last.at}: ${last.stack?.split('\n').slice(0, 6).join('\n')}\n${short.map(step => JSON.stringify(step)).join('\n')}`);
  }
  t.diagnostic(`${ORDERS} orders: ${JSON.stringify(w.count)}`);
  // The orders are worth something only while they hold these.
  for (const [name, least] of Object.entries({ sent: 0.6, results: 0.5, refused: 0.1, changed: 0.02, whileHeld: 0.05, whileFinishing: 0.05, betweenPresses: 0.05, answered: 0.2, talked: 0.15, hungUp: 0.2 })) assert.ok(w.count[name] >= least * ORDERS, `enough orders hold ${name}: ${w.count[name]}`);
});

// Two presses on a real panel sent nothing. The first: a finger woke the dark screen, 2.8 s later another held Talk
// for 1.5 s, and the page heard of it 0.4 s late.
test('a press shortly after the screen woke, heard late by a busy page, is sent', async () => {
  w = undefined;
  await play([['hide', null, 60000], ['show', null, 2800], ['appLag', 400, 0], ['down', 1, 1100], ['up', 1, 5000],
    ['see', () => assert.deepEqual([w.count.sent, w.count.results], [1, 1])]], true);
});

// The second: Talk held again 1.8 s after the finger of the last broadcast lifted, before its result was in.
for (const panel of [false, true]) test(`a press while the last broadcast is finishing sends nothing, says so and starts nothing later, on ${panel ? 'a panel' : 'a phone'}`, async () => {
  const shown = () => [w.count.presses, w.casts.length, w.count.results, w.talk.textContent, w.$('status').textContent];
  for (const again of [['down', 1, 100], ['key', 'down', 100]]) {
    w = undefined;
    await play([['down', 1, 1200], ['up', 1, 1000], again,
      ['see', () => assert.deepEqual(shown(), [1, 1, 0, M.finishing, M.nothingSent])], ['wait', null, 5000],
      ['see', () => assert.deepEqual(shown(), [1, 1, 1, M.idle, M.nothingSent], 'the first result shows, and the finger still down starts nothing')],
      ['see', () => assert.deepEqual([app.microphone ?? null, app.talk, w.contexts.filter(context => !context.closed)], [null, null, []])],
      again[0] === 'key' ? ['key', 'up', 100] : ['up', 1, 100], ['down', 1, 1200], ['up', 1, 5000],
      ['see', () => assert.deepEqual(shown(), [2, 2, 2, M.idle, ''], 'a new press works')]], panel);
  }
});
test('the press after a refused one goes to the rooms then shown, though one came online and one moved meanwhile', async () => {
  for (const panel of [false, true]) {
    w = undefined;
    const rooms = () => w.casts.map(cast => cast.sub.message.rooms.includes('d'));
    await play([['room', 'd', 0], ['read', null, 100], ['down', 1, 1200], ['up', 1, 1000], ['room', 'd', 0], ['move', ['l', 'bed'], 0], ['read', null, 100], ['down', 1, 5000],
      ['see', () => assert.deepEqual([rooms(), w.count.changed], [[false], 1])], ['up', 1, 100], ['down', 1, 1200],
      ['see', () => assert.deepEqual(rooms(), [false, true])], ['up', 1, 5000]], panel);
  }
});
for (const panel of [false, true]) for (const comes of [true, false]) test(`a room that ${comes ? 'appears' : 'disappears'} on an open card counts from the next press on, on ${panel ? 'a panel' : 'a phone'}`, async () => {
  const sent = () => w.casts.map(cast => cast.sub.message.rooms.includes('l'));
  const tile = () => w.$('areas').children.some(area => area.rowKey === 'area:hall');
  const expect = (...now) => ['see', () => assert.deepEqual([sent(), tile(), w.$('status').textContent], now)];
  const change = ['gone', 'l', 200], before = comes ? [change] : [], next = [['down', 1, 1200], ['up', 1, 5000], expect([!comes, comes], comes, '')];
  for (const order of [
    // While Talk is held: the tiles stay as they were spoken to until the result is in.
    [['down', 1, 600], change, ['wait', null, 600], expect([!comes], !comes, M.live), ['up', 1, 5000], expect([!comes], comes, ''), ...next],
    // While that broadcast finishes: Talk pressed again sends nothing, to neither the old rooms nor the new.
    [['down', 1, 1200], ['up', 1, 200], change, ['down', 1, 300], expect([!comes], !comes, M.nothingSent), ['wait', null, 5000], expect([!comes], comes, M.nothingSent), ['up', 1, 100], ...next],
    // Between two presses.
    [['down', 1, 1200], ['up', 1, 5000], change, expect([!comes], comes, ''), ...next],
  ]) { w = undefined; await play([...before, ...order], panel); }
});
test('Call shows that it is calling while the browser still asks for the microphone', async () => {
  w = undefined;
  await play([['microphone', 'slow', 0], ['call', null, 500], ['see', () => assert.deepEqual([w.dial.textContent, w.talk.hidden], [M.cancelCall, true])]], false);
});
for (const [name, step, text] of [['press', ['down', 1, 300], M.nothingSent], ['call', ['call', null, 300], M.callFailed]]) test(`a ${name} before the list of areas has arrived says that it came to nothing`, async () => {
  w = undefined;
  await play([step, ['see', () => assert.equal(w.$('status').textContent, text)]], false, 900);
});
