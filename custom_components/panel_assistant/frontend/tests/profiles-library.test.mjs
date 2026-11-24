import test from 'node:test';
import assert from 'node:assert/strict';
import { mount, fakeHass, tick, markup } from './fixtures/sidebar-harness.mjs';

const ref={id:'panel',revision:'a'.repeat(64)};
const profile={key:'stock:panel:a',ref,display_name:'<b>Panel</b>',content_version:'1.0',source:'stock',yaml:'schema: 2\nid: panel\n'};
const panelProfile={ref,display_name:'Panel',origin:'bundled',compatible:true,matches_this_device:true};
function fixture() {
  const hass=fakeHass();
  let catalog={catalog_revision:7,profiles:[panelProfile],active:panelProfile,activation:{state:'active'}};
  let generation=1;
  const saved={...profile,key:'custom:panel:b',source:'custom',ref:{...ref,revision:'b'.repeat(64)}};
  hass.handlers['panel_assistant/profiles']=async m=>{
    if(m.action==='list')return {profiles:[profile,...(generation>1?[saved]:[])],panels:[{entry_id:'one',title:'Kitchen',online:true}],generation};
    if(m.action==='get')return {profile:m.key===profile.key?profile:saved,generation};
    if(m.action==='panel')return {catalog};
    if(m.action==='save'||m.action==='capture'){generation++;return {profile:{...saved,yaml:m.yaml??'captured YAML'},generation};}
    if(m.action==='activate')return {outcome:'applied',result:{ok:true,restart_required:true}};
    return {outcome:'applied',result:m.action==='preview'?{compatible:true,summary:panelProfile}:{ok:true}};
  };
  return {hass,setCatalog:value=>{catalog=value;}};
}
const click=($,id)=>$(`#pr-${id}`).fire('click');
const calls=hass=>hass.ws.filter(m=>m.type==='panel_assistant/profiles');

test('Profiles displays stored size and deletes only the confirmed library selection',async()=>{
  const {hass}=fixture();
  const custom={...profile,key:'custom:panel:b',source:'custom',can_delete:true,ref:{...ref,revision:'b'.repeat(64)}};
  const original=hass.handlers['panel_assistant/profiles'];
  let retained=true;
  const view=()=>({profiles:retained?[profile,custom]:[profile],generation:retained?7:8,stored_yaml_bytes:retained?1250:0});
  hass.handlers['panel_assistant/profiles']=m=>{
    if(m.action==='list')return view();
    if(m.action==='get'&&m.key===custom.key)return {profile:custom,generation:7};
    if(m.action==='delete'){retained=false;return view();}
    return original(m);
  };
  const {$}=await mount(hass,false,'/all/profiles');await tick();await tick();
  $('#pr-view').checked=false;$('#pr-view').fire('change');await tick();
  assert.equal($('#pr-library-size').hidden,false);
  assert.match($('#pr-library-size').textContent,/1\.3 kB/);
  assert.equal($('#pr-delete').disabled,true);
  $('#pr-library').value=custom.key;$('#pr-library').fire('change');await tick();
  assert.equal($('#pr-delete').disabled,false);
  const confirm=window.confirm;
  try {
    window.confirm=message=>{
      assert.match(message,/Permanently delete .* from Home Assistant’s library/);
      assert.match(message,/Copies on panels stay in place/);
      assert.match(message,/may still need the library copy for recovery/);
      return false;
    };
    const before=calls(hass).length;
    click($,'delete');await tick();
    assert.equal(calls(hass).length,before);
    assert.equal($('#pr-yaml').value,custom.yaml);
    window.confirm=()=>true;
    click($,'delete');await tick();await tick();
    assert.deepEqual(calls(hass).slice(before),[
      {type:'panel_assistant/profiles',action:'delete',key:custom.key,expected_generation:7},
    ]);
    assert.match($('#pr-library-size').textContent,/Stored YAML: 0\b/);
    assert.equal($('#pr-yaml').value,'');
    assert.equal($('#pr-delete').disabled,true);
  } finally {window.confirm=confirm;}
});

