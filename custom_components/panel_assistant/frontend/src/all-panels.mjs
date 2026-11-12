import { ProfilesLibrary, PROFILES_CSS, PROFILES_MARKUP } from './profiles-library.mjs';
import { frontendMessages, formatFrontendMessage } from './frontend-localization.mjs';
import { EntityFilter, ENTITY_FILTER_CSS, ENTITY_FILTER_MARKUP } from './entity-filter.mjs';
// "All panels" in the sidebar's panel picker: Panel Assistant's own page for what applies to every
// panel, with the same tab bar as a panel's pages. The tabs cover shared settings,
// entity-filter proposals and logs received over report_log.
// Panel text is only ever assigned as text, never markup.

export const ALL = 'all';
export const ALL_TABS = Object.freeze(['settings', 'entities', 'profiles', 'logs']);
// Panel Assistant keeps at most 500 records a panel; the view keeps what a fleet of ten holds.
export const RECORD_CAP = 5000;
// Rows drawn at once after filtering, newest first.
export const ROW_LIMIT = 1000;
const LEVELS = [2, 3, 4, 5, 6, 7];
const LETTERS = { 2: 'V', 3: 'D', 4: 'I', 5: 'W', 6: 'E', 7: 'F' };
const LEVEL_KEYS = { 2: 'levelVerbose', 3: 'levelDebug', 4: 'levelInfo', 5: 'levelWarning', 6: 'levelError', 7: 'levelFatal' };
const ENDPOINTS = new Set(['udp', 'tcp', 'http']);
const ERRORS = { log_host_required: 'errorHost', log_sink_unavailable: 'errorSaved', log_destination_invalid: 'errorInvalid' };

export const allTabPath = tab => `/panel-assistant/${ALL}/${tab}`;

export const ALL_PANELS_CSS = `${PROFILES_CSS}
  .all{flex:1;min-height:0;overflow:auto;box-sizing:border-box;padding:clamp(8px,50vw - 409px,20px);background:var(--bg);color:var(--text);font-family:system-ui,-apple-system,sans-serif}
  .all a{min-height:0;border-radius:0}
  .all .nav a{display:block;padding:9px 16px}
  .all .card{max-width:560px}
  .all .card h2{font-size:1rem;font-weight:600}
  .all .help{margin:0 0 10px;color:var(--dim);font-size:.85rem;line-height:1.4}
  .all .frow label,.all .flabel{font-size:.95rem}
  .all .fctl input[type=checkbox]{position:absolute;opacity:0;width:1px;height:1px;margin:0}
  .all .fctl label{display:inline-flex;min-height:0;cursor:pointer}
  .all select,.all input,.all button{min-height:0;font:inherit}
  .all .frow select,.all .frow input[type=text],.all .frow input[type=number]{max-width:100%}
  .all #log-result{margin:0;align-self:center;color:var(--dim);font-size:.85rem}
  .all #log-result[data-kind=error]{color:var(--log-error)}
  .all .log-toolbar input{font:inherit;font-size:.8rem;padding:6px 8px;border-radius:8px;border:1px solid var(--border-strong);background:var(--input-bg);color:var(--text);box-sizing:border-box}
  .all .log-toolbar label{display:flex;align-items:center;gap:6px;font-size:.85rem;color:var(--dim)}
  .all .note{margin:0 0 10px;font-size:.9rem;line-height:1.4}
  .all .note a{color:var(--link);text-decoration:underline;display:inline}
  .all .logview{height:auto;min-height:120px;max-height:none}
  .all .lg-line{display:flex;flex-wrap:wrap;gap:0 10px;padding:2px 0;border-top:1px solid var(--chart-grid)}
  .all .lg-line:first-child{border-top:0}
  .all .lg-meta{color:var(--dim);white-space:nowrap}
  .all .lg-panel{color:var(--log-info);font-weight:600;white-space:nowrap}
  .all .lg-msg{flex:1 1 100%;min-width:0}
  ${ENTITY_FILTER_CSS}
`;

