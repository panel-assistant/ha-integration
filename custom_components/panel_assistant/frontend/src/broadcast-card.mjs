// The dashboard card that speaks to panels: hold a button and the panels in the chosen areas play what is said,
// or call them and talk with whoever answers first.
import { frontendMessages, formatFrontendMessage, formatFrontendPlural } from './frontend-localization.mjs';
import { keyedRows, setAttr, setDisabled, setText } from './dom-update.mjs';
import { node } from './dom-build.mjs';
import { openLink } from './call-link.mjs';
import { RATE, FRAME_SAMPLES, createDownsampler, createFramer, packet } from './broadcast-audio.mjs';
import { ICON_SVG } from './tokens.mjs';

const TAG = 'panel-assistant-broadcast';
// The names the panel app adds to its dashboard pages.
export const PANEL_APP_GLOBALS = ['__panelAssistantWebView', '__panelMicrophone', '__panelMicrophoneState',
  '__panelNotifications', '__panelNotificationAdmission', 'haPaneldV2'];
const MAX_PENDING = 3 * RATE / FRAME_SAMPLES;
// Longer than Home Assistant's own deadline: it sends the end within 13 s of the sender's last sound, with
// what each room has reported by then, however many rooms stall.
const RESULT_WAIT_MS = 15000;
// `played` is Home Assistant's own view; `heard` is a room whose panel confirmed the sound came out.
const RESULT_TEXT = { heard: 'resultPlayed', played: 'resultSent', muted: 'resultMuted', offline: 'resultOffline', interrupted: 'resultInterrupted', failed: 'resultFailed',
  ringing: 'ringing', answered: 'resultEnded', declined: 'resultDeclined', no_answer: 'resultNoAnswer', busy: 'resultBusy', unsupported: 'resultUnsupported' };
// The panel app only answers when asked: while it cannot speak yet (its session is not up, or it is muted)
// the card asks again this often, so a wall panel that is never reopened still gets its Talk button.
const PANEL_RETRY_MS = 10000;
// Why the panel app would not open its microphone, or Panel Assistant would not take the start; any other
// reason is a start that failed.
const REFUSAL_TEXT = { busy: 'panelBusy', muted: 'panelMuted', touch: 'nothingSent' };

// Results that did not reach the room's ears are named on the area's tile, with a dot.
const RESULT_QUIET = new Set(['heard', 'played', 'ringing', 'answered']);
const glyph = shape => `url('data:image/svg+xml,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">${shape}</svg>`)}')`;
// mdi:bullhorn: this button makes an announcement.
const BULLHORN = glyph('<path d="M12 8H4a2 2 0 0 0-2 2v4a2 2 0 0 0 2 2h1v4a1 1 0 0 0 1 1h2a1 1 0 0 0 1-1v-4h3l5 4V4l-5 4m9.500 4c0 1.710-.96 3.260-2.500 4V8c1.530.75 2.500 2.300 2.500 4z"/>');
// mdi:phone, and mdi:phone-hangup by turning it.
const PHONE = glyph('<path d="M6.620 10.790c1.440 2.830 3.760 5.150 6.590 6.590l2.200-2.200c.270-.270.670-.360 1.020-.240 1.120.370 2.330.570 3.570.570a1 1 0 0 1 1 1V20a1 1 0 0 1-1 1A17 17 0 0 1 3 4a1 1 0 0 1 1-1h3.500a1 1 0 0 1 1 1c0 1.250.200 2.450.570 3.570.110.350.030.740-.250 1.020z"/>');
const TICK = glyph('<path d="M5 12.5l4.5 4.5L19 7" fill="none" stroke="#000" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>');