test('Profiles is a native All panels route; delivery and activation are separate with exact catalog CAS',async()=>{
  markup.length=0;
  const {hass}=fixture();const {$,subs}=await mount(hass,false,'/all/profiles');await tick();await tick();
  assert.equal($('#all-profiles').hidden,false);
  assert.equal($('#all-settings').hidden,true);
  assert.equal($('#tab-profiles').getAttribute('aria-current'),'page');
  assert.equal($('#pr-library-size').hidden,true);
  assert.equal($('#pr-delete').disabled,true);
  assert.equal($('#pr-yaml').value,profile.yaml);
  assert.ok(!subs.some(s=>s.message.type==='panel_assistant/embed_session'));
  click($,'inspect');await tick();
  assert.equal($('#pr-activate').disabled,false);
  click($,'deliver');await tick();
  assert.deepEqual(calls(hass).find(m=>m.action==='deliver'),{type:'panel_assistant/profiles',action:'deliver',entry_id:'one',key:profile.key});
  assert.equal(calls(hass).filter(m=>m.action==='activate').length,0);
  click($,'activate');await tick();
  assert.deepEqual(calls(hass).find(m=>m.action==='activate'),{type:'panel_assistant/profiles',action:'activate',entry_id:'one',key:profile.key,expected_catalog_revision:7,confirm:true});
  assert.match($('#pr-status').textContent,/requested/);
  assert.ok(!markup.some(html=>html.includes(profile.display_name)),'catalogue names are text, never markup');
});

test('dirty YAML survives list refresh, inspect, reconnect and edits during save',async()=>{
  const {hass}=fixture();const {$}=await mount(hass,false,'/all/profiles');await tick();await tick();
  $('#pr-yaml').value='first edit';$('#pr-yaml').fire('input');
  click($,'inspect');await tick();assert.equal($('#pr-yaml').value,'first edit');
  hass.connection.listeners.get('ready')?.();await tick();assert.equal($('#pr-yaml').value,'first edit');
  const original=hass.handlers['panel_assistant/profiles'];let release;
  hass.handlers['panel_assistant/profiles']=m=>m.action==='save'?new Promise(resolve=>{release=resolve;}):original(m);
  click($,'save');await tick();
  $('#pr-yaml').value='newer edit';$('#pr-yaml').fire('input');
  release({profile:{...profile,key:'custom',yaml:'first edit'},generation:2});await tick();await tick();
  assert.equal($('#pr-yaml').value,'newer edit');assert.equal($('#pr-save').disabled,false);assert.equal($('#pr-deliver').disabled,true);
  assert.equal(calls(hass).find(m=>m.action==='save').yaml,'first edit');
});

test('capture copies exact panel ref; mismatched/incompatible panel revisions cannot activate',async()=>{
  const f=fixture();const {$}=await mount(f.hass,false,'/all/profiles');await tick();await tick();
  f.setCatalog({catalog_revision:8,profiles:[{...panelProfile,matches_this_device:false}],active:null,activation:{state:'pending'}});
  click($,'inspect');await tick();assert.equal($('#pr-activate').disabled,true);
  click($,'capture');await tick();await tick();
  assert.deepEqual(calls(f.hass).find(m=>m.action==='capture'),{type:'panel_assistant/profiles',action:'capture',entry_id:'one',ref,expected_generation:1});
  assert.equal($('#pr-yaml').value,'captured YAML');
  assert.equal(calls(f.hass).some(m=>m.action==='activate'||m.action==='deliver'),false);
});

test('applied transport with rejected app result is reported as refusal, preserving details',async()=>{
  const {hass}=fixture();const original=hass.handlers['panel_assistant/profiles'];
  hass.handlers['panel_assistant/profiles']=m=>m.action==='deliver'?{outcome:'applied',result:{ok:false,message:'catalog changed'}}:original(m);
  const {$}=await mount(hass,false,'/all/profiles');await tick();await tick();
  click($,'deliver');await tick();assert.equal($('#pr-status').getAttribute('data-kind'),'error');
  assert.match($('#pr-detail').textContent,/catalog changed/);
  assert.equal(calls(hass).some(m=>m.action==='activate'),false);
});

