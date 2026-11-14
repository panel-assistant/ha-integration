import { frontendMessages, formatFrontendMessage } from './frontend-localization.mjs';

const PREFIX = 'panel_assistant/entity_filter/document/';
const PAGE_SIZE = 100;
const FINDINGS_SIZE = 50;
const MODES = ['automatic', 'pinned', 'excluded'];
const ENTITY_ID = /^[a-z0-9_]+\.[a-z0-9_]+$/;
const PROOF = /^[a-f0-9]{64}$/;
const ERRORS = {
  invalid_entity_id: 'invalidEntity', invalid_edit: 'invalidEdit', result_limit: 'invalidEdit',
  conflict: 'conflict', stale_revision: 'conflict', snapshot_changed: 'snapshotChanged',
  stale_incarnation: 'staleIncarnation', unknown_dashboard: 'unknownDashboard', not_found: 'unknownDashboard',
  unknown_entity: 'unknownEntity', exclusion_confirmation_required: 'confirmationRequired',
  finding_not_found: 'findingChanged', finding_not_acceptable: 'findingNotAcceptable',
  acceptance_confirmation_required: 'findingConfirmationRequired',
  analysis_unavailable: 'unavailable', storage_error: 'storageError', unauthorized: 'unauthorized',
};

// Keep the entity list first and the longer explanation and diagnostic sections folded away.
export const ENTITY_FILTER_MARKUP = `<div id="all-entities" hidden>
  <section class="card"><h2 id="ef-title"></h2>
    <div class="notice"><span class="pill" id="ef-preview-label"></span><details class="disclosure" id="ef-about"><summary id="ef-about-label"></summary><p class="note" id="ef-notice"></p></details></div>
    <div class="frow frow-action"><div class="flabel"><label for="ef-dashboard"><span id="ef-dashboard-label"></span></label><small class="muted" id="ef-status" role="status" aria-live="polite"></small><small class="muted" id="ef-live-status" role="status" aria-live="polite"></small></div><div class="fctl"><select id="ef-dashboard"></select><button class="pbtn" id="ef-reload" type="button"></button></div></div>
  </section>
  <details class="card" id="ef-entities-card"><summary id="ef-entities-title"></summary>
    <div class="frow"><label class="flabel" for="ef-search"><span id="ef-search-label"></span></label><div class="fctl"><input id="ef-search" type="search" autocomplete="off" spellcheck="false"></div></div>
    <div class="frow"><label class="flabel" for="ef-add-id"><span id="ef-add-label"></span></label><div class="fctl"><input id="ef-add-id" type="text" autocomplete="off" spellcheck="false" maxlength="255"><button class="pbtn" id="ef-add" type="button"></button></div></div>
    <p class="note" id="ef-entities-help"></p>
    <div id="ef-entities"></div>
    <p class="muted" id="ef-no-entities"></p>
    <div class="frow frow-action"><p id="ef-page" class="flabel muted"></p><div class="fctl"><button class="pbtn" id="ef-previous" type="button"></button><button class="pbtn" id="ef-next" type="button"></button></div></div>
  </details>
  <details class="card" id="ef-findings-card"><summary><span id="ef-findings-title"></span><span class="pill" id="ef-findings-count"></span></summary>
    <p id="ef-findings-help" class="note"></p>
    <div id="ef-findings"></div>
    <p id="ef-no-findings" class="muted"></p>
    <div class="frow frow-action"><p id="ef-findings-page" class="flabel muted"></p><div class="fctl"><button class="pbtn" id="ef-findings-previous" type="button"></button><button class="pbtn" id="ef-findings-next" type="button"></button></div></div>
  </details>
  <details class="card" id="ef-detail"><summary id="ef-detail-title"></summary>
    <p class="note" id="ef-dashboard-title"></p>
    <p class="note" id="ef-summary"></p>
    <p class="note" id="ef-analyzed"></p>
  </details>
</div>`;

