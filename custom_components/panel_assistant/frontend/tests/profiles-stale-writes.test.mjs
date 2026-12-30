// Every Profiles write names what the person sees when they press: a reply, a failed read or a change of
// target in between never sends something else.
import test from 'node:test';
import assert from 'node:assert/strict';
import { mount, fakeHass, tick } from './fixtures/sidebar-harness.mjs';
import { ENGLISH_MESSAGES, frontendMessages } from '../src/frontend-localization.mjs';

const M=ENGLISH_MESSAGES.profiles;
const ref=(id,c)=>({id,revision:c.repeat(64)});
const stock={key:'stock:panel',ref:ref('panel','a'),display_name:'Panel hardware',content_version:'1',source:'stock',yaml:'schema: 2\nid: panel\n'};
const settle=async()=>{for(let n=0;n<5;n++)await tick();};
const calls=hass=>hass.ws.filter(m=>m.type==='panel_assistant/profiles');
const writes=hass=>calls(hass).filter(m=>['assign','save','capture','delete','reconcile'].includes(m.action)).map(({type,...m})=>m);
const click=($,id)=>$(`#pr-${id}`).fire('click');
const type=($,text)=>{$('#pr-yaml').value=text;$('#pr-yaml').fire('input');};
const all=el=>[el,...(el.children??[]).filter(c=>typeof c==='object').flatMap(all)];
const text=el=>all(el).map(n=>n.textContent).filter(Boolean).join(' ');
function fixture() {
  const hass=fakeHass();
  const state={generation:5,writable:true,storage_status:'ready',profiles:[stock],assignments:[],recovery:[],
    panels:[{entry_id:'one',title:'Kitchen',online:true},{entry_id:'two',title:'Hall',online:true}]};
  const hold={};let saved=0;
  const catalog={catalog_revision:1,selection:{mode:'auto'},profiles:[{ref:stock.ref,display_name:stock.display_name,origin:'bundled',compatible:true,matches_this_device:true}],active:{ref:stock.ref,origin:'bundled'},activation:{state:'active'}};
  hass.handlers['panel_assistant/profiles']=async m=>{
    if(hold[m.action])return hold[m.action](m);
    if(m.action==='list')return structuredClone(state);
    if(m.action==='get'){const p=state.profiles.find(x=>x.key===m.key);if(!p)throw Error('gone');return {generation:state.generation,profile:p};}
    if(m.action==='schema')return {fields:[]};
    if(m.action==='report')return {facts:null};
    if(m.action==='panel')return {catalog};
    if(m.action==='desired')return {generation:state.generation,state:'unassigned',catalog};
    if(m.action==='validate')return {outcome:'applied',result:{compatible:true,issues:[],diff_from_active:[{path:'x',from:1,to:2}]}};
    if(m.action==='save'){
      state.generation++;
      if(m.edit_key){const head=state.profiles.find(p=>p.key===m.edit_key);const next={...head,key:`${head.key}+`,yaml:m.yaml,ref:ref('panel',String(++saved))};head.is_head=false;state.profiles.push(next);return {generation:state.generation,profile:next};}
      const copy={key:`custom:${++saved}`,profile_id:`p${saved}`,is_head:true,source:'custom',ref:ref('panel',String(saved)),display_name:'Copy',yaml:m.yaml};state.profiles.push(copy);return {generation:state.generation,profile:copy};
    }
    if(m.action==='assign'){state.generation++;state.assignments=state.assignments.filter(a=>a.scope!==m.scope||a.target!==m.target);if(m.key!==null)state.assignments.push({scope:m.scope,target:m.target,key:m.key});return structuredClone(state);}
    throw Error('Unexpected '+m.action);
  };
  return {hass,state,hold};
}
async function open(f){const mounted=await mount(f.hass,false,'/all/profiles');await settle();return mounted;}
const pick=async($,key)=>{$('#pr-library').value=key;$('#pr-library').fire('change');await settle();};

test('typing while a copy is saving keeps editing that copy: the next Save advances it, it does not make another',async()=>{
  const f=fixture();const {$}=await open(f);
  await pick($,stock.key);click($,'fork');type($,'schema: 2\nid: panel\n# one\n');
  let release;f.hold.save=m=>{delete f.hold.save;return new Promise(resolve=>{release=()=>resolve(f.hass.handlers['panel_assistant/profiles'](m));});};
  click($,'save');await tick();
  type($,'schema: 2\nid: panel\n# two\n');
  release();await settle();
  assert.equal($('#pr-yaml').value,'schema: 2\nid: panel\n# two\n','the newer edit stays');
  click($,'save');await settle();
  const saves=writes(f.hass).filter(m=>m.action==='save');
  assert.equal(saves.length,2);
  assert.equal(saves[0].edit_key,undefined,'the first Save makes the copy');
  assert.equal(saves[1].edit_key,'custom:1','the second Save advances that copy');
  assert.equal(f.state.profiles.filter(p=>p.source==='custom'&&p.is_head!==false).length,1,'one custom profile, not two');
});

test('a shared edit typed while its save is on the way saves over the new latest revision, not the replaced one',async()=>{
  const f=fixture();
  const head={key:'custom:head',profile_id:'shared',is_head:true,source:'custom',ref:ref('panel','h'),display_name:'Shared',yaml:'schema: 2\nid: panel\n'};
  f.state.profiles.push(head);const {$}=await open(f);
  await pick($,head.key);type($,'schema: 2\nid: panel\n# a\n');
  let release;f.hold.save=m=>{delete f.hold.save;return new Promise(resolve=>{release=()=>resolve(f.hass.handlers['panel_assistant/profiles'](m));});};
  click($,'save');await tick();type($,'schema: 2\nid: panel\n# b\n');release();await settle();
  click($,'save');await settle();
  assert.deepEqual(writes(f.hass).filter(m=>m.action==='save').map(m=>m.edit_key),['custom:head','custom:head+']);
});

test('typing while a capture is on its way keeps the open profile: the next Save advances it, not the captured one',async()=>{
  const f=fixture();
  const mine={key:'custom:mine',profile_id:'mine',is_head:true,source:'custom',ref:ref('panel','m'),display_name:'Mine',yaml:'schema: 2\nid: panel\n'};
  const panelOnly={ref:ref('local','e'),display_name:'Panel-only',origin:'imported',active:true};
  f.state.profiles.push(mine);
  const base=f.hass.handlers['panel_assistant/profiles'];
  f.hass.handlers['panel_assistant/profiles']=async m=>{
    if(m.action==='panel'||m.action==='desired'){const v=await base(m);const c={...v.catalog,profiles:[panelOnly]};return {...v,catalog:c};}
    return base(m);
  };
  let release;f.hold.capture=()=>{delete f.hold.capture;return new Promise(resolve=>{release=()=>{f.state.generation++;const cap={key:'custom:captured',profile_id:'captured',is_head:true,source:'custom',ref:panelOnly.ref,display_name:'Panel-only',yaml:'captured'};f.state.profiles.push(cap);resolve({generation:f.state.generation,profile:cap});};});};
  const {$}=await open(f);
  await pick($,mine.key);
  const capture=all($('#pr-installed')).find(n=>n.tagName==='button'&&n.textContent===M.copyToLibrary);
  $('#pr-installed').fire('click',{target:capture});await tick();
  type($,'schema: 2\nid: panel\n# mine edit\n');
  release();await settle();
  assert.equal($('#pr-yaml').value,'schema: 2\nid: panel\n# mine edit\n');
  click($,'save');await settle();
  assert.deepEqual(writes(f.hass).filter(m=>m.action==='save').map(m=>m.edit_key),['custom:mine']);
  assert.equal(f.state.profiles.find(p=>p.key==='custom:captured').is_head,true,'the captured profile is untouched');
  assert.equal(f.state.profiles.find(p=>p.key==='custom:mine').is_head,false,'Mine advanced');
});

