import test from 'node:test';
import assert from 'node:assert/strict';
import { mount as mountSidebar, fakeHass, tick, row } from './fixtures/sidebar-harness.mjs';
import { ENGLISH_MESSAGES } from '../src/frontend-localization.mjs';

const M=ENGLISH_MESSAGES.profiles;
const mounted=[];
const mount=async(...args)=>{const view=await mountSidebar(...args);mounted.push(view.panel);return view;};
test.afterEach(()=>{for(const sidebar of mounted.splice(0)){sidebar.isConnected=false;sidebar.disconnectedCallback();}});

const profile=(id,letter)=>({key:`stock:${id}:${letter}`,ref:{id,revision:letter.repeat(64)},display_name:id,content_version:'1.0',source:'stock',yaml:`schema: 2\nid: ${id}\n`});
const unused=profile('Unused hardware','a'),used=profile('Fleet hardware','b'),other=profile('Other hardware','c');
const summary=(p,origin='bundled')=>({ref:p.ref,display_name:p.display_name,origin,compatible:true,matches_this_device:true});
const catalog=active=>({catalog_revision:1,active,profiles:active?[active]:[],activation:{state:'active'}});
const panel=(entry_id,title,online=true)=>({entry_id,title,online});
const all=node=>[node,...(node.children??[]).filter(c=>typeof c==='object').flatMap(all)];
const text=node=>all(node).map(n=>n.textContent).filter(Boolean).join(' ');
// The Edit menu, flattened out of its groups, and its "Used by your panels" group alone.
const options=$=>all($('#pr-library')).filter(n=>n.tagName==='option').map(option=>option.value);
const usedGroup=$=>(all($('#pr-library')).find(n=>n.tagName==='optgroup'&&n.label===M.groupUsed)?.children??[]).map(o=>o.value);
// Which panels the open profile is reported running on.
const usedBy=$=>$('#pr-source').textContent.match(/Used by ([^.]*)\./)?.[1].split(', ')??[];
const chipOf=($,title)=>all($('#pr-panels').children.find(r=>all(r)[1]?.textContent===title)??assert.fail(`no row for ${title}`)).find(n=>String(n.className).startsWith('pr-chip')).textContent;
const settle=async()=>{for(let n=0;n<5;n++)await tick();};
const change=($,id,value)=>{$(`#pr-${id}`).value=value;$(`#pr-${id}`).fire('change');};
const deferred=()=>{let resolve;const promise=new Promise(r=>{resolve=r;});return {promise,resolve};};

function fixture({panels=[panel('kitchen','Kitchen'),panel('hall','Hall'),panel('office','Office')],assignments=[]}={}) {
  // The sidebar's pushed list names the same panels, each with its catalogue revision.
  const hass=fakeHass({panels:panels.map(p=>({...row(p.entry_id,p.online?'reachable':'unreachable',p.title),catalog:0}))});
  const state={profiles:[unused,other,used],panels,assignments,read:async id=>catalog(summary(id==='office'?other:used))};
  hass.handlers['panel_assistant/profiles']=async message=>{
    if(message.action==='list')return {profiles:state.profiles,panels:state.panels,assignments:state.assignments,generation:1};
    if(message.action==='get')return {profile:state.profiles.find(p=>p.key===message.key),generation:1};
    if(message.action==='panel')return {catalog:await state.read(message.entry_id)};
    if(message.action==='desired')return {state:'unassigned',generation:1};
    if(message.action==='schema')return {fields:[]};
    if(message.action==='report')return {facts:null};
    throw Error(`Unexpected mutation: ${message.action}`);
  };
  return {hass,state};
}
// What the tab asked Home Assistant, by action; `panel` reads ask a panel for its catalogue.
const asked=(hass,action)=>hass.ws.filter(m=>m.type==='panel_assistant/profiles'&&m.action===action).map(m=>m.entry_id??null);
const revised=(hass,changes)=>hass.panels.map(p=>({...p,catalog:p.catalog+(changes[p.entry_id]??0)}));
const sweep=async hass=>{await hass.push(revised(hass,Object.fromEntries(hass.panels.map(p=>[p.entry_id,1]))));await settle();};

