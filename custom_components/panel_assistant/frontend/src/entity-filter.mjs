import { frontendMessages, formatFrontendMessage } from './frontend-localization.mjs';

const PREFIX = 'panel_assistant/entity_filter/';
const PAGE_SIZE = 100;
const ERRORS = {
  invalid_entity_id: 'invalidEntity', stale_revision: 'conflict', unknown_dashboard: 'unknownDashboard',
  exclusion_confirmation_required: 'confirmationRequired', analysis_unavailable: 'unavailable', invalid_edit: 'invalidEdit',
};

export const ENTITY_FILTER_CSS = `
  .all #all-entities{max-width:920px}
  .all #all-entities .card{max-width:none}
  .ef-toolbar{display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin:0 0 12px}
  .ef-toolbar label{display:flex;flex:1 1 180px;flex-direction:column;gap:5px;font-size:.9rem;color:var(--dim);min-width:0}
  .ef-toolbar select,.ef-toolbar input{box-sizing:border-box;width:100%;height:36px;background:var(--input-bg2);border:1px solid var(--border2);color:var(--text);border-radius:6px;padding:0 8px;min-width:0}
  .ef-toolbar .pbtn{align-self:flex-end;min-height:36px}
  .ef-summary{font-size:.9rem;line-height:1.5;margin:0 0 10px;color:var(--dim);overflow-wrap:anywhere}
  .ef-row{display:flex;align-items:center;flex-wrap:wrap;gap:8px 12px;padding:10px 0;border-top:1px solid var(--config-divider)}
  .ef-identity{flex:1 1 220px;min-width:0;overflow-wrap:anywhere}
  .ef-identity strong,.ef-identity small{display:block}
  .ef-identity small{font-size:.8rem;color:var(--dim);line-height:1.5}
  .ef-mode{box-sizing:border-box;max-width:100%;height:34px;min-width:120px;background:var(--input-bg2);border:1px solid var(--border2);border-radius:6px;color:var(--text);padding:0 8px}
  .ef-finding{border-top:1px solid var(--config-divider);padding:10px 0;overflow-wrap:anywhere}
  .ef-finding p{margin:3px 0;font-size:.85rem;color:var(--dim)}
  .ef-finding label{display:flex;align-items:center;gap:7px;font-size:.85rem;margin-top:7px}
  .ef-finding input{accent-color:var(--primary)}
  .ef-pager{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;margin-top:12px}
  .ef-pager p{margin:0;font-size:.85rem;color:var(--dim)}
  #ef-status{overflow-wrap:anywhere;min-height:1.5em}
  #ef-status[data-kind=error]{color:var(--log-error)}
`;

export const ENTITY_FILTER_MARKUP = `<div id="all-entities" hidden>
  <p class="notice"><span class="pill" id="ef-preview-label"></span><span id="ef-notice"></span></p>
  <section class="card"><h2 id="ef-title"></h2>
    <div class="ef-toolbar"><label><span id="ef-dashboard-label"></span><select id="ef-dashboard"></select></label><button class="pbtn" id="ef-analyze" type="button"></button></div>
    <p class="ef-summary" id="ef-dashboard-title"></p>
    <p class="ef-summary" id="ef-summary"></p><p class="ef-summary" id="ef-analyzed"></p>
    <div class="ef-toolbar"><button class="pbtn primary" id="ef-save" type="button"></button><button class="pbtn" id="ef-discard" type="button"></button><span id="ef-dirty" class="help"></span></div>
    <p class="help" id="ef-status" role="status" aria-live="polite"></p>
  </section>
  <section class="card" id="ef-findings-card"><h2 id="ef-findings-title"></h2><p id="ef-findings-help" class="help"></p><div id="ef-findings"></div><p id="ef-no-findings" class="help"></p></section>
  <section class="card" id="ef-entities-card"><h2 id="ef-entities-title"></h2>
    <div class="ef-toolbar"><label><span id="ef-search-label"></span><input id="ef-search" type="search" autocomplete="off" spellcheck="false"></label></div>
    <div class="ef-toolbar"><label><span id="ef-add-label"></span><input id="ef-add-id" type="text" autocomplete="off" spellcheck="false" maxlength="255"></label><button class="pbtn" id="ef-add" type="button"></button></div>
    <p class="help" id="ef-entities-help"></p><div id="ef-entities"></div><p class="help" id="ef-no-entities"></p>
    <div class="ef-pager"><button class="pbtn" id="ef-previous" type="button"></button><p id="ef-page"></p><button class="pbtn" id="ef-next" type="button"></button></div>
  </section>
</div>`;

