import { frontendMessages, formatFrontendMessage, formatFrontendPlural } from './frontend-localization.mjs';
import { keyedRows, setAttr, setDisabled, setHidden, setText } from './dom-update.mjs';
import { cardSizeMemory } from './card-size-memory.mjs';

const PREFIX = 'panel_assistant/entity_filter/document/';
const PAGE_SIZE = 100;
const FINDINGS_SIZE = 50;
// The cards an open finding set shows at once; the server's CARDS_PAGE.
const FINDING_CARDS = 50;
const RETIRED_SIZE = 50;
const MODES = ['automatic', 'pinned', 'excluded'];
const REGISTRATION = { registered: 'registrationRegistered', missing: 'registrationMissing', replaced: 'registrationReplaced', unavailable: 'statusUnavailable' };
const INACTIVE_REASONS = { panel_conflict: 'inactivePanelConflict', previously_served: 'inactivePreviouslyServed', unverified_import: 'inactiveUnverifiedImport' };
const ENTITY_ID = /^[a-z0-9_]+\.[a-z0-9_]+$/;
const PROOF = /^[a-f0-9]{64}$/;
const INCARNATION = /^[a-f0-9]{32}$/;
const ERRORS = {
  invalid_entity_id: 'invalidEntity', invalid_edit: 'invalidEdit', result_limit: 'invalidEdit',
  conflict: 'conflict', stale_revision: 'conflict', snapshot_changed: 'snapshotChanged',
  stale_incarnation: 'staleIncarnation', unknown_dashboard: 'unknownDashboard', not_found: 'unknownDashboard',
  unknown_entity: 'unknownEntity', exclusion_confirmation_required: 'confirmationRequired',
  finding_not_found: 'findingChanged', finding_not_acceptable: 'findingNotAcceptable',
  acceptance_confirmation_required: 'findingConfirmationRequired',
  retired_not_found: 'retiredNotFound', retirement_pending: 'retirementPending', invalid_document: 'retiredInvalid',
  removal_pending: 'retiredRemovalPending',
  inactive_exclusion_not_found: 'inactiveChanged', inactive_confirmation_required: 'inactiveConfirmationRequired',
  analysis_unavailable: 'unavailable', storage_error: 'storageError', unauthorized: 'unauthorized',
};

// The dashboard every section depends on comes first, then the entity list; the longer explanation and
// diagnostic sections are folded away in a card grid below it. The entity card is drawn from the first paint,
// empty until a dashboard's entities arrive, and holds the height it last had (card-size-memory.mjs; bump the
// epoch when the card's markup changes what a remembered height means).
export const ENTITY_FILTER_MARKUP = `<div id="all-entities" hidden data-card-size-page="pa-entity-filter" data-card-size-epoch="1">
  <div class="profile-toolbar profile-toolbar-start profile-toolbar-compact">
    <div class="profile-pickers"><label for="ef-dashboard"><span id="ef-dashboard-label"></span></label><select id="ef-dashboard"></select></div>
    <div class="profile-actions"><div class="profile-action-group"><button class="pbtn" id="ef-reload" type="button"></button></div></div>
    <span class="profile-toolbar-status"><span id="ef-status" role="status" aria-live="polite"></span> <span id="ef-live-status" role="status" aria-live="polite"></span></span>
  </div>
  <details class="disclosure disclosure-line" id="ef-about"><summary><span class="pill" id="ef-preview-label"></span><span class="muted" id="ef-title"></span><span id="ef-about-label"></span></summary><p id="ef-notice" class="note"></p></details>
  <details class="card" id="ef-entities-card" data-layout-key="entities"><summary id="ef-entities-title"></summary>
    <div class="field-bar"><label for="ef-search"><span id="ef-search-label"></span></label><input id="ef-search" type="search" autocomplete="off" spellcheck="false"><label for="ef-add-id"><span id="ef-add-label"></span></label><input id="ef-add-id" type="text" autocomplete="off" spellcheck="false" maxlength="255"><button class="pbtn" id="ef-add" type="button"></button></div>
    <p id="ef-entities-help" class="note note-measure"></p>
    <div class="entity-bulk"><button class="pbtn" id="ef-bulk-pinned" type="button" data-bulk="pinned"></button><button class="pbtn" id="ef-bulk-automatic" type="button" data-bulk="automatic"></button><button class="pbtn" id="ef-bulk-excluded" type="button" data-bulk="excluded"></button><span class="muted" id="ef-selected" role="status" aria-live="polite"></span></div>
    <div class="tablewrap"><table class="entity-table"><thead><tr><th class="col-select"><input type="checkbox" id="ef-select-page"></th><th class="col-entity"><button type="button" id="ef-sort-entity_id" data-sort="entity_id"><span id="ef-col-entity"></span></button></th><th class="col-access"><button type="button" id="ef-sort-changes" data-sort="changes"><span id="ef-col-changes"></span> <small id="ef-col-changes-period"></small></button></th><th class="col-rate"><button type="button" id="ef-sort-bytes" data-sort="bytes"><span id="ef-col-bytes"></span> <small id="ef-col-bytes-period"></small></button></th><th class="col-reason" id="ef-col-reason"></th><th class="col-last" id="ef-col-last"></th><th class="col-override" id="ef-col-mode"></th></tr></thead><tbody id="ef-entities"></tbody></table></div>
    <p class="muted" id="ef-no-entities"></p>
    <p class="note note-measure" id="ef-volume-note"></p>
    <div class="frow frow-action"><p id="ef-page" class="flabel muted"></p><div class="fctl"><button class="pbtn" id="ef-previous" type="button"></button><button class="pbtn" id="ef-next" type="button"></button></div></div>
  </details>
  <div class="card-grid">
  <details class="card" id="ef-discovery"><summary id="ef-discovery-title"></summary>
    <p class="note note-measure" id="ef-discovery-help"></p>
    <p class="note" id="ef-discovery-server"></p><p class="note" id="ef-discovery-panel"></p><p class="note" id="ef-discovery-browser"></p>
  </details>
  <details class="card" id="ef-findings-card"><summary><span id="ef-findings-title"></span><span class="pill" id="ef-findings-count"></span></summary>
    <p id="ef-findings-help" class="note note-measure"></p>
    <p id="ef-findings-learned" class="note note-measure"></p>
    <div id="ef-findings" class="finding-sets"></div>
    <p id="ef-no-findings" class="note note-measure"></p>
    <div id="ef-findings-dismissed" class="row-grid"></div>
  </details>
  <details class="card" id="ef-retired-card"><summary id="ef-retired-title"></summary>
    <div class="frow frow-action"><p class="flabel note" id="ef-retired-help"></p><div class="fctl"><button class="pbtn" id="ef-retired-load" type="button"></button></div></div>
    <p class="muted" id="ef-retired-status" role="status" aria-live="polite"></p>
    <div id="ef-retired-items" class="row-grid"></div>
    <p class="muted" id="ef-retired-empty"></p>
    <div class="frow frow-action"><p class="flabel muted" id="ef-retired-page"></p><div class="fctl"><button class="pbtn" id="ef-retired-previous" type="button"></button><button class="pbtn" id="ef-retired-next" type="button"></button></div></div>
    <div id="ef-retired-preview" hidden>
      <p class="note" id="ef-retired-identity"></p><p class="muted" id="ef-retired-counts"></p>
      <div id="ef-retired-pins" class="row-grid"></div><p class="muted" id="ef-retired-no-pins"></p>
      <div class="frow frow-action"><p class="flabel muted" id="ef-retired-pins-page"></p><div class="fctl"><button class="pbtn" id="ef-retired-pins-previous" type="button"></button><button class="pbtn" id="ef-retired-pins-next" type="button"></button></div></div>
      <div class="frow frow-action"><p class="flabel note" id="ef-retired-target"></p><div class="fctl"><button class="pbtn" id="ef-retired-adopt" type="button"></button></div></div>
      <div class="frow frow-action"><p class="flabel note" id="ef-retired-remove-help"></p><div class="fctl"><button class="pbtn" id="ef-retired-remove" type="button"></button></div></div>
    </div>
  </details>
  <details class="card" id="ef-detail"><summary id="ef-detail-title"></summary>
    <p class="note" id="ef-dashboard-title"></p>
    <p class="note" id="ef-document-key"></p><p class="note" id="ef-registration"></p>
    <p class="note" id="ef-summary"></p>
    <div class="frow frow-action"><p class="flabel note" id="ef-observed-count"></p><div class="fctl"><button class="pbtn" id="ef-clear-observed" type="button"></button></div></div><p class="note" id="ef-report-day"></p>
    <p class="note" id="ef-last-change"></p>
    <p class="note" id="ef-coverage"></p><p class="note" id="ef-panel-convergence"></p>
    <p class="note" id="ef-analyzed"></p>
  </details>
  </div>
</div>`;

// Storage is a convenience: when it throws, the defaults apply to this view.
const OPEN_KEY = 'panel_assistant.entity_filter.open';
const OPEN_DEFAULTS = { 'ef-about': false, 'ef-entities-card': true, 'ef-discovery': true, 'ef-findings-card': true, 'ef-retired-card': false, 'ef-detail': false };
const TEXT = {
  'ef-preview-label': 'prototype', 'ef-notice': 'notice', 'ef-title': 'title', 'ef-dashboard-label': 'dashboard',
  'ef-reload': 'reload', 'ef-findings-title': 'findings', 'ef-findings-help': 'findingsHelp',
  'ef-no-findings': 'noFindings', 'ef-entities-title': 'entities', 'ef-search-label': 'search',
  'ef-add-label': 'entityId', 'ef-add': 'addPin', 'ef-entities-help': 'entitiesHelp',
  'ef-no-entities': 'noEntities', 'ef-previous': 'previous', 'ef-next': 'next', 'ef-about-label': 'about',
  'ef-detail-title': 'details',
  'ef-discovery-title': 'discoveryTitle', 'ef-discovery-help': 'discoveryHelp',
  'ef-retired-title': 'retiredTitle', 'ef-retired-help': 'retiredHelp', 'ef-retired-load': 'retiredLoad',
  'ef-retired-empty': 'retiredEmpty', 'ef-retired-previous': 'previous', 'ef-retired-next': 'next',
  'ef-retired-pins-previous': 'previous', 'ef-retired-pins-next': 'next', 'ef-retired-no-pins': 'retiredNoPins',
  'ef-retired-adopt': 'retiredAdopt', 'ef-retired-remove': 'retiredRemove', 'ef-retired-remove-help': 'retiredRemoveHelp',
  'ef-clear-observed': 'clearObserved',
  'ef-bulk-pinned': 'bulkPin', 'ef-bulk-automatic': 'bulkAutomatic', 'ef-bulk-excluded': 'bulkExclude',
  'ef-col-entity': 'columnEntity', 'ef-col-changes': 'columnChanges',
  'ef-col-changes-period': 'columnPeriod', 'ef-col-bytes': 'columnBytes', 'ef-col-bytes-period': 'columnPeriod',
  'ef-col-reason': 'columnReason', 'ef-col-last': 'columnLastRead', 'ef-col-mode': 'columnMode',
};
const SORTS = ['entity_id', 'changes', 'bytes'];
const VOLUME_KEYS = ['changes_1h', 'changes_24h', 'bytes_1h', 'bytes_24h'];
const validVolume = volume => volume === undefined || (volume && typeof volume.recorded === 'boolean'
  && VOLUME_KEYS.every(key => integer(volume[key]) && typeof volume[key + '_rank'] === 'number'
    && volume[key + '_rank'] >= 0 && volume[key + '_rank'] <= 1));