// Fixed markup only; every id is looked up once by the controller below.
export const ALL_PANELS_MARKUP = `<section id="all" class="all" hidden>
  <div class="nav" id="all-tabs"><a id="tab-settings"></a><a id="tab-entities"></a><a id="tab-profiles"></a><a id="tab-logs"></a></div>
  <div id="all-settings">
    <section class="card" id="log-card"><h2 id="log-card-title"></h2>
      <p id="log-card-help" class="help"></p>
      <div class="frow"><label class="flabel" for="log-destination"><span id="label-destination"></span></label><div class="fctl"><select id="log-destination"></select></div></div>
      <div class="frow" id="row-host"><label class="flabel" for="log-host"><span id="label-host"></span></label><div class="fctl"><input id="log-host" type="text" autocomplete="off" spellcheck="false"></div></div>
      <div class="frow" id="row-port"><label class="flabel" for="log-port"><span id="label-port"></span></label><div class="fctl"><input id="log-port" type="number" min="1" max="65535"></div></div>
      <div class="frow frow-compact" id="row-also"><label class="flabel" for="log-also"><span id="label-also"></span></label><div class="fctl"><label id="also-switch"><input id="log-also" type="checkbox"><span class="toggle"></span></label></div></div>
      <div class="frow"><label class="flabel" for="log-app-level"><span id="label-app"></span></label><div class="fctl"><select id="log-app-level"></select></div></div>
      <div class="frow"><label class="flabel" for="log-system-level"><span id="label-system"></span></label><div class="fctl"><select id="log-system-level"></select></div></div>
      <div class="frow frow-action"><p id="log-result" class="flabel" role="status" aria-live="polite"></p><div class="fctl"><button id="log-save" class="pbtn primary" type="button"></button></div></div>
    </section>
  </div>
  ${PROFILES_MARKUP}
  <div id="all-logs" hidden>
    <p id="logs-note" class="note" hidden><span id="logs-note-text"></span> <a id="logs-note-link"></a></p>
    <div class="log-toolbar"><label><span id="label-filter-panel"></span><select id="log-panel"></select></label><label><span id="label-filter-source"></span><select id="log-source"></select></label><label><span id="label-filter-priority"></span><select id="log-priority"></select></label><input id="log-filter" class="log-filter" type="search" autocomplete="off" spellcheck="false"><span class="log-actions"><button id="log-pause" class="pbtn" type="button"></button><button id="log-clear" class="pbtn" type="button"></button></span></div>
    <p id="logs-hint" class="help"></p>
    <div id="log-list" class="logview" role="log"></div>
    <p id="logs-empty" class="help" hidden></p>
  </div>
  ${ENTITY_FILTER_MARKUP}
</section>`;

const TEXT = {
  'tab-settings': 'tabSettings', 'tab-entities': 'tabEntities', 'tab-profiles': 'tabProfiles', 'tab-logs': 'tabLogs', 'log-card-title': 'logsCard', 'log-card-help': 'logsCardHelp',
  'label-destination': 'destination', 'label-host': 'host', 'label-port': 'port', 'label-also': 'alsoHomeAssistant',
  'label-app': 'appLevel', 'label-system': 'systemLevel', 'log-save': 'save', 'logs-note-link': 'openSettings',
  'label-filter-panel': 'filterPanel', 'label-filter-source': 'filterSource', 'label-filter-priority': 'filterPriority',
  'logs-hint': 'logsHint', 'logs-empty': 'logsEmpty', 'log-clear': 'clear',
};

function option(value, text) {
  const element = document.createElement('option');
  element.value = value;
  element.textContent = text;
  return element;
}

function fill(select, options) {
  const value = select.value;
  select.replaceChildren();
  for (const [optionValue, text] of options) select.append(option(optionValue, text));
  select.value = value;
}