test('the tab opens the most used exact revision, lists what panels use first, and keeps the rest in the menu',async()=>{
  const {hass}=fixture();const {$}=await mount(hass,false,'/all/profiles');await settle();
  assert.equal($('#pr-yaml').value,used.yaml);
  assert.deepEqual(usedGroup($),[used.key,other.key],'most reporting panels first');
  assert.deepEqual(usedBy($),['Kitchen','Hall']);
  assert.ok(options($).includes(unused.key),'unused hardware is still in the menu');
  change($,'library',unused.key);await settle();
  assert.equal($('#pr-yaml').value,unused.yaml);
  assert.deepEqual(usedBy($),[]);
});

test('a profile more panels report comes before one more panels are assigned',async()=>{
  const {hass}=fixture({assignments:['kitchen','hall'].map(target=>({scope:'panel',target,key:other.key}))});
  const {$}=await mount(hass,false,'/all/profiles');await settle();
  assert.deepEqual(usedGroup($),[used.key,other.key]);
});

test('usage counts only panels reporting the exact profile, never a follower or a custom copy with the same bytes',async()=>{
  const follower={...panel('bedroom','Bedroom'),convergence:{state:'applied',desired_ref:used.ref,applied_ref:other.ref}};
  const {hass,state}=fixture({panels:[panel('kitchen','Kitchen'),panel('hall','Hall'),follower],assignments:[{scope:'type',target:'generic',key:used.key}]});
  const copy={...used,key:'custom:identical',source:'custom',profile_id:'custom-copy'};
  state.profiles.push(copy);
  state.read=async id=>catalog(summary(id==='bedroom'?other:used));
  const {$}=await mount(hass,false,'/all/profiles');await settle();
  assert.deepEqual(usedBy($),['Kitchen','Hall']);
  assert.equal(chipOf($,'Bedroom'),M.statePending,'a stale applied receipt does not prove the desired revision is applied');
  change($,'library',copy.key);await settle();
  assert.deepEqual(usedBy($),[],'a supplied profile running is not attributed to its identical custom copy');
});

test('same id with different bytes is unmatched, and a panel-only profile shows under Panel tools',async()=>{
  const {hass,state}=fixture();
  state.read=async id=>catalog(id==='kitchen'?summary(used):id==='hall'?{...summary(used),ref:{...used.ref,revision:'d'.repeat(64)}}:{...summary(other,'imported'),ref:{id:'local-custom',revision:'e'.repeat(64)},display_name:'Local custom'});
  const {$}=await mount(hass,false,'/all/profiles');await settle();
  assert.equal($('#pr-yaml').value,used.yaml);
  assert.deepEqual(usedBy($),['Kitchen']);
  assert.deepEqual(usedGroup($),[used.key]);
  change($,'tools-target','office');await settle();
  assert.match(text($('#pr-installed')),/Local custom/);
  assert.match(text($('#pr-installed')),/Copy to library/);

  const retained=fixture({panels:[panel('kitchen','Kitchen'),panel('hall','Hall')]});
  const old={...used,key:'stock:old',ref:{...used.ref,revision:'f'.repeat(64)},profile_id:'stock:shared',is_head:true};
  retained.state.profiles=[{...used,profile_id:'stock:shared',is_head:true},old];
  retained.state.read=async id=>catalog(summary(id==='hall'?old:used));
  const second=await mount(retained.hass,false,'/all/profiles');await settle();
  change(second.$,'library',used.key);await settle();
  assert.deepEqual(usedBy(second.$),['Kitchen'],'supplied revisions sharing a profile id are still distinct byte revisions');
  change(second.$,'library',old.key);await settle();
  assert.deepEqual(usedBy(second.$),['Hall']);
});

test('offline and failed reads leave a panel unconfirmed while successful panels still select the profile',async()=>{
  const {hass,state}=fixture({panels:[panel('kitchen','Kitchen'),panel('hall','Hall',false),panel('office','Office')]});
  state.read=async id=>{if(id==='office')throw Error('disconnected');return catalog(summary(used));};
  const {$}=await mount(hass,false,'/all/profiles');await settle();
  assert.equal($('#pr-yaml').value,used.yaml);
  assert.equal(chipOf($,'Kitchen'),M.stateRunning);
  assert.equal(chipOf($,'Hall'),M.offlineShort);
  assert.equal(chipOf($,'Office'),M.stateUnknown);
  assert.deepEqual(usedBy($),['Kitchen']);
  assert.equal(hass.ws.some(m=>m.action==='panel'&&m.entry_id==='hall'),false);

  state.read=async()=>catalog({...summary(other,'imported'),ref:{id:'local-only',revision:'e'.repeat(64)},display_name:'Panel-only custom'});
  $('#pr-inspect').fire('click');await settle();
  assert.deepEqual(usedBy($),[],'Refresh replaces the chosen panel\'s observation');
  assert.match(text($('#pr-installed')),/Panel-only custom/);
  state.read=async()=>{throw Error('unavailable');};
  $('#pr-inspect').fire('click');await settle();
  assert.equal(chipOf($,'Kitchen'),M.stateUnknown,'a failed refresh leaves what was seen unconfirmed');
  assert.match(text($('#pr-installed')),/Panel-only custom/,'and keeps the last answer shown');
});

