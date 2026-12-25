import test from 'node:test';
import assert from 'node:assert/strict';
import { mount, fakeHass, tick } from './fixtures/sidebar-harness.mjs';
import { ENGLISH_MESSAGES } from '../src/frontend-localization.mjs';

const M=ENGLISH_MESSAGES.profiles;
const ref={id:'panel',revision:'a'.repeat(64)};
const profile={key:'opaque-library-key',ref,display_name:'Assigned hardware',content_version:'1.0',source:'stock',yaml:'schema: 2\nid: panel\n'};
const native={catalog_revision:7,profiles:[],selection:{mode:'auto'},active:{ref:{id:'native-active',revision:'b'.repeat(64)},display_name:'Native active'},activation:{state:'pending'}};
const matching={...native,profiles:[{ref,origin:'bundled',compatible:true,matches_this_device:true}]};
const calls=hass=>hass.ws.filter(m=>m.type==='panel_assistant/profiles');
const writes=hass=>calls(hass).filter(m=>['assign','reconcile','deliver','activate','preview','capture','save','delete'].includes(m.action));
const click=($,id)=>$(`#pr-${id}`).fire('click');
const settle=async()=>{for(let n=0;n<4;n++)await tick();};
const all=el=>[el,...(el.children??[]).filter(c=>typeof c==='object').flatMap(all)];
const text=el=>all(el).map(child=>child.textContent).filter(Boolean).join(' ');
const rowOf=($,title)=>$('#pr-panels').children.find(r=>all(r)[1]?.textContent===title)??assert.fail(`no row for ${title}`);
const menuOf=($,title)=>all(rowOf($,title)).find(n=>n.tagName==='select');
const chipOf=($,title)=>all(rowOf($,title)).find(n=>String(n.className).startsWith('pr-chip'));
const againOf=($,title)=>all(rowOf($,title)).find(n=>n.tagName==='button');
// What a person does in a panel's row: choose in its menu ('' is automatic).
const pick=async($,title,key)=>{const menu=menuOf($,title);menu.value=key;$('#pr-panels').fire('change',{target:menu});await settle();};
function fixture(overrides={}) {
  const hass=fakeHass();
  const state={generation:11,writable:true,storage_status:'ready',profiles:[profile],panels:[{entry_id:'one',title:'Kitchen',online:true},{entry_id:'two',title:'Hall',online:false}],assignments:[],recovery:[],...overrides};
  const results={};
  hass.handlers['panel_assistant/profiles']=async m=>{
    if(results[m.action])return results[m.action](m);
    if(m.action==='list')return {...state};
    if(m.action==='get')return {generation:state.generation,profile:state.profiles.find(p=>p.key===m.key)??profile};
    if(m.action==='panel')return {catalog:native};
    if(m.action==='report')return {facts:null};
    if(m.action==='desired')return {generation:state.generation,state:'assigned',profile,assignment:{scope:'panel',target:m.entry_id,key:profile.key},catalog:native};
    if(m.action==='assign') {state.generation++;state.assignments=state.assignments.filter(a=>a.scope!==m.scope||a.target!==m.target);if(m.key!==null)state.assignments.push({scope:m.scope,target:m.target,key:m.key});return {...state};}
    throw Error(`Unexpected profile action: ${m.action}`);
  };
  return {hass,state,results};
}
async function open(f) {const mounted=await mount(f.hass,false,'/all/profiles');await settle();return mounted;}
async function chooseLibrary($,key=profile.key) {$('#pr-library').value=key;$('#pr-library').fire('change');await settle();}

