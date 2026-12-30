import { frontendMessages, formatFrontendMessage, formatFrontendPlural } from './frontend-localization.mjs';
import { keyedRows, setAttr, setDisabled, setHidden, setText } from './dom-update.mjs';
import { cardSizeMemory } from './card-size-memory.mjs';
import {
  canActivate, canClearObserved, confirmsReadback, confirmsWrite, INACTIVE_REASONS, integer, MODES, PROOF, retiredIdentity,
  retiredLocator, validArchive, validCatalogue, validDashboards, validDocument, validEntity, validEntityId, validPage,
} from './entity-filter-checks.mjs';
import { documentFacts, FACT_IDS } from './entity-filter-facts.mjs';
import { entityRow, rowSignature, updateRow } from './entity-filter-row.mjs';
import { FindingsCard, FINDINGS_CSS, FINDINGS_MARKUP, FINDINGS_TEXT } from './findings-card.mjs';
import { factLine, node } from './dom-build.mjs';

const PREFIX = 'panel_assistant/entity_filter/document/';
const PAGE_SIZE = 100;
const FINDINGS_SIZE = 50;
const RETIRED_SIZE = 50;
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

export const ENTITY_FILTER_CSS = `${FINDINGS_CSS}
  /* The entity table here shows two periods where the panel's own shows three, so on a wide table its
     figure columns are narrower and the name and the reason take the room. Narrow tables keep the shared widths. */
  @container entitytable (width > 710px){.all .entity-table .col-access{width:120px}.all .entity-table .col-rate{width:140px}.all .entity-table .col-reason{width:175px}.all .entity-table td.col-reason{white-space:normal}}
  .all .entity-table .entity-name{display:block;overflow:hidden;text-overflow:ellipsis}
  /* The shared table drops its Last read column at 1126 px and below; the same fact then sits under the id. */
  .all .entity-table .entity-last{display:none;margin-top:2px;color:var(--dim);font-size:.8em;overflow:hidden;text-overflow:ellipsis}
  @container entitytable (width <= 1126px){.all .entity-table .entity-last{display:block}}
  .all #ef-about-label{max-width:100%;white-space:normal;overflow-wrap:anywhere}
  /* While the Entity filter is shown its scroller keeps the scrollbar's gutter whether or not the page overflows,
     so the emptied entity card has the width its remembered height was measured at (card-size-memory.mjs) and the
     page does not widen and narrow as the entities are drawn. Overlay scrollbars take no gutter either way. */
  .all:has(>#all-entities:not([hidden])){scrollbar-gutter:stable}
  @media (max-width:600px){
    .all #ef-add,.all #ef-retired-load,.all #ef-clear-observed{white-space:normal;overflow-wrap:anywhere}
    .all #ef-add{height:auto;min-height:32px}
    /* On a phone the reloaded message takes two lines where Loading takes one; both get two, so the entity
       card below does not move down when the data lands. */
    .all #all-entities .profile-toolbar-status{min-height:2lh}
  }
  /* A dormant exclusion's explanation and its button are read in full, never clipped to the cell. */
  .all .entity-table td.col-entity .fact-line{display:block;white-space:normal}
  .all .entity-table td.col-override{white-space:normal}
  .all .entity-table td.col-override .pbtn{margin-top:6px;white-space:normal}`;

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
  <details class="card" id="ef-entities-card" data-layout-key="entities"><summary><span id="ef-entities-title" role="heading" aria-level="2"></span></summary>
    <div class="field-bar"><label for="ef-search"><span id="ef-search-label"></span></label><input id="ef-search" type="search" autocomplete="off" spellcheck="false"><label for="ef-add-id"><span id="ef-add-label"></span></label><input id="ef-add-id" type="text" autocomplete="off" spellcheck="false" maxlength="255"><button class="pbtn" id="ef-add" type="button"></button></div>
    <p id="ef-entities-help" class="note note-measure"></p>
    <div class="entity-bulk"><button class="pbtn" id="ef-bulk-pinned" type="button" data-bulk="pinned"></button><button class="pbtn" id="ef-bulk-automatic" type="button" data-bulk="automatic"></button><button class="pbtn" id="ef-bulk-excluded" type="button" data-bulk="excluded"></button><span class="muted" id="ef-selected" role="status" aria-live="polite"></span></div>
    <div class="tablewrap"><table class="entity-table"><thead><tr><th class="col-select"><input type="checkbox" id="ef-select-page"></th><th class="col-entity" id="ef-th-entity_id"><button type="button" id="ef-sort-entity_id" data-sort="entity_id"><span id="ef-col-entity"></span></button></th><th class="col-access" id="ef-th-changes"><button type="button" id="ef-sort-changes" data-sort="changes"><span id="ef-col-changes"></span> <small id="ef-col-changes-period"></small></button></th><th class="col-rate" id="ef-th-bytes"><button type="button" id="ef-sort-bytes" data-sort="bytes"><span id="ef-col-bytes"></span> <small id="ef-col-bytes-period"></small></button></th><th class="col-reason" id="ef-col-reason"></th><th class="col-last" id="ef-col-last"></th><th class="col-override" id="ef-col-mode"></th></tr></thead><tbody id="ef-entities"></tbody></table></div>
    <div role="status"><p class="muted" id="ef-no-entities"></p></div>
    <p class="note note-measure" id="ef-volume-note"></p>
    <div class="frow frow-action"><p id="ef-page" class="flabel muted" role="status"></p><div class="fctl"><button class="pbtn" id="ef-previous" type="button"></button><button class="pbtn" id="ef-next" type="button"></button></div></div>
  </details>
  <div class="card-grid">
  <details class="card" id="ef-discovery"><summary><span id="ef-discovery-title" role="heading" aria-level="2"></span></summary>
    <p class="note note-measure" id="ef-discovery-help"></p>
    <p class="note" id="ef-discovery-server"></p><p class="note" id="ef-discovery-panel"></p><p class="note" id="ef-discovery-browser"></p>
    <div class="frow frow-compact" id="ef-add-only-row"><div class="flabel"><span><label for="ef-add-only" id="ef-add-only-label"></label></span><small id="ef-add-only-help" class="fsum"></small></div><label class="fctl"><input id="ef-add-only" type="checkbox" aria-describedby="ef-add-only-help"><span class="toggle"></span></label></div>
  </details>
  ${FINDINGS_MARKUP}
  <details class="card" id="ef-retired-card"><summary><span id="ef-retired-title" role="heading" aria-level="2"></span></summary>
    <div class="frow frow-action"><p class="flabel note" id="ef-retired-help"></p><div class="fctl"><button class="pbtn" id="ef-retired-load" type="button"></button></div></div>
    <p class="muted" id="ef-retired-status" role="status" aria-live="polite"></p>
    <div id="ef-retired-items" class="row-grid"></div>
    <div role="status"><p class="muted" id="ef-retired-empty"></p></div>
    <div class="frow frow-action"><p class="flabel muted" id="ef-retired-page" role="status"></p><div class="fctl"><button class="pbtn" id="ef-retired-previous" type="button"></button><button class="pbtn" id="ef-retired-next" type="button"></button></div></div>
    <div id="ef-retired-preview" hidden>
      <p class="note" id="ef-retired-identity"></p><p class="muted" id="ef-retired-counts"></p>
      <div id="ef-retired-pins" class="row-grid"></div><p class="muted" id="ef-retired-no-pins"></p>
      <div class="frow frow-action"><p class="flabel muted" id="ef-retired-pins-page"></p><div class="fctl"><button class="pbtn" id="ef-retired-pins-previous" type="button"></button><button class="pbtn" id="ef-retired-pins-next" type="button"></button></div></div>
      <div class="frow frow-action"><p class="flabel note" id="ef-retired-target"></p><div class="fctl"><button class="pbtn" id="ef-retired-adopt" type="button"></button></div></div>
      <div class="frow frow-action"><p class="flabel note" id="ef-retired-remove-help"></p><div class="fctl"><button class="pbtn" id="ef-retired-remove" type="button"></button></div></div>
    </div>
  </details>
  <details class="card" id="ef-detail"><summary><span id="ef-detail-title" role="heading" aria-level="2"></span></summary>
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
  'ef-reload': 'reload', ...FINDINGS_TEXT, 'ef-entities-title': 'entities', 'ef-search-label': 'search',
  'ef-add-label': 'entityId', 'ef-add': 'addPin', 'ef-entities-help': 'entitiesHelp',
  'ef-no-entities': 'noEntities', 'ef-previous': 'previous', 'ef-next': 'next', 'ef-about-label': 'about',
  'ef-detail-title': 'details',
  'ef-discovery-title': 'discoveryTitle', 'ef-discovery-help': 'discoveryHelp', 'ef-add-only-label': 'addOnly', 'ef-add-only-help': 'addOnlyHelp',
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
// Every edit persists one intent. Neither a stored choice nor a read snapshot is panel-serving evidence.
export class EntityFilter {
  #root; #host; #active = false; #dashboards = []; #dashboard = ''; #doc = null;
  #busy = false; #writeRequest = null; #needsReload = false; #result = null; #query = '';
  #offset = 0; #findingsOffset = 0; #generation = 0;
  // The generation a live refresh is reading in. It locks nothing: an owner's action takes over from it.
  #refreshing = null;
  #subscription = null; #connection; #socketEpoch = 0; #dirty = false;
  #selected = new Map(); #sort = 'entity_id'; #descending = false;
  #retired = null; #archive = null; #retiredOffset = 0; #pinsOffset = 0; #retiredResult = null;
  #findings;
  #memory = null;
  // The document whose drawn card height was last handed to the memory; null when the card must settle again.
  #settled = null;
  // The read generation in which a server not yet restarted on this version refused the set keys; it is read
  // without them until a new generation (shown again, reconnected, another connection) asks again.
  #setsRefusedBy = null;
  #$ = id => this.#root.querySelector(`#${id}`);
  get #messages() { return frontendMessages('entityFilter', this.#host.hass()?.language); }
  #text(key, values = {}) { return formatFrontendMessage(this.#messages[key], values); }

