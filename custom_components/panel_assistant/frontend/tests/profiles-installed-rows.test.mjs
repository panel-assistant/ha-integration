// The Profiles page's two row lists: the profiles on one panel (what it runs, is switching to, or matches its
// hardware; one row per profile), and every panel with its stored choice and reported state.
import test from 'node:test';
import assert from 'node:assert/strict';
import './fixtures/sidebar-harness.mjs';
import { frontendMessages } from '../src/frontend-localization.mjs';
import { installedFacts, installedRows, matchRefKey, panelRowFacts } from '../src/profiles-rows.mjs';

const row=(id,letter,flags={},origin='bundled')=>({ref:{id,revision:letter.repeat(64)},display_name:id,origin,compatible:true,...flags});
const shown=catalog=>installedRows(catalog).map(p=>`${p.origin}:${p.ref.id}@${p.ref.revision[0]}`);

test('installedRows lists what a panel runs, switches to or matches, once per profile',()=>{
  const table=[
    ['one match on Auto',
      [row('nspanel','a',{active:true,matches_this_device:true}),row('tpa10','b'),row('wf1589t','c')],
      ['bundled:nspanel@a']],
    ['two equal matches plus generic running: running first, then by name',
      [row('zeta','a',{matches_this_device:true}),row('alpha','b',{matches_this_device:true}),row('generic','c',{active:true})],
      ['bundled:generic@c','bundled:alpha@b','bundled:zeta@a']],
    ['a pinned non-matching profile plus the matching supplied one',
      [row('nspanel','a',{matches_this_device:true}),row('mine','d',{active:true},'imported')],
      ['imported:mine@d','bundled:nspanel@a']],
    ['several revisions of one custom id: the running one is kept',
      [row('mine','a',{matches_this_device:true,imported_at:'2026-03'},'imported'),row('mine','b',{active:true,imported_at:'2026-01'},'imported'),row('mine','c',{matches_this_device:true,imported_at:'2026-02'},'imported')],
      ['imported:mine@b']],
    ['several revisions of one custom id, none running: the newest, even over one being switched to',
      [row('mine','a',{matches_this_device:true,imported_at:'2026-03'},'imported'),row('mine','b',{selected:true,imported_at:'2026-01'},'imported')],
      ['imported:mine@a']],
    ['several revisions of one custom id, none running: the newest',
      [row('mine','a',{matches_this_device:true,imported_at:'2026-01'},'imported'),row('mine','b',{matches_this_device:true,imported_at:'2026-03'},'imported'),row('mine','c',{matches_this_device:true,imported_at:'2026-02'},'imported')],
      ['imported:mine@b']],
    ['a custom copy keeping its supplied profile\'s id shows beside it',
      [row('nspanel','a',{matches_this_device:true}),row('nspanel','b',{active:true},'imported')],
      ['imported:nspanel@b','bundled:nspanel@a']],
    ['flagless rows show nothing',
      [row('nspanel','a'),row('mine','b',{matches_this_device:false,active:false,selected:false},'imported')],
      []],
  ];
  for(const [name,profiles,expected] of table)assert.deepEqual(shown({profiles}),expected,name);
  assert.deepEqual(installedRows(null),[],'no catalogue');
  assert.deepEqual(installedRows({}),[],'a catalogue without profiles');
});

const M=frontendMessages('profiles','en');
const kept=(key,id,letter,source,flags={})=>({key,ref:{id,revision:letter.repeat(64)},source,display_name:key,...flags});
const library=(profiles,assignments=[])=>({profiles,assignments,profile:key=>profiles.find(p=>p.key===key)??null,typeName:type=>type});

