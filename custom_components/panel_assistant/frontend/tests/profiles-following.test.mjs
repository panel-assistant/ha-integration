import test from 'node:test';
import assert from 'node:assert/strict';
import { mount, fakeHass, tick } from './fixtures/sidebar-harness.mjs';
import { ENGLISH_MESSAGES } from '../src/frontend-localization.mjs';

const M=ENGLISH_MESSAGES.profiles;
const ref=revision=>({id:'panel',revision:revision.repeat(64)});
const custom={key:'custom:head',profile_id:'shared-profile',is_head:true,follower_count:2,ref:ref('b'),source:'custom',display_name:'Shared hardware',content_version:'1.0',yaml:'schema: 2\nid: panel\n'};
const previous={...custom,key:'custom:previous',is_head:false,follower_count:0,ref:ref('a'),display_name:'Original label'};
const settle=async()=>{for(let n=0;n<5;n++)await tick();};
const all=el=>[el,...(el.children??[]).filter(c=>typeof c==='object').flatMap(all)];
const text=el=>all(el).map(child=>child.textContent).filter(Boolean).join(' ');
const options=$=>all($('#pr-library')).filter(n=>n.tagName==='option').map(o=>o.value);
const rowOf=($,title)=>$('#pr-panels').children.find(r=>all(r)[1]?.textContent===title)??assert.fail(`no row for ${title}`);
const chipOf=($,title)=>all(rowOf($,title)).find(n=>String(n.className).startsWith('pr-chip'))?.textContent;
const click=($,id)=>$(`#pr-${id}`).fire('click');
// A full read again, as after a reconnect: the library, every online panel and the Check panel.
const reload=async f=>{f.hass.connection.listeners.get('ready')?.();await settle();};
function fixture() {
  const hass=fakeHass();
  const state={generation:4,writable:true,profiles:[custom,previous],panels:[{entry_id:'one',title:'Kitchen',online:true,convergence:{state:'applying',desired_ref:custom.ref,applied_ref:previous.ref}},{entry_id:'two',title:'Hall',online:false,convergence:{state:'offline',desired_ref:custom.ref,applied_ref:previous.ref}}],discovery:{state:'active',errors:[]}};
  state.report={catalog_revision:4,profiles:[],selection:{mode:'auto'},active:{ref:previous.ref,display_name:previous.display_name,origin:'imported'},activation:{state:'active'}};
  hass.handlers['panel_assistant/profiles']=async message=>{
    if(message.action==='list')return structuredClone(state);
    if(message.action==='get')return {generation:state.generation,profile:state.profiles.find(p=>p.key===message.key)};
    if(message.action==='schema')return {fields:[]};
    if(message.action==='report')return {facts:null};
    if(message.action==='panel')return {catalog:structuredClone(state.report)};
    if(message.action==='desired')return {generation:state.generation,state:'assigned',profile:custom,assignment:{scope:'type',target:'panel',key:custom.key},convergence:state.panels[0].convergence};
    if(message.action==='save')return {generation:++state.generation,profile:{...custom,yaml:message.yaml}};
    throw Error(`Unexpected action ${message.action}`);
  };
  return {hass,state};
}
async function open(f) {const mounted=await mount(f.hass,false,'/all/profiles');await settle();return mounted;}
const actions=hass=>hass.ws.filter(m=>m.type==='panel_assistant/profiles');

test('editing a shared profile explains all followers and saves its logical identity without manual panel commands',async()=>{
  const f=fixture();const {$}=await open(f);
  assert.equal($('#pr-save-impact').textContent,M.saveNothing);
  $('#pr-yaml').value='changed shared settings';$('#pr-yaml').fire('input');
  assert.match($('#pr-save-impact').textContent,/2 following panels automatically/);
  click($,'save');await settle();
  assert.deepEqual(actions(f.hass).find(m=>m.action==='save'),{type:'panel_assistant/profiles',action:'save',yaml:'changed shared settings',edit_key:custom.key,expected_generation:4});
  assert.match($('#pr-status').textContent,/Following panels update automatically/);
  assert.equal(actions(f.hass).some(m=>['deliver','activate','reconcile'].includes(m.action)),false);
});

