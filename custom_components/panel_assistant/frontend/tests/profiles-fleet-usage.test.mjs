import test from 'node:test';
import assert from 'node:assert/strict';
import { mount as mountSidebar, fakeHass, tick, row } from './fixtures/sidebar-harness.mjs';

const mounted=[];
const mount=async(...args)=>{const view=await mountSidebar(...args);mounted.push(view.panel);return view;};
test.afterEach(()=>{for(const sidebar of mounted.splice(0)){sidebar.isConnected=false;sidebar.disconnectedCallback();}});

const profile=(id,letter)=>({key:`stock:${id}:${letter}`,ref:{id,revision:letter.repeat(64)},display_name:id,content_version:'1.0',source:'stock',yaml:`schema: 2\nid: ${id}\n`});
const unused=profile('Unused hardware','a'),used=profile('Fleet hardware','b'),other=profile('Other hardware','c');
const summary=(p,origin='bundled')=>({ref:p.ref,display_name:p.display_name,origin,compatible:true,matches_this_device:true});
const catalog=active=>({catalog_revision:1,active,profiles:active?[active]:[],activation:{state:'active'}});
const panel=(entry_id,title,online=true)=>({entry_id,title,online});
const text=node=>[node.textContent,...node.children.map(text)].join(' ');
const options=$=>$('#pr-library').children.map(option=>option.value);
const settle=async()=>{for(let n=0;n<5;n++)await tick();};
const change=($,id,value)=>{$(`#pr-${id}`).value=value;$(`#pr-${id}`).fire('change');};
// The library filter is a switch: on shows only the profiles the panels use.
const showAll=$=>{$('#pr-view').checked=false;$('#pr-view').fire('change');};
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
    throw Error(`Unexpected mutation: ${message.action}`);
  };
  return {hass,state};
}

test('fleet view opens the most used exact revision and All profiles deliberately reveals unused hardware',async()=>{
  const {hass}=fixture();const {$}=await mount(hass,false,'/all/profiles');await settle();
  assert.equal($('#pr-yaml').value,used.yaml);
  assert.equal($('#pr-view').checked,true);
  assert.equal($('#pr-view').getAttribute('type'),'checkbox');
  assert.deepEqual(options($),['',used.key,other.key]);
  showAll($);
  assert.ok(options($).includes(unused.key));
  change($,'library',unused.key);await settle();
  assert.equal($('#pr-yaml').value,unused.yaml);
  assert.doesNotMatch(text($('#pr-usage')),/Kitchen|Hall|Office/);
});

test('selected usage lists observed panels separately from a central follower and stored assignment',async()=>{
  const follower={...panel('bedroom','Bedroom'),convergence:{state:'applied',desired_ref:used.ref,applied_ref:other.ref}};
  const {hass,state}=fixture({panels:[panel('kitchen','Kitchen'),panel('hall','Hall'),follower],assignments:[{scope:'type',target:'generic',key:used.key}]});
  state.read=async id=>catalog(summary(id==='bedroom'?other:used));
  const {$}=await mount(hass,false,'/all/profiles');await settle();
  const rows=$('#pr-usage').children.map(text);
  assert.ok(rows.some(row=>row.includes('Kitchen')&&row.includes(used.ref.revision.slice(0,8))));
  assert.ok(rows.some(row=>row.includes('Hall')&&row.includes(used.ref.revision.slice(0,8))));
  const bedroom=rows.filter(row=>row.includes('Bedroom'));
  assert.equal(bedroom.length,1);
  assert.match(bedroom[0],/following|assigned/i);
  assert.match(bedroom[0],/Waiting for automatic profile update/,'a stale applied receipt does not prove the desired revision is applied');
  assert.ok(rows.some(row=>row.includes('generic')),'the stored type assignment remains visible');

  const ambiguous=fixture({panels:[panel('kitchen','Kitchen'),follower]});
  const copy={...used,key:'custom:identical',source:'custom',profile_id:'custom-copy'};
  ambiguous.state.profiles.push(copy);
  ambiguous.state.read=async()=>catalog(summary(other));
  const mounted=await mount(ambiguous.hass,false,'/all/profiles');await settle();
  showAll(mounted.$);change(mounted.$,'library',copy.key);await settle();
  assert.doesNotMatch(text(mounted.$('#pr-usage')),/Bedroom/,'an ambiguous desired ref cannot attribute a supplied profile follower to its identical custom copy');
});