test('an incompatible preview without ok stays a refusal and does not import or activate',async()=>{
  const {hass}=fixture();const original=hass.handlers['panel_assistant/profiles'];
  hass.handlers['panel_assistant/profiles']=m=>m.action==='preview'?{outcome:'applied',result:{compatible:false,summary:{...panelProfile,matches_this_device:false},issues:[{severity:'error',path:'drivers',message:'Required driver missing'}]}}:original(m);
  const {$}=await mount(hass,false,'/all/profiles');await tick();await tick();
  click($,'preview');await tick();assert.equal($('#pr-status').getAttribute('data-kind'),'error');
  assert.match($('#pr-detail').textContent,/Required driver missing/);
  assert.equal(calls(hass).some(m=>m.action==='deliver'||m.action==='activate'),false);
});

test('a successful select acknowledgement still shows requested until active status is verified',async()=>{
  const f=fixture();const {$}=await mount(f.hass,false,'/all/profiles');await tick();await tick();
  click($,'inspect');await tick();
  f.setCatalog({catalog_revision:8,profiles:[panelProfile],active:panelProfile,activation:{state:'pending'}});
  click($,'activate');await tick();
  assert.match($('#pr-status').textContent,/requested/);
  assert.match($('#pr-detail').textContent,/pending/);
  assert.match($('#pr-detail').textContent,/Reported profile/);
});

test('choosing another library revision blocks delivery, activation and capture until its YAML arrives',async()=>{
  const {hass}=fixture();
  const handler=hass.handlers['panel_assistant/profiles'];
  hass.handlers['panel_assistant/profiles']=async m=>{
    const result=await handler(m);
    if(m.action==='list')result.profiles.push({...profile,key:'custom:next',source:'custom'});
    return result;
  };
  const {$}=await mount(hass,false,'/all/profiles');await tick();await tick();
  click($,'inspect');await tick();
  const original=hass.handlers['panel_assistant/profiles'];let resolveGet;
  hass.handlers['panel_assistant/profiles']=m=>m.action==='get'?new Promise(resolve=>{resolveGet=resolve;}):original(m);
  $('#pr-library').value='custom:next';$('#pr-library').fire('change');
  for(const id of ['deliver','activate','capture','save','fork','new'])assert.equal($(`#pr-${id}`).disabled,true,id);
  click($,'deliver');click($,'activate');click($,'capture');
  assert.equal(calls(hass).some(m=>['deliver','activate','capture'].includes(m.action)),false);
  resolveGet({profile:{...profile,key:'custom:next',yaml:'next YAML'},generation:1});await tick();
  assert.equal($('#pr-yaml').value,'next YAML');
  click($,'deliver');await tick();assert.equal(calls(hass).find(m=>m.action==='deliver').key,'custom:next');
});

test('typing while a library read is pending keeps the draft instead of replacing it with fetched YAML',async()=>{
  const {hass}=fixture();const {$}=await mount(hass,false,'/all/profiles');await tick();await tick();
  const original=hass.handlers['panel_assistant/profiles'];let resolveGet;
  hass.handlers['panel_assistant/profiles']=m=>m.action==='get'?new Promise(resolve=>{resolveGet=resolve;}):original(m);
  $('#pr-library').value='custom:next';$('#pr-library').fire('change');
  $('#pr-yaml').value='local draft';$('#pr-yaml').fire('input');
  resolveGet({profile:{...profile,yaml:'late YAML'},generation:1});await tick();
  assert.equal($('#pr-yaml').value,'local draft');assert.equal($('#pr-save').disabled,false);assert.equal($('#pr-deliver').disabled,true);
});

test('New starts a draft that Save sends, and Discard brings back the library YAML',async()=>{
  const {hass}=fixture();const {$}=await mount(hass,false,'/all/profiles');await tick();await tick();
  click($,'new');
  assert.match($('#pr-yaml').value,/^schema: 2\nid: my-panel\n/);
  click($,'save');await tick();await tick();
  assert.equal(calls(hass).find(m=>m.action==='save').yaml,$('#pr-yaml').value);
  const fresh=fixture();const second=await mount(fresh.hass,false,'/all/profiles');await tick();await tick();
  second.$('#pr-yaml').value='scratch';second.$('#pr-yaml').fire('input');
  second.$('#pr-discard').fire('click');await tick();await tick();
  assert.equal(second.$('#pr-yaml').value,profile.yaml);
});

test('Edit a copy lets the library YAML be saved as a new revision',async()=>{
  const {hass}=fixture();const {$}=await mount(hass,false,'/all/profiles');await tick();await tick();
  assert.equal($('#pr-save').disabled,true);
  click($,'fork');
  click($,'save');await tick();await tick();
  assert.equal(calls(hass).find(m=>m.action==='save').yaml,profile.yaml);
});