test('late reads after hide cannot replace a draft or the latest fleet observation',async()=>{
  const {hass,state}=fixture({panels:[panel('kitchen','Kitchen')]});
  const {$,panel:sidebar}=await mount(hass,false,'/all/profiles');await settle();
  const late=deferred();state.read=()=>late.promise;
  await sweep(hass);
  sidebar.route={path:'/all/settings'};await settle();
  state.read=async()=>catalog(summary(other));
  sidebar.route={path:'/all/profiles'};await settle();
  $('#pr-fork').fire('click');$('#pr-yaml').value='unsaved local draft';$('#pr-yaml').fire('input');
  late.resolve(catalog(summary(used)));await settle();
  assert.equal($('#pr-yaml').value,'unsaved local draft');
  // The chosen profile stays in the menu under its own group; Used by your panels lists only what panels use.
  assert.deepEqual(usedGroup($),[other.key],'only what the fleet now runs is listed as used');
  assert.equal($('#pr-library').value,used.key,'the chosen draft remains selected and available');
  assert.deepEqual(usedBy($),[],'the hidden request cannot restore the older observation');
});

test('saving New and Edit a copy keeps the saved profile selected and available in the menu',async()=>{
  for(const action of ['new','fork']) {
    const {hass,state}=fixture();const original=hass.handlers['panel_assistant/profiles'];let saved;
    hass.handlers['panel_assistant/profiles']=async message=>{
      if(message.action==='save'){
        saved={...profile('Saved custom','f'),key:`custom:saved:${action}`,source:'custom',yaml:message.yaml};
        state.profiles.push(saved);return {profile:saved,generation:2};
      }
      const result=await original(message);
      return saved?{...result,generation:2}:result;
    };
    const {$}=await mount(hass,false,'/all/profiles');await settle();
    $(`#pr-${action}`).fire('click');
    $('#pr-yaml').value=`schema: 2\nid: saved-${action}\n`;$('#pr-yaml').fire('input');
    $('#pr-save').fire('click');await settle();
    assert.ok(saved,`${action} sends the draft to Save`);
    assert.equal($('#pr-library').value,saved.key,`${action} keeps the saved selection`);
    assert.ok(options($).includes(saved.key),`${action} keeps a selectable saved option`);
    assert.equal($('#pr-yaml').value,saved.yaml);
  }
});

test('fleet catalogue fanout stays bounded and reads every connected panel without mutation',async()=>{
  const {hass,state}=fixture({panels:Array.from({length:8},(_,i)=>panel(`panel-${i}`,`Panel ${i}`))});
  const waiting=[];let running=0,maxRunning=0;
  state.read=async()=>{running++;maxRunning=Math.max(maxRunning,running);const wait=deferred();waiting.push(wait);await wait.promise;running--;return catalog(summary(used));};
  const {$}=await mount(hass,false,'/all/profiles');await settle();
  assert.equal(waiting.length,3);
  for(let index=0;index<8;index++){assert.ok(waiting[index]);waiting[index].resolve();await settle();}
  assert.equal(maxRunning,3);
  assert.equal(waiting.length,8);
  assert.equal($('#pr-yaml').value,used.yaml);
  assert.equal(usedBy($).length,8);
  for(let index=0;index<8;index++)assert.equal(chipOf($,`Panel ${index}`),M.stateRunning);
});