test('same id with different bytes is unmatched and imported panel-only profiles are disclosed',async()=>{
  const {hass,state}=fixture();
  state.read=async id=>catalog(id==='kitchen'?summary(used):id==='hall'?{...summary(used),ref:{...used.ref,revision:'d'.repeat(64)}}:{...summary(other,'imported'),ref:{id:'local-custom',revision:'e'.repeat(64)},display_name:'Local custom'});
  const {$}=await mount(hass,false,'/all/profiles');await settle();
  assert.equal($('#pr-yaml').value,used.yaml);
  const usage=text($('#pr-usage'));
  assert.match(usage,/Kitchen/);assert.doesNotMatch(usage,/Hall|Office/);
  assert.deepEqual(options($),['',used.key]);
  const unmatched=text($('#pr-fleet-unmatched'));
  assert.match(unmatched,/Hall/);assert.match(unmatched,/Office/);assert.match(unmatched,/Local custom/);
  assert.match(unmatched,/dddddddd/);assert.match(unmatched,/local-custom/);
  assert.equal($('#pr-fleet-unmatched').hidden,false);

  const retained=fixture({panels:[panel('kitchen','Kitchen'),panel('hall','Hall')]});
  const old={...used,key:'stock:old',ref:{...used.ref,revision:'f'.repeat(64)},profile_id:'stock:shared',is_head:true};
  retained.state.profiles=[{...used,profile_id:'stock:shared',is_head:true},old];
  retained.state.read=async id=>catalog(summary(id==='hall'?old:used));
  const second=await mount(retained.hass,false,'/all/profiles');await settle();
  change(second.$,'library',used.key);await settle();
  assert.match(text(second.$('#pr-usage')),/Kitchen/);
  assert.doesNotMatch(text(second.$('#pr-usage')),/Hall/,'supplied revisions sharing a profile id are still distinct byte revisions');
  change(second.$,'library',old.key);await settle();
  assert.match(text(second.$('#pr-usage')),/Hall/);
  assert.doesNotMatch(text(second.$('#pr-usage')),/Kitchen/);
});

test('offline and failed reads leave current usage unknown while successful panels still select the profile',async()=>{
  const {hass,state}=fixture({panels:[panel('kitchen','Kitchen'),panel('hall','Hall',false),panel('office','Office')]});
  state.read=async id=>{if(id==='office')throw Error('disconnected');return catalog(summary(used));};
  const {$}=await mount(hass,false,'/all/profiles');await settle();
  assert.equal($('#pr-yaml').value,used.yaml);
  assert.match(text($('#pr-fleet-note')),/unknown|unavailable/i);
  assert.match(text($('#pr-usage')),/unknown|unavailable/i);
  assert.doesNotMatch(text($('#pr-usage')),/Hall|Office/);
  assert.equal(hass.ws.some(m=>m.action==='panel'&&m.entry_id==='hall'),false);

  state.read=async()=>catalog({...summary(other,'imported'),ref:{id:'local-only',revision:'e'.repeat(64)},display_name:'Panel-only custom'});
  $('#pr-inspect').fire('click');await settle();
  assert.doesNotMatch(text($('#pr-usage')),/Kitchen/,'Inspect refreshes the selected panel observation');
  assert.match(text($('#pr-fleet-unmatched')),/Panel-only custom/);
  state.read=async()=>{throw Error('unavailable');};
  $('#pr-reload').fire('click');await settle();
  assert.match(text($('#pr-fleet-unmatched')),/Last observed/i,'failed reload keeps panel-only evidence explicitly stale');
});

