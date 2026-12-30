// An All panels Settings card for one group of central settings (central_settings.py): its values for every
// panel, the panels that keep their own value with a Reset each, and who uses them. The Built-in renderer and
// System cards are two declarations of this one card (the approved designs, draft 1 of each); the Bluetooth card is a
// third, with one switch and nothing behind the reveal. The Assist and behaviour settings are rows of another card.
import { formatFrontendMessage, formatFrontendPlural } from './frontend-localization.mjs';
import { element, option } from './dom-build.mjs';
import { keyedRows, setAttr, setHidden, setText } from './dom-update.mjs';

const names = list => list.filter(name => typeof name === 'string').join(', ');

// group: name (the commands, the sidebar topic and the ids' prefix); keys (card order); controls, by key, as
// { id, kind: 'menu' | 'number' | 'switch', max }; labels, by key, the catalogue key of the setting's label;
// advanced (the keys behind the reveal); errors (an error code's catalogue key); valid(view), what else the
// view must carry; menu(view, messages, language), by key, the [value, text] choices of a menu and what
// decides them; text(key, value, messages), a value as a Differs line names it; notes(view, value, messages,
// $), the card's own notes; differs(key, row, messages), a Differs line's text; own (whether the status says
// how many panels keep their own value); within (its rows sit in another card, which has the reveal and says who
// follows).
export class CentralCard {
  #root; #host; #group;
  // The central cards whose rows sit in this one: it counts their advanced rows and the panels that differ in them,
  // and they name no panel it already names as waiting or too old.
  #inside; #outer = null;
  // The view Panel Assistant sent, values on their way by key, requests waiting their turn (one per setting
  // or reset), and whether the card's own reveal is open.
  #view = null; #asked = 0; #shown = 0; #chosen = new Map(); #queue = new Map();
  #saving = false; #result = null; #revealed = false;
  #$ = id => this.#root.querySelector(`#${id}`);