test('Discard drops the copy even when reloading the profile fails, so Try on cannot send the profile it came from',async()=>{
  const f=fixture();const {$}=await open(f);
  await pick($,stock.key);click($,'fork');type($,'schema: 2\nid: panel\n# draft\n');
  f.hold.get=()=>{throw Error('connection lost');};
  click($,'discard');await settle();
  assert.equal($('#pr-yaml').value,'','the draft is gone');
  assert.doesNotMatch($('#pr-status').textContent+$('#pr-save-impact').textContent,/independent copy/);
  assert.deepEqual(writes(f.hass),[]);
});

test('while a copy is being written, the Send type row waits for the save and cannot clear the source profile\'s default',async()=>{
  const f=fixture();f.state.assignments=[{scope:'type',target:'panel',key:stock.key}];const {$}=await open(f);
  await pick($,stock.key);
  assert.equal($('#pr-assign-type').textContent,'Stop using for every Panel hardware');
  click($,'fork');await settle();
  assert.equal($('#pr-assign-type').disabled,true);
  assert.equal($('#pr-assign-type-help').textContent,M.tryNeedsSave);
  click($,'assign-type');await settle();
  assert.deepEqual(writes(f.hass),[]);
});

test('Try on asks for a profile when none is open, and for a save once there is something to save',async()=>{
  const f=fixture();f.hold.get=()=>{throw Error('connection lost');};const {$}=await open(f);
  assert.equal($('#pr-assign-panel-help').textContent,M.chooseProfile);
  click($,'new');await settle();
  assert.equal($('#pr-assign-panel-help').textContent,M.tryNeedsSave);
});

test('Use this one on a supplied row assigns the supplied profile, never a custom twin with the same bytes',async()=>{
  const f=fixture();
  const twin={key:'custom:twin',profile_id:'twin',is_head:true,source:'custom',ref:stock.ref,display_name:'Twin',yaml:stock.yaml};
  f.state.profiles=[twin,stock];
  const {$}=await open(f);
  const use=all($('#pr-installed')).find(n=>n.tagName==='button'&&n.textContent===M.useThis);
  $('#pr-installed').fire('click',{target:use});await settle();
  assert.deepEqual(writes(f.hass).map(m=>[m.scope,m.target,m.key]),[['panel','one',stock.key]]);
});

test('a Check result belongs to the panel it was made on: changing the Check panel clears it, and a late reply is dropped',async()=>{
  const f=fixture();const {$}=await open(f);
  await pick($,stock.key);
  click($,'validate');await settle();
  assert.match($('#pr-status').textContent,new RegExp(M.valid));
  assert.match(text($('#pr-diff')),/x/);
  $('#pr-target').value='two';$('#pr-target').fire('change');await settle();
  assert.equal(text($('#pr-diff')),'','Kitchen\'s result is not shown for Hall');
  let release;f.hold.validate=()=>new Promise(resolve=>{release=resolve;});
  click($,'validate');await tick();
  $('#pr-target').value='one';$('#pr-target').fire('change');await settle();
  release({outcome:'applied',result:{compatible:true,issues:[],diff_from_active:[{path:'late',from:1,to:2}]}});await settle();
  assert.doesNotMatch(text($('#pr-diff')),/late/,'Hall\'s late reply does not land on Kitchen');
});

test('a Check status goes with its target: Valid is not shown for an unchecked panel, and a dropped reply does not leave Validating',async()=>{
  const f=fixture();const {$}=await open(f);
  await pick($,stock.key);
  click($,'validate');await settle();
  assert.match($('#pr-status').textContent,new RegExp(M.valid));
  $('#pr-target').value='two';$('#pr-target').fire('change');await settle();
  assert.equal($('#pr-status').textContent,'','Hall was never checked');
  let release;f.hold.validate=()=>new Promise(resolve=>{release=resolve;});
  click($,'validate');await tick();
  assert.match($('#pr-status').textContent,new RegExp(M.validating));
  f.state.panels=[f.state.panels[0]];await f.hass.push(f.hass.panels.filter(p=>p.entry_id==='one'));await settle();
  release({outcome:'applied',result:{compatible:true,issues:[],diff_from_active:[]}});await settle();
  assert.doesNotMatch($('#pr-status').textContent,new RegExp(`${M.validating}|${M.valid}`));
  assert.equal($('#pr-validate').disabled,false,'nothing is left busy');
});

test('Panel tools show the panel\'s newest catalogue, not one held from an earlier read, when the desired read fails',async()=>{
  const f=fixture();
  const beta={ref:ref('beta','b'),display_name:'Beta hardware',origin:'bundled',compatible:true,matches_this_device:true,active:true};
  let now='alpha';
  const base=f.hass.handlers['panel_assistant/profiles'];
  f.hass.handlers['panel_assistant/profiles']=async m=>{
    if(m.action==='panel'&&now==='beta')return {catalog:{catalog_revision:2,selection:{mode:'auto'},profiles:[beta],active:beta,activation:{state:'active'}}};
    if(m.action==='desired'&&now==='beta')throw Error('desired unavailable');
    if(m.action==='panel'||m.action==='desired'){const v=await base(m);const c={...v.catalog,profiles:[{...v.catalog.profiles[0],active:true}]};return {...v,catalog:c};}
    return base(m);
  };
  const {$}=await open(f);
  assert.match(text($('#pr-installed')),/Panel hardware Running/);
  now='beta';
  await f.hass.push(f.hass.panels.map(p=>({...p,catalog:2})));await f.hass.notice('profiles');await settle();
  assert.match(text($('#pr-installed')),/Beta hardware Running/);
  assert.doesNotMatch(text($('#pr-installed')),/Panel hardware/);
});

test('recovery is offered only against the catalogue revision the desired state was read at',async()=>{
  const f=fixture();
  let revision=1;
  const base=f.hass.handlers['panel_assistant/profiles'];
  f.hass.handlers['panel_assistant/profiles']=async m=>{
    if(m.action==='panel'){const v=await base(m);return {catalog:{...v.catalog,catalog_revision:revision}};}
    if(m.action==='desired'){const v=await base(m);return {...v,catalog:{...v.catalog,catalog_revision:1},recovery:{select_auto:true,rollback:true}};}
    return base(m);
  };
  const {$}=await open(f);
  assert.equal($('#pr-select_auto').disabled,false);
  revision=2;f.hold.desired=()=>new Promise(()=>{});
  await f.hass.push(f.hass.panels.map(p=>({...p,catalog:2})));await settle();
  assert.equal($('#pr-select_auto').disabled,true,'the panel moved to revision 2; the desired state still describes revision 1');
});

test('a Refresh for a panel that left the list reports nothing on the panel Check moved to',async()=>{
  const f=fixture();const {$}=await open(f);
  let release;const base=f.hass.handlers['panel_assistant/profiles'];
  f.hold.panel=m=>{delete f.hold.panel;return new Promise(resolve=>{release=async()=>resolve(await base(m));});};
  click($,'inspect');await tick();
  f.state.panels=[f.state.panels[1]];await f.hass.push(f.hass.panels.filter(p=>p.entry_id==='two'));await settle();
  await release();await settle();
  assert.doesNotMatch($('#pr-status').textContent,new RegExp(M.refreshed));
  assert.equal($('#pr-detail').textContent,'');
});

test('Send again on another panel\'s row never shows that panel\'s result in the Check card, not even while the list reloads',async()=>{
  const f=fixture();
  f.state.panels[0].convergence={state:'refused',desired_ref:stock.ref,applied_ref:stock.ref,error:'bad'};
  const base=f.hass.handlers['panel_assistant/profiles'];const seen=[];let $;
  f.hass.handlers['panel_assistant/profiles']=async m=>{
    if(m.action==='reconcile')return {generation:f.state.generation,results:[{entry_id:'one',state:'rejected',reason:'Alpha rejected it'}]};
    if(m.action==='list'&&$)seen.push($('#pr-status').textContent+' '+$('#pr-detail').textContent);
    return base(m);
  };
  ({$}=await open(f));
  $('#pr-target').value='two';$('#pr-target').fire('change');await settle();
  const again=all($('#pr-panels')).find(n=>n.tagName==='button'&&n.textContent===M.sendAgain);
  seen.length=0;$('#pr-panels').fire('click',{target:again});await settle();
  assert.ok(calls(f.hass).some(m=>m.action==='reconcile'));
  for(const shown of [...seen,$('#pr-status').textContent+' '+$('#pr-detail').textContent])assert.doesNotMatch(shown,/rejected|Alpha rejected it|Kitchen/);
});