// Home Assistant's theme colours throughout, so the card follows the dashboard's theme; the mark is
// the one every Panel Assistant page uses. Heights and side padding are those of Home Assistant's own tile
// card (56px, 10px) and its buttons (42px). With icons only the button sits beside the title and adds no height;
// its words stay for a screen reader.
const MARKUP = `<style>
  :host{--line:var(--divider-color,rgba(127,127,127,.4));--fill:var(--primary-color);--live:var(--error-color)}
  @supports (color:color-mix(in srgb,red 10%,blue)){:host{--fill:color-mix(in srgb,var(--primary-color) 80%,#000);--live:color-mix(in srgb,var(--error-color) 88%,#000)}}
  #layout{display:grid;grid-template:"head" "areas" "buttons" "status"/minmax(0,1fr);padding:8px 10px 10px;color:var(--primary-text-color)}
  .head{grid-area:head;display:flex;align-items:center;gap:10px;min-width:0;min-height:32px}
  .mark{flex:none;width:26px}
  .mark svg{display:block;width:100%;height:auto}
  #title{font-size:var(--ha-font-size-m,14px);font-weight:var(--ha-font-weight-medium,500);line-height:1.3;overflow-wrap:anywhere}
  button{font:inherit;cursor:pointer}
  button:disabled{opacity:.5;cursor:default}
  button:focus-visible{outline:2px solid var(--primary-text-color);outline-offset:2px}
  #areas{grid-area:areas;display:grid;grid-template-columns:repeat(auto-fill,minmax(min(140px,100%),1fr));gap:8px;min-width:0;margin-top:6px}
  #areas:empty{display:none}
  #areas button{display:flex;align-items:center;gap:10px;min-width:0;min-height:42px;padding:3px 10px;border-radius:12px;background:none;border:1px solid var(--line);color:var(--secondary-text-color);font-size:14px;line-height:1.2;text-align:start}
  #areas button[aria-pressed=true]{border-color:var(--primary-color);color:var(--primary-text-color)}
  @supports (color:color-mix(in srgb,red 10%,blue)){#areas button[aria-pressed=true]{background:color-mix(in srgb,var(--primary-color) 14%,transparent)}}
  #areas button[aria-pressed=true]:disabled{opacity:1}
  #areas button[aria-pressed=false]:disabled{border-style:dashed;opacity:.7}
  .tick{flex:none;display:grid;place-items:center;box-sizing:border-box;width:20px;height:20px;border:2px solid var(--line);border-radius:50%}
  [aria-pressed=true] .tick{background:var(--fill);border-color:var(--fill)}
  [aria-pressed=true] .tick::before{content:"";width:13px;height:13px;background:var(--text-primary-color,#fff);-webkit-mask:${TICK} center/contain no-repeat;mask:${TICK} center/contain no-repeat}
  .words{min-width:0;overflow-wrap:anywhere}
  .words span,.words small{display:block}
  .words small{font-size:12px;color:var(--secondary-text-color)}
  .words .result{font-weight:600;color:var(--primary-text-color)}
  .words .dot::before{content:"";display:inline-block;width:7px;height:7px;margin-inline-end:5px;border-radius:50%;background:var(--warning-color)}
  .words .dot.lost::before{background:var(--error-color)}
  #buttons{grid-area:buttons;display:flex;gap:8px;margin-top:8px}
  #buttons button{display:flex;align-items:center;justify-content:center;gap:8px;min-width:0;min-height:42px;padding:0 16px;border:0;border-radius:999px;background:var(--fill);color:var(--text-primary-color,#fff);font-size:14px;font-weight:500}
  #buttons button::before{content:"";flex:none;width:22px;height:22px;background:currentColor;-webkit-mask:var(--glyph) center/contain no-repeat;mask:var(--glyph) center/contain no-repeat}
  #buttons button[hidden]{display:none}
  #talk{--glyph:${BULLHORN};flex:1;transition:background-color .15s;touch-action:none;user-select:none;-webkit-user-select:none;-webkit-touch-callout:none;-webkit-tap-highlight-color:transparent}
  #buttons #call{--glyph:${PHONE};border:1px solid var(--primary-color);background:none;color:var(--primary-text-color)}
  #buttons #call[class]{flex:1;border:0;background:var(--live);color:var(--text-primary-color,#fff)}
  #call[class]::before{transform:rotate(135deg)}
  #talk.starting,#talk.finishing{opacity:.7}
  #talk.live{background:var(--live);animation:ring 1.3s ease-out infinite}
  @keyframes ring{from{box-shadow:0 0 0 0 var(--live)}to{box-shadow:0 0 0 10px transparent}}
  .icons #layout{grid-template:"head buttons" "areas areas" "status status"/minmax(0,1fr) auto}
  .icons #buttons{align-self:center;margin:0 0 0 10px}
  .icons #buttons button{flex:none;width:42px;padding:0;gap:0;font-size:0}
  #picture{grid-area:areas;overflow:hidden;margin-top:6px;border-radius:12px}
  #picture:empty,#areas[hidden]{display:none}
  .icons .head{min-height:42px}
  .compact #layout{grid-template:"head areas buttons" "status status status"/auto minmax(0,1fr) auto;padding:6px 10px}
  .compact .head{min-height:42px}
  .compact #title,.compact .tick{display:none}
  .compact #areas{display:block;align-self:center;margin:0 0 0 10px}
  .compact #areas button{min-height:0;padding:0;border:0;background:none;cursor:default}
  .compact #buttons{align-self:center;margin:0 0 0 10px}
  @media (prefers-reduced-motion:reduce){#talk.live{animation:none}}
  #status{grid-area:status;margin:8px 0 0;text-align:center;color:var(--secondary-text-color)}
  #status:empty{display:none}
  .spoken{position:absolute;width:1px;height:1px;margin:0!important;padding:0;overflow:hidden;clip-path:inset(50%)}
</style>
<ha-card id="card">
  <div id="layout">
    <div class="head"><span class="mark" aria-hidden="true">${ICON_SVG}</span><span id="title"></span></div>
    <div id="areas" role="group"></div>
    <div id="picture"></div>
    <div id="buttons"><button id="talk" type="button"></button><button id="call" type="button"></button></div>
    <p id="status" aria-live="polite"></p><ul id="results" class="spoken" aria-live="polite"></ul>
  </div>
</ha-card>`;

