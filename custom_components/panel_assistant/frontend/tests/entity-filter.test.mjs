import test from 'node:test';
import assert from 'node:assert/strict';
import { markup, tick, fakeHass, mount, store } from './fixtures/sidebar-harness.mjs';
import { frontendMessages } from '../src/frontend-localization.mjs';

const M = frontendMessages('entityFilter', 'en');
const PREFIX = 'panel_assistant/entity_filter/';
const EVIL = '<img src=x onerror=alert(1)>';
const click = element => element.fire('click', { button: 0, preventDefault() {} });
const settle = async () => { await tick(); await tick(); await tick(); };

function document(changes = {}) {
  return {
    dashboard: 'lovelace', title: EVIL, revision: 1, analysis_available: true,
    analyzed_at: '2026-11-12T12:00:00Z', static: ['light.kitchen', 'sensor.indoor'], candidates: ['sensor.future'],
    pins: [], exclusions: [], findings: [{ id: 'f1', type: 'selector_over_budget', view: 'Kitchen', source: 'views[0].cards[2]', reason: EVIL, size: 501, limit: 250, acknowledged: false }],
    preview: ['light.kitchen', 'sensor.indoor'], prototype: true, serving: false, ...changes,
  };
}

function server(hass = fakeHass(), initial = document()) {
  let held = structuredClone(initial);
  hass.states = { 'light.kitchen': { attributes: { friendly_name: EVIL } } };
  hass.handlers[PREFIX + 'list'] = () => ({ available: true, dashboards: [{ dashboard: 'lovelace', title: EVIL }, { dashboard: 'rooms', title: 'Rooms' }] });
  hass.handlers[PREFIX + 'get'] = message => ({ ...structuredClone(held), dashboard: message.dashboard });
  hass.handlers[PREFIX + 'analyze'] = message => ({ ...structuredClone(held), dashboard: message.dashboard, analyzed_at: '2026-11-12T13:00:00Z', revision: held.revision + 1 });
  hass.handlers[PREFIX + 'update'] = message => {
    held = { ...held, revision: held.revision + 1, pins: message.pins, exclusions: message.exclusions,
      findings: held.findings.map(finding => ({ ...finding, acknowledged: message.acknowledged.includes(finding.id) })) };
    return structuredClone(held);
  };
  return { hass, set: value => { held = structuredClone(value); } };
}

const mode = ($, id) => $('#ef-entities').children.find(row => row.children[1].children[0].getAttribute('data-entity') === id)?.children[1].children[0];
const changeMode = ($, id, value) => { const select = mode($, id); select.value = value; select.fire('change', { target: select }); };

test('All panels Entity filter opens real dashboard data, safely shows findings and searches candidates', async () => {
  markup.length = 0;
  const { hass } = server();
  const { $, subs } = await mount(hass, false, '/all/entities');
  await settle();
  assert.equal($('#tab-entities').getAttribute('href'), '/panel-assistant/all/entities');
  assert.equal($('#tab-entities').getAttribute('aria-current'), 'page');
  assert.equal($('#all-entities').hidden, false);
  assert.equal(subs.some(sub => sub.message.type === 'panel_assistant/embed_session'), false);
  assert.deepEqual(hass.ws.filter(message => message.type.startsWith(PREFIX)), [{ type: PREFIX + 'list' }, { type: PREFIX + 'get', dashboard: 'lovelace' }]);
  assert.equal($('#ef-dashboard').children[0].textContent, EVIL);
  assert.equal($('#ef-entities').children.length, 3);
  assert.equal(mode($, 'light.kitchen').value, 'automatic');
  assert.equal($('#ef-findings').children[0].children[0].children[1].textContent, EVIL);
  assert.equal($('#ef-findings').children[0].children[0].children[3].textContent, 'Size: 501 · limit: 250');
  assert.ok($('#ef-notice').textContent.includes('Panel entity filters are unchanged'));
  assert.ok(!markup.some(html => html.includes(EVIL)), 'names and findings are always text');
  $('#ef-search').value = 'future'; $('#ef-search').fire('input', { target: $('#ef-search') });
  assert.equal($('#ef-entities').children.length, 1);
  assert.equal($('#ef-entities').children[0].children[0].children[1].textContent, M.candidate);
  $('#ef-dashboard').value = 'rooms'; $('#ef-dashboard').fire('change', { target: $('#ef-dashboard') });
  await settle();
  assert.deepEqual(hass.ws.at(-1), { type: PREFIX + 'get', dashboard: 'rooms' });
});