test('an explicit panel or desired observation survives an older fleet sweep completing later',async()=>{
  for(const fromDesired of [false,true]) {
    const {hass,state}=fixture({panels:[panel('kitchen','Kitchen'),panel('office','Office')]});
    state.read=async id=>catalog(summary(id==='kitchen'?used:other));
    const {$}=await mount(hass,false,'/all/profiles');await settle();
    change($,'library',used.key);await settle();
    assert.deepEqual(usedBy($),['Kitchen']);
    const office=deferred();let kitchenReads=0;
    state.read=async id=>id==='office'?office.promise:catalog(summary(++kitchenReads===1||fromDesired?used:other));
    const original=hass.handlers['panel_assistant/profiles'];let explicit=false;
    hass.handlers['panel_assistant/profiles']=message=>message.action==='desired'&&explicit&&fromDesired
      ?{state:'unassigned',generation:1,catalog:catalog(summary(other))}:original(message);
    await sweep(hass);
    assert.equal(kitchenReads,1,'Kitchen completed its older sweep read while Office is still pending');
    explicit=true;$('#pr-inspect').fire('click');await settle();
    assert.deepEqual(usedBy($),[],'the explicit observation reports the newer profile');
    office.resolve(catalog(summary(other)));await settle();
    assert.equal($('#pr-yaml').value,used.yaml);
    assert.deepEqual(usedBy($),[],'finishing the older sweep must preserve the newer explicit observation');
    change($,'library',other.key);await settle();
    assert.deepEqual(usedBy($),['Kitchen','Office'],'the newer profile owns Kitchen after the sweep completes');
  }
});

test('a refresh with an unchanged fleet keeps the panel rows it drew',async()=>{
  const {hass,state}=fixture();const {$}=await mount(hass,false,'/all/profiles');await settle();
  const rows=[...$('#pr-panels').children],drawn=text($('#pr-panels'));
  assert.equal(rows.length,3);
  // Hold the next sweep's panel reads open: the tab must stay as drawn while they are in flight.
  const gate=deferred(),read=state.read;
  state.read=async id=>{await gate.promise;return read(id);};
  await hass.push(state.panels.map(p=>({...row(p.entry_id,'reachable',p.title),catalog:1})));await settle();
  assert.equal(text($('#pr-panels')),drawn);
  rows.forEach((row,index)=>assert.equal($('#pr-panels').children[index],row,'same row node while reading'));
  gate.resolve();await settle();
  assert.equal($('#pr-panels').children.length,rows.length);
  rows.forEach((row,index)=>assert.equal($('#pr-panels').children[index],row,'same row node after the sweep'));
});

test('an unsaved draft puts a refused profile change back in the menu',async()=>{
  const {hass}=fixture();const {$}=await mount(hass,false,'/all/profiles');await settle();
  $('#pr-yaml').value=used.yaml+'\n# draft';$('#pr-yaml').fire('input');
  const gets=asked(hass,'get').length;
  change($,'library',other.key);await settle();
  assert.equal($('#pr-library').value,used.key,'the menu returns to the profile still shown');
  assert.equal($('#pr-status').textContent,M.keepDraft);
  assert.equal(asked(hass,'get').length,gets);
  assert.equal($('#pr-yaml').value,used.yaml+'\n# draft');
});

test('the fleet is read when the tab opens, then only a panel whose catalogue moved is read again',async()=>{
  const {hass}=fixture();const {$}=await mount(hass,false,'/all/profiles');await settle();
  assert.deepEqual(asked(hass,'panel').sort(),['hall','kitchen','office']);
  hass.ws.length=0;
  // A pushed list that moves no catalogue (another panel's session or reachability) reads no panel.
  await hass.push();await settle();
  assert.deepEqual(asked(hass,'panel'),[]);
  assert.deepEqual(asked(hass,'list'),[null],'the library, Home Assistant\'s own, is read again');
  await hass.push(revised(hass,{hall:1}));await settle();
  assert.deepEqual(asked(hass,'panel'),['hall']);
  hass.ws.length=0;
  await hass.push();await settle();
  assert.deepEqual(asked(hass,'panel'),[],'a panel read at its current revision is not read again');
  assert.deepEqual(usedBy($),['Kitchen','Hall']);
});

test('the chosen panel\'s desired state is read again when its catalogue moves or the library changes',async()=>{
  const {hass}=fixture();await mount(hass,false,'/all/profiles');await settle();
  hass.ws.length=0;
  await hass.push(revised(hass,{office:1}));await settle();
  assert.deepEqual(asked(hass,'desired'),[],'another panel moved; the chosen one (kitchen) is not asked');
  await hass.push(revised(hass,{kitchen:1}));await settle();
  assert.deepEqual(asked(hass,'desired'),['kitchen']);
  hass.ws.length=0;
  await hass.notice('profiles');await settle();
  assert.deepEqual(asked(hass,'list'),[null]);
  assert.deepEqual(asked(hass,'desired'),['kitchen']);
  assert.deepEqual(asked(hass,'panel'),[],'a library change asks no panel for its catalogue');
});

