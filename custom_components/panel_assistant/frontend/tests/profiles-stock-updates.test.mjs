// Your panels: each row's menu is the panel's stored assignment and its chip only what the panel reports
// (convergence and a current observation). The two never borrow from each other.
import test from 'node:test';
import assert from 'node:assert/strict';
import { mount, fakeHass, tick, row } from './fixtures/sidebar-harness.mjs';
import { ENGLISH_MESSAGES } from '../src/frontend-localization.mjs';

const M=ENGLISH_MESSAGES.profiles;
const ref=letter=>({id:'generic',revision:letter.repeat(64)});
const supplied={key:'stock:generic:a',ref:ref('a'),profile_id:'stock:generic',source:'stock',is_head:true,display_name:'Generic supplied profile',content_version:'1.0',yaml:'schema: 2\nid: generic\n'};
const custom={key:'custom:mine',ref:{id:'mine',revision:'c'.repeat(64)},profile_id:'mine',source:'custom',is_head:true,display_name:'My profile',content_version:'1.0',yaml:'schema: 2\nid: mine\n'};
const current=(source='supplied')=>({source,state:'current',desired_ref:supplied.ref,applied_ref:supplied.ref});
const panel=(entry_id,title,convergence=current())=>({entry_id,title,online:true,convergence});
const active=()=>({ref:supplied.ref,display_name:supplied.display_name,origin:'bundled',compatible:true,matches_this_device:true});
const healthy=()=>({catalog_revision:1,active:active(),profiles:[active()],activation:{state:'active'}});
const all=node=>[node,...(node.children??[]).filter(c=>typeof c==='object').flatMap(all)];
const text=node=>all(node).map(n=>n.textContent).filter(Boolean).join(' ');
const settle=async()=>{for(let n=0;n<6;n++)await tick();};
const mounted=[];
test.afterEach(()=>{for(const sidebar of mounted.splice(0)){sidebar.isConnected=false;sidebar.disconnectedCallback();}});

async function open(panels=[panel('kitchen','Kitchen'),panel('hall','Hall')],assignments=[]) {
  const hass=fakeHass({panels:panels.map(p=>({...row(p.entry_id,p.online?'reachable':'unreachable',p.title),catalog:0}))});
  const state={panels,profiles:[supplied,custom],assignments,generation:1,read:async()=>healthy(),assign:null};
  hass.handlers['panel_assistant/profiles']=async message=>{
    if(message.action==='list')return {panels:state.panels,profiles:state.profiles,assignments:state.assignments,generation:state.generation};
    if(message.action==='get')return {profile:state.profiles.find(p=>p.key===message.key),generation:state.generation};
    if(message.action==='panel')return {catalog:await state.read(message.entry_id)};
    // The Check panel's desired state agrees with the list's convergence for that panel.
    if(message.action==='desired')return {state:'assigned',profile:supplied,convergence:state.panels.find(p=>p.entry_id===message.entry_id)?.convergence,generation:state.generation};
    if(message.action==='schema')return {fields:[]};
    if(message.action==='report')return {facts:null};
    if(message.action==='assign'){
      if(state.assign)return state.assign(message);
      state.generation++;
      state.assignments=state.assignments.filter(a=>a.scope!==message.scope||a.target!==message.target);
      if(message.key)state.assignments.push({scope:message.scope,target:message.target,key:message.key});
      return {panels:state.panels,profiles:state.profiles,assignments:state.assignments,generation:state.generation};
    }
    throw Error(`Unexpected mutation: ${message.action}`);
  };
  const view=await mount(hass,false,'/all/profiles');mounted.push(view.panel);await settle();
  // Every panel's catalogue moves, so each online panel is read again.
  let revision=0;
  const bump=async()=>{revision++;await hass.push(state.panels.map(p=>({...row(p.entry_id,p.online?'reachable':'unreachable',p.title),catalog:revision})));await settle();};
  return {...view,hass,state,bump};
}
const rowOf=($,title)=>$('#pr-panels').children.find(r=>all(r)[1]?.textContent===title)??assert.fail(`no row for ${title}`);
const chipOf=($,title)=>all(rowOf($,title)).find(n=>String(n.className).startsWith('pr-chip'));
const menuOf=($,title)=>all(rowOf($,title)).find(n=>n.tagName==='select');
const againOf=($,title)=>all(rowOf($,title)).find(n=>n.tagName==='button');