function pad(number, width = 2) { return String(number).padStart(width, '0'); }

// Event time in the viewer's time zone, in logcat's own order: date, time, milliseconds.
export function eventTime(timestamp) {
  const date = new Date(timestamp);
  if (Number.isNaN(date.getTime())) return String(timestamp ?? '');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}.${pad(date.getMilliseconds(), 3)}`;
}

function validRecord(record) {
  return record && typeof record.entry_id === 'string' && typeof record.panel === 'string' && typeof record.timestamp === 'string' &&
    (record.source === 'app' || record.source === 'system') && LEVELS.includes(record.priority) &&
    typeof record.tag === 'string' && typeof record.message === 'string' && Number.isInteger(record.pid);
}

// Newest first by event time; records of one instant keep their arrival order, newest first.
export function mergeRecords(held, incoming, replace = false) {
  let order = replace ? 0 : held.reduce((top, record) => Math.max(top, record.order), 0);
  const fresh = (Array.isArray(incoming) ? incoming : []).filter(validRecord)
    .map(record => ({ ...record, time: Date.parse(record.timestamp) || 0, order: ++order }));
  return [...(replace ? [] : held), ...fresh]
    .sort((a, b) => b.time - a.time || b.order - a.order)
    .slice(0, RECORD_CAP);
}

// Text matches the panel's name, the tag or the message, ignoring case, as the panel's own Logs filter does.
export function filterRecords(records, { panel = '', source = '', priority = 2, text = '' } = {}) {
  const needle = text.trim().toLowerCase();
  return records.filter(record => (!panel || record.entry_id === panel) && (!source || record.source === source) && record.priority >= priority &&
    (!needle || [record.panel, record.tag, record.message].some(value => value.toLowerCase().includes(needle))));
}

export class AllPanels {
  #profiles; #root; #host; #tab = 'settings'; #active = false;
  #view = null; #dirty = false; #saving = false; #result = null;
  #records = []; #subscription = null; #filters = { panel: '', source: '', priority: 2, text: '' };
  // Pause and Clear belong to this view only. The router assigns receipt sequences so Clear
  // covers even records outside the display cap, without comparing different panels' clocks.
  #frozen = null; #epoch = null; #newestSeen = 0; #clearedUpTo = null; #optionsSignature = ''; #edits = 0;
  #entityFilter;
  #$ = id => this.#root.querySelector(`#${id}`);

  // host: hass() and choose(tab), the sidebar's route change for a tab.
  constructor(root, host) {
    this.#root = root;
    this.#host = host;
    this.#entityFilter = new EntityFilter(root, host);
    this.#profiles = new ProfilesLibrary(root,host);
    for (const tab of ALL_TABS) {
      const link = this.#$(`tab-${tab}`);
      link.setAttribute('href', allTabPath(tab));
      link.addEventListener('click', event => this.#follow(event, tab));
    }
    const settingsLink = this.#$('logs-note-link');
    settingsLink.setAttribute('href', allTabPath('settings'));
    settingsLink.addEventListener('click', event => this.#follow(event, 'settings'));
    for (const id of ['log-destination', 'log-host', 'log-port', 'log-also', 'log-app-level', 'log-system-level']) {
      const control = this.#$(id);
      const changed = () => { this.#dirty = true; this.#edits++; this.#result = null; this.render(); };
      control.addEventListener('change', changed);
      control.addEventListener('input', changed);
    }
    this.#$('log-save').addEventListener('click', () => this.#save());
    this.#$('log-filter').addEventListener('input', event => {
      this.#filters.text = String(event?.target?.value ?? this.#$('log-filter').value ?? '');
      this.render();
    });
    this.#$('log-pause').addEventListener('click', () => {
      this.#frozen = this.#frozen ? null : this.#records;
      this.render();
    });
    this.#$('log-clear').addEventListener('click', () => {
      this.#clearedUpTo = this.#newestSeen;
      this.#records = [];
      if (this.#frozen) this.#frozen = [];
      this.render();
    });
    for (const [id, key] of [['log-panel', 'panel'], ['log-source', 'source'], ['log-priority', 'priority']]) {
      this.#$(id).addEventListener('change', event => {
        const value = event?.target?.value ?? this.#$(id).value;
        this.#filters[key] = key === 'priority' ? Number(value) || 2 : value;
        this.render();
      });
    }
  }

  get #messages() { return frontendMessages('allPanels', this.#host.hass()?.language); }
  get tab() { return this.#tab; }
  get records() { return this.#records; }

  #follow(event, tab) {
    if (event?.defaultPrevented || event?.button > 0 || event?.metaKey || event?.ctrlKey || event?.shiftKey || event?.altKey) return;
    event?.preventDefault?.();
    this.#host.choose(tab);
  }

  // The sidebar shows All panels at `tab`; a hidden view holds no subscription.
  show(tab) {
    this.#tab = ALL_TABS.includes(tab) ? tab : 'settings';
    const opening = !this.#active;
    this.#active = true;
    if (opening) this.load();
    this.#syncSubscription();
    this.render();
  }

  hide() {
    this.#active = false;
    this.#entityFilter.hide();
    this.#profiles.hide();
    this.#endSubscription(true);
    this.render();
  }

  // The WebSocket came back: a subscription made with resubscribe:false is gone and its
  // unsubscribe must not be called, because command ids restart per socket.
  reconnected() {
    this.#endSubscription(false);
    this.#entityFilter.reconnected();
    this.#syncSubscription();
    if (this.#active) this.load();
  }

  // The policy, its saved destinations and which panels send logs; refreshed with the panel list.
  async load() {
    const hass = this.#host.hass();
    if (!this.#active || !hass?.callWS) return;
    if (this.#tab === 'profiles') { await this.#profiles.load(); return; }
    try {
      const view = await hass.callWS({ type: 'panel_assistant/fleet_log_policy' });
      if (!this.#active || !view?.policy || !Array.isArray(view.panels)) return;
      this.#view = view;
      if (!this.#dirty && !this.#saving) this.#fillForm(view.policy);
    } catch { /* Keep what is shown; the next refresh asks again. */ }
    this.render();
  }

  #syncSubscription() {
    const hass = this.#host.hass();
    const wanted = this.#active && this.#tab === 'logs' && hass?.connection?.subscribeMessage;
    if (!wanted) { this.#endSubscription(true); return; }
    if (this.#subscription?.connection === hass.connection) return;
    this.#endSubscription(true);
    const subscription = { connection: hass.connection, unsubscribe: null };
    this.#subscription = subscription;
    subscription.unsubscribe = Promise.resolve().then(() => hass.connection.subscribeMessage(event => {
      if (this.#subscription !== subscription || !event) return;
      if (event.kind !== 'backlog' && event.kind !== 'records') return;
      // A router reload starts a new receipt sequence; the old Clear boundary no longer applies.
      const epoch = typeof event.epoch === 'string' ? event.epoch : null;
      if (epoch !== this.#epoch) {
        this.#epoch = epoch;
        this.#newestSeen = 0;
        this.#clearedUpTo = null;
      }
      const fresh = (Array.isArray(event.records) ? event.records : []).filter(validRecord).filter(record => {
        // Older servers without receipt metadata remain readable; never hide their unseen lines.
        if (!epoch || !Number.isSafeInteger(record.sequence) || record.sequence < 1) return true;
        this.#newestSeen = Math.max(this.#newestSeen, record.sequence);
        return this.#clearedUpTo === null || record.sequence > this.#clearedUpTo;
      });
      if (event.kind === 'backlog') this.#records = mergeRecords([], fresh, true);
      else if (event.kind === 'records') this.#records = mergeRecords(this.#records, fresh);
      else return;
      this.render();
    }, { type: 'panel_assistant/fleet_logs' }, { resubscribe: false }));
    subscription.unsubscribe.catch(() => { if (this.#subscription === subscription) this.#subscription = null; });
  }

  #endSubscription(unsubscribe) {
    const subscription = this.#subscription;
    this.#subscription = null;
    if (unsubscribe) subscription?.unsubscribe?.then(end => end()).catch(() => {});
  }

  #fillForm(policy) {
    this.#fillOptions();
    this.#$('log-destination').value = policy.destination;
    this.#$('log-host').value = policy.host ?? '';
    this.#$('log-port').value = String(policy.port ?? 514);
    this.#$('log-also').checked = policy.also_home_assistant === true;
    this.#$('log-app-level').value = String(policy.app_level);
    this.#$('log-system-level').value = String(policy.system_level);
  }

  // Options are rebuilt only when they change, so an open menu survives incoming lines.
  #fillOptions() {
    const messages = this.#messages;
    const signature = JSON.stringify([messages, this.#view?.saved ?? [], this.#view?.panels?.map(panel => [panel.entry_id, panel.title]) ?? []]);
    if (signature === this.#optionsSignature) return;
    this.#optionsSignature = signature;
    const levels = LEVELS.map(level => [String(level), messages[LEVEL_KEYS[level]]]);
    fill(this.#$('log-destination'), [
      ['none', messages.destinationOff], ['home_assistant', messages.destinationHomeAssistant],
      ['udp', messages.destinationUdp], ['tcp', messages.destinationTcp], ['http', messages.destinationHttp],
      ...(this.#view?.saved ?? []).map(sink => [`saved:${sink.did}`, formatFrontendMessage(messages.destinationSaved,
        { endpoint: `${sink.host}:${sink.port}`, protocol: sink.protocol, panel: sink.panel })]),
    ]);
    fill(this.#$('log-app-level'), levels);
    fill(this.#$('log-system-level'), [['0', messages.levelOff], ...levels]);
    fill(this.#$('log-source'), [['', messages.sourceAll], ['app', messages.sourceApp], ['system', messages.sourceSystem]]);
    fill(this.#$('log-priority'), levels);
    this.#$('log-priority').value = String(this.#filters.priority);
    const panels = this.#view?.panels ?? [];
    // A panel removed from Home Assistant leaves the filter, so the view never sticks to it.
    if (this.#filters.panel && !panels.some(panel => panel.entry_id === this.#filters.panel)) this.#filters.panel = '';
    fill(this.#$('log-panel'), [['', messages.allPanels], ...panels.map(panel => [panel.entry_id, panel.title])]);
    this.#$('log-panel').value = this.#filters.panel;
  }

  async #save() {
    const hass = this.#host.hass();
    if (this.#saving || !hass?.callWS) return;
    this.#saving = true;
    const edits = this.#edits;
    this.#result = { kind: 'busy', key: 'saving' };
    this.render();
    const destination = this.#$('log-destination').value;
    const message = {
      type: 'panel_assistant/fleet_log_policy/set', destination,
      app_level: Number(this.#$('log-app-level').value), system_level: Number(this.#$('log-system-level').value),
      also_home_assistant: this.#$('log-also').checked === true,
    };
    if (ENDPOINTS.has(destination)) {
      message.host = this.#$('log-host').value;
      message.port = Number(this.#$('log-port').value) || 514;
    }
    try {
      const view = await hass.callWS(message);
      this.#view = view;
      // An edit made while the save was on its way stays on screen, still unsaved.
      if (this.#edits === edits) {
        this.#dirty = false;
        this.#fillForm(view.policy);
      }
      this.#result = { kind: 'ok', key: 'saved' };
    } catch (error) {
      this.#result = { kind: 'error', key: ERRORS[error?.code] ?? 'errorFailed' };
    } finally {
      this.#saving = false;
    }
    this.render();
  }

  // Why the shown panels send nothing: the policy asks for nothing, or one chosen panel cannot send.
  #note() {
    const panels = this.#view?.panels;
    if (!panels) return null;
    if (this.#view.policy?.destination === 'none') return { key: 'logsOff', settings: true };
    const chosen = panels.find(panel => panel.entry_id === this.#filters.panel);
    if (chosen?.logs === 'not_connected') return { key: 'logsNotConnected', panel: chosen.title };
    if (chosen?.logs === 'not_offered') return { key: 'logsNotOffered', panel: chosen.title };
    if (chosen?.logs === 'off') return { key: 'logsOff', settings: true };
    return null;
  }

  render() {
    const root = this.#root;
    const messages = this.#messages;
    root.querySelector('#all').hidden = !this.#active;
    for (const [id, key] of Object.entries(TEXT)) this.#$(id).textContent = messages[key];
    for (const tab of ALL_TABS) {
      const link = this.#$(`tab-${tab}`);
      if (tab === this.#tab) { link.setAttribute('class', 'active'); link.setAttribute('aria-current', 'page'); }
      else { link.removeAttribute('class'); link.removeAttribute('aria-current'); }
    }
    this.#$('all-settings').hidden = this.#tab !== 'settings';
    this.#$('all-logs').hidden = this.#tab !== 'logs';
    if (this.#active && this.#tab === 'entities') this.#entityFilter.show();
    else this.#entityFilter.hide();
    if (this.#active && this.#tab === 'profiles') this.#profiles.show(); else this.#profiles.hide();
    if (!this.#active) return;
    // Rebuilding options keeps each select's value (fill), and follows the user's language.
    this.#fillOptions();
    const destination = this.#$('log-destination').value;
    this.#$('row-host').hidden = !ENDPOINTS.has(destination);
    this.#$('row-port').hidden = !ENDPOINTS.has(destination);
    this.#$('row-also').hidden = !ENDPOINTS.has(destination) && !destination.startsWith('saved:');
    this.#$('log-save').disabled = this.#saving;
    const result = this.#$('log-result');
    result.textContent = this.#result ? messages[this.#result.key] : '';
    if (this.#result) result.setAttribute('data-kind', this.#result.kind); else result.removeAttribute('data-kind');
    const note = this.#note();
    this.#$('logs-note').hidden = !note;
    this.#$('logs-note-text').textContent = note ? formatFrontendMessage(messages[note.key], { panel: note.panel ?? '' }) : '';
    this.#$('logs-note-link').hidden = !note?.settings;
    const pause = this.#$('log-pause');
    pause.textContent = this.#frozen ? messages.resume : messages.pause;
    if (this.#frozen) pause.setAttribute('class', 'pbtn on'); else pause.setAttribute('class', 'pbtn');
    pause.setAttribute('aria-pressed', String(Boolean(this.#frozen)));
    this.#$('log-filter').setAttribute('placeholder', messages.filterText);
    this.#$('log-filter').setAttribute('aria-label', messages.filterText);
    const shown = filterRecords(this.#frozen ?? this.#records, this.#filters).slice(0, ROW_LIMIT);
    const list = this.#$('log-list');
    list.replaceChildren();
    for (const record of shown) {
      const line = document.createElement('div');
      line.setAttribute('class', `lg-line lg-${LETTERS[record.priority]}`);
      const parts = [
        ['lg-meta', eventTime(record.timestamp)], ['lg-panel', record.panel],
        ['lg-meta', `${record.source} ${LETTERS[record.priority]}/${record.tag}(${record.pid})`], ['lg-msg', record.message],
      ];
      for (const [kind, text] of parts) {
        const part = document.createElement('span');
        part.setAttribute('class', kind);
        part.textContent = text;
        line.append(part);
      }
      list.append(line);
    }
    list.hidden = shown.length === 0;
    this.#$('logs-empty').hidden = shown.length !== 0;
  }
}
