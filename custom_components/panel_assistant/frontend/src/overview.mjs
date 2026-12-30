import { frontendMessages, formatFrontendMessage, formatFrontendPlural } from './frontend-localization.mjs';
import { place, setAttr, setDisabled, setHidden, setText } from './dom-update.mjs';
import { BRAND_ICON } from './wizard-look.mjs';
// All panels' Overview tab: one card per panel with its main facts, a few controls and its live readings.
// Facts link to the panel's own Dashboard; a control acts on that panel at once. Home Assistant pushes the
// cards (panel_assistant/overview) whenever they change, and only while this tab is shown.
// Panel text is only ever assigned as text, never markup.

export const OVERVIEW_TYPE = 'panel_assistant/overview';
export const COMMAND_TYPE = 'panel_assistant/overview/command';
export const SCREEN_TYPE = 'panel_assistant/overview/screen';
// The card's buttons, in order, on one row; each shows only when the panel describes its channel. `view` is
// the screen view, which needs the panel's session rather than a channel. Dashboard shows the panel's
// dashboard, or reloads it when it is already in front: the panel knows which, Home Assistant does not.
const BUTTONS = ['dashboard', 'identify', 'view', 'reboot'];
const BUTTON_TEXT = { dashboard: ['dashboard', 'sending', 'sentShort'], identify: ['identify', 'identifying', 'identifying'] };
// What the button sends for each kind, where it differs from the kind.
const SENDS = { dashboard: 'dashboard_or_reload' };
// The dialog's buttons: [element id, the control the panel must describe, what is sent, label key].
const DIALOG_BUTTONS = [['ov-back', 'back', 'back', 'back'], ['ov-home', 'dashboard', 'dashboard_or_reload', 'dashboard'],
  ['ov-launcher', 'launcher', 'launcher', 'launcher'], ['ov-settings', 'android_settings', 'android_settings', 'androidSettings']];
// Flex gap between buttons, and a card's padding and border, as in OVERVIEW_CSS.
const BUTTON_GAP = 6, CARD_EDGE = 34;
const READINGS = [['diag_cpu', 'cpu'], ['diag_memory', 'memory'], ['diag_soc_temp', 'soc'], ['diag_wifi_rssi', 'wifi']];
// How long a done or failed button keeps its word before it reads as a button again.
const SETTLE_MS = 2200;
// Allow the transport's 30 s command deadline to deliver its own error first.
const COMMAND_MS = 31000;
// The Reboot confirmation reverts by itself after this long.
const CONFIRM_MS = 6000;
// The Identify overlay runs this long on the panel (the app's own duration).
const IDENTIFY_MS = 10000;
// A slider position the panel has not reported yet is kept on screen this long.
const HOLD_MS = 4000;
function pending(control, busy) {
  setDisabled(control, busy);
  setAttr(control, 'aria-busy', busy ? 'true' : null);
}

const ATTENTION = new Set(['another_home_assistant', 'cannot_reach_home_assistant', 'certificate_untrusted', 'not_signed_in']);

export const panelPath = entryId => `/panel-assistant/${entryId}`;