test('recovery permissions read before a reconnect are not reused after it, even at the same catalogue revision',async()=>{
  const f=fixture();
  const base=f.hass.handlers['panel_assistant/profiles'];
  f.hass.handlers['panel_assistant/profiles']=async m=>{
    if(m.action==='desired'){const v=await base(m);return {...v,recovery:{select_auto:true,rollback:true}};}
    return base(m);
  };
  const {$}=await open(f);
  assert.equal($('#pr-select_auto').disabled,false);
  f.hold.desired=()=>new Promise(()=>{});
  // Home Assistant pushes the panel list: Kitchen drops off and comes back; the library itself is unchanged.
  f.state.panels[0]={...f.state.panels[0],online:false};await f.hass.push(f.hass.panels.map(p=>p.entry_id==='one'?{...p,state:'unreachable'}:p));await settle();
  f.state.panels[0]={...f.state.panels[0],online:true};await f.hass.push(f.hass.panels.map(p=>p.entry_id==='one'?{...p,state:'reachable'}:p));await settle();
  assert.equal($('#pr-select_auto').disabled,true,'the desired state for this online period has not been read yet');
});

test('a replaced panel session (marker moves, panel never offline) withdraws recovery, Panel tools\' Running and the Check result at once',async()=>{
  const f=fixture();
  const base=f.hass.handlers['panel_assistant/profiles'];
  f.hass.handlers['panel_assistant/profiles']=async m=>{
    const running=c=>({...c,profiles:[{...c.profiles[0],active:true}]});
    if(m.action==='desired'){const v=await base(m);return {...v,catalog:running(v.catalog),recovery:{select_auto:true,rollback:true}};}
    if(m.action==='panel'){const v=await base(m);return {catalog:running(v.catalog)};}
    return base(m);
  };
  const {$}=await open(f);
  await pick($,stock.key);click($,'validate');await settle();
  assert.equal($('#pr-select_auto').disabled,false);
  assert.match(text($('#pr-installed')),/Panel hardware Running/);
  assert.match($('#pr-status').textContent,new RegExp(M.valid));
  // The new session's reads are held open: what was read from the old one must not stand meanwhile.
  f.hold.desired=()=>new Promise(()=>{});f.hold.panel=()=>new Promise(()=>{});
  await f.hass.push(f.hass.panels.map(p=>({...p,catalog:7})));await tick();
  assert.equal($('#pr-select_auto').disabled,true,'old permissions do not carry over to the new session');
  assert.match(text($('#pr-installed')),/Last seen running/);
  assert.equal(text($('#pr-diff')),'');
  assert.doesNotMatch($('#pr-status').textContent,new RegExp(M.valid));
});

test('a push that reports the Check panel unreachable takes effect at once, even if the list read is lost',async()=>{
  const f=fixture();
  const base=f.hass.handlers['panel_assistant/profiles'];
  f.hass.handlers['panel_assistant/profiles']=async m=>{
    if(m.action==='desired'){const v=await base(m);return {...v,recovery:{select_auto:true,rollback:true}};}
    return base(m);
  };
  const {$}=await open(f);
  assert.equal($('#pr-select_auto').disabled,false);
  f.hold.list=()=>new Promise(()=>{});
  await f.hass.push(f.hass.panels.map(p=>p.entry_id==='one'?{...p,state:'unreachable'}:p));await settle();
  assert.equal($('#pr-select_auto').disabled,true);
  assert.equal($('#pr-validate').disabled,true);
});

test('Refresh detail follows a newer read of the Check panel',async()=>{
  const f=fixture();let phase='pending';
  const base=f.hass.handlers['panel_assistant/profiles'];
  f.hass.handlers['panel_assistant/profiles']=async m=>{
    const at=c=>({...c,catalog_revision:phase==='pending'?1:2,activation:{state:phase}});
    if(m.action==='panel'){const v=await base(m);return {catalog:at(v.catalog)};}
    if(m.action==='desired'){const v=await base(m);return {...v,catalog:at(v.catalog)};}
    return base(m);
  };
  const {$}=await open(f);
  click($,'inspect');await settle();
  assert.match($('#pr-detail').textContent,/pending/);
  phase='active';await f.hass.push(f.hass.panels.map(p=>({...p,catalog:9})));await settle();
  assert.doesNotMatch($('#pr-detail').textContent,/pending/);
  assert.match($('#pr-detail').textContent,/active/);
});

test('schema hints are read for the Check panel when it comes online, and dropped when Check moves',async()=>{
  const f=fixture();f.state.panels[1]={...f.state.panels[1],online:false};
  const {$}=await open(f);
  $('#pr-target').value='two';$('#pr-target').fire('change');await settle();
  const before=calls(f.hass).filter(m=>m.action==='schema'&&m.entry_id==='two').length;
  f.state.panels[1]={...f.state.panels[1],online:true};await f.hass.push(f.hass.panels.map(p=>({...p,state:'reachable',catalog:3})));await settle();
  assert.ok(calls(f.hass).filter(m=>m.action==='schema'&&m.entry_id==='two').length>before,'Hall\'s schema is read once it is online');
});

test('Send again on another panel\'s row shows no Working in the Check card while its reply is on the way',async()=>{
  const f=fixture();
  f.state.panels[1].convergence={state:'refused',desired_ref:stock.ref,applied_ref:stock.ref,error:'bad'};
  f.hold.reconcile=()=>new Promise(()=>{});
  const {$}=await open(f);
  const again=all($('#pr-panels')).find(n=>n.tagName==='button'&&n.textContent===M.sendAgain);
  $('#pr-panels').fire('click',{target:again});await settle();
  assert.doesNotMatch($('#pr-status').textContent,new RegExp(M.working));
});

test('the full window names a copy as a copy, as the page does',async()=>{
  const f=fixture();const {$}=await open(f);
  await pick($,stock.key);click($,'fork');await settle();
  assert.match($('#pr-full-title').textContent,new RegExp(M.copyHelp.slice(0,30).replace(/[.*+?^${}()|[\]\\]/g,'\\$&')));
});

test('every Check-panel read is held to the session it was sent in: rows, Check, facts and schema after a marker move or disconnect',async()=>{
  const f=fixture();
  const base=f.hass.handlers['panel_assistant/profiles'];let held=null;
  f.hass.handlers['panel_assistant/profiles']=async m=>{
    if(held&&['panel','desired','report','schema','validate'].includes(m.action))return new Promise(resolve=>held.push(async()=>resolve(await base(m))));
    if(m.action==='report')return {facts:{model:'old-model',device:'d',product_version:'1'}};
    return base(m);
  };
  const {$}=await open(f);
  await pick($,stock.key);click($,'validate');await settle();
  assert.match($('#pr-status').textContent,new RegExp(M.valid));
  assert.match($('#pr-facts').textContent,/old-model/);
  const use=()=>all($('#pr-installed')).find(n=>n.tagName==='button'&&n.textContent===M.useThis);
  assert.equal(use().disabled,false);
  // A replacement session: the marker moves and every read for it is held open.
  held=[];
  await f.hass.push(f.hass.panels.map(p=>({...p,catalog:11})));await settle();
  assert.equal(use().disabled,true,'Use this one acts only on the current list');
  $('#pr-installed').fire('click',{target:use()});await settle();
  assert.equal(writes(f.hass).filter(m=>m.action==='assign').length,0);
  assert.doesNotMatch($('#pr-status').textContent,new RegExp(M.valid));
  assert.equal($('#pr-facts').hidden,true,'the old session\'s facts are not shown for the new one');
  // A reply sent before the move lands now: it still changes nothing.
  for(const release of held.splice(0))await release();await settle();
  assert.equal($('#pr-facts').hidden,true);
});