const TEXT = {
  'ef-preview-label': 'prototype', 'ef-notice': 'notice', 'ef-title': 'title', 'ef-dashboard-label': 'dashboard',
  'ef-analyze': 'analyze', 'ef-save': 'save', 'ef-discard': 'discard', 'ef-findings-title': 'findings',
  'ef-findings-help': 'findingsHelp', 'ef-no-findings': 'noFindings', 'ef-entities-title': 'entities',
  'ef-search-label': 'search', 'ef-add-label': 'entityId', 'ef-add': 'addPin', 'ef-entities-help': 'entitiesHelp',
  'ef-no-entities': 'noEntities', 'ef-previous': 'previous', 'ef-next': 'next',
};

const node = (tag, text, className) => {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.setAttribute('class', className);
  return element;
};

// This editor saves a preview document only. No operation changes a panel's served entity set.
export class EntityFilter {
  #root; #host; #active = false; #dashboards = []; #dashboard = ''; #doc = null;
  #pins = new Set(); #exclusions = new Set(); #acknowledged = new Set(); #confirmed = new Set();
  #dirty = false; #busy = false; #result = null; #query = ''; #page = 0; #request = 0;
  #$ = id => this.#root.querySelector(`#${id}`);
  get #messages() { return frontendMessages('entityFilter', this.#host.hass()?.language); }
  #text(key, values = {}) { return formatFrontendMessage(this.#messages[key], values); }