export const OVERVIEW_CSS = `
  .all .ov-summary{display:flex;flex-wrap:wrap;align-items:center;gap:8px 10px;margin:0 0 16px;font-size:.88rem;color:var(--text-soft)}
  .all .ov-summary b{color:var(--text)}
  /* Not a .cards wall: cards keep the panels' order across rows, so nothing jumps when one changes. */
  /* --ov-min is the widest button row in the current language, measured, so a card's row never wraps. */
  .all .ov-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,max(282px,var(--ov-min,282px))),1fr));gap:18px;align-items:start}
  .all .ov-card{margin:0;padding:0 16px 14px;display:flex;flex-direction:column;min-width:0}
  .all .ov-card h2{display:flex;align-items:center;gap:8px;margin-bottom:0}
  .all .ov-card h2 a{color:inherit;text-decoration:none;flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .all .ov-card h2 a:hover{text-decoration:underline}
  .all .ov-card h2 .pr-chip{text-transform:none;letter-spacing:0;font-weight:600}
  .all .ov-where{font-size:.82rem;color:var(--dim);margin:0 0 4px;overflow-wrap:anywhere}
  /* The product picture beside the four lines under the title: one fixed square on every card, so cards
     line up; the picture keeps its own shape inside it on a transparent background. */
  .all .ov-card{container-type:inline-size}
  .all .ov-top{display:grid;grid-template-columns:112px minmax(0,1fr);column-gap:14px;align-items:center;margin-top:10px}
  .all .ov-hero{width:112px;height:112px;display:flex;align-items:center;justify-content:center}
  .all .ov-hero img{display:block;max-width:100%;max-height:100%;object-fit:contain}
  .all .ov-hero.icon img{width:52%;height:52%;opacity:.85}
  @container (max-width:419px){.all .ov-top{grid-template-columns:minmax(0,1fr)}.all .ov-hero{display:none}}
  .all .ov-band{display:flex;gap:8px;align-items:baseline;justify-content:space-between;margin:8px -16px 2px;padding:8px 16px;background:var(--setup-bg);color:var(--setup-fg);font-size:.82rem;line-height:1.35}
  .all .ov-band a{color:var(--setup-link);font-weight:600;white-space:nowrap}
  .all .ov-info{display:flex;flex-direction:column;margin:4px 0 0}
  .all .ov-info a{display:grid;grid-template-columns:76px minmax(0,1fr) 12px;gap:8px;align-items:baseline;padding:5px 6px;margin:0 -6px;border-radius:6px;color:var(--text);text-decoration:none;font-size:.85rem}
  .all .ov-info a:hover,.all .ov-diag a:hover{background:var(--hover)}
  .all .ov-k{color:var(--dim);font-size:.78rem}
  .all .ov-v{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .all .ov-info .ov-v{white-space:normal}
  .all .ov-info .ov-v>span{white-space:nowrap}
  .all .ov-info .ov-v small{color:var(--fg-warn);font-weight:600;font-size:.72rem;margin-left:6px;white-space:nowrap}
  .all .ov-go{color:var(--dim);font-size:.75rem;opacity:.6}
  .all .ov-renderer:not([hidden]){display:flex;flex-wrap:wrap;gap:6px;align-items:center;justify-content:space-between;margin-top:8px}
  .all .ov-renderer select{max-width:100%}
  .all .ov-renderer small{width:100%;overflow-wrap:anywhere}
  .all .ov-diag{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:6px;margin:10px 0 2px;padding:8px 0 0;border-top:1px solid var(--config-divider)}
  .all .ov-diag a{display:flex;flex-direction:column;gap:1px;padding:4px 6px;margin:0 -2px;border-radius:6px;text-decoration:none;color:var(--text);min-width:0}
  .all .ov-diag .ov-k{font-size:.68rem;text-transform:uppercase;letter-spacing:.04em}
  .all .ov-diag .ov-v{font-size:.94rem;font-weight:600;font-variant-numeric:tabular-nums}
  .all .ov-diag .ov-v.none{color:var(--dim);font-weight:400}
  .all .ov-diag .ov-v small{font-size:.68rem;font-weight:400;color:var(--text-soft);margin-left:2px}
  .all .ov-ctl{margin-top:10px;padding-top:10px;border-top:1px solid var(--config-divider);display:flex;flex-direction:column;gap:10px}
  .all .ov-screen{display:flex;align-items:center;gap:10px;font-size:.85rem}
  .all .ov-screen>span:first-child{color:var(--text-soft);min-width:48px}
  .all .ov-switch{position:relative;display:inline-flex}
  .all .ov-screen input[type=range]{flex:1;min-width:0;accent-color:var(--primary)}
  .all .ov-pct{width:38px;text-align:right;font-variant-numeric:tabular-nums;color:var(--text-soft)}
  .all .ov-btns{display:flex;flex-wrap:wrap;gap:6px}
  .all .ov-btns .pbtn{white-space:nowrap}
  .all .ov-measure{position:absolute;left:-9999px;top:0;visibility:hidden;pointer-events:none;flex-wrap:nowrap;width:max-content}
  /* A button keeps its word and its width while it works, so a press never moves the card. */
  .all :is(.ov-btns,.ov-dialog) .pbtn[aria-busy=true],.all .ov-btns .pbtn{position:relative}
  .all :is(.ov-btns,.ov-dialog) .pbtn[aria-busy=true]::before,.all .ov-switch input[aria-busy=true]+.toggle::after{
    content:"";position:absolute;box-sizing:border-box;width:18px;height:18px;border-radius:50%;
    border:3px solid var(--accent);border-top-color:transparent;background:var(--knob);animation:ov-spin .8s linear infinite}
  .all :is(.ov-btns,.ov-dialog) .pbtn[aria-busy=true]::before{top:-6px;right:-5px}
  .all .ov-switch input[aria-busy=true]+.toggle{opacity:1}
  @keyframes ov-spin{to{transform:rotate(360deg)}}
  @media (prefers-reduced-motion:reduce){.all :is(.ov-btns,.ov-dialog) .pbtn[aria-busy=true]::before,.all .ov-switch input[aria-busy=true]+.toggle::after{animation:none}}
  .all .ov-btns .pbtn.busy{color:var(--accent);border-color:currentColor;animation:ov-pulse .9s ease-in-out infinite alternate}
  .all .ov-btns .pbtn.done{color:var(--fg-ok);border-color:currentColor}
  .all .ov-btns .pbtn.done::after{content:"✓";position:absolute;top:-7px;right:-7px;width:16px;height:16px;border-radius:50%;background:var(--fg-ok);color:var(--card);font-size:11px;line-height:16px;text-align:center}
  .all .ov-btns .pbtn.fail{color:var(--fg-bad);border-color:currentColor}
  @keyframes ov-pulse{from{opacity:1}to{opacity:.85}}
  @media (prefers-reduced-motion:reduce){.all .ov-btns .pbtn.busy{animation:none}}
  .all .ov-live{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap}
  .all .ov-btns .ov-reboot{margin-left:auto}
  .all .pbtn.danger.confirm{background:var(--crit-bg)}
  .all .ov-why,.all .ov-error{font-size:.78rem;color:var(--dim);margin:0}
  .all .ov-error{color:var(--fg-bad)}
  .all .ov-dialog{box-sizing:border-box;width:fit-content;min-width:min(360px,calc(100% - 24px));max-width:calc(100% - 24px);max-height:calc(100% - 24px);overflow:auto;border:1px solid var(--card-border);border-radius:12px;padding:14px 16px 16px;background:var(--card);color:var(--text)}
  .all .ov-dialog::backdrop{background:rgba(0,0,0,.6)}
  .all .ov-dialog-head,.all .ov-dialog-foot{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
  .all .ov-dialog-head b{font-size:1rem}
  .all .ov-dialog-head .ov-grow,.all .ov-dialog-foot .ov-grow{flex:1}
  /* The picture's own box is the drawn screenshot (no letterbox), so a click maps straight to a panel pixel. */
  .all .ov-shot{display:flex;justify-content:center;align-items:center;width:100%;margin:10px 0 6px;padding:0;border:1px solid var(--border-strong);border-radius:8px;background:#000;min-height:120px}
  /* The screenshot grows to the window's room in both directions, keeping the panel's shape: a large panel is
     no longer squeezed into a small fixed dialog. --ar is the screenshot's width over its height. */
  .all .ov-shot img{display:block;width:min(calc(100vw - 60px),calc((100vh - 200px) * var(--ar,1.6)));width:min(calc(100vw - 60px),calc((100dvh - 200px) * var(--ar,1.6)));aspect-ratio:var(--ar,1.6);height:auto;cursor:crosshair}
  .all .ov-shot.view-only img{cursor:default}
  .all .ov-shot-picture{display:block;position:relative}
  .all .ov-cross{display:none;position:absolute;left:50%;top:50%;width:28px;height:28px;margin:-14px 0 0 -14px;pointer-events:none;background:linear-gradient(#fff,#fff) center/2px 100% no-repeat,linear-gradient(#fff,#fff) center/100% 2px no-repeat;filter:drop-shadow(0 0 1px #000) drop-shadow(0 0 1px #000)}
  .all .ov-shot:focus-visible .ov-cross{display:block}
  .all .ov-shot[aria-busy=true]{opacity:.7}
  .all .ov-shot-status{margin:0 0 10px;font-size:.82rem;color:var(--text-soft);min-height:1.2em}
  @media (max-width:600px){.all .ov-grid{grid-template-columns:minmax(0,1fr);gap:14px}}
`;

export const OVERVIEW_MARKUP = `<div id="all-overview" hidden>
    <div id="ov-summary" class="ov-summary" role="status"></div>
    <div id="ov-grid" class="ov-grid"></div>
    <div id="ov-measure" class="ov-btns ov-measure" aria-hidden="true"></div>
    <p id="ov-empty" class="muted" hidden></p>
    <dialog id="ov-dialog" class="ov-dialog" aria-labelledby="ov-dialog-title">
      <div class="ov-dialog-head"><b id="ov-dialog-title"></b><span id="ov-dialog-where" class="muted"></span><span class="ov-grow"></span><button id="ov-refresh" class="pbtn" type="button"></button><button id="ov-close" class="pbtn" type="button"></button></div>
      <button id="ov-shot" class="ov-shot" type="button" aria-describedby="ov-shot-status"><span class="ov-shot-picture"><img id="ov-shot-img" alt=""><span id="ov-cross" class="ov-cross"></span></span></button>
      <p id="ov-shot-status" class="ov-shot-status" role="status" aria-live="polite"></p>
      <div class="ov-dialog-foot"><button id="ov-back" class="pbtn" type="button"></button><button id="ov-home" class="pbtn" type="button"></button><button id="ov-launcher" class="pbtn" type="button"></button><button id="ov-settings" class="pbtn" type="button"></button><span class="ov-grow"></span><span id="ov-screen-label" class="muted"></span><label class="ov-switch"><input id="ov-screen" type="checkbox"><span class="toggle"></span></label></div>
    </dialog>
  </div>`;