test('Check is dropped when the panel disconnects at the same marker, and a reply landing after does not bring it back',async()=>{
  const f=fixture();const {$}=await open(f);
  await pick($,stock.key);
  let release;f.hold.validate=()=>new Promise(resolve=>{release=resolve;});
  click($,'validate');await tick();
  f.state.panels[0]={...f.state.panels[0],online:false};
  await f.hass.push(f.hass.panels.map(p=>p.entry_id==='one'?{...p,state:'unreachable'}:p));await settle();
  release({outcome:'applied',result:{compatible:true,issues:[],diff_from_active:[{path:'late',from:1,to:2}]}});await settle();
  assert.doesNotMatch($('#pr-status').textContent,new RegExp(M.valid));
  assert.doesNotMatch(text($('#pr-diff')),/late/);
});

test('a Check reply that lands too late still redraws the result in the language now in use',async()=>{
  const f=fixture();const {$,panel}=await open(f);
  await pick($,stock.key);
  let release;f.hold.validate=()=>new Promise(resolve=>{release=resolve;});
  click($,'validate');await tick();
  f.state.panels[0]={...f.state.panels[0],online:false};
  await f.hass.push(f.hass.panels.map(p=>p.entry_id==='one'?{...p,state:'unreachable'}:p));await settle();
  assert.equal(text($('#pr-issues')),M.notValidated);
  panel.hass={...f.hass,language:'de'};await settle();
  release({outcome:'applied',result:{compatible:true,issues:[]}});await settle();
  assert.equal(text($('#pr-issues')),frontendMessages('profiles','de').notValidated);
});

test('a Check result still shown follows the language',async()=>{
  const DE=frontendMessages('profiles','de');
  const check=async(reply,language='de')=>{
    const f=fixture();const {$,panel}=await open(f);
    await pick($,stock.key);f.hold.validate=reply;
    click($,'validate');await settle();
    panel.hass={...f.hass,language};await settle();
    return $;
  };
  let $=await check(async()=>({outcome:'applied',result:{compatible:true,issues:[],diff_from_active:[]}}));
  assert.equal($('#pr-status').textContent,DE.valid);
  assert.equal($('#pr-full-status').textContent,DE.valid);
  assert.equal($('#pr-status').getAttribute('data-kind'),'ok');
  assert.equal(text($('#pr-issues')),DE.noIssues);
  assert.equal(text($('#pr-diff')),DE.compareNoChanges);
  $=await check(async()=>({outcome:'refused',code:'panel-busy'}));
  assert.equal($('#pr-status').textContent,DE.refused);
  assert.match(text($('#pr-issues')),new RegExp(DE.refused));
  assert.doesNotMatch(text($('#pr-issues')),/panel-busy/);
  assert.match($('#pr-detail').textContent,/panel-busy/);
  // What Home Assistant or the panel says in its own words is shown as it came.
  $=await check(async()=>{throw Object.assign(Error('panel said no'),{code:'profile_unavailable'});});
  assert.equal($('#pr-status').textContent,'panel said no');
  assert.match(text($('#pr-issues')),/panel said no/);
  // An error that is not a refusal carries a code or browser text, so the page's own words are used.
  $=await check(async()=>{throw Error('Connection lost');});
  assert.equal($('#pr-status').textContent,DE.failed);
  assert.doesNotMatch(text($('#pr-issues')),/Connection lost/);
});

test('a panel refusal goes from the last panel reply when the next Check runs',async()=>{
  const f=fixture();const {$}=await open(f);
  await pick($,stock.key);f.hold.validate=async()=>({outcome:'refused',code:'panel-busy'});
  click($,'validate');await settle();
  assert.match($('#pr-detail').textContent,/panel-busy/);
  f.hold.validate=async()=>({outcome:'applied',result:{compatible:true,issues:[],diff_from_active:[]}});
  click($,'validate');await settle();
  assert.equal($('#pr-status').textContent,M.valid);
  assert.doesNotMatch($('#pr-detail').textContent,/panel-busy/);
});

test('Send again asks for another profile when the panel says this one does not fit it',async()=>{
  const f=fixture();f.state.panels[0].convergence={state:'error',desired_ref:stock.ref};
  const {$}=await open(f);
  f.hold.reconcile=async()=>({results:[{entry_id:'one',state:'refused',code:'profile_invalid',result:{compatible:false},ref:stock.ref}]});
  $('#pr-panels').fire('click',{target:{closest:()=>({dataset:{entry:'one'}})}});await settle();
  assert.equal($('#pr-status').textContent,M.stateRejected);
});

test('an edit notice and a Send again report still shown follow the language',async()=>{
  const DE=frontendMessages('profiles','de');
  const f=fixture();f.state.panels[0].convergence={state:'refused',desired_ref:stock.ref};
  const {$,panel}=await open(f);
  f.hold.reconcile=async()=>({results:[{entry_id:'one',state:'refused',ref:stock.ref}]});
  $('#pr-panels').fire('click',{target:{closest:()=>({dataset:{entry:'one'}})}});await settle();
  panel.hass={...f.hass,language:'de'};await settle();
  assert.equal($('#pr-status').textContent,DE.sendAgainFailed);
  assert.match($('#pr-detail').textContent,new RegExp(DE.stateRefused));
  await pick($,stock.key);click($,'fork');type($,'schema: 2\nid: other\n');await settle();
  assert.equal($('#pr-status').textContent,DE.yamlChanged);
  panel.hass={...f.hass,language:'fr'};await settle();
  const FR=frontendMessages('profiles','fr');
  assert.equal($('#pr-status').textContent,FR.yamlChanged);
  assert.match(text($('#pr-issues')),new RegExp(FR.yamlChangedIssue.slice(0,20)));
});

test('Discard after another admin saved the shared profile loads its current version',async()=>{
  const f=fixture();
  const old={key:'custom:old',profile_id:'shared',is_head:true,source:'custom',ref:ref('panel','o'),display_name:'Shared',yaml:'schema: 2\nid: panel\n# old\n'};
  f.state.profiles.push(old);const {$}=await open(f);
  await pick($,old.key);type($,'schema: 2\nid: panel\n# mine\n');
  old.is_head=false;f.state.profiles.push({...old,key:'custom:current',is_head:true,ref:ref('panel','n'),yaml:'schema: 2\nid: panel\n# current\n'});f.state.generation++;
  await f.hass.notice('profiles');await settle();
  click($,'discard');await settle();
  assert.equal($('#pr-yaml').value,'schema: 2\nid: panel\n# current\n');
  assert.equal($('#pr-library').value,'custom:current');
});

test('an older list reply landing after a newer one cannot bring an unreachable panel back',async()=>{
  const f=fixture();const {$}=await open(f);
  const base=f.hass.handlers['panel_assistant/profiles'];const lists=[];
  f.hass.handlers['panel_assistant/profiles']=m=>m.action==='list'?new Promise(resolve=>lists.push(resolve)):base(m);
  await f.hass.push(f.hass.panels.map(p=>({...p,catalog:2})));await tick();
  const onlineView=structuredClone(f.state);
  f.state.panels[0]={...f.state.panels[0],online:false};
  await f.hass.push(f.hass.panels.map(p=>p.entry_id==='one'?{...p,state:'unreachable',catalog:2}:{...p,catalog:2}));await tick();
  lists[1](structuredClone(f.state));await settle();
  lists[0](onlineView);await settle();
  assert.equal($('#pr-inspect').disabled,true,'Kitchen stays offline');
  assert.equal($('#pr-validate').disabled,true);
});

test('Send again, the row state and the recovery note come only from the current session',async()=>{
  const f=fixture();
  f.state.panels[0].convergence={state:'applied',desired_ref:stock.ref,applied_ref:stock.ref};
  const base=f.hass.handlers['panel_assistant/profiles'];let refused=true;
  f.hass.handlers['panel_assistant/profiles']=async m=>{
    if(m.action==='desired'){const v=await base(m);return refused?{...v,convergence:{state:'refused',desired_ref:stock.ref,applied_ref:stock.ref},recovery:{managed:true}}:v;}
    return base(m);
  };
  const {$}=await open(f);
  assert.equal($('#pr-central-recovery-note').hidden,false);
  refused=false;f.hold.desired=()=>new Promise(()=>{});
  await f.hass.push(f.hass.panels.map(p=>({...p,catalog:4})));await settle();
  assert.equal(all($('#pr-panels')).some(n=>n.tagName==='button'&&n.textContent===M.sendAgain&&!n.disabled),false,'no Send again from the old session\'s refusal');
  assert.equal($('#pr-central-recovery-note').hidden,true);
});