test('opening another library profile is refused while a draft is unsaved',async()=>{
  const {hass}=fixture();const {$}=await mount(hass,false,'/all/profiles');await tick();await tick();
  $('#pr-yaml').value='my draft';$('#pr-yaml').fire('input');
  const gets=calls(hass).filter(m=>m.action==='get').length;
  $('#pr-library').value='custom:panel:b';$('#pr-library').fire('change',{target:$('#pr-library')});await tick();
  assert.equal(calls(hass).filter(m=>m.action==='get').length,gets);
  assert.equal($('#pr-yaml').value,'my draft');
});

const issueRows=$=>$('#pr-issues').children.filter(row=>row.className.startsWith('profile-issue '));

test('Validate checks the unsaved editor text on the target panel and lists issues by severity until the next edit',async()=>{
  const {hass}=fixture();const original=hass.handlers['panel_assistant/profiles'];
  hass.handlers['panel_assistant/profiles']=m=>m.action==='validate'
    ?{outcome:'applied',result:{compatible:false,issues:[{severity:'error',path:'display.width_px',message:'expected an integer'},{severity:'notice',message:'odd severity'}]}}
    :original(m);
  const {$}=await mount(hass,false,'/all/profiles');await tick();await tick();
  assert.equal(issueRows($).length,0);
  click($,'fork');
  $('#pr-yaml').value='schema: 2\ndisplay:\n  width_px: wide\n';$('#pr-yaml').fire('input');
  click($,'validate');await tick();await tick();
  assert.deepEqual(calls(hass).find(m=>m.action==='validate'),{type:'panel_assistant/profiles',action:'validate',entry_id:'one',yaml:'schema: 2\ndisplay:\n  width_px: wide\n'});
  assert.deepEqual(issueRows($).map(row=>[row.className,row.children[0].textContent,row.children[1].textContent]),[
    ['profile-issue error','display.width_px','expected an integer'],
    ['profile-issue error','error','odd severity'],
  ]);
  assert.equal($('#pr-status').getAttribute('data-kind'),'error');
  assert.equal(calls(hass).some(m=>m.action==='save'),false,'validation stores nothing');
  $('#pr-yaml').value='schema: 2\n';$('#pr-yaml').fire('input');
  assert.deepEqual(issueRows($).map(row=>[row.className,row.children[1].textContent]),[['profile-issue info','YAML changed; validate it to refresh issues.']]);
  assert.match($('#pr-status').textContent,/YAML changed/);
});

test('validation needs a connected target panel and says so instead of sending',async()=>{
  const {hass}=fixture();const original=hass.handlers['panel_assistant/profiles'];
  hass.handlers['panel_assistant/profiles']=async m=>{const view=await original(m);if(m.action==='list')view.panels=[{entry_id:'one',title:'Kitchen',online:false}];return view;};
  const {$}=await mount(hass,false,'/all/profiles');await tick();await tick();
  assert.equal($('#pr-validate').disabled,true);
  assert.match($('#pr-validate-note').textContent,/needs a connected panel/);
  click($,'validate');await tick();
  assert.equal(calls(hass).some(m=>m.action==='validate'||m.action==='schema'),false);
});