test('mode edits confirm exclusions of configuration references and save pins, exclusions and acknowledgement at one revision', async () => {
  const { hass } = server(); const { $ } = await mount(hass, false, '/all/entities'); await settle();
  const confirmations = [];
  window.confirm = text => { confirmations.push(text); return false; };
  changeMode($, 'light.kitchen', 'excluded');
  assert.equal(mode($, 'light.kitchen').value, 'automatic');
  assert.equal($('#ef-save').disabled, true);
  assert.ok(confirmations[0].includes('light.kitchen'));
  window.confirm = () => true;
  changeMode($, 'light.kitchen', 'excluded');
  $('#ef-add-id').value = 'switch.manual'; click($('#ef-add'));
  assert.equal(mode($, 'switch.manual').value, 'pinned');
  const acknowledgement = $('#ef-findings').children[0].children.at(-1).children[0];
  acknowledgement.checked = true; acknowledgement.fire('change');
  click($('#ef-save')); await settle();
  assert.deepEqual(hass.ws.find(message => message.type === PREFIX + 'update'), {
    type: PREFIX + 'update', dashboard: 'lovelace', revision: 1, pins: ['switch.manual'], exclusions: ['light.kitchen'], acknowledged: ['f1'], confirm_exclusions: true,
  });
  assert.equal($('#ef-status').textContent, M.saved);
  assert.equal($('#ef-save').disabled, true);
});

test('a revision conflict keeps owner edits and fresh unrelated server edits for review before a second save', async () => {
  const current = server(); const { hass } = current; const { $ } = await mount(hass, false, '/all/entities'); await settle();
  $('#ef-add-id').value = 'switch.mine'; click($('#ef-add'));
  current.set(document({ revision: 2, pins: ['switch.theirs'] }));
  const update = hass.handlers[PREFIX + 'update']; let first = true;
  hass.handlers[PREFIX + 'update'] = message => {
    if (first) { first = false; throw { code: 'stale_revision' }; }
    return update(message);
  };
  click($('#ef-save')); await settle();
  assert.equal($('#ef-status').textContent, M.conflict);
  assert.equal($('#ef-save').disabled, false);
  assert.equal(hass.ws.filter(message => message.type === PREFIX + 'update').length, 1, 'a conflict never silently retries');
  $('#ef-search').value = ''; $('#ef-search').fire('input', { target: $('#ef-search') });
  assert.equal(mode($, 'switch.mine').value, 'pinned');
  assert.equal(mode($, 'switch.theirs').value, 'pinned');
  click($('#ef-save')); await settle();
  assert.equal(hass.ws.at(-1).revision, 2);
  assert.deepEqual(hass.ws.at(-1).pins, ['switch.mine', 'switch.theirs']);
});

test('first analysis is automatic once, later refresh failures preserve the previous result and edits', async () => {
  const { hass } = server(fakeHass(), document({ analyzed_at: null, analysis_available: false, static: [], candidates: [], findings: [] }));
  hass.handlers[PREFIX + 'analyze'] = () => document({ revision: 2 });
  const { $ } = await mount(hass, false, '/all/entities'); await settle();
  assert.equal(hass.ws.filter(message => message.type === PREFIX + 'analyze').length, 1);
  $('#ef-add-id').value = 'switch.manual'; click($('#ef-add'));
  hass.handlers[PREFIX + 'analyze'] = () => document({ revision: 3, analysis_available: false, error: 'unsupported layout' });
  click($('#ef-analyze')); await settle();
  assert.equal($('#ef-status').textContent, M.unavailable);
  $('#ef-search').value = ''; $('#ef-search').fire('input', { target: $('#ef-search') });
  assert.equal(mode($, 'light.kitchen').value, 'automatic');
  assert.equal(mode($, 'switch.manual').value, 'pinned');
  assert.equal($('#ef-save').disabled, false);
});

test('invalid manual ids cannot be saved and dashboard changes retain unsaved edits when cancelled', async () => {
  const { hass } = server(); const { $ } = await mount(hass, false, '/all/entities'); await settle();
  $('#ef-add-id').value = 'LIGHT.invalid'; click($('#ef-add'));
  assert.equal($('#ef-status').textContent, M.invalidEntity);
  assert.equal($('#ef-save').disabled, true);
  $('#ef-add-id').value = 'switch.mine'; click($('#ef-add'));
  window.confirm = () => false;
  $('#ef-dashboard').value = 'rooms'; $('#ef-dashboard').fire('change', { target: $('#ef-dashboard') });
  await settle();
  assert.equal($('#ef-dashboard').value, 'lovelace');
  assert.equal(mode($, 'switch.mine').value, 'pinned');
  click($('#ef-discard'));
  assert.equal($('#ef-save').disabled, true);
  assert.equal(mode($, 'switch.mine'), undefined);
});

