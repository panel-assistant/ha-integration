import test from 'node:test';
import assert from 'node:assert/strict';
import { mount, fakeHass, tick, markup } from './fixtures/sidebar-harness.mjs';
import { ENGLISH_MESSAGES } from '../src/frontend-localization.mjs';

const M=ENGLISH_MESSAGES.profiles;
const ref={id:'panel',revision:'a'.repeat(64)};
const profile={key:'stock:panel:a',ref,display_name:'<b>Panel</b>',content_version:'1.0',source:'stock',yaml:'schema: 2\nid: panel\n'};
const panelProfile={ref,display_name:'Panel',origin:'bundled',compatible:true,matches_this_device:true};
const recoveryRef={id:'legacy',revision:'f'.repeat(64)};
const recoveryYaml='# café\nschema: 2\nid: legacy\n';
const all=el=>[el,...(el.children??[]).filter(c=>typeof c==='object').flatMap(all)];
const text=el=>all(el).map(n=>n.textContent).filter(Boolean).join(' ');
const installedButton=$=>all($('#pr-installed')).find(n=>n.tagName==='button');
function fixture() {
  const hass=fakeHass();
  let catalog={catalog_revision:7,profiles:[panelProfile],active:panelProfile,activation:{state:'active'}};
  let generation=1;
  const saved={...profile,key:'custom:panel:b',source:'custom',ref:{...ref,revision:'b'.repeat(64)}};
  hass.handlers['panel_assistant/profiles']=async m=>{
    if(m.action==='list'||m.action==='assign'){if(m.action==='assign')generation++;return {profiles:[profile,...(generation>1?[saved]:[])],panels:[{entry_id:'one',title:'Kitchen',online:true}],recovery:[{ref:recoveryRef,display_name:'Older panel copy'}],generation};}
    if(m.action==='recovery')return {ref:m.ref,yaml:recoveryYaml,origin:'imported'};
    if(m.action==='report')return {facts:null};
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

test('Profiles is a native All panels route that opens the profile a panel runs, with catalogue names as text',async()=>{
  markup.length=0;
  const {hass}=fixture();const {$,subs}=await mount(hass,false,'/all/profiles');await tick();await tick();
  assert.equal($('#all-profiles').hidden,false);
  assert.equal($('#all-settings').hidden,true);
  assert.equal($('#tab-profiles').getAttribute('aria-current'),'page');
  assert.equal($('#pr-library-size').hidden,true);
  assert.equal($('#pr-delete').disabled,true);
  assert.equal($('#pr-yaml').value,profile.yaml);
  assert.ok(!subs.some(s=>s.message.type==='panel_assistant/embed_session'));
  click($,'inspect');await tick();await tick();
  assert.match($('#pr-status').textContent,/refreshed/);
  assert.match(text($('#pr-installed')),/Panel/);
  assert.equal(calls(hass).some(m=>!['list','get','panel','desired','schema','report'].includes(m.action)),false,'opening and refreshing write nothing');
  assert.ok(!markup.some(html=>html.includes(profile.display_name)),'catalogue names are text, never markup');
});

test('Panel tools shows the panel-reported rule only on its supplied profile row',async()=>{
  markup.length=0;
  const {hass,setCatalog}=fixture();
  const source={...panelProfile,display_name:'Supplied match',active:true,matched_rule:{priority:4,predicates:[
    {field:'product_version',op:'starts_with',value:'nspanel',actual:'nspanel_86p'},
    {field:'model',op:'equals',value:'<b>model</b>',actual:'<b>model</b>'},
  ]}};
  const other=(id,display_name,extra)=>({...panelProfile,ref:{...ref,id},display_name,...extra});
  const profiles=[source,
    other('older','Older supplied row',{}),
    other('malformed','Incomplete rule',{matched_rule:{predicates:[source.matched_rule.predicates[0],{field:'device',op:'contains'}]}}),
    other('custom','Custom match',{origin:'imported',matched_rule:source.matched_rule}),
  ];
  setCatalog({catalog_revision:7,profiles,active:source,activation:{state:'active'}});
  const original=hass.handlers['panel_assistant/profiles'];
  hass.handlers['panel_assistant/profiles']=async m=>{
    if(m.action==='list'){
      const view=await original(m);
      return {...view,panels:[...view.panels,{entry_id:'two',title:'Hall',online:true}]};
    }
    if(m.action==='desired'||m.action==='panel'&&!m.include_matched_rule){
      const {catalog}=await original({...m,action:'panel'});
      const lean=({matched_rule,...row})=>row;
      return {state:'unassigned',generation:1,catalog:{...catalog,profiles:catalog.profiles.map(lean),active:lean(catalog.active)}};
    }
    return original(m);
  };
  const {$}=await mount(hass,false,'/all/profiles');await tick();await tick();
  const row=name=>Array.from($('#pr-installed').children).find(el=>text(el).includes(name));
  const line='Matched on product name, nspanel_86p (rule: starts with “nspanel”) · model, <b>model</b> (rule: equals “<b>model</b>”)';
  assert.ok(Array.from(row('Supplied match').children).some(el=>el.textContent===line));
  const panelReads=()=>calls(hass).filter(m=>m.action==='panel');
  assert.deepEqual(panelReads(),[
    {type:'panel_assistant/profiles',action:'panel',entry_id:'one',include_matched_rule:true},
    {type:'panel_assistant/profiles',action:'panel',entry_id:'two'},
  ]);
  assert.ok(calls(hass).filter(m=>m.action==='desired').every(m=>!Object.hasOwn(m,'include_matched_rule')));
  $('#pr-tools-target').value='two';$('#pr-tools-target').fire('change');await tick();await tick();
  assert.equal(panelReads().at(-1).entry_id,'two');
  assert.equal(panelReads().at(-1).include_matched_rule,true);
  assert.ok(Array.from(row('Supplied match').children).some(el=>el.textContent===line));
  for(const name of ['Older supplied row','Incomplete rule','Custom match'])assert.doesNotMatch(text(row(name)),/Matched on/);
  assert.ok(!markup.some(html=>html.includes('<b>model</b>')),'the rule is text, never markup');
  const updated={...source,matched_rule:{priority:3,predicates:[{field:'device',op:'contains',value:'panel',actual:'wallpanel-2'}]}};
  setCatalog({catalog_revision:7,profiles:[updated,...profiles.slice(1)],active:updated,activation:{state:'active'}});
  click($,'inspect');await tick();await tick();
  assert.equal(panelReads().at(-1).include_matched_rule,true);
  assert.match(text(row('Supplied match')),/Matched on device, wallpanel-2 \(rule: contains “panel”\)/);
  assert.doesNotMatch(text(row('Supplied match')),/nspanel_86p/);
});

test('Panel tools discards a delayed rule from a replaced panel session',async()=>{
  const {hass}=fixture();
  const catalogue=actual=>{
    const row={...panelProfile,active:true,...(actual?{matched_rule:{predicates:[{field:'device',op:'contains',value:'wall',actual}]}}:{})};
    return {catalog_revision:7,profiles:[row],active:row,activation:{state:'active'}};
  };
  const original=hass.handlers['panel_assistant/profiles'];
  const pending=[];
  hass.handlers['panel_assistant/profiles']=m=>{
    if(m.action==='desired')return {state:'unassigned',generation:1,catalog:catalogue()};
    if(m.action==='panel'&&m.include_matched_rule)return new Promise(resolve=>pending.push(resolve));
    return original(m);
  };
  const {$}=await mount(hass,false,'/all/profiles');await tick();await tick();
  assert.equal(pending.length,1);
  assert.doesNotMatch(text($('#pr-installed')),/Matched on/,'lean catalogue can finish while the explanation is pending');
  await hass.push(hass.panels.map(panel=>({...panel,catalog:2})));await tick();await tick();
  assert.equal(pending.length,2);
  pending[0]({catalog:catalogue('former-wall')});await tick();
  assert.doesNotMatch(text($('#pr-installed')),/former-wall/);
  pending[1]({catalog:catalogue('current-wall')});await tick();await tick();
  assert.match(text($('#pr-installed')),/Matched on device, current-wall/);
  await hass.push(hass.panels.map(panel=>({...panel,catalog:3})));await tick();
  assert.doesNotMatch(text($('#pr-installed')),/current-wall/,'the next marker hides the old explanation before its read finishes');
  pending[2]({catalog:catalogue()});await tick();
  assert.doesNotMatch(text($('#pr-installed')),/Matched on/);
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
  assert.equal($('#pr-yaml').value,'newer edit');assert.equal($('#pr-save').disabled,false);assert.equal($('#pr-assign-panel').disabled,true,'Try on needs the edit saved');
  assert.equal(calls(hass).find(m=>m.action==='save').yaml,'first edit');
});

// Home Assistant drops the whole page element when its browser tab has been hidden for five minutes, or when
// another Home Assistant page opens, and builds a new one on return. The address is the same both times.
test('an unsaved profile is still there after Home Assistant removes the page and builds it again',async()=>{
  const {hass}=fixture();
  const first=await mount(hass,false,'/all/profiles');await tick();await tick();
  click(first.$,'new');
  const draft='schema: 2\nid: my-wall\ndisplay_name: My wall\n';
  first.$('#pr-yaml').value=draft;first.$('#pr-yaml').fire('input');
  // Control: while the page element stays, a library change and a reconnect both keep the draft.
  await hass.notice('profiles');hass.connection.listeners.get('ready')?.();for(let n=0;n<4;n++)await tick();
  assert.equal(first.$('#pr-yaml').value,draft,'the draft is kept while the page stays');
  assert.equal(calls(hass).some(m=>m.action==='save'),false,'the draft was never saved');

  first.panel.isConnected=false;first.panel.disconnectedCallback();await tick();
  const second=await mount(hass,false,'/all/profiles');for(let n=0;n<4;n++)await tick();
  assert.equal(second.$('#pr-yaml').value,draft,`the owner's unsaved YAML is back (status shown: "${second.$('#pr-status').textContent}")`);
});

test('a panel-only custom row copies that exact revision to the library, and a library row is used by assigning it',async()=>{
  const f=fixture();
  const localRef={id:'local',revision:'e'.repeat(64)};
  f.setCatalog({catalog_revision:8,profiles:[{ref:localRef,display_name:'Panel-only',origin:'imported',active:true},panelProfile],active:{ref:localRef},activation:{state:'active'}});
  const {$}=await mount(f.hass,false,'/all/profiles');await tick();await tick();await tick();
  const capture=installedButton($);
  assert.equal(capture.textContent,'Copy to library');
  $('#pr-installed').fire('click',{target:capture});await tick();await tick();
  assert.deepEqual(calls(f.hass).filter(m=>m.action==='capture'),[{type:'panel_assistant/profiles',action:'capture',entry_id:'one',ref:localRef,expected_generation:1}]);
  assert.equal($('#pr-yaml').value,'captured YAML');
  await tick();await tick();
  // The supplied row is in the library and not running: Use this one makes it this panel's choice.
  const use=all($('#pr-installed')).find(n=>n.tagName==='button'&&n.textContent==='Use this one');
  assert.deepEqual(JSON.parse(use.dataset.ref),ref);
  $('#pr-installed').fire('click',{target:use});await tick();await tick();
  assert.deepEqual(calls(f.hass).filter(m=>m.action==='assign'),[{type:'panel_assistant/profiles',action:'assign',scope:'panel',target:'one',key:profile.key,expected_generation:2}]);
  assert.equal(calls(f.hass).some(m=>['activate','deliver','preview','reconcile'].includes(m.action)),false);
});

test('a running revision the library keeps as history offers no copy, and a capture that returns one opens read-only',async()=>{
  const f=fixture();
  const oldRef={id:'panel',revision:'c'.repeat(64)};const newRef={id:'panel',revision:'d'.repeat(64)};
  const head={...profile,key:'custom:new',source:'custom',profile_id:'kitchen',is_head:true,ref:newRef,yaml:'new'};
  const kept={...head,key:'custom:old',is_head:false,ref:oldRef,yaml:'old'};
  const original=f.hass.handlers['panel_assistant/profiles'];let captured=false;
  f.hass.handlers['panel_assistant/profiles']=m=>{
    if(m.action==='list')return {profiles:[profile,head,...(captured?[kept]:[])],panels:[{entry_id:'one',title:'Kitchen',online:true}],generation:1};
    if(m.action==='capture')return {profile:kept,generation:1};
    return original(m);
  };
  f.setCatalog({catalog_revision:8,profiles:[{ref:oldRef,display_name:'Kitchen',origin:'imported',active:true}],active:{ref:oldRef},activation:{state:'active'}});
  const {$,sidebar}=await mount(f.hass,false,'/all/profiles');await tick();await tick();await tick();
  // A list that predates the kept revision still offers the copy; the reply is the retained revision.
  const capture=installedButton($);assert.equal(capture.textContent,'Copy to library');
  captured=true;$('#pr-installed').fire('click',{target:capture});await tick();await tick();await tick();
  assert.equal($('#pr-yaml').value,'old');
  assert.equal($('#pr-yaml').readOnly,true,'a retained revision is history, not an editable copy');
  assert.equal($('#pr-save').disabled,true);
  assert.match($('#pr-status').textContent,/Earlier revision \(read-only\)/);
  assert.equal(calls(f.hass).some(m=>m.action==='save'),false);
  // Once the library lists it, the running row has nothing to copy.
  assert.equal(installedButton($),undefined);
});

test('Profiles on this panel says Last seen running for a list kept from before the panel went offline',async()=>{
  const f=fixture();
  f.setCatalog({catalog_revision:7,profiles:[{...panelProfile,active:true}],active:panelProfile,activation:{state:'active'}});
  const original=f.hass.handlers['panel_assistant/profiles'];let online=true;
  f.hass.handlers['panel_assistant/profiles']=m=>m.action==='list'?{profiles:[profile],panels:[{entry_id:'one',title:'Kitchen',online}],generation:1}:original(m);
  const {$}=await mount(f.hass,false,'/all/profiles');await tick();await tick();await tick();
  assert.match(text($('#pr-installed')),/Panel Running/);
  online=false;await f.hass.notice('profiles');for(let n=0;n<4;n++)await tick();
  assert.match(text($('#pr-installed')),/Last seen running/);
  assert.doesNotMatch(text($('#pr-installed')),/Panel Running/);
});

test('a recovery acknowledgement the app refused is reported as refusal, preserving details',async()=>{
  const {hass}=fixture();const original=hass.handlers['panel_assistant/profiles'];
  const catalog={catalog_revision:7,profiles:[panelProfile],active:panelProfile,activation:{state:'active'}};
  hass.handlers['panel_assistant/profiles']=m=>m.action==='desired'?{state:'unassigned',generation:1,catalog,recovery:{select_auto:true,rollback:true}}
    :m.action==='select_auto'?{outcome:'applied',result:{ok:false,message:'catalog changed'}}:original(m);
  const {$}=await mount(hass,false,'/all/profiles');await tick();await tick();
  const confirm=window.confirm;
  try{window.confirm=()=>true;click($,'select_auto');await tick();await tick();}finally{window.confirm=confirm;}
  assert.equal($('#pr-status').getAttribute('data-kind'),'error');
  assert.match($('#pr-detail').textContent,/catalog changed/);
});

test('Open in editor loads a previous version as a new unsaved profile and sends nothing until Save',async()=>{
  const {hass}=fixture();const {$}=await mount(hass,false,'/all/profiles');await tick();await tick();
  // A saved custom profile is open, so a save that kept its identity would overwrite it.
  click($,'fork');click($,'save');await tick();await tick();await tick();
  assert.equal(calls(hass).filter(m=>m.action==='save').length,1);
  assert.equal($('#pr-save').disabled,true);
  assert.deepEqual(all($('#pr-recovery')).filter(n=>n.tagName==='option').map(o=>o.value),['',JSON.stringify(recoveryRef)]);
  $('#pr-recovery').value=JSON.stringify(recoveryRef);
  const before=calls(hass).length;
  click($,'open-copy');await tick();await tick();
  assert.deepEqual(calls(hass).slice(before).map(m=>[m.action,m.ref]),[['recovery',recoveryRef]],'only the version is read');
  assert.equal($('#pr-yaml').value,recoveryYaml);
  assert.equal($('#pr-yaml').readOnly,false,'the copy is editable');
  assert.equal($('#pr-save').disabled,false,'the copy is unsaved');
  assert.match($('#pr-status').textContent,/new, unsaved profile/);
  click($,'save');await tick();await tick();
  const save=calls(hass).filter(m=>m.action==='save')[1];
  assert.equal(save.yaml,recoveryYaml);
  assert.equal(Object.hasOwn(save,'edit_key'),false,'saved as a new profile, not over the one that was open');
});

test('Open in editor keeps an unsaved draft and reads nothing until it is saved or discarded',async()=>{
  const {hass}=fixture();const {$}=await mount(hass,false,'/all/profiles');await tick();await tick();
  click($,'fork');$('#pr-yaml').value='unsaved local draft';$('#pr-yaml').fire('input');
  $('#pr-recovery').value=JSON.stringify(recoveryRef);
  const before=calls(hass).length;
  click($,'open-copy');await tick();await tick();
  assert.equal(calls(hass).length,before,'no version is read over a draft');
  assert.equal($('#pr-yaml').value,'unsaved local draft');
  assert.match($('#pr-status').textContent,/Save or discard/);
});

test('choosing another library profile blocks Try on, Check and editing until its YAML arrives',async()=>{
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
  for(const id of ['assign-panel','assign-type','validate','save','fork','new'])assert.equal($(`#pr-${id}`).disabled,true,id);
  click($,'assign-panel');
  assert.equal(calls(hass).some(m=>['assign','validate'].includes(m.action)),false);
  resolveGet({profile:{...profile,key:'custom:next',yaml:'next YAML'},generation:1});await tick();
  assert.equal($('#pr-yaml').value,'next YAML');
  click($,'assign-panel');await tick();
  assert.deepEqual(calls(hass).find(m=>m.action==='assign'),{type:'panel_assistant/profiles',action:'assign',scope:'panel',target:'one',key:'custom:next',expected_generation:1});
});

test('typing while a library read is pending keeps the draft instead of replacing it with fetched YAML',async()=>{
  const {hass}=fixture();const {$}=await mount(hass,false,'/all/profiles');await tick();await tick();
  const original=hass.handlers['panel_assistant/profiles'];let resolveGet;
  hass.handlers['panel_assistant/profiles']=m=>m.action==='get'?new Promise(resolve=>{resolveGet=resolve;}):original(m);
  $('#pr-library').value='custom:next';$('#pr-library').fire('change');
  $('#pr-yaml').value='local draft';$('#pr-yaml').fire('input');
  resolveGet({profile:{...profile,yaml:'late YAML'},generation:1});await tick();
  assert.equal($('#pr-yaml').value,'local draft');assert.equal($('#pr-save').disabled,false);assert.equal($('#pr-assign-panel').disabled,true);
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
    ['profile-issue error','Error · display.width_px','expected an integer'],
    ['profile-issue error','Error','odd severity'],
  ]);
  assert.equal($('#pr-status').getAttribute('data-kind'),'error');
  assert.equal(calls(hass).some(m=>m.action==='save'),false,'validation stores nothing');
  $('#pr-yaml').value='schema: 2\n';$('#pr-yaml').fire('input');
  assert.deepEqual(issueRows($).map(row=>[row.className,row.children[1].textContent]),[['profile-issue info','YAML changed; check it to refresh issues.']]);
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
      setSchema:v=>{editor.schema=v;},setDiagnostics:v=>{editor.diagnostics=v;},focus(){},destroy(){}};
    made.push(editor);return editor;
  }};
  try {
    const {$}=await mount(hass,false,'/all/profiles');await tick();await tick();await tick();
    let editor=made.at(-1);
    assert.equal(editor.host,$('#pr-editor'));assert.equal($('#pr-editor').hidden,false);assert.equal($('#pr-yaml').hidden,true);
    assert.equal(editor.value,profile.yaml);
    assert.equal(editor.readOnly,true,'a supplied profile is read-only');
    assert.deepEqual(editor.schema,fields);
    assert.deepEqual(calls(hass).find(m=>m.action==='schema'),{type:'panel_assistant/profiles',action:'schema',entry_id:'one'});
    assert.equal($('#pr-save').disabled,true,'loading text is not an edit');
    click($,'fork');editor=made.at(-1);
    assert.deepEqual([editor.value,editor.readOnly,editor.schema],[profile.yaml,false,fields],'the copy has an editor of its own');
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
      setSchema(){},setDiagnostics(){},setTheme:v=>{editor.themes.push(v);},focus(){},destroy(){}};
    made.push(editor);return editor;
  }};
  try {
    hass.themes={darkMode:true};
    const {panel}=await mount(hass,false,'/all/profiles');await tick();await tick();await tick();
    const editor=made.at(-1);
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
  assert.deepEqual(issueRows($).map(row=>row.children[0].textContent),['Error · match.fallback']);
  assert.ok(!markup.some(html=>html.includes('<b>x</b>')),'changed paths are text, never markup');
});