test('late reads after hide and a newer reload cannot replace a draft or the latest fleet observation',async()=>{
  const {hass,state}=fixture({panels:[panel('kitchen','Kitchen')]});
  const {$,panel:sidebar}=await mount(hass,false,'/all/profiles');await settle();
  const late=deferred();state.read=()=>late.promise;
  $('#pr-reload').fire('click');await settle();
  sidebar.route={path:'/all/settings'};await settle();
  state.read=async()=>catalog(summary(other));
  sidebar.route={path:'/all/profiles'};await settle();
  $('#pr-fork').fire('click');$('#pr-yaml').value='unsaved local draft';$('#pr-yaml').fire('input');
  late.resolve(catalog(summary(used)));await settle();
  assert.equal($('#pr-yaml').value,'unsaved local draft');
  assert.deepEqual(options($),['',other.key,used.key],'the chosen draft remains available beside fresh fleet results');
  const oldOption=$('#pr-library').children.find(option=>option.value===used.key);
  assert.doesNotMatch(oldOption.textContent,/\d+ panel/,'the old selection must not retain a current usage count');
  assert.doesNotMatch(text($('#pr-usage')),/Kitchen/,'the hidden request cannot restore the older observation');
});

test('saving New and Edit a copy keeps the saved profile selected and available in the fleet menu',async()=>{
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
  assert.equal($('#pr-usage').children.filter(row=>/Panel \d/.test(text(row))).length,8);
});

test('an explicit panel or desired observation survives an older fleet sweep completing later',async()=>{
  for(const fromDesired of [false,true]) {
    const {hass,state}=fixture({panels:[panel('kitchen','Kitchen'),panel('office','Office')]});
    state.read=async id=>catalog(summary(id==='kitchen'?used:other));
    const {$}=await mount(hass,false,'/all/profiles');await settle();
    change($,'library',used.key);await settle();
    assert.match(text($('#pr-usage')),/Kitchen/);
    const office=deferred();let kitchenReads=0;
    state.read=async id=>id==='office'?office.promise:catalog(summary(++kitchenReads===1||fromDesired?used:other));
    const original=hass.handlers['panel_assistant/profiles'];let explicit=false;
    hass.handlers['panel_assistant/profiles']=message=>message.action==='desired'&&explicit&&fromDesired
      ?{state:'unassigned',generation:1,catalog:catalog(summary(other))}:original(message);
    $('#pr-reload').fire('click');await settle();
    assert.equal(kitchenReads,1,'Kitchen completed its older sweep read while Office is still pending');
    explicit=true;$('#pr-inspect').fire('click');await settle();
    assert.doesNotMatch(text($('#pr-usage')),/Kitchen/,'the explicit observation reports the newer profile');
    office.resolve(catalog(summary(other)));await settle();
    assert.equal($('#pr-yaml').value,used.yaml);
    assert.doesNotMatch(text($('#pr-usage')),/Kitchen/,'finishing the older sweep must preserve the newer explicit observation');
    change($,'library',other.key);await settle();
    assert.match(text($('#pr-usage')),/Kitchen/,'the newer profile owns Kitchen after the sweep completes');
    assert.match(text($('#pr-usage')),/Office/);
  }
});

test('a refresh with an unchanged fleet shows no reading note and keeps the usage rows it drew',async()=>{
  const {hass,state}=fixture();const {$}=await mount(hass,false,'/all/profiles');await settle();
  const note=text($('#pr-fleet-note')),rows=[...$('#pr-usage').children],usage=text($('#pr-usage'));
  assert.ok(rows.length>0);
  // Hold the next sweep's panel reads open: the tab must stay as drawn while they are in flight.
  const gate=deferred(),read=state.read;
  state.read=async id=>{await gate.promise;return read(id);};
  // Every panel's catalogue moved, so each is read again.
  await hass.push(state.panels.map(p=>({...row(p.entry_id,'reachable',p.title),catalog:1})));await settle();
  assert.equal(text($('#pr-fleet-note')),note,'no reading note during a later sweep');
  assert.equal(text($('#pr-usage')),usage);
  rows.forEach((row,index)=>assert.equal($('#pr-usage').children[index],row,'same usage row node while reading'));
  gate.resolve();await settle();
  assert.equal(text($('#pr-fleet-note')),note);
  assert.equal($('#pr-usage').children.length,rows.length);
  rows.forEach((row,index)=>assert.equal($('#pr-usage').children[index],row,'same usage row node after the sweep'));
});