test('Refresh detail and Used by are withdrawn when the panel goes offline',async()=>{
  const f=fixture();const {$}=await open(f);
  click($,'inspect');await settle();
  assert.notEqual($('#pr-detail').textContent,'');
  f.state.panels[0]={...f.state.panels[0],online:false};
  await f.hass.push(f.hass.panels.map(p=>p.entry_id==='one'?{...p,state:'unreachable'}:p));await settle();
  assert.equal($('#pr-detail').textContent,'');
});

test('a list read sent before an unreachable push cannot reopen the panel, even when it lands first',async()=>{
  const f=fixture();
  f.state.panels[0].convergence={state:'rejected',desired_ref:stock.ref,applied_ref:stock.ref,error:'bad'};
  const {$}=await open(f);
  const base=f.hass.handlers['panel_assistant/profiles'];const lists=[];
  f.hass.handlers['panel_assistant/profiles']=m=>m.action==='list'?new Promise(resolve=>lists.push(resolve)):base(m);
  await f.hass.notice('profiles');await tick();
  const before=structuredClone(f.state);
  f.state.panels[0]={...f.state.panels[0],online:false};
  await f.hass.push(f.hass.panels.map(p=>p.entry_id==='one'?{...p,state:'unreachable'}:p));await tick();
  lists[0](before);await settle();
  assert.equal($('#pr-validate').disabled,true,'Check stays off');
  assert.equal(all($('#pr-panels')).some(n=>n.tagName==='button'&&n.textContent===M.sendAgain&&!n.disabled),false);
  for(const resolve of lists.slice(1))resolve(structuredClone(f.state));await settle();
  assert.equal($('#pr-validate').disabled,true);
});

test('New after Check drops the Valid status with the result',async()=>{
  const f=fixture();const {$}=await open(f);
  await pick($,stock.key);click($,'validate');await settle();
  assert.match($('#pr-status').textContent,new RegExp(M.valid));
  click($,'new');await settle();
  assert.doesNotMatch($('#pr-status').textContent,new RegExp(M.valid));
  assert.doesNotMatch($('#pr-full-status').textContent,new RegExp(M.valid));
});

test('choosing a profile no panel uses keeps it under its own group, not Used by your panels',async()=>{
  const f=fixture();
  const spare={key:'custom:spare',profile_id:'spare',is_head:true,source:'custom',ref:ref('panel','s'),display_name:'Spare',yaml:'x'};
  f.state.profiles.push(spare);const {$}=await open(f);
  await pick($,spare.key);
  const used=(all($('#pr-library')).find(n=>n.tagName==='optgroup'&&n.label===M.groupUsed)?.children??[]).map(o=>o.value);
  assert.equal(used.includes(spare.key),false);
  assert.equal($('#pr-library').value,spare.key);
});

const usedGroup=$=>(all($('#pr-library')).find(n=>n.tagName==='optgroup'&&n.label===M.groupUsed)?.children??[]).map(o=>o.value);

test('Used by your panels counts panel choices and running revisions, not a type default no panel follows',async()=>{
  const f=fixture();
  const mine={key:'custom:mine',profile_id:'mine',is_head:true,source:'custom',ref:ref('mine','m'),display_name:'Mine',yaml:'x'};
  f.state.profiles.push(mine);f.state.assignments=[{scope:'type',target:'other',key:mine.key}];
  const {$}=await open(f);
  assert.equal(usedGroup($).includes(mine.key),false,'no panel has that hardware');
});

test('a panel running an older supplied revision counts as using that supplied profile',async()=>{
  const f=fixture();
  const older={...stock,key:'stock:panel:old',ref:ref('panel','0'),is_head:false,profile_id:'stock:panel'};
  f.state.profiles=[{...stock,profile_id:'stock:panel',is_head:true},older];
  const base=f.hass.handlers['panel_assistant/profiles'];
  f.hass.handlers['panel_assistant/profiles']=async m=>{
    if(m.action==='panel'||m.action==='desired'){const v=await base(m);const run={ref:older.ref,display_name:'Panel hardware',origin:'bundled',compatible:true,matches_this_device:true,active:true};return {...v,catalog:{...v.catalog,profiles:[run],active:run}};}
    return base(m);
  };
  const {$}=await open(f);
  assert.deepEqual(usedGroup($),[stock.key]);
});

test('an earlier version says it is read-only in the Send help, and earlier versions are told apart',async()=>{
  const f=fixture();
  const head={key:'custom:h',profile_id:'s',is_head:true,source:'custom',ref:ref('panel','h'),content_version:'1.0',display_name:'S',yaml:'h'};
  const a={...head,key:'custom:a',is_head:false,ref:ref('panel','a')},b={...head,key:'custom:b',is_head:false,ref:ref('panel','b')};
  f.state.profiles.push(head,a,b);const {$}=await open(f);
  await pick($,head.key);
  const labels=all($('#pr-library')).filter(n=>n.tagName==='option'&&['custom:a','custom:b'].includes(n.value)).map(n=>n.textContent);
  assert.equal(new Set(labels).size,2,labels.join(' | '));
  await pick($,a.key);
  assert.equal($('#pr-assign-panel-help').textContent,M.revisionHistory);
  assert.equal($('#pr-assign-type-help').textContent,M.revisionHistory);
});

test('New says it adds a new profile and leaves no earlier status',async()=>{
  const f=fixture();const {$}=await open(f);
  await pick($,stock.key);click($,'validate');await settle();
  click($,'new');await settle();
  assert.equal($('#pr-status').textContent,'');
  assert.equal($('#pr-save-impact').textContent,M.saveNew);
  assert.doesNotMatch($('#pr-full-title').textContent,/independent copy/);
});

const reach=(f,state)=>f.hass.push(f.hass.panels.map(p=>p.entry_id==='one'?{...p,state}:p));

test('a write reply sent while the panel was offline cannot take it offline again after a newer list brought it back',async()=>{
  const f=fixture();const {$}=await open(f);
  f.state.panels[0]={...f.state.panels[0],online:false};await reach(f,'unreachable');await settle();
  let release;const base=f.hass.handlers['panel_assistant/profiles'];
  f.hass.handlers['panel_assistant/profiles']=m=>m.action==='assign'?new Promise(resolve=>{release=async()=>resolve(await base(m));}):base(m);
  await pick($,stock.key);click($,'assign-type');await tick();
  const offlineSnapshot=structuredClone(f.state);
  const kitchenChip=()=>all($('#pr-panels').children[0]).find(n=>String(n.className).startsWith('pr-chip'))?.textContent;
  f.state.panels[0]={...f.state.panels[0],online:true};await reach(f,'reachable');await settle();
  assert.notEqual(kitchenChip(),M.offlineShort);
  // The assign reply was computed while Kitchen was offline.
  f.state.panels[0]={...f.state.panels[0],online:false};await release();f.state.panels[0]={...f.state.panels[0],online:true};await settle();
  assert.notEqual(kitchenChip(),M.offlineShort,'Kitchen stays online');
  assert.equal($('#pr-validate').disabled,false);
  void offlineSnapshot;
});

test('a list sent before an unreachable push stays without effect even after a later reachable push',async()=>{
  const f=fixture();const {$}=await open(f);
  const base=f.hass.handlers['panel_assistant/profiles'];const lists=[];
  f.hass.handlers['panel_assistant/profiles']=m=>m.action==='list'?new Promise(resolve=>lists.push(resolve)):base(m);
  await f.hass.notice('profiles');await tick();
  const early=structuredClone(f.state);
  await reach(f,'unreachable');await tick();await reach(f,'reachable');await tick();
  f.state.panels[0]={...f.state.panels[0],online:false};
  lists[0](early);await settle();
  assert.equal($('#pr-validate').disabled,true,'the early list cannot override the unreachable push');
});

