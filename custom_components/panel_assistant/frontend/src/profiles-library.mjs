import { frontendMessages } from './frontend-localization.mjs';

export const PROFILES_CSS = `
.all .card.profiles-card{max-width:900px}.profiles-card select{width:100%;max-width:100%;margin-bottom:10px;color:var(--text);background:var(--bg)}
.profiles-actions{display:flex;flex-wrap:wrap;gap:8px;margin:10px 0}.profiles-card textarea{display:block;box-sizing:border-box;width:100%;min-height:300px;resize:vertical;padding:10px;background:var(--bg);color:var(--text);border:1px solid var(--chart-grid);border-radius:6px;font:13px/1.5 ui-monospace,monospace;tab-size:2}
.profiles-card label{display:block;margin:10px 0 6px}.profiles-card pre{white-space:pre-wrap;overflow-wrap:anywhere;font:13px/1.5 ui-monospace,monospace;max-height:280px;overflow:auto}.profiles-card [data-kind=error]{color:var(--log-error)}
`;
export const PROFILES_MARKUP = `<div id="all-profiles" hidden><section class="card profiles-card">
<h2 id="pr-title"></h2><p id="pr-note" class="help"></p>
<label id="pr-library-label" for="pr-library"></label><select id="pr-library"></select>
<p id="pr-source" class="help"></p>
<div class="profiles-actions"><button id="pr-new" class="pbtn" type="button"></button><button id="pr-fork" class="pbtn" type="button"></button><button id="pr-discard" class="pbtn" type="button"></button></div>
<label id="pr-yaml-label" for="pr-yaml"></label><textarea id="pr-yaml" spellcheck="false" autocomplete="off"></textarea>
<div class="profiles-actions"><button id="pr-save" class="pbtn primary" type="button"></button></div>
<label id="pr-target-label" for="pr-target"></label><select id="pr-target"></select>
<div class="profiles-actions"><button id="pr-inspect" class="pbtn" type="button"></button><button id="pr-preview" class="pbtn" type="button"></button><button id="pr-deliver" class="pbtn" type="button"></button></div>
<label id="pr-panel-label" for="pr-panel-profile"></label><select id="pr-panel-profile"></select>
<div class="profiles-actions"><button id="pr-capture" class="pbtn" type="button"></button><button id="pr-activate" class="pbtn" type="button"></button></div>
<p id="pr-status" role="status" aria-live="polite"></p><pre id="pr-detail"></pre>
</section></div>`;
const TEXT = { title:'title', note:'note', 'library-label':'library', new:'new', fork:'fork', discard:'discard', 'yaml-label':'yaml', save:'save', 'target-label':'target', inspect:'inspect', preview:'preview', deliver:'deliver', 'panel-label':'panelProfiles', capture:'capture', activate:'activate' };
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
const freshYaml = 'schema: 2\nid: my-panel\nversion: 1.0.0\ndisplay_name: My panel\n# Paste or adapt a complete hardware profile here.\n';