test('a sole matching type offers a shared default for that type, assigning only when pressed, and can stop it',async()=>{
  const f=fixture();
  f.results.desired=()=>({generation:f.state.generation,state:'unassigned',candidates:[],catalog:matching});
  const {$}=await open(f);
  await chooseLibrary($);
  assert.equal($('#pr-assign-type').textContent,'Use for every Assigned hardware');
  assert.equal($('#pr-assign-type').disabled,false);
  assert.deepEqual(writes(f.hass),[],'offering the type stores nothing');
  // Home Assistant resolves Kitchen to the new default; the row names what it resolved, not a guess.
  f.state.panels[0].default={state:'assigned',scope:'type',target:'panel',key:profile.key};
  click($,'assign-type');await settle();
  assert.deepEqual(calls(f.hass).find(m=>m.action==='assign'),{type:'panel_assistant/profiles',action:'assign',scope:'type',target:'panel',key:profile.key,expected_generation:11});
  assert.equal($('#pr-assign-type').textContent,'Stop using for every Assigned hardware');
  assert.match(all(menuOf($,'Kitchen'))[1].textContent,/Assigned hardware · every Assigned hardware/,'the automatic choice names the type default');
  click($,'assign-type');await settle();
  assert.deepEqual(calls(f.hass).filter(m=>m.action==='assign').map(m=>[m.scope,m.target,m.key,m.expected_generation]),[['type','panel',profile.key,11],['type','panel',null,12]]);
  assert.equal(calls(f.hass).some(m=>['deliver','activate','reconcile'].includes(m.action)),false);
});

test('a custom profile that kept a supplied id is not assumed to match that hardware: the owner picks it explicitly',async()=>{
  const generic={...profile,key:'generic-key',ref:{id:'generic',revision:'9'.repeat(64)},display_name:'Generic panel'};
  const custom={...generic,key:'custom-generic',source:'custom',is_head:true,profile_id:'mine',ref:{id:'generic',revision:'8'.repeat(64)},display_name:'My generic'};
  const f=fixture({profiles:[profile,generic,custom]});
  const {$}=await open(f);
  await chooseLibrary($,custom.key);
  assert.equal($('#pr-type-pick').hidden,false,'its match rules may differ from the supplied profile it came from');
  assert.equal($('#pr-assign-type').disabled,true);
  click($,'assign-type');await settle();
  assert.deepEqual(writes(f.hass),[]);
  $('#pr-type').value='generic';$('#pr-type').fire('change');
  assert.equal($('#pr-assign-type').textContent,'Use for every Generic panel');
  click($,'assign-type');await settle();
  assert.deepEqual(calls(f.hass).filter(m=>m.action==='assign').map(m=>[m.scope,m.target,m.key]),[['type','generic',custom.key]]);
  // A supplied profile is for its own hardware only while it is in the library.
  await chooseLibrary($,generic.key);
  assert.equal($('#pr-assign-type').textContent,'Use for every Generic panel');
  f.state.profiles=[profile,custom];f.state.generation++;
  await f.hass.notice('profiles');await settle();
  assert.equal($('#pr-assign-type').disabled,true);
});
test('a panel override set by Try on and cleared from its row returns the panel to the shared type default',async()=>{
  const custom={...profile,key:'custom-key',source:'custom',display_name:'Individual hardware',ref:{id:'individual',revision:'d'.repeat(64)}};
  const f=fixture({profiles:[profile,custom],assignments:[{scope:'type',target:'panel',key:profile.key}],
    panels:[{entry_id:'one',title:'Kitchen',online:true,default:{state:'assigned',scope:'type',target:'panel',key:profile.key}},{entry_id:'two',title:'Hall',online:false}]});
  f.results.desired=()=>({generation:f.state.generation,state:'assigned',catalog:matching});
  const {$}=await open(f);
  assert.equal(menuOf($,'Kitchen').value,'');
  assert.match(all(menuOf($,'Kitchen'))[1].textContent,/every Assigned hardware/);
  await chooseLibrary($,custom.key);
  assert.deepEqual(writes(f.hass),[],'choosing a profile to edit creates no override');
  assert.equal($('#pr-assign-panel').textContent,'Try on Kitchen');
  click($,'assign-panel');await settle();
  assert.equal(menuOf($,'Kitchen').value,custom.key);
  await pick($,'Kitchen','');
  assert.equal(menuOf($,'Kitchen').value,'');
  assert.deepEqual(calls(f.hass).filter(m=>m.action==='assign').map(m=>[m.scope,m.target,m.key]),[['panel','one',custom.key],['panel','one',null]]);
  assert.equal(calls(f.hass).some(m=>['reconcile','deliver','activate'].includes(m.action)),false);
});