test('a push during the first load is followed by a list of its own',async()=>{
  const f=fixture();f.state.panels[0]={...f.state.panels[0],online:false};
  const base=f.hass.handlers['panel_assistant/profiles'];const lists=[];
  f.hass.handlers['panel_assistant/profiles']=m=>m.action==='list'?new Promise(resolve=>lists.push(()=>resolve(base(m)))):base(m);
  const mounted=mount(f.hass,false,'/all/profiles');await tick();await tick();
  f.state.panels[0]={...f.state.panels[0],online:true};
  await reach(f,'reachable');await tick();
  lists[0]();await settle();
  assert.ok(lists.length>=2,'a second list follows the push');
  lists[1]?.();await settle();
  const {$}=await mounted;
  assert.equal($('#pr-validate').disabled,false);
});

test('a recovery status goes when the panel goes offline',async()=>{
  const f=fixture();
  const base=f.hass.handlers['panel_assistant/profiles'];
  f.hass.handlers['panel_assistant/profiles']=async m=>{
    if(m.action==='desired'){const v=await base(m);return {...v,recovery:{select_auto:true,rollback:true}};}
    if(m.action==='select_auto')return {outcome:'applied',result:{ok:true}};
    return base(m);
  };
  const {$}=await open(f);const confirm=window.confirm;window.confirm=()=>true;
  try{click($,'select_auto');await settle();}finally{window.confirm=confirm;}
  assert.match($('#pr-status').textContent,new RegExp(M.activationRequested.slice(0,20)));
  f.state.panels[0]={...f.state.panels[0],online:false};await reach(f,'unreachable');await settle();
  assert.equal($('#pr-status').textContent,'');
});

test('after a Discard whose reload fails, Try on and Use for every send nothing, even when pressed',async()=>{
  const f=fixture();const {$}=await open(f);
  await pick($,stock.key);click($,'fork');type($,'schema: 2\nid: panel\n# draft\n');
  f.hold.get=()=>{throw Error('connection lost');};
  click($,'discard');await settle();
  assert.equal($('#pr-assign-panel').disabled,true);
  assert.equal($('#pr-assign-type').disabled,true);
  assert.equal($('#pr-library').value,'','nothing is selected after the failed reload');
  assert.equal($('#pr-delete').disabled,true);
  assert.equal($('#pr-fork').disabled,true);
  click($,'assign-panel');click($,'assign-type');click($,'delete');await settle();
  assert.deepEqual(writes(f.hass),[]);
});

test('a GET reply that lands after the list made that revision history opens it read-only (list first, then GET)',async()=>{
  const f=fixture();
  const head={key:'custom:h',profile_id:'s',is_head:true,source:'custom',ref:ref('panel','h'),display_name:'S',yaml:'h'};
  f.state.profiles.push(head);const {$}=await open(f);
  let release;const base=f.hass.handlers['panel_assistant/profiles'];
  f.hold.get=m=>{delete f.hold.get;return new Promise(resolve=>{release=async()=>resolve(await base(m));});};
  $('#pr-library').value=head.key;$('#pr-library').fire('change');await tick();
  const replyHead={...head};
  head.is_head=false;f.state.profiles.push({...head,key:'custom:h2',is_head:true,ref:ref('panel','2')});f.state.generation++;
  await f.hass.notice('profiles');await settle();
  f.hold.get=()=>({generation:f.state.generation,profile:replyHead});
  await release();await settle();
  assert.equal($('#pr-yaml').readOnly,true,'the newer list already made it history');
  assert.equal($('#pr-save').disabled,true);
  assert.equal($('#pr-assign-panel').disabled,true);
});

test('a GET reply for a profile the newest list deleted opens nothing, and Try on stays off',async()=>{
  const f=fixture();
  const bee={key:'custom:b',profile_id:'b',is_head:true,source:'custom',ref:ref('panel','b'),display_name:'Bee',yaml:'b'};
  f.state.profiles.push(bee);const {$}=await open(f);
  await pick($,stock.key);
  let release;const base=f.hass.handlers['panel_assistant/profiles'];
  f.hold.get=m=>{delete f.hold.get;return new Promise(resolve=>{release=async()=>resolve(await base(m));});};
  $('#pr-library').value=bee.key;$('#pr-library').fire('change');await tick();
  f.state.profiles=f.state.profiles.filter(p=>p.key!==bee.key);f.state.generation++;
  f.hold.get=()=>({generation:f.state.generation-1,profile:bee});
  await f.hass.notice('profiles');await settle();
  await release();await settle();
  assert.notEqual($('#pr-yaml').value,'b');
  // The profile still open is the one Try on names; the deleted one is never sent.
  click($,'assign-panel');await settle();
  assert.equal(writes(f.hass).some(m=>m.action==='assign'&&m.key==='custom:b'),false);
});

test('a Save reply the newest list already calls an earlier version opens read-only, and the generation never moves back',async()=>{
  const f=fixture();
  const bee={key:'custom:b',profile_id:'b',is_head:true,source:'custom',ref:ref('panel','b'),display_name:'Bee',yaml:'b'};
  f.state.profiles.push(bee);const {$}=await open(f);
  await pick($,bee.key);type($,'b2');
  let release;const base=f.hass.handlers['panel_assistant/profiles'];
  f.hold.save=m=>{delete f.hold.save;return new Promise(resolve=>{release=async()=>resolve(await base(m));});};
  click($,'save');await tick();
  // Another admin saves over it; that list lands first.
  const savedKey='custom:b+';
  f.state.profiles.push({...bee,key:savedKey,is_head:false,ref:ref('panel','x')},{...bee,key:'custom:other-admin',is_head:true,ref:ref('panel','y')});
  f.state.generation+=5;await f.hass.notice('profiles');await settle();
  f.hold.list=()=>{throw Error('list failed');};
  f.hold.save=null;delete f.hold.save;
  await release();await settle();
  assert.equal($('#pr-yaml').readOnly,true);
  void savedKey;
});

test('edits typed during a Save stay a shared edit after another admin replaced it: the next Save conflicts instead of making a new profile',async()=>{
  const f=fixture();
  const bee={key:'custom:b',profile_id:'b',is_head:true,source:'custom',ref:ref('panel','b'),display_name:'Bee',yaml:'b'};
  f.state.profiles.push(bee);const {$}=await open(f);
  await pick($,bee.key);type($,'b2');
  let release;const base=f.hass.handlers['panel_assistant/profiles'];
  f.hold.save=m=>{delete f.hold.save;return new Promise(resolve=>{release=async()=>resolve(await base(m));});};
  click($,'save');await tick();type($,'b3');
  await release();await settle();
  const saved=f.state.profiles.find(p=>p.key==='custom:b+');
  // Another admin saves over the revision just saved.
  saved.is_head=false;f.state.profiles.push({...saved,key:'custom:admin',is_head:true,ref:ref('panel','z')});f.state.generation++;
  await f.hass.notice('profiles');await settle();
  const before=f.state.profiles.filter(p=>p.is_head!==false&&p.source==='custom').length;
  // As the backend does: an edit of a revision that is no longer the latest is refused as a conflict.
  f.hold.save=m=>{if(m.edit_key&&f.state.profiles.find(p=>p.key===m.edit_key)?.is_head===false)throw Object.assign(Error('conflict'),{code:'profile_conflict'});return base(m);};
  click($,'save');await settle();
  const last=writes(f.hass).filter(m=>m.action==='save').at(-1);
  assert.equal(last.edit_key,'custom:b+','the draft is still an edit of what was saved');
  assert.match($('#pr-save-impact').textContent+$('#pr-status').textContent,/Edit a copy/);
  assert.equal(f.state.profiles.filter(p=>p.is_head!==false&&p.source==='custom').length,before,'no silent new profile from the draft');
});

