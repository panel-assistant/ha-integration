import test from 'node:test';
import assert from 'node:assert/strict';
import { mount, fakeHass, tick } from './fixtures/sidebar-harness.mjs';

const ref={id:'panel',revision:'a'.repeat(64)};
const profile={key:'opaque-library-key',ref,display_name:'Assigned hardware',content_version:'1.0',source:'stock',yaml:'schema: 2\nid: panel\n'};
const recoveryRef={id:'legacy',revision:'f'.repeat(64)};
const native={catalog_revision:7,profiles:[],selection:{mode:'auto'},active:{ref:{id:'native-active',revision:'b'.repeat(64)},display_name:'Native active'},activation:{state:'pending'}};
const calls=hass=>hass.ws.filter(m=>m.type==='panel_assistant/profiles');
const click=($,id)=>$(`#pr-${id}`).fire('click');
const settle=async()=>{await tick();await tick();};
// Fact rows: a heading note, then a label and a quiet value per row; the full revision is the value's title.
const descendants=el=>[el,...el.children.flatMap(descendants)];
const facts=el=>descendants(el).map(child=>child.textContent).filter(Boolean).join(' ');
const titles=el=>descendants(el).map(child=>child.getAttribute?.('title')).filter(Boolean);
function fixture(overrides={}) {
  const hass=fakeHass();
  const state={generation:11,writable:true,storage_status:'ready',profiles:[profile],panels:[{entry_id:'one',title:'Kitchen',online:true},{entry_id:'two',title:'Hall',online:false}],assignments:[],migrations:{},recovery:[],...overrides};
  const results={};
  hass.handlers['panel_assistant/profiles']=async m=>{
    if(results[m.action])return results[m.action](m);
    if(m.action==='list')return {...state};
    if(m.action==='get')return {generation:state.generation,profile};
    if(m.action==='panel')return {catalog:native};
    if(m.action==='desired')return {generation:state.generation,state:'assigned',profile,assignment:{scope:'panel',target:m.entry_id,key:profile.key},catalog:native};
    if(m.action==='assign') {state.generation++;state.assignments=state.assignments.filter(a=>a.scope!==m.scope||a.target!==m.target);if(m.key!==null)state.assignments.push({scope:m.scope,target:m.target,key:m.key});return {...state};}
    throw Error(`Unexpected profile action: ${m.action}`);
  };
  return {hass,state,results};
}
async function open(f) {const mounted=await mount(f.hass,false,'/all/profiles');await settle();return mounted;}
async function chooseLibrary($,key=profile.key) {
  $('#pr-view').checked=false;$('#pr-view').fire('change');
  $('#pr-library').value=key;$('#pr-library').fire('change');await settle();
}

test('a sole matching type offers a shared default without assigning until requested, and keeps a manual type choice',async()=>{
  const other={...profile,key:'other-key',ref:{id:'other',revision:'c'.repeat(64)},display_name:'Other hardware'};
  const f=fixture({profiles:[profile,other]});
  const catalog={...native,profiles:[{ref,origin:'bundled',compatible:true,matches_this_device:true}]};
  f.results.desired=()=>({generation:11,state:'unassigned',candidates:[],catalog});
  const {$}=await open(f);
  assert.equal($('#pr-type').value,'panel','offer the only matching type without making an assignment');
  await chooseLibrary($);
  assert.equal($('#pr-assign-type').disabled,false);
  assert.match($('#pr-effective').textContent,/Kitchen/);
  assert.match($('#pr-effective').textContent,/no assignment/i);
  assert.equal(calls(f.hass).some(m=>['assign','reconcile','deliver','activate'].includes(m.action)),false);
  click($,'assign-type');await settle();
  assert.deepEqual(calls(f.hass).find(m=>m.action==='assign'),{type:'panel_assistant/profiles',action:'assign',scope:'type',target:'panel',key:profile.key,expected_generation:11});
  $('#pr-type').value='other';$('#pr-type').fire('change');
  click($,'inspect');await settle();
  assert.equal($('#pr-type').value,'other','a new matching observation does not replace a deliberate choice');
  $('#pr-target').value='two';$('#pr-target').fire('change');await settle();
  assert.equal($('#pr-type').value,'other','changing the target does not silently retarget a chosen type assignment');
  $('#pr-type').value='';$('#pr-type').fire('change');
  $('#pr-target').value='one';$('#pr-target').fire('change');await settle();
  assert.equal($('#pr-type').value,'','a deliberate blank choice is not replaced by the matching suggestion');
  assert.equal($('#pr-assign-type').disabled,true);
  assert.equal(calls(f.hass).filter(m=>m.action==='assign').length,1);
  assert.equal(calls(f.hass).some(m=>['deliver','activate','reconcile'].includes(m.action)),false);
});

