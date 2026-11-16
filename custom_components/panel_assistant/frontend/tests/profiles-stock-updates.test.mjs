import test from 'node:test';
import assert from 'node:assert/strict';
import { mount, fakeHass, tick } from './fixtures/sidebar-harness.mjs';

const ref=letter=>({id:'generic',revision:letter.repeat(64)});
const supplied={key:'stock:generic:a',ref:ref('a'),profile_id:'stock:generic',source:'stock',is_head:true,display_name:'Generic supplied profile',content_version:'1.0',yaml:'schema: 2\nid: generic\n'};
const current=(source='supplied')=>({source,state:'current',desired_ref:supplied.ref,applied_ref:supplied.ref});
const panel=(entry_id,title,convergence=current())=>({entry_id,title,online:true,convergence});
const active=()=>({ref:supplied.ref,display_name:supplied.display_name,origin:'bundled',compatible:true,matches_this_device:true});
const text=node=>[node.textContent,...node.children.map(text)].join(' ');
const settle=async()=>{for(let n=0;n<5;n++)await tick();};
const mounted=[];
test.afterEach(()=>{for(const sidebar of mounted.splice(0)){sidebar.isConnected=false;sidebar.disconnectedCallback();}});

async function open(panels=[panel('kitchen','Kitchen'),panel('hall','Hall')]) {
  const hass=fakeHass();
  const state={panels,profiles:[supplied],assignments:[],read:async()=>({catalog_revision:1,active:active(),profiles:[active()],activation:{state:'active'}})};
  hass.handlers['panel_assistant/profiles']=async message=>{
    if(message.action==='list')return {...state,generation:1};
    if(message.action==='get')return {profile:state.profiles.find(p=>p.key===message.key),generation:1};
    if(message.action==='panel')return {catalog:await state.read(message.entry_id)};
    if(message.action==='desired')return {state:'assigned',source:state.panels[0].convergence.source,profile:supplied,assignment:{scope:'supplied',key:supplied.key,target:'generic'},convergence:state.panels[0].convergence,generation:1};
    if(message.action==='schema')return {fields:[]};
    throw Error(`Unexpected mutation: ${message.action}`);
  };
  const view=await mount(hass,false,'/all/profiles');mounted.push(view.panel);await settle();
  return {...view,hass,state};
}

test('supplied automatic defaults show fleet enrollment, target names and actual reported profiles without manual assignments',async()=>{
  const {$,hass}=await open();
  const rows=$('#pr-following').children.map(text);
  assert.equal(rows.length,2);
  assert.ok(rows.every(row=>row.includes(supplied.display_name)&&row.includes('aaaaaaaa')),'each row names the supplied target and native reported revision');
  assert.ok(rows.every(row=>row.includes('Up to date')&&row.includes('Supplied profile automatically')));
  assert.match(text($('#pr-updates-summary')),/2 of 2 panels enrolled/);
  assert.equal(hass.ws.some(m=>!['list','get','panel','desired','schema'].includes(m.action)),false);
});

test('selected usage combines fresh exact reporting and following into one row per panel, while stale observations stay separate',async()=>{
  const {$,state}=await open();
  let rows=$('#pr-usage').children.map(text);
  assert.equal(rows.length,2);
  for(const title of ['Kitchen','Hall']) {
    const matches=rows.filter(row=>row.includes(title));
    assert.equal(matches.length,1,`${title} has one usage row`);
    assert.match(matches[0],/Reported profile: generic @ aaaaaaaa/);
    assert.match(matches[0],/Following this profile: Up to date/);
  }
  state.panels[0].online=false;
  $('#pr-reload').fire('click');await settle();
  rows=$('#pr-usage').children.map(text);
  const kitchen=rows.filter(row=>row.includes('Kitchen'));
  assert.equal(kitchen.length,2,'an offline previous report must remain distinct from the current update policy');
  assert.ok(kitchen.some(row=>row.includes('Last observed profile')));
  assert.ok(kitchen.some(row=>row.includes('Following this profile')&&row.includes('Waiting for panel to reconnect')));
});

