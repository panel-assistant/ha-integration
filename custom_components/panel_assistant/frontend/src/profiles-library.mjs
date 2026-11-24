import { formatFrontendMessage, frontendMessages } from './frontend-localization.mjs';
import { createProfileEditor, loadProfileEditor } from './profile-editor-loader.mjs';
import { keyedRows, setAttr, setDisabled, setHidden, setText } from './dom-update.mjs';
import { backupSize } from './panel-backups.mjs';

// Start with the fleet's observed profiles and assignments. The selected profile's usage follows
// its content; compact cards keep panel tools next and fleet update exceptions after them.
export const PROFILES_MARKUP = `<div id="all-profiles" hidden>
<section class="card">
  <h2 id="pr-title"></h2>
  <div class="frow frow-field"><label id="pr-library-label" class="flabel" for="pr-library"></label><div class="fctl"><select id="pr-library"></select><label class="profile-filter" for="pr-view"><input id="pr-view" type="checkbox"><span class="toggle"></span><span id="pr-view-label"></span></label></div></div>
  <p id="pr-library-size" class="note" hidden></p>
  <div class="profile-toolbar profile-toolbar-start">
    <div class="profile-actions">
      <div class="profile-action-group">
        <button id="pr-new" class="pbtn" type="button"></button>
        <button id="pr-fork" class="pbtn" type="button"></button>
        <button id="pr-discard" class="pbtn" type="button"></button>
        <button id="pr-delete" class="pbtn" type="button"></button>
      </div>
      <div class="profile-action-group">
        <button id="pr-validate" class="pbtn" type="button"></button>
        <button id="pr-save" class="pbtn primary" type="button"></button>
      </div>
    </div>
  </div>
  <p id="pr-fleet-note" class="note" role="status" aria-live="polite"></p>
  <div id="pr-fleet-unmatched" class="fact-rows"></div>
  <p id="pr-source" class="note"></p>
  <p id="pr-save-impact" class="note" aria-live="polite"></p>
  <details id="pr-about" class="disclosure disclosure-spaced"><summary id="pr-about-label"></summary><p id="pr-note" class="note note-measure"></p></details>
  <div class="profile-workspace">
  <div class="profile-editor-pane">
    <div class="profile-editor-head"><label id="pr-yaml-label" for="pr-yaml"></label></div>
    <div id="pr-editor" class="profile-editor" hidden></div>
    <textarea id="pr-yaml" class="profile-source-fallback" spellcheck="false" autocomplete="off"></textarea>
  </div>
  <div class="profile-side">
  <p id="pr-validate-note" class="note note-measure"></p>
  <p id="pr-status" class="profile-status" role="status" aria-live="polite"></p>
  <div class="profile-review profile-review-panes">
    <section><h3 id="pr-validation-title"></h3><div id="pr-issues" class="profile-issues" aria-live="polite"></div></section>
    <section><h3 id="pr-compared-title"></h3><div id="pr-diff" class="profile-diff" aria-live="polite"></div></section>
  </div>
  </div>
  </div>
</section>
<div class="card-grid">
<section id="pr-usage-section" class="card">
  <h2 id="pr-usage-title"></h2>
  <p id="pr-usage-help" class="note"></p>
  <div id="pr-usage" class="fact-rows" aria-live="polite"></div>
</section>
<details id="pr-delivery-section" class="card" open>
  <summary id="pr-deliver-title"></summary>
  <div class="frow frow-field"><label id="pr-target-label" class="flabel" for="pr-target"></label><div class="fctl"><select id="pr-target"></select></div></div>
  <div class="frow frow-action frow-buttons"><div class="fctl">
    <button id="pr-inspect" class="pbtn" type="button"></button>
    <button id="pr-preview" class="pbtn" type="button"></button>
    <button id="pr-deliver" class="pbtn" type="button"></button>
  </div></div>
  <div class="frow frow-field"><label id="pr-panel-label" class="flabel" for="pr-panel-profile"></label><div class="fctl"><select id="pr-panel-profile"></select></div></div>
  <div class="frow frow-action frow-buttons"><div class="fctl">
    <button id="pr-capture" class="pbtn" type="button"></button>
    <button id="pr-activate" class="pbtn" type="button"></button>
  </div></div>
  <pre id="pr-detail" class="wiz-preview"></pre>
</details>
<section id="pr-following-section" class="card">
  <h2 id="pr-following-title"></h2>
  <p id="pr-following-help" class="note"></p>
  <p id="pr-updates-summary" class="note" role="status" aria-live="polite"></p>
  <div id="pr-following" class="fact-rows" role="status" aria-live="polite"></div>
  <p id="pr-discovery" class="note" role="status" aria-live="polite"></p>
</section>
<details id="pr-assign-section" class="card" open>
  <summary id="pr-assign-title"></summary>
  <p id="pr-assign-help" class="note"></p>
  <div class="frow frow-field"><label id="pr-type-label" class="flabel" for="pr-type"></label><div class="fctl"><select id="pr-type"></select></div></div>
  <div class="frow frow-action frow-buttons"><div class="fctl">
    <button id="pr-assign-type" class="pbtn primary" type="button"></button>
    <button id="pr-clear-type" class="pbtn" type="button"></button>
  </div></div>
  <p id="pr-effective" class="note" role="status" aria-live="polite"></p>
  <div id="pr-assignments" class="fact-rows"></div>
  <div id="pr-desired" class="fact-rows" aria-live="polite"></div>
  <details id="pr-panel-override-section" class="disclosure">
    <summary id="pr-panel-override-title"></summary>
    <p id="pr-panel-override-help" class="note"></p>
    <div class="frow frow-action frow-buttons"><div class="fctl">
      <button id="pr-assign-panel" class="pbtn" type="button"></button>
      <button id="pr-clear-panel" class="pbtn" type="button"></button>
    </div></div>
  </details>
</details>
<details id="pr-recovery-section" class="card">
  <summary id="pr-recovery-title"></summary>
  <div class="frow frow-action frow-buttons"><div class="fctl">
    <button id="pr-select_auto" class="pbtn" type="button"></button>
    <button id="pr-rollback" class="pbtn" type="button"></button>
    <button id="pr-reconcile" class="pbtn" type="button"></button>
    <button id="pr-migrate" class="pbtn" type="button"></button>
    <button id="pr-migration" class="pbtn" type="button"></button>
  </div></div>
  <p id="pr-central-recovery-note" class="note" hidden></p>
  <pre id="pr-receipt" class="wiz-preview"></pre>
  <p id="pr-migration-groups" class="note"></p>
  <div class="frow frow-field"><label id="pr-history-label" class="flabel" for="pr-history"></label><div class="fctl"><select id="pr-history"></select></div></div>
  <div class="frow frow-field"><label id="pr-recovery-label" class="flabel" for="pr-recovery"></label><div class="fctl"><select id="pr-recovery"></select><button id="pr-export" class="pbtn" type="button"></button></div></div>
  <p id="pr-recovery-note" class="note"></p>
  <p id="pr-storage" class="note" role="status"></p>
  <div class="frow frow-action frow-buttons"><div class="fctl"><button id="pr-reload" class="pbtn" type="button"></button></div></div>
</details>
</div>
</div>`;
const TEXT = { title:'title', note:'note', 'about-label':'about', 'library-label':'library', new:'new', fork:'fork', discard:'discard', delete:'delete', 'yaml-label':'yaml', save:'save', 'target-label':'target', inspect:'inspect', preview:'preview', deliver:'deliver', 'panel-label':'panelProfiles', capture:'capture', activate:'activate', reload:'reload', validate:'validate', 'deliver-title':'deliverSection', 'assign-title':'assignSection', 'assign-help':'assignHelp', 'panel-override-title':'panelOverrideSection', 'panel-override-help':'panelOverrideHelp', 'recovery-title':'recoverySection', 'type-label':'profileType', 'assign-type':'assignType', 'clear-type':'clearType', 'assign-panel':'assignPanel', 'clear-panel':'clearPanel', select_auto:'selectAuto', rollback:'rollback', reconcile:'reconcile', migrate:'migrate', migration:'migration', 'recovery-label':'recovery', export:'export', 'recovery-note':'recoveryHelp', 'validation-title':'validationTitle', 'compared-title':'comparedActive' };
const PANEL_RECOVERY = {select_auto:'selectAutoConfirm', rollback:'rollbackConfirm'};
const sameRef = (a,b) => !!a && !!b && a.id === b.id && a.revision === b.revision;
const refKey = ref => JSON.stringify(ref);
const operationDetails = view => {
  const r=view.result??{};
  const summary=r.summary;
  const lines=[view.code,r.message,summary?.display_name,summary ? `Compatible: ${r.compatible??summary.compatible}; matches this panel: ${summary.matches_this_device}` : ''];
  for(const issue of [...(r.issues??[]),...(summary?.issues??[])])lines.push(`${issue.severity??''} ${issue.path??''}: ${issue.message??''}`);
  if(r.diff_from_active)lines.push(JSON.stringify(r.diff_from_active,null,2));
  return lines.filter(Boolean).join('\n');
};
// Where an issue sits in the YAML. The panel reports a dotted path such as display.width_px, and
// sometimes an offset; without one, each key of the path is looked for below the previous one.
export function issueRange(yaml, issue) {
  if (issue.offset != null) {
    const from = Number(issue.offset) || 0;
    return { from, to: Number(issue.end_offset) || from };
  }
  const keys = String(issue.path ?? '').split(/[.[\]]+/).filter(key => key && !/^\d+$/.test(key));
  if (!keys.length) return null;
  const lines = String(yaml).split('\n');
  let line = 0;
  let found = -1;
  for (const key of keys) {
    const pattern = new RegExp(`^\\s*(?:-\\s+)?["']?${key.replace(/[^\w-]/g, '\\$&')}["']?\\s*:`);
    const at = lines.findIndex((text, index) => index >= line && pattern.test(text));
    if (at < 0) break;
    found = at;
    line = at + 1;
  }
  if (found < 0) return null;
  const from = lines.slice(0, found).reduce((sum, text) => sum + text.length + 1, 0);
  return { from: from + lines[found].search(/\S|$/), to: from + lines[found].length };
}