test('each row\'s chip is only its reported state and its menu only its stored assignment',async()=>{
  const {$,hass}=await open([
    panel('kitchen','Kitchen'),
    panel('hall','Hall',{...current(),state:'applied'}),
    {...panel('den','Den'),online:false},
    panel('porch','Porch',{...current(),state:'unsupported'}),
    panel('garage','Garage',{state:'unassigned',desired_ref:null,applied_ref:null}),
    panel('attic','Attic',{...current(),state:'refused',applied_ref:ref('b')}),
    panel('loft','Loft',{...current(),state:'pending',applied_ref:ref('b')}),
    {...panel('cellar','Cellar',{...current(),state:'rejected',applied_ref:ref('b')}),online:false},
    {...panel('study','Study',{...current(),state:'rolled_back',applied_ref:ref('b')}),online:false},
    panel('barn','Barn',{...current(),state:'error',applied_ref:ref('b')}),
  ],[{scope:'panel',target:'porch',key:custom.key},{scope:'panel',target:'den',key:supplied.key}]);
  const table=[
    // title, chip, tone, note, Send again, stored menu value
    ['Kitchen',M.stateUpToDate,'ok','',false,''],
    ['Hall',M.stateUpToDate,'ok','',false,''],
    ['Den',M.offlineShort,'wait',M.updatesOnReconnect,false,supplied.key],
    ['Porch',M.stateUnsupported,'bad','',false,custom.key],
    ['Garage',M.stateRunning,'','',false,''],
    ['Attic',M.stateRefused,'bad','',true,''],
    ['Loft',M.statePending,'wait','',false,''],
    // A panel that turned the profile down is not sent it again when it reconnects.
    ['Cellar',M.offlineShort,'wait',M.stateRejected,false,''],
    ['Study',M.offlineShort,'wait',M.stateRolledBack,false,''],
    // A failed update does not show which profile the panel kept.
    ['Barn',M.stateError,'bad','',true,''],
  ];
  for(const [title,chip,tone,note,again,value] of table) {
    const shown=chipOf($,title);
    assert.equal(shown.textContent,chip,`${title} chip`);
    assert.equal(shown.className,`pr-chip${tone?` ${tone}`:''}`,`${title} tone`);
    const notes=[M.updatesOnReconnect,M.stateRejected,M.stateRolledBack,'last working profile'];
    const words=text(rowOf($,title));
    assert.equal(note?words.includes(note)&&(note===M.updatesOnReconnect||!words.includes(M.updatesOnReconnect)):!notes.some(n=>words.includes(n)),true,`${title} note`);
    assert.equal(!!againOf($,title),again,`${title} Send again`);
    assert.equal(menuOf($,title).value,value,`${title} menu shows the stored assignment, not what runs`);
  }
  assert.equal($('#pr-panels-count').textContent,'10 panels');
  assert.match($('#pr-panels-attention').textContent,/3 need attention · 3 offline/);
  assert.equal(hass.ws.some(m=>!['list','get','panel','desired','schema','report'].includes(m.action)),false,'drawing the rows writes nothing');
});

test('a fresh report of a different profile turns an earlier current or applied receipt back to waiting',async()=>{
  for(const prior of ['current','applied']) {
    const {$,state,bump}=await open([panel('kitchen','Kitchen',{...current('panel'),state:prior})]);
    assert.equal(chipOf($,'Kitchen').textContent,M.stateUpToDate,prior);
    state.read=async()=>({catalog_revision:2,active:{...active(),ref:ref('b'),display_name:'Different running profile'},profiles:[active()],activation:{state:'active'}});
    await bump();
    assert.equal(chipOf($,'Kitchen').textContent,M.statePending,prior);
    assert.equal(menuOf($,'Kitchen').value,'',`${prior}: the receipt never becomes a stored choice`);
  }
});

test('a stale applied receipt for an older revision is waiting, never up to date',async()=>{
  const {$}=await open([panel('kitchen','Kitchen',{state:'applied',desired_ref:supplied.ref,applied_ref:ref('b')})]);
  assert.equal(chipOf($,'Kitchen').textContent,M.statePending);
});