test('the compatible generic fallback is offered only when it is present in the supplied library',async()=>{
  const generic={...profile,key:'generic-key',ref:{id:'generic',revision:'9'.repeat(64)},display_name:'Generic panel'};
  const f=fixture({profiles:[profile,generic]});
  f.results.desired=()=>({generation:f.state.generation,state:'unassigned',candidates:[],catalog:{...native,profiles:[{ref:generic.ref,origin:'bundled',compatible:true,matches_this_device:false}]}});
  const {$}=await open(f);
  assert.equal($('#pr-type').value,'generic');
  f.state.profiles=[profile];
  click($,'reload');await settle();
  assert.equal($('#pr-type').value,'','an unavailable supplied type cannot become an invisible assignment target');
  assert.equal($('#pr-assign-type').disabled,true);
  assert.equal(calls(f.hass).some(m=>['assign','reconcile','deliver','activate'].includes(m.action)),false);
});

test('the effective source follows explicit override creation and removal back to the shared default',async()=>{
  const custom={...profile,key:'custom-key',source:'custom',display_name:'Individual hardware',ref:{id:'individual',revision:'d'.repeat(64)}};
  const f=fixture({profiles:[profile,custom],assignments:[{scope:'type',target:'panel',key:profile.key}]});
  f.results.get=m=>({generation:f.state.generation,profile:f.state.profiles.find(p=>p.key===m.key)});
  f.results.desired=()=>{
    const assignment=f.state.assignments.find(a=>a.scope==='panel'&&a.target==='one')??f.state.assignments.find(a=>a.scope==='type'&&a.target==='panel');
    return {generation:f.state.generation,state:'assigned',assignment,profile:f.state.profiles.find(p=>p.key===assignment.key),catalog:native};
  };
  const {$}=await open(f);
  assert.match($('#pr-effective').textContent,/shared type default/i);
  await chooseLibrary($,custom.key);
  assert.equal(calls(f.hass).some(m=>m.action==='assign'),false,'choosing a different revision does not create an exception');
  click($,'assign-panel');await settle();
  assert.match($('#pr-effective').textContent,/panel override/i);
  assert.match(facts($('#pr-desired')),/Individual hardware/);
  click($,'clear-panel');await settle();
  assert.match($('#pr-effective').textContent,/shared type default/i);
  assert.match(facts($('#pr-desired')),/Assigned hardware/);
  assert.deepEqual(calls(f.hass).filter(m=>m.action==='assign').map(m=>[m.scope,m.target,m.key]),[['panel','one',custom.key],['panel','one',null]]);
  assert.equal(calls(f.hass).some(m=>['reconcile','deliver','activate'].includes(m.action)),false);
});