const freshYaml = 'schema: 2\nid: my-panel\nversion: 1.0.0\ndisplay_name: My panel\n# Paste or adapt a complete hardware profile here.\n';

export class ProfilesLibrary {
  #root; #host; #shown=false; #loaded=false; #profiles=[]; #panels=[]; #generation=0; #key=''; #target=''; #catalog=null;
  #dirty=false; #busy=false; #loadingKey=null; #edits=0; #status=''; #error=false; #detail=''; #request=0;
  #writable=false; #storage=''; #storedYamlBytes=null; #editor; #editable=false; #quiet=false; #editorStarted=false; #theme='';
  #schema=null; #schemaTarget=''; #issues=null; #diff=null; #validating=0; #assignments=[]; #migrations={}; #recovery=[]; #desired=null; #desiredError='';
  #typeChosen=false; #view='fleet'; #fleetReading=false; #fleetRead=false;
  #copy=false; #editKey=''; #discovery=null; #listRequest=0; #desiredRequest=0;
  // Each panel's catalogue revision as Home Assistant last pushed it, and as it was when that panel was
  // last read: a panel is read again only when the two differ.
  #revision=new Map(); #readAt=new Map();
  // What each panel last reported of its catalogue. Several reads of one panel can be in flight at once (a
  // fleet sweep, two pushed changes, the chosen panel's desired state, an explicit read), so every answer
  // goes through #land, and nothing stores whether an observation is current: #observation works that out
  // when the tab is drawn, from the panel being online now, in the same online period the read began in,
  // with no newer read having failed.
  #observed=new Map(); #failedAt=new Map(); #readOrder=new Map(); #landed=new Map(); #online=new Map(); #epoch=new Map();
  #beginRead(entry){
    const order=(this.#readOrder.get(entry)??0)+1;this.#readOrder.set(entry,order);
    return {entry,order,epoch:this.#epoch.get(entry)??0,revision:this.#revision.get(entry)};
  }
  // An answer lands only when its read began after the one shown; a failed read (no catalogue) keeps what was
  // observed but stops it counting as current. Returns whether it landed.
  #land(read,catalog){
    if(read.order<=(this.#landed.get(read.entry)??0))return false;
    this.#landed.set(read.entry,read.order);
    const key=`${read.epoch}:${read.revision}`;
    // Answered for this online period at this revision: read again only when either moves, so a panel back
    // online is read again. A failed read is tried once more on a later push (a busy panel recovers without
    // reconnecting); a second failure at the same key waits for a move or Reload, never every push.
    if(catalog){this.#observed.set(read.entry,{catalog,epoch:read.epoch,failed:false});this.#failedAt.delete(read.entry);this.#readAt.set(read.entry,key);}
    else{
      this.#observed.set(read.entry,{...this.#observed.get(read.entry),failed:true});
      if(this.#failedAt.get(read.entry)===key)this.#readAt.set(read.entry,key);else this.#failedAt.set(read.entry,key);
    }
    return true;
  }
  #readKey(entry){return `${this.#epoch.get(entry)??0}:${this.#revision.get(entry)}`;}
  #observation(entry){
    const observed=this.#observed.get(entry);
    const fresh=!!observed?.catalog&&!observed.failed&&this.#online.get(entry)===true&&observed.epoch===(this.#epoch.get(entry)??0);
    return {catalog:observed?.catalog,fresh};
  }
  #$ = id => this.#root.querySelector(`#pr-${id}`);
  get #m() { return frontendMessages('profiles',this.#host.hass()?.language); }
  // The editor follows Home Assistant's light or dark choice, as the page does, not the browser's.
  get #pageTheme() { const dark=this.#host.hass()?.themes?.darkMode; return typeof dark==='boolean'?(dark?'dark':'light'):null; }
  constructor(root,host) {
    this.#root=root; this.#host=host;
    // The page's textarea is the editor until the app's coloured editor loads, and stays if it never
    // does. Everything reads and writes the text through this object.
    this.#editor = createProfileEditor(this.#$('editor'), {
      textarea: this.#$('yaml'),
      codeEditor: null,
      readOnly: true,
      onChange: value => this.#changed(value),
    });
    this.#$('view').addEventListener('change',()=>{
      if(this.#dirty||this.#busy||this.#loadingKey!==null){this.#status=this.#m.keepDraft;this.render();return;}
      this.#view=this.#$('view').checked?'fleet':'all';
      const profiles=this.#availableProfiles();
      if(!profiles.some(p=>p.key===this.#key)){
        this.#key='';this.#editKey='';this.#setText('',false);
        if(profiles[0])this.#get(profiles[0].key);
      }
      this.render();
    });
    this.#$('library').addEventListener('change',()=>{
      const key=this.#$('library').value;
      if(this.#dirty) { this.#status=this.#m.keepDraft;this.render();return; }
      this.#get(key);
    });
    this.#$('target').addEventListener('change',()=>{this.#target=this.#$('target').value;this.#catalog=null;this.#detail='';this.#desired=null;this.#desiredError='';this.render();this.#readDesired(this.#target);this.#readSchema(this.#target);});
    this.#$('type').addEventListener('change',()=>{this.#typeChosen=true;this.render();});
    this.#$('recovery').addEventListener('change',()=>this.render());
    this.#$('history').addEventListener('change',()=>{if(this.#dirty){this.#status=this.#m.keepDraft;this.render();return;}this.#get(this.#$('history').value);});
    this.#$('reload').addEventListener('click',()=>{if(!this.#busy)this.load();});
    this.#$('new').addEventListener('click',()=>{if(this.#dirty||this.#busy||this.#loadingKey!==null)return;this.#request++;this.#key='';this.#editKey='';this.#copy=true;this.#setText(freshYaml,true);this.#dirty=true;this.#edits++;this.#focusEditor();this.render();});
    this.#$('fork').addEventListener('click',()=>{if(this.#busy||this.#loadingKey!==null)return;this.#copy=true;this.#editKey='';this.#editable=true;this.#editor.setReadOnly(false);this.#focusEditor();this.#dirty=true;this.#edits++;this.#status=this.#m.forkHelp;this.render();});
    this.#$('discard').addEventListener('click',()=>{this.#dirty=false;this.#edits++;if(this.#profiles.some(p=>p.key===this.#key))this.#get(this.#key);else{this.#key='';this.#editKey='';this.#copy=false;this.#setText('',false);this.render();}});
    this.#$('validate').addEventListener('click',()=>this.#validate());
    for(const action of ['save','delete','inspect','preview','deliver','capture','activate','assign-type','clear-type','assign-panel','clear-panel','reconcile','migrate','migration','export',...Object.keys(PANEL_RECOVERY)])this.#$(action).addEventListener('click',()=>this.#run(action));
  }
  show() {
    if (!this.#shown) {
      this.#shown = true;
      this.#startEditor();
      this.load();
    }
    this.render();
  }