  #current(generation, dashboard = this.#dashboard) {
    return this.#active && generation === this.#generation && dashboard === this.#dashboard
      && this.#connection === this.#host.hass()?.connection && this.#host.hass()?.user?.is_admin !== false;
  }

  constructor(root, host) {
    this.#root = root;
    this.#host = host;
    this.#findings = new FindingsCard(root, {
      hass: () => host.hass(),
      editable: () => this.#current(this.#generation) && !this.#busy && !this.#writeRequest ? this.#doc : null,
      reread: () => this.#reread(),
      store: (command, values) => this.#store(command, values, 'findingSaved', true),
    });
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
    this.#$('ef-add-only').addEventListener('change', event => this.#setAddOnly(event.target.checked));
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
      if (this.#needsReload !== true) this.#load();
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
    if (this.#active && this.#needsReload !== true) this.#load();
    this.#syncSubscription();
    this.render();
  }

  #syncSubscription() {
    // An admitted feed can stop silently; Reload/reconnect, rather than silence, establishes a new feed.
    if (!this.#active || this.#host.hass()?.user?.is_admin === false) return;
    const connection = this.#connection;
    if (this.#subscription && this.#subscription.connection === connection) return;
    // A request made while Home Assistant is away is sent when it is back, beside the one the reconnect makes.
    if (connection?.connected === false) return;
    const subscription = { connection, epoch: this.#socketEpoch, unsubscribe: null, unavailable: false };
    this.#subscription = subscription;
    // Install custody first: Core may send initial invalidation before subscribeMessage resolves.
    subscription.unsubscribe = Promise.resolve().then(() => {
      if (this.#subscription !== subscription) return null;
      if (!connection?.subscribeMessage) throw Error('subscription unavailable');
      return connection.subscribeMessage(event => {
        if (this.#subscription !== subscription || !this.#current(this.#generation)) return;
        // Something else on the page ended it by its number (see subscription_end.py); the new feed starts with a hint.
        if (event?.kind === 'ended') { this.#endSubscription(false); this.#syncSubscription(); return; }
        if (event?.type !== 'invalidate') return;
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
    if (this.#active && this.#dirty && !this.#busy && this.#refreshing !== this.#generation && !this.#writeRequest && !this.#needsReload) this.#load(true);
  }

  // Starts an owner's action. A live refresh still reading holds older facts: it is dropped, and read again afterwards.
  #begin() {
    if (this.#refreshing === this.#generation) { this.#generation++; this.#dirty = true; }
    this.#busy = true;
    return this.#generation;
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

  // A read lost with the connection left nothing in doubt, so it holds only until Home Assistant is back.
  #readFailure(error) {
    this.#failure(error);
    if (this.#connection?.connected === false) this.#needsReload = 'lost';
  }

  async #load(live = false) {
    const generation = ++this.#generation;
    const offset = live ? this.#offset : 0;
    const findingsOffset = live ? this.#findingsOffset : 0;
    if (!live) this.#clearRetired();
    this.#dirty = false;
    this.#needsReload = false;
    this.#busy = !live;
    this.#refreshing = live ? generation : null;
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
        if (!validDashboards(reply, listOffset, PAGE_SIZE)) throw Error('invalid document list');
        dashboards.push(...reply.documents.items);
        unavailable ||= Boolean(reply.unavailable);
        listOffset = reply.documents.next_offset;
      } while (listOffset !== null);
      this.#dashboards = dashboards;
      const chosen = this.#dashboard;
      this.#dashboard = dashboards.some(row => row.dashboard === this.#dashboard) ? this.#dashboard : dashboards[0]?.dashboard ?? '';
      if (this.#dashboard !== chosen) { this.#selected.clear(); this.#doc = null; }
      if (this.#dashboard) {
        // A refresh of the dashboard already shown leaves the last action's result alone, unless its analysis came or
        // went, or a later change was stored, which can undo what a success promised.
        const shown = this.#doc?.document;
        await this.#read(generation, this.#dashboard, offset, findingsOffset, {}, true);
        if (this.#current(generation)) {
          fresh = true;
          const read = this.#doc.document;
          const same = shown?.incarnation === read.incarnation && shown.edit_revision === read.edit_revision;
          if (shown?.analysis_available !== read.analysis_available || (!same && this.#result?.kind !== 'error')) this.#result = { kind: 'ok', key: 'refreshed' };
        }
      } else this.#result = { kind: 'error', key: unavailable ? 'unavailable' : 'noDashboards' };
    } catch (error) { if (this.#current(generation)) this.#readFailure(error); }
    finally {
      if (this.#current(generation)) {
        // No dashboards, an unavailable list or a failed read: the document shown before is no longer vouched for.
        if (!fresh) { this.#doc = null; this.#memory?.invalidate(); }
        this.#busy = false; this.#refreshing = null; this.render(); this.#drain();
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
    this.#begin();
    const generation = ++this.#generation;
    this.#dashboard = dashboard;
    this.#doc = null;
    this.#selected.clear();
    this.#findings.clear();
    this.#needsReload = false;
    this.#query = '';
    this.#$('ef-search').value = '';
    this.#result = { kind: 'busy', key: 'loading' };
    this.render();
    this.#reserve();
    try {
      await this.#read(generation, dashboard, 0, 0);
      if (this.#current(generation, dashboard)) this.#result = null;
    } catch (error) { if (this.#current(generation, dashboard)) this.#readFailure(error); }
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
        ...(refused ? {} : { finding_sets: true, finding_cards: this.#findings.pages() }),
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
    if (!validDocument(reply, dashboard, fence) || !validPage(reply.entities, offset, PAGE_SIZE)
      || !validPage(reply.findings, findingsOffset, FINDINGS_SIZE) || !reply.entities.items.every(validEntity)) throw Error('invalid document page');
    const doc = reply.document;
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
    if (this.#findings.settle(reply)) {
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
    const dashboard = this.#dashboard;
    // During a refresh the shown snapshot may already be replaced, so the page is read from the new one.
    const replaced = this.#refreshing === this.#generation;
    const fence = replaced ? {} : { incarnation: this.#doc.document.incarnation, snapshot: this.#doc.snapshot };
    const generation = this.#begin();
    this.#result = { kind: 'busy', key: 'loading' };
    this.render();
    try {
      await this.#read(generation, dashboard, offset, findingsOffset, fence, replaced);
      if (this.#current(generation, dashboard)) this.#result = null;
    } catch (error) { if (this.#current(generation, dashboard)) this.#readFailure(error); }
    finally { if (this.#current(generation, dashboard)) { this.#busy = false; this.render(); this.#drain(); } }
  }

  #addPin() {
    if (!this.#active || this.#busy || !this.#doc) return;
    const id = this.#$('ef-add-id').value.trim();
    if (!validEntityId(id)) {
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
    }, 'saved', Boolean(row));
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
    if (!items.length) return;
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

  async #setAddOnly(on) {
    if (this.#active && !this.#busy && !this.#writeRequest && !this.#needsReload && this.#doc) {
      await this.#store('set_add_only', { add_only: on }, 'addOnlySaved', true);
    } else this.render();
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

  // Reads the page shown again, for the findings card's own pages. The same snapshot fence as the entity pager; a
  // read already running is followed by a reload.
  #reread() {
    if (!this.#active) return;
    if (this.#doc && !this.#busy && !this.#writeRequest && !this.#needsReload) this.#page(this.#offset, this.#findingsOffset);
    else { this.#dirty = true; this.#drain(); }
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
    const generation = this.#begin();
    const dashboard = this.#dashboard;
    if (!locator) this.#retired = null;
    this.#archive = null;
    this.#retiredResult = { kind: 'busy', key: 'loading' };
    this.render();
    try {
      const reply = await this.#call(locator ? 'retired/get' : 'retired/list', {
        offset, limit: RETIRED_SIZE, ...(snapshot ? { snapshot } : {}),
        ...(locator ? { dashboard: locator.dashboard, retired_incarnation: locator.incarnation } : {}),
      });
      if (!this.#current(generation, dashboard)) return;
      if (locator) {
        if (!validArchive(reply, locator, offset, RETIRED_SIZE, snapshot, snapshot ? previous.pins.total : undefined)) throw Error('invalid retired pin page');
        this.#archive = reply;
        this.#pinsOffset = offset;
        // The preview's own lines appear together with it, so the outcome is said in the card's status line.
        // That line sits above the list's own count, so a pin count names its dashboard.
        const { items, total } = reply.pins;
        this.#retiredResult = total ? { kind: 'ok', key: 'page', about: reply.document.dashboard,
          values: { first: items.length ? offset + 1 : 0, last: offset + items.length, total } }
          : { kind: 'ok', key: 'retiredNoPins' };
      } else {
        if (!validCatalogue(reply, offset, RETIRED_SIZE, snapshot, snapshot ? previous.retired.total : undefined)) throw Error('invalid retired catalogue');
        this.#retired = reply;
        this.#retiredOffset = offset;
        this.#retiredResult = null;
      }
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
    let generation = this.#generation;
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
    generation = this.#begin();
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
        if (!validCatalogue(catalogue, offset, RETIRED_SIZE, token, total)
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
        // Said on the page as well: a reconnect clears the retired card but not the Reload hold.
        this.#failure(error);
        this.#retiredResult = this.#result;
      }
    } finally { if (this.#current(generation, dashboard)) { this.#busy = false; this.render(); this.#drain(); } }
  }

  async #store(command, values, success, preservePage = false) {
    if (this.#needsReload) return false;
    const refreshing = this.#refreshing === this.#generation;
    const generation = this.#begin();
    const dashboard = this.#dashboard;
    const before = this.#doc;
    const doc = before.document;
    const offset = preservePage ? this.#offset : 0;
    const findingsOffset = preservePage ? this.#findingsOffset : 0;
    const adopting = command === 'retired/adopt_pins';
    const activating = command === 'activate_exclusion';
    const clearing = command === 'clear_observed';
    const bulk = command === 'set_modes';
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
      if (!confirmsWrite(reply, command, values, dashboard, before, this.#archive?.pins.total)) throw Error('unconfirmed storage');
      // Drop the old snapshot and its proofs before reading the newly stored facts.
      this.#doc = null;
      await this.#read(generation, dashboard, offset, findingsOffset, { incarnation: doc.incarnation }, preservePage);
      if (!this.#current(generation, dashboard)) return false;
      if (!confirmsReadback(this.#doc, reply, command, values)) throw Error('unconfirmed storage readback');
      const skipped = bulk ? reply.skipped ?? 0 : 0;
      this.#result = { kind: 'ok', key: skipped ? 'bulkSavedSkippedOther' : success, ...(adopting ? { values: {
        added: reply.added, already: reply.already_pinned, skipped: reply.skipped_excluded,
      } } : bulk ? { values: { changed: reply.changed, requested: reply.requested, skipped } } : {}) };
      if (adopting) this.#retiredResult = this.#result;
      return true;
    } catch (error) {
      if (this.#current(generation, dashboard)) {
        this.#failure(error, !adopting && !activating && !clearing);
        // Refused for a change the interrupted refresh was bringing: nothing was stored, and that refresh now runs again.
        if (refreshing && ['conflict', 'exclusion_confirmation_required'].includes(error?.code)) { this.#doc = before; this.#needsReload = false; }
        // The stored choices are unknown after a refused or unconfirmed bulk edit that forces a reload.
        if (bulk && this.#needsReload) this.#selected.clear();
        if (adopting) this.#retiredResult = this.#result;
      }
    }
    finally { if (this.#current(generation, dashboard)) { this.#busy = false; this.render(); this.#drain(); } }
  }

  // A single page needs no Previous or Next; the count stays. Each pair's name says what it pages.
  #pager(prefix, about, offset, next) {
    const single = offset === 0 && next === null;
    for (const key of ['previous', 'next']) {
      const button = this.#$(`${prefix}-${key}`);
      setHidden(button, single);
      setAttr(button, 'aria-label', `${this.#messages[key]}: ${about}`);
    }
  }

  #renderRetired() {
    const messages = this.#messages;
    const busy = this.#busy || Boolean(this.#writeRequest);
    const result = this.#retiredResult;
    setText(this.#$('ef-retired-status'), result ? `${result.about ? `${result.about}: ` : ''}${this.#text(result.key, result.values)}` : '');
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
        const about = `${locator.dashboard}, ${new Date(locator.retired_at).toLocaleString()}`;
        const controls = node('div', undefined, 'fctl');
        const inspect = node('button', messages.retiredInspect, 'pbtn');
        inspect.setAttribute('type', 'button'); inspect.setAttribute('data-action', 'inspect');
        inspect.setAttribute('aria-label', `${messages.retiredInspect}: ${about}`);
        inspect.addEventListener('click', () => this.#readRetired(current(), 0, true, row));
        controls.append(inspect);
        row.controls = { inspect };
        if (locator.removal) {
          label.append((factLine(this.#text('retiredRemovalMarker', {
            actor: locator.removal.actor, time: new Date(locator.removal.at).toLocaleString(),
          }))));
          const retry = node('button', messages.retiredRemoveRetry, 'pbtn');
          retry.setAttribute('type', 'button'); retry.setAttribute('data-action', 'retry-remove');
          retry.setAttribute('aria-label', `${messages.retiredRemoveRetry}: ${about}`);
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
    for (const [prefix, about, page, offset] of [
      ['ef-retired', messages.retiredTitle, this.#retired?.retired, this.#retiredOffset],
      ['ef-retired-pins', this.#archive?.document.dashboard ?? '', this.#archive?.pins, this.#pinsOffset],
    ]) {
      setText(this.#$(prefix + '-page'), page ? this.#text('page', {
        first: page.items.length ? offset + 1 : 0, last: offset + page.items.length, total: page.total,
      }) : '');
      setDisabled(this.#$(prefix + '-previous'), busy || !page || offset === 0);
      setDisabled(this.#$(prefix + '-next'), busy || !page || page.next_offset === null);
      this.#pager(prefix, about, offset, page ? page.next_offset : null);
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
    setAttr(this.#$('ef-select-page'), 'aria-label', this.#messages.selectPage);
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
      this.#pager('ef', this.#messages.entities, 0, null);
      setHidden(this.#$('ef-no-entities'), true);
      return;
    }
    const messages = this.#messages;
    const states = this.#host.hass()?.states;
    const language = this.#host.hass()?.language;
    const items = this.#shown();
    // A row is rebuilt only when its entity's facts, name or language change; traffic figures and the
    // selection are written into the kept row below.
    const nameOf = item => states?.[item.entity_id]?.attributes?.friendly_name;
    const rows = keyedRows(list, items, item => item.entity_id, item => rowSignature(item, nameOf(item), language),
      (item, current) => entityRow(item, current, nameOf(item), messages, {
        select: (row, on) => { if (on) this.#selected.set(row.entity_id, row); else this.#selected.delete(row.entity_id); this.#renderEntities(); },
        setMode: (mode, row) => this.#setMode(row.entity_id, mode, row),
        activate: (row, line) => this.#activateInactive(row, line),
      }));
    const available = this.#doc.volume?.available === true;
    for (const row of rows) updateRow(row, { selected: this.#selected.has(row.item.entity_id), locked: this.#busy || this.#needsReload, available, language, messages });
    const selected = this.#selected.size;
    setText(this.#$('ef-selected'), selected ? formatFrontendPlural(messages, 'selected', 'selectedOther', selected, { count: selected }) : messages.selectedNone);
    const page = this.#$('ef-select-page');
    const picked = items.filter(item => this.#selected.has(item.entity_id)).length;
    page.checked = items.length > 0 && picked === items.length;
    page.indeterminate = picked > 0 && picked < items.length;
    setDisabled(page, this.#busy || this.#needsReload || !items.length);
    const editable = !this.#busy && !this.#needsReload;
    for (const mode of MODES) setDisabled(this.#$('ef-bulk-' + mode), !editable || !selected);
    for (const sort of SORTS) {
      const header = this.#$('ef-sort-' + sort);
      const sorted = sort === this.#sort;
      setAttr(header, 'class', sorted ? 'sorted' : '');
      setAttr(header, 'data-dir', sorted ? (this.#descending ? 'desc' : 'asc') : '');
      setAttr(this.#$('ef-th-' + sort), 'aria-sort', sorted ? (this.#descending ? 'descending' : 'ascending') : null);
    }
    setText(this.#$('ef-volume-note'), available ? messages.volumeNote : messages.volumeUnavailable);
    setHidden(this.#$('ef-no-entities'), items.length !== 0);
    setText(this.#$('ef-page'), this.#text('page', { first: this.#doc.entities.items.length ? this.#offset + 1 : 0,
      last: this.#offset + this.#doc.entities.items.length, total: this.#doc.entities.total }));
    setDisabled(this.#$('ef-previous'), this.#busy || this.#offset === 0);
    setDisabled(this.#$('ef-next'), this.#busy || this.#doc.entities.next_offset === null);
    this.#pager('ef', messages.entities, this.#offset, this.#doc.entities.next_offset);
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
    const addOnly = this.#doc?.document.add_only;
    // A server not yet restarted on this version has no such choice.
    setHidden(this.#$('ef-add-only-row'), typeof addOnly !== 'boolean');
    setDisabled(this.#$('ef-add-only'), this.#busy || Boolean(this.#writeRequest) || this.#needsReload);
    // The switch keeps the choice being saved, then shows what is stored.
    if (this.#doc && !this.#busy) this.#$('ef-add-only').checked = addOnly === true;
    // The entity card is there before the data: a dashboard has at least zero entities.
    for (const id of ['ef-discovery', 'ef-findings-card', 'ef-detail']) setHidden(this.#$(id), !this.#doc);
    const result = this.#result?.kind === 'ok' && !['findingSaved', 'retiredSaved', 'inactiveSaved', 'observedCleared', 'addOnlySaved'].includes(this.#result.key) && this.#doc && !this.#doc.document.analysis_available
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
    const facts = doc ? documentFacts(doc, messages) : {};
    for (const id of FACT_IDS) setText(this.#$(id), facts[id] ?? '');
    this.#findings.render(messages, this.#doc, this.#busy || this.#needsReload);
  }
}