test('a missing active profile or a failed fresh read leaves an earlier receipt unconfirmed',async()=>{
  for(const prior of ['current','applied'])for(const failure of ['missing-active','read-failure']) {
    const {$,state,bump}=await open([panel('kitchen','Kitchen',{...current(),state:prior})]);
    state.read=async()=>{if(failure==='read-failure')throw Error('Panel read unavailable');return {catalog_revision:2,active:null,profiles:[active()]};};
    await bump();
    assert.equal(chipOf($,'Kitchen').textContent,M.stateUnknown,`${prior}/${failure}`);
  }
});

test('fresh activation phases and errors show over an earlier matching receipt',async()=>{
  for(const prior of ['current','applied'])for(const [phase,chip,error,again] of [
    ['pending',M.statePending],['applying',M.stateApplying],['rolled_back',M.stateRolledBack,undefined,true],
    [undefined,M.stateUnknown],['active',M.stateError,'Profile transfer refused',true],
  ]) {
    const {$,state,bump}=await open([panel('kitchen','Kitchen',{...current(),state:prior})]);
    if(error)state.panels[0].convergence.error=error;
    state.read=async()=>({catalog_revision:2,active:active(),profiles:[active()],...(phase?{activation:{state:phase}}:{})});
    await bump();
    assert.equal(chipOf($,'Kitchen').textContent,chip,`${prior}/${phase}`);
    assert.equal(!!againOf($,'Kitchen'),!!again,`${prior}/${phase} Send again`);
  }
});

test('a panel that goes offline shows Offline at once, and an offline panel is never read',async()=>{
  const {$,state,hass,bump}=await open([panel('kitchen','Kitchen'),panel('study','Study')]);
  state.panels[0].online=false;
  state.panels.push({...panel('hall','Hall',{...current(),state:'applied'}),online:false});
  let release;
  state.read=async entry=>entry==='study'?new Promise(resolve=>{release=()=>resolve(healthy());}):assert.fail(`Unexpected read for ${entry}`);
  await bump();
  assert.equal(typeof release,'function','the other online panel is still being read');
  assert.equal(chipOf($,'Kitchen').textContent,M.offlineShort,'before the sweep finishes');
  release();await settle();
  for(const title of ['Kitchen','Hall'])assert.equal(chipOf($,title).textContent,M.offlineShort,title);
  assert.equal(chipOf($,'Study').textContent,M.stateUpToDate);
  assert.match($('#pr-panels-attention').textContent,/2 offline/);
  assert.equal(hass.ws.some(m=>m.action==='panel'&&m.entry_id==='hall'),false);
});

test('a refused assignment write leaves the row menu on the stored assignment',async()=>{
  const {$,hass,state}=await open([panel('kitchen','Kitchen')],[{scope:'panel',target:'kitchen',key:custom.key}]);
  state.assign=()=>{throw Object.assign(Error('Storage is read-only.'),{code:'profile_unavailable'});};
  const menu=menuOf($,'Kitchen');
  menu.value='';$('#pr-panels').fire('change',{target:menu});await settle();
  assert.deepEqual(hass.ws.filter(m=>m.action==='assign').map(m=>[m.scope,m.target,m.key]),[['panel','kitchen',null]]);
  assert.equal(menuOf($,'Kitchen').value,custom.key,'the menu goes back to what is stored');
  assert.match($('#pr-status').textContent,/read-only/);
  // An accepted write moves the menu to the newly stored value.
  state.assign=null;
  menuOf($,'Kitchen').value=supplied.key;$('#pr-panels').fire('change',{target:menuOf($,'Kitchen')});await settle();
  assert.equal(menuOf($,'Kitchen').value,supplied.key);
});

test('a row menu pick of the profile open as an unsaved draft still ends on the stored assignment',async()=>{
  const {$,hass,state}=await open([panel('kitchen','Kitchen')]);
  $('#pr-library').value=supplied.key;$('#pr-library').fire('change');await settle();
  $('#pr-fork').fire('click');await settle();     // the editor holds an unsaved copy of the supplied profile
  const menu=menuOf($,'Kitchen');
  menu.value=supplied.key;$('#pr-panels').fire('change',{target:menu});await settle();
  const stored=state.assignments.find(a=>a.scope==='panel'&&a.target==='kitchen')?.key??'';
  assert.equal(menuOf($,'Kitchen').value,stored,`menu shows ${menuOf($,'Kitchen').value}; stored is "${stored}"; assign sent: ${hass.ws.some(m=>m.action==='assign')}`);
});
