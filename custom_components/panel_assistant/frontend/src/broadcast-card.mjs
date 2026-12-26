// The dashboard card that broadcasts speech: hold the button and the chosen rooms' panels play it.
import { frontendMessages, formatFrontendMessage } from './frontend-localization.mjs';
import { keyedRows, setAttr, setDisabled, setText } from './dom-update.mjs';
import { node } from './dom-build.mjs';
import { RATE, FRAME_SAMPLES, createDownsampler, createFramer, packet } from './broadcast-audio.mjs';

const TAG = 'panel-assistant-broadcast';
// The names the panel app adds to its dashboard pages.
export const PANEL_APP_GLOBALS = ['__panelAssistantWebView', '__panelMicrophone', '__panelMicrophoneState',
  '__panelNotifications', '__panelNotificationAdmission', 'haPaneldV2'];
const MAX_PENDING = 3 * RATE / FRAME_SAMPLES;
// Longer than Home Assistant's own deadline: it sends the end within 13 s of the sender's last sound, with
// what each room has reported by then, however many rooms stall.
const RESULT_WAIT_MS = 15000;
// `played` is Home Assistant's own view; `heard` is a room whose panel confirmed the sound came out.
const RESULT_TEXT = { heard: 'resultPlayed', played: 'resultSent', muted: 'resultMuted', offline: 'resultOffline', interrupted: 'resultInterrupted', failed: 'resultFailed' };
// The panel app only answers when asked: while it cannot speak yet (its session is not up, or it is muted)
// the card asks again this often, so a wall panel that is never reopened still gets its Talk button.
const PANEL_RETRY_MS = 10000;
// Why the panel app would not open its microphone, or Panel Assistant would not take the start; any other
// reason is a start that failed.
const REFUSAL_TEXT = { busy: 'panelBusy', muted: 'panelMuted', touch: 'nothingSent' };

const MARKUP = `<style>
  .box{padding:0 16px 16px;color:var(--primary-text-color)}
  button{font:inherit;min-height:48px;border-radius:12px;cursor:pointer}
  button:disabled{opacity:.5;cursor:default}
  #rooms button[aria-pressed=true]:disabled{opacity:1}
  button:focus-visible{outline:2px solid var(--primary-text-color);outline-offset:2px}
  #rooms{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:12px}
  #rooms button{padding:0 16px;background:none;border:1px solid var(--divider-color);color:var(--secondary-text-color);overflow-wrap:anywhere}
  #rooms button[aria-pressed=true]{border-color:var(--primary-color);color:var(--primary-text-color)}
  #rooms button[aria-pressed=true]::before{content:"✓ ";color:var(--primary-color)}
  #talk{width:100%;min-height:72px;border:0;font-weight:600;background:var(--primary-color);color:var(--text-primary-color,#fff);touch-action:none;user-select:none;-webkit-user-select:none;-webkit-touch-callout:none}
  #talk.live{background:var(--error-color)}
  #status{margin:12px 0 0}
  #status:empty{display:none}
  #status.spoken{position:absolute;width:1px;height:1px;margin:0;overflow:hidden;clip-path:inset(50%)}
  #results{list-style:none;margin:12px 0 0;padding:0;color:var(--secondary-text-color)}
  #results:empty{display:none}
</style>
<ha-card id="card"><div class="box">
  <div id="rooms" role="group"></div>
  <button id="talk" type="button"></button>
  <div aria-live="polite"><p id="status"></p><ul id="results"></ul></div>
</div></ha-card>`;

const inPanelApp = () => PANEL_APP_GLOBALS.some(name => name in window);
// Asks the panel app, which answers every listener on the same object.
const askPanel = type => window.haPaneldV2?.postMessage(JSON.stringify({ type }));
const hasMicrophone = () => window.isSecureContext && Boolean(navigator.mediaDevices?.getUserMedia);
// The one broadcast on this page that has or is asking for the panel's microphone. Every card on the page hears
// every answer of the app, so only one press at a time may ask it.
let speaking = null;

function stopMicrophone(live) {
  if (speaking === live) {
    speaking = null;
    if (live.asked) askPanel('broadcastStop');
  }
  if (live.processor) { live.processor.onaudioprocess = null; live.processor.disconnect(); }
  for (const track of live.stream?.getTracks() ?? []) track.stop();
  live.context?.close().catch(() => {});
  live.processor = live.stream = live.context = null;
}