  constructor(root, host) {
    this.#root = root;
    this.#host = host;
    this.#$('ef-dashboard').addEventListener('change', event => {
      const next = event.target.value;
      if (this.#dirty && !window.confirm(this.#text('discardConfirm'))) { this.#$('ef-dashboard').value = this.#dashboard; return; }
      this.#open(next);
    });
    this.#$('ef-analyze').addEventListener('click', () => this.#analyze());
    this.#$('ef-save').addEventListener('click', () => this.#save());
    this.#$('ef-discard').addEventListener('click', () => { if (this.#doc) this.#accept(this.#doc); this.#result = null; this.render(); });
    this.#$('ef-search').addEventListener('input', event => { this.#query = event.target.value; this.#page = 0; this.#renderEntities(); });
    this.#$('ef-add').addEventListener('click', () => this.#addPin());
    this.#$('ef-add-id').addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); this.#addPin(); } });
    this.#$('ef-previous').addEventListener('click', () => { this.#page = Math.max(0, this.#page - 1); this.#renderEntities(); });
    this.#$('ef-next').addEventListener('click', () => { this.#page++; this.#renderEntities(); });
  }

  show() {
    if (!this.#active) { this.#active = true; this.#load(); }
    this.render();
  }

  hide() { this.#active = false; this.#$('all-entities').hidden = true; }

  reconnected() { if (this.#active && !this.#dirty) this.#load(); }

  async #call(command, values = {}) {
    return this.#host.hass().callWS({ type: PREFIX + command, ...values });
  }

  #failure(error) { this.#result = { kind: 'error', key: ERRORS[error?.code] ?? 'failed' }; }

  async #load() {
    if (this.#busy || !this.#host.hass()?.callWS) return;
    this.#busy = true;
    this.#result = { kind: 'busy', key: 'loading' };
    this.render();
    try {
      const reply = await this.#call('list');
      if (!reply?.available || !Array.isArray(reply.dashboards)) throw { code: 'analysis_unavailable' };
      this.#dashboards = reply.dashboards;
      const dashboard = this.#dashboards.some(row => row.dashboard === this.#dashboard) ? this.#dashboard : this.#dashboards[0]?.dashboard;
      this.#busy = false;
      if (dashboard && !this.#dirty) await this.#open(dashboard);
      else this.#result = this.#dashboards.length ? null : { kind: 'error', key: 'noDashboards' };
    } catch (error) { this.#failure(error); }
    finally { this.#busy = false; this.render(); }
  }

  async #open(dashboard) {
    const request = ++this.#request;
    this.#dashboard = dashboard;
    this.#doc = null;
    this.#dirty = false;
    this.#busy = true;
    this.#query = '';
    this.#$('ef-search').value = '';
    this.#result = { kind: 'busy', key: 'loading' };
    this.render();
    try {
      const doc = await this.#call('get', { dashboard });
      if (request !== this.#request) return;
      this.#accept(doc);
      this.#result = null;
      // A dashboard first opened in the prototype should show its actual configuration.
      if (!doc.analyzed_at) {
        const analyzed = await this.#call('analyze', { dashboard });
        if (request !== this.#request) return;
        this.#accept(analyzed);
      }
    } catch (error) { if (request === this.#request) this.#failure(error); }
    finally { if (request === this.#request) { this.#busy = false; this.render(); } }
  }

  #accept(doc, preserve = false) {
    if (!doc || doc.dashboard !== this.#dashboard || !Number.isInteger(doc.revision) ||
        !['static', 'candidates', 'pins', 'exclusions', 'findings'].every(key => Array.isArray(doc[key]))) throw Error('invalid document');
    if (preserve && this.#doc) {
      const previous = this.#doc;
      const pins = new Set(doc.pins), exclusions = new Set(doc.exclusions);
      const mode = (id, pinned, excluded) => excluded.has(id) ? 'excluded' : pinned.has(id) ? 'pinned' : 'automatic';
      const oldPins = new Set(previous.pins), oldExclusions = new Set(previous.exclusions);
      for (const id of new Set([...oldPins, ...oldExclusions, ...this.#pins, ...this.#exclusions])) {
        const wanted = mode(id, this.#pins, this.#exclusions);
        if (wanted === mode(id, oldPins, oldExclusions)) continue;
        pins.delete(id); exclusions.delete(id);
        if (wanted === 'pinned') pins.add(id);
        if (wanted === 'excluded') exclusions.add(id);
      }
      this.#pins = pins; this.#exclusions = exclusions;
      const oldAcknowledged = new Set(previous.findings.filter(finding => finding.acknowledged).map(finding => finding.id));
      this.#acknowledged = new Set(doc.findings.filter(finding => oldAcknowledged.has(finding.id) !== this.#acknowledged.has(finding.id)
        ? this.#acknowledged.has(finding.id) : finding.acknowledged).map(finding => finding.id));
      for (const id of doc.exclusions) this.#confirmed.add(id);
    } else {
      this.#pins = new Set(doc.pins);
      this.#exclusions = new Set(doc.exclusions);
      this.#acknowledged = new Set(doc.findings.filter(finding => finding.acknowledged).map(finding => finding.id));
      this.#confirmed = new Set(doc.exclusions);
      this.#dirty = false;
    }
    this.#doc = doc;
    this.#page = 0;
  }

  async #analyze() {
    if (this.#busy || !this.#doc) return;
    this.#busy = true;
    this.#result = { kind: 'busy', key: 'analyzing' };
    this.render();
    try {
      const doc = await this.#call('analyze', { dashboard: this.#dashboard });
      this.#accept(doc, this.#dirty);
      this.#result = { kind: doc.analysis_available ? 'ok' : 'error', key: doc.analysis_available ? 'analyzed' : 'unavailable' };
    } catch (error) { this.#failure(error); }
    finally { this.#busy = false; this.render(); }
  }

  #edit() { this.#dirty = true; this.#result = null; this.render(); }

  #addPin() {
    if (!this.#doc || this.#busy) return;
    const id = this.#$('ef-add-id').value.trim();
    if (id.length > 255 || !/^[a-z0-9_]+\.[a-z0-9_]+$/.test(id)) {
      this.#result = { kind: 'error', key: 'invalidEntity' }; this.render(); return;
    }
    this.#pins.add(id);
    this.#exclusions.delete(id);
    this.#$('ef-add-id').value = '';
    this.#query = id;
    this.#$('ef-search').value = id;
    this.#page = 0;
    this.#edit();
  }

  #mode(id, mode) {
    if (mode === 'excluded' && this.#doc.static.includes(id) && !this.#exclusions.has(id)) {
      if (!window.confirm(this.#text('excludeConfirm', { entity: id }))) { this.#renderEntities(); return; }
      this.#confirmed.add(id);
    }
    this.#pins.delete(id);
    this.#exclusions.delete(id);
    if (mode === 'pinned') this.#pins.add(id);
    if (mode === 'excluded') this.#exclusions.add(id);
    this.#edit();
  }

  async #save() {
    if (this.#busy || !this.#dirty || !this.#doc) return;
    const newlyStatic = this.#doc.static.filter(id => this.#exclusions.has(id) && !this.#confirmed.has(id));
    if (newlyStatic.length && !window.confirm(this.#text('excludeManyConfirm', { count: newlyStatic.length }))) return;
    for (const id of newlyStatic) this.#confirmed.add(id);
    this.#busy = true;
    this.#result = { kind: 'busy', key: 'saving' };
    this.render();
    try {
      const doc = await this.#call('update', {
        dashboard: this.#dashboard, revision: this.#doc.revision, pins: [...this.#pins].sort(),
        exclusions: [...this.#exclusions].sort(), acknowledged: [...this.#acknowledged].sort(), confirm_exclusions: true,
      });
      this.#accept(doc);
      this.#result = { kind: 'ok', key: 'saved' };
    } catch (error) {
      if (error?.code === 'stale_revision') {
        // Keep the owner's edits, but require a deliberate second save against the current revision.
        try { this.#accept(await this.#call('get', { dashboard: this.#dashboard }), true); }
        catch { /* A later retry still uses the prior revision and cannot overwrite unseen work. */ }
      }
      this.#failure(error);
    } finally { this.#busy = false; this.render(); }
  }

  #renderEntities() {
    if (!this.#doc) return;
    const messages = this.#messages;
    const staticIds = new Set(this.#doc.static);
    const candidates = new Set(this.#doc.candidates);
    const query = this.#query.trim().toLowerCase();
    const ids = [...new Set([...staticIds, ...candidates, ...this.#pins, ...this.#exclusions])].sort()
      .filter(id => !query || `${id} ${this.#host.hass()?.states?.[id]?.attributes?.friendly_name ?? ''}`.toLowerCase().includes(query));
    this.#page = Math.min(this.#page, Math.max(0, Math.ceil(ids.length / PAGE_SIZE) - 1));
    const shown = ids.slice(this.#page * PAGE_SIZE, (this.#page + 1) * PAGE_SIZE);
    const list = this.#$('ef-entities');
    list.replaceChildren();
    for (const id of shown) {
      const row = node('div', undefined, 'ef-row');
      const identity = node('div', undefined, 'ef-identity');
      const name = this.#host.hass()?.states?.[id]?.attributes?.friendly_name;
      identity.append(node('strong', name || id));
      if (name) identity.append(node('small', id));
      const reasons = [staticIds.has(id) ? messages.configReference : null, candidates.has(id) ? messages.candidate : null].filter(Boolean);
      if (!reasons.length) reasons.push(messages.manual);
      identity.append(node('small', reasons.join(' · ')));
      const select = node('select', undefined, 'ef-mode');
      select.setAttribute('aria-label', this.#text('modeFor', { entity: id }));
      select.setAttribute('data-entity', id);
      for (const mode of ['automatic', 'pinned', 'excluded']) {
        const option = node('option', messages[mode]); option.value = mode; select.append(option);
      }
      select.value = this.#exclusions.has(id) ? 'excluded' : this.#pins.has(id) ? 'pinned' : 'automatic';
      select.disabled = this.#busy;
      select.addEventListener('change', event => this.#mode(id, event.target.value));
      row.append(identity, select); list.append(row);
    }
    this.#$('ef-no-entities').hidden = ids.length !== 0;
    this.#$('ef-page').textContent = this.#text('page', { first: ids.length ? this.#page * PAGE_SIZE + 1 : 0, last: this.#page * PAGE_SIZE + shown.length, total: ids.length });
    this.#$('ef-previous').disabled = this.#page === 0;
    this.#$('ef-next').disabled = (this.#page + 1) * PAGE_SIZE >= ids.length;
  }

  render() {
    const messages = this.#messages;
    this.#$('all-entities').hidden = !this.#active;
    for (const [id, key] of Object.entries(TEXT)) this.#$(id).textContent = messages[key];
    const picker = this.#$('ef-dashboard');
    const signature = JSON.stringify(this.#dashboards);
    if (picker.dataset.options !== signature) {
      picker.dataset.options = signature; picker.replaceChildren();
      for (const dashboard of this.#dashboards) {
        const option = node('option', dashboard.title || dashboard.dashboard); option.value = dashboard.dashboard; picker.append(option);
      }
    }
    picker.value = this.#dashboard;
    this.#$('ef-dashboard-title').textContent = this.#dashboards.find(row => row.dashboard === this.#dashboard)?.title ?? '';
    picker.disabled = this.#busy || !this.#dashboards.length;
    for (const id of ['ef-analyze', 'ef-add', 'ef-add-id']) this.#$(id).disabled = this.#busy || !this.#doc;
    this.#$('ef-save').disabled = this.#busy || !this.#dirty;
    this.#$('ef-discard').disabled = this.#busy || !this.#dirty;
    this.#$('ef-findings-card').hidden = !this.#doc;
    this.#$('ef-entities-card').hidden = !this.#doc;
    this.#$('ef-dirty').textContent = this.#dirty ? messages.unsaved : '';
    const result = this.#result ?? (this.#doc && !this.#doc.analysis_available ? { kind: 'error', key: 'unavailable' } : null);
    this.#$('ef-status').textContent = result ? messages[result.key] : '';
    this.#$('ef-status').setAttribute('data-kind', result?.kind ?? '');
    this.#$('ef-summary').textContent = this.#doc ? this.#text('summary', {
      static: this.#doc.static.length, candidates: this.#doc.candidates.length, pins: this.#pins.size, exclusions: this.#exclusions.size,
      preview: [...new Set([...this.#doc.static, ...this.#pins])].filter(id => !this.#exclusions.has(id)).length,
    }) : '';
    this.#$('ef-analyzed').textContent = this.#doc?.analyzed_at
      ? this.#text('analyzedAt', { time: new Date(this.#doc.analyzed_at).toLocaleString(), revision: this.#doc.revision })
      : this.#doc ? messages.notAnalyzed : '';
    if (!this.#doc) return;
    const findings = this.#$('ef-findings'); findings.replaceChildren();
    this.#$('ef-no-findings').hidden = this.#doc.findings.length !== 0;
    for (const finding of this.#doc.findings) {
      const row = node('div', undefined, 'ef-finding');
      row.append(node('strong', finding.type.replaceAll('_', ' ')), node('p', finding.reason));
      row.append(node('p', this.#text('findingSource', { view: finding.view ?? messages.dashboard, source: finding.source })));
      if (finding.size !== null && finding.size !== undefined) row.append(node('p', finding.limit == null
        ? this.#text('findingSize', { size: finding.size }) : this.#text('findingLimit', { size: finding.size, limit: finding.limit })));
      const label = node('label'); const checkbox = node('input'); checkbox.type = 'checkbox';
      checkbox.checked = this.#acknowledged.has(finding.id); checkbox.disabled = this.#busy;
      checkbox.addEventListener('change', () => {
        if (checkbox.checked) this.#acknowledged.add(finding.id); else this.#acknowledged.delete(finding.id);
        this.#edit();
      });
      label.append(checkbox, node('span', messages.acknowledged)); row.append(label); findings.append(row);
    }
    this.#renderEntities();
  }
}
