// The All panels Logs tab: the lines panels send over report_log, newest first, with its filters, Follow, Pause and
// Clear. Which panels can send comes from the fleet log policy the page reads (`view`).
import { fill } from './dom-build.mjs';
import { keyedRows, setAttr, setHidden, setText } from './dom-update.mjs';
import { formatFrontendMessage } from './frontend-localization.mjs';

// Panel Assistant keeps at most 500 records a panel; the view keeps what a fleet of ten holds.
export const RECORD_CAP = 5000;
// Rows drawn at once after filtering, newest first.
const ROW_LIMIT = 1000;
// Within this many pixels of the top, the newest line is in view and Follow resumes, as on the panel's own page.
const NEWEST_SLACK = 40;
const LEVELS = [2, 3, 4, 5, 6, 7];
const LETTERS = { 2: 'V', 3: 'D', 4: 'I', 5: 'W', 6: 'E', 7: 'F' };
const LEVEL_KEYS = { 2: 'levelVerbose', 3: 'levelDebug', 4: 'levelInfo', 5: 'levelWarning', 6: 'levelError', 7: 'levelFatal' };

export const LOGS_CSS = `/* Follow holds the reading position itself, measured from the rows' offsets within the list. */
  .all .logview{position:relative;overflow-anchor:none}`;

export const LOGS_MARKUP = `<div id="all-logs" hidden>
    <span id="logs-live" class="ov-live" role="status"></span>
    <p id="logs-note" class="notice" hidden><span id="logs-note-text" class="notice-text"></span> <span class="notice-action"><a id="logs-note-link"></a></span></p>
    <section class="card"><h2 id="logs-title"></h2>
      <div class="log-toolbar log-toolbar-even">
        <label class="log-source"><span id="label-filter-panel" class="muted"></span><select id="log-panel"></select></label>
        <label class="log-source"><span id="label-filter-source" class="muted"></span><select id="log-source"></select></label>
        <label class="log-source"><span id="label-filter-priority" class="muted"></span><select id="log-priority"></select></label>
        <input id="log-filter" class="log-filter" type="search" autocomplete="off" spellcheck="false">
        <span class="log-actions"><label class="log-follow"><input id="log-follow" type="checkbox"><span id="label-follow"></span></label><button id="log-pause" class="pbtn" type="button"></button><button id="log-clear" class="pbtn" type="button"></button></span>
      </div>
      <div id="log-list" class="logview" role="log" tabindex="0" aria-labelledby="logs-title"></div>
      <p id="logs-empty" class="muted" hidden></p>
      <p id="logs-hint" class="note note-measure"></p>
    </section>
  </div>`;

// The tab's fixed texts, by element id.
export const LOGS_TEXT = {
  'logs-title': 'tabLogs', 'logs-note-link': 'openSettings',
  'label-filter-panel': 'filterPanel', 'label-filter-source': 'filterSource', 'label-filter-priority': 'filterPriority',
  'logs-hint': 'logsHint', 'log-clear': 'clear', 'label-follow': 'follow',
};

export const levelOptions = messages => LEVELS.map(level => [String(level), messages[LEVEL_KEYS[level]]]);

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
function mergeRecords(held, incoming, replace = false) {
  let order = replace ? 0 : held.reduce((top, record) => Math.max(top, record.order), 0);
  const fresh = (Array.isArray(incoming) ? incoming : []).filter(validRecord)
    .map(record => ({ ...record, time: Date.parse(record.timestamp) || 0, order: ++order }));
  return [...(replace ? [] : held), ...fresh]
    .sort((a, b) => b.time - a.time || b.order - a.order)
    .slice(0, RECORD_CAP);
}

// The panel's WebView console messages: their own tag, or Chromium's console line from older apps.
function isConsole(record) {
  return record.source === 'app' && (record.tag === 'webview/console' || (record.tag === 'chromium' && record.message.startsWith('[INFO:CONSOLE')));
}

function sourceMatches(record, source) {
  if (!source) return true;
  if (source === 'console') return isConsole(record);
  return record.source === source && !(source === 'app' && isConsole(record));
}

// Text matches the panel's name, the tag or the message, ignoring case.
function filterRecords(records, { panel = '', source = '', priority = 2, text = '' } = {}) {
  const needle = text.trim().toLowerCase();
  return records.filter(record => (!panel || record.entry_id === panel) && sourceMatches(record, source) && record.priority >= priority &&
    (!needle || [record.panel, record.tag, record.message].some(value => value.toLowerCase().includes(needle))));
}