test('Edit a copy saves independently and keeps originals available in read-only history',async()=>{
  const f=fixture();const {$}=await open(f);
  // Earlier versions of the open profile are a group of the same menu.
  assert.deepEqual(options($),['',custom.key,previous.key]);
  assert.equal(all($('#pr-library')).find(n=>n.tagName==='optgroup'&&n.label.startsWith('Earlier'))?.children[0]?.value,previous.key);
  click($,'fork');
  assert.match($('#pr-save-impact').textContent,/independent copy/);
  $('#pr-yaml').value='independent settings';$('#pr-yaml').fire('input');
  click($,'save');await settle();
  assert.equal(Object.hasOwn(actions(f.hass).find(m=>m.action==='save'),'edit_key'),false);
  $('#pr-library').value=previous.key;$('#pr-library').fire('change');await settle();
  assert.equal($('#pr-yaml').readOnly,true);
  assert.equal($('#pr-assign-panel').disabled,true);
  assert.match($('#pr-source').textContent,/Earlier revision/);
});

test('saving copy bytes already held by any custom revision keeps later edits independent of its followers',async()=>{
  for(const duplicate of ['head','history']) {
    const f=fixture();
    f.state.profiles=structuredClone([custom,{...previous,yaml:'older custom settings'}]);
    f.state.assignments=[{scope:'type',target:'panel',key:custom.key}];
    const original=structuredClone(f.state.profiles[0]);
    const assignments=structuredClone(f.state.assignments);
    const handler=f.hass.handlers['panel_assistant/profiles'];
    f.hass.handlers['panel_assistant/profiles']=message=>{
      if(message.action!=='save')return handler(message);
      assert.equal(message.expected_generation,f.state.generation);
      const existing=f.state.profiles.find(p=>p.yaml===message.yaml);
      // The production storage returns an existing exact revision without a commit.
      if(!message.edit_key&&existing)return {generation:f.state.generation,profile:existing};
      const source=message.edit_key?f.state.profiles.find(p=>p.key===message.edit_key):null;
      const saved={...custom,key:'custom:independent',profile_id:source?.profile_id??'independent',
        follower_count:source?.follower_count??0,yaml:message.yaml};
      if(source)source.yaml=message.yaml;
      f.state.profiles.push(saved);
      return {generation:++f.state.generation,profile:saved};
    };
    const {$}=await open(f);
    click($,'fork');
    if(duplicate==='history'){$('#pr-yaml').value='older custom settings';$('#pr-yaml').fire('input');}
    click($,'save');await settle();
    assert.match($('#pr-status').textContent,/already exists as a custom profile/,duplicate);
    assert.match($('#pr-save-impact').textContent,/independent copy/,duplicate);
    assert.equal($('#pr-save').disabled,false,duplicate);
    $('#pr-yaml').value='separate settings';$('#pr-yaml').fire('input');
    click($,'save');await settle();
    const saves=actions(f.hass).filter(m=>m.action==='save');
    assert.equal(saves.length,2,duplicate);
    assert.ok(saves.every(m=>!Object.hasOwn(m,'edit_key')),duplicate);
    assert.deepEqual(f.state.profiles.find(p=>p.key===custom.key),original,duplicate);
    assert.deepEqual(f.state.assignments,assignments,duplicate);
    assert.equal(f.state.profiles.find(p=>p.key==='custom:independent').follower_count,0,duplicate);
  }
});

test('each panel row distinguishes applying, offline, a stale applied receipt, healthy running and rollback',async()=>{
  const f=fixture();const {$}=await open(f);
  assert.equal(chipOf($,'Kitchen'),M.stateApplying);
  assert.equal(chipOf($,'Hall'),M.offlineShort);
  assert.match(text(rowOf($,'Hall')),new RegExp(M.updatesOnReconnect));
  f.state.panels[0].convergence={state:'applied',desired_ref:custom.ref,applied_ref:previous.ref};
  await reload(f);
  assert.equal(chipOf($,'Kitchen'),M.statePending,'an applied receipt for an older revision is not applied');
  f.state.panels[0].convergence={state:'applied',desired_ref:custom.ref,applied_ref:custom.ref};
  await reload(f);
  assert.equal(chipOf($,'Kitchen'),M.statePending,'the panel still reports the previous profile running');
  f.state.report.active={...f.state.report.active,ref:custom.ref,display_name:custom.display_name};
  await reload(f);
  assert.equal(chipOf($,'Kitchen'),M.stateUpToDate);
  assert.equal(chipOf($,'Hall'),M.offlineShort);
  f.state.panels[0].convergence={state:'rolled_back',desired_ref:custom.ref,applied_ref:previous.ref,error:'Required driver unavailable'};
  await reload(f);
  assert.equal(chipOf($,'Kitchen'),M.stateRolledBack);
  assert.match(text(rowOf($,'Kitchen')),/Required driver unavailable/,'the panel\'s own reason stays readable');
  assert.equal(all(rowOf($,'Kitchen')).some(n=>n.tagName==='button'&&n.textContent===M.sendAgain),false,'sending the same profile again cannot help');
  f.state.panels[0].convergence={...f.state.panels[0].convergence,error:'activation-rolled-back'};
  await reload(f);
  assert.doesNotMatch(text(rowOf($,'Kitchen')),/activation-rolled-back/,'a bare code is not shown');
  assert.equal(actions(f.hass).some(m=>['deliver','activate','reconcile'].includes(m.action)),false);
});