test('a panel that comes back online is read; one that went offline shows Offline',async()=>{
  const {hass,state}=fixture({panels:[panel('kitchen','Kitchen'),panel('hall','Hall',false)]});const {$}=await mount(hass,false,'/all/profiles');await settle();
  assert.deepEqual(asked(hass,'panel'),['kitchen']);
  hass.ws.length=0;
  // Its session opening moves the revision Home Assistant pushes.
  state.panels=[panel('kitchen','Kitchen'),panel('hall','Hall')];
  await hass.push([{...row('kitchen','reachable','Kitchen'),catalog:0},{...row('hall','reachable','Hall'),catalog:1}]);await settle();
  assert.deepEqual(asked(hass,'panel'),['hall']);
  assert.equal(chipOf($,'Hall'),M.stateRunning);
  state.panels=[panel('kitchen','Kitchen',false),panel('hall','Hall')];
  await hass.push([{...row('kitchen','unreachable','Kitchen'),catalog:0},{...row('hall','reachable','Hall'),catalog:1}]);await settle();
  assert.equal(chipOf($,'Kitchen'),M.offlineShort);
});

test('a hidden Profiles tab acts on nothing Home Assistant pushes',async()=>{
  const {hass}=fixture();await mount(hass,false,'/all/settings');await settle();
  await hass.push(revised(hass,{kitchen:1}));await hass.notice('profiles');await settle();
  assert.deepEqual(hass.ws.filter(m=>m.type==='panel_assistant/profiles'),[]);
});

for (const order of ['older answers first', 'newer answers first']) {
  test(`two overlapping reads of one panel keep the newer catalogue (${order}) and read nothing more`,async()=>{
    const {hass,state}=fixture({panels:[panel('kitchen','Kitchen')]});const {$}=await mount(hass,false,'/all/profiles');await settle();
    const older=deferred(),newer=deferred();let n=0;state.read=()=>++n===1?older.promise:newer.promise;
    await hass.push(revised(hass,{kitchen:1}));await settle();
    await hass.push(revised(hass,{kitchen:1}));await settle();
    assert.equal(n,2,'the second push reads again while the first read is unanswered');
    if(order==='older answers first'){older.resolve(catalog(summary(used)));await settle();newer.resolve(catalog(summary(other)));}
    else{newer.resolve(catalog(summary(other)));await settle();older.resolve(catalog(summary(used)));}
    await settle();
    change($,'library',other.key);await settle();
    assert.deepEqual(usedBy($),['Kitchen'],'the newer answer (Other hardware) is what Kitchen shows');
    hass.ws.length=0;
    await hass.push();await settle();
    assert.deepEqual(asked(hass,'panel'),[],'the revision the newer read saw is the one marked read');
  });
}

test('a fleet sweep that finishes after a panel went offline leaves it offline until it is read again',async()=>{
  const {hass,state}=fixture();const {$}=await mount(hass,false,'/all/profiles');await settle();
  const office=deferred(),read=state.read;
  state.read=async id=>id==='office'?office.promise:read(id);
  await sweep(hass);
  state.panels=state.panels.map(p=>p.entry_id==='hall'?{...p,online:false}:p);
  await hass.push(hass.panels.map(p=>p.entry_id==='hall'?{...p,state:'unreachable'}:p));await settle();
  assert.equal(chipOf($,'Hall'),M.offlineShort);
  office.resolve(catalog(summary(other)));await settle();
  assert.equal(chipOf($,'Hall'),M.offlineShort,'the earlier sweep\'s Hall answer does not make an offline panel current');
  // Back online, the panel is read again before it counts as current.
  state.panels=state.panels.map(p=>({...p,online:true}));
  hass.ws.length=0;
  await hass.push(revised(hass,{hall:1}).map(p=>({...p,state:'reachable'})));await settle();
  assert.deepEqual(asked(hass,'panel'),['hall']);
  assert.equal(chipOf($,'Hall'),M.stateRunning);
});