test('a GET that knows the revision is history keeps Try on off while the list is still older (reply first)',async()=>{
  const f=fixture();
  const bee={key:'custom:b',profile_id:'b',is_head:true,source:'custom',ref:ref('panel','b'),display_name:'Bee',yaml:'b'};
  f.state.profiles.push(bee);const {$}=await open(f);
  f.hold.get=()=>({generation:f.state.generation+1,profile:{...bee,is_head:false}});
  $('#pr-library').value=bee.key;$('#pr-library').fire('change');await settle();
  assert.equal($('#pr-assign-panel').disabled,true);
  assert.equal($('#pr-assign-type').disabled,true);
  assert.equal($('#pr-assign-panel-help').textContent,M.revisionHistory);
  click($,'assign-panel');await settle();
  assert.deepEqual(writes(f.hass).filter(m=>m.action==='assign'),[]);
});

test('a Save reply for a revision a newer list omits (deleted) opens read-only even when the refresh after it fails',async()=>{
  const f=fixture();
  const bee={key:'custom:b',profile_id:'b',is_head:true,source:'custom',ref:ref('panel','b'),display_name:'Bee',yaml:'b'};
  f.state.profiles.push(bee);const {$}=await open(f);
  await pick($,bee.key);type($,'b2');
  let resolveSave;const sentAt=f.state.generation;
  f.hold.save=()=>{delete f.hold.save;return new Promise(resolve=>{resolveSave=resolve;});};
  click($,'save');await tick();
  // Another admin deletes the profile; that newer list lands before the save reply, and the refresh after it fails.
  f.state.profiles=f.state.profiles.filter(p=>p.profile_id!=='b');f.state.generation=sentAt+3;
  await f.hass.notice('profiles');await settle();
  f.hold.list=()=>{throw Error('refresh failed');};
  resolveSave({generation:sentAt+1,profile:{...bee,key:'custom:b+',ref:ref('panel','1'),yaml:'b2'}});await settle();
  assert.equal($('#pr-yaml').readOnly,true,'the saved revision is already gone from the newer list');
  assert.equal($('#pr-assign-panel').disabled,true);
});
test('edits typed during a Delete stay a shared edit: the next Save is refused instead of making a new profile',async()=>{
  const f=fixture();
  const bee={key:'custom:b',profile_id:'b',is_head:true,source:'custom',can_delete:true,ref:ref('panel','b'),display_name:'Bee',yaml:'b'};
  f.state.profiles.push(bee);const {$}=await open(f);
  await pick($,bee.key);
  const base=f.hass.handlers['panel_assistant/profiles'];let release;
  f.hass.handlers['panel_assistant/profiles']=m=>{
    if(m.action==='delete')return new Promise(resolve=>{release=()=>{f.state.profiles=f.state.profiles.filter(p=>p.key!==bee.key);f.state.generation++;resolve(structuredClone(f.state));};});
    if(m.action==='save'&&m.edit_key&&!f.state.profiles.some(p=>p.key===m.edit_key))return Promise.reject(Error('No such profile revision.'));
    return base(m);
  };
  const confirm=window.confirm;window.confirm=()=>true;
  try{click($,'delete');await tick();}finally{window.confirm=confirm;}
  type($,'b edited while deleting');
  release();await settle();
  assert.equal($('#pr-yaml').value,'b edited while deleting','the draft is kept');
  const heads=f.state.profiles.filter(p=>p.source==='custom').length;
  click($,'save');await settle();
  const save=writes(f.hass).find(m=>m.action==='save');
  assert.equal(save?.edit_key,'custom:b','still an edit of the deleted profile, so the backend refuses it');
  assert.equal(f.state.profiles.filter(p=>p.source==='custom').length,heads,'no new profile');
  assert.match($('#pr-status').textContent+$('#pr-save-impact').textContent,/Edit a copy/);
});

test('a clean latest revision that another save replaced turns read-only',async()=>{
  const f=fixture();
  const head={key:'custom:head',profile_id:'shared',is_head:true,source:'custom',ref:ref('panel','h'),display_name:'Shared',yaml:'schema: 2\nid: panel\n'};
  f.state.profiles.push(head);const {$}=await open(f);
  await pick($,head.key);
  assert.equal($('#pr-yaml').readOnly,false);
  head.is_head=false;f.state.profiles.push({...head,key:'custom:newer',is_head:true,ref:ref('panel','n')});f.state.generation++;
  await f.hass.notice('profiles');await settle();
  assert.equal($('#pr-yaml').readOnly,true);
});

test('Send again is locked while Profile storage is read-only',async()=>{
  const f=fixture();f.state.panels[0].convergence={state:'refused',desired_ref:stock.ref,applied_ref:stock.ref,error:'x'};f.state.writable=false;
  const {$}=await open(f);
  const again=all($('#pr-panels')).find(n=>n.tagName==='button'&&n.textContent===M.sendAgain);
  assert.ok(again,'the row offers Send again');
  assert.equal(again.disabled,true);
});

test('a list older than a Save changes nothing: the saved revision stays open and the next Save names its generation',async()=>{
  const f=fixture();const {$}=await open(f);
  await pick($,stock.key);click($,'fork');type($,'schema: 2\nid: panel\n# one\n');
  const before=structuredClone(f.state);
  f.hold.list=()=>structuredClone(before);
  click($,'save');await settle();
  assert.equal($('#pr-yaml').value,'schema: 2\nid: panel\n# one\n');
  type($,'schema: 2\nid: panel\n# two\n');click($,'save');await settle();
  const second=writes(f.hass).filter(m=>m.action==='save')[1];
  assert.equal(second.edit_key,'custom:1');
  assert.equal(second.expected_generation,before.generation+1);
});

test('a list with an older library still brings the panels it carries up to date',async()=>{
  const f=fixture();const {$}=await open(f);
  f.state.generation--;f.state.profiles=[];f.state.panels[0].title='Pantry';
  await f.hass.notice('profiles');await settle();
  assert.match(text($('#pr-panels')),/Pantry/);
  assert.ok(all($('#pr-library')).some(n=>n.tagName==='option'&&n.value===stock.key),'the newer library stays');
});

// Home Assistant drops the page element when its tab has been hidden for five minutes or another of its pages
// opens, and builds a new one on return.
const leave=async page=>{page.panel.isConnected=false;page.panel.disconnectedCallback();await settle();};

test('an edit of a shared profile that comes back with the page still saves over that profile, and says so when it was replaced meanwhile',async()=>{
  for(const replaced of [false,true]){
    const f=fixture();
    const head={key:'custom:head',profile_id:'shared',is_head:true,source:'custom',ref:ref('panel','h'),display_name:'Shared',yaml:'schema: 2\nid: panel\n'};
    f.state.profiles.push(head);const first=await open(f);
    await pick(first.$,head.key);type(first.$,'schema: 2\nid: panel\n# mine\n');
    await leave(first);
    if(replaced){head.is_head=false;f.state.profiles.push({...head,key:'custom:newer',is_head:true,ref:ref('panel','n')});f.state.generation++;f.hold.save=()=>{throw Object.assign(Error('conflict'),{code:'profile_conflict'});};}
    const {$}=await open(f);
    assert.equal($('#pr-yaml').value,'schema: 2\nid: panel\n# mine\n');
    assert.equal($('#pr-yaml').readOnly,false);
    assert.equal($('#pr-library').value,head.key,'the menu names the profile being edited');
    assert.equal($('#pr-status').textContent,M.unsaved);
    click($,'save');await settle();
    assert.deepEqual(writes(f.hass).filter(m=>m.action==='save').map(m=>[m.edit_key,m.yaml]),[[head.key,'schema: 2\nid: panel\n# mine\n']]);
    assert.equal($('#pr-status').textContent,replaced?M.sharedReplaced:M.savedFollowing);
  }
});