test('ambiguous hardware never suggests a type, while an offline override remains stored without a fresh effective claim',async()=>{
  const f=fixture({assignments:[{scope:'panel',target:'two',key:profile.key}]});
  f.results.desired=()=>({generation:11,state:'ambiguous',types:['panel','other'],candidates:[],catalog:{...native,profiles:[{ref,origin:'bundled',compatible:true,matches_this_device:true},{ref:{id:'other',revision:'c'.repeat(64)},origin:'bundled',compatible:true,matches_this_device:true}]}});
  const {$}=await open(f);
  assert.equal($('#pr-type').value,'');
  assert.equal($('#pr-assign-type').disabled,true);
  assert.match($('#pr-effective').textContent,/unresolved matching types/i);
  $('#pr-target').value='two';$('#pr-target').fire('change');await settle();
  assert.match($('#pr-effective').textContent,/Hall/);
  assert.match($('#pr-effective').textContent,/not freshly resolved/i);
  assert.match(facts($('#pr-assignments')),/Hall.*Assigned hardware/);
  assert.ok(facts($('#pr-assignments')).includes(`panel @ ${ref.revision.slice(0,8)}`));
  assert.ok(titles($('#pr-assignments')).includes(ref.revision),'the full revision is the title of its short form');
  assert.ok(!facts($('#pr-assignments')).includes(ref.revision),'no 64-character revision in the text');
  assert.equal($('#pr-clear-panel').disabled,false,'the stored exception can still be removed explicitly');
  assert.equal(calls(f.hass).some(m=>['assign','reconcile','deliver','activate'].includes(m.action)),false);
});

test('unreadable central storage is visible and refuses mutations while supplied YAML remains readable',async()=>{
  const f=fixture({writable:false,storage_status:'unreadable'});const {$}=await open(f);
  assert.match($('#pr-storage').textContent,/unreadable|read.only|unavailable|could not be read/i);
  await chooseLibrary($);
  assert.equal($('#pr-yaml').value,profile.yaml);
  $('#pr-yaml').value='local unsaved draft';$('#pr-yaml').fire('input');
  for(const id of ['save','capture','assign-panel','clear-panel','assign-type','clear-type','migrate','reconcile']) {
    assert.equal($(`#pr-${id}`).disabled,true,id);
    click($,id);
  }
  await settle();
  assert.equal(calls(f.hass).some(m=>['save','capture','assign','migrate','reconcile'].includes(m.action)),false);
  assert.equal($('#pr-yaml').value,'local unsaved draft');
});

test('panel and type assignment save and clear exact keys with the returned generation, without delivery',async()=>{
  const f=fixture();const {$}=await open(f);
  await chooseLibrary($);
  // A stored override can be edited for an offline panel; it is not a panel command.
  $('#pr-target').value='two';$('#pr-target').fire('change');await settle();
  click($,'assign-panel');await settle();click($,'clear-panel');await settle();
  $('#pr-type').value='panel';$('#pr-type').fire('change');
  click($,'assign-type');await settle();click($,'clear-type');await settle();
  assert.deepEqual(calls(f.hass).filter(m=>m.action==='assign'),[
    {type:'panel_assistant/profiles',action:'assign',scope:'panel',target:'two',key:profile.key,expected_generation:11},
    {type:'panel_assistant/profiles',action:'assign',scope:'panel',target:'two',key:null,expected_generation:12},
    {type:'panel_assistant/profiles',action:'assign',scope:'type',target:'panel',key:profile.key,expected_generation:13},
    {type:'panel_assistant/profiles',action:'assign',scope:'type',target:'panel',key:null,expected_generation:14},
  ]);
  assert.equal(calls(f.hass).some(m=>['deliver','activate','reconcile'].includes(m.action)),false);
});

test('desired assignment stays separate from native activation and survives an unavailable observation',async()=>{
  const f=fixture({assignments:[{scope:'panel',target:'one',key:profile.key}]});const {$}=await open(f);
  click($,'inspect');await settle();
  assert.match(facts($('#pr-desired')),/Assigned hardware|opaque-library-key/);
  assert.match($('#pr-detail').textContent,/Native active/);
  assert.match($('#pr-detail').textContent,/pending/);
  f.results.desired=()=>{throw Object.assign(Error('The panel cannot be reached now.'),{code:'profile_unavailable'});};
  click($,'inspect');await settle();
  assert.match(facts($('#pr-desired')),/Assigned hardware|opaque-library-key/);
  assert.doesNotMatch(facts($('#pr-desired')),/^unassigned$/i);
  assert.match(facts($('#pr-desired')),/unavailable|unknown|cannot|offline/i);
});