test('profile discovery failures stay visible independently of a successful save',async()=>{
  const f=fixture();f.state.discovery={state:'active',errors:['Subscription registration failed']};
  const {$}=await open(f);
  assert.ok($('#pr-discovery').textContent.includes(M.discoveryFailed));
  assert.match($('#pr-discovery').textContent,/Subscription registration failed/);
  f.state.discovery={state:'active',errors:[]};await f.hass.notice('profiles');await settle();
  assert.equal($('#pr-discovery').hidden,true,'only a failure is shown');
});

test('a delayed library snapshot cannot replace a newer desired status or dirty draft',async()=>{
  const f=fixture();const {$}=await open(f);
  const handler=f.hass.handlers['panel_assistant/profiles'];let release;let first=true;
  f.hass.handlers['panel_assistant/profiles']=message=>message.action==='list'&&first?(first=false,new Promise(resolve=>{release=resolve;})):handler(message);
  f.hass.notice('profiles');await tick();
  f.state.panels[0].convergence={state:'applied',desired_ref:custom.ref,applied_ref:custom.ref};
  f.state.report.active={...f.state.report.active,ref:custom.ref,display_name:custom.display_name};
  f.hass.connection.listeners.get('ready')?.();await settle();
  $('#pr-yaml').value='keep this newer draft';$('#pr-yaml').fire('input');
  release({...f.state,panels:[{...f.state.panels[0],convergence:{state:'rejected',desired_ref:previous.ref,applied_ref:previous.ref}}]});await settle();
  assert.equal(chipOf($,'Kitchen'),M.stateUpToDate);
  assert.equal($('#pr-yaml').value,'keep this newer draft');
});

test('another browser advancing a shared head cannot turn an in-progress edit into an independent copy',async()=>{
  const f=fixture();const {$}=await open(f);
  $('#pr-yaml').value='my shared edit';$('#pr-yaml').fire('input');
  f.state.generation=5;
  f.state.profiles=[{...custom,key:'custom:newer',ref:ref('c')},{...custom,is_head:false},previous];
  await f.hass.notice('profiles');await settle();
  const handler=f.hass.handlers['panel_assistant/profiles'];
  f.hass.handlers['panel_assistant/profiles']=message=>message.action==='save'?Promise.reject(Object.assign(Error('Head changed'),{code:'profile_conflict'})):handler(message);
  click($,'save');await settle();
  const saved=actions(f.hass).find(m=>m.action==='save');
  assert.equal(saved.edit_key,custom.key);
  assert.equal(saved.expected_generation,5);
  assert.equal($('#pr-yaml').value,'my shared edit');
  // The refusal names the way on rather than a retry that can only conflict again.
  assert.match($('#pr-status').textContent,/changed or deleted this profile.*Edit a copy.*Discard/);
  assert.match($('#pr-save-impact').textContent,/Edit a copy/);
});

test('removing a profile elsewhere retains its draft and original edit identity without a render failure',async()=>{
  const f=fixture();const {$}=await open(f);
  $('#pr-yaml').value='retain deleted profile draft';$('#pr-yaml').fire('input');
  f.state.generation=5;f.state.profiles=[];
  await f.hass.notice('profiles');await settle();
  assert.equal($('#pr-yaml').value,'retain deleted profile draft');
  assert.equal($('#pr-save').disabled,false);
  assert.match($('#pr-save-impact').textContent,/changed or deleted this profile/);
  click($,'save');await settle();
  assert.equal(actions(f.hass).find(m=>m.action==='save').edit_key,custom.key);
});
