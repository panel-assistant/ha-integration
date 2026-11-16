// A late Inspect answer and a transient read failure: what the Profiles tab shows and when it reads again.
import test from 'node:test';
import assert from 'node:assert/strict';
import { mount as mountSidebar, fakeHass, tick, row } from './fixtures/sidebar-harness.mjs';
const mounted=[];
const mount=async(...a)=>{const v=await mountSidebar(...a);mounted.push(v.panel);return v;};
test.afterEach(()=>{for(const s of mounted.splice(0)){s.isConnected=false;s.disconnectedCallback();}});
const profile=(id,l)=>({key:`stock:${id}:${l}`,ref:{id,revision:l.repeat(64)},display_name:id,content_version:'1.0',source:'stock',yaml:`schema: 2\nid: ${id}\n`});
const used=profile('Fleet hardware','b'),other=profile('Other hardware','c');
const summary=p=>({ref:p.ref,display_name:p.display_name,origin:'bundled',compatible:true,matches_this_device:true});
const catalog=(active,rev=1,state='active')=>({catalog_revision:rev,active,profiles:[active],activation:{state}});
const panel=(entry_id,title,online=true)=>({entry_id,title,online});
const text=n=>[n.textContent,...n.children.map(text)].join(' ');
const settle=async()=>{for(let n=0;n<8;n++)await tick();};
const deferred=()=>{let resolve;const promise=new Promise(r=>{resolve=r;});return {promise,resolve};};
function fixture(panels){
  const hass=fakeHass({panels:panels.map(p=>({...row(p.entry_id,'reachable',p.title),catalog:0}))});
  const state={profiles:[used,other],panels,read:async()=>catalog(summary(used))};
  hass.handlers['panel_assistant/profiles']=async m=>{
    if(m.action==='list')return {profiles:state.profiles,panels:state.panels,assignments:[],generation:1};
    if(m.action==='get')return {profile:state.profiles.find(p=>p.key===m.key),generation:1};
    if(m.action==='panel')return {catalog:await state.read(m.entry_id)};
    if(m.action==='desired')return {state:'unassigned',generation:1,catalog:await state.read(m.entry_id)};
    if(m.action==='schema')return {fields:[]};
    throw Error(`Unexpected: ${m.action}`);
  };
  return {hass,state};
}
test('an Inspect answer older than a newer read shows the newer catalogue under Refreshed',async()=>{
  const {hass,state}=fixture([panel('kitchen','Kitchen')]);
  const {$}=await mount(hass,false,'/all/profiles');await settle();
  state.read=async()=>catalog(summary(used),1,'pending');
  $('#pr-inspect').fire('click');await settle();
  assert.match($('#pr-detail').textContent,/pending/);
  const older=deferred();let n=0;
  state.read=()=>++n===1?older.promise:Promise.resolve(catalog(summary(other),2,'active'));
  $('#pr-inspect').fire('click');await settle();
  await hass.push([{...row('kitchen','reachable','Kitchen'),catalog:1}]);await settle();
  older.resolve(catalog(summary(used),1,'pending'));await settle();
  const opts=$('#pr-panel-profile').children.map(o=>o.textContent);
  assert.doesNotMatch($('#pr-detail').textContent,/pending/,`detail still shows the first inspection while tools show ${JSON.stringify(opts)}: ${$('#pr-detail').textContent}`);
});
test('a panel recovering from a transient read failure is read again on the next push',async()=>{
  const {hass,state}=fixture([panel('kitchen','Kitchen'),panel('office','Office')]);
  let fail=true;state.read=async id=>{if(id==='office'&&fail)throw Error('timed out');return catalog(summary(used));};
  const {$}=await mount(hass,false,'/all/profiles');await settle();
  fail=false;hass.ws.length=0;await hass.push();await settle();
  assert.ok(hass.ws.some(m=>m.action==='panel'&&m.entry_id==='office'),`office not re-read; fleet note: ${text($('#pr-fleet-note'))}`);
});
