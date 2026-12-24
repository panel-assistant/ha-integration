// Reads of one panel's catalogue overlap and answer late; these pin which answer the Profiles tab keeps and when it asks again.
import test from 'node:test';
import assert from 'node:assert/strict';
import { mount as mountSidebar, fakeHass, tick, row } from './fixtures/sidebar-harness.mjs';
import { ENGLISH_MESSAGES } from '../src/frontend-localization.mjs';
const M=ENGLISH_MESSAGES.profiles;

const mounted=[];
const mount=async(...args)=>{const view=await mountSidebar(...args);mounted.push(view.panel);return view;};
test.afterEach(()=>{for(const s of mounted.splice(0)){s.isConnected=false;s.disconnectedCallback();}});
const profile=(id,letter)=>({key:`stock:${id}:${letter}`,ref:{id,revision:letter.repeat(64)},display_name:id,content_version:'1.0',source:'stock',yaml:`schema: 2\nid: ${id}\n`});
const used=profile('Fleet hardware','b'),other=profile('Other hardware','c');
const summary=(p)=>({ref:p.ref,display_name:p.display_name,origin:'bundled',compatible:true,matches_this_device:true});
const catalog=(active,rev=1)=>({catalog_revision:rev,active,profiles:[active],activation:{state:'active'}});
const panel=(entry_id,title,online=true)=>({entry_id,title,online});
const text=node=>[node.textContent,...node.children.map(text)].join(' ');
const settle=async()=>{for(let n=0;n<8;n++)await tick();};
const deferred=()=>{let resolve;const promise=new Promise(r=>{resolve=r;});return {promise,resolve};};
const asked=(hass,action)=>hass.ws.filter(m=>m.type==='panel_assistant/profiles'&&m.action===action).map(m=>m.entry_id??null);
function fixture(panels){
  const hass=fakeHass({panels:panels.map(p=>({...row(p.entry_id,p.online?'reachable':'unreachable',p.title),catalog:0}))});
  const state={profiles:[used,other],panels,listGate:null,read:async()=>catalog(summary(used)),desired:async()=>({state:'unassigned',generation:1})};
  hass.handlers['panel_assistant/profiles']=async m=>{
    if(m.action==='list'){const snap=state.panels;if(state.listGate)await state.listGate;return {profiles:state.profiles,panels:state.panels,assignments:[],generation:1};}
    if(m.action==='get')return {profile:state.profiles.find(p=>p.key===m.key),generation:1};
    if(m.action==='panel')return {catalog:await state.read(m.entry_id)};
    if(m.action==='desired')return state.desired(m.entry_id);
    if(m.action==='schema')return {fields:[]};
    if(m.action==='report')return {facts:null};
    throw Error(`Unexpected: ${m.action}`);
  };
  return {hass,state};
}

test('a panel read while it came back online is read again in its new online period',async()=>{
  const {hass,state}=fixture([panel('kitchen','Kitchen'),panel('hall','Hall',false)]);
  const {$}=await mount(hass,false,'/all/profiles');await settle();
  $('#pr-target').value='hall';$('#pr-target').fire('change');await settle();
  const gate=deferred();state.listGate=gate.promise;
  state.panels=[panel('kitchen','Kitchen'),panel('hall','Hall')];
  await hass.push([{...row('kitchen','reachable','Kitchen'),catalog:0},{...row('hall','reachable','Hall'),catalog:1}]);
  $('#pr-inspect').fire('click');await settle();       // hall answers: read began in the old online period
  state.listGate=null;gate.resolve();await settle();
  hass.ws.length=0;await hass.push();await settle();     // later pushes do not help either
  // An unassigned panel's chip says Running only for a current observation.
  const hall=$('#pr-panels').children.map(text).find(r=>r.includes('Hall'));
  assert.ok(hall?.includes(M.stateRunning),`Hall online, read at its revision, yet shown as: ${hall}; later panel reads: ${JSON.stringify(asked(hass,'panel'))}`);
});

test('an older Inspect answer arriving last does not replace the newer catalogue the tools use',async()=>{
  const {hass,state}=fixture([panel('kitchen','Kitchen')]);
  const {$}=await mount(hass,false,'/all/profiles');await settle();
  const older=deferred();let n=0;
  state.read=()=>++n===1?older.promise:Promise.resolve(catalog(summary(other),2));
  state.desired=async()=>({state:'unassigned',generation:1,catalog:catalog(summary(other),2)});
  $('#pr-inspect').fire('click');await settle();          // #inspect(kitchen) waits
  await hass.push([{...row('kitchen','reachable','Kitchen'),catalog:1}]);await settle(); // refresh -> readDesired lands rev 2
  older.resolve(catalog(summary(used),1));await settle();  // the earlier read answers last
  const installed=text($('#pr-installed'));
  assert.ok(installed.includes('Other hardware')&&!installed.includes('Fleet hardware'),`tools catalogue went back to the older answer: ${installed}`);
});

test('a panel whose read fails is tried once more, then not again until its revision or online period moves',async()=>{
  const {hass,state}=fixture([panel('kitchen','Kitchen'),panel('office','Office')]);
  state.read=async id=>{if(id==='office')throw Error('unsupported');return catalog(summary(used));};
  await mount(hass,false,'/all/profiles');await settle();
  hass.ws.length=0;for(let n=0;n<3;n++){await hass.push();await settle();}
  assert.deepEqual(asked(hass,'panel'),['office'],'one retry on the next push, then nothing while no catalogue moves');
});

test('a panel whose read failed once is read on the next push and counts as current when it answers',async()=>{
  const {hass,state}=fixture([panel('kitchen','Kitchen'),panel('office','Office')]);
  let busy=true;const read=state.read;
  state.read=async id=>{if(id==='office'&&busy)throw Error('busy');return read(id);};
  await mount(hass,false,'/all/profiles');await settle();
  busy=false;hass.ws.length=0;
  await hass.push();await settle();
  assert.deepEqual(asked(hass,'panel'),['office']);
  hass.ws.length=0;await hass.push();await settle();
  assert.deepEqual(asked(hass,'panel'),[],'answered: no further reads');
});

test('a failed first read says so, and a read after reconnecting shows as reading until it answers',async()=>{
  const {hass,state}=fixture([panel('kitchen','Kitchen')]);
  const shows=message=>text($('#pr-installed')).includes(message.replace('{panel}','Kitchen'));
  const first=deferred();state.read=()=>first.promise;
  const {$}=await mount(hass,false,'/all/profiles');await settle();
  assert.ok(shows(M.installedReading),'the first read is still running');
  first.resolve(null);await settle();
  assert.ok(shows(M.installedNotRead),'the read failed');
  state.panels=[panel('kitchen','Kitchen',false)];
  await hass.push([{...row('kitchen','unreachable','Kitchen'),catalog:0}]);await settle();
  const second=deferred();state.read=()=>second.promise;
  state.panels=[panel('kitchen','Kitchen')];
  await hass.push([{...row('kitchen','reachable','Kitchen'),catalog:0}]);await settle();
  assert.ok(shows(M.installedReading),'the new read is still running');
  second.resolve(catalog(summary(used)));await settle();
  assert.ok(shows('Fleet hardware'));
});