test('the coloured editor replaces the textarea, takes the panel schema, marks issues inline and keeps supplied profiles read-only',async()=>{
  const {hass}=fixture();const original=hass.handlers['panel_assistant/profiles'];
  const fields=[{path:'display_name',type:'string',required:true,enum_values:[],description:'Name shown to people.'}];
  hass.handlers['panel_assistant/profiles']=m=>m.action==='schema'?{schema:2,max_bytes:131072,fields}
    :m.action==='validate'?{outcome:'applied',result:{compatible:false,issues:[{severity:'warning',path:'id',message:'Unknown id'}]}}
    :original(m);
  const made=[];
  globalThis.ProfileCodeEditor={create(host,options){
    const editor={host,options,value:options.value,readOnly:options.readOnly,schema:null,diagnostics:[],
      getValue:()=>editor.value,setValue:v=>{editor.value=v;options.onChange(v);},setReadOnly:v=>{editor.readOnly=v;},
      setSchema:v=>{editor.schema=v;},setDiagnostics:v=>{editor.diagnostics=v;},focus(){}};
    made.push(editor);return editor;
  }};
  try {
    const {$}=await mount(hass,false,'/all/profiles');await tick();await tick();await tick();
    assert.equal(made.length,1);const editor=made[0];
    assert.equal(editor.host,$('#pr-editor'));assert.equal($('#pr-editor').hidden,false);assert.equal($('#pr-yaml').hidden,true);
    assert.equal(editor.value,profile.yaml);
    assert.equal(editor.readOnly,true,'a supplied profile is read-only');
    assert.deepEqual(editor.schema,fields);
    assert.deepEqual(calls(hass).find(m=>m.action==='schema'),{type:'panel_assistant/profiles',action:'schema',entry_id:'one'});
    assert.equal($('#pr-save').disabled,true,'loading text is not an edit');
    click($,'fork');assert.equal(editor.readOnly,false);
    click($,'validate');await tick();await tick();
    assert.equal(calls(hass).find(m=>m.action==='validate').yaml,profile.yaml);
    const at=profile.yaml.indexOf('id: panel');
    assert.deepEqual(editor.diagnostics,[{from:at,to:at+'id: panel'.length,severity:'warning',message:'Unknown id'}]);
    editor.value='schema: 2\nid: other\n';editor.options.onChange(editor.value);
    assert.deepEqual(editor.diagnostics,[]);
    click($,'save');await tick();
    assert.equal(calls(hass).find(m=>m.action==='save').yaml,'schema: 2\nid: other\n');
  } finally { delete globalThis.ProfileCodeEditor; }
});

test('the coloured editor takes Home Assistant\'s light or dark choice at creation and follows it when it changes',async()=>{
  const {hass}=fixture();
  const made=[];
  globalThis.ProfileCodeEditor={create(host,options){
    const editor={options,value:options.value,themes:[],getValue:()=>editor.value,setValue:v=>{editor.value=v;},setReadOnly(){},
      setSchema(){},setDiagnostics(){},setTheme:v=>{editor.themes.push(v);},focus(){}};
    made.push(editor);return editor;
  }};
  try {
    hass.themes={darkMode:true};
    const {panel}=await mount(hass,false,'/all/profiles');await tick();await tick();await tick();
    assert.equal(made.length,1);const editor=made[0];
    assert.equal(editor.options.theme,'dark','created in Home Assistant\'s dark mode, whatever the browser prefers');
    panel.hass={...hass,themes:{darkMode:false}};await tick();await tick();
    assert.deepEqual(editor.themes,['light']);
    panel.hass={...hass,themes:{darkMode:true}};await tick();await tick();
    assert.deepEqual(editor.themes,['light','dark']);
  } finally { delete globalThis.ProfileCodeEditor; }
});

// Shaped as a real panel's profiles.preview reply: issues carry a presentation code and no line or column,
// the summary repeats them, and diff_from_active lists before and after per changed path (null when unset).
const realIssue={severity:'error',path:'match.fallback',message:'Only the bundled generic profile may be a fallback.',presentation_code:'generic-fallback-only',presentation_params:{}};
const realReply=diff=>({outcome:'applied',result:{preview_token:null,content_sha256:'1'.repeat(64),expires_at_epoch_ms:null,
  summary:{ref:{id:'generic',revision:'1'.repeat(64)},display_name:'Unknown panel',matches_this_device:false,compatible:false,issues:[realIssue],risks:[]},
  issues:[realIssue],diff_from_active:diff,compatible:false}});
const diffRows=$=>$('#pr-diff').children.filter(row=>row.className==='profile-diff-row').map(row=>[row.children[0].textContent,row.children[1].textContent]);
const diffEmpty=$=>$('#pr-diff').children.find(row=>row.className==='profile-empty')?.textContent;
async function validateWith(reply) {
  const {hass}=fixture();const original=hass.handlers['panel_assistant/profiles'];
  hass.handlers['panel_assistant/profiles']=m=>m.action==='validate'?reply:original(m);
  const {$}=await mount(hass,false,'/all/profiles');await tick();await tick();
  click($,'fork');
  $('#pr-yaml').value='schema: 2\nid: generic\nmatch:\n  fallback: true\n';$('#pr-yaml').fire('input');
  click($,'validate');await tick();await tick();
  return $;
}