function el(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.setAttribute('class', className);
  if (text !== undefined) element.textContent = text;
  return element;
}

function plainClick(event) {
  return !(event?.defaultPrevented || event?.button > 0 || event?.metaKey || event?.ctrlKey || event?.shiftKey || event?.altKey);
}

// "3 d 19 h", "2 h 14 min", "40 min" or "<1 min" since `since`.
export function duration(since, now = Date.now()) {
  const time = Date.parse(since);
  if (!Number.isFinite(time)) return '';
  const minutes = Math.max(0, Math.floor((now - time) / 60000));
  const days = Math.floor(minutes / 1440), hours = Math.floor((minutes % 1440) / 60), mins = minutes % 60;
  if (days) return `${days} d ${hours} h`;
  if (hours) return `${hours} h ${mins} min`;
  return minutes ? `${mins} min` : '<1 min';
}

export function reading(value) {
  if (!value || value.value === null || value.value === undefined || value.value === '') return null;
  const number = Number(value.value);
  const shown = Number.isFinite(number) ? String(Math.round(number)) : String(value.value);
  if (!value.unit) return shown;
  return value.unit === '%' ? `${shown}%` : `${shown} ${value.unit}`;
}

// One word for a card's header: its kind (chip colour) and message key.
export function statusOf(card) {
  if (card.state === 'restarting' || String(card.status ?? '').startsWith('restarting_')) return ['run', 'statusRestarting'];
  if (card.state === 'not_loaded') return ['bad dot', 'statusNotLoaded'];
  if (card.state === 'offline') return ['bad dot', 'statusOffline'];
  if (card.issues?.length || ATTENTION.has(card.status)) return ['wait dot', 'statusAttention'];
  return ['ok', card.status === 'connected' ? 'statusConnected' : 'statusOnline'];
}

function validCard(card) {
  return card && typeof card.entry_id === 'string' && /^[A-Za-z0-9_-]{1,64}$/.test(card.entry_id) && typeof card.title === 'string';
}

export class PanelOverview {
  #root; #host; #active = false; #subscription = null; #failed = false; #cards = null; #views = new Map();
  #dialog = null; #shotBusy = false; #cross = [.5, .5]; #issuesLoaded = false; #measured = '';
  #$ = id => this.#root.querySelector(`#${id}`);