test('matching native supplied bytes do not claim enrollment without a backend update policy',async()=>{
  const {$}=await open([panel('kitchen','Kitchen',{state:'unassigned',desired_ref:null,applied_ref:null})]);
  assert.match(text($('#pr-following')),/Not enrolled/);
  assert.match(text($('#pr-following')),/Reported profile: Generic supplied profile/);
  assert.doesNotMatch(text($('#pr-following')),/Up to date|Kitchen: Applied/);
  assert.match(text($('#pr-updates-summary')),/0 of 1 panels enrolled/);
});

test('offline supplied followers retain explicitly last observed profiles while unread panels stay unknown',async()=>{
  const {$,state,hass}=await open([panel('kitchen','Kitchen')]);
  state.panels[0].online=false;
  state.panels.push({...panel('hall','Hall'),online:false});
  $('#pr-reload').fire('click');await settle();
  const rows=$('#pr-following').children.map(text);
  assert.match(rows[0],/Kitchen: Waiting for panel to reconnect/);
  assert.match(rows[0],/Last observed profile/);
  assert.match(rows[1],/Hall: Waiting for panel to reconnect/);
  assert.match(rows[1],/Running profile not confirmed/);
  assert.doesNotMatch(rows.join(' '),/Up to date/);
  assert.match(text($('#pr-updates-summary')),/2 of 2 panels enrolled.*2 waiting/);
  assert.equal(hass.ws.some(m=>m.action==='panel'&&m.entry_id==='hall'),false);
});

test('an unsupported supplied follower shows its update target and app requirement rather than an empty card',async()=>{
  const {$}=await open([panel('kitchen','Kitchen',{...current(),state:'unsupported'})]);
  assert.match(text($('#pr-following')),/Panel app update required/);
  assert.match(text($('#pr-following')),/Generic supplied profile/);
  assert.match(text($('#pr-updates-summary')),/1 of 1 panels enrolled.*1 need attention/);
});

test('fresh native disagreement invalidates a stale current confirmation and distinguishes an explicit policy',async()=>{
  const {$,state}=await open([panel('kitchen','Kitchen',current('panel'))]);
  state.read=async()=>({catalog_revision:2,active:{...active(),ref:ref('b'),display_name:'Different running profile'},profiles:[active()],activation:{state:'active'}});
  $('#pr-reload').fire('click');await settle();
  const rows=text($('#pr-following'));
  assert.match(rows,/Waiting for automatic profile update/);
  assert.match(rows,/Per-panel override/);
  assert.match(rows,/Update target: Generic supplied profile/);
  assert.match(rows,/Reported profile: Different running profile/);
  assert.doesNotMatch(rows,/Up to date|Kitchen: Applied/);
  assert.match(text($('#pr-updates-summary')),/1 waiting/);
});

test('a fresh catalogue without an active profile cannot retain an earlier current confirmation',async()=>{
  const {$,state}=await open([panel('kitchen','Kitchen')]);
  state.read=async()=>({catalog_revision:2,active:null,profiles:[active()]});
  $('#pr-reload').fire('click');await settle();
  assert.match(text($('#pr-following')),/Kitchen: Not confirmed/);
  assert.match(text($('#pr-following')),/Running profile not confirmed/);
  assert.doesNotMatch(text($('#pr-following')),/Up to date/);
  assert.match(text($('#pr-updates-summary')),/1 waiting/);
});

test('fresh activation phases supersede older current or applied confirmations even when bytes still match',async()=>{
  for(const prior of ['current','applied'])for(const [phase,label] of [['pending','Waiting for automatic profile update'],['applying','Applying profile'],['rolled_back','Profile rolled back'],[undefined,'Not confirmed']]) {
    const {$,state}=await open([panel('kitchen','Kitchen',{...current(),state:prior})]);
    state.read=async()=>({catalog_revision:2,active:active(),profiles:[active()],...(phase?{activation:{state:phase}}:{})});
    $('#pr-reload').fire('click');await settle();
    const rows=text($('#pr-following'));
    assert.ok(rows.includes(`Kitchen: ${label}`),`${prior}/${phase}: ${rows}`);
    assert.doesNotMatch(rows,/Kitchen: Up to date|Kitchen: Applied/);
  }
});