test('an installed row offers only what can be done with it, and says why it is listed',()=>{
  const facts=(profiles,held,mode='auto')=>installedFacts({profiles,selection:{mode}},{library:library(held),fresh:true,rules:null,messages:M});
  const supplied=row('nspanel','a',{matches_this_device:true}),custom=row('mine','b',{matches_this_device:true},'imported');
  const offers=([one])=>[one.capture&&'copy',one.use&&'use'].filter(Boolean);
  assert.deepEqual(offers(facts([supplied],[kept('s','nspanel','a','stock')])),['use']);
  assert.deepEqual(offers(facts([supplied],[])),[],'a supplied profile the library lacks is neither copied nor used');
  assert.deepEqual(offers(facts([custom],[])),['copy']);
  assert.deepEqual(offers(facts([custom],[kept('c','mine','b','custom',{is_head:false})])),[],'an earlier version is kept, but not assigned');
  assert.deepEqual(offers(facts([{...custom,active:true}],[kept('c','mine','b','custom')])),[],'it already runs');
  const why=(flags,mode)=>facts([{...supplied,...flags}],[],mode)[0].why;
  assert.deepEqual([why({active:true},'pinned'),why({active:true},'auto'),why({selected:true}),why({})],[M.rowPinned,M.rowAuto,M.rowSelected,M.rowMatches]);
});

test('a panel row offers current custom profiles, supplied ones that match it, and the one it is set to',()=>{
  const held=[kept('custom','mine','a','custom'),kept('earlier','mine','b','custom',{is_head:false}),kept('match','nspanel','c','stock'),kept('other','tpa10','d','stock')];
  const catalog={profiles:[row('nspanel','c',{matches_this_device:true})]};
  const observations={of:()=>({fresh:true,catalog})};
  const facts=(assignments,panel={},observed=null)=>panelRowFacts({entry_id:'one',title:'One',online:true,...panel},{library:library(held,assignments),observations,observed,messages:M});
  assert.deepEqual(facts([]).choices.map(([key])=>key),['custom','match']);
  const set=facts([{scope:'panel',target:'one',key:'other'}]);
  assert.deepEqual([set.value,set.choices.map(([key])=>key)],['other',['custom','match','other']]);
  // The Check panel's newer reading replaces the listed one only when both are about the same wanted profile.
  const wanted=held[0].ref,listed={convergence:{state:'pending',desired_ref:wanted}};
  assert.equal(facts([],listed,{state:'refused',desired_ref:wanted}).chip,M.stateRefused);
  assert.equal(facts([],listed,{state:'refused',desired_ref:held[2].ref}).chip,M.statePending);
});

test('Send again needs the refusal in the stored state, or a current reading of the panel',()=>{
  const wanted={id:'nspanel',revision:'c'.repeat(64)};
  const again=(state,phase,fresh,error)=>{
    const catalog={profiles:[],active:{ref:wanted},activation:{state:phase}};
    // The rows keep the last known reading; asked plainly, the same panel is current only while it is fresh.
    const observations={of:(entry,options)=>({fresh:options?.rows?true:fresh,catalog})};
    return panelRowFacts({entry_id:'one',title:'One',online:true,convergence:{state,desired_ref:wanted,applied_ref:wanted,error}},
      {library:library([]),observations,observed:null,messages:M}).again;
  };
  assert.equal(again('refused','active',false),true);
  assert.equal(again('applied','active',true,'Transfer refused'),true);
  assert.equal(again('applied','active',false,'Transfer refused'),false);
  assert.equal(again('rejected','active',true),false,'a rejected profile would be rejected again');
});

test('a match rule explains only the supplied profile, never a custom copy of the same revision',()=>{
  const supplied=row('nspanel','a',{matches_this_device:true}),copy=row('nspanel','a',{matches_this_device:true},'imported');
  const rules=new Map([[matchRefKey(supplied.ref),{predicates:[{field:'model',op:'equals',actual:'NSPanel',value:'NSPanel'}]}]]);
  const facts=installedFacts({profiles:[supplied,copy]},{library:library([]),fresh:true,rules,messages:M});
  assert.deepEqual(facts.map(item=>[item.bundled,item.matchedRule!=='']),[[true,true],[false,false]]);
});