test('after validation the changes against the active profile list each path with before and after, and one row per repeated issue',async()=>{
  const $=await validateWith(realReply([{path:'display_name',before:'Electron WF1589T',after:'Unknown panel'},{path:'hardware.camera',before:'true',after:null},{path:'<b>x</b>',before:null,after:'0'}]));
  assert.deepEqual(diffRows($),[['display_name','Electron WF1589T → Unknown panel'],['hardware.camera','true → (unset)'],['<b>x</b>','(unset) → 0']]);
  assert.deepEqual(issueRows($).map(row=>row.children[0].textContent),['match.fallback']);
  assert.ok(!markup.some(html=>html.includes('<b>x</b>')),'changed paths are text, never markup');
});

test('a validation with no differences says so, and before any validation the comparison asks for one',async()=>{
  const {hass}=fixture();const {$}=await mount(hass,false,'/all/profiles');await tick();await tick();
  assert.match(diffEmpty($),/Validate the current YAML/);
  const $2=await validateWith(realReply([]));
  assert.deepEqual(diffRows($2),[]);
  assert.match(diffEmpty($2),/No semantic changes/);
});

test('editing after a validation clears the comparison',async()=>{
  const $=await validateWith(realReply([{path:'id',before:'wf1589t',after:'generic'}]));
  assert.equal(diffRows($).length,1);
  $('#pr-yaml').value='schema: 2\nid: other\n';$('#pr-yaml').fire('input');
  assert.deepEqual(diffRows($),[]);
  assert.match(diffEmpty($),/Validate the current YAML/);
});

test('a refresh with unchanged data keeps the profile and panel menu option nodes',async()=>{
  const {hass}=fixture();const {$}=await mount(hass,false,'/all/profiles');for(let n=0;n<4;n++)await tick();
  const menus=['#pr-library','#pr-target','#pr-type'].map(id=>[id,[...$(id).children]]);
  assert.ok(menus.every(([,options])=>options.length>0));
  const lists=calls(hass).filter(m=>m.action==='list').length;
  await hass.notice('profiles');for(let n=0;n<4;n++)await tick();
  assert.ok(calls(hass).filter(m=>m.action==='list').length>lists,'the library change notice read the library again');
  for(const [id,options] of menus)options.forEach((option,index)=>assert.equal($(id).children[index],option,`${id} option ${index}`));
});

test('Profile recovery confirms the exact current panel and refreshes its catalogue after the request',async()=>{
  const f=fixture();
  const original=f.hass.handlers['panel_assistant/profiles'];
  let catalog={catalog_revision:7,profiles:[panelProfile],selection:{mode:'pinned',ref:{...ref,revision:'b'.repeat(64)}}};
  let recovery={select_auto:true,rollback:true};
  f.hass.handlers['panel_assistant/profiles']=m=>{
    if(m.action==='desired')return {state:'unassigned',generation:1,catalog,recovery};
    if(m.action==='panel')return {catalog};
    if(m.action==='select_auto'){
      catalog={...catalog,catalog_revision:8,selection:{mode:'auto'}};
      recovery={select_auto:false,rollback:false};
      return {outcome:'applied',result:{ok:true,restart_required:true}};
    }
    return original(m);
  };
  const {$}=await mount(f.hass,false,'/all/profiles');await tick();await tick();
  assert.equal($('#pr-select_auto').disabled,false);
  assert.equal($('#pr-rollback').disabled,false);
  const confirm=window.confirm;
  try {
    window.confirm=message=>{assert.match(message,/Kitchen/);return false;};
    click($,'rollback');await tick();
    assert.equal(calls(f.hass).some(m=>m.action==='rollback'),false);
    window.confirm=()=>true;
    click($,'select_auto');await tick();await tick();
    assert.deepEqual(calls(f.hass).find(m=>m.action==='select_auto'),{
      type:'panel_assistant/profiles',action:'select_auto',entry_id:'one',
      expected_catalog_revision:7,expected_generation:1,confirm:true,
    });
    assert.equal($('#pr-select_auto').disabled,true);
    assert.equal($('#pr-rollback').disabled,true);
    assert.match($('#pr-status').textContent,/requested/);
  }finally{window.confirm=confirm;}
});