test('a supplied profile is for its own hardware whatever the Check panel reports, and an offline override stays stored without a fresh claim',async()=>{
  const other={...profile,key:'stock:other',ref:{id:'other',revision:'c'.repeat(64)},display_name:'Other hardware'};
  const f=fixture({profiles:[profile,other],assignments:[{scope:'panel',target:'two',key:profile.key}]});
  f.results.desired=()=>({generation:11,state:'ambiguous',types:['panel','other'],candidates:[],catalog:{...native,profiles:[{ref,origin:'bundled',compatible:true,matches_this_device:true},{ref:other.ref,origin:'bundled',compatible:true,matches_this_device:true}]}});
  const {$}=await open(f);
  await chooseLibrary($,other.key);
  assert.equal($('#pr-assign-type').textContent,'Use for every Other hardware');
  assert.equal($('#pr-type-pick').hidden,true);
  assert.equal(menuOf($,'Hall').value,profile.key,'the stored override is shown');
  assert.equal(chipOf($,'Hall').textContent,M.offlineShort,'an offline panel claims nothing about what runs');
  click($,'assign-type');await settle();
  assert.deepEqual(calls(f.hass).filter(m=>m.action==='assign').map(m=>[m.scope,m.target,m.key]),[['type','other',other.key]]);
});
test('unreadable central storage is visible and refuses mutations while supplied YAML remains readable',async()=>{
  const f=fixture({writable:false,storage_status:'unreadable'});
  const local={...native,profiles:[{ref:{id:'local',revision:'e'.repeat(64)},display_name:'Local',origin:'imported',active:true}]};
  f.results.panel=()=>({catalog:local});
  f.results.desired=()=>({generation:11,state:'unassigned',catalog:local});
  const {$}=await open(f);
  assert.equal($('#pr-storage').textContent,M.storageUnreadable);
  assert.equal($('#pr-storage').hidden,false);
  await chooseLibrary($);
  assert.equal($('#pr-yaml').value,profile.yaml);
  click($,'fork');
  $('#pr-yaml').value='local unsaved draft';$('#pr-yaml').fire('input');
  for(const id of ['save','assign-panel','assign-type']) {assert.equal($(`#pr-${id}`).disabled,true,id);click($,id);}
  assert.equal(menuOf($,'Kitchen').disabled,true,'row menu');
  const capture=all($('#pr-installed')).find(n=>n.tagName==='button');
  assert.equal(capture?.disabled,true,'Copy to library');
  await pick($,'Kitchen',profile.key);
  $('#pr-installed').fire('click',{target:capture});await settle();
  assert.deepEqual(writes(f.hass),[]);
  assert.equal($('#pr-yaml').value,'local unsaved draft');
});

test('a row menu stores and clears exact panel keys with the returned generation, also for an offline panel',async()=>{
  const f=fixture();
  f.results.desired=()=>({generation:f.state.generation,state:'unassigned',catalog:matching});
  const {$}=await open(f);
  await pick($,'Hall',profile.key);
  await pick($,'Hall','');
  await chooseLibrary($);
  click($,'assign-type');await settle();click($,'assign-type');await settle();
  assert.deepEqual(calls(f.hass).filter(m=>m.action==='assign'),[
    {type:'panel_assistant/profiles',action:'assign',scope:'panel',target:'two',key:profile.key,expected_generation:11},
    {type:'panel_assistant/profiles',action:'assign',scope:'panel',target:'two',key:null,expected_generation:12},
    {type:'panel_assistant/profiles',action:'assign',scope:'type',target:'panel',key:profile.key,expected_generation:13},
    {type:'panel_assistant/profiles',action:'assign',scope:'type',target:'panel',key:null,expected_generation:14},
  ]);
  assert.equal(calls(f.hass).some(m=>['deliver','activate','reconcile'].includes(m.action)),false);
});

test('a stored assignment stays separate from native activation and survives an unavailable observation',async()=>{
  const f=fixture({assignments:[{scope:'panel',target:'one',key:profile.key}]});const {$}=await open(f);
  click($,'inspect');await settle();
  assert.equal(menuOf($,'Kitchen').value,profile.key);
  assert.match($('#pr-detail').textContent,/Native active/);
  assert.match($('#pr-detail').textContent,/pending/);
  assert.notEqual(chipOf($,'Kitchen').textContent,M.stateUpToDate,'a stored choice is not proof of what runs');
  f.results.desired=()=>{throw Object.assign(Error('The panel cannot be reached now.'),{code:'profile_unavailable'});};
  click($,'inspect');await settle();
  assert.equal(menuOf($,'Kitchen').value,profile.key);
  assert.notEqual(chipOf($,'Kitchen').textContent,M.stateUpToDate);
});