test('large results are paged and an unavailable dashboard layout is explicit', async () => {
  const { hass } = server(fakeHass(), document({ static: Array.from({ length: 205 }, (_, n) => `sensor.item_${String(n).padStart(3, '0')}`), candidates: [], findings: [] }));
  const { $ } = await mount(hass, false, '/all/entities'); await settle();
  assert.equal($('#ef-entities').children.length, 100);
  assert.equal($('#ef-page').textContent, '1–100 of 205');
  click($('#ef-next')); click($('#ef-next'));
  assert.equal($('#ef-entities').children.length, 5);
  assert.equal($('#ef-page').textContent, '201–205 of 205');
  assert.equal($('#ef-next').disabled, true);
  const offline = fakeHass(); offline.handlers[PREFIX + 'list'] = () => ({ available: false, error: 'changed Core layout' });
  const unavailable = await mount(offline, false, '/all/entities'); await settle();
  assert.equal(unavailable.$('#ef-status').textContent, M.unavailable);
  assert.equal(unavailable.$('#ef-analyze').disabled, true);
});

test('Enter in the entity id field pins the entity and Save sends it', async () => {
  const { hass } = server(); const { $ } = await mount(hass, false, '/all/entities'); await settle();
  $('#ef-add-id').value = 'switch.mine';
  $('#ef-add-id').fire('keydown', { key: 'Enter', preventDefault() {} });
  assert.equal(mode($, 'switch.mine').value, 'pinned');
  click($('#ef-save')); await settle();
  assert.deepEqual(hass.ws.find(m => m.type === PREFIX + 'update').pins, ['switch.mine']);
});

test('Previous returns to the earlier page of entities', async () => {
  const { hass } = server(fakeHass(), document({ static: Array.from({ length: 150 }, (_, n) => `sensor.item_${String(n).padStart(3, '0')}`), candidates: [], findings: [] }));
  const { $ } = await mount(hass, false, '/all/entities'); await settle();
  click($('#ef-next'));
  assert.equal($('#ef-page').textContent, '101–150 of 150');
  click($('#ef-previous'));
  assert.equal($('#ef-page').textContent, '1–100 of 150');
  assert.equal($('#ef-previous').disabled, true);
});

test('entities come first and open; findings and dashboard detail start closed, say their count and remember each viewer', async () => {
  store.clear();
  const { hass } = server(); const { $ } = await mount(hass, false, '/all/entities'); await settle();
  assert.equal($('#ef-entities-card').open, true);
  assert.equal($('#ef-findings-card').open, false);
  assert.equal($('#ef-detail').open, false);
  assert.equal($('#ef-about').open, false);
  assert.equal($('#ef-findings-count').textContent, '1');
  assert.equal($('#ef-about-label').textContent, M.about);
  assert.equal($('#ef-entities').children[0].children[1].getAttribute('class'), 'fctl');
  assert.equal($('#ef-findings').children[0].children[0].getAttribute('class'), 'flabel');
  $('#ef-findings-card').open = true; $('#ef-findings-card').fire('toggle');
  $('#ef-entities-card').open = false; $('#ef-entities-card').fire('toggle');
  const again = await mount(server().hass, false, '/all/entities'); await settle();
  assert.equal(again.$('#ef-findings-card').open, true);
  assert.equal(again.$('#ef-entities-card').open, false);
  assert.equal(again.$('#ef-detail').open, false);
  store.clear();
});

test('the page opens with default sections when storage throws', async () => {
  const saved = globalThis.localStorage;
  globalThis.localStorage = { getItem() { throw Error('blocked'); }, setItem() { throw Error('blocked'); } };
  try {
    const { hass } = server(); const { $ } = await mount(hass, false, '/all/entities'); await settle();
    assert.equal($('#ef-entities-card').open, true);
    assert.equal($('#ef-findings-card').open, false);
    $('#ef-detail').open = true; $('#ef-detail').fire('toggle');
    assert.equal($('#ef-entities').children.length, 3);
  } finally { globalThis.localStorage = saved; }
});