test('a valid profile for different hardware says so instead of passing as valid',async()=>{
  const reply=matches=>({outcome:'applied',result:{summary:{matches_this_device:matches,compatible:true,issues:[]},issues:[],diff_from_active:[],compatible:true}});
  const status=async matches=>{const $=await validateWith(reply(matches));return [$('#pr-status').textContent,$('#pr-status').getAttribute('data-kind')];};
  assert.deepEqual(await status(true),[M.valid,'ok']);
  assert.deepEqual(await status(undefined),[M.valid,'ok'],'a panel that does not say is not accused');
  assert.deepEqual(await status(false),[M.validOtherHardware,'info']);
  assert.match(M.validOtherHardware,/do not fit the panel you checked it on/);
});

test('a validation with no differences says so, and before any validation the comparison shows nothing',async()=>{
  const {hass}=fixture();const {$}=await mount(hass,false,'/all/profiles');await tick();await tick();
  assert.deepEqual($('#pr-diff').children,[]);
  const $2=await validateWith(realReply([]));
  assert.deepEqual(diffRows($2),[]);
  assert.match(diffEmpty($2),/No semantic changes/);
});

test('editing after a validation clears the comparison',async()=>{
  const $=await validateWith(realReply([{path:'id',before:'wf1589t',after:'generic'}]));
  assert.equal(diffRows($).length,1);
  $('#pr-yaml').value='schema: 2\nid: other\n';$('#pr-yaml').fire('input');
  assert.deepEqual($('#pr-diff').children,[]);
});