const inPanelApp = () => PANEL_APP_GLOBALS.some(name => name in window);
// Asks the panel app, which answers every listener on the same object.
const askPanel = (type, payload) => window.haPaneldV2?.postMessage(JSON.stringify({ type, payload }));
const hasMicrophone = () => window.isSecureContext && Boolean(navigator.mediaDevices?.getUserMedia);
// The one broadcast or call on this page that has or is asking for the panel's microphone. Every card on the page hears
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
  #hass; #title; #shown = []; #compact = false; #icons = false; #language; #messages = frontendMessages('broadcast', 'en');
  #rooms = null; #roomsFailed = false; #roomList = null;
  // The panel this page is on, once its app says it can speak for the card. Its microphone never reaches
  // this page: the app sends the sound itself.
  #ownRoom = null; #asking = null;
  #unselected = new Set();
  // The one broadcast that is starting, live or finishing; those phases are also their texts' keys.
  #live = null;
  // The one call that rings or is held; the phases of a call are its texts' keys too.
  #call = null; #ownCalls = false;
  // [message key, values] for the status line.
  #message = null;
  // How the last broadcast ended in each area it went to: by tile key, then by room id, for every panel
  // the area had at the press, the offline ones included.
  #results = new Map();
  #listening = false;
  #$ = id => this.shadowRoot.querySelector(`#${id}`);

  static getStubConfig() { return {}; }
  // Home Assistant's own form and area list; the title's label is Home Assistant's own too.
  static getConfigForm() {
    const messages = frontendMessages('broadcast', document.documentElement?.lang);
    return {
      schema: [
        { name: 'title', selector: { text: {} } },
        { name: 'areas', selector: { area: { multiple: true, device: { integration: 'panel_assistant' } } } },
        { name: 'compact', selector: { boolean: {} } },
        { name: 'icons_only', selector: { boolean: {} } },
      ],
      computeLabel: ({ name }) => ({ areas: messages.shownAreas, compact: messages.compact, icons_only: messages.iconsOnly })[name],
      computeHelper: ({ name }) => ({ areas: messages.shownAreasHelp, compact: messages.compactHelp, icons_only: messages.iconsOnlyHelp })[name],
    };
  }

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
    this.#$('call').addEventListener('click', () => { if (this.#call) this.#hangUp(); else this.#dial(); });
  }

  setConfig(config) {
    this.#title = typeof config?.title === 'string' ? config.title : undefined;
    this.#shown = Array.isArray(config?.areas) ? config.areas : [];
    this.#compact = config?.compact === true;
    this.#icons = config?.icons_only === true;
    this.#render();
  }

  getCardSize() { return this.#single() ? 2 : 5; }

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
    // Hang up goes with the card, so the call does too.
    this.#hangUp();
    if (this.#listening) this.#listeners('removeEventListener');
    this.#listening = false;
    this.#roomList?.subscription.then(unsubscribe => unsubscribe()).catch(() => {});
    this.#roomList = null;
    clearTimeout(this.#asking);
  }

  #listen() {
    if (this.#listening || !this.#hass || !this.isConnected) return;
    this.#listening = true;
    this.#listeners('addEventListener');
    this.#watchRooms();
    askPanel('broadcastQuery');
  }

  #listeners(method) {
    window.haPaneldV2?.[method]('message', this.#panelSays);
    this.#hass.connection[method]('ready', this.#watchRooms);
    this.#hass.connection[method]('disconnected', this.#disconnected);
    document[method]('visibilitychange', this.#visibility);
    // A button let go over another window is never seen here.
    for (const name of ['pagehide', 'blur']) window[method](name, this.#release);
  }

  #visibility = () => {
    if (document.visibilityState === 'hidden') { this.#release(); return; }
    askPanel('broadcastQuery');
  };
  #disconnected = () => {
    this.#roomList = null;
    if (this.#live) this.#close(['connectionLost']);
    this.#hangUp(['connectionLost']);
  };

  #watchRooms = () => {
    const { connection } = this.#hass;
    if (this.#roomList || connection.connected === false) return;
    const list = this.#roomList = {};
    const type = 'panel_assistant/broadcast/rooms';
    const receive = rooms => {
      if (this.#roomList !== list) return;
      if (rooms?.kind === 'ended') {
        this.#roomList = null;
        this.#watchRooms();
        return;
      }
      const active = this.#live ?? this.#call;
      if (active) active.nextRooms = rooms;
      else this.#showRooms(rooms);
    };
    list.subscription = connection.subscribeMessage(receive, { type, subscribe: true }, { resubscribe: false });
    list.subscription.catch(error => {
      if (this.#roomList !== list) return;
      // Between installing the card and restarting Core the loaded integration only answers a single read.
      if (error?.code === 'invalid_format') return this.#hass.callWS({ type }).then(receive);
      throw error;
    }).catch(() => {
      if (this.#roomList !== list) return;
      receive(null);
      this.#roomList = null;
    });
  };

  #showRooms(rooms) {
    if (rooms !== undefined) {
      this.#rooms = rooms;
      this.#roomsFailed = rooms === null;
    }
    if (this.#message?.[0] === 'pickRoom' && (this.#roomsFailed || this.#choices()?.some(room => this.#selected(room)))) this.#message = null;
    this.#render();
  }

  // A panel never plays what is said at it, so its own room is no choice.
  // With areas chosen for this card, the panels elsewhere are none of its business.
  #choices() {
    return this.#rooms?.filter(room => room.id !== this.#ownRoom && (!this.#shown.length || this.#shown.includes(room.area?.id)));
  }

  // One key for all the panels of an area; a panel in none stands for itself. A room id is a bare word, so the
  // two kinds never meet.
  #key(room) { return room.area ? `area:${room.area.id}` : room.id; }

  // The tiles: the choices grouped by area, by name.
  #groups() {
    const groups = new Map();
    for (const room of this.#choices() ?? []) {
      const key = this.#key(room);
      if (!groups.has(key)) groups.set(key, { key, name: room.area?.name ?? room.name, rooms: [] });
      groups.get(key).rooms.push(room);
    }
    return [...groups.values()].sort((a, b) => a.name.localeCompare(b.name));
  }

  // The line under an area's name: how many panels it has, or how the last broadcast ended there. Panels
  // that end differently are never folded into one answer: those that missed it are named.
  #line({ key, rooms }) {
    const messages = this.#messages;
    // An area that gained or lost a panel since the press is no longer the one that was spoken to.
    const results = this.#results.get(key);
    const ended = results?.size === rooms.length && rooms.every(room => results.has(room.id));
    const known = rooms.map(room => ({ room, result: ended ? results.get(room.id) : room.available ? null : 'offline' })).filter(({ result }) => result);
    const missed = known.filter(({ result }) => !RESULT_QUIET.has(result));
    const say = result => messages[RESULT_TEXT[result]];
    const text = missed.length ? (missed.length === rooms.length && missed.every(({ result }) => result === missed[0].result) ? say(missed[0].result)
      : missed.map(({ room, result }) => formatFrontendMessage(messages.result, { room: room.name, result: say(result) })).join(', '))
      : ended ? say(['ringing', 'answered', 'played', 'heard'].find(quiet => known.some(({ result }) => result === quiet)))
        : formatFrontendPlural(messages, 'panels', 'panels', rooms.length, { count: rooms.length });
    return { ended, text, look: ended ? `result${missed.length ? ' dot' : ''}${missed.some(({ result }) => result !== 'muted') ? ' lost' : ''}` : null };
  }

  #canSpeak() { return inPanelApp() ? Boolean(this.#ownRoom) : hasMicrophone(); }

  // One line for the only area, or for none: there is nothing to choose, so an only area is always spoken to.
  #single() { return this.#compact && this.#groups().length < 2; }

  #selected(room) { return room.available && (this.#single() || !this.#unselected.has(this.#key(room))); }

  // `pointer` is the pointer holding Talk down, or null for a key.
  #press(pointer = null) {
    const finishing = this.#live?.phase === 'finishing';
    if ((this.#live && !finishing) || this.#call || !this.#hass || !this.#canSpeak()) return;
    // The last broadcast still plays, or another card on this page is speaking or calling: this press starts nothing, now or later.
    if (finishing || speaking) {
      this.#message = [speaking && this.#ownRoom ? 'panelBusy' : 'nothingSent'];
      this.#render();
      return;
    }
    const chosen = this.#chosen('nothingSent');
    if (chosen) {
      const { connection } = this.#hass;
      this.#live = { phase: 'starting', pointer, ...chosen, connection, source: this.#ownRoom, pending: [], framer: createFramer(), frames: 0, maxSeconds: 60 };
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
    }
    this.#render();
  }

  // The panels a press goes to, by room and by tile; without any, the card says why: `unsent` while the list is on its way.
  #chosen(unsent) {
    this.#results.clear();
    const choices = this.#choices();
    if (!choices?.length) {
      this.#message = choices || this.#roomsFailed ? null : [unsent];
      if (this.#roomsFailed) this.#watchRooms();
      return null;
    }
    const rooms = choices.filter(room => this.#selected(room));
    this.#message = !rooms.length ? ['pickRoom'] : this.#hass.connection.connected === false ? ['connectionLost'] : null;
    return this.#message ? null : { rooms, groups: this.#groups().filter(group => group.rooms.some(room => rooms.includes(room))) };
  }

  #canCall() { return inPanelApp() ? Boolean(this.#ownRoom) && this.#ownCalls : hasMicrophone(); }

  // Rings the chosen panels once this end's microphone is sure: a browser opens its own here, inside the press, and
  // the panel app keeps the press for the one time it opens its microphone, when somebody answers.
  async #dial() {
    if (this.#live || speaking || !this.#hass || !this.#canCall()) return;
    const chosen = this.#chosen('callFailed');
    if (chosen) {
      const call = speaking = this.#call = { phase: 'calling', ...chosen, connection: this.#hass.connection, source: this.#ownRoom };
      if (call.source) askPanel('callStart');
      else {
        call.player = new Audio();
        // The browser may ask for its microphone first.
        this.#render();
        try {
          call.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
        } catch {
          if (this.#call === call) this.#hangUp(['microphoneFailed']);
          return;
        }
        // Called off while the browser was still asking.
        if (this.#call !== call) { for (const track of call.stream.getTracks()) track.stop(); return; }
        this.#ring(call);
      }
    }
    this.#render();
  }

  // Never repeated after a reconnect: that would ring every room again.
  #ring(call) {
    call.subscription = call.connection.subscribeMessage(event => this.#callEvent(call, event),
      { type: 'panel_assistant/call/start', rooms: call.rooms.map(room => room.id), ...(call.source && { source: call.source }) }, { resubscribe: false });
    call.subscription.catch(error => { if (this.#call === call) this.#hangUp([error?.code === 'busy' ? 'callBusy' : 'callFailed']); });
  }

  #callEvent(call, event) {
    if (this.#call !== call) return;
    if (event.kind === 'answered') {
      Object.assign(call, { phase: 'connecting', name: event.name });
      this.#results.clear();
      if (event.camera) this.#showPicture(call, event.camera);
      if (call.source) askPanel('callTalk', { camera: event.intercom });
      else {
        call.close = openLink(call.connection, event.intercom, call.stream, call.player, {
          connected: () => { call.phase = 'talking'; this.#render(); },
          ended: () => this.#hangUp([call.phase === 'talking' ? 'callLost' : 'callFailed']),
        });
      }
    } else {
      // Once one has answered, what the others did is no news.
      const taken = Object.values(event.rooms).includes('answered');
      for (const { key, rooms } of call.groups) {
        const known = rooms.map(room => [room.id, event.rooms[room.id] ?? 'offline']);
        if (!taken) this.#results.set(key, new Map(known));
        else if (known.some(([, result]) => result === 'answered')) this.#results.set(key, new Map(known.map(([id]) => [id, 'answered'])));
      }
      if (event.kind === 'end') this.#hangUp();
    }
    this.#render();
  }

  // Home Assistant's own picture card, which is silent. The camera may be missing from what this dashboard is sent,
  // so its state is asked for.
  async #showPicture(call, camera) {
    try {
      const hass = this.#hass;
      const [helpers, state] = await Promise.all([window.loadCardHelpers(), hass.callApi('GET', `states/${camera}`)]);
      const picture = await helpers.createCardElement({ type: 'picture-entity', entity: camera, camera_view: 'live', show_name: false, show_state: false, tap_action: { action: 'none' }, hold_action: { action: 'none' } });
      picture.hass = Object.create(hass, { states: { value: { ...hass.states, [camera]: state } } });
      if (this.#call === call) this.#$('picture').replaceChildren(picture);
    } catch { /* The call goes on without a picture. */ }
  }

  // The one way a call stops being this card's: the link, both microphones and the subscription closed.
  #hangUp(message = null) {
    const call = this.#call;
    if (!call) return;
    this.#call = null;
    speaking = null;
    this.#message = message;
    if (call.source) askPanel('callStop');
    call.close?.();
    for (const track of call.stream?.getTracks() ?? []) track.stop();
    call.subscription?.then(unsubscribe => unsubscribe()).catch(() => {});
    this.#$('picture').replaceChildren();
    if (!this.isConnected) return;
    this.#showRooms(call.nextRooms);
  }

  // One press opens the panel's microphone once, so nothing here ever asks for it again.
  #panelSays = ({ data }) => {
    const said = JSON.parse(data);
    const live = this.#live;
    if (said.type === 'broadcastState') {
      this.#ownRoom = said.room;
      this.#ownCalls = said.calls === true;
      clearTimeout(this.#asking);
      if (!said.room && this.#listening) this.#asking = setTimeout(() => askPanel('broadcastQuery'), PANEL_RETRY_MS);
      this.#render();
    }
    else if (said.type.startsWith('call')) this.#panelCall(said);
    else if (!live?.asked) return;
    else if (said.type === 'broadcastTalk' && live.phase === 'starting') {
      if (said.ok) { live.phase = 'live'; this.#render(); return; }
      speaking = null;
      this.#close([REFUSAL_TEXT[said.reason] ?? 'startFailed']);
    // The panel closed it: with nearly every let-go, because the app sees the finger lift first.
    } else if (said.type === 'broadcastEnded' && live.phase === 'live') { speaking = null; this.#release(); }
  };

  // What the panel app says of the call this card asked it to carry.
  #panelCall(said) {
    const call = this.#call;
    if (!call?.source) return;
    if (said.type === 'callStart' && said.ok) { if (!call.subscription) this.#ring(call); }
    else if (said.type === 'callConnected') { call.phase = 'talking'; this.#render(); }
    else this.#hangUp(said.reason === 'hung_up' ? null : [REFUSAL_TEXT[said.reason] ?? (call.phase === 'talking' ? 'callLost' : 'callFailed')]);
  }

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

  // The rooms chime once Panel Assistant hears someone. For a browser this waits until its microphone is open,
  // because the wait for a first sound begins here; a panel's app opens its own once this is taken. Never repeated
  // after a reconnect: that would start a second broadcast nobody is speaking into.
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
    } else if (event.kind === 'end' && Object.values(event.rooms).includes('unheard')) {
      // Nothing played anywhere. This page's own microphone gave only silence for longer than a slip of the
      // finger: that is the microphone, not the press.
      this.#close([live.frames * FRAME_SAMPLES < RATE ? 'nothingSent' : 'microphoneFailed']);
    } else if (event.kind === 'end') {
      const result = room => (!live.rooms.includes(room) ? 'offline' : event.heard?.includes(room.id) ? 'heard' : RESULT_TEXT[event.rooms[room.id]] ? event.rooms[room.id] : 'failed');
      for (const { key, rooms } of live.groups) this.#results.set(key, new Map(rooms.map(room => [room.id, result(room)])));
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
    this.#showRooms(live.nextRooms);
  }

  #statusText() {
    const messages = this.#messages;
    if (!this.#live && !this.#call) {
      if (!this.#canSpeak()) return inPanelApp() ? messages.panelApp : messages.needsHttps;
      if (!this.#message && !this.#rooms && this.#roomsFailed) return messages.roomsFailed;
      // A press that found nobody is answered from the panels there are now, not those at the press.
      const choices = this.#choices(), foundNobody = this.#message?.[0] === 'pickRoom';
      if ((!this.#message || foundNobody) && choices?.length === 0) return this.#shown.length && this.#rooms.length ? messages.noneShown : messages.noRooms;
      if (foundNobody && !choices.some(room => room.available)) {
        return formatFrontendMessage(messages.result, { room: this.#groups().map(group => group.name).join(', '), result: messages.resultOffline });
      }
    }
    return this.#message ? formatFrontendMessage(messages[this.#message[0]], this.#message[1] ?? {}) : '';
  }

  #render() {
    const messages = this.#messages;
    setAttr(this.#$('areas'), 'aria-label', messages.rooms);
    const groups = this.#groups();
    const single = this.#single();
    const call = this.#call, inCall = Boolean(call) && call.phase !== 'calling';
    setAttr(this.#$('card'), 'class', [single && !inCall && 'compact', this.#icons && 'icons'].filter(Boolean).join(' ') || null);
    const tiles = keyedRows(this.#$('areas'), groups, group => group.key, group => group.name, (group, current) => {
      const tile = node('button');
      tile.setAttribute('type', 'button');
      tile.words = node('span', undefined, 'words');
      tile.line = node('small');
      tile.words.append(node('span', group.name), tile.line);
      tile.append(node('span', undefined, 'tick'), tile.words);
      tile.addEventListener('click', () => {
        const { key, rooms } = current();
        if (this.#live || this.#call || this.#single() || !rooms.some(room => room.available)) return;
        if (!this.#unselected.delete(key)) this.#unselected.add(key);
        this.#message = null;
        this.#results.clear();
        this.#render();
      });
      return tile;
    });
    // While a broadcast runs the tiles show where it is going, which was fixed at the press.
    const going = (this.#live ?? call)?.rooms;
    for (const tile of tiles) {
      const { rooms } = tile.item;
      const { text, look } = this.#line(tile.item);
      setText(tile.line, text);
      setAttr(tile.line, 'class', look);
      setAttr(tile, 'aria-pressed', String(rooms.some(room => (going ? going.some(({ id }) => id === room.id) : this.#selected(room)))));
      setDisabled(tile, single || Boolean(going) || !rooms.some(room => room.available));
    }
    const talk = this.#$('talk');
    const phase = (this.#live ?? call)?.phase;
    // A button with no words on it leaves saying when to speak to the title.
    setText(this.#$('title'), (call?.phase === 'talking' ? call.name : (this.#icons || inCall) && messages[phase]) || (this.#title ?? messages.heading));
    setText(talk, messages[this.#live?.phase ?? 'idle']);
    setAttr(talk, 'title', this.#icons ? messages.idle : null);
    setAttr(talk, 'class', this.#live?.phase);
    talk.hidden = Boolean(call);
    this.#$('areas').hidden = inCall;
    const dial = this.#$('call'), dialText = messages[!call ? 'call' : inCall ? 'hangUp' : 'cancelCall'];
    setText(dial, dialText);
    setAttr(dial, 'title', this.#icons ? dialText : null);
    setAttr(dial, 'class', call ? 'live' : null);
    setDisabled(dial, !call && (!this.#canCall() || Boolean(this.#live)));
    // An older panel app cannot call.
    dial.hidden = inPanelApp() && !this.#ownCalls;
    setDisabled(talk, !this.#canSpeak());
    // The button already shows the phase, so then the line only speaks it.
    const status = this.#statusText();
    setText(this.#$('status'), status || messages[phase]);
    setAttr(this.#$('status'), 'class', !status && phase ? 'spoken' : null);
    // Spoken only: the tiles show it.
    const ended = groups.map(group => ({ name: group.name, key: group.key, ...this.#line(group) })).filter(group => group.ended);
    keyedRows(this.#$('results'), ended, group => group.key, group => `${group.name}: ${group.text}`, group =>
      node('li', formatFrontendMessage(messages.result, { room: group.name, result: group.text })));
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
  window.customCards.push({ type: TAG, name: heading, description, preview: true });
}