  // Swaps the textarea for the app's coloured editor once its script loads. The sidebar is attached by
  // the time a tab is shown, which CodeMirror needs to find the shadow root it styles.
  async #startEditor() {
    if (this.#editorStarted) return;
    this.#editorStarted = true;
    const codeEditor = await loadProfileEditor();
    if (!codeEditor) {
      this.#editorStarted = false;
      return;
    }
    const host = this.#$('editor');
    let editor;
    this.#quiet = true;
    try {
      host.hidden = false;
      editor = codeEditor.create(host, {
        value: this.#editor.getValue(),
        readOnly: !this.#editable,
        theme: this.#pageTheme ?? undefined,
        invalidDiagnostic: this.#m.invalidProfile,
        onChange: value => this.#changed(value),
      });
    } catch {
      host.hidden = true;
      return;
    } finally {
      this.#quiet = false;
    }
    this.#$('yaml').hidden = true;
    this.#editor = editor;
    this.#theme = this.#pageTheme ?? '';
    if (this.#schema) editor.setSchema(this.#schema);
    this.#renderIssues();
  }

  // Text arriving from the library, a save or a capture. Supplied profiles stay read-only until
  // Edit a copy; old issues no longer describe the new text.
  #setText(value, editable) {
    this.#editable = editable;
    this.#issues = null;
    this.#diff = null;
    this.#quiet = true;
    try {
      this.#editor.setValue(value);
      this.#editor.setReadOnly(!editable);
    } finally {
      this.#quiet = false;
    }
    this.#renderIssues();
  }

  #changed() {
    if (this.#quiet) return;
    this.#dirty = true;
    this.#edits++;
    this.#validating++;
    this.#status = this.#m.yamlChanged;
    this.#error = false;
    this.#issues = [{ severity: 'info', message: this.#m.yamlChangedIssue }];
    this.#diff = null;
    this.#renderIssues();
    this.render();
  }