test('explicit reconcile preserves delivered and pending results when assignments change and never retries',async()=>{
  const f=fixture();const {$}=await open(f);
  f.results.reconcile=()=>({generation:12,results:[{entry_id:'one',state:'delivered',ref,assignment_changed:true,outcome:'applied'},{entry_id:'two',state:'pending',reason:'assignment_changed'}]});
  click($,'reconcile');await settle();
  const requests=calls(f.hass).filter(m=>m.action==='reconcile');
  assert.equal(requests.length,1);
  assert.equal(requests[0].expected_generation,11);
  assert.ok(requests[0].entry_ids.includes('one'));
  assert.equal(new Set(requests[0].entry_ids).size,requests[0].entry_ids.length);
  assert.match($('#pr-detail').textContent,/one/);assert.match($('#pr-detail').textContent,/delivered/);
  assert.match($('#pr-detail').textContent,/two/);assert.match($('#pr-detail').textContent,/pending/);
  assert.match($('#pr-detail').textContent,/assignment_changed/);
  assert.match($('#pr-detail').textContent,new RegExp(ref.revision));
  f.hass.connection.listeners.get('ready')?.();await settle();
  assert.equal(calls(f.hass).filter(m=>m.action==='reconcile').length,1);
  assert.equal(calls(f.hass).some(m=>m.action==='activate'),false);
});

test('incomplete migration keeps missing refs and opaque recovery custody visible and exports exact bytes',async()=>{
  const receipt={snapshot:native,keys:[profile.key],retained_local:[{ref:{id:'missing',revision:'e'.repeat(64)},reason:'revision_not_exported'}],complete:false,recovery_refs:[recoveryRef]};
  const f=fixture();
  f.results.migrate=()=>{f.state.generation=12;f.state.migrations.one=receipt;f.state.recovery=[{ref:recoveryRef,origin:'imported',reason:'This library accepts schema 2 profiles.'}];return {generation:12,migration:receipt};};
  f.results.migration=()=>({generation:12,migration:receipt});
  const bytes='# café\r\nschema: 1\r\nid: legacy\r\n';
  f.results.recovery=()=>({ref:recoveryRef,yaml:bytes,origin:'imported',schema:1,compatible:false,reason:'This library accepts schema 2 profiles.'});
  const {$}=await open(f);click($,'migrate');await settle();
  assert.deepEqual(calls(f.hass).find(m=>m.action==='migrate'),{type:'panel_assistant/profiles',action:'migrate',entry_id:'one',expected_generation:11});
  assert.match($('#pr-receipt').textContent,/incomplete/i);
  assert.match($('#pr-receipt').textContent,/revision_not_exported/);assert.match($('#pr-receipt').textContent,/missing/);
  assert.match($('#pr-receipt').textContent,new RegExp(recoveryRef.revision));
  assert.equal($('#pr-library').children.some(o=>o.value===JSON.stringify(recoveryRef)),false);
  assert.equal($('#pr-export').disabled,true,'choose recovery bytes before exporting');
  $('#pr-recovery').value=JSON.stringify(recoveryRef);$('#pr-recovery').fire('change');
  assert.equal($('#pr-export').disabled,false,'selecting recovery bytes enables export');
  const create=document.createElement,createURL=URL.createObjectURL,revokeURL=URL.revokeObjectURL;let exported;
  document.createElement=tag=>tag==='a'?{click(){},remove(){}}:create(tag);
  URL.createObjectURL=blob=>{exported=blob;return 'blob:recovery-export';};URL.revokeObjectURL=()=>{};
  try {click($,'export');await settle();assert.ok(exported,'export creates a downloadable artifact');assert.equal(await exported.text(),bytes);}
  finally {document.createElement=create;URL.createObjectURL=createURL;URL.revokeObjectURL=revokeURL;}
  assert.deepEqual(calls(f.hass).find(m=>m.action==='recovery'),{type:'panel_assistant/profiles',action:'recovery',ref:recoveryRef});
  assert.equal(calls(f.hass).some(m=>['activate','deliver','assign'].includes(m.action)),false);
});

