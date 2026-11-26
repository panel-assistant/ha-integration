import { formatFrontendMessage, frontendMessages } from './frontend-localization.mjs';
import { createProfileEditor, loadProfileEditor } from './profile-editor-loader.mjs';
import { keyedRows, setAttr, setDisabled, setHidden, setText } from './dom-update.mjs';
import { backupSize } from './panel-backups.mjs';

// The tab runs in the order of work: what each panel runs, then edit, check and send, then one panel's
// installed profiles and its recovery. Ids of controls that survived the 2026-11 redesign are unchanged.
export const PROFILES_MARKUP = `<div id="all-profiles" hidden>
<p id="pr-storage" class="pr-warning" role="alert" hidden></p>
<details id="pr-panels-section" class="card" open>
  <summary><span id="pr-panels-title"></span><span class="pill"><small id="pr-panels-count"></small><span id="pr-panels-attention" class="pr-attention"></span></span></summary>
  <p id="pr-panels-help" class="note"></p>
  <div class="pr-prow pr-prow-head" aria-hidden="true"><span id="pr-col-panel"></span><span id="pr-col-profile"></span><span id="pr-col-state"></span></div>
  <div id="pr-panels" class="pr-panels"></div>
  <p id="pr-discovery" class="note" role="status" hidden></p>
</details>
<section id="pr-edit-section" class="card">
  <h2><span class="pr-step" data-step="1"></span><span id="pr-title"></span></h2>
  <div class="frow frow-field"><label id="pr-library-label" class="flabel" for="pr-library"></label><div class="fctl"><select id="pr-library"></select><button id="pr-fork" class="pbtn" type="button"></button><button id="pr-new" class="pbtn" type="button"></button></div></div>
  <p id="pr-source" class="note"></p>
  <div class="pr-editor-head"><label id="pr-yaml-label" for="pr-yaml"></label><button id="pr-expand" class="pbtn" type="button" aria-controls="pr-full"></button></div>
  <div id="pr-editor-home"><div id="pr-editor-frame" class="pr-editor-frame">
    <div id="pr-editor" class="profile-editor" hidden></div>
    <textarea id="pr-yaml" class="profile-source-fallback" spellcheck="false" autocomplete="off"></textarea>
  </div></div>
  <div id="pr-grip" class="pr-grip" role="separator" aria-orientation="horizontal" aria-controls="pr-editor-frame" tabindex="0"><span class="pr-grip-bar"></span><span id="pr-grip-label"></span></div>
  <div class="pr-edit-foot"><div class="fctl"><button id="pr-discard" class="pbtn" type="button"></button><button id="pr-delete" class="pbtn danger" type="button"></button></div><span id="pr-library-size" class="note" hidden></span></div>
</section>
<div class="card-grid pr-pair">
<section id="pr-check-section" class="card">
  <h2><span class="pr-step" data-step="2"></span><span id="pr-check-title"></span></h2>
  <div class="frow frow-field"><label id="pr-target-label" class="flabel" for="pr-target"></label><div class="fctl"><select id="pr-target"></select><button id="pr-validate" class="pbtn primary" type="button"></button></div></div>
  <p id="pr-check-help" class="note"></p>
  <p id="pr-validate-note" class="note" hidden></p>
  <p id="pr-status" class="profile-status" role="status" aria-live="polite"></p>
  <div class="pr-result"><div id="pr-issues" class="profile-issues" aria-live="polite"></div><div id="pr-diff" class="profile-diff" aria-live="polite"></div></div>
</section>
<section id="pr-send-section" class="card">
  <h2><span class="pr-step" data-step="3"></span><span id="pr-send-title"></span></h2>
  <div class="pr-send">
    <div class="pr-send-row"><div><button id="pr-save" class="pbtn primary" type="button"></button></div><p id="pr-save-impact"></p></div>
    <div class="pr-send-row"><div><button id="pr-assign-panel" class="pbtn" type="button"></button></div><p id="pr-assign-panel-help"></p></div>
    <div class="pr-send-row"><div><button id="pr-assign-type" class="pbtn" type="button"></button></div><p id="pr-assign-type-help"></p><div id="pr-type-pick" class="pr-type-pick" hidden><select id="pr-type" hidden></select></div></div>
  </div>
</section>
</div>
<div class="card-grid pr-pair">
<details id="pr-delivery-section" class="card" open>
  <summary><span id="pr-deliver-title"></span> <small id="pr-deliver-sub"></small></summary>
  <div class="frow frow-field"><label id="pr-tools-label" class="flabel" for="pr-tools-target"></label><div class="fctl"><select id="pr-tools-target"></select><button id="pr-inspect" class="pbtn" type="button"></button></div></div>
  <p id="pr-installed-title" class="pr-quiet"></p>
  <div id="pr-installed" class="pr-installed" aria-live="polite"></div>
  <p id="pr-facts" class="note" hidden></p>
  <details class="disclosure"><summary id="pr-detail-label"></summary><pre id="pr-detail" class="wiz-preview"></pre></details>
</details>
<details id="pr-recovery-section" class="card" open>
  <summary><span id="pr-recovery-title"></span> <small id="pr-recovery-sub"></small></summary>
  <p id="pr-recovery-for" class="note"></p>
  <div class="frow frow-action frow-buttons"><div class="fctl"><button id="pr-select_auto" class="pbtn" type="button"></button><button id="pr-rollback" class="pbtn" type="button"></button></div></div>
  <p id="pr-central-recovery-note" class="note" hidden></p>
  <div class="frow frow-field"><label id="pr-recovery-label" class="flabel" for="pr-recovery"></label><div class="fctl"><select id="pr-recovery"></select><button id="pr-open-copy" class="pbtn" type="button"></button></div></div>
  <p id="pr-recovery-note" class="note"></p>
</details>
</div>
<div id="pr-full" class="pr-full" role="dialog" aria-modal="true" aria-labelledby="pr-full-title" tabindex="-1" hidden>
  <div class="pr-full-bar"><b id="pr-full-title"></b><span id="pr-full-status" class="pr-quiet" role="status"></span><button id="pr-full-check" class="pbtn" type="button"></button><button id="pr-full-save" class="pbtn primary" type="button"></button><button id="pr-full-close" class="pbtn" type="button"></button></div>
  <div id="pr-full-home" class="pr-full-home"></div>
</div>
</div>`;
const TEXT = { title:'editSection', 'library-label':'profileMenu', new:'new', fork:'fork', discard:'discard', delete:'deleteVersion', 'yaml-label':'yaml', save:'save', 'target-label':'checkOn', validate:'check', 'check-title':'checkSection', 'check-help':'checkHelp', 'send-title':'sendSection', 'panels-title':'panelsSection', 'panels-help':'panelsHelp', 'col-panel':'columnPanel', 'col-profile':'columnProfile', 'col-state':'columnState', expand:'openFull', 'grip-label':'grip', 'deliver-title':'deliverSection', 'deliver-sub':'toolsSub', 'tools-label':'toolsPanel', inspect:'refresh', 'installed-title':'panelProfiles', 'detail-label':'lastReply', 'recovery-title':'recoveryTitle', 'recovery-sub':'recoverySub', select_auto:'goAutomatic', rollback:'rollBackLast', 'recovery-label':'previousVersions', 'open-copy':'openInEditor', 'recovery-note':'previousHelp', 'full-check':'check', 'full-save':'save', 'full-close':'closeFull' };
// The editor's height when nobody has dragged it: about 34 lines of the shared editor's type.
const EDITOR_LINES = 34;
const PANELS_OPEN_KEY = 'panel_assistant.profiles.panels_open';
const ATTENTION = new Set(['ambiguous','refused','rejected','rolled_back','unsupported','error']);
const SEND_AGAIN = new Set(['refused','rejected','rolled_back','error']);
// What "Profiles on this panel" lists: what the panel runs, is switching to, or matches its hardware. The panel
// keeps every supplied profile so it can choose by itself; only the list is shorter. Several revisions of one
// profile show once: the running one, else the newest (approved draft 9); a row being switched to keeps its chip.
export function installedRows(catalog) {
  const shown = (catalog?.profiles ?? []).filter(p => p.active === true || p.selected === true || p.matches_this_device === true);
  const rank = p => (p.active === true ? 1 : 0);
  // A custom copy can keep its supplied profile's id, so a profile is its id and where it came from.
  const byId = new Map();
  for (const row of shown) {
    const id = `${row.origin}:${row.ref?.id}`;
    const kept = byId.get(id);
    if (!kept || rank(row) > rank(kept) || (rank(row) === rank(kept) && String(row.imported_at ?? '') > String(kept.imported_at ?? ''))) byId.set(id, row);
  }
  return [...byId.values()].sort((a, b) => rank(b) - rank(a) || String(a.display_name ?? '').localeCompare(String(b.display_name ?? '')));
}
const MATCH_FIELDS = new Map([
  ['product_version','matchProductName'], ['model','matchModel'], ['device','matchDevice'],
]);
const MATCH_OPERATORS = new Map([
  ['equals','matchEquals'], ['starts_with','matchStartsWith'], ['contains','matchContains'],
]);
function matchedRuleLine(rule, messages) {
  const predicates = rule?.predicates;
  if (!Array.isArray(predicates) || !predicates.length) return '';
  const parts = [];
  for (const predicate of predicates) {
    const field = MATCH_FIELDS.get(predicate?.field);
    const operator = MATCH_OPERATORS.get(predicate?.op);
    if (!field || !operator || typeof predicate.actual !== 'string' || typeof predicate.value !== 'string' ||
        !predicate.actual.trim() || !predicate.value.trim()) return '';
    parts.push(formatFrontendMessage(messages.matchPredicate, {
      field:messages[field],actual:predicate.actual,operator:messages[operator],value:predicate.value,
    }));
  }
  return formatFrontendMessage(messages.matchedOn,{predicates:parts.join(' · ')});
}
const matchRefKey = ref => JSON.stringify([ref.id,ref.revision]);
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
  #root; #host; #shown=false; #loaded=false; #profiles=[]; #panels=[]; #generation=0; #key=''; #target='';
  #dirty=false; #busy=false; #loadingKey=null; #edits=0; #status=''; #error=false; #detail=''; #request=0;
  #writable=false; #storage=''; #storedYamlBytes=null; #editor; #editable=false; #quiet=false; #editorStarted=false; #theme='';
  #schema=null; #schemaTarget=''; #issues=null; #diff=null; #validating=0; #assignments=[]; #migrations={}; #recovery=[]; #desired=null; #desiredError='';
  #fleetReading=false; #fleetRead=false; #hardware=null; #statusFor=''; #loadedKey=''; #loadedLatest=false; #checkedKey=''; #inspected=false; #hardwareAt=''; #listOrder=0; #listApplied=0; #pushSeq=0; #downSeq=new Map(); #appliedSent=0; #statusAt=''; #schemaAt=''; #typePick={key:'',type:''};
  #matchedRules=null; #matchedRulesRequest=0;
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
    // reconnecting); a second failure at the same key waits for a move or Refresh, never every push.
    if(catalog){this.#observed.set(read.entry,{catalog,epoch:read.epoch,key,failed:false});this.#failedAt.delete(read.entry);this.#readAt.set(read.entry,key);}
    else{
      this.#observed.set(read.entry,{...this.#observed.get(read.entry),failed:true});
      if(this.#failedAt.get(read.entry)===key)this.#readAt.set(read.entry,key);else this.#failedAt.set(read.entry,key);
    }
    return true;
  }
  #readKey(entry){return `${this.#epoch.get(entry)??0}:${this.#revision.get(entry)}`;}
  // The one key every read about a panel is stamped with when it is sent and checked against when it lands, and
  // every result shown is held against: the panel, its online period, the catalogue marker Home Assistant last
  // pushed, and whether it is online now. Any change makes what was read before history.
  #session(entry){return `${entry}|${this.#readKey(entry)}|${this.#online.get(entry)===true?'on':'off'}`;}
  // `fresh`: read in this online period at the catalogue marker Home Assistant last pushed. A replaced session
  // moves the marker without the panel going offline, so it makes every earlier read history at once; recovery,
  // a Check result and Panel tools' list for the Check panel go by it. `held`: read in this online period. The
  // fleet rows go by it, so the overview stays still while a later read is in flight (23d67b14) and changes
  // when that read lands.
  #observation(entry,{rows=false}={}){
    const observed=this.#observed.get(entry);
    const held=!!observed?.catalog&&!observed.failed&&this.#online.get(entry)===true&&observed.epoch===(this.#epoch.get(entry)??0);
    return {catalog:observed?.catalog,fresh:rows?held:held&&observed.key===this.#readKey(entry)};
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
    this.#$('library').addEventListener('change',()=>{
      const key=this.#$('library').value;
      if(this.#dirty) { this.#status=this.#m.keepDraft;this.render();return; }
      this.#get(key);
    });
    // Check's panel and Panel tools' panel are one choice, shown in both places.
    for(const id of ['target','tools-target'])this.#$(id).addEventListener('change',()=>this.#choose(this.#$(id).value));
    const panels=this.#$('panels-section');
    try{const saved=JSON.parse(localStorage.getItem(PANELS_OPEN_KEY));if(typeof saved==='boolean')panels.open=saved;}catch{/* open by default */}
    panels.addEventListener('toggle',()=>{try{localStorage.setItem(PANELS_OPEN_KEY,JSON.stringify(panels.open));}catch{/* this view only */}});
    // A panel's menu is its stored assignment: a refused write redraws the stored value.
    this.#$('panels').addEventListener('change',event=>{
      const menu=event.target.closest?.('select[data-entry]');
      // Whatever happens to the write, the menu is redrawn from the stored assignment.
      if(menu)this.#run('assign-panel',{entry:menu.dataset.entry,key:menu.value||null}).finally(()=>this.render());
    });
    this.#$('panels').addEventListener('click',event=>{
      const button=event.target.closest?.('button[data-entry]');
      if(button)this.#run('reconcile',{entry:button.dataset.entry});
    });
    this.#$('installed').addEventListener('click',event=>{
      const button=event.target.closest?.('button[data-ref]');
      if(!button)return;
      const ref=JSON.parse(button.dataset.ref);
      // A row is acted on only while the list it came from is still the panel's current one.
      if(!this.#observation(this.#target).fresh)return;
      if(button.dataset.action==='capture')this.#run('capture',{ref});
      else{
        // The library copy of the row's own origin: a supplied row is the supplied profile, never a custom twin.
        const source=button.dataset.origin==='bundled'?'stock':'custom';
        const key=this.#profiles.find(p=>p.is_head!==false&&p.source===source&&sameRef(p.ref,ref))?.key;
        if(key)this.#run('assign-panel',{entry:this.#target,key});
      }
    });
    this.#$('new').addEventListener('click',()=>{if(this.#dirty||this.#busy||this.#loadingKey!==null)return;this.#request++;this.#status='';this.#error=false;this.#key='';this.#editKey='';this.#copy=true;this.#setText(freshYaml,true);this.#dirty=true;this.#edits++;this.#focusEditor();this.render();});
    this.#$('fork').addEventListener('click',()=>{if(this.#busy||this.#loadingKey!==null)return;this.#copy=true;this.#editKey='';this.#editable=true;this.#editor.setReadOnly(false);this.#focusEditor();this.#dirty=true;this.#edits++;this.#status=this.#m.forkHelp;this.render();});
    this.#$('discard').addEventListener('click',()=>{this.#dirty=false;this.#edits++;this.#status='';this.#error=false;this.#copy=false;this.#editKey='';this.#setText('',false);
      // Discard loads the current version: for a custom profile that is its logical head, even if the open revision was replaced.
      const open=this.#profiles.find(p=>p.key===this.#key),logical=p=>p.profile_id??`${p.source}:${p.ref.id}`;
      const head=open?.source==='custom'&&open.is_head===false?this.#profiles.find(p=>p.source==='custom'&&p.is_head!==false&&logical(p)===logical(open)):null;
      const target=head?.key??this.#key;
      // Nothing is selected until the reload lands, so a failed reload leaves nothing for Delete or Edit a copy.
      this.#key='';
      if(this.#profiles.some(p=>p.key===target))this.#get(target);else{this.#key='';this.render();}});
    for(const id of ['validate','full-check'])this.#$(id).addEventListener('click',()=>this.#validate());
    this.#$('full-save').addEventListener('click',()=>this.#run('save'));
    this.#$('expand').addEventListener('click',()=>this.#full(true));
    this.#$('full-close').addEventListener('click',()=>this.#full(false));
    // Escape closes the full window wherever focus is on the tab.
    this.#root.querySelector('#all-profiles').addEventListener('keydown',event=>{if(event.key==='Escape'&&!this.#$('full').hidden){event.preventDefault();this.#full(false);}});
    this.#grip();
    // Tab and Shift+Tab cycle inside the full window, as a dialog's do.
    this.#$('full').addEventListener('keydown',event=>{
      if(event.key!=='Tab')return;
      // A read-only editor takes no focus, so it is a stop only while it can be edited.
      const editor=this.#root.querySelector('#pr-full-home .cm-content')??this.#$('yaml');
      const stops=[editor?.isContentEditable||editor?.tagName==='TEXTAREA'&&!editor.hidden&&!editor.readOnly?editor:null,...['full-check','full-save','full-close'].map(id=>this.#$(id))].filter(el=>el&&!el.disabled&&!el.hidden);
      const at=stops.indexOf(this.#root.activeElement);
      const next=event.shiftKey?(at<=0?stops.length-1:at-1):(at<0||at===stops.length-1?0:at+1);
      event.preventDefault();stops[next]?.focus();
    });
    this.#$('open-copy').addEventListener('click',()=>this.#openCopy());
    this.#$('recovery').addEventListener('change',()=>this.render());
    this.#$('type').addEventListener('change',()=>{this.#typePick={key:this.#key,type:this.#$('type').value};this.render();});
    this.#$('assign-type').addEventListener('click',()=>this.#run(this.#typeAssigned()?'clear-type':'assign-type'));
    for(const action of ['save','delete','inspect',...Object.keys(PANEL_RECOVERY)])this.#$(action).addEventListener('click',()=>this.#run(action));
    this.#$('assign-panel').addEventListener('click',()=>this.#run('assign-panel',{entry:this.#target,key:this.#key,send:true}));
  }
  // The panel Check and Panel tools work on, and Recovery acts on.
  #choose(target) {
    if(target===this.#target)return;
    this.#retarget(target);
    this.render();this.#readDesired(target);this.#readSchema(target);
    this.#readMatchRules(target);
  }
  // Everything read for one target belongs to it alone: a new target starts with none of it, and a reply
  // still on its way for the old one is dropped (#desiredRequest).
  #retarget(target) {
    this.#target=target;this.#detail='';this.#inspected=false;this.#schema=null;this.#schemaTarget='';this.#editor?.setSchema?.([]);this.#desired=null;this.#desiredError='';this.#hardware=null;this.#desiredRequest++;
    this.#matchedRules=null;this.#matchedRulesRequest++;
    this.#validating++;this.#issues=null;this.#diff=null;this.#checkedKey='';this.#renderIssues();
    // A status about the old target (a Check result, Validating, a panel action) goes with it.
    if(this.#statusFor){this.#status='';this.#error=false;this.#statusFor='';}
  }
  // The editor over the whole window: the same editor moves there and back, so nothing is copied or lost.
  #full(open) {
    const frame=this.#$('editor-frame');
    this.#$('full').hidden=!open;
    (open?this.#$('full-home'):this.#$('editor-home')).append(frame);
    frame.classList?.toggle('pr-editor-full',open);
    this.render();
    // Focus after the move has been laid out; a moved editor does not take focus in the same task.
    setTimeout(()=>{
      try{
        if(!open){this.#$('expand').focus();return;}
        this.#focusEditor();
        // A dialog keeps focus inside it: the editor when it takes focus, else the close button.
        if(!this.#$('full').contains(this.#root.activeElement))this.#$('full-close').focus();
      }catch{/* a host without focus */}
    },0);
  }
  // Dragging the bar under the editor, or its arrow keys, sets the editor's height.
  #grip() {
    const grip=this.#$('grip'),frame=this.#$('editor-frame');
    const set=height=>{frame.style.height=`${Math.max(160,Math.round(height))}px`;};
    let start=0,from=0;
    grip.addEventListener('pointerdown',event=>{start=event.clientY;from=frame.getBoundingClientRect().height;grip.setPointerCapture?.(event.pointerId);});
    grip.addEventListener('pointermove',event=>{if(grip.hasPointerCapture?.(event.pointerId))set(from+event.clientY-start);});
    grip.addEventListener('keydown',event=>{
      const step=event.key==='ArrowDown'?40:event.key==='ArrowUp'?-40:0;
      if(step){event.preventDefault();set(frame.getBoundingClientRect().height+step);}
    });
  }
  // A previous version opens as a new, unsaved profile; nothing changes until it is saved.
  async #openCopy() {
    const value=this.#$('recovery').value;
    if(!value||this.#busy)return;
    // As the profile menu does, an unsaved draft is kept: the owner saves or discards it first.
    if(this.#dirty){this.#status=this.#m.keepDraft;this.#error=true;this.render();return;}
    const edits=this.#edits;
    this.#busy=true;this.render();
    try{
      const view=await this.#ws('recovery',{ref:JSON.parse(value)});
      // Typing while the version was on its way makes a draft; the reply does not replace it.
      if(edits!==this.#edits){this.#status=this.#m.keepDraft;this.#error=true;return;}
      this.#request++;this.#key='';this.#editKey='';this.#copy=true;this.#setText(view.yaml,true);this.#dirty=true;this.#edits++;
      this.#status=this.#m.openedCopy;this.#error=false;this.#focusEditor();
    }catch(e){this.#status=e.message||this.#m.failed;this.#error=true;}
    finally{this.#busy=false;this.render();}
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
  // `loaded` names the profile whose text this is; Send acts only on a profile whose text the editor holds.
  #setText(value, editable, loaded = '') {
    this.#editable = editable;
    this.#loadedKey = loaded;
    this.#issues = null;
    this.#diff = null;
    // A Check result describes the text it checked: new text drops it, its status and any reply still on its way.
    this.#validating++;
    if (this.#checkedKey) { this.#checkedKey = ''; if (this.#statusFor === this.#target) { this.#status = ''; this.#error = false; this.#statusFor = ''; } }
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
    const at = this.#session(target);
    if (!target || at === this.#schemaTarget || !this.#targetOnline()) return;
    this.#schemaTarget = at;
    try {
      const schema = await this.#ws('schema', { entry_id: target });
      if (target !== this.#target || at !== this.#session(target) || !Array.isArray(schema?.fields)) return;
      this.#schema = schema.fields;
      this.#schemaAt = at;
      this.#editor.setSchema(schema.fields);
    } catch {
      if (this.#schemaTarget === at) this.#schemaTarget = '';
    }
  }

  // Checks the text in the editor, saved or not, on the target panel. Nothing is stored.
  async #validate() {
    const target = this.#target;
    const yaml = this.#editor.getValue();
    if (this.#busy || this.#loadingKey !== null || !yaml.trim() || !target) return;
    if (!this.#targetOnline()) {
      this.#status = this.#m.validationNeedsPanel;
      this.#error = true;
      this.render();
      return;
    }
    const run = ++this.#validating;
    this.#busy = true;
    this.#status = this.#m.validating;
    this.#statusFor = target;
    this.#checkedKey = this.#session(target);
    this.#error = false;
    this.render();
    try {
      const view = await this.#ws('validate', { entry_id: target, yaml });
      if (run !== this.#validating || this.#checkedKey !== this.#session(target)) return;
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
    if (!this.#diff) return;
    if (!this.#diff.length) {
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

  hide() { this.#shown=false;this.#listRequest++;this.#desiredRequest++;this.#matchedRules=null;this.#matchedRulesRequest++;this.render(); }
  // The panel list Home Assistant pushed: kept while hidden, acted on while shown.
  panels(rows) {
    this.#revision=new Map(rows.map(row=>[row.entry_id,row.catalog]));
    // A panel the push reports unreachable is offline at once; coming back online waits for the list, which
    // starts its new online period.
    // Each push is numbered; a list read sent before a push that reported a panel unreachable cannot bring it back.
    this.#pushSeq++;
    for(const row of rows)if(row.state!=='reachable')this.#downSeq.set(row.entry_id,this.#pushSeq);
    for(const row of rows)if(row.state!=='reachable'){this.#online.set(row.entry_id,false);const panel=this.#panels.find(p=>p.entry_id===row.entry_id);if(panel)panel.online=false;}
    // Everything read before this push is judged against it at once, before any new read is started.
    if(this.#shown&&this.#loaded){this.render();this.#refresh(false);}
  }
  // Home Assistant says the profile library changed.
  changed() { if(this.#shown&&this.#loaded)this.#refresh(true); }
  // A pushed change. The library is Home Assistant's own, so reading it asks no panel. After it, only a
  // panel whose catalogue may have moved since it was last read is read again, and the chosen panel's
  // desired state when it is one of those or the library moved. Nothing is read on a timer.
  async #refresh(library) {
    const request=this.#listRequest,order=++this.#listOrder,sent=this.#pushSeq;
    let view;
    try{view=await this.#ws('list');}catch{return;}
    // A list reply older than one already applied is dropped: it cannot bring back what a newer one changed.
    if(request!==this.#listRequest||order<=this.#listApplied||!this.#shown)return;
    this.#listApplied=order;
    this.#apply(view,sent);
    const before=this.#target;
    if(!this.#panels.some(p=>p.entry_id===this.#target))this.#retarget(this.#panels[0]?.entry_id??'');
    const retargeted=before!==this.#target;
    const moved=new Set(this.#panels.filter(p=>p.online&&this.#readAt.get(p.entry_id)!==this.#readKey(p.entry_id)).map(p=>p.entry_id));
    this.render();
    if(retargeted&&!moved.has(this.#target))this.#readMatchRules(this.#target);
    await Promise.all([moved.size?this.#readFleet(request,moved):null,library||retargeted||moved.has(this.#target)||!this.#targetOnline()?this.#readDesired(this.#target):null,this.#readSchema(this.#target)]);
  }
  async #ws(action,fields={}) { return this.#host.hass().callWS({type:'panel_assistant/profiles',action,...fields}); }
  async load() {
    if(!this.#shown)return;
    const request=++this.#listRequest,order=++this.#listOrder,sent=this.#pushSeq;
    try {
      const view=await this.#ws('list');
      if(request!==this.#listRequest||order<=this.#listApplied||!this.#shown)return;
      this.#listApplied=order;
      this.#apply(view,sent);
      if(!this.#panels.some(p=>p.entry_id===this.#target))this.#retarget(this.#panels[0]?.entry_id??'');
      this.render();
      // A push that arrived while this first list was on its way is followed by a list of its own.
      if(sent!==this.#pushSeq)this.#refresh(false);
      await Promise.all([this.#readFleet(request),this.#readDesired(this.#target),this.#readSchema(this.#target)]);
      if(request!==this.#listRequest||!this.#shown)return;
      const first=this.#availableProfiles()[0];
      if(!this.#dirty&&!this.#busy&&!this.#key&&this.#loadingKey===null&&first)await this.#get(first.key);
    }catch(e){if(request!==this.#listRequest)return;this.#status=e.message||this.#m.failed;this.#error=true;}
    this.render();
  }
  // A snapshot carries two kinds of state with their own order. The library (profiles, assignments) advances by its
  // generation. Panels (the list, online, convergence) advance by the push the snapshot was sent after (`sent`):
  // a snapshot sent before a newer one already applied, or before a push that reported a panel unreachable, cannot
  // undo them. Home Assistant's pushes are the authority on reachability.
  #apply(view,sent=this.#pushSeq) {
    if(sent>=this.#appliedSent){this.#appliedSent=sent;this.#applyPanels(view.panels??[],sent);}
    // Only a complete library snapshot advances the token used by central mutations.
    if(Number.isInteger(view.generation)&&view.generation<this.#generation)return;
    this.#profiles=view.profiles??[];this.#generation=view.generation;this.#loaded=true;
    this.#writable=view.writable!==false;this.#storage=view.storage_status??'';
    this.#storedYamlBytes=view.stored_yaml_bytes??null;
    if(this.#key&&!this.#dirty&&!this.#profiles.some(p=>p.key===this.#key)){
      this.#key='';this.#editKey='';this.#copy=false;this.#setText('',false);
    }
    // A clean latest revision that another save has replaced is now history: read-only, with nothing to save over.
    if(this.#editKey&&!this.#dirty&&this.#profiles.find(p=>p.key===this.#editKey)?.is_head===false){this.#editKey='';this.#loadedLatest=false;this.#setText(this.#editor.getValue(),false,this.#loadedKey);}
    this.#assignments=view.assignments??[];this.#migrations=view.migrations??{};this.#recovery=view.recovery??[];
    this.#discovery=view.discovery??null;
  }
  #applyPanels(panels,sent) {
    this.#panels=panels;
    // A panel coming online starts a new online period: what it reported before is no longer current.
    for(const panel of this.#panels){
      const online=panel.online===true&&!((this.#downSeq.get(panel.entry_id)??0)>sent);
      panel.online=online;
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
        try{catalog=await this.#readPanel(sent);}catch{/* lands as a failed read */}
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
  // Two revisions are the same profile when they share a logical identity: custom revisions by profile_id, and a
  // supplied revision kept as history with its current one, so a panel running it still counts as using the profile.
  // Two current supplied revisions stay distinct.
  #sameProfile(a,b) { return !!a&&!!b&&(a.key===b.key||!!a.profile_id&&a.profile_id===b.profile_id&&(a.source==='custom'&&b.source==='custom'||a.is_head===false||b.is_head===false)); }
  #usage(profile) {
    return this.#panels.flatMap(panel=>{
      const observation=this.#observation(panel.entry_id,{rows:true});
      if(!observation.fresh)return [];
      const active=observation?.catalog?.active;
      const member=this.#observedProfile(active);
      return this.#sameProfile(profile,member)?[{panel,observation,active,member}]:[];
    });
  }
  // Panels that use a profile by assignment: chosen for the panel, or what its default resolves to (a type default
  // with no panel of that hardware uses nothing).
  #assigned(profile) {
    const byKey=key=>this.#profiles.find(p=>p.key===key);
    return [...this.#assignments.filter(a=>a.scope==='panel'&&this.#sameProfile(profile,byKey(a.key))),
      ...this.#panels.filter(panel=>panel.default?.state==='assigned'&&!this.#assignments.some(a=>a.scope==='panel'&&a.target===panel.entry_id)&&this.#sameProfile(profile,byKey(panel.default.key)))];
  }
  #availableProfiles() {
    const heads=this.#profiles.filter(p=>p.is_head!==false);
    const score=profile=>{
      const usage=this.#usage(profile);
      return [usage.filter(u=>u.observation.fresh).length,Number(profile.follower_count??0)+this.#assigned(profile).length,usage.length];
    };
    return heads.map(profile=>({profile,score:score(profile)})).filter(p=>p.score.some(Boolean))
      .sort((a,b)=>b.score[0]-a.score[0]||b.score[1]-a.score[1]||b.score[2]-a.score[2]||a.profile.display_name.localeCompare(b.profile.display_name))
      .map(p=>p.profile);
  }
  async #readDesired(target) {
    if(!target||target!==this.#target)return;
    const request=++this.#desiredRequest;
    if(!this.#panels.find(p=>p.entry_id===target)?.online){this.#desired=null;this.#desiredError=this.#m.offlineDesired;this.render();return;}
    const sent=this.#beginRead(target),at=this.#session(target);
    try {
      const view=await this.#ws('desired',{entry_id:target});
      if(target!==this.#target||request!==this.#desiredRequest||at!==this.#session(target)||view.generation<this.#generation)return;
      // Permissions in a desired state hold for the online period they were read in (sent.epoch), never after a reconnect.
      this.#desired={...view,readKey:`${sent.epoch}:${sent.revision}`};this.#desiredError='';
      if(view.catalog)this.#land(sent,view.catalog);
    }catch(e){if(target===this.#target&&request===this.#desiredRequest){this.#desired=null;this.#desiredError=e.message||this.#m.failed;}}
    this.render();
    // The hardware facts supplied profiles are matched on. An older app has none; the line is then left out.
    try{const report=await this.#ws('report',{entry_id:target});if(target===this.#target&&request===this.#desiredRequest&&at===this.#session(target)){this.#hardware=report?.facts??null;this.#hardwareAt=at;this.render();}}
    catch{if(target===this.#target&&request===this.#desiredRequest){this.#hardware=null;this.render();}}
  }
  // Whether a revision a reply describes is the latest, by the newer of the reply and the applied list. A listed
  // revision goes by the list; one the list lacks was deleted if the list is at least as new as the reply, and is
  // simply too new for it otherwise.
  #latest(profile,generation) {
    if(profile.is_head===false)return false;
    const listed=this.#profiles.find(p=>p.key===profile.key);
    return listed?listed.is_head!==false:Number.isInteger(generation)&&generation>this.#generation;
  }
  // Send acts on the profile the editor holds, and only while what was loaded is the latest revision. One rule for
  // the buttons and for #run.
  #holds(key) { return !!key&&this.#profiles.some(p=>p.key===key)&&this.#loadedKey===key&&this.#loadedLatest; }
  async #get(key) {
    if(!key){this.render();return;}
    const request=++this.#request, edits=this.#edits;
    this.#loadingKey=key;this.render();
    try {const view=await this.#ws('get',{key});if(request!==this.#request||edits!==this.#edits)return;
      // A revision is editable only if it is the latest in both the reply and the newest list: a list that landed
      // first may already have made it history.
      const listed=this.#profiles.find(p=>p.key===key);
      const head=!this.#loaded||this.#latest(view.profile,view.generation);
      // A revision a newer list has deleted opens nothing.
      if(this.#loaded&&!listed&&!head){this.#status=this.#m.failed;this.#error=true;return;}
      this.#loadedLatest=head;
      this.#key=key;this.#copy=false;this.#editKey=view.profile.source==='custom'&&head?key:'';this.#setText(view.profile.yaml,view.profile.source!=='stock'&&head,key);this.#dirty=false;this.#status='';this.#error=false;
    }catch(e){if(request===this.#request){this.#status=e.message||this.#m.failed;this.#error=true;}}
    finally{if(request===this.#request)this.#loadingKey=null;this.render();}
  }
  // Keep the display evidence for an exact catalogue and panel session even when a
  // later lean Desired reply wins the ordinary observation.
  async #readPanel(read) {
    const target=read.entry;
    const tools=target===this.#target&&this.#targetOnline()&&this.#readKey(target)===`${read.epoch}:${read.revision}`;
    const at=this.#session(target),listRequest=this.#listRequest;
    const request=tools?++this.#matchedRulesRequest:0;
    let catalog=null;
    try{
      const view=await this.#ws('panel',{entry_id:target,...(tools?{include_matched_rule:true}:{})});
      catalog=view.catalog??null;
      return catalog;
    }finally{
      if(tools&&this.#shown&&listRequest===this.#listRequest&&request===this.#matchedRulesRequest&&at===this.#session(this.#target)){
        const rules=new Map((catalog?.profiles??[]).filter(row=>row.origin==='bundled'&&row.ref&&row.matched_rule)
          .map(row=>[matchRefKey(row.ref),row.matched_rule]));
        this.#matchedRules={at,revision:catalog?.catalog_revision,rules};
      }
    }
  }
  // On a target change the fleet may already hold a lean catalogue. This read
  // only fills in the explanation and cannot affect recovery or row actions.
  async #readMatchRules(target) {
    if(!this.#shown||!this.#targetOnline())return;
    try{await this.#readPanel(this.#beginRead(target));}catch{/* the explanation is optional */}
    this.render();
  }
  async #inspect(target) {
    const request=this.#listRequest,sent=this.#beginRead(target);
    let catalog;
    try {catalog=await this.#readPanel(sent);}
    catch(error){
      if(target===this.#target&&request===this.#listRequest&&this.#shown)this.#land(sent,null);
      throw error;
    }
    if(target!==this.#target||request!==this.#listRequest||!this.#shown)return false;
    // An older answer arriving after a newer one changes nothing the tools use; what is shown is the newer one.
    this.#land(sent,catalog);
    this.#inspected=true;
    return true;
  }
  // What Refresh shows, drawn from the Check panel's current observation every time, so a newer read replaces it.
  #inspectDetail() {
    const c=this.#observation(this.#target).fresh?this.#targetCatalog:null;
    if(!c)return '';
    let detail=`${this.#m.selection}: ${JSON.stringify(c.selection??null)}\n${this.#m.activationState}: ${c.activation?.state??'—'}\n${c.activation?.state==='active'?this.#m.active:this.#m.reportedProfile}: ${c.active?.display_name??'—'}${c.active?.ref ? ` (${c.active.ref.id} @ ${c.active.ref.revision})` : ''}`;
    if(c.activation?.message)detail+=`\n${c.activation.message}`;
    return detail;
  }
  // One action at a time. `opts` carries what a row's own control names: its panel, profile key or panel revision.
  async #run(action,opts={}) {
    if(this.#busy||this.#loadingKey!==null)return;
    const key=this.#key,target=this.#target,edits=this.#edits,sentSeq=this.#pushSeq;
    const selected=this.#profiles.find(p=>p.key===key);
    const writes=['save','delete','capture','assign-type','clear-type','assign-panel','reconcile'];
    if(writes.includes(action)&&!this.#writable)return;
    if(action==='assign-type'&&(!selected||this.#dirty||selected.is_head===false))return;
    if(['assign-type','clear-type'].includes(action)&&(!this.#sendType()||this.#copy||!this.#holds(key)))return;
    // The Send row assigns the profile in the editor, which must be saved; a panel's menu names its own choice.
    if(action==='assign-panel'&&(!opts.entry||opts.send&&(!this.#holds(key)||this.#dirty||selected?.is_head===false)))return;
    if(['inspect','capture'].includes(action)&&!target)return;
    if(action==='reconcile'&&!opts.entry)return;
    let recoveryFields;
    if(Object.hasOwn(PANEL_RECOVERY,action)) {
      if(!this.#canRecover(action))return;
      let message=formatFrontendMessage(this.#m[PANEL_RECOVERY[action]],{panel:this.#panelName(target)});
      const selectsAutomatic=action==='select_auto'||this.#targetCatalog.rollback_auto===true;
      recoveryFields={
        entry_id:target,expected_generation:this.#generation,
        expected_catalog_revision:this.#targetCatalog.catalog_revision,confirm:true,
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
    const scoped=['inspect','reconcile','assign-panel',...Object.keys(PANEL_RECOVERY)].includes(action);
    // The panel a panel action reports on: a row's own panel for Send again and a row's menu, else the Check panel.
    // Its result is shown in the Check card only while that is the Check panel (#mine), checked before every write.
    const entry=['reconcile','assign-panel'].includes(action)?opts.entry:target;
    const mine=()=>!scoped||entry===this.#target;
    this.#busy=true;if(mine()){this.#status=this.#m.working;this.#error=false;}this.#statusFor=scoped?entry:'';this.#statusAt=scoped?this.#session(entry):'';this.render();
    try {
      let view;
      if(action==='inspect') {const landed=await this.#inspect(target);await this.#readDesired(target);if(mine())this.#status=landed?this.#m.refreshed:'';}
      else if(action==='delete') {
        view=await this.#ws('delete',{key,expected_generation:this.#generation});
        // Edits typed while the Delete was on its way stay a shared edit of the deleted profile, as after a Save: the
        // next Save is refused and the page says to use Edit a copy or Discard. No new profile without Edit a copy.
        this.#key='';this.#copy=false;if(!this.#dirty){this.#editKey='';this.#setText('',false);}
        this.#apply(view,sentSeq);this.#status=this.#dirty?this.#m.unsaved:this.#m.deleted;
      } else if(['assign-type','clear-type','assign-panel'].includes(action)) {
        const scope=action==='assign-panel'?'panel':'type';
        const assigned=scope==='panel'?opts.key:action==='clear-type'?null:key;
        view=await this.#ws('assign',{scope,target:scope==='type'?this.#sendType():opts.entry,key:assigned,expected_generation:this.#generation});
        this.#apply(view,sentSeq);await this.#readDesired(target);if(mine())this.#status=this.#m.assignmentSaved;
      } else if(action==='reconcile') {
        view=await this.#ws('reconcile',{entry_ids:[opts.entry],expected_generation:this.#generation});
        const results=view.results??[];
        if(mine()){
          this.#inspected=false;this.#detail=results.map(r=>`${this.#panelName(r.entry_id)}: ${this.#stateName(r.state)}${r.ref?` · ${r.ref.id} @ ${r.ref.revision}`:''}${r.reason?` · ${r.reason}`:''}${r.assignment_changed?` · ${this.#m.assignmentChanged}`:''}`).join('\n')+`\n\n${JSON.stringify(results,null,2)}`;
          const changed=results.some(r=>r.assignment_changed||r.reason==='assignment_changed');
          this.#error=results.some(r=>r.state!=='delivered')||changed;this.#status=changed?this.#m.assignmentChanged:this.#m.reconcileResult;
        }
        await this.load();
      } else if(action==='save'||action==='capture') {
        // Preserve the edit's original identity across refreshes. A remotely advanced head must
        // conflict rather than silently turning this shared edit into an independent copy.
        const editsShared=action==='save'&&!!this.#editKey;
        const copying=action==='save'&&this.#copy;
        const submittedGeneration=this.#generation;
        const fields=action==='save'?{yaml:this.#editor.getValue(),...(editsShared?{edit_key:this.#editKey}:{})}:{entry_id:target,ref:opts.ref};
        view=await this.#ws(action,{...fields,expected_generation:submittedGeneration});
        // An exact custom revision may already exist, including in another profile's history.
        // That no-op save keeps the generation unchanged; it did not create an independent copy.
        if(copying&&view.generation===submittedGeneration){this.#status=this.#m.copyNeedsChange;this.#error=true;return;}
        // A capture can return a revision the library already keeps as history: it opens read-only, as from the history menu.
        const head=view.profile.source==='custom'&&this.#latest(view.profile,view.generation);
        this.#request++;this.#loadingKey=null;if(view.generation>this.#generation)this.#generation=view.generation;
        // A Save's own revision is what the draft now continues, even with edits typed while it was on its way: the
        // next Save advances it rather than making another copy. A capture is a different profile: a draft typed
        // while it was on its way keeps the identity it had, and the capture is only added to the library.
        // Edits typed during a Save stay a shared edit of what was saved, even if another admin has since replaced or
        // deleted it: the next Save then conflicts and says so (sharedReplaced); only Edit a copy makes a new profile.
        const pending=action==='save'&&edits!==this.#edits;
        if(action==='save'||edits===this.#edits){this.#key=view.profile.key;this.#copy=false;this.#editKey=head||pending?view.profile.key:'';this.#loadedLatest=head;}
        if(edits===this.#edits){this.#setText(view.profile.yaml,head,view.profile.key);this.#dirty=false;}
        else if(action==='save')this.#loadedKey=view.profile.key;
        this.#status=edits!==this.#edits?this.#m.unsaved:!head?this.#m.revisionHistory:editsShared?this.#m.savedFollowing:this.#m.saved;
        await this.load();
      } else if(recoveryFields) {
        view=await this.#ws(action,recoveryFields);
        const ok=view.outcome==='applied'&&view.result?.ok===true;
        this.#error=!ok;
        this.#status=ok?this.#m.activationRequested:this.#m.refused;
        this.#detail=operationDetails(view);this.#inspected=false;
        if(!mine()){this.#status='';this.#error=false;this.#detail='';}
        await this.#readDesired(target);
      }
    }catch(e){
      const conflict=e.code==='profile_conflict'||e.error?.code==='profile_conflict';
      if(!mine()){this.#status='';this.#error=false;if(conflict)await this.load();}
      else{if(conflict){await this.load();this.#status=this.#m.conflict;}else this.#status=e.message||this.#m.failed;this.#error=true;
        const edited=this.#profiles.find(p=>p.key===this.#editKey);
        if(action==='save'&&this.#editKey&&(!edited||edited.is_head===false))this.#status=this.#m.sharedReplaced;}
    }
    finally{
      // A panel action that finishes after Check moved to another panel reports nothing there.
      if(!mine()){this.#status='';this.#error=false;this.#detail='';}
      this.#busy=false;this.render();
    }
  }
  // The Check panel's catalogue is the one observation every read lands in (#land): what Panel tools show, whether
  // it is fresh, and the revision recovery is checked against all come from it, never from a copy held aside.
  get #targetCatalog() { return this.#observation(this.#target).catalog??null; }
  #canRecover(action) {
    const observation=this.#observation(this.#target),revision=observation.catalog?.catalog_revision;
    return this.#targetOnline()&&observation.fresh
      &&Number.isInteger(revision)&&this.#desired?.catalog?.catalog_revision===revision
      &&this.#desired.readKey===this.#readKey(this.#target)
      &&this.#desired.generation===this.#generation&&this.#desired.recovery?.[action]===true;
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
  // The desired state read for the Check panel, only while its session is the current one.
  get #currentDesired() { return this.#desired&&this.#targetOnline()&&this.#desired.readKey===this.#readKey(this.#target)?this.#desired:null; }
  #updateStatus(panel) {
    const observed=this.#currentDesired?.convergence;
    const status=(panel.entry_id===this.#target&&observed&&(!panel.convergence||sameRef(observed.desired_ref,panel.convergence.desired_ref))?observed:panel.convergence)??{};
    const observation=this.#observation(panel.entry_id,{rows:true});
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
  // The hardware type Use for every acts on comes from the open profile, as draft 9 has it: a supplied profile's
  // own hardware. For a custom profile the owner picks one, and that pick belongs to the profile it was made for.
  // The Check panel never decides it.
  #profileType() {
    // Only a supplied profile is known to match its own hardware. A custom profile's match rules may differ from
    // the supplied profile whose id it kept, so its hardware is always the owner's explicit pick.
    const selected=this.#profiles.find(p=>p.key===this.#key);
    return selected?.source==='stock'&&this.#profiles.some(p=>p.source==='stock'&&p.ref.id===selected.ref.id)?selected.ref.id:'';
  }
  #pickedType() { return this.#typePick.key===this.#key?this.#typePick.type:''; }
  // The type Send acts on is the one the menu shows: the owner's pick for this profile, else a supplied profile's
  // own hardware. Use or Stop then follows whether this profile is that type's default, so any number of type
  // defaults can be added or stopped one at a time.
  #heldTypes() {
    const selected=this.#profiles.find(p=>p.key===this.#key);
    return selected?this.#assignments.filter(a=>a.scope==='type'&&this.#sameProfile(selected,this.#profiles.find(p=>p.key===a.key))).map(a=>a.target):[];
  }
  // The menu shows for a custom profile, and for a supplied one while it is also another type's default.
  #picking() { const own=this.#profileType();return !!this.#key&&(!own||this.#heldTypes().some(t=>t!==own)); }
  // A pick counts only while the menu shows it, so a hidden menu never decides what is written.
  #sendType() { return (this.#picking()?this.#pickedType():'')||this.#profileType(); }
  #typeAssigned() {
    const type=this.#sendType(),selected=this.#profiles.find(p=>p.key===this.#key);
    return !!type&&!!selected&&this.#assignments.some(a=>a.scope==='type'&&a.target===type&&this.#sameProfile(selected,this.#profiles.find(p=>p.key===a.key)));
  }
  #typeName(id) { return this.#profiles.find(p=>p.source==='stock'&&p.ref.id===id&&p.is_head!==false)?.display_name??id; }
  // A menu built from groups of [value,label] rows; rebuilt only when its rows change, so an open menu survives
  // a refresh. A group without a label is plain options.
  #menu(el,groups,value) {
    const signature=JSON.stringify(groups);
    if(el.dataset.options!==signature){
      el.dataset.options=signature;el.replaceChildren();
      for(const group of groups){
        if(!group.rows.length)continue;
        const parent=group.label?document.createElement('optgroup'):el;
        if(group.label){parent.label=group.label;el.append(parent);}
        for(const [key,label] of group.rows){const o=document.createElement('option');o.value=key;o.textContent=label;parent.append(o);}
      }
    }
    if(el.value!==value)el.value=value;
  }
  // The panel's hardware, as the panel's own catalogue names the supplied profile matching it.
  #hardwareName(catalog) { return catalog?.profiles?.find(p=>p.origin==='bundled'&&p.matches_this_device===true)?.display_name??''; }
  // One panel's row: its stored assignment in the menu, and its state only from what the panel reports
  // (#updateStatus). The two are never merged: a saved choice is not proof of what runs.
  #panelRow(panel) {
    const m=this.#m;
    const {status,state,enrolled,observation,healthy}=this.#updateStatus(panel);
    const catalog=observation?.catalog;
    const stored=this.#assignments.find(a=>a.scope==='panel'&&a.target===panel.entry_id);
    // What "no choice for this panel" gives, as Home Assistant's resolver reports it for this panel with any
    // panel override set aside (panel.default): a shared type default with its own type, or the supplied
    // automatic profile. Nothing is guessed here; with no resolution the option is plain Automatic.
    const resolved=panel.default?.state==='assigned'?panel.default:null;
    const fallback=resolved?this.#profiles.find(p=>p.key===resolved.key):null;
    const automatic=fallback&&resolved.scope==='type'?formatFrontendMessage(m.everyType,{profile:fallback.display_name,type:this.#typeName(resolved.target)}):fallback?formatFrontendMessage(m.automaticNamed,{profile:fallback.display_name}):m.automatic;
    const matching=new Set((catalog?.profiles??[]).filter(p=>p.matches_this_device===true).map(p=>p.ref.id));
    const choices=this.#profiles.filter(p=>p.is_head!==false&&(p.source==='custom'||matching.has(p.ref.id)||p.key===stored?.key));
    const offline=!panel.online;
    const tone=offline?'wait':healthy?'ok':ATTENTION.has(state)?'bad':enrolled?'wait':'';
    const chip=offline?m.offlineShort:healthy?m.stateUpToDate:ATTENTION.has(state)?this.#stateName(state):!enrolled&&observation?.fresh&&catalog?.active?m.stateRunning:this.#stateName(state);
    // What the panel reports it runs, apart from the saved choice; only when the row is not simply up to date.
    const reported=catalog?.active;
    const runs=!healthy&&reported?formatFrontendMessage(observation?.fresh&&!offline?m.runsProfile:m.lastRanProfile,{profile:`${reported.display_name??reported.ref.id} · ${String(reported.ref.revision).slice(0,8)}`}):'';
    // The panel's own reason for a failed update, as the previous tab showed it.
    const note=[offline?m.updatesOnReconnect:SEND_AGAIN.has(state)?m.keptLastWorking:'',healthy?'':status.error,runs].filter(Boolean).join(' · ');
    return {entry:panel.entry_id,title:panel.title,hardware:this.#hardwareName(catalog),automatic,value:stored?.key??'',
      choices:choices.map(p=>[p.key,`${p.display_name}${p.source==='stock'?` · ${m.stock}`:''}`]),tone,chip,note,again:SEND_AGAIN.has(state)&&!offline&&(SEND_AGAIN.has(status.state)||this.#observation(panel.entry_id).fresh)};
  }
  #renderPanels(blocked) {
    const m=this.#m;
    const rows=this.#panels.map(panel=>this.#panelRow(panel));
    const built=keyedRows(this.#$('panels'),rows,row=>row.entry,row=>JSON.stringify(row),row=>{
      // frow lends the row the shared field-row menu style; .pr-prow sets its grid.
      const el=document.createElement('div');el.className='frow pr-prow';
      const name=document.createElement('span');name.className='pr-pname';name.textContent=row.title;
      if(row.hardware){const hw=document.createElement('small');hw.textContent=row.hardware;name.append(hw);}
      const choice=document.createElement('span');choice.className='pr-pchoice';
      const menu=document.createElement('select');menu.dataset.entry=row.entry;menu.setAttribute('aria-label',formatFrontendMessage(m.profileFor,{panel:row.title}));
      choice.append(menu);
      const state=document.createElement('span');state.className='pr-pstate';
      if(row.again){const again=document.createElement('button');again.type='button';again.className='pbtn';again.dataset.entry=row.entry;again.textContent=m.sendAgain;state.append(again);el.again=again;}
      const words=document.createElement('span');
      const chip=document.createElement('span');chip.className=`pr-chip${row.tone?` ${row.tone}`:''}`;chip.textContent=row.chip;words.append(chip);
      if(row.note){const note=document.createElement('small');note.textContent=row.note;words.append(note);}
      state.append(words);
      el.append(name,choice,state);el.menu=menu;
      return el;
    });
    // Menus are filled after keyedRows, so a row whose text did not change keeps its open menu and value.
    for(const [index,row] of rows.entries()){
      const menu=built[index].menu;
      this.#menu(menu,[{rows:[['',row.automatic],...row.choices]}],row.value);
      setDisabled(menu,blocked||!this.#writable);
      if(built[index].again)setDisabled(built[index].again,blocked||!this.#writable);
    }
    const attention=rows.filter(r=>r.tone==='bad').length,offline=this.#panels.filter(p=>!p.online).length;
    setText(this.#$('panels-count'),formatFrontendMessage(m.panelsCount,{count:rows.length}));
    setText(this.#$('panels-attention'),[attention?formatFrontendMessage(m.panelsAttention,{count:attention}):'',offline?formatFrontendMessage(m.panelsOffline,{count:offline}):''].filter(Boolean).map(t=>` · ${t}`).join(''));
    const failing=this.#discovery&&(this.#discovery.state==='error'||this.#discovery.errors?.length);
    setText(this.#$('discovery'),failing?`${m.discoveryFailed}${this.#discovery.errors?.length?`\n${this.#discovery.errors.map(error=>typeof error==='string'?error:JSON.stringify(error)).join('\n')}`:''}`:'');
    setHidden(this.#$('discovery'),!failing);
  }
  // Profiles on this panel, as the chosen panel last reported them.
  #renderInstalled(blocked) {
    const m=this.#m;
    const panel=this.#panels.find(p=>p.entry_id===this.#target);
    // One observation gives both the list and whether it is current: a list kept from an earlier read (the panel
    // offline, or its last read failed) says when it was seen, not what runs now.
    const observation=this.#observation(this.#target);
    const catalog=observation.catalog;
    const fresh=!!panel?.online&&observation.fresh;
    const rows=installedRows(catalog);
    const pinned=catalog?.selection?.mode==='pinned';
    const evidence=this.#matchedRules;
    const rules=fresh&&evidence?.at===this.#session(this.#target)&&Number.isInteger(evidence.revision)
      &&evidence.revision===catalog.catalog_revision?evidence.rules:null;
    const items=!panel?[]:rows.map(row=>{
      // Any kept revision counts as in the library; only a current one can be assigned.
      const kept=this.#profiles.some(p=>sameRef(p.ref,row.ref));
      const inLibrary=this.#profiles.find(p=>p.is_head!==false&&p.source===(row.origin==='bundled'?'stock':'custom')&&sameRef(p.ref,row.ref));
      return {ref:row.ref,name:row.display_name??row.ref.id,running:row.active===true,switching:row.selected===true&&row.active!==true,fresh,
        origin:row.origin==='bundled'?m.stock:m.custom,bundled:row.origin==='bundled',
        matchedRule:matchedRuleLine(row.origin==='bundled'?rules?.get(matchRefKey(row.ref)):null,m),
        why:row.active===true?(pinned?m.rowPinned:m.rowAuto):row.selected===true?m.rowSelected:m.rowMatches,
        capture:row.origin!=='bundled'&&!kept,use:row.active!==true&&row.selected!==true&&!!inLibrary};
    });
    const empty=!panel?m.choosePanel:!panel.online?formatFrontendMessage(m.installedOffline,{panel:panel.title}):!catalog?formatFrontendMessage(m.installedReading,{panel:panel.title}):m.installedNone;
    const installed=keyedRows(this.#$('installed'),items.length?items:[{empty}],item=>item.empty??refKey(item.ref),item=>JSON.stringify(item),item=>this.#installedRow(item));
    for(const button of installed.map(row=>row.button).filter(Boolean))setDisabled(button,blocked||!this.#writable||!fresh||this.#dirty&&button.dataset.action==='capture');
    // Facts belong to the session they were read in; a newer session shows none until it answers.
    const hw=this.#hardwareAt===this.#session(this.#target)?this.#hardware:null;
    const facts=hw&&(hw.product_version||hw.model||hw.device)?formatFrontendMessage(m.panelFacts,{product:hw.product_version??'—',model:hw.model??'—',device:hw.device??'—'}):'';
    setText(this.#$('facts'),facts);setHidden(this.#$('facts'),!facts);
  }
  #installedRow(item) {
    const m=this.#m;
      if(item.empty){const p=document.createElement('p');p.className='profile-empty';p.textContent=item.empty;return p;}
      const el=document.createElement('div');el.className='pr-irow';
      const name=document.createElement('span');name.className='pr-iname';name.textContent=item.name;
      if(item.running||item.switching){const chip=document.createElement('span');chip.className='pr-chip run';chip.textContent=item.fresh?(item.running?m.chipRunning:m.chipSwitching):(item.running?m.chipLastRunning:m.chipLastSwitching);name.append(' ',chip);}
      const why=document.createElement('small');why.textContent=`${item.origin} · ${item.why}`;
      el.append(name,why);
      if(item.matchedRule){
        const matched=document.createElement('small');matched.textContent=item.matchedRule;el.append(matched);
      }
      if(item.capture||item.use){
        const button=document.createElement('button');button.type='button';button.className='pbtn';
        button.dataset.ref=JSON.stringify(item.ref);button.dataset.origin=item.bundled?'bundled':'imported';button.dataset.action=item.capture?'capture':'use';
        button.textContent=item.capture?m.copyToLibrary:m.useThis;el.append(button);el.button=button;
      }
      return el;
      }
  // A Check result describes the panel as it was read when it ran (#checkedKey). Once the panel's session or
  // catalogue moves on, the result, a reply still on its way and its status are dropped together.
  #dropStaleCheck() {
    // A panel action's status and detail go once the session they were made in has moved on.
    if(this.#statusFor&&this.#statusFor===this.#target&&this.#statusAt&&this.#statusAt!==this.#session(this.#target)&&!this.#busy){this.#status='';this.#error=false;this.#detail='';this.#statusFor='';this.#statusAt='';}
    if(!this.#checkedKey||this.#checkedKey===this.#session(this.#target))return;
    this.#checkedKey='';this.#validating++;this.#issues=null;this.#diff=null;this.#renderIssues();
    if(this.#statusFor===this.#target){this.#status='';this.#error=false;this.#statusFor='';}
  }
  render() {
    this.#dropStaleCheck();
    // Schema hints belong to the session they were read in.
    if(this.#schema&&this.#schemaAt!==this.#session(this.#target)){this.#schema=null;this.#schemaAt='';this.#editor?.setSchema?.([]);}
    const theme=this.#pageTheme??'';
    if(theme!==this.#theme){this.#theme=theme;this.#editor.setTheme?.(theme||null);}
    const m=this.#m;setHidden(this.#root.querySelector('#all-profiles'),!this.#shown);
    for(const [id,key] of Object.entries(TEXT))setText(this.#$(id),m[key]);
    const blocked=this.#busy||this.#loadingKey!==null;
    // Storage: a line only when something is wrong, since saving is then off.
    const storage=!this.#loaded?'':this.#storage==='unreadable'?m.storageUnreadable:this.#writable?'':m.storageReadOnly;
    setText(this.#$('storage'),storage);setHidden(this.#$('storage'),!storage);
    this.#renderPanels(blocked);
    // Edit: the profiles your panels use, earlier versions of the chosen one, then the rest.
    const selected=this.#profiles.find(p=>p.key===this.#key);
    const used=this.#availableProfiles();
    const label=p=>`${p.display_name} · ${p.source==='stock'?m.stock:m.custom}`;
    // History follows the library's logical identity: two saved copies can share a YAML id.
    const logical=p=>p.profile_id??`${p.source}:${p.ref.id}`;
    const earlier=selected?this.#profiles.filter(p=>p.is_head===false&&logical(p)===logical(selected)):[];
    const rest=this.#profiles.filter(p=>p.is_head!==false&&!used.includes(p));
    const head=selected?.is_head===false?this.#profiles.find(p=>p.is_head!==false&&logical(p)===logical(selected)):selected;
    this.#menu(this.#$('library'),[
      {rows:[['',m.chooseProfile]]},
      {label:m.groupUsed,rows:used.map(p=>[p.key,label(p)])},
      {label:head?formatFrontendMessage(m.groupEarlier,{profile:head.display_name}):'',rows:earlier.map(p=>[p.key,formatFrontendMessage(m.readOnlyVersion,{label:[p.content_version,p.ref.revision.slice(0,8)].filter(Boolean).join(' · ')})])},
      {label:m.groupCustom,rows:rest.filter(p=>p.source==='custom').map(p=>[p.key,label(p)])},
      {label:m.groupSupplied,rows:rest.filter(p=>p.source==='stock').map(p=>[p.key,p.display_name])},
    ],this.#loadingKey??this.#key);
    const users=selected?this.#panels.filter(panel=>this.#usage(selected).some(u=>u.panel.entry_id===panel.entry_id)).map(p=>p.title):[];
    const editingShared=!!this.#editKey;
    const help=this.#copy?(selected?m.copyHelp:m.saveNew):selected?.is_head===false&&!editingShared?m.revisionHistory:this.#dirty?m.unsaved:selected?.source==='stock'?m.stockHelp:selected?m.customHelp:'';
    setText(this.#$('source'),[users.length?formatFrontendMessage(m.usedBy,{panels:users.join(', ')}):'',help].filter(Boolean).join(' '));
    const lines=this.#editor.getValue().split('\n').length;
    setText(this.#$('yaml-label'),formatFrontendMessage(m.yamlLines,{count:lines}));
    setHidden(this.#$('library-size'),this.#storedYamlBytes===null);
    if(this.#storedYamlBytes!==null)setText(this.#$('library-size'),formatFrontendMessage(m.librarySize,{size:backupSize(this.#storedYamlBytes,this.#host.hass()?.language)}));
    const frame=this.#$('editor-frame');
    if(frame.style&&!frame.style.height&&!frame.classList?.contains('pr-editor-full'))frame.style.height=`calc(${EDITOR_LINES} * 1.45 * 13px + 8px)`;
    setText(this.#$('full-title'),this.#copy?`${selected?.display_name??m.editSection} · ${selected?m.copyHelp:m.saveNew}`:selected?.display_name??m.editSection);
    setText(this.#$('full-status'),this.#status);
    // Check
    const panelRows=[['',m.choosePanel],...this.#panels.map(p=>[p.entry_id,`${p.title}${p.online?'':` (${m.offline})`}`])];
    for(const id of ['target','tools-target'])this.#menu(this.#$(id),[{rows:panelRows}],this.#target);
    const online=this.#targetOnline();
    const targetName=this.#panelName(this.#target);
    // Send
    // A shared edit whose revision someone else has since replaced or deleted cannot be saved over it: Save still
    // sends its own revision, so Home Assistant refuses it rather than a copy being made silently, and the text
    // here and after a refusal gives the two ways on (Edit a copy, Discard) instead of a retry.
    const edited=this.#profiles.find(p=>p.key===this.#editKey);
    const replaced=this.#dirty&&!this.#copy&&!!this.#editKey&&this.#loaded&&(!edited||edited.is_head===false);
    const impact=replaced?m.sharedReplaced:this.#dirty||this.#copy?(editingShared?(selected?.follower_count>0?formatFrontendMessage(m.saveFollowers,{count:selected.follower_count}):m.saveProfile):this.#copy?(selected?m.copyHelp:m.saveNew):m.saveProfile):m.saveNothing;
    setText(this.#$('save-impact'),impact);
    setText(this.#$('assign-panel'),formatFrontendMessage(m.tryOn,{panel:targetName||'—'}));
    const holds=this.#holds(this.#key);
    const history=selected?.is_head===false||!!this.#key&&this.#loadedKey===this.#key&&!this.#loadedLatest;
    const canTry=holds&&!this.#dirty&&selected?.is_head!==false&&!!this.#target;
    setText(this.#$('assign-panel-help'),!this.#target?m.choosePanel:history?m.revisionHistory:this.#key&&!holds&&!this.#dirty?m.openProfileFirst:this.#dirty||!this.#key?m.tryNeedsSave:`${formatFrontendMessage(m.tryOnHelp,{panel:targetName})}${online?'':` ${m.updatesOnReconnect}.`}`);
    const own=this.#profileType();
    const types=[...new Map(this.#profiles.filter(p=>p.source==='stock'&&p.is_head!==false).map(p=>[p.ref.id,p.display_name])).entries()];
    this.#menu(this.#$('type'),[{rows:[['',m.chooseType],...types]}],this.#sendType());
    // A custom profile always picks; a supplied one shows the menu only while it is also another type's default.
    const picking=this.#picking();
    setHidden(this.#$('type'),!picking);setHidden(this.#$('type-pick'),!picking);setAttr(this.#$('type'),'aria-label',m.profileType);
    const type=this.#sendType(),assignedType=this.#typeAssigned();
    setText(this.#$('assign-type'),type?formatFrontendMessage(assignedType?m.stopForType:m.useForType,{type:this.#typeName(type)}):formatFrontendMessage(m.useForType,{type:'—'}));
    setText(this.#$('assign-type-help'),history&&!this.#copy?m.revisionHistory:this.#key&&!holds&&!this.#dirty&&!this.#copy?m.openProfileFirst:this.#copy?m.tryNeedsSave:!type?(picking?m.chooseTypeHelp:this.#dirty?m.tryNeedsSave:m.noType):assignedType?m.stopForTypeHelp:this.#dirty||!this.#key?m.tryNeedsSave:m.useForTypeHelp);
    // Panel tools and Recovery
    this.#renderInstalled(blocked);
    setText(this.#$('recovery-for'),this.#target?formatFrontendMessage(m.recoveryFor,{panel:targetName}):m.choosePanel);
    const recoveryValue=this.#$('recovery').value;
    this.#menu(this.#$('recovery'),[{rows:[['',m.chooseRecovery],...this.#recovery.map(p=>[refKey(p.ref),`${p.display_name??p.ref.id} · ${String(p.ref.revision).slice(0,8)}`])]}],recoveryValue);
    setText(this.#$('central-recovery-note'),m.centralRecoveryManaged);
    setHidden(this.#$('central-recovery-note'),!this.#currentDesired?.recovery?.managed);
    // What can be pressed now
    for(const id of ['library','target','tools-target','recovery','type'])setDisabled(this.#$(id),blocked);
    setDisabled(this.#$('new'),blocked||this.#dirty);
    setDisabled(this.#$('fork'),blocked||!this.#key);
    setDisabled(this.#$('discard'),blocked||!this.#dirty);
    for(const id of ['validate','full-check'])setDisabled(this.#$(id),blocked||!online||!this.#editor.getValue().trim());
    setText(this.#$('validate-note'),this.#target&&!online?m.validationNeedsPanel:'');
    setHidden(this.#$('validate-note'),!this.#target||online);
    for(const id of ['save','full-save'])setDisabled(this.#$(id),blocked||!this.#dirty||!this.#loaded||!this.#writable);
    setDisabled(this.#$('delete'),blocked||this.#dirty||!this.#writable||selected?.can_delete!==true);
    setDisabled(this.#$('inspect'),blocked||!online);
    setDisabled(this.#$('assign-panel'),blocked||!this.#writable||!canTry);
    setDisabled(this.#$('assign-type'),blocked||!this.#writable||this.#copy||!holds||!type||!assignedType&&(!this.#key||this.#dirty||selected?.is_head===false));
    for(const action of Object.keys(PANEL_RECOVERY))setDisabled(this.#$(action),blocked||!this.#canRecover(action));
    setDisabled(this.#$('open-copy'),blocked||!this.#$('recovery').value);
    // A focused button that becomes disabled drops focus to the page body, out of the dialog's keys; the
    // dialog itself takes it, so Escape and Tab still work while an action is pending.
    const full=this.#$('full');
    if(!full.hidden){const active=this.#root.activeElement;if(!active||active.disabled||!full.contains(active))full.focus?.();}
    setText(this.#$('status'),this.#status);setHidden(this.#$('status'),!this.#status);setAttr(this.#$('status'),'data-kind',this.#error?'error':this.#status===m.valid?'ok':'info');setText(this.#$('detail'),this.#inspected?this.#inspectDetail():this.#detail);
  }
}