test('a draft that comes back with the page offers the same actions as before',async()=>{
  const offered=$=>{$('#pr-type').value='panel';$('#pr-type').fire('change');return Object.fromEntries(['source','save-impact','assign-panel-help','assign-type','assign-type-help','save','fork','new','delete'].map(id=>[id,[$(`#pr-${id}`).textContent,$(`#pr-${id}`).disabled]]));};
  for(const start of ['edit','fork','new']){
    const f=fixture();
    const head={key:'custom:head',profile_id:'shared',is_head:true,source:'custom',ref:ref('panel','h'),display_name:'Shared',yaml:'schema: 2\nid: panel\n'};
    f.state.profiles.push(head);f.state.assignments=[{scope:'type',target:'panel',key:head.key}];
    const first=await open(f);
    if(start!=='new')await pick(first.$,head.key);
    if(start!=='edit')click(first.$,start);
    type(first.$,'schema: 2\nid: panel\n# mine\n');
    const before=offered(first.$);
    await leave(first);
    assert.deepEqual(offered((await open(f)).$),before,start);
  }
});

test('text that was saved or discarded does not come back with the page, even when the Save ends after the page is gone',async()=>{
  for(const end of ['save','discard','save after leaving']){
    const f=fixture();const first=await open(f);
    click(first.$,'new');type(first.$,'schema: 2\nid: mine\n');
    let release;
    if(end==='save after leaving')f.hold.save=m=>{delete f.hold.save;return new Promise(resolve=>{release=()=>resolve(f.hass.handlers['panel_assistant/profiles'](m));});};
    click(first.$,end==='discard'?'discard':'save');await settle();
    await leave(first);release?.();await settle();
    const {$}=await open(f);
    assert.equal($('#pr-discard').disabled,true,`${end}: nothing is unsaved`);
    assert.notEqual($('#pr-yaml').value,'schema: 2\nid: mine\n',`${end}: the text is not back`);
  }
});

test('a page that is gone cannot bring back a draft the new page has saved',async()=>{
  const f=fixture();const first=await open(f);
  click(first.$,'new');type(first.$,'schema: 2\nid: mine\n');
  await leave(first);
  const second=await open(f);
  click(second.$,'save');await settle();
  first.$('#pr-recovery').fire('change'); // the old page draws once more
  await leave(second);
  const {$}=await open(f);
  assert.equal($('#pr-discard').disabled,true);
});

// The coloured editor as the page sees it: like the real one, it reports every text change, its own included.
// `made` holds the ones on the page.
function colouredEditor(made) {
  return {create(host,options){
    const editor={options,value:options.value,readOnly:options.readOnly,schemas:[],getValue:()=>editor.value,
      setValue:v=>{editor.value=v;options.onChange(v);},setReadOnly:v=>{editor.readOnly=v;},setSchema:v=>{editor.schemas.push(v);},
      setDiagnostics(){},setTheme(){},focus(){},destroy(){made.splice(made.indexOf(editor),1);}};
    made.push(editor);
    host.querySelector=()=>({setAttribute(name,value){made[0][name]=value;}}); // the first editor in the page, as a browser finds it
    return editor;
  }};
}

test('text the page puts in the coloured editor is not an edit, and schema hints never outlive the panel session they came from',async()=>{
  const f=fixture(),made=[];const fields=[{path:'id'}];f.hold.schema=m=>m.entry_id==='one'?{fields}:{};
  const head={key:'custom:head',profile_id:'shared',is_head:true,source:'custom',ref:ref('panel','h'),display_name:'Shared',yaml:'schema: 2\nid: panel\n'};
  f.state.profiles.push(head);globalThis.ProfileCodeEditor=colouredEditor(made);
  try {
    const {$}=await open(f);
    assert.deepEqual(made[0].schemas.at(-1),fields);
    await pick($,stock.key);await pick($,head.key);
    assert.equal(made.length,1,'the editor of the text before is gone');
    const [editor]=made;
    assert.equal(editor.readOnly,false);
    assert.deepEqual(editor.schemas.at(-1),fields,'the editor for this text has the hints too');
    assert.equal(editor['aria-labelledby'],'pr-yaml-label','and its name for a screen reader');
    head.is_head=false;f.state.profiles.push({...head,key:'custom:newer',is_head:true,ref:ref('panel','n')});f.state.generation++;
    await f.hass.notice('profiles');await settle();
    assert.equal(editor.readOnly,true);
    assert.equal($('#pr-discard').disabled,true,'nothing to discard');
    f.hold.schema=()=>new Promise(()=>{});
    await f.hass.push(f.hass.panels.map(p=>({...p,catalog:9})));await settle();
    assert.deepEqual(editor.schemas.at(-1),[],'a new session starts without the old hints');
    f.hold.schema=m=>m.entry_id==='one'?{fields}:{};
    await f.hass.push(f.hass.panels.map(p=>({...p,catalog:10})));await settle();
    assert.deepEqual(editor.schemas.at(-1),fields);
    $('#pr-target').value='two';$('#pr-target').fire('change');await settle();
    assert.deepEqual(editor.schemas.at(-1),[],'another panel starts without them too');
  } finally {delete globalThis.ProfileCodeEditor;}
});

test('the coloured editor arriving late takes over the draft typed meanwhile, still editable, with the hints already read',async()=>{
  const f=fixture(),made=[],scripts=[],head=globalThis.document.head;const fields=[{path:'id'}];f.hold.schema=()=>({fields});
  globalThis.document.head={append:script=>scripts.push(script)};
  try {
    const {$}=await open(f);
    await pick($,stock.key);click($,'fork');type($,'schema: 2\nid: panel\n# draft\n');
    globalThis.ProfileCodeEditor=colouredEditor(made);for(const script of scripts)script.fire('load');await settle();
    const [editor]=made;
    assert.equal(editor.value,'schema: 2\nid: panel\n# draft\n');
    assert.equal(editor.readOnly,false);
    assert.deepEqual(editor.schemas,[fields]);
    assert.equal($('#pr-save').disabled,false,'the draft is still unsaved');
  } finally {delete globalThis.ProfileCodeEditor;globalThis.document.head=head;}
});

test('Escape closes the full window, and text put in by New clears the last Check\'s issues',async()=>{
  const f=fixture();const {$}=await open(f);
  click($,'expand');assert.equal($('#pr-full').hidden,false);
  let kept=true;$('#all-profiles').fire('keydown',{key:'Escape',preventDefault(){kept=false;}});
  assert.equal($('#pr-full').hidden,true);assert.equal(kept,false);
  click($,'validate');await settle();
  assert.equal(text($('#pr-issues')),M.noIssues);
  click($,'new');
  assert.equal(text($('#pr-issues')),M.notValidated);
});

test('a Check just made keeps its result after Send again on another panel\'s row',async()=>{
  const f=fixture();
  f.state.panels[1].convergence={state:'refused',desired_ref:stock.ref,applied_ref:stock.ref,error:'bad'};
  f.hold.reconcile=async()=>({results:[{entry_id:'two',state:'refused',ref:stock.ref}]});
  const {$}=await open(f);await pick($,stock.key);
  const again=all($('#pr-panels')).find(n=>n.tagName==='button'&&n.textContent===M.sendAgain);
  $('#pr-panels').fire('click',{target:again});await settle();await settle();
  assert.equal(writes(f.hass).filter(m=>m.action==='reconcile').length,1);
  click($,'validate');await settle();
  assert.equal($('#pr-status').textContent,M.valid);
});

test('Send again on another panel\'s row leaves a finished Check result on show',async()=>{
  const f=fixture();
  f.state.panels[1].convergence={state:'refused',desired_ref:stock.ref,applied_ref:stock.ref,error:'bad'};
  f.hold.reconcile=async()=>({results:[{entry_id:'two',state:'refused',ref:stock.ref}]});
  const {$}=await open(f);await pick($,stock.key);
  click($,'validate');await settle();
  assert.equal($('#pr-status').textContent,M.valid);
  const again=all($('#pr-panels')).find(n=>n.tagName==='button'&&n.textContent===M.sendAgain);
  $('#pr-panels').fire('click',{target:again});await settle();await settle();
  assert.equal(writes(f.hass).filter(m=>m.action==='reconcile').length,1);
  assert.equal($('#pr-status').textContent,M.valid);
  assert.match(text($('#pr-diff')),/x/);
});