export class ProfilesLibrary {
  #root; #host; #shown=false; #loaded=false; #profiles=[]; #panels=[]; #generation=0; #key=''; #target=''; #catalog=null;
  #dirty=false; #busy=false; #loadingKey=null; #edits=0; #status=''; #error=false; #detail=''; #request=0;
  #$ = id => this.#root.querySelector(`#pr-${id}`);
  get #m() { return frontendMessages('profiles',this.#host.hass()?.language); }
  constructor(root,host) {
    this.#root=root; this.#host=host;
    this.#$('yaml').addEventListener('input',()=>{this.#dirty=true;this.#edits++;this.#status=this.#m.unsaved;this.render();});
    this.#$('library').addEventListener('change',()=>{
      const key=this.#$('library').value;
      if(this.#dirty) { this.#status=this.#m.keepDraft;this.render();return; }
      this.#get(key);
    });
    this.#$('target').addEventListener('change',()=>{this.#target=this.#$('target').value;this.#catalog=null;this.#detail='';this.render();});
    this.#$('new').addEventListener('click',()=>{if(this.#dirty||this.#busy||this.#loadingKey!==null)return;this.#request++;this.#key='';this.#$('yaml').value=freshYaml;this.#dirty=true;this.#edits++;this.render();});
    this.#$('fork').addEventListener('click',()=>{if(this.#busy||this.#loadingKey!==null)return;this.#dirty=true;this.#edits++;this.#status=this.#m.forkHelp;this.render();});
    this.#$('discard').addEventListener('click',()=>{this.#dirty=false;this.#edits++;if(this.#key)this.#get(this.#key);else{this.#$('yaml').value='';this.render();}});
    for(const action of ['save','inspect','preview','deliver','capture','activate'])this.#$(action).addEventListener('click',()=>this.#run(action));
  }
  show() { if(!this.#shown){this.#shown=true;this.load();}this.render(); }
  hide() { this.#shown=false;this.render(); }
  async #ws(action,fields={}) { return this.#host.hass().callWS({type:'panel_assistant/profiles',action,...fields}); }
  async load() {
    if(!this.#shown)return;
    try {
      const view=await this.#ws('list');
      this.#profiles=view.profiles??[];this.#panels=view.panels??[];this.#generation=view.generation;this.#loaded=true;
      if(!this.#panels.some(p=>p.entry_id===this.#target)){this.#target=this.#panels[0]?.entry_id??'';this.#catalog=null;}
      if(!this.#dirty&&!this.#busy&&!this.#key&&this.#profiles.length)await this.#get(this.#profiles[0].key);
    }catch(e){this.#status=e.message||this.#m.failed;this.#error=true;}
    this.render();
  }
  async #get(key) {
    if(!key){this.render();return;}
    const request=++this.#request, edits=this.#edits;
    this.#loadingKey=key;this.render();
    try {const view=await this.#ws('get',{key});if(request!==this.#request||edits!==this.#edits)return;
      this.#key=key;this.#$('yaml').value=view.profile.yaml;this.#dirty=false;this.#generation=view.generation;this.#status='';this.#error=false;
    }catch(e){if(request===this.#request){this.#status=e.message||this.#m.failed;this.#error=true;}}
    finally{if(request===this.#request)this.#loadingKey=null;this.render();}
  }
  async #inspect(target) {
    const view=await this.#ws('panel',{entry_id:target});
    if(target!==this.#target)return;
    this.#catalog=view.catalog;
    const c=this.#catalog;
    this.#detail=`${this.#m.activationState}: ${c.activation?.state??'—'}\n${c.activation?.state==='active'?this.#m.active:this.#m.reportedProfile}: ${c.active?.display_name??'—'}${c.active?.ref ? ` (${c.active.ref.id} @ ${c.active.ref.revision})` : ''}`;
    if(c.activation?.message)this.#detail+=`\n${c.activation.message}`;
  }
  async #run(action) {
    if(this.#busy||this.#loadingKey!==null)return;
    const key=this.#key,target=this.#target,edits=this.#edits;
    const selected=this.#profiles.find(p=>p.key===key);
    if(['preview','deliver','activate'].includes(action)&&(!selected||this.#dirty))return;
    if(action==='activate'&&!this.#canActivate())return;
    if(action==='save'&&!this.#dirty)return;
    this.#busy=true;this.#status=this.#m.working;this.#error=false;this.render();
    try {
      let view;
      if(action==='inspect') {await this.#inspect(target);this.#status=this.#m.refreshed;}
      else if(action==='save'||action==='capture') {
        const fields=action==='save'?{yaml:this.#$('yaml').value}:{entry_id:target,ref:JSON.parse(this.#$('panel-profile').value)};
        view=await this.#ws(action,{...fields,expected_generation:this.#generation});
        this.#request++;this.#loadingKey=null;this.#generation=view.generation;
        if(edits===this.#edits) {this.#key=view.profile.key;this.#$('yaml').value=view.profile.yaml;this.#dirty=false;}
        this.#status=edits===this.#edits?this.#m.saved:this.#m.unsaved;
        await this.load();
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
    }catch(e){this.#status=e.message||this.#m.failed;this.#error=true;}
    finally{this.#busy=false;this.render();}
  }
  #canActivate() {
    const selected=this.#profiles.find(p=>p.key===this.#key);
    const installed=this.#catalog?.profiles?.find(p=>sameRef(p.ref,selected?.ref));
    return !this.#dirty&&!!installed?.compatible&&installed.matches_this_device===true&&Number.isInteger(this.#catalog?.catalog_revision);
  }
  #options(id,rows,value) {
    const el=this.#$(id);el.replaceChildren();
    for(const [key,label] of rows){const o=document.createElement('option');o.value=key;o.textContent=label;el.append(o);}el.value=value;
  }
  render() {
    const m=this.#m;this.#root.querySelector('#all-profiles').hidden=!this.#shown;
    for(const [id,key] of Object.entries(TEXT))this.#$(id).textContent=m[key];
    this.#options('library',[['',m.chooseProfile],...this.#profiles.map(p=>[p.key,`${p.source==='stock'?m.stock:m.custom} · ${p.display_name} · ${p.content_version} · ${p.ref.revision.slice(0,8)}`])],this.#loadingKey??this.#key);
    this.#options('target',[['',m.choosePanel],...this.#panels.map(p=>[p.entry_id,`${p.title}${p.online?'':` (${m.offline})`}`])],this.#target);
    const panelValue=this.#$('panel-profile').value;
    const profiles=this.#catalog?.profiles??[];
    this.#options('panel-profile',profiles.map(p=>[refKey(p.ref),`${p.display_name} · ${p.origin} · ${p.ref.revision.slice(0,8)}`]),profiles.some(p=>refKey(p.ref)===panelValue)?panelValue:profiles[0]?refKey(profiles[0].ref):'');
    this.#$('source').textContent=this.#dirty?m.unsaved:this.#profiles.find(p=>p.key===this.#key)?.source==='stock'?m.stockHelp:m.customHelp;
    const blocked=this.#busy||this.#loadingKey!==null;
    const online=this.#panels.find(p=>p.entry_id===this.#target)?.online===true;
    for(const id of ['library','target','discard','fork','new'])this.#$(id).disabled=blocked;
    this.#$('new').disabled=blocked||this.#dirty;
    this.#$('fork').disabled=blocked||!this.#key;
    this.#$('discard').disabled=blocked||!this.#dirty;
    this.#$('save').disabled=blocked||!this.#dirty||!this.#loaded;
    this.#$('inspect').disabled=blocked||!online;
    this.#$('capture').disabled=blocked||!online||!profiles.length||this.#dirty;
    for(const id of ['preview','deliver'])this.#$(id).disabled=blocked||!online||!this.#key||this.#dirty;
    this.#$('activate').disabled=blocked||!online||!this.#canActivate();
    this.#$('status').textContent=this.#status;this.#$('status').setAttribute('data-kind',this.#error?'error':'info');this.#$('detail').textContent=this.#detail;
  }
}