test('Send again reconciles exactly that panel once, shows each result, and never retries',async()=>{
  const refused={state:'refused',desired_ref:ref,applied_ref:native.active.ref};
  const f=fixture({panels:[{entry_id:'one',title:'Kitchen',online:true,convergence:refused},{entry_id:'two',title:'Hall',online:false,convergence:refused}]});
  const {$}=await open(f);
  assert.equal(againOf($,'Hall'),undefined,'an offline panel updates when it reconnects; nothing to send');
  f.results.reconcile=()=>({generation:12,results:[{entry_id:'one',state:'delivered',ref,assignment_changed:true,outcome:'applied'}]});
  const again=againOf($,'Kitchen');
  assert.equal(again.textContent,M.sendAgain);
  $('#pr-panels').fire('click',{target:again});await settle();
  assert.deepEqual(calls(f.hass).filter(m=>m.action==='reconcile'),[{type:'panel_assistant/profiles',action:'reconcile',entry_ids:['one'],expected_generation:11}]);
  assert.match($('#pr-detail').textContent,/Kitchen/);assert.match($('#pr-detail').textContent,/delivered/);
  assert.match($('#pr-detail').textContent,/assignment_changed/);
  assert.match($('#pr-detail').textContent,new RegExp(ref.revision));
  f.hass.connection.listeners.get('ready')?.();await settle();
  assert.equal(calls(f.hass).filter(m=>m.action==='reconcile').length,1);
  assert.equal(calls(f.hass).some(m=>m.action==='activate'),false);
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

test('an ambiguous assignment shows as needing attention without inventing a default',async()=>{
  const f=fixture({panels:[{entry_id:'one',title:'Kitchen',online:true,convergence:{state:'ambiguous'}}]});
  f.results.desired=()=>({generation:11,state:'ambiguous',candidates:[{scope:'type',target:'panel',key:'first-candidate'},{scope:'type',target:'other',key:'second-candidate'}],catalog:native});
  const {$}=await open(f);
  assert.equal(chipOf($,'Kitchen').textContent,M.stateAmbiguous);
  assert.equal(chipOf($,'Kitchen').className,'pr-chip bad');
  assert.equal(menuOf($,'Kitchen').value,'');
  assert.match($('#pr-panels-attention').textContent,/1 need attention/);
  assert.deepEqual(writes(f.hass),[]);
});

test('individual profile and desired reads cannot advance the CAS token beyond the displayed library snapshot',async t=>{
  for(const read of ['get','desired'])await t.test(read,async()=>{
    const f=fixture({generation:1,assignments:[{scope:'panel',target:'one',key:profile.key}]});
    let listed=0,conflicted=false;
    f.results.list=()=>{listed++;return {...f.state,generation:conflicted?2:1};};
    f.results.get=()=>({generation:1,profile});
    const desired={state:'assigned',profile,assignment:{scope:'panel',target:'one',key:profile.key},catalog:native};
    f.results.desired=()=>({generation:1,...desired});
    f.results.assign=m=>{
      if(m.expected_generation!==2){conflicted=true;throw Object.assign(Error('The library changed. Refresh it before saving again.'),{code:'profile_conflict'});}
      return {...f.state,generation:3,assignments:[]};
    };
    const {$}=await open(f);
    const initialLists=listed;
    if(read==='get'){f.results.get=()=>({generation:2,profile});await chooseLibrary($);}
    if(read==='desired'){f.results.desired=()=>({generation:2,...desired});click($,'inspect');await settle();}
    $('#pr-yaml').value='retain my local draft';$('#pr-yaml').fire('input');
    await pick($,'Kitchen','');
    const first=calls(f.hass).find(m=>m.action==='assign');
    assert.equal(first.expected_generation,1,'write is guarded by the displayed full-library snapshot');
    assert.equal($('#pr-yaml').value,'retain my local draft');
    assert.equal(listed,initialLists+1,'conflict refreshes the full library');
    assert.equal(calls(f.hass).filter(m=>m.action==='assign').length,1,'conflict never replays the intended clear');
    assert.equal(menuOf($,'Kitchen').value,profile.key,'the refused clear leaves the stored override shown');
    await pick($,'Kitchen','');
    assert.equal(calls(f.hass).filter(m=>m.action==='assign')[1].expected_generation,2,'administrator retry uses the refreshed snapshot');
  });
});

// A row's small note: what the panel reports it runs, kept apart from the saved choice in its menu.
const noteOf=($,title)=>all(rowOf($,title)).find(n=>n.className==='pr-pstate')?.children.flatMap(all).find(n=>n.tagName==='small')?.textContent??'';
test('the row menu offers supplied profiles for other hardware apart from the matching ones, only where the panel would take them',async()=>{
  const supplied=(id,letter,more={})=>({...profile,key:`stock:${id}`,ref:{id,revision:letter.repeat(64)},display_name:id,...more});
  const fits=supplied('fits','1'),other=supplied('other','2'),relays=supplied('relays','3',{own_board_only:true}),newer=supplied('newer','4'),old=supplied('old','5'),fitsNewer=supplied('fits-newer','6'),fitsOld=supplied('fits-old','7');
  const row=(p,more={})=>({ref:p.ref,origin:'bundled',compatible:true,matches_this_device:false,...more});
  const f=fixture({profiles:[fits,other,relays,newer,old,fitsNewer,fitsOld],panels:[{entry_id:'one',title:'Kitchen',online:true}]});
  const catalog={...native,profiles:[row(fits,{matches_this_device:true}),row(other),row(relays),
    row({ref:{...newer.ref,revision:'9'.repeat(64)}}),row(old,{compatible:false}),
    row({ref:{...fitsNewer.ref,revision:'8'.repeat(64)}},{matches_this_device:true}),row(fitsOld,{compatible:false,matches_this_device:true})]};
  f.results.panel=()=>({catalog});
  f.results.desired=()=>({generation:f.state.generation,state:'unassigned',candidates:[],catalog});
  const {$}=await open(f);
  const menu=menuOf($,'Kitchen'),group=all(menu).find(n=>n.tagName==='optgroup');
  assert.deepEqual(menu.children.filter(n=>n.tagName==='option').map(n=>n.value),['',fits.key]);
  assert.equal(group.label,M.groupOtherHardware);
  assert.deepEqual(group.children.map(n=>n.value),[other.key],'not one that fixes its relays, one the panel holds only in another version, or one its app cannot run');
  await pick($,'Kitchen',other.key);
  assert.deepEqual(calls(f.hass).filter(m=>m.action==='assign').map(m=>[m.scope,m.target,m.key]),[['panel','one',other.key]]);
  assert.equal(menuOf($,'Kitchen').value,other.key);
  // Saved, it is still not one of the matching ones.
  f.state.assignments=[{scope:'panel',target:'one',key:other.key}];
  const again=menuOf((await open(f)).$,'Kitchen');
  assert.deepEqual(again.children.filter(n=>n.tagName==='option').map(n=>n.value),['',fits.key]);
  assert.deepEqual(all(again).find(n=>n.tagName==='optgroup').children.map(n=>n.value),[other.key]);
  assert.equal(again.value,other.key);
});

test('an older version the panel kept is not offered beside a newer one for another board',async()=>{
  const kept={...profile,key:'stock:relays',ref:{id:'relays',revision:'1'.repeat(64)},display_name:'Relays',source:'stock',own_board_only:false};
  const row=(revision,matches_this_device)=>({ref:{id:'relays',revision:revision.repeat(64)},origin:'bundled',compatible:true,matches_this_device});
  const offered=async(rows,assignments=[])=>{
    const f=fixture({profiles:[kept],panels:[{entry_id:'one',title:'Kitchen',online:true}]});
    f.state.assignments=assignments;
    const catalog={...native,profiles:rows};
    f.results.panel=()=>({catalog});
    f.results.desired=()=>({generation:f.state.generation,state:'unassigned',candidates:[],catalog});
    const menu=menuOf((await open(f)).$,'Kitchen');
    return [menu.children.filter(n=>n.tagName==='option').map(n=>n.value),all(menu).find(n=>n.tagName==='optgroup')?.children.map(n=>n.value)??[]];
  };
  assert.deepEqual(await offered([row('1',false),row('2',false)]),[[''],[]]);
  assert.deepEqual(await offered([row('1',true),row('2',false)]),[[''],[]]);
  assert.deepEqual(await offered([row('1',true),row('2',true)]),[['',kept.key],[]],'an update of the panel\'s own profile keeps it');
  assert.deepEqual(await offered([row('1',false),row('2',false)],[{scope:'panel',target:'one',key:kept.key}]),[[''],[kept.key]],'one already saved stays, under its label');
});

test('an imported profile that matches does not bring in the supplied one that shares its id',async()=>{
  const stock={...profile,key:'stock:relays',ref:{id:'relays',revision:'1'.repeat(64)},display_name:'Relays',source:'stock',own_board_only:true};
  const f=fixture({profiles:[stock],panels:[{entry_id:'one',title:'Kitchen',online:true}]});
  const catalog={...native,profiles:[{ref:stock.ref,origin:'bundled',compatible:true,matches_this_device:false},
    {ref:{id:'relays',revision:'2'.repeat(64)},origin:'imported',compatible:true,matches_this_device:true}]};
  f.results.panel=()=>({catalog});
  f.results.desired=()=>({generation:f.state.generation,state:'unassigned',candidates:[],catalog});
  const {$}=await open(f);
  assert.deepEqual(all(menuOf($,'Kitchen')).filter(n=>n.tagName==='option').map(n=>n.value),['']);
});

const automaticOf=($,title)=>all(menuOf($,title)).find(n=>n.tagName==='option'&&n.value==='')?.textContent;
const running={ref,display_name:'Assigned hardware'};

test('a row not up to date names what the panel reports it runs, apart from its saved choice',async()=>{
  const f=fixture({assignments:[{scope:'panel',target:'one',key:profile.key},{scope:'panel',target:'two',key:profile.key}],
    panels:[{entry_id:'one',title:'Kitchen',online:true,convergence:{source:'panel',state:'pending',desired_ref:ref}},
      {entry_id:'two',title:'Hall',online:true,convergence:{source:'panel',state:'applied',desired_ref:ref,applied_ref:ref}}]});
  f.results.panel=m=>({catalog:m.entry_id==='two'?{...native,active:running,activation:{state:'active'}}:native});
  const {$}=await open(f);
  assert.equal(noteOf($,'Kitchen'),`Runs Native active · ${'b'.repeat(8)}`);
  assert.equal(menuOf($,'Kitchen').value,profile.key,'the menu keeps the saved choice');
  assert.equal(chipOf($,'Hall').textContent,M.stateUpToDate);
  assert.equal(noteOf($,'Hall'),'','an up-to-date row names nothing more');
  f.results.panel=()=>{throw Error('unavailable');};
  click($,'inspect');await settle();
  assert.equal(noteOf($,'Kitchen'),`Last seen running Native active · ${'b'.repeat(8)}`,'a stale observation is only last seen');
  assert.equal(menuOf($,'Kitchen').value,profile.key);
});

test('the automatic option names the default Home Assistant resolved for that panel, with its own type',async()=>{
  const supplied={...profile,key:'stock:native',ref:{id:'native-active',revision:'b'.repeat(64)},display_name:'Native active'};
  const alpha={...profile,key:'stock:alpha',ref:{id:'alpha',revision:'c'.repeat(64)},display_name:'Alpha hardware'};
  const beta={...profile,key:'stock:beta',ref:{id:'beta',revision:'d'.repeat(64)},display_name:'Beta hardware'};
  const shared={...profile,key:'custom:shared',source:'custom',display_name:'Shared screen'};
  // One shared profile is the default for both Alpha and Beta; a panel override on Kitchen is set aside.
  const assignments=[{scope:'type',target:'alpha',key:shared.key},{scope:'type',target:'beta',key:shared.key},{scope:'panel',target:'one',key:supplied.key}];
  const label=async def=>{
    const f=fixture({profiles:[profile,supplied,alpha,beta,shared],assignments,panels:[{entry_id:'one',title:'Kitchen',online:true,default:def}]});
    const {$}=await open(f);return automaticOf($,'Kitchen');
  };
  assert.equal(await label({state:'assigned',scope:'type',target:'beta',key:shared.key}),'Shared screen · every Beta hardware','the resolved type, not the first type sharing the profile');
  assert.equal(await label({state:'assigned',scope:'supplied',target:'native-active',key:supplied.key}),'Automatic · Native active','clearing the override follows the supplied profile');
  assert.equal(await label({state:'ambiguous'}),M.automatic);
  assert.equal(await label(undefined),M.automatic,'with nothing resolved, nothing is claimed');
});

test('a profile whose id names no supplied profile needs the owner to pick its hardware, and that pick stays with that profile',async()=>{
  const other={...profile,key:'stock:other',ref:{id:'other',revision:'c'.repeat(64)},display_name:'Other hardware'};
  const own={...profile,key:'custom:own',source:'custom',is_head:true,profile_id:'own',ref:{id:'my-own',revision:'d'.repeat(64)},display_name:'Own'};
  const second={...own,key:'custom:second',profile_id:'second',ref:{id:'second',revision:'e'.repeat(64)},display_name:'Second'};
  const f=fixture({profiles:[profile,other,own,second]});
  const {$}=await open(f);
  await chooseLibrary($,own.key);
  assert.equal($('#pr-type-pick').hidden,false);
  assert.equal($('#pr-assign-type-help').textContent,M.chooseTypeHelp);
  assert.equal($('#pr-assign-type').disabled,true);
  $('#pr-type').value='other';$('#pr-type').fire('change');
  assert.equal($('#pr-assign-type').disabled,false);
  await chooseLibrary($,second.key);
  assert.equal($('#pr-type').value,'','a pick made for one profile is not carried to another');
  assert.equal($('#pr-assign-type').disabled,true);
  await chooseLibrary($,own.key);
  assert.equal($('#pr-type').value,'other');
  click($,'assign-type');await settle();
  assert.deepEqual(calls(f.hass).filter(m=>m.action==='assign').map(m=>[m.scope,m.target,m.key]),[['type','other',own.key]]);
});

test('a type default the open profile holds for other hardware is stopped by choosing that type',async()=>{
  const other={...profile,key:'stock:other',ref:{id:'other',revision:'c'.repeat(64)},display_name:'Other hardware'};
  const f=fixture({profiles:[profile,other],assignments:[{scope:'type',target:'other',key:profile.key}]});
  const {$}=await open(f);
  await chooseLibrary($,profile.key);
  assert.equal($('#pr-type-pick').hidden,false);
  assert.equal($('#pr-type').value,'panel','its own hardware is shown first');
  assert.equal($('#pr-assign-type').textContent,'Use for every Assigned hardware');
  $('#pr-type').value='other';$('#pr-type').fire('change');
  assert.equal($('#pr-assign-type').textContent,'Stop using for every Other hardware');
  click($,'assign-type');await settle();
  assert.deepEqual(calls(f.hass).filter(m=>m.action==='assign').map(m=>[m.scope,m.target,m.key]),[['type','other',null]]);
});

test('after Stop for another type, a supplied profile offers its own hardware again, never the hidden pick',async()=>{
  const other={...profile,key:'stock:other',ref:{id:'other',revision:'c'.repeat(64)},display_name:'Other hardware'};
  const f=fixture({profiles:[profile,other],assignments:[{scope:'type',target:'other',key:profile.key}]});
  const {$}=await open(f);
  await chooseLibrary($,profile.key);
  $('#pr-type').value='other';$('#pr-type').fire('change');
  click($,'assign-type');await settle();
  assert.equal($('#pr-type-pick').hidden,true);
  assert.equal($('#pr-assign-type').textContent,'Use for every Assigned hardware');
  click($,'assign-type');await settle();
  assert.deepEqual(calls(f.hass).filter(m=>m.action==='assign').map(m=>[m.scope,m.target,m.key]),[['type','other',null],['type','panel',profile.key]]);
});

test('a custom profile can be the default for several types: each is added and stopped from the menu',async()=>{
  const alpha={...profile,key:'stock:alpha',ref:{id:'alpha',revision:'1'.repeat(64)},display_name:'Alpha'};
  const beta={...profile,key:'stock:beta',ref:{id:'beta',revision:'2'.repeat(64)},display_name:'Beta'};
  const mine={...profile,key:'custom:mine',source:'custom',is_head:true,profile_id:'mine',ref:{id:'mine',revision:'3'.repeat(64)},display_name:'Mine'};
  const f=fixture({profiles:[profile,alpha,beta,mine],assignments:[{scope:'type',target:'alpha',key:mine.key}]});
  const {$}=await open(f);
  await chooseLibrary($,mine.key);
  assert.equal($('#pr-type-pick').hidden,false,'the chooser stays while Mine is Alpha\'s default');
  $('#pr-type').value='beta';$('#pr-type').fire('change');
  assert.equal($('#pr-assign-type').textContent,'Use for every Beta');
  click($,'assign-type');await settle();
  assert.deepEqual(f.state.assignments.map(a=>[a.target,a.key]).sort(),[['alpha',mine.key],['beta',mine.key]],'Alpha is kept');
  assert.equal($('#pr-assign-type').textContent,'Stop using for every Beta');
  $('#pr-type').value='alpha';$('#pr-type').fire('change');
  assert.equal($('#pr-assign-type').textContent,'Stop using for every Alpha');
  click($,'assign-type');await settle();
  assert.deepEqual(f.state.assignments.map(a=>[a.target,a.key]),[['beta',mine.key]]);
});
test('a refresh that drops the Check panel drops what was read for it, and Send still uses the open profile\'s hardware',async()=>{
  const other={...profile,key:'stock:other',ref:{id:'other',revision:'c'.repeat(64)},display_name:'Other hardware'};
  const f=fixture({profiles:[profile,other],panels:[{entry_id:'one',title:'Alpha',online:true},{entry_id:'two',title:'Beta',online:true}]});
  let held;
  f.results.report=m=>m.entry_id==='one'?{facts:{model:'alpha-model',device:'alpha',product_version:'1'}}:new Promise(resolve=>{held=resolve;});
  f.results.desired=m=>({generation:f.state.generation,state:'assigned',profile,assignment:{scope:'type',target:m.entry_id==='one'?'panel':'other',key:profile.key},catalog:{...native,profiles:[{ref:m.entry_id==='one'?ref:other.ref,origin:'bundled',compatible:true,matches_this_device:true}]}});
  const {$}=await open(f);
  assert.match($('#pr-facts').textContent,/alpha-model/);
  // Home Assistant pushes a panel list without Alpha; the library itself did not change.
  f.state.panels=[{entry_id:'two',title:'Beta',online:true}];
  await f.hass.push(f.hass.panels.filter(p=>p.entry_id==='two'));await settle();
  assert.equal($('#pr-facts').hidden,true,'Alpha\'s hardware is not shown for Beta');
  assert.ok(calls(f.hass).some(m=>m.action==='desired'&&m.entry_id==='two'),'the new Check panel is read');
  await chooseLibrary($,profile.key);
  click($,'assign-type');await settle();
  assert.deepEqual(calls(f.hass).filter(m=>m.action==='assign').map(m=>[m.scope,m.target,m.key]),[['type','panel',profile.key]],'the open profile\'s own hardware, not the Check panel\'s');
  held?.({facts:null});
});
test('a profile chosen for the panel but not running says so, and never claims to match the hardware',async()=>{
  const catalog={...native,profiles:[{ref,display_name:'Chosen',origin:'bundled',selected:true,matches_this_device:false},{ref:{id:'fit',revision:'c'.repeat(64)},display_name:'Fits',origin:'bundled',matches_this_device:true}]};
  const f=fixture();
  f.results.panel=()=>({catalog});
  f.results.desired=()=>({generation:11,state:'unassigned',catalog});
  const {$}=await open(f);
  const why=name=>all($('#pr-installed')).find(n=>n.className==='pr-irow'&&n.children[0].textContent.startsWith(name))?.children[1].textContent;
  assert.equal(why('Chosen'),`${M.stock} · ${M.rowSelected}`);
  assert.equal(why('Fits'),`${M.stock} · ${M.rowMatches}`);
});