class BroadcastCard extends HTMLElement {
  #hass; #title; #language; #messages = frontendMessages('broadcast', 'en');
  #rooms = null; #roomsFailed = false;
  // The panel this page is on, once its app says it can speak for the card. Its microphone never reaches
  // this page: the app sends the sound itself.
  #ownRoom = null; #asking = null;
  #unselected = new Set();
  // The one broadcast that is starting, live or finishing; those phases are also their texts' keys.
  #live = null;
  // [message key, values] for the status line.
  #message = null;
  #results = [];
  #listening = false;
  #$ = id => this.shadowRoot.querySelector(`#${id}`);

  static getStubConfig() { return {}; }

  constructor() {
    super();
    this.attachShadow({ mode: 'open' });
    this.shadowRoot.innerHTML = MARKUP;
    const talk = this.#$('talk');
    talk.addEventListener('pointerdown', event => {
      if (event.button !== 0) return;
      event.preventDefault();
      talk.setPointerCapture(event.pointerId);
      this.#press(event.pointerId);
    });
    // A button that loses focus never hears the key come up, and a browser menu opened
    // mid-hold takes the pointer: the release then arrives as lostpointercapture alone.
    for (const name of ['pointerup', 'pointercancel', 'lostpointercapture', 'blur']) talk.addEventListener(name, this.#release);
    talk.addEventListener('keydown', event => {
      if (event.key !== ' ' && event.key !== 'Enter') return;
      event.preventDefault();
      if (!event.repeat) this.#press();
    });
    // With a second mouse button down, letting go of the first arrives as a move alone.
    // Only the pointer whose press began the hold: one passing over a keyboard hold lets nothing go.
    talk.addEventListener('pointermove', event => {
      if (event.pointerType !== 'touch' && !(event.buttons & 1) && this.#live && event.pointerId === this.#live.pointer) this.#release();
    });
    // Any key: one let go while Command is held never reports itself.
    talk.addEventListener('keyup', this.#release);
    talk.addEventListener('contextmenu', event => event.preventDefault());
  }

  setConfig(config) {
    this.#title = typeof config?.title === 'string' ? config.title : undefined;
    this.#render();
  }

  getCardSize() { return 3; }

  set hass(hass) {
    this.#hass = hass;
    const language = hass.locale?.language ?? hass.language;
    if (language !== this.#language) {
      this.#language = language;
      this.#messages = frontendMessages('broadcast', language);
      this.#render();
    }
    this.#listen();
  }

  connectedCallback() { this.#listen(); }

  disconnectedCallback() {
    this.#release();
    if (this.#listening) this.#listeners('removeEventListener');
    this.#listening = false;
    clearTimeout(this.#asking);
  }

  #listen() {
    if (this.#listening || !this.#hass || !this.isConnected) return;
    this.#listening = true;
    this.#listeners('addEventListener');
    this.#loadRooms();
    askPanel('broadcastQuery');
  }

  #listeners(method) {
    window.haPaneldV2?.[method]('message', this.#panelSays);
    this.#hass.connection[method]('ready', this.#loadRooms);
    this.#hass.connection[method]('disconnected', this.#disconnected);
    document[method]('visibilitychange', this.#visibility);
    // A button let go over another window is never seen here.
    for (const name of ['pagehide', 'blur']) window[method](name, this.#release);
  }

  // A page that comes back to the front may have missed panels coming and going.
  #visibility = () => {
    if (document.visibilityState === 'hidden') { this.#release(); return; }
    askPanel('broadcastQuery');
    if (!this.#live) this.#loadRooms();
  };
  #disconnected = () => { if (this.#live) this.#close(['connectionLost']); };

  #loadRooms = async () => {
    try {
      this.#rooms = await this.#hass.callWS({ type: 'panel_assistant/broadcast/rooms' });
      this.#roomsFailed = false;
    } catch { this.#roomsFailed = true; }
    if (this.#message?.[0] === 'pickRoom' && this.#choices()?.some(room => this.#selected(room))) this.#message = null;
    this.#render();
  };

  // A panel never plays what is said at it, so its own room is no choice.
  #choices() { return this.#rooms?.filter(room => room.id !== this.#ownRoom); }

  #canSpeak() { return inPanelApp() ? Boolean(this.#ownRoom) : hasMicrophone(); }

  #selected(room) { return room.available && !this.#unselected.has(room.id); }

  // `pointer` is the pointer holding Talk down, or null for a key.
  #press(pointer = null) {
    if (this.#live || speaking || !this.#hass || !this.#canSpeak()) return;
    const choices = this.#choices();
    if (!choices?.length) { this.#loadRooms(); return; }
    const rooms = choices.filter(room => this.#selected(room));
    const { connection } = this.#hass;
    this.#results = [];
    this.#message = !rooms.length ? ['pickRoom'] : connection.connected === false ? ['connectionLost'] : null;
    if (!this.#message) {
      this.#live = { phase: 'starting', pointer, rooms, connection, source: this.#ownRoom, pending: [], framer: createFramer(), frames: 0, maxSeconds: 60 };
      if (this.#live.source) {
        // The app is asked to talk only once this start is taken: what is said then plays in these rooms alone.
        speaking = this.#live;
        this.#subscribe(this.#live);
      } else {
        // Made inside the press itself: a touch browser lets sound run only from a gesture.
        this.#live.context = new AudioContext();
        this.#live.context.resume().catch(() => {});
        this.#start(this.#live);
      }
    // The list may be older than a panel that has since connected: read it again for the next press.
    } else if (!rooms.length) this.#loadRooms();
    this.#render();
  }

  // One press opens the panel's microphone once, so nothing here ever asks for it again.
  #panelSays = ({ data }) => {
    const said = JSON.parse(data);
    const live = this.#live;
    if (said.type === 'broadcastState') {
      this.#ownRoom = said.room;
      clearTimeout(this.#asking);
      if (!said.room && this.#listening) this.#asking = setTimeout(() => askPanel('broadcastQuery'), PANEL_RETRY_MS);
      this.#render();
    }
    else if (!live?.asked) return;
    else if (said.type === 'broadcastTalk' && live.phase === 'starting') {
      if (said.ok) { live.phase = 'live'; this.#render(); return; }
      speaking = null;
      this.#close([REFUSAL_TEXT[said.reason] ?? 'startFailed']);
    // The panel closed it: with nearly every let-go, because the app sees the finger lift first.
    } else if (said.type === 'broadcastEnded' && live.phase === 'live') { speaking = null; this.#release(); }
  };

  async #start(live) {
    try {
      live.stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      // Let go while the browser was still asking.
      if (this.#live !== live) { stopMicrophone(live); return; }
      const { context } = live;
      const downsample = createDownsampler(context.sampleRate, RATE);
      const processor = live.processor = context.createScriptProcessor(4096, 1, 1);
      const mute = context.createGain();
      mute.gain.value = 0;
      processor.onaudioprocess = event => this.#hear(live, downsample(event.inputBuffer.getChannelData(0)));
      context.createMediaStreamSource(live.stream).connect(processor);
      processor.connect(mute);
      mute.connect(context.destination);
    } catch {
      if (this.#live === live) this.#close(['microphoneFailed']);
    }
  }

  // The rooms chime as soon as this arrives, so it waits until the browser's microphone is heard; for a panel
  // they chime once the panel is heard, so it comes first. Never repeated after a reconnect: that would start a
  // second broadcast nobody is speaking into.
  #subscribe(live) {
    live.subscription = live.connection.subscribeMessage(event => this.#event(live, event),
      { type: 'panel_assistant/broadcast/start', rooms: live.rooms.map(room => room.id), ...(live.source && { source: live.source }) }, { resubscribe: false });
    live.subscription.catch(error => { if (this.#live === live) this.#close([REFUSAL_TEXT[error?.code] ?? 'startFailed']); });
  }

  #hear(live, samples) {
    if (live.phase === 'starting') { live.phase = 'live'; this.#subscribe(live); this.#render(); }
    const frames = live.framer.push(samples);
    live.frames += frames.length;
    live.pending.push(...frames);
    this.#send(live);
    if (live.pending.length > MAX_PENDING) live.pending.splice(0, live.pending.length - MAX_PENDING);
    if (live.frames * FRAME_SAMPLES >= live.maxSeconds * RATE) {
      this.#message = ['limitReached', { seconds: live.maxSeconds }];
      this.#release();
    }
  }

  // Sends what is waiting once the server is ready, and the let-go after the last of it.
  #send(live) {
    if (live.handler === undefined) return;
    const { socket } = live.connection;
    for (const frame of live.pending.splice(0)) socket.send(packet(live.handler, frame));
    if (live.phase === 'finishing') socket.send(packet(live.handler));
  }

  #event(live, event) {
    if (this.#live !== live) return;
    if (event.kind === 'ready') {
      live.handler = event.handler;
      live.maxSeconds = event.max_seconds;
      if (live.source) { live.asked = true; askPanel('broadcastTalk'); }
      this.#send(live);
    } else if (event.kind === 'end') {
      this.#results = live.rooms.map(room => ({ id: room.id, name: room.name, result: event.heard?.includes(room.id) ? 'heard' : event.rooms[room.id] }));
      this.#close(this.#message);
    }
  }

  #release = () => {
    const live = this.#live;
    if (!live || live.phase === 'finishing') return;
    if (live.phase === 'starting') { this.#close(['nothingSent']); return; }
    live.phase = 'finishing';
    stopMicrophone(live);
    live.pending.push(...live.framer.flush());
    live.timer = setTimeout(() => this.#close(['noResult']), RESULT_WAIT_MS);
    this.#send(live);
    this.#render();
  };

  // The one way a broadcast stops being this card's: microphone closed, subscription removed.
  #close(message) {
    const live = this.#live;
    this.#live = null;
    this.#message = message;
    clearTimeout(live.timer);
    stopMicrophone(live);
    live.subscription?.then(unsubscribe => unsubscribe()).catch(() => {});
    this.#render();
    this.#loadRooms();
  }

  #statusText() {
    const messages = this.#messages;
    if (!this.#live) {
      if (!this.#canSpeak()) return inPanelApp() ? messages.panelApp : messages.needsHttps;
      if (!this.#message && !this.#rooms && this.#roomsFailed) return messages.roomsFailed;
      if (!this.#message && this.#choices()?.length === 0) return messages.noRooms;
    }
    return this.#message ? formatFrontendMessage(messages[this.#message[0]], this.#message[1] ?? {}) : '';
  }

  #render() {
    const messages = this.#messages;
    setAttr(this.#$('card'), 'header', this.#title ?? messages.heading);
    setAttr(this.#$('rooms'), 'aria-label', messages.rooms);
    const chips = keyedRows(this.#$('rooms'), this.#choices() ?? [], room => room.id, room => JSON.stringify([room, this.#language]), room => {
      const chip = node('button', room.available ? room.name : formatFrontendMessage(messages.roomOffline, { room: room.name }));
      chip.setAttribute('type', 'button');
      chip.addEventListener('click', () => {
        if (!room.available || this.#live) return;
        if (!this.#unselected.delete(room.id)) this.#unselected.add(room.id);
        if (!this.#live) this.#message = null;
        this.#render();
      });
      return chip;
    });
    // While a broadcast runs the chips show where it is going, which was fixed at the press.
    const going = this.#live?.rooms;
    for (const chip of chips) {
      setAttr(chip, 'aria-pressed', String(going ? going.some(room => room.id === chip.item.id) : this.#selected(chip.item)));
      setDisabled(chip, Boolean(going) || !chip.item.available);
    }
    const talk = this.#$('talk');
    const phase = this.#live?.phase;
    setText(talk, messages[phase ?? 'idle']);
    setAttr(talk, 'class', phase);
    setDisabled(talk, !this.#canSpeak());
    // The button already shows the phase, so then the line only speaks it.
    const status = this.#statusText();
    setText(this.#$('status'), status || messages[phase]);
    setAttr(this.#$('status'), 'class', !status && phase ? 'spoken' : null);
    keyedRows(this.#$('results'), this.#results, item => item.id, item => JSON.stringify([item, this.#language]), item =>
      node('li', formatFrontendMessage(messages.result, { room: item.name, result: messages[RESULT_TEXT[item.result] ?? RESULT_TEXT.failed] })));
  }
}

// The frontend replaces the page's element registry when it starts, and an element defined before that is
// unknown to the one the dashboard asks. So wait for the frontend's own root element, then define.
customElements.whenDefined('home-assistant').then(() => {
  if (!customElements.get(TAG)) customElements.define(TAG, BroadcastCard);
});
window.customCards ??= [];
if (!window.customCards.some(card => card.type === TAG)) {
  const { heading, description } = frontendMessages('broadcast', document.documentElement?.lang);
  window.customCards.push({ type: TAG, name: heading, description, preview: false });
}