function firstInView(list) {
  const top = list.scrollTop;
  for (const row of list.children) if (row.offsetTop + row.offsetHeight > top) return { row, offset: row.offsetTop - top };
  return null;
}

export class LogsView {
  #root; #host;
  #records = []; #subscription = null; #failed = false; #filters = { panel: '', source: '', priority: 2, text: '' };
  // Pause and Clear belong to this view only. The router assigns receipt sequences so Clear
  // covers even records outside the display cap, without comparing different panels' clocks.
  // Follow keeps the newest line in view; scrolling away turns it off and holds the line being read.
  // #placed is where the view last put the list itself, so that scroll is not read as the user's.
  #following = true; #placed = null; #awaitedPanel = null;
  #frozen = null; #epoch = null; #newestSeen = 0; #clearedUpTo = null; #optionsSignature = '';
  #$ = id => this.#root.querySelector(`#${id}`);

  // host: hass() and render(), which draws the whole page.
  constructor(root, host) {
    this.#root = root;
    this.#host = host;
    this.#$('log-filter').addEventListener('input', event => {
      this.#filters.text = String(event?.target?.value ?? this.#$('log-filter').value ?? '');
      this.#host.render();
    });
    const follow = this.#$('log-follow');
    follow.checked = true;
    follow.addEventListener('change', () => {
      this.#following = follow.checked === true;
      if (this.#following) this.#place(0);
    });
    this.#$('log-list').addEventListener('scroll', () => {
      const top = this.#$('log-list').scrollTop;
      // The view's own move is skipped once; the reader's next scroll counts again.
      const placed = this.#placed;
      this.#placed = null;
      if (top === placed) return;
      const atNewest = top < NEWEST_SLACK;
      if (atNewest === this.#following) return;
      this.#following = atNewest;
      follow.checked = atNewest;
    });
    this.#$('log-pause').addEventListener('click', () => {
      this.#frozen = this.#frozen ? null : this.#records;
      this.#host.render();
    });
    this.#$('log-clear').addEventListener('click', () => {
      this.#clearedUpTo = this.#newestSeen;
      this.#records = [];
      if (this.#frozen) this.#frozen = [];
      this.#host.render();
    });
    for (const [id, key] of [['log-panel', 'panel'], ['log-source', 'source'], ['log-priority', 'priority']]) {
      this.#$(id).addEventListener('change', event => {
        const value = event?.target?.value ?? this.#$(id).value;
        this.#filters[key] = key === 'priority' ? Number(value) || 2 : value;
        this.#host.render();
      });
    }
  }

  // The Logs tab's Panel filter, chosen for a link to one panel's logs; a panel Home Assistant
  // does not list falls back to All panels once the list is read.
  // A panel named by a link stays chosen until a roster asked for after the link can say whether it exists.
  choosePanel(entryId) {
    this.#filters.panel = entryId;
    this.#awaitedPanel = entryId;
    this.#optionsSignature = '';
  }
  // A roster is asked for now; the function returned is run when it arrives.
  rosterAsked() {
    const asked = this.#awaitedPanel;
    return () => { if (asked !== null && asked === this.#awaitedPanel) { this.#awaitedPanel = null; this.#optionsSignature = ''; } };
  }

  // Lines are received only while the Logs tab is shown.
  sync(shown) {
    const hass = this.#host.hass();
    const wanted = shown && hass?.connection?.subscribeMessage;
    if (!wanted) { this.#end(true); return; }
    if (this.#subscription?.connection === hass.connection) return;
    this.#end(true);
    // A request made while Home Assistant is away is sent when it is back, beside the one the reconnect makes.
    if (hass.connection.connected === false) return;
    const subscription = { connection: hass.connection, unsubscribe: null, read: false };
    this.#subscription = subscription;
    subscription.unsubscribe = Promise.resolve().then(() => hass.connection.subscribeMessage(event => {
      if (this.#subscription !== subscription || !event) return;
      // Something else on the page ended it by its number (see subscription_end.py).
      if (event.kind === 'ended') { this.#end(false); this.sync(true); return; }
      if (event.kind !== 'backlog' && event.kind !== 'records') return;
      // A router reload starts a new receipt sequence; the old Clear boundary no longer applies.
      this.#failed = false;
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
      if (event.kind === 'backlog') { subscription.read = true; this.#records = mergeRecords([], fresh, true); }
      else if (event.kind === 'records') this.#records = mergeRecords(this.#records, fresh);
      else return;
      this.#host.render();
    }, { type: 'panel_assistant/fleet_logs' }, { resubscribe: false }));
    subscription.unsubscribe.catch(() => {
      if (this.#subscription !== subscription) return;
      this.#subscription = null;
      this.#failed = true;
      this.#host.render();
    });
  }

  // The old socket took its subscription with it.
  lost() { this.#end(false); }
  #end(unsubscribe) {
    const subscription = this.#subscription;
    this.#subscription = null;
    if (unsubscribe) subscription?.unsubscribe?.then(end => end()).catch(() => {});
  }

  // Why the shown panels send nothing: the policy asks for nothing, or one chosen panel cannot send.
  #note(view) {
    const panels = view?.panels;
    if (!panels) return null;
    if (view.policy?.destination === 'none') return { key: 'logsOff', settings: true };
    const chosen = panels.find(panel => panel.entry_id === this.#filters.panel);
    if (chosen?.logs === 'not_connected') return { key: 'logsNotConnected', panel: chosen.title };
    if (chosen?.logs === 'not_offered') return { key: 'logsNotOffered', panel: chosen.title };
    if (chosen?.logs === 'off') return { key: 'logsOff', settings: true };
    return null;
  }

  // Options are rebuilt only when they change, so an open menu survives incoming lines.
  #fillOptions(messages, view) {
    const signature = JSON.stringify([messages, view?.panels?.map(panel => [panel.entry_id, panel.title]) ?? []]);
    if (signature === this.#optionsSignature) return;
    this.#optionsSignature = signature;
    fill(this.#$('log-source'), [['', messages.sourceAll], ['app', messages.sourceApp], ['system', messages.sourceSystem], ['console', messages.sourceConsole]]);
    fill(this.#$('log-priority'), levelOptions(messages));
    this.#$('log-priority').value = String(this.#filters.priority);
    const panels = view?.panels ?? [];
    // A panel removed from Home Assistant leaves the filter, so the view never sticks to it.
    if (view && this.#filters.panel && this.#filters.panel !== this.#awaitedPanel
      && !panels.some(panel => panel.entry_id === this.#filters.panel)) this.#filters.panel = '';
    fill(this.#$('log-panel'), [['', messages.allPanels], ...panels.map(panel => [panel.entry_id, panel.title])]);
    this.#$('log-panel').value = this.#filters.panel;
  }

  render(messages, view) {
    this.#fillOptions(messages, view);
    const note = this.#note(view);
    setHidden(this.#$('logs-note'), !note);
    setText(this.#$('logs-note-text'), note ? formatFrontendMessage(messages[note.key], { panel: note.panel ?? '' }) : '');
    setHidden(this.#$('logs-note-link'), !note?.settings);
    const pause = this.#$('log-pause');
    setText(pause, this.#frozen ? messages.resume : messages.pause);
    setAttr(pause, 'class', this.#frozen ? 'pbtn on' : 'pbtn');
    setAttr(this.#$('log-filter'), 'placeholder', messages.filterText);
    setAttr(this.#$('log-filter'), 'aria-label', messages.filterText);
    const records = this.#frozen ?? this.#records;
    const shown = filterRecords(records, this.#filters).slice(0, ROW_LIMIT);
    // That there are no lines is announced only once they have been read.
    const empty = this.#subscription?.read && !records.length;
    setText(this.#$('logs-live'), note ? this.#$('logs-note-text').textContent : empty ? messages.logsEmpty : '');
    const list = this.#$('log-list');
    // Not following: the first row in view keeps its place on screen as lines arrive above it.
    const anchor = this.#following ? null : firstInView(list);
    // A held record keeps its line; only new records add lines.
    keyedRows(list, shown, record => record, () => '', record => {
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
      return line;
    });
    setHidden(list, shown.length === 0);
    setHidden(this.#$('logs-empty'), shown.length !== 0);
    setText(this.#$('logs-empty'), this.#failed ? messages.logsFailed : messages.logsEmpty);
    if (this.#following) this.#place(0);
    else if (anchor && Array.from(list.children).includes(anchor.row)) this.#place(anchor.row.offsetTop - anchor.offset);
  }

  #place(top) {
    const list = this.#$('log-list');
    if (list.scrollTop === top) return;
    this.#placed = top;
    list.scrollTop = top;
    // The browser may clamp the position; its scroll event, when it comes later, reports what it kept.
    if (this.#placed !== null) this.#placed = list.scrollTop;
  }
}