test('the library filter is a switch beside the profile menu, and an unsaved draft puts a refused change back',async()=>{
  const {hass}=fixture();const {$}=await mount(hass,false,'/all/profiles');await settle();
  assert.equal($('#pr-view-label').textContent,'Only profiles your panels use');
  $('#pr-yaml').value=used.yaml+'\n# draft';$('#pr-yaml').fire('input');
  $('#pr-view').checked=false;$('#pr-view').fire('change');
  assert.equal($('#pr-view').checked,true,'the switch returns to the view still shown');
  assert.ok(!options($).includes(unused.key));
});

// What the tab asked Home Assistant, by action; `panel` reads ask a panel for its catalogue.
const asked=(hass,action)=>hass.ws.filter(m=>m.type==='panel_assistant/profiles'&&m.action===action).map(m=>m.entry_id??null);
const revised=(hass,changes)=>hass.panels.map(p=>({...p,catalog:p.catalog+(changes[p.entry_id]??0)}));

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
  assert.match(text($('#pr-usage')),/Kitchen/);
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

test('a panel that comes back online is read; one that went offline shows what was last observed',async()=>{
  const {hass,state}=fixture({panels:[panel('kitchen','Kitchen'),panel('hall','Hall',false)]});const {$}=await mount(hass,false,'/all/profiles');await settle();
  assert.deepEqual(asked(hass,'panel'),['kitchen']);
  hass.ws.length=0;
  // Its session opening moves the revision Home Assistant pushes.
  state.panels=[panel('kitchen','Kitchen'),panel('hall','Hall')];
  await hass.push([{...row('kitchen','reachable','Kitchen'),catalog:0},{...row('hall','reachable','Hall'),catalog:1}]);await settle();
  assert.deepEqual(asked(hass,'panel'),['hall']);
  state.panels=[panel('kitchen','Kitchen',false),panel('hall','Hall')];
  await hass.push([{...row('kitchen','unreachable','Kitchen'),catalog:0},{...row('hall','reachable','Hall'),catalog:1}]);await settle();
  assert.match(text($('#pr-usage')),/last observed/i);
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
    showAll($);change($,'library',other.key);await settle();
    assert.match(text($('#pr-usage')),/Kitchen/,'the newer answer (Other hardware) is what Kitchen shows');
    hass.ws.length=0;
    await hass.push();await settle();
    assert.deepEqual(asked(hass,'panel'),[],'the revision the newer read saw is the one marked read');
  });
}

test('a fleet sweep that finishes after a panel went offline leaves it last observed',async()=>{
  const {hass,state}=fixture();const {$}=await mount(hass,false,'/all/profiles');await settle();
  const office=deferred(),read=state.read;
  state.read=async id=>id==='office'?office.promise:read(id);
  $('#pr-reload').fire('click');await settle();
  state.panels=state.panels.map(p=>p.entry_id==='hall'?{...p,online:false}:p);
  await hass.push(hass.panels.map(p=>p.entry_id==='hall'?{...p,state:'unreachable'}:p));await settle();
  const hall=()=>$('#pr-usage').children.map(text).find(row=>row.includes('Hall'));
  assert.match(hall(),/last observed/i);
  office.resolve(catalog(summary(other)));await settle();
  assert.match(hall(),/last observed/i,'the earlier sweep\'s Hall answer does not make an offline panel current');
  // Back online, the panel is read again before it counts as current.
  state.panels=state.panels.map(p=>({...p,online:true}));
  hass.ws.length=0;
  await hass.push(revised(hass,{hall:1}).map(p=>({...p,state:'reachable'})));await settle();
  assert.deepEqual(asked(hass,'panel'),['hall']);
  assert.doesNotMatch(hall(),/last observed/i);
});
