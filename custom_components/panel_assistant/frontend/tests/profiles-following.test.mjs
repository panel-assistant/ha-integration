import test from 'node:test';
import assert from 'node:assert/strict';
import { mount, fakeHass, tick } from './fixtures/sidebar-harness.mjs';

const ref=revision=>({id:'panel',revision:revision.repeat(64)});
const custom={key:'custom:head',profile_id:'shared-profile',is_head:true,follower_count:2,ref:ref('b'),source:'custom',display_name:'Shared hardware',content_version:'1.0',yaml:'schema: 2\nid: panel\n'};
const previous={...custom,key:'custom:previous',is_head:false,follower_count:0,ref:ref('a'),display_name:'Original label'};
const settle=async()=>{await tick();await tick();};
const click=($,id)=>$(`#pr-${id}`).fire('click');
function fixture() {
  const hass=fakeHass();
  const state={generation:4,writable:true,profiles:[custom,previous],panels:[{entry_id:'one',title:'Kitchen',online:true,convergence:{state:'applying',desired_ref:custom.ref,applied_ref:previous.ref}},{entry_id:'two',title:'Hall',online:false,convergence:{state:'offline',desired_ref:custom.ref,applied_ref:previous.ref}}],discovery:{state:'active',errors:[]}};
  hass.handlers['panel_assistant/profiles']=async message=>{
    if(message.action==='list')return structuredClone(state);
    if(message.action==='get')return {generation:state.generation,profile:state.profiles.find(p=>p.key===message.key)};
    if(message.action==='schema')return {fields:[]};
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
  assert.match($('#pr-save-impact').textContent,/2 following panels automatically/);
  $('#pr-yaml').value='changed shared settings';$('#pr-yaml').fire('input');
  click($,'save');await settle();
  assert.deepEqual(actions(f.hass).find(m=>m.action==='save'),{type:'panel_assistant/profiles',action:'save',yaml:'changed shared settings',edit_key:custom.key,expected_generation:4});
  assert.match($('#pr-status').textContent,/Following panels update automatically/);
  assert.equal(actions(f.hass).some(m=>['deliver','activate','reconcile'].includes(m.action)),false);
});

test('Edit a copy saves independently and keeps originals available in read-only history',async()=>{
  const f=fixture();const {$}=await open(f);
  assert.deepEqual($('#pr-library').children.map(option=>option.value),['',custom.key]);
  assert.deepEqual($('#pr-history').children.map(option=>option.value),['',previous.key]);
  click($,'fork');
  assert.match($('#pr-save-impact').textContent,/independent copy/);
  $('#pr-yaml').value='independent settings';$('#pr-yaml').fire('input');
  click($,'save');await settle();
  assert.equal(Object.hasOwn(actions(f.hass).find(m=>m.action==='save'),'edit_key'),false);
  $('#pr-history').value=previous.key;$('#pr-history').fire('change');await settle();
  assert.equal($('#pr-yaml').readOnly,true);
  assert.equal($('#pr-assign-panel').disabled,true);
  assert.match($('#pr-source').textContent,/Earlier revision/);
});

test('automatic application distinguishes desired, healthy running, offline, rollback and stale applied receipts',async()=>{
  const f=fixture();const {$}=await open(f);
  assert.match($('#pr-following').textContent,/Kitchen: Applying profile/);
  assert.match($('#pr-following').textContent,/Hall: Waiting for panel to reconnect/);
  assert.match($('#pr-following').textContent,new RegExp(`Desired revision: panel @ ${custom.ref.revision}`));
  assert.match($('#pr-following').textContent,new RegExp(`Confirmed running revision: panel @ ${previous.ref.revision}`));
  f.state.panels[0].convergence={state:'applied',desired_ref:custom.ref,applied_ref:previous.ref};
  click($,'reload');await settle();
  assert.doesNotMatch($('#pr-following').textContent,/Kitchen: Applied/);
  f.state.panels[0].convergence={state:'applied',desired_ref:custom.ref,applied_ref:custom.ref};
  click($,'reload');await settle();assert.match($('#pr-following').textContent,/Kitchen: Applied/);
  f.state.panels[0].convergence={state:'rolled_back',desired_ref:custom.ref,applied_ref:previous.ref,error:'Required driver unavailable'};
  click($,'reload');await settle();
  assert.match($('#pr-following').textContent,/rolled back; last working profile retained/);
  assert.match($('#pr-following').textContent,/Required driver unavailable/);
  assert.equal(actions(f.hass).some(m=>['deliver','activate','reconcile'].includes(m.action)),false);
});

test('profile discovery failures stay visible independently of a successful save',async()=>{
  const f=fixture();f.state.discovery={state:'active',errors:['Subscription registration failed']};
  const {$}=await open(f);
  assert.match($('#pr-discovery').textContent,/could not start/);
  assert.match($('#pr-discovery').textContent,/Subscription registration failed/);
  f.state.discovery={state:'active',errors:[]};click($,'reload');await settle();
  assert.match($('#pr-discovery').textContent,/rules are active/);
});

test('a delayed library snapshot cannot replace a newer desired status or dirty draft',async()=>{
  const f=fixture();const {$}=await open(f);
  const handler=f.hass.handlers['panel_assistant/profiles'];let release;let first=true;
  f.hass.handlers['panel_assistant/profiles']=message=>message.action==='list'&&first?(first=false,new Promise(resolve=>{release=resolve;})):handler(message);
  click($,'reload');await tick();
  f.state.panels[0].convergence={state:'applied',desired_ref:custom.ref,applied_ref:custom.ref};
  f.hass.connection.listeners.get('ready')?.();await settle();
  $('#pr-yaml').value='keep this newer draft';$('#pr-yaml').fire('input');
  release({...f.state,panels:[{...f.state.panels[0],convergence:{state:'rejected',desired_ref:previous.ref,applied_ref:previous.ref}}]});await settle();
  assert.match($('#pr-following').textContent,/Kitchen: Applied/);
  assert.equal($('#pr-yaml').value,'keep this newer draft');
});

test('another browser advancing a shared head cannot turn an in-progress edit into an independent copy',async()=>{
  const f=fixture();const {$}=await open(f);
  $('#pr-yaml').value='my shared edit';$('#pr-yaml').fire('input');
  f.state.generation=5;
  f.state.profiles=[{...custom,key:'custom:newer',ref:ref('c')},{...custom,is_head:false},previous];
  click($,'reload');await settle();
  const handler=f.hass.handlers['panel_assistant/profiles'];
  f.hass.handlers['panel_assistant/profiles']=message=>message.action==='save'?Promise.reject(Object.assign(Error('Head changed'),{code:'profile_conflict'})):handler(message);
  click($,'save');await settle();
  const saved=actions(f.hass).find(m=>m.action==='save');
  assert.equal(saved.edit_key,custom.key);
  assert.equal(saved.expected_generation,5);
  assert.equal($('#pr-yaml').value,'my shared edit');
  assert.match($('#pr-status').textContent,/library changed/i);
});

test('removing a profile elsewhere retains its draft and original edit identity without a render failure',async()=>{
  const f=fixture();const {$}=await open(f);
  $('#pr-yaml').value='retain deleted profile draft';$('#pr-yaml').fire('input');
  f.state.generation=5;f.state.profiles=[];
  click($,'reload');await settle();
  assert.equal($('#pr-yaml').value,'retain deleted profile draft');
  assert.equal($('#pr-save').disabled,false);
  click($,'save');await settle();
  assert.equal(actions(f.hass).find(m=>m.action==='save').edit_key,custom.key);
});