test('a refresh with unchanged data keeps the profile and panel menu option nodes',async()=>{
  const {hass}=fixture();const {$}=await mount(hass,false,'/all/profiles');for(let n=0;n<4;n++)await tick();
  const menus=['#pr-library','#pr-target','#pr-tools-target','#pr-panels'].map(id=>[id,[...$(id).children]]);
  assert.ok(menus.every(([,options])=>options.length>0));
  const lists=calls(hass).filter(m=>m.action==='list').length;
  await hass.notice('profiles');for(let n=0;n<4;n++)await tick();
  assert.ok(calls(hass).filter(m=>m.action==='list').length>lists,'the library change notice read the library again');
  for(const [id,options] of menus)options.forEach((option,index)=>assert.equal($(id).children[index],option,`${id} option ${index}`));
  const rowMenu=all($('#pr-panels')).find(n=>n.tagName==='select');
  assert.ok(rowMenu.children.length>0);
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

test('YAML typed while a previous version is on its way survives the reply as the draft',async()=>{
  const {hass}=fixture();const original=hass.handlers['panel_assistant/profiles'];
  let release;const held=new Promise(resolve=>{release=resolve;});
  hass.handlers['panel_assistant/profiles']=async m=>{if(m.action==='recovery')await held;return original(m);};
  const {$}=await mount(hass,false,'/all/profiles');await tick();await tick();
  $('#pr-recovery').value=JSON.stringify(recoveryRef);$('#pr-recovery').fire('change');
  click($,'open-copy');await tick();
  $('#pr-yaml').value='typed while waiting';$('#pr-yaml').fire('input');
  release();await tick();await tick();await tick();
  assert.equal($('#pr-yaml').value,'typed while waiting','the reply does not replace the typing');
  assert.match($('#pr-status').textContent,/Save or discard/);
  assert.equal($('#pr-save').disabled,false,'the typing stays an unsaved draft');
});

test('choosing a previous version enables Open in editor at once',async()=>{
  const {hass}=fixture();const {$}=await mount(hass,false,'/all/profiles');await tick();await tick();
  assert.equal($('#pr-open-copy').disabled,true,'nothing chosen yet');
  $('#pr-recovery').value=JSON.stringify(recoveryRef);$('#pr-recovery').fire('change');
  assert.equal($('#pr-open-copy').disabled,false);
});

test('earlier versions follow the saved profile, not the YAML id two saved copies share',async()=>{
  const hass=fakeHass();
  // Two saved copies of the same supplied profile keep its YAML id; each has a head and one earlier revision.
  const copy=(n,rev,head,name)=>({key:`custom:${n}:${rev}`,ref:{id:'panel',revision:rev.repeat(64)},display_name:name,content_version:rev,source:'custom',profile_id:`custom:${n}`,is_head:head,yaml:`schema: 2\nid: panel\n# ${n} ${rev}\n`});
  const profiles=[copy('kitchen','b',true,'Kitchen screen'),copy('kitchen','c',false,'Kitchen screen'),copy('office','d',true,'Office screen'),copy('office','e',false,'Office screen')];
  hass.handlers['panel_assistant/profiles']=async m=>{
    if(m.action==='list')return {profiles,panels:[{entry_id:'one',title:'Kitchen',online:true}],generation:1,writable:true,assignments:[],recovery:[]};
    if(m.action==='get')return {profile:profiles.find(p=>p.key===m.key),generation:1};
    if(m.action==='panel'||m.action==='desired')return {catalog:{catalog_revision:7,profiles:[panelProfile],active:panelProfile,activation:{state:'active'}},generation:1,state:'unassigned'};
    if(m.action==='report')return {facts:null};
    throw Error(`Unexpected profile action: ${m.action}`);
  };
  const {$}=await mount(hass,false,'/all/profiles');await tick();await tick();
  const groups=()=>all($('#pr-library')).filter(n=>n.tagName==='optgroup').map(g=>[g.label,all(g).filter(n=>n.tagName==='option').map(o=>o.value)]);
  $('#pr-library').value='custom:office:d';$('#pr-library').fire('change');await tick();await tick();
  assert.deepEqual(groups().find(([label])=>label.startsWith('Earlier versions')),['Earlier versions of Office screen',['custom:office:e']]);
  $('#pr-library').value='custom:kitchen:c';$('#pr-library').fire('change');await tick();await tick();
  assert.deepEqual(groups().find(([label])=>label.startsWith('Earlier versions')),['Earlier versions of Kitchen screen',['custom:kitchen:c']],'an earlier version names its own copy');
});