// Storage is a convenience: when it throws, the defaults apply to this view.
const OPEN_KEY = 'panel_assistant.entity_filter.open';
const OPEN_DEFAULTS = { 'ef-about': false, 'ef-entities-card': true, 'ef-findings-card': false, 'ef-detail': false };
const TEXT = {
  'ef-preview-label': 'prototype', 'ef-notice': 'notice', 'ef-title': 'title', 'ef-dashboard-label': 'dashboard',
  'ef-reload': 'reload', 'ef-findings-title': 'findings', 'ef-findings-help': 'findingsHelp',
  'ef-no-findings': 'noFindings', 'ef-entities-title': 'entities', 'ef-search-label': 'search',
  'ef-add-label': 'entityId', 'ef-add': 'addPin', 'ef-entities-help': 'entitiesHelp',
  'ef-no-entities': 'noEntities', 'ef-previous': 'previous', 'ef-next': 'next', 'ef-about-label': 'about',
  'ef-findings-previous': 'previous', 'ef-findings-next': 'next', 'ef-detail-title': 'details',
};
const node = (tag, text, className) => {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.setAttribute('class', className);
  return element;
};
const integer = value => Number.isSafeInteger(value) && value >= 0;
const validPage = (page, offset, limit) => page && Array.isArray(page.items) && integer(page.total)
  && page.items.length === Math.min(limit, Math.max(0, page.total - offset))
  && page.next_offset === (offset + limit < page.total ? offset + limit : null);
const modeOf = row => row.excluded ? 'excluded' : row.pinned ? 'pinned' : 'automatic';
const findingIdentity = finding => typeof finding.id === 'string' && PROOF.test(finding.id)
  && ['present', 'acknowledged', 'accepted', 'acceptance_stale'].every(key => typeof finding[key] === 'boolean');
const canAccept = (finding, doc) => finding.present && finding.type === 'broad_selector'
  && integer(finding.size) && !finding.accepted && doc.analysis_available === true && !doc.unavailable
  && typeof finding.acceptance_confirmation === 'string' && PROOF.test(finding.acceptance_confirmation);

