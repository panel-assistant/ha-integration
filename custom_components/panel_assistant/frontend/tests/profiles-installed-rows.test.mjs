// Profiles on this panel: what the panel runs, is switching to, or matches its hardware; one row per profile.
import test from 'node:test';
import assert from 'node:assert/strict';
import './fixtures/sidebar-harness.mjs';
import { installedRows } from '../src/profiles-library.mjs';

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