  // Focus is a convenience; a host without it (the test page) must not stop the edit.
  #focusEditor() {
    try {
      this.#editor.focus();
    } catch {}
  }

  #targetOnline() {
    return this.#panels.find(p => p.entry_id === this.#target)?.online === true;
  }

  // Schema hints come from the target panel, which owns the profile format.
  async #readSchema(target) {
    if (!target || target === this.#schemaTarget || !this.#targetOnline()) return;
    this.#schemaTarget = target;
    try {
      const schema = await this.#ws('schema', { entry_id: target });
      if (target !== this.#target || !Array.isArray(schema?.fields)) return;
      this.#schema = schema.fields;
      this.#editor.setSchema(schema.fields);
    } catch {
      if (this.#schemaTarget === target) this.#schemaTarget = '';
    }
  }

  // Checks the text in the editor, saved or not, on the target panel. Nothing is stored.
  async #validate() {
    const target = this.#target;
    const yaml = this.#editor.getValue();
    if (this.#busy || !yaml.trim() || !target) return;
    if (!this.#targetOnline()) {
      this.#status = this.#m.validationNeedsPanel;
      this.#error = true;
      this.render();
      return;
    }
    const run = ++this.#validating;
    this.#busy = true;
    this.#status = this.#m.validating;
    this.#error = false;
    this.render();
    try {
      const view = await this.#ws('validate', { entry_id: target, yaml });
      if (run !== this.#validating) return;
      if (view.outcome !== 'applied') {
        this.#issues = [{ severity: 'error', message: view.code || this.#m.refused }];
        this.#diff = null;
        this.#status = this.#m.refused;
        this.#error = true;
        return;
      }
      const result = view.result ?? {};
      // The panel repeats some issues in its summary; one row each.
      const seen = new Set();
      this.#issues = [...(result.issues ?? []), ...(result.summary?.issues ?? [])].filter(issue => {
        const key = `${issue.severity}|${issue.path}|${issue.message}`;
        return !seen.has(key) && seen.add(key);
      });
      this.#diff = Array.isArray(result.diff_from_active) ? result.diff_from_active : [];
      this.#error = result.compatible !== true;
      this.#status = this.#error ? this.#m.incompatible : this.#m.valid;
    } catch (e) {
      if (run !== this.#validating) return;
      this.#issues = [{ severity: 'error', message: e.message || this.#m.failed }];
      this.#diff = null;
      this.#status = e.message || this.#m.failed;
      this.#error = true;
    } finally {
      this.#busy = false;
      this.#renderIssues();
      this.render();
    }
  }

  // One row per issue, by severity, and the same issues marked in the editor where they can be placed.
  #renderIssues() {
    const m = this.#m;
    const root = this.#$('issues');
    root.replaceChildren();
    const yaml = this.#editor.getValue();
    const diagnostics = [];
    if (!this.#issues?.length) {
      const empty = document.createElement('p');
      empty.className = 'profile-empty';
      empty.textContent = this.#issues ? m.noIssues : m.notValidated;
      root.append(empty);
    }
    for (const issue of this.#issues ?? []) {
      const raw = String(issue.severity ?? 'error').toLowerCase();
      const severity = ['info', 'warning', 'error'].includes(raw) ? raw : 'error';
      const row = document.createElement('div');
      row.className = `profile-issue ${severity}`;
      const at = [];
      if (issue.path) at.push(String(issue.path));
      if (issue.line) at.push(issue.column ? formatFrontendMessage(m.lineColumn, { line: issue.line, column: issue.column }) : `line ${issue.line}`);
      const loc = document.createElement('span');
      loc.className = 'profile-issue-loc';
      loc.textContent = at.join(' · ') || severity;
      const message = document.createElement('span');
      message.textContent = String(issue.message || issue.code || m.invalidProfile);
      row.append(loc, message);
      root.append(row);
      const range = issue.path || issue.offset != null ? issueRange(yaml, issue) : null;
      if (range) diagnostics.push({ ...range, severity, message: message.textContent });
    }
    this.#editor.setDiagnostics(diagnostics);
    this.#renderDiff();
  }

  // The panel's comparison of the validated text with its active profile: one row per changed path,
  // before → after, as the Android page showed it. Nothing until a validation; cleared by the next edit.
  #renderDiff() {
    const m = this.#m;
    const root = this.#$('diff');
    root.replaceChildren();
    if (!this.#diff?.length) {
      const empty = document.createElement('p');
      empty.className = 'profile-empty';
      empty.textContent = this.#diff ? m.compareNoChanges : m.comparePending;
      root.append(empty);
      return;
    }
    const shown = value => (value == null ? m.compareUnset : String(value));
    for (const change of this.#diff) {
      const row = document.createElement('div');
      row.className = 'profile-diff-row';
      const path = document.createElement('div');
      path.className = 'profile-diff-path';
      path.textContent = String(change.path ?? '');
      const value = document.createElement('div');
      value.className = 'profile-diff-value';
      value.textContent = `${shown(change.before)} → ${shown(change.after)}`;
      row.append(path, value);
      root.append(row);
    }
  }

  hide() { this.#shown=false;this.#listRequest++;this.#desiredRequest++;this.render(); }
  // The panel list Home Assistant pushed: kept while hidden, acted on while shown.
  panels(rows) {
    this.#revision=new Map(rows.map(row=>[row.entry_id,row.catalog]));
    if(this.#shown&&this.#loaded)this.#refresh(false);
  }
  // Home Assistant says the profile library changed.
  changed() { if(this.#shown&&this.#loaded)this.#refresh(true); }
  // A pushed change. The library is Home Assistant's own, so reading it asks no panel. After it, only a
  // panel whose catalogue may have moved since it was last read is read again, and the chosen panel's
  // desired state when it is one of those or the library moved. Nothing is read on a timer.
  async #refresh(library) {
    const request=this.#listRequest;
    let view;
    try{view=await this.#ws('list');}catch{return;}
    if(request!==this.#listRequest||!this.#shown)return;
    this.#apply(view);
    if(!this.#panels.some(p=>p.entry_id===this.#target)){this.#target=this.#panels[0]?.entry_id??'';this.#catalog=null;}
    const moved=new Set(this.#panels.filter(p=>p.online&&this.#readAt.get(p.entry_id)!==this.#readKey(p.entry_id)).map(p=>p.entry_id));
    this.render();
    await Promise.all([moved.size?this.#readFleet(request,moved):null,library||moved.has(this.#target)?this.#readDesired(this.#target):null]);
  }
  async #ws(action,fields={}) { return this.#host.hass().callWS({type:'panel_assistant/profiles',action,...fields}); }
  async load() {
    if(!this.#shown)return;
    const request=++this.#listRequest;
    try {
      const view=await this.#ws('list');
      if(request!==this.#listRequest||!this.#shown)return;
      this.#apply(view);
      if(!this.#panels.some(p=>p.entry_id===this.#target)){this.#target=this.#panels[0]?.entry_id??'';this.#catalog=null;}
      this.render();
      await Promise.all([this.#readFleet(request),this.#readDesired(this.#target),this.#readSchema(this.#target)]);
      if(request!==this.#listRequest||!this.#shown)return;
      const first=this.#availableProfiles()[0];
      if(!this.#dirty&&!this.#busy&&!this.#key&&this.#loadingKey===null&&first)await this.#get(first.key);
    }catch(e){if(request!==this.#listRequest)return;this.#status=e.message||this.#m.failed;this.#error=true;}
    this.render();
  }
  #apply(view) {
    // Only a complete library snapshot advances the token used by central mutations.
    if(Number.isInteger(view.generation)&&view.generation<this.#generation)return;
    this.#profiles=view.profiles??[];this.#panels=view.panels??[];this.#generation=view.generation;this.#loaded=true;
    this.#writable=view.writable!==false;this.#storage=view.storage_status??'';
    this.#storedYamlBytes=view.stored_yaml_bytes??null;
    if(this.#key&&!this.#dirty&&!this.#profiles.some(p=>p.key===this.#key)){
      this.#key='';this.#editKey='';this.#copy=false;this.#setText('',false);
    }
    this.#assignments=view.assignments??[];this.#migrations=view.migrations??{};this.#recovery=view.recovery??[];
    this.#discovery=view.discovery??null;
    // A panel coming online starts a new online period: what it reported before is no longer current.
    for(const panel of this.#panels){
      const online=panel.online===true;
      if(online&&this.#online.get(panel.entry_id)!==true)this.#epoch.set(panel.entry_id,(this.#epoch.get(panel.entry_id)??0)+1);
      this.#online.set(panel.entry_id,online);
    }
  }
  // Reads every online panel's catalogue, or only those in `only`. Each answer lands as it arrives (#land);
  // the tab is drawn once the sweep ends.
  async #readFleet(request,only=null) {
    const pending=this.#panels.filter(panel=>panel.online&&(!only||only.has(panel.entry_id))).map(panel=>this.#beginRead(panel.entry_id));
    // Only the first sweep shows the reading note. A later sweep keeps what is shown until its answers
    // arrive, so a tab whose fleet has not changed is not redrawn.
    this.#fleetReading=pending.length>0&&!this.#fleetRead;
    if(this.#fleetReading)this.render();
    // Profile reads are independent of the tools target and never import, assign or activate.
    // Bound the fan-out even for large fleets; one unavailable panel does not discard other reads.
    const read=async()=>{
      while(pending.length&&request===this.#listRequest&&this.#shown){
        const sent=pending.shift();
        let catalog=null;
        try{catalog=(await this.#ws('panel',{entry_id:sent.entry})).catalog??null;}catch{/* lands as a failed read */}
        if(request!==this.#listRequest||!this.#shown)return;
        this.#land(sent,catalog);
      }
    };
    await Promise.all(Array.from({length:Math.min(3,pending.length)},read));
    if(request!==this.#listRequest||!this.#shown)return;
    this.#fleetReading=false;this.#fleetRead=true;this.render();
  }
  #observedProfile(active) {
    const matches=this.#profiles.filter(p=>sameRef(p.ref,active?.ref));
    const source=active?.origin==='bundled'?'stock':active?.origin==='imported'?'custom':null;
    const preferred=matches.filter(p=>p.source===source);
    const candidates=preferred.length?preferred:matches;
    return candidates.find(p=>p.is_head!==false)??candidates[0];
  }
  #sameProfile(a,b) { return !!a&&!!b&&(a.key===b.key||a.source==='custom'&&b.source==='custom'&&!!a.profile_id&&a.profile_id===b.profile_id); }
  #followingProfile(panel) {
    const ref=panel.convergence?.desired_ref;
    const desired=panel.entry_id===this.#target?this.#desired?.profile:null;
    if(desired&&sameRef(desired.ref,ref))return this.#profiles.find(p=>p.key===desired.key);
    // A desired reference alone cannot distinguish supplied bytes from an identical custom copy.
    const matches=this.#profiles.filter(p=>sameRef(p.ref,ref));
    const identities=new Set(matches.map(p=>p.source==='custom'?(p.profile_id??p.key):p.key));
    return identities.size===1?(matches.find(p=>p.is_head!==false)??matches[0]):null;
  }
  #usage(profile) {
    return this.#panels.flatMap(panel=>{
      const observation=this.#observation(panel.entry_id);
      const active=observation?.catalog?.active;
      const member=this.#observedProfile(active);
      return this.#sameProfile(profile,member)?[{panel,observation,active,member}]:[];
    });
  }
  #assigned(profile) {
    return this.#assignments.filter(a=>this.#sameProfile(profile,this.#profiles.find(p=>p.key===a.key)));
  }
  #availableProfiles() {
    const heads=this.#profiles.filter(p=>p.is_head!==false);
    if(this.#view==='all')return heads;
    const score=profile=>{
      const usage=this.#usage(profile);
      return [usage.filter(u=>u.observation.fresh).length,Number(profile.follower_count??0)+this.#assigned(profile).length,usage.length];
    };
    return heads.map(profile=>({profile,score:score(profile)})).filter(p=>p.score.some(Boolean)||p.profile.key===this.#key)
      .sort((a,b)=>b.score[0]-a.score[0]||b.score[1]-a.score[1]||b.score[2]-a.score[2]||a.profile.display_name.localeCompare(b.profile.display_name))
      .map(p=>p.profile);
  }
  #renderUsage(selected) {
    const m=this.#m;
    const usage=this.#usage(selected);
    const following=this.#panels.filter(panel=>this.#sameProfile(selected,this.#followingProfile(panel)));
    const merged=new Set();
    const facts=usage.map(({panel,observation,active,member})=>{
      const update=this.#updateStatus(panel);
      const follows=observation.fresh&&following.some(p=>p.entry_id===panel.entry_id)&&sameRef(active.ref,update.status.desired_ref);
      if(follows)merged.add(panel.entry_id);
      return {label:panel.title,inline:true,lines:[
        {text:`${observation.fresh&&!this.#fleetReading?m.reportedProfile:m.usageLastObserved}: ${active.ref.id} @ ${active.ref.revision.slice(0,8)}`,title:active.ref.revision},
        ...(member.is_head===false?[{text:m.historical}]:[]),
        ...(observation.catalog.activation?.state?[{text:`${m.activationState}: ${observation.catalog.activation.state}`}]:[]),
        ...(follows?[{text:`${m.usageFollowing}: ${this.#stateName(update.state)}`}]:[]),
      ]};
    });
    this.#facts('usage',null,[...(facts.length?facts:[{label:selected?m.usageNone:m.chooseProfile}]),
      ...following.filter(panel=>!merged.has(panel.entry_id)).map(panel=>({label:`${panel.title}: ${m.usageFollowing}`,value:this.#stateName(this.#updateStatus(panel).state)})),
      ...this.#assigned(selected).map(a=>this.#assignmentFact(a)),
      ...(this.#panels.some(panel=>!this.#observation(panel.entry_id)?.fresh)?[{label:m.fleetUnknown}]:[])]);
  }
  async #readDesired(target) {
    const request=++this.#desiredRequest;
    if(!target)return;
    if(!this.#panels.find(p=>p.entry_id===target)?.online){this.#desired=null;this.#desiredError=this.#m.offlineDesired;this.render();return;}
    const sent=this.#beginRead(target);
    try {
      const view=await this.#ws('desired',{entry_id:target});
      if(target!==this.#target||request!==this.#desiredRequest||view.generation<this.#generation)return;
      this.#desired=view;this.#desiredError='';
      if(view.catalog&&this.#land(sent,view.catalog))this.#catalog=view.catalog;
    }catch(e){if(target===this.#target&&request===this.#desiredRequest){this.#desired=null;this.#desiredError=e.message||this.#m.failed;}}
    this.render();
  }
  async #get(key) {
    if(!key){this.render();return;}
    const request=++this.#request, edits=this.#edits;
    this.#loadingKey=key;this.render();
    try {const view=await this.#ws('get',{key});if(request!==this.#request||edits!==this.#edits)return;
      this.#key=key;this.#copy=false;this.#editKey=view.profile.source==='custom'&&view.profile.is_head!==false?key:'';this.#setText(view.profile.yaml,view.profile.source!=='stock'&&view.profile.is_head!==false);this.#dirty=false;this.#status='';this.#error=false;
    }catch(e){if(request===this.#request){this.#status=e.message||this.#m.failed;this.#error=true;}}
    finally{if(request===this.#request)this.#loadingKey=null;this.render();}
  }
  async #inspect(target) {
    const request=this.#listRequest,sent=this.#beginRead(target);
    let view;
    try {view=await this.#ws('panel',{entry_id:target});}
    catch(error){
      if(target===this.#target&&request===this.#listRequest&&this.#shown)this.#land(sent,null);
      throw error;
    }
    if(target!==this.#target||request!==this.#listRequest||!this.#shown)return;
    // An older answer arriving after a newer one changes nothing the tools use; what is shown is the newer one.
    if(this.#land(sent,view.catalog??null))this.#catalog=view.catalog??null;
    const c=this.#catalog;
    if(!c){this.#detail='';return;}
    this.#detail=`${this.#m.selection}: ${JSON.stringify(c.selection??null)}\n${this.#m.activationState}: ${c.activation?.state??'—'}\n${c.activation?.state==='active'?this.#m.active:this.#m.reportedProfile}: ${c.active?.display_name??'—'}${c.active?.ref ? ` (${c.active.ref.id} @ ${c.active.ref.revision})` : ''}`;
    if(c.activation?.message)this.#detail+=`\n${c.activation.message}`;
  }
  async #run(action) {
    if(this.#busy||this.#loadingKey!==null)return;
    const key=this.#key,target=this.#target,edits=this.#edits;
    const selected=this.#profiles.find(p=>p.key===key);
    if(['preview','deliver','activate','assign-type','assign-panel'].includes(action)&&(!selected||this.#dirty))return;
    if(['assign-type','assign-panel'].includes(action)&&selected?.is_head===false)return;
    if(['save','delete','capture','assign-type','clear-type','assign-panel','clear-panel','migrate','reconcile'].includes(action)&&!this.#writable)return;
    if(['assign-type','clear-type'].includes(action)&&!this.#$('type').value)return;
    if(['inspect','preview','deliver','capture','activate','assign-panel','clear-panel','reconcile','migrate','migration'].includes(action)&&!target)return;
    if(action==='export'&&!this.#$('recovery').value)return;
    if(action==='activate'&&!this.#canActivate())return;
    let recoveryFields;
    if(Object.hasOwn(PANEL_RECOVERY,action)) {
      if(!this.#canRecover(action))return;
      let message=formatFrontendMessage(this.#m[PANEL_RECOVERY[action]],{panel:this.#panelName(target)});
      const selectsAutomatic=action==='select_auto'||this.#catalog.rollback_auto===true;
      recoveryFields={
        entry_id:target,expected_generation:this.#generation,
        expected_catalog_revision:this.#catalog.catalog_revision,confirm:true,
      };
      if(selectsAutomatic&&this.#desired.recovery.automatic_uncertain===true) {
        message+=`\n\n${this.#m.automaticRecoveryUncertain}`;
        recoveryFields.acknowledge_automatic_uncertainty=true;
      }
      if(!window.confirm(message))return;
    }
    if(action==='save'&&!this.#dirty)return;
    if(action==='delete') {
      if(this.#dirty||selected?.can_delete!==true)return;
      if(!window.confirm(formatFrontendMessage(this.#m.deleteConfirm,{profile:selected.display_name})))return;
    }
    this.#busy=true;this.#status=this.#m.working;this.#error=false;this.render();
    try {
      let view;
      if(action==='inspect') {await this.#inspect(target);await this.#readDesired(target);this.#status=this.#m.refreshed;}
      else if(action==='delete') {
        view=await this.#ws('delete',{key,expected_generation:this.#generation});
        this.#key='';this.#editKey='';this.#copy=this.#dirty;
        if(!this.#dirty)this.#setText('',false);
        this.#apply(view);this.#status=this.#dirty?this.#m.unsaved:this.#m.deleted;
      } else if(['assign-type','clear-type','assign-panel','clear-panel'].includes(action)) {
        const scope=action.endsWith('type')?'type':'panel';
        view=await this.#ws('assign',{scope,target:scope==='type'?this.#$('type').value:target,key:action.startsWith('clear')?null:key,expected_generation:this.#generation});
        this.#apply(view);await this.#readDesired(target);this.#status=this.#m.assignmentSaved;
      } else if(action==='reconcile') {
        view=await this.#ws('reconcile',{entry_ids:[target],expected_generation:this.#generation});
        const results=view.results??[];
        this.#detail=results.map(r=>`${this.#panelName(r.entry_id)}: ${this.#stateName(r.state)}${r.ref?` · ${r.ref.id} @ ${r.ref.revision}`:''}${r.reason?` · ${r.reason}`:''}${r.assignment_changed?` · ${this.#m.assignmentChanged}`:''}`).join('\n')+`\n\n${JSON.stringify(results,null,2)}`;
        const changed=results.some(r=>r.assignment_changed||r.reason==='assignment_changed');
        this.#error=results.some(r=>r.state!=='delivered')||changed;this.#status=changed?this.#m.assignmentChanged:this.#m.reconcileResult;
        await this.load();
      } else if(action==='migrate'||action==='migration') {
        view=await this.#ws(action,{entry_id:target,...(action==='migrate'?{expected_generation:this.#generation}:{})});
        if(action==='migrate')await this.load();
        this.#migrations={...this.#migrations,[target]:view.migration};
        this.#status=view.migration?.complete===true?this.#m.migrationComplete:view.migration?this.#m.migrationIncomplete:this.#m.noMigration;
      } else if(action==='export') {
        view=await this.#ws('recovery',{ref:JSON.parse(this.#$('recovery').value)});
        const url=URL.createObjectURL(new Blob([view.yaml],{type:'application/yaml;charset=utf-8'}));
        const link=document.createElement('a');link.href=url;link.download=`${view.ref.id}-${view.ref.revision}.yaml`;
        link.click();setTimeout(()=>URL.revokeObjectURL(url),0);this.#status=this.#m.exported;
      }
      else if(action==='save'||action==='capture') {
        // Preserve the edit's original identity across refreshes. A remotely advanced head must
        // conflict rather than silently turning this shared edit into an independent copy.
        const editsShared=action==='save'&&!!this.#editKey;
        const copying=action==='save'&&this.#copy;
        const submittedGeneration=this.#generation;
        const fields=action==='save'?{yaml:this.#editor.getValue(),...(editsShared?{edit_key:this.#editKey}:{})}:{entry_id:target,ref:JSON.parse(this.#$('panel-profile').value)};
        view=await this.#ws(action,{...fields,expected_generation:submittedGeneration});
        // An exact custom revision may already exist, including in another profile's history.
        // That no-op save keeps the generation unchanged; it did not create an independent copy.
        if(copying&&view.generation===submittedGeneration){this.#status=this.#m.copyNeedsChange;this.#error=true;return;}
        this.#request++;this.#loadingKey=null;this.#generation=view.generation;
        if(edits===this.#edits) {this.#key=view.profile.key;this.#copy=false;this.#editKey=view.profile.key;this.#setText(view.profile.yaml,true);this.#dirty=false;}
        this.#status=edits===this.#edits?(editsShared?this.#m.savedFollowing:this.#m.saved):this.#m.unsaved;
        await this.load();
      } else if(recoveryFields) {
        view=await this.#ws(action,recoveryFields);
        const ok=view.outcome==='applied'&&view.result?.ok===true;
        this.#error=!ok;
        this.#status=ok?this.#m.activationRequested:this.#m.refused;
        this.#detail=operationDetails(view);
        await this.#readDesired(target);
      } else {
        const fields={entry_id:target,key};
        if(action==='activate')Object.assign(fields,{expected_catalog_revision:this.#catalog.catalog_revision,confirm:true});
        view=await this.#ws(action,fields);
        const ok=view.outcome==='applied'&&(action==='preview'?view.result?.compatible===true:view.result?.ok===true);
        this.#error=!ok;this.#status=ok?this.#m[action==='activate'?'activationRequested':action==='deliver'?'delivered':'validated']:this.#m.refused;
        this.#detail=operationDetails(view);
        // Delivery never activates. A selection response is only a request; read applied status again.
        if(ok&&action!=='preview')await this.#inspect(target);
      }
    }catch(e){
      if(e.code==='profile_conflict'||e.error?.code==='profile_conflict'){
        await this.load();this.#status=this.#m.conflict;
      }else this.#status=e.message||this.#m.failed;
      this.#error=true;
    }
    finally{this.#busy=false;this.render();}
  }
  #canRecover(action) {
    const revision=this.#catalog?.catalog_revision;
    return this.#targetOnline()&&this.#observation(this.#target).fresh
      &&Number.isInteger(revision)&&this.#desired?.catalog?.catalog_revision===revision
      &&this.#desired.generation===this.#generation&&this.#desired.recovery?.[action]===true;
  }
  #canActivate() {
    const selected=this.#profiles.find(p=>p.key===this.#key);
    const installed=this.#catalog?.profiles?.find(p=>sameRef(p.ref,selected?.ref));
    return !this.#dirty&&!!installed?.compatible&&installed.matches_this_device===true&&Number.isInteger(this.#catalog?.catalog_revision);
  }
  // Options are rebuilt only when they change, so an open menu survives a refresh.
  #options(id,rows,value) {
    const el=this.#$(id);const signature=JSON.stringify(rows);
    if(el.dataset.options!==signature){el.dataset.options=signature;el.replaceChildren();
      for(const [key,label] of rows){const o=document.createElement('option');o.value=key;o.textContent=label;el.append(o);}}
    if(el.value!==value)el.value=value;
  }
  #panelName(entryId) { return this.#panels.find(p=>p.entry_id===entryId)?.title??entryId; }
  #stateName(state) {
    return this.#m[({assigned:'stateAssigned',unassigned:'stateUnassigned',ambiguous:'stateAmbiguous',pending:'statePending',delivered:'stateDelivered',refused:'stateRefused',offline:'stateOffline',applying:'stateApplying',applied:'stateApplied',current:'stateCurrent',rejected:'stateRejected',rolled_back:'stateRolledBack',unsupported:'stateUnsupported',error:'stateError',unknown:'stateUnknown'})[state]]??state??'—';
  }
  #updateStatus(panel) {
    const observed=this.#desired?.convergence;
    const status=(panel.entry_id===this.#target&&observed&&(!panel.convergence||sameRef(observed.desired_ref,panel.convergence.desired_ref))?observed:panel.convergence)??{};
    const observation=this.#observation(panel.entry_id);
    const enrolled=!!status.desired_ref&&!['unassigned','ambiguous'].includes(status.state);
    // A stale or incomplete receipt cannot mark a newer desired revision applied.
    let state=status.state==='applied'&&!sameRef(status.desired_ref,status.applied_ref)?'pending':status.state;
    // Native current is a fresh observation, not a durable managed-application receipt.
    // A fresh different profile also supersedes an older applied receipt.
    if(['current','applied'].includes(state)&&observation?.fresh){
      const active=observation.catalog?.active,phase=observation.catalog?.activation?.state;
      if(!active)state='unknown';
      else if(!sameRef(status.desired_ref,active.ref))state='pending';
      else if(phase!=='active')state=['pending','applying','rejected','rolled_back'].includes(phase)?phase:'unknown';
    }
    if(['current','applied'].includes(state)&&(!panel.online||!observation?.fresh))state=panel.online?'unknown':'offline';
    if(status.error&&['current','applied'].includes(state))state='error';
    const healthy=enrolled&&['current','applied'].includes(state)&&observation?.fresh
      &&observation.catalog?.activation?.state==='active'&&sameRef(status.desired_ref,observation.catalog?.active?.ref)&&!status.error;
    return {status,state:state??'unknown',enrolled,observation,healthy:!!healthy};
  }
  // Policy, target and native running state are separate facts: supplied Auto use alone cannot prove
  // enrollment, and a saved update target cannot prove what the panel is currently running.
  #convergence(panel) {
    const {status,state,enrolled,observation}=this.#updateStatus(panel);
    const m=this.#m;
    const profile=this.#followingProfile(panel);
    const active=observation?.catalog?.active;
    const source=({supplied:m.sourceSupplied,type:m.sourceType,panel:m.sourcePanel})[status.source]??(enrolled?m.sourceAssigned:m.sourceNotEnrolled);
    const ref=value=>value?`${value.id} @ ${String(value.revision).slice(0,8)}`:'—';
    return {label:`${panel.title}: ${state==='unassigned'?m.stateNotEnrolled:this.#stateName(state)}`,lines:[
      {text:`${m.updateSource}: ${source}`},
      ...(status.desired_ref?[{text:`${m.updateTarget}: ${profile?`${profile.display_name} · `:''}${ref(status.desired_ref)}`,title:status.desired_ref.revision}]:[]),
      ...(active?[{text:`${observation.fresh?m.reportedProfile:m.usageLastObserved}: ${active.display_name??active.ref.id} · ${ref(active.ref)}`,title:active.ref.revision}]:[{text:m.runningUnknown}]),
      ...(status.applied_ref&&(!observation?.fresh||!sameRef(active?.ref,status.applied_ref))?[{text:`${m.appliedRevision}: ${ref(status.applied_ref)}`,title:status.applied_ref.revision}]:[]),
      ...(status.error?[{text:status.error}]:[])]};
  }
  #profileName(profile) { return profile?`${profile.display_name} · ${profile.ref.id} @ ${profile.ref.revision}`:''; }
  #assignmentFact(assignment) {
    const profile=this.#profiles.find(p=>p.key===assignment.key);
    const target=assignment.scope==='panel'?this.#panelName(assignment.target):this.#profiles.find(p=>p.source==='stock'&&p.ref.id===assignment.target)?.display_name??assignment.target??'—';
    return {label:`${assignment.scope==='panel'?this.#m.target:this.#m.profileType}: ${target}`,...this.#profileFact(profile,assignment.key)};
  }
  #profileFact(profile,fallback='') {
    return profile?{value:`${profile.display_name} · ${profile.ref.id} @ ${profile.ref.revision.slice(0,8)}`,title:profile.ref.revision}:{value:fallback};
  }
  // Fact rows: an optional heading note, then a row per fact with its label and quiet values.
  #facts(id,heading,facts) {
    const items=heading===null?facts:[{head:heading},...facts];
    keyedRows(this.#$(id),items,fact=>items.indexOf(fact),fact=>JSON.stringify(fact),fact=>{
      if(fact.head!==undefined){const note=document.createElement('p');note.className='note';note.textContent=fact.head;return note;}
      const row=document.createElement('div');row.className='frow';
      const label=document.createElement('div');label.className='flabel';
      const name=document.createElement('span');name.textContent=fact.label;label.append(name);
      const lines=fact.lines??(fact.value?[{text:fact.value,title:fact.title}]:[]);
      if(fact.inline){
        const value=document.createElement('small');value.className='fact-line';
        const run=document.createElement('span');run.className='fact-run';
        for(const line of lines){
          const item=document.createElement('span');item.className='fact';
          const separator=document.createElement('span');separator.className='fact-sep';separator.textContent='·';
          const text=document.createElement('span');text.textContent=line.text;if(line.title)text.setAttribute('title',line.title);
          item.append(separator,text);run.append(item);
        }
        value.append(run);label.append(value);
      }else for(const line of lines){
        const value=document.createElement('small');value.textContent=line.text;if(line.title)value.setAttribute('title',line.title);label.append(value);
      }
      row.append(label);return row;
    });
  }
  #suggestedType() {
    // Offer only a type the fresh panel catalogue resolves on its own. A deliberate choice, even
    // the blank option, stays put. This suggestion never creates an assignment.
    const profiles=this.#desired?.catalog?.profiles??[];
    const types=[...new Set(profiles.filter(p=>p.origin==='bundled'&&p.compatible===true&&p.matches_this_device===true).map(p=>p.ref.id))];
    if(types.length===1)return types[0];
    if(!types.length&&profiles.some(p=>p.origin==='bundled'&&p.compatible===true&&p.ref?.id==='generic'))return 'generic';
    return '';
  }
  render() {
    const theme=this.#pageTheme??'';
    if(theme!==this.#theme){this.#theme=theme;this.#editor.setTheme?.(theme||null);}
    const m=this.#m;setHidden(this.#root.querySelector('#all-profiles'),!this.#shown);
    for(const [id,key] of Object.entries(TEXT))setText(this.#$(id),m[key]);
    setHidden(this.#$('library-size'),this.#storedYamlBytes===null);
    if(this.#storedYamlBytes!==null) {
      const size=backupSize(this.#storedYamlBytes,this.#host.hass()?.language);
      setText(this.#$('library-size'),formatFrontendMessage(m.librarySize,{size}));
    }
    // A refused change (an unsaved draft) puts the switch back on the view still shown.
    if(this.#$('view').checked!==(this.#view==='fleet'))this.#$('view').checked=this.#view==='fleet';
    setText(this.#$('view-label'),m.viewFleetOnly);
    const available=this.#availableProfiles();
    this.#options('library',[['',m.chooseProfile],...available.map(p=>{
      const count=this.#usage(p).filter(u=>u.observation.fresh).length;
      const usage=count?formatFrontendMessage(m.fleetCount,{count}):this.#assigned(p).length||p.follower_count?m.stateAssigned:'';
      return [p.key,`${p.display_name}${usage?` · ${usage}`:''} · ${p.source==='stock'?m.stock:m.custom} · ${p.content_version} · ${p.ref.revision.slice(0,8)}`];
    })],this.#loadingKey??this.#key);
    const unknown=this.#panels.some(p=>!this.#observation(p.entry_id)?.fresh);
    setText(this.#$('fleet-note'),this.#fleetReading?m.fleetReading:[m.fleetHelp,...(this.#view==='fleet'&&!available.length?[m.fleetEmpty]:[]),...(unknown?[m.fleetUnknown]:[])].join(' '));
    const unmatched=this.#panels.flatMap(panel=>{
      const observation=this.#observation(panel.entry_id),active=observation?.catalog?.active;
      return active&&!this.#observedProfile(active)?[{label:`${panel.title}: ${active.display_name??active.ref.id}`,lines:[{text:`${observation.fresh&&!this.#fleetReading?m.reportedProfile:m.usageLastObserved}: ${active.ref.id} @ ${active.ref.revision.slice(0,8)}`,title:active.ref.revision},{text:m.fleetOnlyOnPanel}]}]:[];
    });
    this.#facts('fleet-unmatched',null,unmatched);
    setHidden(this.#$('fleet-unmatched'),!unmatched.length);
    setText(this.#$('usage-title'),m.usageSection);setText(this.#$('usage-help'),m.usageHelp);
    this.#renderUsage(this.#profiles.find(p=>p.key===this.#key));
    setText(this.#$('history-label'),m.sourceRevisions);
    this.#options('history',[['',m.chooseProfile],...this.#profiles.filter(p=>p.is_head===false).map(p=>[p.key,`${p.display_name} · ${p.ref.id} @ ${p.ref.revision}`])],this.#profiles.find(p=>p.key===this.#key)?.is_head===false?this.#key:'');
    this.#options('target',[['',m.choosePanel],...this.#panels.map(p=>[p.entry_id,`${p.title}${p.online?'':` (${m.offline})`}`])],this.#target);
    const types=[...new Map(this.#profiles.filter(p=>p.source==='stock').map(p=>[p.ref.id,p.display_name])).entries()];
    const suggested=this.#suggestedType();
    const typeValue=this.#typeChosen?this.#$('type').value:types.some(([id])=>id===suggested)?suggested:'';
    this.#options('type',[[ '',m.chooseType],...types],typeValue);
    const recoveryValue=this.#$('recovery').value;
    this.#options('recovery',[[ '',m.chooseRecovery],...this.#recovery.map(p=>[refKey(p.ref),`${p.ref.id} · ${p.ref.revision} · ${p.reason}`])],recoveryValue);
    setText(this.#$('storage'),!this.#loaded?m.storageLoading:this.#storage==='unreadable'?m.storageUnreadable:this.#writable?m.storageReady:m.storageReadOnly);
    setText(this.#$('following-title'),m.followingSection);
    setText(this.#$('following-help'),m.followingHelp);
    const updates=this.#panels.map(p=>this.#updateStatus(p));
    setText(this.#$('updates-summary'),formatFrontendMessage(m.updatesSummary,{
      enrolled:updates.filter(p=>p.enrolled).length,total:updates.length,current:updates.filter(p=>p.healthy).length,
      waiting:updates.filter(p=>p.enrolled&&['pending','delivered','offline','applying','unknown'].includes(p.state)).length,
      attention:updates.filter(p=>['ambiguous','refused','rejected','rolled_back','unsupported','error'].includes(p.state)).length,
    }));
    const following=this.#panels.filter((_,index)=>!updates[index].healthy).map(p=>this.#convergence(p));
    this.#facts('following',null,following);
    setHidden(this.#$('following'),!following.length);
    setText(this.#$('discovery'),this.#discovery?`${m.discoverySection}: ${this.#discovery.state==='error'||this.#discovery.errors?.length?m.discoveryFailed:this.#discovery.state==='active'?m.discoveryActive:m.discoveryPending}${this.#discovery.errors?.length?`\n${this.#discovery.errors.map(error=>typeof error==='string'?error:JSON.stringify(error)).join('\n')}`:''}`:'');
    setHidden(this.#$('discovery'),!this.#discovery);
    setText(this.#$('migration-groups'),m.migrationGroups);
    const type=this.#$('type').value;
    const assignments=this.#assignments.filter(a=>a.scope==='panel'?a.target===this.#target:a.target===type);
    this.#facts('assignments',m.storedAssignments,assignments.length?assignments.map(a=>this.#assignmentFact(a)):[{label:m.stateUnassigned}]);
    const storedOverride=this.#assignments.filter(a=>a.scope==='panel'&&a.target===this.#target);
    const desired=this.#desired;
    const effective=desired?.state==='assigned'?({type:m.effectiveTypeDefault,panel:m.effectivePanelOverride,supplied:m.effectiveSupplied})[desired.assignment?.scope]:desired?.state==='ambiguous'?m.effectiveAmbiguous:desired?.state==='unassigned'?m.effectiveUnassigned:null;
    setText(this.#$('effective'),`${m.target}: ${this.#panelName(this.#target)||'—'} · ${effective??m.effectiveUnavailable}`);
    const desiredFacts=this.#desiredError?[{label:this.#desiredError},{label:m.storedAssignments},...storedOverride.map(a=>this.#assignmentFact(a))]
      :desired?[{label:this.#stateName(desired.state),...(desired.profile?this.#profileFact(desired.profile):{})},...(desired.candidates??[]).map(a=>this.#assignmentFact(a)),
        ...(desired.types??[]).map(id=>({label:this.#profiles.find(p=>p.source==='stock'&&p.ref.id===id)?.display_name??id}))]:[{label:'—'}];
    this.#facts('desired',m.desired,desiredFacts);
    const receipt=this.#migrations[this.#target];
    setText(this.#$('receipt'),receipt?`${receipt.complete===true?m.migrationComplete:m.migrationIncomplete}\n${m.migrationBound}\n${JSON.stringify(receipt,null,2)}`:m.noMigration);
    const panelValue=this.#$('panel-profile').value;
    const profiles=this.#catalog?.profiles??[];
    this.#options('panel-profile',profiles.map(p=>[refKey(p.ref),`${p.display_name} · ${p.origin} · ${p.ref.revision.slice(0,8)}`]),profiles.some(p=>refKey(p.ref)===panelValue)?panelValue:profiles[0]?refKey(profiles[0].ref):'');
    // The menu clips a long name at phone width, so the note repeats the chosen entry in full.
    const selected=this.#profiles.find(p=>p.key===this.#key);
    const chosen=selected?.is_head===false?this.#profileName(selected):this.#$('library').selectedOptions?.[0]?.textContent??this.#profileName(selected);
    const editingShared=!!this.#editKey;
    const help=this.#copy?m.copyHelp:selected?.is_head===false&&!editingShared?m.revisionHistory:this.#dirty?m.unsaved:selected?.source==='stock'?m.stockHelp:m.customHelp;
    setText(this.#$('source'),this.#key&&chosen?`${chosen}. ${help}`:help);
    const impact=editingShared?(selected?.follower_count>0?formatFrontendMessage(m.saveFollowers,{count:selected.follower_count}):m.saveProfile):this.#copy?m.copyHelp:'';
    setText(this.#$('save-impact'),impact);
    setHidden(this.#$('save-impact'),!impact);
    setAttr(this.#$('library'),'title',chosen||null);
    const blocked=this.#busy||this.#loadingKey!==null;
    for(const id of ['view','library','target','reload','type','recovery','history'])setDisabled(this.#$(id),blocked);
    setDisabled(this.#$('new'),blocked||this.#dirty);
    setDisabled(this.#$('fork'),blocked||!this.#key);
    setDisabled(this.#$('discard'),blocked||!this.#dirty);
    const online=this.#targetOnline();
    setDisabled(this.#$('validate'),blocked||!online||!this.#editor.getValue().trim());
    setText(this.#$('validate-note'),online?'':m.validationNeedsPanel);
    setHidden(this.#$('validate-note'),online);
    setDisabled(this.#$('save'),blocked||!this.#dirty||!this.#loaded||!this.#writable);
    setDisabled(this.#$('delete'),blocked||this.#dirty||!this.#writable||selected?.can_delete!==true);
    setDisabled(this.#$('inspect'),blocked||!online);
    setDisabled(this.#$('capture'),blocked||!online||!profiles.length||this.#dirty||!this.#writable);
    for(const scope of ['type','panel']) {
      const target=scope==='type'?type:this.#target;
      setDisabled(this.#$(`assign-${scope}`),blocked||!this.#writable||!target||!this.#key||this.#dirty||selected?.is_head===false);
      setDisabled(this.#$(`clear-${scope}`),blocked||!this.#writable||!target||!this.#assignments.some(a=>a.scope===scope&&a.target===target));
    }
    for(const action of Object.keys(PANEL_RECOVERY))setDisabled(this.#$(action),blocked||!this.#canRecover(action));
    setText(this.#$('central-recovery-note'),m.centralRecoveryManaged);
    setHidden(this.#$('central-recovery-note'),!desired?.recovery?.managed);
    setDisabled(this.#$('reconcile'),blocked||!this.#target||!this.#loaded||!this.#writable);
    setDisabled(this.#$('migrate'),blocked||!online||!this.#writable);
    setDisabled(this.#$('migration'),blocked||!this.#target||!this.#loaded);
    setDisabled(this.#$('export'),blocked||!this.#$('recovery').value);
    for(const id of ['preview','deliver'])setDisabled(this.#$(id),blocked||!online||!this.#key||this.#dirty);
    setDisabled(this.#$('activate'),blocked||!online||!this.#canActivate());
    setText(this.#$('status'),this.#status);setHidden(this.#$('status'),!this.#status);setAttr(this.#$('status'),'data-kind',this.#error?'error':this.#status===m.valid?'ok':'info');setText(this.#$('detail'),this.#detail);
  }
}