test('Profile recovery warns at confirmation only for uncertain automatic selections',async()=>{
  const confirm=window.confirm;
  try {
    for(const [automaticUncertain,rollbackAuto] of [[true,true],[true,false],[false,true]]) {
      const {hass}=fixture();
      const original=hass.handlers['panel_assistant/profiles'];
      const catalog={catalog_revision:7,profiles:[panelProfile],rollback_auto:rollbackAuto,
        selection:{mode:'pinned',ref:{...ref,revision:'b'.repeat(64)}}};
      const recovery={select_auto:true,rollback:true,automatic_uncertain:automaticUncertain};
      hass.handlers['panel_assistant/profiles']=m=>{
        if(m.action==='desired')return {state:'unassigned',generation:1,catalog,recovery};
        if(m.action==='panel')return {catalog};
        return original(m);
      };
      const {$,panel}=await mount(hass,false,'/all/profiles');await tick();await tick();
      try {
        const messages=[];
        window.confirm=message=>{messages.push(message);return false;};
        click($,'select_auto');await tick();
        click($,'rollback');await tick();
        assert.match(messages[0],/^Use automatic profile selection on Kitchen\?/);
        assert.match(messages[1],/^Roll back Kitchen to its last known good profile\?/);
        const warning=/Panel Assistant’s default profile may replace the profile chosen by the panel/;
        assert.equal(warning.test(messages[0]),automaticUncertain,'Auto selection');
        assert.equal(warning.test(messages[1]),automaticUncertain&&rollbackAuto,'rollback');
        assert.equal(calls(hass).some(m=>['select_auto','rollback'].includes(m.action)),false);
        window.confirm=()=>true;
        click($,'select_auto');await tick();await tick();
        click($,'rollback');await tick();await tick();
        const submitted=calls(hass).filter(m=>['select_auto','rollback'].includes(m.action));
        assert.deepEqual(submitted.map(m=>m.action),['select_auto','rollback']);
        assert.equal(submitted[0].acknowledge_automatic_uncertainty,automaticUncertain?true:undefined);
        assert.equal(submitted[1].acknowledge_automatic_uncertainty,automaticUncertain&&rollbackAuto?true:undefined);
      } finally {panel.isConnected=false;panel.disconnectedCallback();}
    }
  }finally{window.confirm=confirm;}
});

test('Profile recovery refreshes a stale confirmation and acknowledges uncertainty only on a confirmed retry',async()=>{
  const {hass}=fixture();
  const original=hass.handlers['panel_assistant/profiles'];
  let revision=7,generation=1;
  const catalog=()=>({catalog_revision:revision,profiles:[panelProfile],
    selection:{mode:'pinned',ref:{...ref,revision:'b'.repeat(64)}}});
  hass.handlers['panel_assistant/profiles']=async m=>{
    if(m.action==='list')return {...await original(m),generation};
    if(m.action==='desired')return {state:'unassigned',generation,catalog:catalog(),
      recovery:{select_auto:true,rollback:false,automatic_uncertain:revision===8}};
    if(m.action==='panel')return {catalog:catalog()};
    if(m.action==='select_auto'&&revision===7){
      revision=8;generation=2;
      throw Object.assign(new Error('Refresh before recovery.'),{code:'profile_conflict'});
    }
    if(m.action==='select_auto')return {outcome:'applied',result:{ok:true}};
    return original(m);
  };
  const {$,panel}=await mount(hass,false,'/all/profiles');await tick();await tick();
  const confirm=window.confirm;
  const messages=[];
  try {
    window.confirm=message=>{messages.push(message);return true;};
    click($,'select_auto');await tick();await tick();
    click($,'select_auto');await tick();await tick();
    const warning=/Panel Assistant’s default profile may replace the profile chosen by the panel/;
    assert.doesNotMatch(messages[0],warning);
    assert.match(messages[1],warning);
    assert.deepEqual(calls(hass).filter(m=>m.action==='select_auto'),[
      {type:'panel_assistant/profiles',action:'select_auto',entry_id:'one',
        expected_catalog_revision:7,expected_generation:1,confirm:true},
      {type:'panel_assistant/profiles',action:'select_auto',entry_id:'one',
        expected_catalog_revision:8,expected_generation:2,confirm:true,acknowledge_automatic_uncertainty:true},
    ]);
  } finally {window.confirm=confirm;panel.isConnected=false;panel.disconnectedCallback();}
});