  // host: hass(), advanced() (the Configure page's remembered view), active() and render() (the whole page).
  constructor(root, host, group, inside = []) {
    this.#root = root;
    this.#host = host;
    this.#group = group;
    this.#inside = inside;
    for (const each of inside) each.#outer = this;
    // A setting applies when it is committed: a menu or switch on change, a number on change.
    for (const key of group.keys) {
      const { id, kind } = group.controls[key];
      const control = this.#$(id);
      if (kind === 'menu') control.addEventListener('change', event => this.#choose(key, event?.target?.value ?? control.value));
      else if (kind === 'number') control.addEventListener('change', () => this.#chooseNumber(key));
      else control.addEventListener('change', () => this.#choose(key, control.checked === true));
    }
    if (!group.within) this.#$(`${group.name}-more`).addEventListener('click', () => { this.#revealed = !this.#revealed; this.#host.render(); });
  }

  // A view answers the request that fetched it; one asked earlier than the view on show is stale (a slow
  // load overtaken by a save) and is dropped.
  async load() {
    try {
      const asked = ++this.#asked;
      const view = await this.#host.hass().callWS({ type: `panel_assistant/${this.#group.name}` });
      if (this.#host.active()) this.#show(asked, view);
    } catch { /* An older Panel Assistant keeps no such settings; the card stays hidden. */ }
    this.#host.render();
  }

  #valid(view) {
    return Boolean(view?.values) && typeof view.values === 'object' && this.#group.keys.every(key => Object.hasOwn(view.values, key))
      && Boolean(view.differs) && typeof view.differs === 'object' && Array.isArray(view.older)
      && Array.isArray(view.pending) && Number.isInteger(view.read) && Number.isInteger(view.following) && Number.isInteger(view.panels)
      && this.#group.valid(view);
  }

  // An answer older than the one shown is dropped.
  #show(asked, view) {
    if (asked < this.#shown || !this.#valid(view)) return;
    this.#shown = asked;
    this.#view = view;
  }

  #chooseNumber(key) {
    const { id, max } = this.#group.controls[key];
    const input = this.#$(id);
    const text = String(input.value ?? '').trim();
    const number = /^\d+$/.test(text) ? Number(text) : NaN;
    if (!Number.isInteger(number) || number > max) {
      this.#result = { kind: 'error', key: this.#group.controls[key].invalid };
      input.value = String(this.#value(key));
      this.#host.render();
      return;
    }
    this.#choose(key, number);
  }

  #choose(key, value) {
    if (value === this.#value(key)) return;
    this.#chosen.set(key, value);
    this.#enqueue(`set:${key}`, { type: `panel_assistant/${this.#group.name}/set`, key, value });
  }

  #value(key) {
    return this.#chosen.has(key) ? this.#chosen.get(key) : this.#view?.values?.[key];
  }

  #enqueue(key, message) {
    this.#queue.delete(key);
    this.#queue.set(key, message);
    this.#host.render();
    this.#send();
  }

  // One request at a time, in the order chosen; a later choice for the same setting replaces a waiting one.
  async #send() {
    const hass = this.#host.hass();
    if (this.#saving || !hass?.callWS) return;
    this.#saving = true;
    while (this.#queue.size) {
      const [key, message] = this.#queue.entries().next().value;
      this.#queue.delete(key);
      this.#result = { kind: 'busy', key: 'saving' };
      this.#host.render();
      try {
        const asked = ++this.#asked;
        this.#show(asked, await hass.callWS(message));
        this.#result = { kind: 'ok', key: message.entry_id ? 'rendererResetDone' : 'rendererSaved' };
      } catch (error) {
        this.#result = { kind: 'error', key: this.#group.errors[error?.code] ?? 'errorFailed' };
      }
      if (message.value !== undefined && !this.#queue.has(key)) this.#chosen.delete(message.key);
      this.#host.render();
    }
    this.#saving = false;
  }

  // The rows are hidden until there is a view, and with no panel.
  get #hidden() { return !this.#view || this.#view.panels === 0; }

  // Whether to show a setting: not when none of the panels that answered can use it.
  #offered(key) { return !(this.#view?.read > 0 && this.#view.capable?.[key] === 0); }

  // The panels that keep their own value for a setting.
  #differs(key) {
    const rows = this.#view?.differs[key];
    return (Array.isArray(rows) ? rows : []).filter(row => typeof row?.entry_id === 'string' && typeof row.panel === 'string' && row.value !== undefined);
  }

  // The owner left Settings.
  left() { if (!this.#saving) this.#result = null; }

  // The card follows the Configure page's remembered view, plus its own reveal, as the app's cards do.
  // Panel names reach the page only as text.
  render(messages) {
    const group = this.#group;
    const name = group.name;
    const view = this.#view;
    const card = this.#$(`${name}-card`);
    setHidden(card, this.#hidden);
    const result = this.#$(`${name}-result`);
    setText(result, this.#result ? messages[this.#result.key] : '');
    setHidden(this.#$(`row-${name}-result`), !this.#result);
    setAttr(result, 'data-kind', this.#result ? this.#result.kind : null);
    if (!view) return;
    const cards = [this, ...this.#inside.filter(each => !each.#hidden)];
    if (!group.within) {
      const advanced = this.#host.advanced?.() === true;
      const open = advanced || this.#revealed;
      setAttr(card, 'class', open ? 'card vcard rc show-adv' : 'card vcard rc');
      const more = this.#$(`${name}-more`);
      const count = cards.reduce((sum, each) => sum + each.#group.advanced.filter(key => each.#offered(key)).length, 0);
      setHidden(more, advanced || count === 0);
      setAttr(more, 'aria-expanded', String(open));
      setText(more, open ? messages.rendererHideAdvanced : formatFrontendMessage(messages.rendererShowAdvanced, { count }));
    }
    // An advanced setting's label keeps its last word and the advanced mark together.
    for (const key of group.advanced) {
      const id = group.controls[key].id;
      const words = String(messages[group.labels[key]] ?? '').split(' ');
      const last = words.pop();
      setText(this.#$(`label-${id}`), words.length ? `${words.join(' ')} ` : '');
      setText(this.#$(`tail-${id}`), last);
      setAttr(this.#$(`mark-${id}`), 'aria-label', messages.rendererAdvancedMark);
      setText(this.#$(`mark-${id}`), '◆');
    }
    const language = this.#host.hass()?.language;
    for (const key of group.keys) {
      setHidden(this.#$(`${name}-row-${key}`), !this.#offered(key));
      const { id, kind } = group.controls[key];
      const control = this.#$(id);
      if (kind === 'menu') {
        const [choices, decides] = group.menu[key](view, messages, language);
        if (control.centralChoices !== decides) {
          control.replaceChildren(...choices.map(([value, text]) => option(value, text)));
          control.centralChoices = decides;
        }
        control.value = this.#value(key);
      } else if (kind === 'number') {
        // The number being typed is left alone until it is committed.
        if (this.#root.activeElement !== control) control.value = String(this.#value(key));
      } else {
        control.checked = this.#value(key) === true;
      }
    }
    group.notes(view, key => this.#value(key), messages, this.#$);
    for (const key of group.keys) {
      const label = messages[group.labels[key]] ?? key;
      keyedRows(this.#$(`${name}-differs-${key}`), this.#differs(key), row => row.entry_id, row => JSON.stringify([row, language]), row => {
        const line = element('small', { class: 'cfg-row-message' });
        const reset = element('button', {
          class: 'linkbtn', type: 'button', id: `${name}-reset-${key}-${row.entry_id}`,
          'aria-label': formatFrontendMessage(messages.rendererResetLabel, { setting: label, panel: row.panel }),
        }, messages.gestureReset);
        reset.addEventListener('click', () => this.#enqueue(`reset:${row.entry_id}:${key}`,
          { type: `panel_assistant/${name}/reset`, entry_id: row.entry_id, key }));
        line.append(element('span', { class: 'pill dot' }, messages.gestureDiffers),
          element('span', {}, `${group.differs(key, row, messages)} `),
          reset);
        return line;
      });
    }
    const told = this.#outer?.#view;
    const older = view.older.filter(each => typeof each === 'string' && !told?.older.includes(each));
    const following = group.within ? 0 : view.following;
    if (!group.within) {
      setText(this.#$(`${name}-following`), following
        ? formatFrontendPlural(messages, 'rendererFollowing', 'rendererFollowingMany', following, { count: following }) : '');
      setHidden(this.#$(`${name}-following`), !following);
    }
    // How many panels keep their own value for some setting, where the card says so.
    if (group.own) {
      const owners = new Set(cards.flatMap(each => each.#group.keys.flatMap(key => each.#differs(key).map(row => row.entry_id))));
      const ownLine = this.#$(`${name}-own`);
      setText(ownLine, owners.size ? formatFrontendPlural(messages, 'systemOwn', 'systemOwnMany', owners.size, { count: owners.size }) : '');
      setHidden(ownLine, owners.size === 0);
    }
    setText(this.#$(`${name}-older`), older.length
      ? formatFrontendPlural(messages, 'rendererOlder', 'rendererOlderMany', older.length, { panels: names(older) }) : '');
    setHidden(this.#$(`${name}-older`), older.length === 0);
    // Panels that follow these settings but have not reported applying these values are never counted as using them.
    const pending = view.pending.filter(each => typeof each === 'string' && !told?.pending.includes(each));
    setText(this.#$(`${name}-pending`), pending.length
      ? formatFrontendPlural(messages, 'rendererPending', 'rendererPendingMany', pending.length, { panels: names(pending) }) : '');
    setHidden(this.#$(`${name}-pending`), pending.length === 0);
    setHidden(this.#$(`${name}-status`), !following && pending.length === 0 && older.length === 0);
  }
}

// The Built-in renderer card (renderer_settings.py).
const RENDERER_THEMES = { 'Follow Home Assistant': 'rendererThemeFollow', Dark: 'rendererThemeDark', Light: 'rendererThemeLight', Ambient: 'rendererThemeAmbient' };

function onOff(value, messages) {
  return typeof value === 'boolean' ? (value ? messages.rendererOn : messages.rendererOff) : String(value);
}

export const RENDERER_GROUP = Object.freeze({
  name: 'renderer',
  keys: ['dashboard_theme', 'dashboard_idle_return_min', 'dashboard_fullscreen', 'dashboard_native_kiosk'],
  controls: {
    dashboard_theme: { id: 'renderer-theme', kind: 'menu' },
    dashboard_idle_return_min: { id: 'renderer-idle', kind: 'number', max: 1440, invalid: 'rendererIdleInvalid' },
    dashboard_fullscreen: { id: 'renderer-bars', kind: 'switch' },
    dashboard_native_kiosk: { id: 'renderer-nav', kind: 'switch' },
  },
  labels: {
    dashboard_theme: 'rendererTheme', dashboard_idle_return_min: 'rendererIdle',
    dashboard_fullscreen: 'rendererBars', dashboard_native_kiosk: 'rendererNav',
  },
  advanced: ['dashboard_fullscreen', 'dashboard_native_kiosk'],
  errors: { panel_unavailable: 'rendererErrorPanel', renderer_reset_refused: 'rendererErrorRefused' },
  valid: view => Array.isArray(view.ambient_off) && Number.isInteger(view.bars),
  menu: {
    dashboard_theme: (_view, messages, language) => [
      Object.entries(RENDERER_THEMES).map(([value, key]) => [value, messages[key]]),
      JSON.stringify([Object.keys(RENDERER_THEMES), language]),
    ],
  },
  notes(view, value, messages, $) {
    const ambientOff = view.ambient_off.filter(each => typeof each === 'string');
    const ambient = $('renderer-ambient-note');
    setHidden(ambient, value('dashboard_theme') !== 'Ambient' || ambientOff.length === 0);
    setText(ambient, formatFrontendPlural(messages, 'rendererAmbientNote', 'rendererAmbientNoteMany', ambientOff.length, { panels: names(ambientOff) }));
    // Only worth saying when some panel that answered has no Android bars to hide.
    const bars = $('renderer-bars-note');
    setHidden(bars, view.bars >= view.read);
    setText(bars, formatFrontendPlural(messages, 'rendererBarsNote', 'rendererBarsNoteMany', view.bars, { count: view.bars }));
  },
  differs(key, row, messages) {
    const value = key === 'dashboard_theme' ? messages[RENDERER_THEMES[row.value]] ?? String(row.value) : onOff(row.value, messages);
    return formatFrontendMessage(messages.rendererDiffersLine, { panel: row.panel, value });
  },
  own: false,
});

// An interface language's own name for itself, as a language menu shows it; Automatic is the catalogue's.
// Which languages there are comes from the panels (system_settings.py), never from a list here.
export function languageName(tag, messages) {
  if (tag === 'auto') return messages.systemLanguageAuto;
  try {
    const name = new Intl.DisplayNames([tag], { type: 'language' }).of(tag);
    if (typeof name === 'string' && name) return name.charAt(0).toLocaleUpperCase(tag) + name.slice(1);
  } catch { /* Not a tag this browser knows: shown as it is. */ }
  return String(tag);
}

// The System card (system_settings.py).
export const SYSTEM_GROUP = Object.freeze({
  name: 'system',
  keys: ['ui_language', 'notifications_enabled', 'dashboard_network_warning', 'adb_keep_off'],
  controls: {
    ui_language: { id: 'system-language', kind: 'menu' },
    notifications_enabled: { id: 'system-notifications', kind: 'switch' },
    dashboard_network_warning: { id: 'system-warning', kind: 'switch' },
    adb_keep_off: { id: 'system-adb', kind: 'switch' },
  },
  labels: {
    ui_language: 'systemLanguage', notifications_enabled: 'systemNotifications',
    dashboard_network_warning: 'systemWarning', adb_keep_off: 'systemAdb',
  },
  advanced: ['notifications_enabled', 'dashboard_network_warning', 'adb_keep_off'],
  errors: { panel_unavailable: 'rendererErrorPanel', system_reset_refused: 'rendererErrorRefused' },
  valid: view => Number.isInteger(view.adb_capable) && Array.isArray(view.options?.ui_language),
  menu: {
    ui_language: (view, messages, language) => {
      const tags = view.options.ui_language.filter(tag => typeof tag === 'string');
      return [tags.map(tag => [tag, languageName(tag, messages)]), JSON.stringify([tags, language])];
    },
  },
  notes(view, _value, messages, $) {
    const adb = $('system-adb-note');
    setHidden(adb, view.read === 0);
    setText(adb, formatFrontendPlural(messages, 'systemAdbNote', 'systemAdbNoteMany', view.adb_capable, { count: view.adb_capable }));
  },
  differs(key, row, messages) {
    const value = key === 'ui_language' ? languageName(row.value, messages) : onOff(row.value, messages);
    const line = key === 'adb_keep_off' && row.network_adb === true ? messages.systemDiffersNetworkAdb : messages.rendererDiffersLine;
    return formatFrontendMessage(line, { panel: row.panel, value });
  },
  own: true,
});

// Why a panel is on but hears nothing (bluetooth_settings.py WAITING), and what its owner does about it.
const BLUETOOTH_WAITING = {
  permission_needed: 'bluetoothPermission', location_off: 'bluetoothLocationOff', bluetooth_off: 'bluetoothOff',
  not_granted: 'bluetoothNotAllowed', failed: 'bluetoothFailed',
};

// The Bluetooth card (bluetooth_settings.py).
export const BLUETOOTH_GROUP = Object.freeze({
  name: 'bluetooth',
  keys: ['bluetooth_proxy'],
  controls: { bluetooth_proxy: { id: 'bluetooth-proxy', kind: 'switch' } },
  labels: { bluetooth_proxy: 'bluetoothProxy' },
  advanced: [],
  errors: { panel_unavailable: 'rendererErrorPanel', bluetooth_reset_refused: 'rendererErrorRefused' },
  valid: view => Number.isInteger(view.capable) && Array.isArray(view.waiting),
  menu: {},
  notes(view, _value, messages, $) {
    const capable = $('bluetooth-capable-note');
    setHidden(capable, view.read === 0);
    setText(capable, formatFrontendPlural(messages, 'bluetoothCapable', 'bluetoothCapableMany', view.capable, { count: view.capable }));
    // One line for each reason, naming every panel it holds back.
    const lines = Object.entries(BLUETOOTH_WAITING).flatMap(([status, key]) => {
      const panels = names(view.waiting.filter(row => row?.status === status).map(row => row.panel));
      return panels ? [[status, formatFrontendMessage(messages[key], { panels })]] : [];
    });
    keyedRows($('bluetooth-waiting'), lines, ([status]) => status, ([, text]) => text,
      ([, text]) => element('small', { class: 'rc-note' }, text));
  },
  differs(_key, row, messages) {
    return formatFrontendMessage(messages.rendererDiffersLine, { panel: row.panel, value: onOff(row.value, messages) });
  },
  own: false,
});

// The Assist sounds (assist_settings.py), rows of the Voice assistant card.
export const ASSIST_GROUP = Object.freeze({
  name: 'assist',
  keys: ['voice_thinking_sound'],
  controls: { voice_thinking_sound: { id: 'assist-thinking', kind: 'switch' } },
  labels: { voice_thinking_sound: 'assistThinking' },
  advanced: [],
  errors: { panel_unavailable: 'rendererErrorPanel', assist_reset_refused: 'rendererErrorRefused' },
  valid: () => true,
  notes() {},
  differs: (_key, row, messages) => formatFrontendMessage(messages.rendererDiffersLine, { panel: row.panel, value: onOff(row.value, messages) }),
  own: false,
  within: true,
});

// Dark mode, touch sound, boot chime and Android lock (behaviour_settings.py), rows of the System card.
export const BEHAVIOUR_GROUP = Object.freeze({
  name: 'behaviour',
  keys: ['dark_mode', 'touch_sound', 'silence_boot_chime', 'kiosk_lock'],
  controls: {
    dark_mode: { id: 'behaviour-dark', kind: 'switch' },
    touch_sound: { id: 'behaviour-touch', kind: 'switch' },
    silence_boot_chime: { id: 'behaviour-chime', kind: 'switch' },
    kiosk_lock: { id: 'behaviour-kiosk', kind: 'switch' },
  },
  labels: {
    dark_mode: 'behaviourDark', touch_sound: 'behaviourTouch', silence_boot_chime: 'behaviourChime', kiosk_lock: 'behaviourKiosk',
  },
  advanced: ['silence_boot_chime', 'kiosk_lock'],
  errors: { panel_unavailable: 'rendererErrorPanel', behaviour_reset_refused: 'rendererErrorRefused' },
  valid: view => Boolean(view.capable) && typeof view.capable === 'object',
  // Only worth saying when some panel that answered cannot use the setting.
  notes(view, _value, messages, $) {
    for (const [key, { id }] of Object.entries(this.controls)) {
      const count = view.capable[key];
      const note = $(`${id}-note`);
      setHidden(note, !(count < view.read));
      setText(note, formatFrontendPlural(messages, 'centralCapable', 'centralCapableMany', count, { count }));
    }
  },
  differs: (_key, row, messages) => formatFrontendMessage(messages.rendererDiffersLine, { panel: row.panel, value: onOff(row.value, messages) }),
  own: false,
  within: true,
});