test('a central generation conflict retains unsaved YAML, refreshes observations and requires explicit retry',async()=>{
  const f=fixture();const {$}=await open(f);
  $('#pr-yaml').value='my unsaved YAML\r\n';$('#pr-yaml').fire('input');
  const before=calls(f.hass).length;
  f.results.save=()=>{f.state.generation=19;throw Object.assign(Error('The library changed. Refresh it before saving again.'),{code:'profile_conflict'});};
  click($,'save');await settle();
  assert.equal($('#pr-yaml').value,'my unsaved YAML\r\n');
  assert.equal(calls(f.hass).filter(m=>m.action==='save').length,1);
  assert.ok(calls(f.hass).slice(before).some(m=>m.action==='list'));
  assert.ok(calls(f.hass).slice(before).some(m=>m.action==='desired'));
  assert.match($('#pr-status').textContent,/changed|retry|refresh/i);
  f.hass.connection.listeners.get('ready')?.();await settle();
  assert.equal(calls(f.hass).filter(m=>m.action==='save').length,1);
  f.results.save=m=>({generation:20,profile:{...profile,yaml:m.yaml}});
  click($,'save');await settle();
  assert.equal(calls(f.hass).filter(m=>m.action==='save')[1].expected_generation,19);
});

test('ambiguous desired matches stay ambiguous without inventing a default or requiring optional types',async()=>{
  const f=fixture();
  f.results.desired=()=>({generation:11,state:'ambiguous',candidates:[{scope:'type',target:'panel',key:'first-candidate'},{scope:'type',target:'other',key:'second-candidate'}],catalog:native});
  const {$}=await open(f);
  assert.match(facts($('#pr-desired')),/ambiguous/i);
  assert.match(facts($('#pr-desired')),/first-candidate/);
  assert.match(facts($('#pr-desired')),/second-candidate/);
  assert.equal(calls(f.hass).some(m=>['assign','reconcile','deliver','activate'].includes(m.action)),false);
});

test('individual profile, desired and receipt reads cannot advance the CAS token beyond the displayed library snapshot',async t=>{
  for(const read of ['get','desired','migration'])await t.test(read,async()=>{
    const f=fixture({generation:1,assignments:[{scope:'panel',target:'one',key:profile.key}]});
    let listed=0,conflicted=false;
    f.results.list=()=>{listed++;return {...f.state,generation:conflicted?2:1};};
    f.results.get=()=>({generation:1,profile});
    const desired={state:'assigned',profile,assignment:{scope:'panel',target:'one',key:profile.key},catalog:native};
    f.results.desired=()=>({generation:1,...desired});
    f.results.migration=()=>({generation:2,migration:null});
    f.results.assign=m=>{
      if(m.expected_generation!==2){conflicted=true;throw Object.assign(Error('The library changed. Refresh it before saving again.'),{code:'profile_conflict'});}
      return {...f.state,generation:3,assignments:[]};
    };
    const {$}=await open(f);
    const initialLists=listed;
    if(read==='get'){f.results.get=()=>({generation:2,profile});$('#pr-library').value=profile.key;$('#pr-library').fire('change');await settle();}
    if(read==='desired'){f.results.desired=()=>({generation:2,...desired});click($,'inspect');await settle();}
    if(read==='migration'){click($,'migration');await settle();}
    $('#pr-yaml').value='retain my local draft';$('#pr-yaml').fire('input');
    click($,'clear-panel');await settle();
    const first=calls(f.hass).find(m=>m.action==='assign');
    assert.equal(first.expected_generation,1,'write is guarded by the displayed full-library snapshot');
    assert.equal($('#pr-yaml').value,'retain my local draft');
    assert.equal(listed,initialLists+1,'conflict refreshes the full library');
    assert.equal(calls(f.hass).filter(m=>m.action==='assign').length,1,'conflict never replays the intended clear');
    click($,'clear-panel');await settle();
    assert.equal(calls(f.hass).filter(m=>m.action==='assign')[1].expected_generation,2,'administrator retry uses the refreshed snapshot');
  });
});