// Sizes as the panel's Entities page writes them.
const displayBytes = value => value >= 1073741824 ? `${(value / 1073741824).toFixed(1)} GB`
  : value >= 1048576 ? `${(value / 1048576).toFixed(1)} MB` : value >= 1024 ? `${(value / 1024).toFixed(1)} KB` : `${value} B`;
// A third of the listed entities in each colour, as on the panel: low, middle and high traffic.
const rankClass = rank => `metric-rank rank-${rank <= 1 / 3 ? 'low' : rank <= 2 / 3 ? 'mid' : 'high'}`;
const withoutVolume = ({ volume, ...facts }) => facts;
const node = (tag, text, className) => {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.setAttribute('class', className);
  return element;
};
// A line of facts: each "·"-separated fact stays whole and carries its separator in front, so a wrapped
// line neither starts nor ends with a separator (the shared .fact-line rules clip a line's first one).
const factLine = text => {
  const line = node('small', undefined, 'fact-line');
  const run = node('span', undefined, 'fact-run');
  for (const part of String(text ?? '').split(' · ')) {
    const fact = node('span', undefined, 'fact');
    fact.append(node('span', '·', 'fact-sep'), node('span', part));
    run.append(fact);
  }
  line.append(run);
  return line;
};
const integer = value => Number.isSafeInteger(value) && value >= 0;
const validPage = (page, offset, limit) => page && Array.isArray(page.items) && integer(page.total)
  && page.items.length === Math.min(limit, Math.max(0, page.total - offset))
  && page.next_offset === (offset + limit < page.total ? offset + limit : null);
const modeOf = row => row.excluded ? 'excluded' : row.pinned ? 'pinned' : 'automatic';
const findingIdentity = finding => typeof finding.id === 'string' && PROOF.test(finding.id)
  && ['present', 'acknowledged', 'accepted', 'acceptance_stale'].every(key => typeof finding[key] === 'boolean');
// Set keys from entity_filter_finding_sets.py and their title message; each has a "...Help" sentence.
const FINDING_SET_TEXT = { dashboard: 'findingSetDashboard', area_rule: 'findingSetAreaRule', broad: 'findingSetBroad',
  expression: 'findingSetExpression', template: 'findingSetTemplate', other: 'findingSetOther' };
// Analyzer reasons with a plain wording; any other reason shows as the analyzer wrote it.
const FINDING_REASON = {
  'area has no static id': 'findingReasonArea', 'exclusion cannot be proven exact': 'findingReasonExclusion',
  'no structural bound': 'findingReasonNoBound', 'dynamic target': 'findingReasonTarget',
  'missing include': 'findingReasonNoInclude', 'invalid entity-list template': 'findingReasonInvalidList',
  'runtime expression': 'findingReasonExpression', 'entity-list template exceeded render budget': 'findingReasonTimeout',
  'template reads all states': 'findingReasonAllStates', 'entity-list template could not render': 'findingReasonTemplateError',
};
// A server not yet restarted on this version sends no sets: the card says so rather than guessing. A set
// carries a page of its cards only when this view asked for it (an open set).
const validCards = cards => cards === null || (cards && Array.isArray(cards.items) && integer(cards.total)
  && (cards.next_offset === null || integer(cards.next_offset)) && cards.items.every(card => card
    && typeof card.view === 'string' && typeof card.card === 'string' && Array.isArray(card.findings) && card.findings.length > 0));
const findingSetsOf = reply => {
  const value = reply?.finding_sets;
  return value && integer(value.learned) && Array.isArray(value.sets) && value.sets.every(set => set
    && typeof set.set === 'string' && typeof set.dismissed === 'boolean' && integer(set.cards_total) && integer(set.decided)
    && validCards(set.cards))
    ? value : null;
};
const cardsOf = set => set.cards?.items ?? [];
const canAccept = (finding, doc) => finding.present && finding.type === 'broad_selector'
  && integer(finding.size) && !finding.accepted && doc.analysis_available === true && !doc.unavailable
  && typeof finding.acceptance_confirmation === 'string' && PROOF.test(finding.acceptance_confirmation);
const validDate = value => typeof value === 'string' && Number.isFinite(Date.parse(value));
const clearObservedSelection = reply => {
  const doc = reply?.document;
  const confirmation = reply?.clear_observed_confirmation;
  return doc && typeof doc.incarnation === 'string' && INCARNATION.test(doc.incarnation)
    && integer(doc.edit_revision) && integer(doc.revision) && integer(doc.audit_generation)
    && integer(doc.counts?.observed) && confirmation && typeof confirmation.snapshot === 'string'
    && PROOF.test(confirmation.snapshot) && integer(confirmation.count) && confirmation.count === doc.counts.observed;
};
const canClearObserved = reply => clearObservedSelection(reply) && reply.clear_observed_confirmation.count > 0
  && integer(reply.document.edit_revision + 1) && integer(reply.document.audit_generation + 1);
const inactiveDetails = row => row.inactive_exclusion && typeof row.inactive_exclusion.reason === 'string'
  && Object.hasOwn(INACTIVE_REASONS, row.inactive_exclusion.reason) && validDate(row.inactive_exclusion.at);
const canActivate = row => !row.excluded && inactiveDetails(row)
  && typeof row.inactive_exclusion.snapshot === 'string' && PROOF.test(row.inactive_exclusion.snapshot)
  && (!row.static || (typeof row.exclusion_confirmation === 'string' && PROOF.test(row.exclusion_confirmation)));
const retiredIdentity = row => row && typeof row.dashboard === 'string' && /^[a-z0-9_-]{1,256}$/.test(row.dashboard)
  && typeof row.identity === 'string' && Boolean(row.identity) && typeof row.incarnation === 'string'
  && INCARNATION.test(row.incarnation) && validDate(row.retired_at);
const retiredLocator = row => retiredIdentity(row) && (row.removal === undefined || (row.removal
  && typeof row.removal.snapshot === 'string' && PROOF.test(row.removal.snapshot)
  && typeof row.removal.actor === 'string' && Boolean(row.removal.actor) && validDate(row.removal.at)));

// Every edit persists one intent. Neither a stored choice nor a read snapshot is panel-serving evidence.
export class EntityFilter {
  #root; #host; #active = false; #dashboards = []; #dashboard = ''; #doc = null;
  #busy = false; #writeRequest = null; #needsReload = false; #result = null; #query = '';
  #offset = 0; #findingsOffset = 0; #generation = 0;
  #subscription = null; #connection; #socketEpoch = 0; #dirty = false;
  #selected = new Map(); #sort = 'entity_id'; #descending = false;
  #retired = null; #archive = null; #retiredOffset = 0; #pinsOffset = 0; #retiredResult = null;
  // Open sets and the offset of the page of cards each shows.
  #setPages = new Map();
  #memory = null;
  // The document whose drawn card height was last handed to the memory; null when the card must settle again.
  #settled = null;
  // The read generation in which a server not yet restarted on this version refused the set keys; it is read
  // without them until a new generation (shown again, reconnected, another connection) asks again.
  #setsRefusedBy = null;
  #$ = id => this.#root.querySelector(`#${id}`);
  get #messages() { return frontendMessages('entityFilter', this.#host.hass()?.language); }
  #text(key, values = {}) { return formatFrontendMessage(this.#messages[key], values); }