  // host: hass(), openPanel(entryId).
  constructor(root, host) {
    this.#root = root;
    this.#host = host;
    const dialog = this.#$('ov-dialog');
    this.#$('ov-close').addEventListener('click', () => this.#closeDialog());
    dialog.addEventListener('close', () => { this.#dialog = null; this.#busy(false); });
    dialog.addEventListener('cancel', () => { this.#dialog = null; this.#busy(false); });
    this.#$('ov-refresh').addEventListener('click', () => this.#shot());
    this.#$('ov-shot').addEventListener('click', event => this.#tap(event));
    this.#$('ov-shot').addEventListener('keydown', event => this.#aim(event));
    // Only the plain hint makes way for the keys: a failed refresh or tap stays said.
    this.#$('ov-shot').addEventListener('focus', () => {
      if (this.#dialog && this.#$('ov-shot-status').textContent === this.#messages.tapHint) this.#status(this.#hint());
    });
    const shot = this.#$('ov-shot-img');
    shot.addEventListener('load', () => { if (shot.naturalWidth && shot.naturalHeight) shot.style?.setProperty?.('--ar', String(shot.naturalWidth / shot.naturalHeight)); });
    for (const [id, kind, channel] of DIALOG_BUTTONS) this.#$(id).addEventListener('click', () => this.#dialogCommand(kind, channel));
    this.#$('ov-screen').addEventListener('change', event => {
      const entry = this.#dialog?.entryId;
      if (entry) this.#views.get(entry)?.screen(Boolean(event?.target?.checked ?? this.#$('ov-screen').checked));
    });
  }

  get #messages() { return frontendMessages('overview', this.#host.hass()?.language); }
  // Whether Home Assistant shows the dark theme, so a card can pick its model's dark-background hero.
  get dark() { return this.#host.hass()?.themes?.darkMode === true; }
  get cards() { return this.#cards; }

  show() {
    if (this.#active) return;
    this.#active = true;
    this.#loadIssueText();
    this.#sync();
    this.render();
  }

  hide() {
    if (!this.#active) return;
    this.#active = false;
    this.#closeDialog();
    this.#end(true);
    this.render();
  }

  reconnected() {
    this.#end(false);
    this.#sync();
  }

  // Home Assistant handed down new translations (a Repairs title may now read in full).
  localized() { if (this.#active) this.render(); }

  // Repairs titles come from Home Assistant's own translations, read once.
  #loadIssueText() {
    const hass = this.#host.hass();
    if (this.#issuesLoaded || typeof hass?.loadBackendTranslation !== 'function') return;
    this.#issuesLoaded = true;
    Promise.resolve().then(() => hass.loadBackendTranslation('issues', 'panel_assistant')).then(() => this.render(), () => {});
  }

  #sync() {
    const hass = this.#host.hass();
    if (!this.#active || !hass?.connection?.subscribeMessage) { this.#end(true); return; }
    if (this.#subscription?.connection === hass.connection) return;
    this.#end(true);
    // A request made while Home Assistant is away is sent when it is back, beside the one the reconnect makes.
    if (hass.connection.connected === false) return;
    const subscription = { connection: hass.connection, unsubscribe: null };
    this.#subscription = subscription;
    subscription.unsubscribe = Promise.resolve().then(() => hass.connection.subscribeMessage(event => {
      if (this.#subscription !== subscription) return;
      // Something else on the page ended it by its number (see subscription_end.py).
      if (event?.kind === 'ended') { this.#end(false); this.#sync(); return; }
      if (!Array.isArray(event?.panels)) return;
      this.#cards = event.panels.filter(validCard).slice(0, 200);
      this.#failed = false;
      this.render();
    }, { type: OVERVIEW_TYPE }, { resubscribe: false }));
    subscription.unsubscribe.catch(() => {
      if (this.#subscription !== subscription) return;
      this.#subscription = null;
      this.#failed = true;
      this.render();
    });
  }

  // After a reconnect the old socket's subscription is gone and its unsubscribe must not be called.
  #end(unsubscribe) {
    const subscription = this.#subscription;
    this.#subscription = null;
    if (unsubscribe) subscription?.unsubscribe?.then(end => end()).catch(() => {});
  }

  async command(entryId, channel, value) {
    const message = { type: COMMAND_TYPE, entry_id: entryId, channel };
    if (value !== undefined) message.value = value;
    return this.#host.hass().callWS(message);
  }

  #issueText(card) {
    const messages = this.#messages;
    const [first, ...rest] = card.issues ?? [];
    let text = '';
    if (first) {
      const localize = this.#host.hass()?.localize;
      const key = `component.panel_assistant.issues.${first.translation_key}.title`;
      text = (typeof localize === 'function' ? localize(key, first.placeholders ?? {}) : '') || messages.repairOpen;
      if (rest.length) text = formatFrontendMessage(messages.moreRepairs, { text, count: rest.length });
    } else if (ATTENTION.has(card.status)) text = messages[`status_${card.status}`] ?? '';
    else if (card.state === 'restarting' || String(card.status ?? '').startsWith('restarting_')) {
      text = messages[`restart_${String(card.status ?? '').replace('restarting_', '')}`] ?? messages.restart_reboot;
    }
    return text;
  }

  render() {
    setHidden(this.#$('all-overview'), !this.#active);
    if (!this.#active) return;
    const messages = this.#messages;
    for (const [id, key] of [['ov-refresh', 'refresh'], ['ov-screen-label', 'screen']]) setText(this.#$(id), messages[key]);
    for (const [id, , , key] of DIALOG_BUTTONS) setText(this.#$(id), messages[key]);
    setAttr(this.#$('ov-home'), 'title', messages.dashboardTitle);
    setText(this.#$('ov-close'), '×');
    setAttr(this.#$('ov-close'), 'aria-label', messages.close);
    setAttr(this.#$('ov-screen'), 'aria-label', messages.screen);
    const cards = this.#cards;
    const unread = cards === null && this.#failed;
    setHidden(this.#$('ov-empty'), !unread && (cards === null || cards.length > 0));
    setText(this.#$('ov-empty'), unread ? messages.loadFailed : cards === null ? '' : messages.empty);
    this.#summary(cards ?? [], messages);
    const grid = this.#$('ov-grid');
    const seen = new Set();
    const order = [];
    for (const card of cards ?? []) {
      seen.add(card.entry_id);
      let view = this.#views.get(card.entry_id);
      if (!view) { view = new CardView(this, card.entry_id); this.#views.set(card.entry_id, view); }
      view.update(card, messages, this.#issueText(card));
      order.push(view.element);
    }
    for (const [entryId, view] of this.#views) if (!seen.has(entryId)) { view.dispose(); this.#views.delete(entryId); }
    place(grid, order);
    this.#measure(messages);
    if (this.#dialog) {
      const card = cards?.find(item => item.entry_id === this.#dialog.entryId);
      if (!card || !card.preview) this.#closeDialog();
      else {
        setText(this.#$('ov-dialog-title'), card.title);
        setText(this.#$('ov-dialog-where'), [card.area, card.model].filter(Boolean).join(' · '));
        const screen = this.#$('ov-screen');
        this.syncControls(card.entry_id);
        setHidden(screen.parentElement ?? screen, !card.controls?.includes('screen'));
        for (const [id, control] of DIALOG_BUTTONS) setHidden(this.#$(id), !card.controls?.includes(control));
        this.#dialog.control = card.preview_control !== false;
        const shot = this.#$('ov-shot');
        setAttr(shot, 'class', this.#dialog.control ? 'ov-shot' : 'ov-shot view-only');
        setAttr(shot, 'aria-label', this.#dialog.control ? messages.view : messages.viewOnly);
        setDisabled(shot, !this.#dialog.control);
      }
    }
  }

  // The widest a card's button row can be in this language: Dashboard, Identify, the wider of View and control
  // or Cancel, and the wider of Reboot or Reboot now. The grid's columns are never narrower than that.
  #measure(messages) {
    const labels = [['dashboard'], ['identify'], ['view', 'cancel'], ['rebootNow', 'reboot']];
    const signature = JSON.stringify(labels.map(keys => keys.map(key => messages[key])));
    if (this.#measured === signature) return;
    const row = this.#$('ov-measure');
    const buttons = labels.map(keys => keys.map(key => el('button', key.startsWith('reboot') ? 'pbtn danger' : 'pbtn', messages[key])));
    row.replaceChildren(...buttons.flat());
    const widths = buttons.map(group => Math.max(...group.map(button => button.getBoundingClientRect?.().width ?? 0)));
    if (widths.some(width => !(width > 0))) return;
    const total = widths.reduce((sum, width) => sum + width, 0) + BUTTON_GAP * (widths.length - 1) + CARD_EDGE;
    this.#$('ov-grid').style?.setProperty?.('--ov-min', `${Math.ceil(total)}px`);
    this.#measured = signature;
  }

  #summary(cards, messages) {
    const summary = this.#$('ov-summary');
    if (!cards.length) { summary.replaceChildren(); return; }
    const kinds = cards.map(card => statusOf(card)[1]);
    const count = key => kinds.filter(kind => kind === key).length;
    const online = count('statusOnline') + count('statusConnected');
    const counted = (key, count) => formatFrontendPlural(messages, key, key, count, { count });
    const parts = [[null, counted('summaryPanels', cards.length)], ['ok', formatFrontendMessage(messages.summaryOnline, { count: online })]];
    if (count('statusAttention')) parts.push(['wait dot', counted('summaryAttention', count('statusAttention'))]);
    if (count('statusRestarting')) parts.push(['run', formatFrontendMessage(messages.summaryRestarting, { count: count('statusRestarting') })]);
    const offline = count('statusOffline') + count('statusNotLoaded');
    if (offline) parts.push(['bad dot', formatFrontendMessage(messages.summaryOffline, { count: offline })]);
    const signature = JSON.stringify(parts);
    if (summary.dataset.signature === signature) return;
    summary.dataset.signature = signature;
    summary.replaceChildren(...parts.map(([kind, text]) => kind === null ? el('b', null, text) : el('span', `pr-chip ${kind}`, text)));
  }

  open(event, entryId) {
    if (!plainClick(event)) return;
    event?.preventDefault?.();
    this.#host.openPanel(entryId);
  }

  // The screen preview: the panel's screenshot in a dialog; a click on it taps the panel there.
  openDialog(entryId) {
    const dialog = this.#$('ov-dialog');
    this.#dialog = { entryId, size: null };
    this.#busy(false);
    setAttr(this.#$('ov-shot-img'), 'src', null);
    this.render();
    if (typeof dialog.showModal === 'function' && !dialog.open) dialog.showModal();
    this.#shot();
  }

  #closeDialog() {
    const dialog = this.#$('ov-dialog');
    this.#dialog = null;
    this.#busy(false);
    if (dialog.open && typeof dialog.close === 'function') dialog.close();
  }

  // A card's control failed: when its panel is open in View and control, say so there and show the panel's own
  // screen state, since the card's message is behind the dialog.
  failed(entryId, text, kind) {
    if (this.#dialog?.entryId !== entryId) return;
    this.#dialog.screenFailure = kind === 'screen';
    setText(this.#$('ov-shot-status'), text);
    const on = this.#cards?.find(item => item.entry_id === entryId)?.screen?.on;
    if (typeof on === 'boolean') this.#$('ov-screen').checked = on;
  }

  #status(key, values = {}) {
    this.#dialog.screenFailure = false;
    setText(this.#$('ov-shot-status'), key ? formatFrontendMessage(this.#messages[key], values) : '');
  }

  syncControls(entryId, retry = false) {
    if (this.#dialog?.entryId !== entryId) return;
    const view = this.#views.get(entryId);
    view.paintSwitch(this.#$('ov-screen'));
    for (const [id, kind] of DIALOG_BUTTONS) pending(this.#$(id), view.busy(kind));
    if (retry && this.#dialog.screenFailure) this.#status();
  }

  #busy(busy) {
    pending(this.#$('ov-refresh'), busy);
    this.#shotBusy = busy;
    setAttr(this.#$('ov-shot'), 'aria-busy', busy ? 'true' : null);
  }

  #show(reply) {
    if (typeof reply?.data !== 'string') return false;
    setAttr(this.#$('ov-shot-img'), 'src', `data:${reply.type === 'image/png' ? 'image/png' : 'application/octet-stream'};base64,${reply.data}`);
    return true;
  }

  async #shot(after, quiet = false) {
    const dialog = this.#dialog;
    if (!dialog || this.#shotBusy) return;
    const say = key => { if (!quiet) this.#status(key); };
    this.#busy(true);
    say(after ?? 'capturing');
    try {
      const reply = await this.#host.hass().callWS({ type: SCREEN_TYPE, entry_id: dialog.entryId });
      if (this.#dialog !== dialog) return;
      say(this.#show(reply) ? (after ? `${after}Done` : this.#hint()) : 'shotFailed');
    } catch {
      if (this.#dialog === dialog) say('shotFailed');
    } finally {
      if (this.#dialog === dialog) this.#busy(false);
    }
  }

  #hint() {
    if (this.#dialog.control === false) return 'viewOnlyHint';
    return this.#$('ov-shot').matches?.(':focus-visible') ? 'tapKeys' : 'tapHint';
  }

  // From the keyboard, the arrow keys move a cross over the picture and Enter taps the panel there.
  #aim(event) {
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.key === 'Enter' && event.repeat) { event.preventDefault(); return; }
    const move = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[event.key];
    if (!move) return;
    event.preventDefault();
    const style = this.#$('ov-cross').style;
    this.#cross = this.#cross.map((at, axis) => Math.max(0, Math.min(.999, at + move[axis] * (event.shiftKey ? .01 : .05))));
    [style.left, style.top] = this.#cross.map(at => `${at * 100}%`);
  }

  // A tap is sent once. When its outcome is unknown, the screenshot is taken again; the tap is never resent.
  async #tap(event) {
    const dialog = this.#dialog;
    const image = this.#$('ov-shot-img');
    if (!dialog || dialog.control === false || this.#shotBusy || !image.getAttribute('src')) return;
    const box = image.getBoundingClientRect?.();
    const width = image.naturalWidth, height = image.naturalHeight;
    if (!box || !width || !height || box.width <= 0 || box.height <= 0) return;
    // A click made by a key or a screen reader has no place of its own: it taps where the cross is.
    const [across, down] = event.detail === 0 ? this.#cross : [(event.clientX - box.left) / box.width, (event.clientY - box.top) / box.height];
    const x = Math.floor(across * width);
    const y = Math.floor(down * height);
    if (x < 0 || y < 0 || x >= width || y >= height) return;
    this.#busy(true);
    this.#status('sendingTap');
    let unknown = false;
    try {
      const reply = await this.#host.hass().callWS({ type: SCREEN_TYPE, entry_id: dialog.entryId, tap: { x, y } });
      if (this.#dialog !== dialog) return;
      if (this.#show(reply)) this.#status('tapDone');
      else unknown = true;
    } catch {
      unknown = true;
    } finally {
      if (this.#dialog === dialog) this.#busy(false);
    }
    if (unknown && this.#dialog === dialog) this.#shot('tapUnknown');
  }

  async #dialogCommand(kind, channel) {
    const dialog = this.#dialog;
    if (!dialog || this.#shotBusy) return;
    const view = this.#views.get(dialog.entryId);
    if (view.busy(kind)) return;
    this.#status('sending');
    const sent = await view.send(kind, channel);
    clearTimeout(dialog.refresh);
    // A failed button's words stay, but an earlier button's picture is still due.
    if (sent || dialog.refresh) this.#settle(dialog, !sent);
  }

  // The page changes on the panel a moment after the command is applied. One picture follows the last
  // button, once no other button or picture is on its way.
  #settle(dialog, quiet = false) {
    dialog.refresh = setTimeout(() => {
      dialog.refresh = null;
      if (this.#dialog !== dialog) return;
      const view = this.#views.get(dialog.entryId);
      if (this.#shotBusy || DIALOG_BUTTONS.some(([, kind]) => view.busy(kind))) this.#settle(dialog, quiet);
      else this.#shot('sent', quiet);
    }, 700);
  }
}

// One panel's card. Built once and updated in place, so a push never resets a slider being dragged, an
// open confirmation or a button's feedback.
class CardView {
  #owner; #entryId; #card = null; #parts = {}; #buttons = new Map(); #state = new Map(); #timers = new Map();
  #menuKey = null; #shellyKey = null; #shellyAuth = null; #shellyAuthorizing = false; #shellyError = null;
  #report = null;
  #dragging = false; #held = null; #next = null; #confirming = false; #error = null; #messages = {}; #heroFailed = new Set();

  constructor(owner, entryId) {
    this.#owner = owner;
    this.#entryId = entryId;
    const card = el('section', 'card ov-card');
    card.setAttribute('data-entry', entryId);
    const head = el('h2');
    const name = this.#link('ov-name');
    const chip = el('span', 'pr-chip');
    head.append(name, chip);
    const where = el('div', 'ov-where');
    const hero = el('div', 'ov-hero icon');
    const picture = el('img');
    picture.setAttribute('alt', '');
    picture.setAttribute('loading', 'lazy');
    picture.setAttribute('referrerpolicy', 'no-referrer');
    picture.setAttribute('src', BRAND_ICON);
    // A picture that does not load leaves Panel Assistant's icon in the square.
    picture.addEventListener('error', () => { if (picture.getAttribute('src') !== BRAND_ICON) this.#heroFailed.add(picture.getAttribute('src')); this.#rerender(); });
    hero.append(picture);
    const band = el('div', 'ov-band');
    const bandText = el('span');
    const fix = el('a');
    fix.setAttribute('href', '/config/repairs');
    band.append(bandText, fix);
    const info = el('div', 'ov-info');
    const rows = {};
    for (const key of ['app', 'address', 'up']) {
      // With an update due, the app line opens that update (Home Assistant's own dialog, with Install).
      const row = this.#link(undefined, key === 'app' ? event => this.#openUpdate(event) : null);
      const k = el('span', 'ov-k'), v = el('span', 'ov-v'), go = el('span', 'ov-go', '›');
      go.setAttribute('aria-hidden', 'true');
      const text = el('span'), note = el('small');
      v.append(text, note);
      row.append(k, v, go);
      info.append(row);
      rows[key] = { row, k, v: text, note };
    }
    const renderer = el('label', 'ov-renderer');
    const caption = el('span', 'ov-k'), menu = el('select', 'pkgsel'), detail = el('small');
    detail.setAttribute('role', 'status');
    renderer.append(caption, menu, detail);
    menu.addEventListener('change', () => this.#saveRenderer(menu.value));
    const shelly = el('div', 'ov-renderer');
    const shellyCaption = el('span', 'ov-k'), shellyMenu = el('select', 'pkgsel');
    const shellyAction = el('button', 'pbtn'), shellyDetail = el('small');
    shellyAction.setAttribute('type', 'button');
    shellyDetail.setAttribute('role', 'status');
    shelly.append(shellyCaption, shellyMenu, shellyAction, shellyDetail);
    shellyMenu.addEventListener('change', () => this.#saveShellyOverlay(shellyMenu.value, false));
    shellyAction.addEventListener('click', () => {
      if (this.#shellyAuth) this.#saveShellyOverlay(this.#shellyAuth, true);
      else this.#saveShellyOverlay('hidden', false);
    });
    const diag = el('div', 'ov-diag');
    const cells = {};
    for (const [channel] of READINGS) {
      const cell = this.#link();
      const k = el('span', 'ov-k'), v = el('span', 'ov-v'), number = el('span'), unit = el('small');
      v.append(number, unit);
      cell.append(k, v);
      diag.append(cell);
      cells[channel] = { k, v, number, unit };
    }
    const ctl = el('div', 'ov-ctl');
    const screen = el('div', 'ov-screen');
    const screenLabel = el('span');
    const sw = el('label', 'ov-switch');
    const toggle = el('input');
    toggle.setAttribute('type', 'checkbox');
    sw.append(toggle, el('span', 'toggle'));
    const range = el('input');
    range.setAttribute('type', 'range');
    range.setAttribute('min', '1');
    range.setAttribute('max', '100');
    const pct = el('span', 'ov-pct');
    screen.append(screenLabel, sw, range, pct);
    toggle.addEventListener('change', event => this.screen(Boolean(event?.target?.checked ?? toggle.checked)));
    range.addEventListener('input', event => {
      this.#dragging = true;
      setText(pct, `${Number(event?.target?.value ?? range.value)}%`);
    });
    range.addEventListener('change', event => {
      this.#dragging = false;
      this.#brightness(Number(event?.target?.value ?? range.value));
    });
    const buttons = el('div', 'ov-btns');
    const cancel = el('button', 'pbtn');
    cancel.setAttribute('type', 'button');
    cancel.addEventListener('click', () => this.#unconfirm());
    for (const kind of BUTTONS) {
      const button = el('button', kind === 'reboot' ? 'pbtn danger ov-reboot' : 'pbtn');
      button.setAttribute('type', 'button');
      button.setAttribute('data-control', kind);
      button.addEventListener('click', () => this.#press(kind));
      this.#buttons.set(kind, button);
    }
    const why = el('p', 'ov-why');
    const error = el('p', 'ov-error');
    error.setAttribute('role', 'alert');
    const live = el('span', 'ov-live');
    live.setAttribute('role', 'status');
    ctl.append(screen, buttons, why, error, live);
    const top = el('div', 'ov-top');
    const lines = el('div');
    lines.append(where, info);
    top.append(hero, lines);
    card.append(head, band, top, renderer, shelly, diag, ctl);
    this.element = card;
    this.#parts = { renderer, caption, menu, detail, shelly, shellyCaption, shellyMenu, shellyAction, shellyDetail, name, chip, where, hero, picture, band, bandText, fix, rows, cells, screen, screenLabel, toggle, range, pct, buttons, cancel, why, error, live };
  }

  #openUpdate(event) {
    const update = this.#card?.update;
    if (!update?.available || typeof update.entity_id !== 'string' || !plainClick(event)) return false;
    event.preventDefault?.();
    this.element.dispatchEvent(new CustomEvent('hass-more-info', { bubbles: true, composed: true, detail: { entityId: update.entity_id } }));
    return true;
  }

  #link(className, first = null) {
    const link = el('a', className);
    link.setAttribute('href', panelPath(this.#entryId));
    link.addEventListener('click', event => { if (!first?.(event)) this.#owner.open(event, this.#entryId); });
    return link;
  }

  dispose() { for (const timer of this.#timers.values()) clearTimeout(timer); this.#timers.clear(); }

  #later(key, fn, ms) {
    clearTimeout(this.#timers.get(key));
    this.#timers.set(key, setTimeout(() => { this.#timers.delete(key); fn(); }, ms));
  }

  async #saveRenderer(value) {
    if (this.busy('renderer')) return;
    clearTimeout(this.#timers.get('renderer'));
    this.#state.set('renderer', 'busy');
    setDisabled(this.#parts.menu, true);
    try {
      const renderer = await this.#owner.command(this.#entryId, 'renderer', value);
      this.#card = { ...this.#card, renderer };
      this.#state.delete('renderer');
    } catch {
      this.#state.set('renderer', 'fail');
      this.#later('renderer', () => {
        this.#state.delete('renderer');
        this.#rerender();
      }, SETTLE_MS);
    }
    this.#rerender();
  }

  #renderMenu(view, messages) {
    const { renderer, caption, menu, detail } = this.#parts;
    setHidden(renderer, !view);
    if (!view || this.busy('renderer')) return;
    setDisabled(menu, false);
    setText(caption, messages.renderer);
    const names = { automatic: messages.automatic, webview: 'WebView', gecko: 'GeckoView' };
    const { order, preference, chosen, blocked } = view;
    const values = [...new Set(['automatic', ...order, preference])];
    const key = JSON.stringify([values, messages.automatic, order]);
    if (this.#menuKey !== key) {
      menu.replaceChildren(...values.map(value => {
        const option = el('option', null, names[value]);
        option.value = value;
        option.disabled = value !== 'automatic' && !order.includes(value);
        return option;
      }));
      this.#menuKey = key;
    }
    if (menu.value !== preference) menu.value = preference;
    const reason = blocked || (preference !== 'automatic' && !order.includes(preference));
    const note = reason ? (reason === 'insufficient_storage' ? messages.rendererSpace : messages.rendererUnavailable)
      : chosen && preference === 'automatic' ? names[chosen] : '';
    const gecko = (preference === 'automatic' ? chosen : preference) === 'gecko';
    setText(detail, this.#state.get('renderer') === 'fail' ? messages.commandFailed
      : [note, gecko && messages.geckoNotifications].filter(Boolean).join(' · '));
    setHidden(detail, !detail.textContent);
  }

  async #saveShellyOverlay(value, authorize) {
    if (this.busy('shelly')) return;
    this.#state.set('shelly', 'busy');
    this.#shellyAuthorizing = authorize;
    this.#shellyError = null;
    this.#rerender();
    try {
      const payload = authorize ? { value, authorize: true } : value;
      const updated = await this.#owner.command(this.#entryId, 'shelly_overlay', payload);
      this.#card = { ...this.#card, shelly_overlay: updated };
      this.#shellyAuth = null;
      this.#shellyError = null;
    } catch (error) {
      const code = error?.code;
      if (code === 'adb_authorization_required') {
        this.#shellyAuth = value;
      } else {
        this.#shellyAuth = null;
        this.#shellyError = code === 'panel_busy' ? 'shellyBusy'
          : code === 'adb_still_unauthorized' ? 'shellyAuthorizeStillNeeded'
          : code === 'adb_unreachable' || String(code ?? '').startsWith('adb_lease') ? 'shellyAdbUnavailable'
          : 'commandFailed';
      }
    } finally {
      this.#shellyAuthorizing = false;
      this.#state.delete('shelly');
      this.#rerender();
    }
  }

  #renderShelly(view, messages) {
    const { shelly, shellyCaption, shellyMenu, shellyAction, shellyDetail } = this.#parts;
    setHidden(shelly, !view);
    if (!view) return;
    const busy = this.busy('shelly');
    setDisabled(shellyMenu, busy);
    setDisabled(shellyAction, busy);
    setText(shellyCaption, messages.shellyButtons);
    setAttr(shellyMenu, 'aria-label', messages.shellyButtons);
    const key = `${messages.shellyHidden}\0${messages.shellyShown}`;
    if (this.#shellyKey !== key) {
      shellyMenu.replaceChildren(...[['hidden', messages.shellyHidden], ['shown', messages.shellyShown]].map(([value, label]) => {
        const option = el('option', null, label);
        option.value = value;
        return option;
      }));
      this.#shellyKey = key;
    }
    if (!busy && shellyMenu.value !== view.preference) shellyMenu.value = view.preference;
    if (busy && this.#shellyAuthorizing) {
      setHidden(shellyAction, true);
      setText(shellyDetail, messages.shellyAuthorizeWaiting);
    } else if (this.#shellyAuth) {
      setHidden(shellyAction, false);
      setText(shellyAction, messages.shellyAllowOnPanel);
      setText(shellyDetail, messages.shellyAuthorizeNeeded);
    } else if (view.showing !== false && view.preference !== 'shown') {
      setHidden(shellyAction, false);
      setText(shellyAction, messages.shellyHideNow);
      setText(shellyDetail, this.#shellyError ? messages[this.#shellyError] : view.showing ? messages.shellyStillShowing : '');
    } else {
      setHidden(shellyAction, true);
      setText(shellyDetail, this.#shellyError ? messages[this.#shellyError] : '');
    }
    setHidden(shellyDetail, !shellyDetail.textContent);
  }

  update(card, messages, bandText) {
    this.#card = card;
    this.#messages = messages;
    const p = this.#parts;
    setText(p.name, card.title);
    const [kind, key] = statusOf(card);
    setAttr(p.chip, 'class', `pr-chip ${kind}`);
    setText(p.chip, messages[key]);
    setText(p.where, [card.area, card.model].filter(Boolean).join(' · '));
    setHidden(p.where, !card.area && !card.model);
    // The square shows the model's icon before its hero, and on a dark theme the dark one of each.
    const usable = (url) => (typeof url === 'string' && !this.#heroFailed.has(url) ? url : null);
    const dark = this.#owner.dark;
    const hero = (dark ? usable(card.icon_dark) : null) ?? usable(card.icon) ?? (dark ? usable(card.hero_dark) : null) ?? usable(card.hero);
    setAttr(p.picture, 'src', hero ?? BRAND_ICON);
    setAttr(p.hero, 'class', hero ? 'ov-hero' : 'ov-hero icon');
    setHidden(p.band, !bandText);
    setText(p.bandText, bandText);
    setText(p.fix, messages.fix);
    setHidden(p.fix, !card.issues?.length);
    const version = [card.version, card.version_code].filter(value => value !== null && value !== undefined && value !== '').join(' · ');
    this.#renderMenu(card.renderer, messages);
    this.#renderShelly(card.shelly_overlay, messages);
    setText(p.rows.app.k, messages.app);
    setText(p.rows.app.v, version || '—');
    const update = card.update?.available && card.update.latest ? formatFrontendMessage(messages.update, { version: card.update.latest }) : '';
    setText(p.rows.app.note, update);
    setAttr(p.rows.app.row, 'title', update && card.update.entity_id ? messages.updateOpen : null);
    setHidden(p.rows.app.note, !update);
    for (const key of ['address', 'up']) setHidden(p.rows[key].note, true);
    setText(p.rows.address.k, messages.address);
    setText(p.rows.address.v, card.address ?? '—');
    const away = card.state === 'offline' || card.state === 'not_loaded';
    const boot = card.readings?.diag_boot?.value;
    setText(p.rows.up.k, away ? messages.lastSeen : messages.up);
    setText(p.rows.up.v, away ? (card.last_seen ? formatFrontendMessage(messages.ago, { time: duration(card.last_seen) }) : '—') : (boot ? duration(boot) : '—'));
    for (const [channel, label] of READINGS) {
      const value = away ? null : card.readings?.[channel];
      const shown = reading(value);
      const unit = shown === null || !value.unit || value.unit === '%' ? '' : value.unit;
      setText(p.cells[channel].k, messages[label]);
      setText(p.cells[channel].number, shown === null ? '—' : shown.slice(0, shown.length - (unit ? unit.length + 1 : 0)));
      setText(p.cells[channel].unit, unit);
      setHidden(p.cells[channel].unit, !unit);
      setAttr(p.cells[channel].v, 'class', shown === null ? 'ov-v none' : 'ov-v');
    }
    this.#controls(card, messages);
  }

  #controls(card, messages) {
    const p = this.#parts;
    const controls = new Set(card.controls ?? []);
    // Only a live session describes controls, so a panel that cannot show its screen still offers them.
    const live = card.state === 'online' && (card.preview !== false || controls.size > 0);
    // Screen: the switch and slider follow the panel's report, except while dragged or just sent.
    const hasScreen = live && controls.has('screen');
    setHidden(p.screen, !hasScreen);
    setText(p.screenLabel, messages.screen);
    setAttr(p.toggle, 'aria-label', messages.screen);
    setAttr(p.range, 'aria-label', messages.brightness);
    if (hasScreen) {
      const on = Boolean(card.screen?.on);
      if (this.#report && card.screen?.on === this.#report.on) this.#report.resolve();
      // A fresh subscription can confirm a change after the command timed out on another tab.
      if (typeof card.screen?.on === 'boolean' && this.#error?.on === on) {
        this.#error = null;
        this.#owner.syncControls(this.#entryId, true);
      }
      this.paintSwitch(p.toggle);
      const reported = card.screen?.brightness;
      const percent = Number.isInteger(reported) ? Math.max(1, Math.round(reported * 100 / 255)) : null;
      if (this.#held && (percent === this.#held.percent || Date.now() > this.#held.until)) this.#held = null;
      const shown = this.#held?.percent ?? percent;
      if (!this.#dragging && shown !== null && String(p.range.value) !== String(shown)) p.range.value = String(shown);
      const isOn = this.#held?.on ?? on;
      // It stays usable while a brightness is being sent; see #brightness.
      setDisabled(p.range, this.#report !== null || !isOn || shown === null);
      if (!this.#dragging) setText(p.pct, isOn ? (shown === null ? '' : `${shown}%`) : messages.off);
    }
    const shown = [];
    let said = '';
    for (const kind of BUTTONS) {
      const button = this.#buttons.get(kind);
      const available = live && (kind === 'view' ? card.preview === true : controls.has(kind));
      if (!available) continue;
      const state = this.#state.get(kind);
      if (kind === 'reboot') {
        setText(button, this.#confirming ? messages.rebootNow : messages.reboot);
        setAttr(button, 'class', this.#confirming ? 'pbtn danger confirm ov-reboot' : 'pbtn danger ov-reboot');
      } else if (kind === 'view') {
        // While Reboot asks, Cancel stands where View and control was, so the row keeps its shape.
        if (this.#confirming) { setText(p.cancel, messages.cancel); shown.push(p.cancel); continue; }
        setText(button, card.preview_control === false ? messages.viewOnly : messages.view);
      } else {
        const [idle, busy, done] = BUTTON_TEXT[kind];
        // Identify keeps working on the panel after it is applied, for its whole run.
        const look = kind === 'identify' && state === 'done' ? 'busy' : state;
        setText(button, messages[idle]);
        if (kind === 'dashboard') setAttr(button, 'title', messages.dashboardTitle);
        setAttr(button, 'class', look ? `pbtn ${look}` : 'pbtn');
        if (state === 'busy') said = messages[busy];
        else if (state === 'done') said = messages[done];
      }
      pending(button, state === 'busy');
      shown.push(button);
    }
    setText(p.live, said);
    place(p.buttons, shown);
    setHidden(p.buttons, shown.length === 0);
    // Online by its polls but with no session to Panel Assistant: its controls wait for the session.
    const why = live ? '' : card.state === 'restarting' ? messages.whyRestarting
      : card.state === 'online' ? messages.whyNoSession
      : card.state === 'not_loaded' ? messages.whyNotLoaded : messages.whyOffline;
    setText(p.why, why);
    setHidden(p.why, !why);
    setText(p.error, this.#error?.text ?? '');
    setHidden(p.error, !this.#error);
  }

  #rerender() { if (this.#card) this.update(this.#card, this.#messages, this.#parts.bandText.textContent); }

  busy(kind) { return this.#state.get(kind) === 'busy'; }

  paintSwitch(toggle) {
    pending(toggle, this.#state.get('screen') === 'busy');
    toggle.checked = this.#report?.on ?? Boolean(this.#card.screen?.on);
  }

  async send(kind, channel, value) {
    if (this.busy(kind)) return false;
    clearTimeout(this.#timers.get(kind));
    if (this.#error?.kind === kind) this.#error = null;
    this.#state.set(kind, 'busy');
    const change = kind === 'screen' && value.brightness === undefined;
    let timeout, failure;
    try {
      // A command acknowledgement alone cannot tell us whether the display changed.
      await new Promise((resolve, reject) => {
        if (change) this.#report = { on: value.on, resolve };
        this.#rerender();
        this.#owner.syncControls(this.#entryId, kind === 'screen');
        timeout = setTimeout(reject, COMMAND_MS);
        this.#owner.command(this.#entryId, channel, value).then(change ? undefined : resolve, reject);
      });
      this.#state.set(kind, 'done');
    } catch (err) {
      this.#state.set(kind, 'fail');
      // The panel refused an off as hardware_unavailable: its screen may only dim (a Meta Portal without the grant
      // its screen-off route needs) or something on the panel holds it on for now (Identify). Say that, not that
      // the panel could not be reached.
      const dimOnly = channel === 'screen' && value?.on === false && err?.code === 'hardware_unavailable';
      const text = formatFrontendMessage(dimOnly ? this.#messages.screenDimOnly : this.#messages.failed, { panel: this.#card?.title ?? '' });
      // A refused screen change shows the panel's own state again, and View and control says why when it is open.
      if (kind === 'screen') this.#held = null;
      failure = { kind, text, on: change ? value.on : undefined };
      this.#error = failure;
      this.#owner.failed(this.#entryId, text, kind);
    } finally {
      clearTimeout(timeout);
      if (kind === 'screen') this.#report = null;
      this.#owner.syncControls(this.#entryId);
    }
    this.#rerender();
    const hold = kind === 'identify' && this.#state.get(kind) === 'done' ? IDENTIFY_MS : SETTLE_MS;
    this.#later(kind, () => {
      this.#state.delete(kind);
      if (!change && this.#error === failure) this.#error = null;
      this.#rerender();
    }, hold);
    return this.#state.get(kind) === 'done';
  }

  #press(kind) {
    if (kind === 'view') { this.#owner.openDialog(this.#entryId); return; }
    if (kind === 'reboot') {
      if (!this.#confirming) {
        this.#confirming = true;
        this.#later('confirm', () => { this.#confirming = false; this.#rerender(); }, CONFIRM_MS);
        this.#rerender();
        return;
      }
      this.#unconfirm();
      this.send('reboot', 'reboot');
      return;
    }
    this.send(kind, SENDS[kind] ?? kind);
  }

  #unconfirm() {
    this.#confirming = false;
    clearTimeout(this.#timers.get('confirm'));
    this.#rerender();
  }

  screen(on) {
    if (this.#state.get('screen') === 'busy') return;
    this.#held = null;
    this.send('screen', 'screen', { on });
  }

  // Moved again while a command is under way, the slider sends its last position once that is done.
  async #brightness(percent) {
    const value = Math.max(1, Math.min(100, Math.round(percent)));
    this.#held = { on: true, percent: value, until: Date.now() + HOLD_MS };
    if (this.busy('screen')) { this.#next = value; return; }
    await this.send('screen', 'screen', { on: true, brightness: Math.max(1, Math.round(value * 255 / 100)) });
    const next = this.#next;
    this.#next = null;
    if (next !== null && next !== value) this.#brightness(next);
  }
}