// Every edit persists one intent. Neither a stored choice nor a read snapshot is panel-serving evidence.
export class EntityFilter {
  #root; #host; #active = false; #dashboards = []; #dashboard = ''; #doc = null;
  #busy = false; #writeRequest = null; #needsReload = false; #result = null; #query = '';
  #offset = 0; #findingsOffset = 0; #generation = 0;
  #subscription = null; #connection; #socketEpoch = 0; #dirty = false;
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
      if (this.#active) this.#renderEntities();
    });
    this.#$('ef-add').addEventListener('click', () => this.#addPin());
    this.#$('ef-add-id').addEventListener('keydown', event => {
      if (event.key === 'Enter') { event.preventDefault(); this.#addPin(); }
    });
    this.#$('ef-previous').addEventListener('click', () => this.#page(Math.max(0, this.#offset - PAGE_SIZE), this.#findingsOffset));
    this.#$('ef-next').addEventListener('click', () => {
      if (this.#doc?.entities.next_offset !== null) this.#page(this.#doc?.entities.next_offset, this.#findingsOffset);
    });
    this.#$('ef-findings-previous').addEventListener('click', () => this.#page(this.#offset, Math.max(0, this.#findingsOffset - FINDINGS_SIZE)));
    this.#$('ef-findings-next').addEventListener('click', () => {
      if (this.#doc?.findings.next_offset !== null) this.#page(this.#offset, this.#doc?.findings.next_offset);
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
    this.#$('all-entities').hidden = true;
  }

  reconnected() {
    this.#socketEpoch++;
    this.#endSubscription(false);
    this.#generation++;
    this.#busy = false;
    this.#doc = null;
    this.#connection = this.#host.hass()?.connection;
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
    this.#dirty = false;
    this.#doc = null;
    this.#needsReload = false;
    this.#busy = true;
    this.#result = { kind: 'busy', key: 'loading' };
    this.render();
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
      this.#dashboard = dashboards.some(row => row.dashboard === this.#dashboard) ? this.#dashboard : dashboards[0]?.dashboard ?? '';
      if (this.#dashboard) {
        await this.#read(generation, this.#dashboard, offset, findingsOffset, {}, true);
        if (this.#current(generation)) this.#result = { kind: 'ok', key: 'refreshed' };
      } else this.#result = { kind: 'error', key: unavailable ? 'unavailable' : 'noDashboards' };
    } catch (error) { if (this.#current(generation)) this.#failure(error); }
    finally { if (this.#current(generation)) { this.#busy = false; this.render(); this.#drain(); } }
  }

  async #open(dashboard) {
    if (!this.#active || this.#busy || !this.#dashboards.some(row => row.dashboard === dashboard)) return;
    const generation = ++this.#generation;
    this.#dashboard = dashboard;
    this.#doc = null;
    this.#needsReload = false;
    this.#query = '';
    this.#$('ef-search').value = '';
    this.#busy = true;
    this.#result = { kind: 'busy', key: 'loading' };
    this.render();
    try {
      await this.#read(generation, dashboard, 0, 0);
      if (this.#current(generation, dashboard)) this.#result = null;
    } catch (error) { if (this.#current(generation, dashboard)) this.#failure(error); }
    finally { if (this.#current(generation, dashboard)) { this.#busy = false; this.render(); this.#drain(); } }
  }

  async #read(generation, dashboard, offset, findingsOffset, fence = {}, clamp = false) {
    const reply = await this.#call('get', {
      dashboard, offset, limit: PAGE_SIZE, findings_offset: findingsOffset, findings_limit: FINDINGS_SIZE, ...fence,
    });
    if (!this.#current(generation, dashboard)) return;
    const doc = reply?.document;
    if (reply?.read_only !== true || reply.serving !== false || !PROOF.test(reply.snapshot)
      || doc?.dashboard !== dashboard || typeof doc.incarnation !== 'string' || !doc.incarnation
      || !integer(doc.edit_revision) || !integer(doc.revision)
      || !validPage(reply.entities, offset, PAGE_SIZE) || !validPage(reply.findings, findingsOffset, FINDINGS_SIZE)
      || !reply.entities.items.every(row => typeof row.entity_id === 'string' && row.entity_id.length <= 255 && ENTITY_ID.test(row.entity_id)
        && ['static', 'candidate', 'pinned', 'excluded', 'observed'].every(key => typeof row[key] === 'boolean'))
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
    this.#doc = reply;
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

  async #setFinding(finding, action, row) {
    if (!this.#current(this.#generation) || this.#busy || this.#writeRequest || !this.#doc
      || !Array.from(this.#$('ef-findings').children).includes(row)
      || !this.#doc.findings.items.includes(finding) || !findingIdentity(finding)) return;
    if (action === 'acknowledge' && (!finding.present || finding.acknowledged)) return;
    if (action === 'restore' && !(finding.acknowledged || finding.accepted || finding.acceptance_stale || !finding.present)) return;
    if (!['acknowledge', 'accept', 'restore'].includes(action)) return;
    if (action === 'accept' && (!canAccept(finding, this.#doc.document)
      || !window.confirm(this.#text('findingAcceptConfirm', { size: finding.size, source: finding.source })))) return;
    await this.#store('set_finding', {
      finding_id: finding.id, action,
      ...(action === 'accept' ? { acceptance_confirmation: finding.acceptance_confirmation } : {}),
    }, 'findingSaved', true);
  }

  async #store(command, values, success, preservePage = false) {
    const generation = this.#generation;
    const dashboard = this.#dashboard;
    const doc = this.#doc.document;
    const offset = preservePage ? this.#offset : 0;
    const findingsOffset = preservePage ? this.#findingsOffset : 0;
    this.#busy = true;
    this.#result = { kind: 'busy', key: 'saving' };
    this.render();
    try {
      const request = this.#writeRequest = this.#call(command, {
        dashboard, incarnation: doc.incarnation, edit_revision: doc.edit_revision, ...values,
      });
      let reply;
      try { reply = await request; }
      finally { if (this.#writeRequest === request) this.#writeRequest = null; }
      if (!this.#current(generation, dashboard)) return false;
      const identity = command === 'set_mode' ? ['entity_id', 'mode'] : ['finding_id', 'action'];
      if (reply?.stored !== true || reply.serving !== false || reply.dashboard !== dashboard
        || reply.incarnation !== doc.incarnation || !identity.every(key => reply[key] === values[key])
        || typeof reply.changed !== 'boolean' || !integer(reply.edit_revision)
        || reply.edit_revision !== doc.edit_revision + (reply.changed ? 1 : 0)
        || !integer(reply.revision) || reply.revision < doc.revision) throw Error('unconfirmed storage');
      // Drop the old snapshot and its proofs before reading the newly stored facts.
      this.#doc = null;
      await this.#read(generation, dashboard, offset, findingsOffset, { incarnation: doc.incarnation }, preservePage);
      if (!this.#current(generation, dashboard)) return false;
      if (this.#doc.document.edit_revision < reply.edit_revision) throw Error('stale storage readback');
      this.#result = { kind: 'ok', key: success };
      return true;
    } catch (error) { if (this.#current(generation, dashboard)) this.#failure(error, true); }
    finally { if (this.#current(generation, dashboard)) { this.#busy = false; this.render(); this.#drain(); } }
  }

  #renderEntities() {
    const list = this.#$('ef-entities'); list.replaceChildren();
    if (!this.#doc) {
      this.#$('ef-page').textContent = '';
      this.#$('ef-previous').disabled = true;
      this.#$('ef-next').disabled = true;
      this.#$('ef-no-entities').hidden = true;
      return;
    }
    const messages = this.#messages;
    const query = this.#query.trim().toLowerCase();
    const items = this.#doc.entities.items.filter(row => !query
      || `${row.entity_id} ${this.#host.hass()?.states?.[row.entity_id]?.attributes?.friendly_name ?? ''}`.toLowerCase().includes(query));
    for (const item of items) {
      const id = item.entity_id;
      const row = node('div', undefined, 'frow');
      const identity = node('div', undefined, 'flabel');
      const name = this.#host.hass()?.states?.[id]?.attributes?.friendly_name;
      identity.append(node('span', name || id));
      const reasons = [item.static ? messages.configReference : null, item.candidate ? messages.candidate : null,
        item.observed ? messages.observed : null].filter(Boolean);
      if (!reasons.length) reasons.push(messages.manual);
      identity.append(node('small', [...(name ? [id] : []), ...reasons].join(' · ')));
      const select = node('select');
      select.setAttribute('aria-label', this.#text('modeFor', { entity: id }));
      select.setAttribute('data-entity', id);
      for (const mode of MODES) {
        const option = node('option', messages[mode]); option.value = mode; select.append(option);
      }
      select.value = modeOf(item);
      select.disabled = this.#busy;
      select.addEventListener('change', event => this.#setMode(id, event.target.value, item));
      const control = node('div', undefined, 'fctl'); control.append(select);
      row.append(identity, control); list.append(row);
    }
    this.#$('ef-no-entities').hidden = items.length !== 0;
    this.#$('ef-page').textContent = this.#text('page', { first: this.#doc.entities.items.length ? this.#offset + 1 : 0,
      last: this.#offset + this.#doc.entities.items.length, total: this.#doc.entities.total });
    this.#$('ef-previous').disabled = this.#busy || this.#offset === 0;
    this.#$('ef-next').disabled = this.#busy || this.#doc.entities.next_offset === null;
  }

  render() {
    if (this.#host.hass()?.user?.is_admin === false) { this.hide(); return; }
    this.#$('all-entities').hidden = !this.#active;
    if (!this.#active) return;
    const messages = this.#messages;
    for (const [id, key] of Object.entries(TEXT)) this.#$(id).textContent = messages[key];
    const picker = this.#$('ef-dashboard');
    const signature = JSON.stringify(this.#dashboards.map(row => row.dashboard));
    if (picker.dataset.options !== signature) {
      picker.dataset.options = signature; picker.replaceChildren();
      for (const dashboard of this.#dashboards) {
        const option = node('option', dashboard.dashboard); option.value = dashboard.dashboard; picker.append(option);
      }
    }
    picker.value = this.#dashboard;
    picker.disabled = this.#busy || this.#needsReload || !this.#dashboards.length;
    this.#$('ef-reload').disabled = this.#busy;
    for (const id of ['ef-add', 'ef-add-id', 'ef-search']) this.#$(id).disabled = this.#busy || !this.#doc;
    for (const id of ['ef-entities-card', 'ef-findings-card', 'ef-detail']) this.#$(id).hidden = !this.#doc;
    const result = this.#result?.kind === 'ok' && this.#result.key !== 'findingSaved' && this.#doc && !this.#doc.document.analysis_available
      ? { kind: 'error', key: 'unavailable' } : this.#result ?? (this.#doc && !this.#doc.document.analysis_available ? { kind: 'error', key: 'unavailable' } : null);
    this.#$('ef-status').textContent = result ? messages[result.key] : '';
    this.#$('ef-status').setAttribute('data-kind', result?.kind ?? '');
    this.#$('ef-live-status').textContent = this.#subscription?.unavailable ? messages.liveUnavailable : '';
    this.#renderEntities();
    const findings = this.#$('ef-findings'); findings.replaceChildren();
    this.#$('ef-dashboard-title').textContent = this.#dashboard;
    this.#$('ef-summary').textContent = '';
    this.#$('ef-analyzed').textContent = '';
    this.#$('ef-findings-count').textContent = '';
    this.#$('ef-findings-page').textContent = '';
    this.#$('ef-findings-previous').disabled = true;
    this.#$('ef-findings-next').disabled = true;
    this.#$('ef-no-findings').hidden = true;
    if (!this.#doc) return;
    const doc = this.#doc.document;
    this.#$('ef-summary').textContent = this.#text('summary', { static: doc.counts?.static ?? 0,
      candidates: doc.counts?.candidates ?? 0, pins: doc.counts?.pins ?? 0, exclusions: doc.counts?.exclusions ?? 0 });
    this.#$('ef-analyzed').textContent = doc.analyzed_at
      ? this.#text('analyzedAt', { time: new Date(doc.analyzed_at).toLocaleString(), revision: doc.revision }) : messages.notAnalyzed;
    this.#$('ef-findings-count').textContent = String(this.#doc.findings.total);
    this.#$('ef-no-findings').hidden = this.#doc.findings.items.length !== 0;
    this.#$('ef-findings-page').textContent = this.#text('page', { first: this.#doc.findings.items.length ? this.#findingsOffset + 1 : 0,
      last: this.#findingsOffset + this.#doc.findings.items.length, total: this.#doc.findings.total });
    this.#$('ef-findings-previous').disabled = this.#busy || this.#findingsOffset === 0;
    this.#$('ef-findings-next').disabled = this.#busy || this.#doc.findings.next_offset === null;
    for (const finding of this.#doc.findings.items) {
      const row = node('div', undefined, 'frow frow-compact');
      const about = node('div', undefined, 'flabel');
      about.append(node('span', String(finding.type ?? '').replaceAll('_', ' ')), node('small', finding.reason));
      about.append(node('small', this.#text('findingSource', { view: finding.view ?? messages.dashboard, source: finding.source })));
      if (finding.size !== null && finding.size !== undefined) about.append(node('small', finding.limit == null
        ? this.#text('findingSize', { size: finding.size }) : this.#text('findingLimit', { size: finding.size, limit: finding.limit })));
      row.append(about);
      if (findingIdentity(finding)) {
        row.setAttribute('data-finding', finding.id);
        row.setAttribute('class', 'frow frow-action');
        const states = [finding.acknowledged ? messages.findingAcknowledged : null,
          finding.accepted ? messages.findingAccepted : null, finding.acceptance_stale ? messages.findingStale : null,
          !finding.present ? messages.findingAbsent : null].filter(Boolean);
        about.append(node('small', states.length ? states.join(' · ') : messages.findingPending));
        const controls = node('div', undefined, 'fctl');
        const actions = [finding.present && !finding.acknowledged ? 'acknowledge' : null,
          canAccept(finding, doc) ? 'accept' : null,
          finding.acknowledged || finding.accepted || finding.acceptance_stale || !finding.present ? 'restore' : null].filter(Boolean);
        for (const action of actions) {
          const button = node('button', messages[{ acknowledge: 'findingAcknowledge', accept: 'findingAccept', restore: 'findingRestore' }[action]], 'pbtn');
          button.setAttribute('type', 'button'); button.setAttribute('data-action', action);
          button.disabled = this.#busy;
          button.addEventListener('click', () => this.#setFinding(finding, action, row));
          controls.append(button);
        }
        row.append(controls);
      }
      findings.append(row);
    }
  }
}