  // One line per place entities are found: the saved configuration, panel reports and browsers.
  #discoveryFacts(discovery, messages) {
    const when = value => validDate(value) ? new Date(value).toLocaleString() : null;
    const server = discovery?.server, facts = {};
    const checked = when(server?.read_at) ?? when(server?.analyzed_at);
    facts['ef-discovery-server'] = checked && integer(server.static)
      ? this.#text('discoveryServer', { time: checked, count: server.static })
      : messages.discoveryServerNever;
    for (const [observer, key] of [['panel', 'discoveryPanel'], ['browser', 'discoveryBrowser']]) {
      const row = discovery?.[observer], last = when(row?.last);
      facts['ef-discovery-' + observer] = last && integer(row.ids) && row.ids > 0 && integer(row.outside)
        ? this.#text(key, { count: row.ids, time: last, outside: row.outside, added: integer(row.added) ? row.added : 0 })
        : messages[key + 'None'];
    }
    return facts;
  }
  #current(generation, dashboard = this.#dashboard) {
    return this.#active && generation === this.#generation && dashboard === this.#dashboard
      && this.#connection === this.#host.hass()?.connection && this.#host.hass()?.user?.is_admin !== false;
  }

  constructor(root, host) {
    this.#root = root;
    this.#host = host;
    this.#$('ef-dashboard').addEventListener('change', event => {
      if (this.#busy || this.#needsReload) { this.#$('ef-dashboard').value = this.#dashboard; return; }
      this.#open(event.target.value);
    });
    this.#$('ef-reload').addEventListener('click', () => {
      if (!this.#active || this.#busy) return;
      this.#endSubscription(true);
      this.#load();
      this.#syncSubscription();
    });
    this.#$('ef-search').addEventListener('input', event => {
      this.#query = event.target.value;
      // A filtered list is not the card's height to remember; the card settles again once the search is empty.
      this.#settled = null;
      if (this.#query) this.#memory?.invalidate();
      if (this.#active) this.#renderEntities();
    });
    this.#$('ef-add').addEventListener('click', () => this.#addPin());
    for (const mode of MODES) this.#$('ef-bulk-' + mode).addEventListener('click', () => this.#bulk(mode));
    this.#$('ef-select-page').addEventListener('change', event => {
      for (const item of this.#shown()) {
        if (event.target.checked) this.#selected.set(item.entity_id, item); else this.#selected.delete(item.entity_id);
      }
      this.#renderEntities();
    });
    for (const sort of SORTS) this.#$('ef-sort-' + sort).addEventListener('click', () => this.#sortBy(sort));
    const clearObserved = this.#$('ef-clear-observed');
    clearObserved.addEventListener('click', () => this.#clearObserved(clearObserved));
    this.#$('ef-add-id').addEventListener('keydown', event => {
      if (event.key === 'Enter') { event.preventDefault(); this.#addPin(); }
    });
    this.#$('ef-previous').addEventListener('click', () => this.#page(Math.max(0, this.#offset - PAGE_SIZE), this.#findingsOffset));
    this.#$('ef-next').addEventListener('click', () => {
      if (this.#doc?.entities.next_offset !== null) this.#page(this.#doc?.entities.next_offset, this.#findingsOffset);
    });
    this.#$('ef-retired-load').addEventListener('click', () => this.#readRetired(null, 0, true));
    this.#$('ef-retired-previous').addEventListener('click', () => this.#readRetired(null, Math.max(0, this.#retiredOffset - RETIRED_SIZE)));
    this.#$('ef-retired-next').addEventListener('click', () => this.#readRetired(null, this.#retired?.retired.next_offset));
    this.#$('ef-retired-pins-previous').addEventListener('click', () => {
      if (this.#archive) this.#readRetired(this.#archive.document, Math.max(0, this.#pinsOffset - RETIRED_SIZE));
    });
    this.#$('ef-retired-pins-next').addEventListener('click', () => {
      if (this.#archive) this.#readRetired(this.#archive.document, this.#archive.pins.next_offset);
    });
    const adopt = this.#$('ef-retired-adopt');
    adopt.addEventListener('click', () => this.#adoptRetired(adopt));
    const remove = this.#$('ef-retired-remove');
    remove.addEventListener('click', () => this.#removeRetired(remove));
    this.#memory = cardSizeMemory(this.#$('all-entities'));
    // A remembered height is the open card's: closing drops it, and render() settles again when it reopens.
    // Opening keeps any hint (the stored open state is applied below, and its toggle event can land after a restore).
    const entitiesCard = this.#$('ef-entities-card');
    entitiesCard.addEventListener('toggle', () => {
      this.#settled = null;
      if (!entitiesCard.open) { this.#memory?.invalidate(); return; }
      if (!this.#active) return;
      this.render();
      // Reopened while a load is still drawing nothing: hold the height again until its outcome.
      if (this.#busy && !this.#doc && !this.#query) this.#memory?.restore();
    });
    let saved = {};
    try { saved = JSON.parse(localStorage.getItem(OPEN_KEY)) ?? {}; } catch { /* defaults */ }
    for (const [id, fallback] of Object.entries(OPEN_DEFAULTS)) {
      const section = this.#$(id);
      section.open = typeof saved[id] === 'boolean' ? saved[id] : fallback;
      section.addEventListener('toggle', () => {
        const state = Object.fromEntries(Object.keys(OPEN_DEFAULTS).map(key => [key, Boolean(this.#$(key).open)]));
        try { localStorage.setItem(OPEN_KEY, JSON.stringify(state)); } catch { /* this view only */ }
      });
    }
  }

  show() {
    if (this.#host.hass()?.user?.is_admin === false) { this.hide(); return; }
    const connection = this.#host.hass()?.connection;
    if (!this.#active || connection !== this.#connection) {
      this.#endSubscription(true);
      this.#connection = connection;
      this.#active = true;
      this.#generation++;
      this.#busy = false;
      this.#doc = null;
      this.#clearRetired();
      if (!this.#needsReload) this.#load();
    }
    this.#syncSubscription();
    this.render();
  }

  hide() {
    this.#active = false;
    this.#endSubscription(true);
    this.#dirty = false;
    this.#generation++;
    this.#doc = null;
    this.#busy = false;
    this.#selected.clear();
    this.#clearRetired();
    this.#settled = null;
    this.#memory?.invalidate();
    this.#$('all-entities').hidden = true;
  }

  reconnected() {
    this.#socketEpoch++;
    this.#endSubscription(false);
    this.#generation++;
    this.#busy = false;
    this.#doc = null;
    this.#connection = this.#host.hass()?.connection;
    this.#clearRetired();
    if (this.#active && !this.#needsReload) this.#load();
    this.#syncSubscription();
    this.render();
  }

  #syncSubscription() {
    // An admitted feed can stop silently; Reload/reconnect, rather than silence, establishes a new feed.
    if (!this.#active || this.#host.hass()?.user?.is_admin === false) return;
    const connection = this.#connection;
    if (this.#subscription && this.#subscription.connection === connection) return;
    const subscription = { connection, epoch: this.#socketEpoch, unsubscribe: null, unavailable: false };
    this.#subscription = subscription;
    // Install custody first: Core may send initial invalidation before subscribeMessage resolves.
    subscription.unsubscribe = Promise.resolve().then(() => {
      if (this.#subscription !== subscription) return null;
      if (!connection?.subscribeMessage) throw Error('subscription unavailable');
      return connection.subscribeMessage(event => {
        if (this.#subscription !== subscription || !this.#current(this.#generation) || event?.type !== 'invalidate') return;
        this.#dirty = true;
        this.#drain();
      }, { type: PREFIX + 'subscribe' }, { resubscribe: false });
    });
    subscription.unsubscribe.catch(() => {
      if (this.#subscription !== subscription) return;
      subscription.unavailable = true;
      this.render();
    });
  }

  #endSubscription(cleanup) {
    const subscription = this.#subscription;
    this.#subscription = null;
    if (cleanup) subscription?.unsubscribe?.then(end => {
      // An old socket's command id can name an unrelated subscription after reconnect.
      if (typeof end === 'function' && (subscription.epoch === this.#socketEpoch || subscription.connection !== this.#connection)) return end();
    }).catch(() => {});
  }

  #drain() {
    if (this.#active && this.#dirty && !this.#busy && !this.#writeRequest && !this.#needsReload) this.#load(true);
  }

  async #call(command, values = {}) {
    return this.#host.hass().callWS({ type: PREFIX + command, ...values });
  }

  #failure(error, writing = false) {
    this.#result = { kind: 'error', key: ERRORS[error?.code] ?? 'failed' };
    if (!writing || !['unknown_entity', 'invalid_edit', 'result_limit', 'invalid_entity_id'].includes(error?.code)) {
      this.#doc = null;
      this.#needsReload = true;
    }
  }

  async #load(live = false) {
    const generation = ++this.#generation;
    const offset = live ? this.#offset : 0;
    const findingsOffset = live ? this.#findingsOffset : 0;
    if (!live) this.#clearRetired();
    this.#dirty = false;
    this.#needsReload = false;
    this.#busy = true;
    // A live refresh keeps the shown document only until this load's outcome is known, so an unchanged
    // page stays still. Any outcome but a fresh read of the chosen dashboard clears it below.
    let fresh = false;
    if (!live) {
      this.#doc = null;
      this.#result = { kind: 'busy', key: 'loading' };
      this.render();
      this.#reserve();
    }
    try {
      // A hidden view may still have a write in flight. Read its settled state before enabling another edit.
      if (this.#writeRequest) { try { await this.#writeRequest; } catch { /* reread authoritative facts */ } }
      if (!this.#current(generation)) return;
      const dashboards = [];
      let listOffset = 0;
      let unavailable = false;
      do {
        const reply = await this.#call('list', { offset: listOffset, limit: PAGE_SIZE });
        if (!this.#current(generation)) return;
        if (reply?.read_only !== true || reply.serving !== false || !validPage(reply.documents, listOffset, PAGE_SIZE)
          || !reply.documents.items.every(row => typeof row.dashboard === 'string')) throw Error('invalid document list');
        dashboards.push(...reply.documents.items);
        unavailable ||= Boolean(reply.unavailable);
        listOffset = reply.documents.next_offset;
      } while (listOffset !== null);
      this.#dashboards = dashboards;
      const shown = this.#dashboard;
      this.#dashboard = dashboards.some(row => row.dashboard === this.#dashboard) ? this.#dashboard : dashboards[0]?.dashboard ?? '';
      if (this.#dashboard !== shown) this.#selected.clear();
      if (this.#dashboard) {
        await this.#read(generation, this.#dashboard, offset, findingsOffset, {}, true);
        if (this.#current(generation)) { fresh = true; this.#result = { kind: 'ok', key: 'refreshed' }; }
      } else this.#result = { kind: 'error', key: unavailable ? 'unavailable' : 'noDashboards' };
    } catch (error) { if (this.#current(generation)) this.#failure(error); }
    finally {
      if (this.#current(generation)) {
        // No dashboards, an unavailable list or a failed read: the document shown before is no longer vouched for.
        if (!fresh) { this.#doc = null; this.#memory?.invalidate(); }
        this.#busy = false; this.render(); this.#drain();
      }
    }
  }

  // The emptied card keeps the height it last had until a dashboard's entities are drawn; an outcome with
  // nothing to draw releases it. A filtered list or a closed card reserves nothing.
  #reserve() {
    this.#settled = null;
    this.#memory?.invalidate();
    if (this.#$('ef-entities-card').open && !this.#query) this.#memory?.restore();
  }

  async #open(dashboard) {
    if (!this.#active || this.#busy || !this.#dashboards.some(row => row.dashboard === dashboard)) return;
    const generation = ++this.#generation;
    this.#dashboard = dashboard;
    this.#doc = null;
    this.#selected.clear();
    this.#setPages.clear();
    this.#needsReload = false;
    this.#query = '';
    this.#$('ef-search').value = '';
    this.#busy = true;
    this.#result = { kind: 'busy', key: 'loading' };
    this.render();
    this.#reserve();
    try {
      await this.#read(generation, dashboard, 0, 0);
      if (this.#current(generation, dashboard)) this.#result = null;
    } catch (error) { if (this.#current(generation, dashboard)) this.#failure(error); }
    finally {
      if (this.#current(generation, dashboard)) {
        if (!this.#doc) this.#memory?.invalidate();
        this.#busy = false; this.render(); this.#drain();
      }
    }
  }

  async #read(generation, dashboard, offset, findingsOffset, fence = {}, clamp = false) {
    const refused = this.#setsRefusedBy === generation;
    let reply;
    try {
      reply = await this.#call('get', {
        dashboard, offset, limit: PAGE_SIZE, findings_offset: findingsOffset, findings_limit: FINDINGS_SIZE,
        ...(refused ? {} : { finding_sets: true, finding_cards: Object.fromEntries(this.#setPages) }),
        volume: true, sort: this.#sort, descending: this.#descending, ...fence,
      });
    } catch (error) {
      if (refused || error?.code !== 'invalid_format') throw error;
      // A refusal from a connection since replaced says nothing about the server now answering.
      if (!this.#current(generation, dashboard)) return;
      this.#setsRefusedBy = generation;
      return this.#read(generation, dashboard, offset, findingsOffset, fence, clamp);
    }
    if (!this.#current(generation, dashboard)) return;
    const doc = reply?.document;
    if (reply?.read_only !== true || reply.serving !== false || !PROOF.test(reply.snapshot)
      || doc?.dashboard !== dashboard || typeof doc.incarnation !== 'string' || !doc.incarnation
      || !integer(doc.edit_revision) || !integer(doc.revision)
      || !validPage(reply.entities, offset, PAGE_SIZE) || !validPage(reply.findings, findingsOffset, FINDINGS_SIZE)
      || !reply.entities.items.every(row => typeof row.entity_id === 'string' && row.entity_id.length <= 255 && ENTITY_ID.test(row.entity_id)
        && ['static', 'candidate', 'pinned', 'excluded', 'observed'].every(key => typeof row[key] === 'boolean')
        && validVolume(row.volume))
      || (reply.volume !== undefined && typeof reply.volume?.available !== 'boolean')
      || (fence.incarnation && doc.incarnation !== fence.incarnation)
      || (fence.snapshot && reply.snapshot !== fence.snapshot)) throw Error('invalid document page');
    if (clamp) {
      const lastPage = (total, size) => total ? Math.floor((total - 1) / size) * size : 0;
      const nextOffset = Math.min(offset, lastPage(reply.entities.total, PAGE_SIZE));
      const nextFindingsOffset = Math.min(findingsOffset, lastPage(reply.findings.total, FINDINGS_SIZE));
      if (nextOffset !== offset || nextFindingsOffset !== findingsOffset) {
        // The replacement page belongs to this fresh snapshot, never the previously shown one.
        await this.#read(generation, dashboard, nextOffset, nextFindingsOffset,
          { incarnation: doc.incarnation, snapshot: reply.snapshot });
        return;
      }
    }
    // An open set whose page emptied (a smaller set after a refresh or a decision) shows its last page.
    const sets = findingSetsOf(reply);
    let moved = false;
    for (const [key, setOffset] of this.#setPages) {
      const set = sets?.sets.find(item => item.set === key);
      if (!set || (set.dismissed && !set.decided)) { this.#setPages.delete(key); continue; }
      if (set.cards && setOffset > 0 && setOffset >= set.cards.total) {
        this.#setPages.set(key, set.cards.total ? Math.floor((set.cards.total - 1) / FINDING_CARDS) * FINDING_CARDS : 0);
        moved = true;
      }
    }
    if (moved) {
      await this.#read(generation, dashboard, offset, findingsOffset, { incarnation: doc.incarnation, snapshot: reply.snapshot }, clamp);
      return;
    }
    this.#doc = reply;
    // A selected entity on this page takes the page's current facts and review token.
    for (const item of reply.entities.items) if (this.#selected.has(item.entity_id)) this.#selected.set(item.entity_id, item);
    this.#offset = offset;
    this.#findingsOffset = findingsOffset;
  }

  async #page(offset, findingsOffset) {
    if (!this.#active || this.#busy || !this.#doc || !integer(offset) || !integer(findingsOffset)) return;
    const generation = this.#generation;
    const dashboard = this.#dashboard;
    const fence = { incarnation: this.#doc.document.incarnation, snapshot: this.#doc.snapshot };
    this.#busy = true;
    this.#result = { kind: 'busy', key: 'loading' };
    this.render();
    try {
      await this.#read(generation, dashboard, offset, findingsOffset, fence);
      if (this.#current(generation, dashboard)) this.#result = null;
    } catch (error) { if (this.#current(generation, dashboard)) this.#failure(error); }
    finally { if (this.#current(generation, dashboard)) { this.#busy = false; this.render(); this.#drain(); } }
  }

  #addPin() {
    if (!this.#active || this.#busy || !this.#doc) return;
    const id = this.#$('ef-add-id').value.trim();
    if (id.length > 255 || !ENTITY_ID.test(id)) {
      this.#result = { kind: 'error', key: 'invalidEntity' }; this.render(); return;
    }
    this.#setMode(id, 'pinned');
  }

  async #setMode(id, mode, row) {
    if (!this.#active || this.#busy || this.#writeRequest || !this.#doc || !MODES.includes(mode)) return;
    if (row && !this.#doc.entities.items.includes(row)) return;
    if (mode === 'excluded' && row?.inactive_exclusion !== undefined) { this.#renderEntities(); return; }
    const doc = this.#doc.document;
    let confirmation;
    if (mode === 'excluded') {
      if (!doc.analysis_available || doc.unavailable || (row?.static && !PROOF.test(row.exclusion_confirmation))) {
        this.#result = { kind: 'error', key: 'confirmationRequired' }; this.render(); return;
      }
      if (row?.static) {
        if (!window.confirm(this.#text('excludeConfirm', { entity: id }))) { this.#renderEntities(); return; }
        confirmation = row.exclusion_confirmation;
      }
    }
    const saved = await this.#store('set_mode', {
      entity_id: id, mode, ...(confirmation ? { exclusion_confirmation: confirmation } : {}),
    }, 'saved');
    if (saved) this.#$('ef-add-id').value = '';
  }

  #shown() {
    const states = this.#host.hass()?.states;
    const query = this.#query.trim().toLowerCase();
    return (this.#doc?.entities.items ?? []).filter(row => !query
      || `${row.entity_id} ${states?.[row.entity_id]?.attributes?.friendly_name ?? ''}`.toLowerCase().includes(query));
  }

  #sortBy(sort) {
    if (!SORTS.includes(sort) || !this.#active || this.#busy || !this.#doc) return;
    // A second press reverses the order; traffic starts with the heaviest entity first.
    this.#descending = sort === this.#sort ? !this.#descending : sort !== 'entity_id';
    this.#sort = sort;
    this.#page(0, this.#findingsOffset);
  }

  // One stored edit for every selected entity; a listed name that is not an entity is left out and counted.
  async #bulk(mode) {
    if (!this.#active || this.#busy || this.#writeRequest || !this.#doc || !MODES.includes(mode)) return;
    const doc = this.#doc.document;
    const items = [...this.#selected.values()];
    const refuse = (key, values) => { this.#result = { kind: 'error', key, values }; this.render(); };
    if (!items.length) { refuse('bulkSelectFirst'); return; }
    const confirmations = {};
    if (mode === 'excluded') {
      const waiting = items.filter(item => item.inactive_exclusion !== undefined && !item.excluded).length;
      if (waiting) { refuse('bulkInactive', { count: waiting }); return; }
      const referenced = items.filter(item => item.static);
      if (!doc.analysis_available || doc.unavailable || referenced.some(item => !PROOF.test(item.exclusion_confirmation))) {
        refuse('confirmationRequired'); return;
      }
      const question = formatFrontendPlural(this.#messages, 'bulkExcludeConfirm', 'bulkExcludeConfirmOther', items.length, { count: items.length });
      if (!window.confirm(`${question}${referenced.length ? ' ' + this.#text('bulkExcludeReferenced', { count: referenced.length }) : ''}`)) return;
      for (const item of referenced) confirmations[item.entity_id] = item.exclusion_confirmation;
    }
    if (await this.#store('set_modes', {
      mode, entity_ids: items.map(item => item.entity_id),
      ...(Object.keys(confirmations).length ? { exclusion_confirmations: confirmations } : {}),
    }, 'bulkSaved', true)) { this.#selected.clear(); this.#renderEntities(); }
  }

  async #activateInactive(item, row) {
    if (!this.#current(this.#generation) || this.#busy || this.#writeRequest || !this.#doc
      || !this.#doc.entities.items.includes(item) || !Array.from(this.#$('ef-entities').children).includes(row)
      || !canActivate(item)) return;
    const generation = this.#generation;
    const dashboard = this.#dashboard;
    const doc = this.#doc.document;
    if (!window.confirm(this.#text('inactiveConfirm', {
      entity: item.entity_id, dashboard, reason: this.#text(INACTIVE_REASONS[item.inactive_exclusion.reason]),
      time: new Date(item.inactive_exclusion.at).toLocaleString(),
      impact: item.static ? this.#text('inactiveStaticImpact') : '',
    }))) return;
    if (!this.#current(generation, dashboard) || this.#doc?.document !== doc || this.#busy || this.#writeRequest
      || !this.#doc.entities.items.includes(item) || !Array.from(this.#$('ef-entities').children).includes(row)
      || !canActivate(item)) return;
    await this.#store('activate_exclusion', {
      entity_id: item.entity_id, inactive_snapshot: item.inactive_exclusion.snapshot,
      ...(item.static ? { exclusion_confirmation: item.exclusion_confirmation } : {}),
    }, 'inactiveSaved', true);
  }

  async #clearObserved(button) {
    const generation = this.#generation;
    const dashboard = this.#dashboard;
    const selection = this.#doc;
    const confirmation = selection?.clear_observed_confirmation;
    const snapshot = confirmation?.snapshot;
    const count = confirmation?.count;
    const current = () => this.#current(generation, dashboard) && this.#doc === selection
      && !this.#busy && !this.#writeRequest && !this.#needsReload
      && this.#$('ef-clear-observed') === button && canClearObserved(selection)
      && selection.clear_observed_confirmation === confirmation && confirmation.snapshot === snapshot && confirmation.count === count;
    if (!current()) return;
    if (!window.confirm(this.#text('clearObservedConfirm', { count, dashboard }))) return;
    if (!current()) return;
    await this.#store('clear_observed', { observed_snapshot: snapshot }, 'observedCleared', true);
  }

  // A shown set: the element is still in the list and its set is the one this snapshot sent.
  #shownSet(set, element) {
    return Boolean(this.#doc) && ['ef-findings', 'ef-findings-dismissed'].some(id => Array.from(this.#$(id).children).includes(element))
      && findingSetsOf(this.#doc)?.sets.includes(set);
  }

  async #setFinding(finding, action, set, element) {
    if (!this.#current(this.#generation) || this.#busy || this.#writeRequest || !this.#doc
      || !finding || !this.#shownSet(set, element) || !cardsOf(set).some(card => card.findings.includes(finding))
      || !findingIdentity(finding)) return;
    if (action === 'restore' && !(finding.accepted || finding.acceptance_stale)) return;
    if (!['accept', 'restore'].includes(action)) return;
    if (action === 'accept' && (!canAccept(finding, this.#doc.document)
      || !window.confirm(this.#text('findingAcceptConfirm', { size: finding.size, source: finding.source })))) return;
    await this.#store('set_finding', {
      finding_id: finding.id, action,
      ...(action === 'accept' ? { acceptance_confirmation: finding.acceptance_confirmation } : {}),
    }, 'findingSaved', true);
  }

  // Opening a set, or turning its page, reads the document again with that set's cards.
  #showSetPage(key, offset) {
    if (offset === null) this.#setPages.delete(key); else this.#setPages.set(key, offset);
    if (offset === null || !this.#active) return;
    // The same snapshot fence as the entity pager; a read already running is followed by a reload.
    if (this.#doc && !this.#busy && !this.#writeRequest && !this.#needsReload) this.#page(this.#offset, this.#findingsOffset);
    else { this.#dirty = true; this.#drain(); }
  }

  async #setFindingSet(set, action, element) {
    if (!this.#current(this.#generation) || this.#busy || this.#writeRequest || !this.#doc) return;
    if (!this.#shownSet(set, element)) return;
    if ((action === 'dismiss_set') === set.dismissed) return;
    // A dismissed set starts closed, so it asks for no cards until it is opened again.
    this.#setPages.delete(set.set);
    await this.#store('set_finding_set', { finding_set: set.set, action }, 'findingSaved', true);
  }

  #clearRetired() {
    this.#retired = null;
    this.#archive = null;
    this.#retiredOffset = 0;
    this.#pinsOffset = 0;
    this.#retiredResult = null;
  }

  async #readRetired(locator, offset, fresh = false, row) {
    if (!this.#current(this.#generation) || this.#busy || this.#writeRequest || !integer(offset)) return;
    if (locator && (!retiredIdentity(locator) || locator.removal !== undefined || (row
      ? !this.#retired?.retired.items.includes(locator) || !Array.from(this.#$('ef-retired-items').children).includes(row)
      : this.#archive?.document !== locator))) return;
    const previous = locator ? this.#archive : this.#retired;
    const snapshot = fresh ? null : previous?.snapshot;
    if (!fresh && !snapshot) return;
    const generation = this.#generation;
    const dashboard = this.#dashboard;
    if (!locator) this.#retired = null;
    this.#archive = null;
    this.#busy = true;
    this.#retiredResult = { kind: 'busy', key: 'loading' };
    this.render();
    try {
      const reply = await this.#call(locator ? 'retired/get' : 'retired/list', {
        offset, limit: RETIRED_SIZE, ...(snapshot ? { snapshot } : {}),
        ...(locator ? { dashboard: locator.dashboard, retired_incarnation: locator.incarnation } : {}),
      });
      if (!this.#current(generation, dashboard)) return;
      if (reply?.read_only !== true || reply.serving !== false || typeof reply.snapshot !== 'string'
        || !PROOF.test(reply.snapshot) || (snapshot && reply.snapshot !== snapshot)) throw Error('invalid retired snapshot');
      if (locator) {
        const doc = reply.document;
        if (!retiredIdentity(doc) || doc.dashboard !== locator.dashboard || doc.incarnation !== locator.incarnation
          || doc.identity !== locator.identity || !integer(doc.edit_revision)
          || !integer(doc.counts?.pins) || !integer(doc.counts?.exclusions)
          || !validPage(reply.pins, offset, RETIRED_SIZE) || reply.pins.total !== doc.counts.pins
          || (snapshot && reply.pins.total !== previous.pins.total)
          || !reply.pins.items.every(pin => typeof pin.entity_id === 'string' && pin.entity_id.length <= 255
            && ENTITY_ID.test(pin.entity_id) && (pin.manual === undefined || (pin.manual
              && MODES.includes(pin.manual.mode) && typeof pin.manual.actor === 'string'
              && Boolean(pin.manual.actor) && validDate(pin.manual.at))))) throw Error('invalid retired pin page');
        this.#archive = reply;
        this.#pinsOffset = offset;
      } else {
        if (!validPage(reply.retired, offset, RETIRED_SIZE) || !reply.retired.items.every(retiredLocator)
          || (snapshot && reply.retired.total !== previous.retired.total)) throw Error('invalid retired catalogue');
        this.#retired = reply;
        this.#retiredOffset = offset;
      }
      this.#retiredResult = null;
    } catch (error) {
      if (this.#current(generation, dashboard)) {
        // A bad archive must not discard valid current dashboard facts.
        this.#clearRetired();
        this.#retiredResult = { kind: 'error', key: ERRORS[error?.code] ?? 'failed' };
      }
    } finally { if (this.#current(generation, dashboard)) { this.#busy = false; this.render(); this.#drain(); } }
  }

  #canAdopt() {
    return this.#doc && this.#archive && !this.#needsReload
      && this.#archive.document.dashboard === this.#dashboard
      && this.#archive.document.incarnation !== this.#doc.document.incarnation;
  }

  async #adoptRetired(button) {
    if (!this.#current(this.#generation) || this.#busy || this.#writeRequest || !this.#canAdopt()
      || this.#$('ef-retired-adopt') !== button) return;
    const generation = this.#generation;
    const dashboard = this.#dashboard;
    const doc = this.#doc.document;
    const archive = this.#archive;
    if (!window.confirm(this.#text('retiredConfirm', {
      pins: archive.pins.total, dashboard: archive.document.dashboard, incarnation: archive.document.incarnation,
    }))) return;
    if (!this.#current(generation, dashboard) || this.#archive !== archive || this.#doc?.document !== doc
      || this.#busy || this.#writeRequest || !this.#canAdopt()) return;
    await this.#store('retired/adopt_pins', {
      retired_incarnation: archive.document.incarnation, retired_snapshot: archive.snapshot,
    }, 'retiredSaved', true);
  }

  async #removeRetired(button, locator, row) {
    const generation = this.#generation;
    const dashboard = this.#dashboard;
    const archive = this.#archive;
    const selected = locator ?? archive?.document;
    const snapshot = locator?.removal?.snapshot ?? archive?.snapshot;
    const current = () => this.#current(generation, dashboard) && !this.#busy && !this.#writeRequest && !this.#needsReload
      && (locator ? retiredLocator(locator) && locator.removal && this.#retired?.retired.items.includes(locator)
        && Array.from(this.#$('ef-retired-items').children).includes(row)
        && Array.from(row.children).some(control => Array.from(control.children).includes(button))
        : this.#archive === archive && this.#$('ef-retired-remove') === button);
    if (!current() || !retiredIdentity(selected) || typeof snapshot !== 'string' || !PROOF.test(snapshot)) return;
    if (!window.confirm(this.#text('retiredRemoveConfirm', { dashboard: selected.dashboard, incarnation: selected.incarnation }))) return;
    if (!current()) return;
    const doc = this.#doc?.document;
    const offset = this.#offset;
    const findingsOffset = this.#findingsOffset;
    const retiredOffset = this.#retiredOffset;
    this.#busy = true;
    this.#retiredResult = { kind: 'busy', key: 'saving' };
    this.render();
    try {
      const request = this.#writeRequest = this.#call('retired/remove', {
        dashboard: selected.dashboard, retired_incarnation: selected.incarnation, retired_snapshot: snapshot,
      });
      let reply;
      try { reply = await request; }
      finally { if (this.#writeRequest === request) this.#writeRequest = null; }
      if (!this.#current(generation, dashboard)) return;
      if (reply?.stored !== true || reply.serving !== false || reply.removed !== true
        || reply.dashboard !== selected.dashboard || reply.retired_incarnation !== selected.incarnation) throw Error('unconfirmed removal');
      this.#archive = null;
      let page, token, total, next = 0;
      do {
        const offset = next;
        const catalogue = await this.#call('retired/list', { offset, limit: RETIRED_SIZE, ...(token ? { snapshot: token } : {}) });
        if (!this.#current(generation, dashboard)) return;
        if (catalogue?.read_only !== true || catalogue.serving !== false || typeof catalogue.snapshot !== 'string'
          || !PROOF.test(catalogue.snapshot) || (token && catalogue.snapshot !== token)
          || !validPage(catalogue.retired, offset, RETIRED_SIZE) || !catalogue.retired.items.every(retiredLocator)
          || (total !== undefined && catalogue.retired.total !== total)
          || catalogue.retired.items.some(item => item.dashboard === selected.dashboard && item.incarnation === selected.incarnation)) throw Error('unconfirmed removal catalogue');
        token = catalogue.snapshot;
        total = catalogue.retired.total;
        if (offset <= retiredOffset) page = { catalogue, offset };
        next = catalogue.retired.next_offset;
      } while (next !== null);
      if (doc) await this.#read(generation, dashboard, offset, findingsOffset, { incarnation: doc.incarnation }, true);
      if (!this.#current(generation, dashboard)) return;
      this.#retired = page.catalogue;
      this.#retiredOffset = page.offset;
      this.#retiredResult = { kind: 'ok', key: 'retiredRemoved' };
    } catch (error) {
      if (this.#current(generation, dashboard)) {
        this.#archive = null;
        this.#needsReload = true;
        this.#retiredResult = { kind: 'error', key: ERRORS[error?.code] ?? 'failed' };
      }
    } finally { if (this.#current(generation, dashboard)) { this.#busy = false; this.render(); this.#drain(); } }
  }

  async #store(command, values, success, preservePage = false) {
    if (this.#needsReload) return false;
    const generation = this.#generation;
    const dashboard = this.#dashboard;
    const doc = this.#doc.document;
    const offset = preservePage ? this.#offset : 0;
    const findingsOffset = preservePage ? this.#findingsOffset : 0;
    const adopting = command === 'retired/adopt_pins';
    const activating = command === 'activate_exclusion';
    const clearing = command === 'clear_observed';
    const bulk = command === 'set_modes';
    const clearCount = clearing ? this.#doc.clear_observed_confirmation.count : null;
    this.#busy = true;
    this.#result = { kind: 'busy', key: 'saving' };
    if (adopting) this.#retiredResult = this.#result;
    this.render();
    try {
      const request = this.#writeRequest = this.#call(command, {
        dashboard, incarnation: doc.incarnation, edit_revision: doc.edit_revision, ...values,
      });
      let reply;
      try { reply = await request; }
      finally { if (this.#writeRequest === request) this.#writeRequest = null; }
      if (!this.#current(generation, dashboard)) return false;
      const identity = command === 'set_mode' ? ['entity_id', 'mode'] : bulk ? ['mode']
        : activating ? ['entity_id'] : adopting ? ['retired_incarnation'] : clearing ? []
        : command === 'set_finding_set' ? ['finding_set', 'action'] : ['finding_id', 'action'];
      if (reply?.stored !== true || reply.serving !== false || reply.dashboard !== dashboard
        || reply.incarnation !== doc.incarnation || !identity.every(key => reply[key] === values[key])
        || (bulk ? !integer(reply.changed) || !integer(reply.requested) || reply.changed > reply.requested
          || reply.requested !== values.entity_ids.length
          // A server not yet restarted on this version sends no left-out count.
          || (reply.skipped !== undefined && (!integer(reply.skipped) || reply.changed + reply.skipped > reply.requested))
          : typeof reply.changed !== 'boolean')
        || !integer(reply.edit_revision)
        || reply.edit_revision !== doc.edit_revision + (reply.changed ? 1 : 0)
        || !integer(reply.revision) || reply.revision < doc.revision) throw Error('unconfirmed storage');
      if (activating && (reply.mode !== 'excluded' || reply.changed !== true)) throw Error('unconfirmed activation');
      if (clearing && (reply.changed !== true || reply.cleared_observed !== clearCount
        || !integer(reply.audit_generation) || reply.audit_generation !== doc.audit_generation + 1
        || reply.revision > doc.revision + 1)) throw Error('unconfirmed observed clear');
      if (adopting && (!['added', 'already_pinned', 'skipped_excluded'].every(key => integer(reply[key]))
        || reply.changed !== (reply.added > 0)
        || reply.added + reply.already_pinned + reply.skipped_excluded !== this.#archive.pins.total)) throw Error('invalid adoption counts');
      // Drop the old snapshot and its proofs before reading the newly stored facts.
      this.#doc = null;
      await this.#read(generation, dashboard, offset, findingsOffset, { incarnation: doc.incarnation }, preservePage);
      if (!this.#current(generation, dashboard)) return false;
      if (this.#doc.document.edit_revision < reply.edit_revision) throw Error('stale storage readback');
      if (clearing && (!clearObservedSelection(this.#doc) || this.#doc.document.counts.observed !== 0
        || this.#doc.entities.items.some(item => item.observed) || this.#doc.document.edit_revision !== reply.edit_revision || this.#doc.document.revision !== reply.revision
        || this.#doc.document.audit_generation !== reply.audit_generation)) throw Error('unconfirmed observed clear readback');
      if (activating) {
        const entity = this.#doc.entities.items.find(item => item.entity_id === values.entity_id);
        if (this.#doc.document.edit_revision !== reply.edit_revision || entity?.excluded !== true
          || entity.pinned !== false || entity.inactive_exclusion !== undefined) throw Error('unconfirmed activation readback');
      }
      const skipped = bulk ? reply.skipped ?? 0 : 0;
      this.#result = { kind: 'ok', key: skipped ? 'bulkSavedSkippedOther' : success, ...(adopting ? { values: {
        added: reply.added, already: reply.already_pinned, skipped: reply.skipped_excluded,
      } } : bulk ? { values: { changed: reply.changed, requested: reply.requested, skipped } } : {}) };
      if (adopting) this.#retiredResult = this.#result;
      return true;
    } catch (error) {
      if (this.#current(generation, dashboard)) {
        this.#failure(error, !adopting && !activating && !clearing);
        // The stored choices are unknown after a refused or unconfirmed bulk edit that forces a reload.
        if (bulk && this.#needsReload) this.#selected.clear();
        if (adopting) this.#retiredResult = this.#result;
      }
    }
    finally { if (this.#current(generation, dashboard)) { this.#busy = false; this.render(); this.#drain(); } }
  }

  // A single page needs no Previous or Next; the count stays.
  #pager(prefix, offset, next) {
    const single = offset === 0 && next === null;
    setHidden(this.#$(prefix + '-previous'), single);
    setHidden(this.#$(prefix + '-next'), single);
  }

  #renderRetired() {
    const messages = this.#messages;
    const busy = this.#busy || Boolean(this.#writeRequest);
    const result = this.#retiredResult;
    setText(this.#$('ef-retired-status'), result ? this.#text(result.key, result.values) : '');
    setAttr(this.#$('ef-retired-status'), 'data-kind', result?.kind ?? '');
    setDisabled(this.#$('ef-retired-load'), busy);
    setHidden(this.#$('ef-retired-empty'), !this.#retired || this.#retired.retired.total !== 0);
    const language = this.#host.hass()?.language;
    const rows = keyedRows(this.#$('ef-retired-items'), this.#retired?.retired.items ?? [], locator => locator.incarnation,
      locator => JSON.stringify([locator, language]), (locator, current) => {
        const row = node('div', undefined, 'frow frow-action');
        row.setAttribute('data-retired', locator.incarnation);
        const label = node('div', undefined, 'flabel');
        label.append(node('span', locator.dashboard), (factLine(this.#text('retiredAt', {
          time: new Date(locator.retired_at).toLocaleString(), incarnation: locator.incarnation,
        }))));
        const controls = node('div', undefined, 'fctl');
        const inspect = node('button', messages.retiredInspect, 'pbtn');
        inspect.setAttribute('type', 'button'); inspect.setAttribute('data-action', 'inspect');
        inspect.addEventListener('click', () => this.#readRetired(current(), 0, true, row));
        controls.append(inspect);
        row.controls = { inspect };
        if (locator.removal) {
          label.append((factLine(this.#text('retiredRemovalMarker', {
            actor: locator.removal.actor, time: new Date(locator.removal.at).toLocaleString(),
          }))));
          const retry = node('button', messages.retiredRemoveRetry, 'pbtn');
          retry.setAttribute('type', 'button'); retry.setAttribute('data-action', 'retry-remove');
          retry.addEventListener('click', () => this.#removeRetired(retry, current(), row));
          controls.append(retry);
          row.controls.retry = retry;
        }
        row.append(label, controls);
        return row;
      });
    for (const row of rows) {
      setDisabled(row.controls.inspect, busy || row.item.removal !== undefined);
      if (row.controls.retry) setDisabled(row.controls.retry, busy || this.#needsReload);
    }
    for (const [prefix, page, offset] of [
      ['ef-retired', this.#retired?.retired, this.#retiredOffset],
      ['ef-retired-pins', this.#archive?.pins, this.#pinsOffset],
    ]) {
      setText(this.#$(prefix + '-page'), page ? this.#text('page', {
        first: page.items.length ? offset + 1 : 0, last: offset + page.items.length, total: page.total,
      }) : '');
      setDisabled(this.#$(prefix + '-previous'), busy || !page || offset === 0);
      setDisabled(this.#$(prefix + '-next'), busy || !page || page.next_offset === null);
      this.#pager(prefix, offset, page ? page.next_offset : null);
    }
    setHidden(this.#$('ef-retired-preview'), !this.#archive);
    setDisabled(this.#$('ef-retired-remove'), busy || this.#needsReload || !this.#archive);
    const canAdopt = this.#canAdopt();
    setHidden(this.#$('ef-retired-adopt'), !canAdopt);
    setDisabled(this.#$('ef-retired-adopt'), busy || !canAdopt);
    setText(this.#$('ef-retired-target'), canAdopt ? '' : messages.retiredTargetRequired);
    keyedRows(this.#$('ef-retired-pins'), this.#archive?.pins.items ?? [], pin => pin.entity_id, pin => JSON.stringify([pin, language]), pin => {
      const row = node('div', undefined, 'frow');
      const label = node('div', undefined, 'flabel'); label.append(node('span', pin.entity_id));
      if (pin.manual) label.append((factLine(this.#text('retiredAttribution', {
        mode: messages[pin.manual.mode], actor: pin.manual.actor, time: new Date(pin.manual.at).toLocaleString(),
      }))));
      row.append(label);
      return row;
    });
    if (!this.#archive) return;
    const doc = this.#archive.document;
    setText(this.#$('ef-retired-identity'), `${doc.dashboard} · ${this.#text('retiredAt', {
      time: new Date(doc.retired_at).toLocaleString(), incarnation: doc.incarnation,
    })}`);
    setText(this.#$('ef-retired-counts'), this.#text('retiredCounts', doc.counts));
    setHidden(this.#$('ef-retired-no-pins'), this.#archive.pins.total !== 0);
  }

  #renderEntities() {
    const list = this.#$('ef-entities');
    if (!this.#doc) {
      // The drawn document is gone (a failed read, a reconnect): a capture still pending would record the empty card.
      if (this.#settled) { this.#settled = null; this.#memory?.invalidate(); }
      keyedRows(list, [], () => '', () => '', () => null);
      for (const mode of MODES) setDisabled(this.#$('ef-bulk-' + mode), true);
      setDisabled(this.#$('ef-select-page'), true);
      setText(this.#$('ef-selected'), ''); setText(this.#$('ef-volume-note'), '');
      setText(this.#$('ef-page'), '');
      setDisabled(this.#$('ef-previous'), true);
      setDisabled(this.#$('ef-next'), true);
      this.#pager('ef', 0, null);
      setHidden(this.#$('ef-no-entities'), true);
      return;
    }
    const messages = this.#messages;
    const states = this.#host.hass()?.states;
    const language = this.#host.hass()?.language;
    const items = this.#shown();
    const cell = (className, ...children) => { const td = node('td', undefined, className); td.append(...children); return td; };
    // A row is rebuilt only when its entity's facts, name or language change; traffic figures and the
    // selection are written into the kept row below.
    const rows = keyedRows(list, items, item => item.entity_id,
      item => JSON.stringify([withoutVolume(item), states?.[item.entity_id]?.attributes?.friendly_name ?? null, language]), (item, current) => {
        const id = item.entity_id;
        const inactive = item.inactive_exclusion !== undefined;
        const row = node('tr');
        row.setAttribute('data-entity-row', id);
        const pick = node('input');
        pick.setAttribute('type', 'checkbox'); pick.setAttribute('data-select', id);
        pick.setAttribute('aria-label', this.#text('selectEntity', { entity: id }));
        pick.addEventListener('change', () => {
          if (pick.checked) this.#selected.set(id, current()); else this.#selected.delete(id);
          this.#renderEntities();
        });
        const name = states?.[id]?.attributes?.friendly_name;
        const identity = cell('col-entity');
        if (name) identity.append(node('span', name, 'entity-name'));
        const code = node('code', id); code.setAttribute('title', id);
        identity.append(code);
        if (inactive) identity.append((factLine(inactiveDetails(item) ? this.#text('inactiveLabel', {
          reason: messages[INACTIVE_REASONS[item.inactive_exclusion.reason]], time: new Date(item.inactive_exclusion.at).toLocaleString(),
        }) : messages.inactiveUnknown)));
        // The Last read column is dropped on a narrow table; this line carries the same fact there.
        const lastRead = node('small', this.#text('lastReadReportDay', { day: integer(item.last_read_report_day)
          ? this.#text('reportDay', { day: item.last_read_report_day }) : messages.statusUnavailable }), 'entity-last');
        identity.append(lastRead);
        // Why the entity is listed: words where there is room, the panel's glyphs where there is not.
        const reasons = [item.static ? ['▦', messages.configReference] : null, item.candidate ? ['◌', messages.candidate] : null,
          item.observed ? ['↯', messages.observed] : null].filter(Boolean);
        if (!reasons.length) reasons.push(['●', messages.manual]);
        // The separator stays with the reason before it, so a wrapped line never starts with one.
        const reasonText = node('span', reasons.map(reason => reason[1]).join('\u00a0· '), 'reason-text');
        reasonText.setAttribute('title', reasonText.textContent);
        const icons = node('span', undefined, 'reason-icons');
        for (const [glyph, label] of reasons) {
          const icon = node('span', glyph, 'reason-icon');
          icon.setAttribute('title', label); icon.setAttribute('aria-label', label);
          icons.append(icon);
        }
        const reportDay = node('span', integer(item.last_read_report_day)
          ? this.#text('reportDay', { day: item.last_read_report_day }) : messages.statusUnavailable);
        reportDay.setAttribute('data-report-day', '');
        const select = node('select');
        select.setAttribute('aria-label', this.#text('modeFor', { entity: id }));
        select.setAttribute('data-entity', id);
        for (const mode of MODES) {
          if (inactive && mode === 'excluded') continue;
          const option = node('option', messages[mode]); option.value = mode; select.append(option);
        }
        select.value = modeOf(item);
        select.addEventListener('change', event => this.#setMode(id, event.target.value, current()));
        const control = cell('col-override', select);
        row.controls = [select];
        if (canActivate(item)) {
          const activate = node('button', messages.activateExclusion, 'pbtn');
          activate.setAttribute('type', 'button'); activate.setAttribute('data-action', 'activate-exclusion');
          activate.addEventListener('click', () => this.#activateInactive(current(), row));
          control.append(activate);
          row.controls.push(activate);
        }
        row.pick = pick;
        row.traffic = [cell('col-access'), cell('col-rate')];
        row.append(cell('col-select', pick), identity, ...row.traffic, cell('col-reason', reasonText, icons),
          cell('col-last', reportDay), control);
        return row;
      });
    const available = this.#doc.volume?.available === true;
    const count = value => value.toLocaleString(language);
    for (const row of rows) {
      // A refused edit leaves a kept row's menu on the stored mode.
      if (row.controls[0].value !== modeOf(row.item)) row.controls[0].value = modeOf(row.item);
      for (const control of row.controls) setDisabled(control, this.#busy || this.#needsReload);
      if (row.pick.checked !== this.#selected.has(row.item.entity_id)) row.pick.checked = this.#selected.has(row.item.entity_id);
      setDisabled(row.pick, this.#busy || this.#needsReload);
      const volume = available ? row.item.volume : undefined;
      const signature = JSON.stringify([volume ?? null, language]);
      if (row.trafficSignature !== signature) {
        row.trafficSignature = signature;
        const [changes, bytes] = row.traffic;
        const pair = (target, key, format) => target.replaceChildren(
          node('span', format(volume[key + '_1h']), rankClass(volume[key + '_1h_rank'])), ' / ',
          node('span', format(volume[key + '_24h']), rankClass(volume[key + '_24h_rank'])));
        if (volume?.recorded) { pair(changes, 'changes', count); pair(bytes, 'bytes', displayBytes); }
        else {
          changes.replaceChildren(node('span', volume ? messages.notRecorded : '—', 'muted'));
          bytes.replaceChildren(node('span', '—', 'muted'));
        }
      }
    }
    const selected = this.#selected.size;
    setText(this.#$('ef-selected'), selected ? formatFrontendPlural(messages, 'selected', 'selectedOther', selected, { count: selected }) : messages.selectedNone);
    const page = this.#$('ef-select-page');
    const picked = items.filter(item => this.#selected.has(item.entity_id)).length;
    page.checked = items.length > 0 && picked === items.length;
    page.indeterminate = picked > 0 && picked < items.length;
    setAttr(page, 'aria-label', messages.selectPage);
    setDisabled(page, this.#busy || this.#needsReload || !items.length);
    const editable = !this.#busy && !this.#needsReload;
    for (const mode of MODES) setDisabled(this.#$('ef-bulk-' + mode), !editable || !selected);
    for (const sort of SORTS) {
      const header = this.#$('ef-sort-' + sort);
      const sorted = sort === this.#sort;
      setAttr(header, 'class', sorted ? 'sorted' : '');
      setAttr(header, 'data-dir', sorted ? (this.#descending ? 'desc' : 'asc') : '');
    }
    setText(this.#$('ef-volume-note'), available ? messages.volumeNote : messages.volumeUnavailable);
    setHidden(this.#$('ef-no-entities'), items.length !== 0);
    setText(this.#$('ef-page'), this.#text('page', { first: this.#doc.entities.items.length ? this.#offset + 1 : 0,
      last: this.#offset + this.#doc.entities.items.length, total: this.#doc.entities.total }));
    setDisabled(this.#$('ef-previous'), this.#busy || this.#offset === 0);
    setDisabled(this.#$('ef-next'), this.#busy || this.#doc.entities.next_offset === null);
    this.#pager('ef', this.#offset, this.#doc.entities.next_offset);
    // The card now holds a dashboard's whole page of entities: its height is the one to remember. Once per drawn
    // document, so later renders of the same one do not keep putting the capture off.
    if (!this.#busy && !this.#needsReload && !this.#query && this.#$('ef-entities-card').open && this.#settled !== this.#doc) {
      this.#settled = this.#doc;
      this.#memory?.settle(1200);
    }
  }

  render() {
    if (this.#host.hass()?.user?.is_admin === false) { this.hide(); return; }
    setHidden(this.#$('all-entities'), !this.#active);
    if (!this.#active) return;
    const messages = this.#messages;
    for (const [id, key] of Object.entries(TEXT)) setText(this.#$(id), messages[key]);
    const picker = this.#$('ef-dashboard');
    const signature = JSON.stringify(this.#dashboards.map(row => row.dashboard));
    if (picker.dataset.options !== signature) {
      picker.dataset.options = signature; picker.replaceChildren();
      for (const dashboard of this.#dashboards) {
        const option = node('option', dashboard.dashboard); option.value = dashboard.dashboard; picker.append(option);
      }
    }
    if (picker.value !== this.#dashboard) picker.value = this.#dashboard;
    setDisabled(picker, this.#busy || this.#needsReload || !this.#dashboards.length);
    setDisabled(this.#$('ef-reload'), this.#busy);
    for (const id of ['ef-add', 'ef-add-id', 'ef-search']) setDisabled(this.#$(id), this.#busy || this.#needsReload || !this.#doc);
    setDisabled(this.#$('ef-clear-observed'), this.#busy || Boolean(this.#writeRequest) || this.#needsReload || !canClearObserved(this.#doc));
    // The entity card is there before the data: a dashboard has at least zero entities.
    for (const id of ['ef-discovery', 'ef-findings-card', 'ef-detail']) setHidden(this.#$(id), !this.#doc);
    const result = this.#result?.kind === 'ok' && !['findingSaved', 'retiredSaved', 'inactiveSaved', 'observedCleared'].includes(this.#result.key) && this.#doc && !this.#doc.document.analysis_available
      ? { kind: 'error', key: 'unavailable' } : this.#result ?? (this.#doc && !this.#doc.document.analysis_available ? { kind: 'error', key: 'unavailable' } : null);
    const status = result?.key === 'bulkSavedSkippedOther'
      ? formatFrontendPlural(messages, 'bulkSavedSkipped', result.key, result.values.skipped, result.values)
      : result ? this.#text(result.key, result.values) : '';
    setText(this.#$('ef-status'), status);
    setAttr(this.#$('ef-status'), 'data-kind', result?.kind ?? '');
    setText(this.#$('ef-live-status'), this.#subscription?.unavailable ? messages.liveUnavailable : '');
    this.#renderRetired();
    this.#renderEntities();
    const doc = this.#doc?.document;
    const facts = {};
    if (doc) {
      const change = doc.last_change;
      Object.assign(facts, {
        'ef-dashboard-title': this.#text('documentTitle', {
          title: doc.registration_status === 'registered' && typeof doc.title === 'string' && doc.title.trim()
            ? doc.title : messages.statusUnavailable,
        }),
        'ef-document-key': this.#text('documentKey', { key: doc.dashboard }),
        'ef-registration': this.#text('registrationStatus', {
          status: messages[typeof doc.registration_status === 'string' && Object.hasOwn(REGISTRATION, doc.registration_status)
            ? REGISTRATION[doc.registration_status] : 'statusUnavailable'],
        }),
        'ef-observed-count': this.#text('observedCount', {
          count: integer(doc.counts?.observed) ? doc.counts.observed : messages.statusUnavailable,
        }),
        'ef-report-day': this.#text('reportDay', { day: integer(doc.report_day) ? doc.report_day : messages.statusUnavailable }),
        'ef-last-change': change && validDate(change.at) && integer(change.added) && integer(change.removed)
          && Array.isArray(change.reasons) && change.reasons.every(reason => typeof reason === 'string' && reason.trim())
          ? this.#text('lastChange', { time: new Date(change.at).toLocaleString(), added: change.added, removed: change.removed,
            reasons: change.reasons.map(reason => reason.replaceAll('_', ' ')).join(', ') })
          : this.#text('lastChangeUnavailable', { status: messages.statusUnavailable }),
        'ef-coverage': this.#text('coverageStatus', {
          status: doc.coverage?.status === 'unqualified' ? messages.coverageUnqualified : messages.statusUnavailable,
        }),
        'ef-panel-convergence': this.#text('panelConvergence', { status: messages.statusUnavailable }),
        'ef-summary': this.#text('summary', { static: doc.counts?.static ?? 0,
          candidates: doc.counts?.candidates ?? 0, pins: doc.counts?.pins ?? 0, exclusions: doc.counts?.exclusions ?? 0 })
          + (integer(doc.counts?.inactive_exclusions) ? ` · ${this.#text('inactiveCount', { count: doc.counts.inactive_exclusions })}` : ''),
        'ef-analyzed': doc.analyzed_at
          ? this.#text('analyzedAt', { time: new Date(doc.analyzed_at).toLocaleString(), revision: doc.revision }) : messages.notAnalyzed,
        ...this.#discoveryFacts(doc.discovery, messages),
      });
    }
    for (const id of ['ef-dashboard-title', 'ef-document-key', 'ef-registration', 'ef-observed-count', 'ef-report-day',
      'ef-last-change', 'ef-coverage', 'ef-panel-convergence', 'ef-summary', 'ef-analyzed',
      'ef-discovery-server', 'ef-discovery-panel', 'ef-discovery-browser',
      ]) setText(this.#$(id), facts[id] ?? '');
    this.#renderFindings(messages);
  }
  // Findings the panel learns as it runs are one line; every other present finding is listed once, one row
  // per dashboard card, in a set that explains itself and can be dismissed as a whole.
  #renderFindings(messages) {
    const doc = this.#doc?.document;
    const sets = doc ? findingSetsOf(this.#doc) : null;
    const shown = sets ? sets.sets.filter(set => !set.dismissed) : [];
    const dismissed = sets ? sets.sets.filter(set => set.dismissed) : [];
    const count = shown.reduce((total, set) => total + set.cards_total, 0);
    setText(this.#$('ef-findings-count'), count ? String(count) : '');
    setHidden(this.#$('ef-findings-count'), !count);
    setText(this.#$('ef-findings-learned'), sets?.learned ? this.#text('findingsLearned', { count: sets.learned }) : '');
    setHidden(this.#$('ef-findings-learned'), !sets?.learned);
    setText(this.#$('ef-no-findings'), doc && !sets ? messages.findingsUnavailable : messages.noFindings);
    setHidden(this.#$('ef-no-findings'), !doc || (sets !== null && shown.length !== 0));
    const language = this.#host.hass()?.language;
    const busy = this.#busy || this.#needsReload;
    const controls = [];
    const title = set => messages[FINDING_SET_TEXT[set.set] ?? FINDING_SET_TEXT.other];
    const button = (label, action, onClick) => {
      const element = node('button', label, 'pbtn');
      element.setAttribute('type', 'button'); element.setAttribute('data-action', action);
      element.addEventListener('click', onClick);
      return element;
    };
    const signature = set => JSON.stringify([set, cardsOf(set).map(card => card.findings.map(finding => canAccept(finding, doc))), language]);
    // A dismissed set that holds an Include all stays a disclosure listing only those rules, so each stays undoable.
    const disclosure = (set, current) => {
        const element = node('details', undefined, 'disclosure finding-set');
        element.setAttribute('data-finding-set', set.set);
        element.open = this.#setPages.has(set.set);
        // Building with the stored state fires toggle too; only a change of state reads again.
        element.addEventListener('toggle', () => {
          if (element.open !== this.#setPages.has(set.set)) this.#showSetPage(set.set, element.open ? 0 : null);
        });
        element.controls = [];
        if (set.dismissed) element.append(node('summary', this.#text('findingDismissed', { title: title(set), count: set.cards_total })),
          node('p', messages.findingDismissedDecided, 'note note-measure'));
        else element.append(node('summary', `${title(set)} · ${set.cards_total}`),
          node('p', messages[(FINDING_SET_TEXT[set.set] ?? FINDING_SET_TEXT.other) + 'Help'], 'note note-measure'));
        const list = node('div', undefined, 'row-grid');
        cardsOf(set).forEach((card, cardIndex) => {
          const where = /^views\[/.test(card.card.replace(/^dashboard\./, ''))
            ? this.#text('findingWhere', { view: card.view, where: this.#cardPlace(card.card, messages) }) : messages.findingWholeDashboard;
          // A rule an owner decides on (Include all, Undo) is a row of its own, numbered when its card has several.
          const decided = set.set === 'broad';
          const groups = decided ? card.findings.map(finding => [finding]) : [card.findings];
          groups.forEach((findings, ruleIndex) => {
            const row = node('div', undefined, 'frow frow-action');
            if (typeof findings[0].id === 'string') row.setAttribute('data-finding', findings[0].id);
            const about = node('div', undefined, 'flabel');
            about.append(node('span', decided && groups.length > 1
              ? `${where} · ${this.#text('findingRule', { n: ruleIndex + 1 })}` : where));
            const facts = [...new Set(findings.map(finding => decided && integer(finding.size)
              ? this.#text('findingMatches', { size: finding.size }) : messages[FINDING_REASON[finding.reason]] ?? finding.reason))];
            for (const finding of findings) {
              if (finding.accepted) facts.push(messages.findingAccepted);
              if (finding.present !== true) facts.push(messages.findingAbsent);
              else if (finding.acceptance_stale) facts.push(messages.findingStale);
            }
            about.append(factLine(facts.join(' · ')));
            row.append(about);
            const buttons = node('div', undefined, 'fctl');
            if (decided) {
              const finding = findings[0], findingIndex = ruleIndex;
              for (const action of findingIdentity(finding) ? [canAccept(finding, doc) ? 'accept' : null,
                finding.accepted || finding.acceptance_stale ? 'restore' : null].filter(Boolean) : []) {
                const control = button(messages[{ accept: 'findingAccept', restore: 'findingRestore' }[action]], action,
                  () => this.#setFinding(cardsOf(current())[cardIndex]?.findings[findingIndex], action, current(), element));
                buttons.append(control);
                element.controls.push(control);
              }
            }
            if (buttons.children.length) row.append(buttons);
            list.append(row);
          });
        });
        element.append(list);
        const footer = node('div', undefined, 'frow frow-action');
        const pager = node('div', undefined, 'fctl');
        if (set.cards && (set.cards.next_offset !== null || this.#setPages.get(set.set) > 0)) {
          const offset = this.#setPages.get(set.set) ?? 0;
          footer.append(node('p', this.#text('page', { first: offset + 1, last: offset + set.cards.items.length, total: set.cards.total }), 'flabel muted'));
          const previous = button(messages.previous, 'previous', () => this.#showSetPage(set.set, Math.max(0, offset - FINDING_CARDS)));
          const next = button(messages.next, 'next', () => { if (set.cards.next_offset !== null) this.#showSetPage(set.set, set.cards.next_offset); });
          previous.atEdge = offset === 0; next.atEdge = set.cards.next_offset === null;
          pager.append(previous, next);
          element.controls.push(previous, next);
        }
        // A set holding only Include all choices whose rules left the dashboard has nothing to dismiss.
        if (set.dismissed) {
          const again = button(messages.findingShowAgain, 'show_set', () => this.#setFindingSet(current(), 'show_set', element));
          pager.append(again);
          element.controls.push(again);
        } else if (set.findings > 0) {
          const dismiss = button(messages.findingDismiss, 'dismiss_set', () => this.#setFindingSet(current(), 'dismiss_set', element));
          pager.append(dismiss);
          element.controls.push(dismiss);
        }
        if (pager.children.length) { footer.append(pager); element.append(footer); }
        return element;
    };
    const elements = keyedRows(this.#$('ef-findings'), shown, set => set.set, signature, disclosure);
    for (const element of elements) controls.push(...element.controls);
    const lines = keyedRows(this.#$('ef-findings-dismissed'), dismissed, set => set.set,
      set => set.decided ? signature(set) : JSON.stringify([set.set, set.cards_total, language]), (set, current) => {
        if (set.decided) return disclosure(set, current);
        const row = node('div', undefined, 'frow frow-action');
        row.setAttribute('data-finding-set', set.set);
        row.append(node('p', this.#text('findingDismissed', { title: title(set), count: set.cards_total }), 'flabel note'));
        const again = button(messages.findingShowAgain, 'show_set', () => this.#setFindingSet(current(), 'show_set', row));
        const buttons = node('div', undefined, 'fctl'); buttons.append(again); row.append(buttons);
        row.controls = [again];
        return row;
      });
    for (const line of lines) controls.push(...line.controls);
    for (const control of controls) setDisabled(control, busy || control.atEdge === true);
  }

  // views[0].sections[6].cards[0].cards[0] -> "section 7 › card 1 › card 1"; a view itself is "Whole view".
  #cardPlace(card, messages) {
    const steps = [...String(card).matchAll(/(sections|cards)\[(\d+)\]/g)]
      .map(([, kind, index]) => this.#text(kind === 'cards' ? 'findingCard' : 'findingSection', { n: Number(index) + 1 }));
    if (steps.length) return steps.join(' › ');
    return /views\[\d+\]$/.test(String(card)) ? messages.findingWholeView : messages.findingWholeDashboard;
  }
}
