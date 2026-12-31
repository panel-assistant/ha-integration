import test from 'node:test';
import assert from 'node:assert/strict';
import { markup, tick, fakeHass, mount as mountSidebar, store } from './fixtures/sidebar-harness.mjs';
import { DOCUMENT, PREFIX, EVIL, PROOF, fail, entity, document, server, openSets } from './fixtures/entity-filter-document.mjs';
import { frontendMessages } from '../src/frontend-localization.mjs';

const M = frontendMessages('entityFilter', 'en');
const mounted = [];
const mount = async (...args) => { const view = await mountSidebar(...args); mounted.push(view.panel); return view; };
test.beforeEach(() => { window.confirm = () => true; });
test.afterEach(() => { for (const panel of mounted.splice(0)) { panel.isConnected = false; panel.disconnectedCallback(); } });
const click = element => element.fire('click', { button: 0, preventDefault() {} });
const settle = async () => { await tick(); await tick(); await tick(); };
const descendants = element => [element, ...element.children.flatMap(descendants)];
// Fact lines hold each fact and its separator in their own spans; compare the text with spacing collapsed.
const plain = value => String(value ?? '').replace(/\s+/g, ' ').trim();
const textOf = element => plain(descendants(element).map(child => child.textContent).join(' '));
const mode = ($, id) => descendants($('#ef-entities')).find(element => element.getAttribute('data-entity') === id);
const changeMode = ($, id, value) => { const select = mode($, id); assert.ok(select, `missing entity ${id}`); select.value = value; select.fire('change', { target: select }); };
const selectDashboard = ($, value) => { $('#ef-dashboard').value = value; $('#ef-dashboard').fire('change', { target: $('#ef-dashboard') }); };
const add = ($, id, enter = false) => { $('#ef-add-id').value = id; enter ? $('#ef-add-id').fire('keydown', { key: 'Enter', preventDefault() {} }) : click($('#ef-add')); };
const calls = hass => hass.ws.filter(message => message.type.startsWith(PREFIX));
const writes = hass => hass.ws.filter(message => message.type === DOCUMENT + 'set_mode');
const reads = hass => hass.ws.filter(message => message.type === DOCUMENT + 'get');

// Each case mounts the real sidebar and EntityFilter consumer; the WS host is a wire fixture.
test('All panels opens authoritative documents, safely renders diagnostics and keeps findings read-only', async () => {
  markup.length = 0;
  const { hass } = server(); const { $, subs } = await mount(hass, false, '/all/entities'); await settle();
  assert.equal($('#tab-entities').getAttribute('href'), '/panel-assistant/all/entities');
  assert.equal($('#tab-entities').getAttribute('aria-current'), 'page');
  assert.equal($('#all-entities').hidden, false);
  assert.equal(subs.some(sub => sub.message.type === 'panel_assistant/embed_session'), false);
  assert.deepEqual(calls(hass).map(message => message.type), [DOCUMENT + 'list', DOCUMENT + 'get']);
  assert.equal(reads(hass)[0].dashboard, 'lovelace');
  assert.equal($('#ef-entities').children.length, 3);
  assert.equal(mode($, 'light.kitchen').value, 'automatic');
  assert.ok(textOf($('#ef-entities')).includes(EVIL));
  await openSets($, settle);
  assert.ok(textOf($('#ef-findings')).includes(EVIL));
  assert.ok(textOf($('#ef-findings')).includes('View Kitchen · card 3'));
  assert.deepEqual(descendants($('#ef-findings')).filter(element => ['input', 'button', 'select'].includes(element.tagName))
    .map(element => element.getAttribute('data-action')), ['dismiss_set'], 'a set offers only its own Dismiss');
  assert.ok(!markup.some(html => html.includes(EVIL)), 'names and findings are text, never markup');
  assert.equal(writes(hass).length, 0);
});

test('an immediate one-ID edit survives reload and uses edit_revision, not analysis revision', async () => {
  const { hass } = server(); const { $ } = await mount(hass, false, '/all/entities'); await settle();
  changeMode($, 'sensor.future', 'pinned'); await settle();
  assert.deepEqual(writes(hass), [{ type: DOCUMENT + 'set_mode', dashboard: 'lovelace', incarnation: 'incarnation-lovelace', edit_revision: 4, entity_id: 'sensor.future', mode: 'pinned' }]);
  assert.equal(mode($, 'sensor.future').value, 'pinned');
  assert.equal($('#ef-status').getAttribute('data-kind'), 'ok');
  assert.match($('#ef-status').textContent, /stored|saved/i);
  assert.doesNotMatch($('#ef-status').textContent, /applied|serving/i);
  // The choice goes on to the panels, so neither the result nor the notice may say their filters stay as they were.
  for (const said of [$('#ef-status').textContent, $('#ef-notice').textContent]) assert.doesNotMatch(said, /unchanged|do not change/i);
  const again = await mount(hass, false, '/all/entities'); await settle();
  assert.equal(mode(again.$, 'sensor.future').value, 'pinned');
  changeMode(again.$, 'sensor.future', 'automatic'); await settle();
  assert.equal(writes(hass)[1].edit_revision, 5);
});

test('one in-flight edit serializes controls and a later deliberate edit uses the stored revision', async () => {
  const current = server(); const { hass } = current; const { $ } = await mount(hass, false, '/all/entities'); await settle();
  let release;
  hass.handlers[DOCUMENT + 'set_mode'] = message => new Promise(resolve => { release = () => resolve(current.write(message)); });
  const original = mode($, 'sensor.future');
  changeMode($, 'sensor.future', 'pinned');
  assert.equal(mode($, 'light.kitchen').disabled, true);
  assert.ok($('#ef-entities').children.every(line => line.pick.disabled), 'no entity can be ticked meanwhile');
  assert.equal($('#ef-add').disabled, true);
  original.value = 'excluded'; original.fire('change', { target: original });
  assert.equal(writes(hass).length, 1, 'an already queued event cannot open another write');
  release(); await settle();
  hass.handlers[DOCUMENT + 'set_mode'] = current.write;
  changeMode($, 'sensor.indoor', 'pinned'); await settle();
  assert.equal(writes(hass).length, 2);
  assert.equal(writes(hass)[1].edit_revision, 5);
});

test('unknown IDs reach authoritative validation and never appear saved after rejection', async () => {
  const { hass } = server(); const { $ } = await mount(hass, false, '/all/entities'); await settle();
  add($, 'switch.unknown'); await settle();
  assert.equal(writes(hass).length, 1);
  assert.equal(writes(hass)[0].entity_id, 'switch.unknown');
  assert.equal(mode($, 'switch.unknown'), undefined);
  assert.equal($('#ef-status').getAttribute('data-kind'), 'error');
  assert.notEqual($('#ef-status').textContent, M.saved);
});

test('a registry-only ID absent from hass.states can be pinned through Enter and survives reload', async () => {
  const { hass } = server(); const { $ } = await mount(hass, false, '/all/entities'); await settle();
  assert.equal(hass.states['switch.registry_only'], undefined);
  add($, 'switch.registry_only', true); await settle();
  assert.equal(writes(hass).length, 1);
  assert.equal(writes(hass)[0].entity_id, 'switch.registry_only');
  assert.equal(writes(hass)[0].mode, 'pinned');
  const again = await mount(hass, false, '/all/entities'); await settle();
  assert.equal(mode(again.$, 'switch.registry_only').value, 'pinned');
});

test('Automatic removes old manual intent for a disappeared entity', async () => {
  const { hass } = server({ documents: [document({ entities: [entity('switch.gone', { pinned: true, manual: { mode: 'pinned', actor: 'owner', at: 'yesterday' } })] })], present: [] });
  const { $ } = await mount(hass, false, '/all/entities'); await settle();
  assert.equal(mode($, 'switch.gone').value, 'pinned');
  changeMode($, 'switch.gone', 'automatic'); await settle();
  assert.deepEqual(writes(hass).map(({ entity_id, mode }) => ({ entity_id, mode })), [{ entity_id: 'switch.gone', mode: 'automatic' }]);
  const again = await mount(hass, false, '/all/entities'); await settle();
  assert.equal(mode(again.$, 'switch.gone'), undefined);
  assert.equal($('#ef-status').getAttribute('data-kind'), 'ok');
});

test('a stale edit revision requires explicit reload and never replays the rejected edit', async () => {
  const current = server(); const { hass } = current; const { $ } = await mount(hass, false, '/all/entities'); await settle();
  current.get('lovelace').edit_revision = 5;
  changeMode($, 'sensor.future', 'pinned'); await settle();
  assert.equal(writes(hass).length, 1);
  assert.equal($('#ef-status').getAttribute('data-kind'), 'error');
  assert.equal($('#ef-add').disabled, true);
  assert.equal(reads(hass).length, 1, 'no automatic conflict merge or reload');
  click($('#ef-reload')); await settle();
  assert.equal(writes(hass).length, 1, 'reload never replays intent');
  assert.equal(mode($, 'sensor.future').value, 'automatic');
  changeMode($, 'sensor.future', 'pinned'); await settle();
  assert.equal(writes(hass).length, 2);
  assert.equal(writes(hass)[1].edit_revision, 5);
});

test('canceling static exclusion sends zero writes; confirmation sends exactly that ID and its proof', async () => {
  const { hass } = server(); const { $ } = await mount(hass, false, '/all/entities'); await settle();
  const prompts = [];
  window.confirm = text => { prompts.push(text); return false; };
  changeMode($, 'light.kitchen', 'excluded'); await settle();
  assert.equal(writes(hass).length, 0);
  assert.equal(mode($, 'light.kitchen').value, 'automatic');
  assert.ok(prompts[0].includes('light.kitchen'));
  window.confirm = text => { prompts.push(text); return true; };
  changeMode($, 'light.kitchen', 'excluded'); await settle();
  assert.deepEqual(writes(hass), [{ type: DOCUMENT + 'set_mode', dashboard: 'lovelace', incarnation: 'incarnation-lovelace', edit_revision: 4, entity_id: 'light.kitchen', mode: 'excluded', exclusion_confirmation: PROOF }]);
  assert.equal(mode($, 'light.kitchen').value, 'excluded');
});

test('rejected static confirmation never produces saved state or an automatic retry', async () => {
  const current = server(); const { hass } = current; const { $ } = await mount(hass, false, '/all/entities'); await settle();
  current.get('lovelace').entities[0].exclusion_confirmation = 'd'.repeat(64);
  window.confirm = () => true;
  changeMode($, 'light.kitchen', 'excluded'); await settle();
  assert.equal(writes(hass).length, 1);
  assert.equal(writes(hass)[0].exclusion_confirmation, PROOF);
  assert.equal($('#ef-status').getAttribute('data-kind'), 'error');
  assert.notEqual($('#ef-status').textContent, M.saved);
});

test('bounded list and entity pages use incarnation and snapshot for next and previous', async () => {
  const entities = Array.from({ length: 205 }, (_, n) => entity(`sensor.item_${String(n).padStart(3, '0')}`, { candidate: true }));
  const dashboards = Array.from({ length: 100 }, (_, n) => document({ dashboard: `rooms_${n}`, incarnation: `incarnation-rooms-${n}` }));
  const { hass } = server({ documents: [document({ entities, findings: [] }), ...dashboards] });
  const { $ } = await mount(hass, false, '/all/entities'); await settle();
  assert.equal($('#ef-dashboard').children.length, 101);
  assert.deepEqual(calls(hass).filter(message => message.type === DOCUMENT + 'list').map(message => message.offset ?? 0), [0, 100]);
  assert.equal($('#ef-entities').children.length, 100);
  assert.equal($('#ef-page').textContent, '1–100 of 205');
  click($('#ef-next')); await settle();
  assert.equal($('#ef-page').textContent, '101–200 of 205');
  const second = reads(hass)[1];
  assert.equal(second.offset, 100);
  assert.equal(second.incarnation, 'incarnation-lovelace');
  assert.match(second.snapshot, /^[a-f0-9]{64}$/);
  assert.ok(second.limit <= 100);
  assert.ok((second.findings_limit ?? 50) <= 100);
  click($('#ef-next')); await settle();
  assert.equal($('#ef-entities').children.length, 5);
  assert.equal($('#ef-page').textContent, '201–205 of 205');
  assert.equal($('#ef-next').disabled, true);
  click($('#ef-previous')); await settle();
  assert.equal($('#ef-page').textContent, '101–200 of 205');
  assert.equal(reads(hass).at(-1).snapshot, second.snapshot);
  assert.equal(writes(hass).length, 0);
});

test('every present finding is counted in its set, an open set pages its cards, and reading performs no decision', async () => {
  const entities = Array.from({ length: 101 }, (_, n) => entity(`sensor.item_${String(n).padStart(3, '0')}`, { candidate: true }));
  const findings = Array.from({ length: 105 }, (_, n) => ({ type: 'diagnostic', view: 'v', source: `views[0].cards[${n}]`, reason: `finding ${n}`, size: null, limit: null, present: true }));
  const { hass } = server({ documents: [document({ entities, findings })] }); const { $ } = await mount(hass, false, '/all/entities'); await settle();
  assert.equal($('#ef-findings-count').textContent, '105');
  assert.equal(descendants($('#ef-findings')).filter(element => element.getAttribute('data-finding') !== null).length, 0, 'rows without an owner ID carry no action identity');
  await openSets($, settle);
  assert.ok(textOf($('#ef-findings')).includes('finding 49'));
  assert.ok(!textOf($('#ef-findings')).includes('finding 50'), 'an open set reads one page of cards');
  assert.throws(() => $('#ef-findings-next'), /missing/, 'findings have no pager');
  click($('#ef-next')); await settle();
  assert.equal($('#ef-page').textContent, '101–101 of 101');
  assert.ok(reads(hass).every(message => message.findings_offset === 0));
  assert.equal(writes(hass).length, 0);
  assert.ok(calls(hass).every(message => [DOCUMENT + 'list', DOCUMENT + 'get'].includes(message.type)), 'reading findings performs no analysis, update or acknowledgement');
});

test('page-local search is honest and keeps matching later-page results reachable', async () => {
  const entities = Array.from({ length: 101 }, (_, n) => entity(`sensor.item_${String(n).padStart(3, '0')}`, { candidate: true }));
  const { hass } = server({ documents: [document({ entities })] }); const { $ } = await mount(hass, false, '/all/entities'); await settle();
  $('#ef-search').value = 'item_100'; $('#ef-search').fire('input', { target: $('#ef-search') });
  assert.equal($('#ef-entities').children.length, 0);
  assert.match($('#ef-entities-help').textContent + ' ' + $('#ef-search-label').textContent + ' ' + $('#ef-no-entities').textContent, /(?:current|loaded|this) page/i);
  assert.equal($('#ef-next').disabled, false);
  assert.equal(reads(hass).length, 1, 'there is no unsupported server search');
  click($('#ef-next')); await settle();
  assert.ok(mode($, 'sensor.item_100'));
});

test('the help above the choices says what each one does on the panels, with About closed', async () => {
  const { hass } = server(); const { $ } = await mount(hass, false, '/all/entities'); await settle();
  assert.ok(!$('#ef-about').open);
  const help = $('#ef-entities-help').textContent;
  assert.match(help, /panels that use this dashboard with Entity filtering on/i);
  assert.match(help, /Excluded stops sending it/);
});

test('unavailable analysis stays explicit, findings readable and exclusion cannot claim success', async () => {
  const { hass } = server({ documents: [document({ analysis_available: false, unavailable: 'unsupported layout', last_good: true })] });
  const { $ } = await mount(hass, false, '/all/entities'); await settle();
  await openSets($, settle);
  assert.equal($('#ef-status').getAttribute('data-kind'), 'error');
  assert.ok(textOf($('#ef-findings')).includes(EVIL));
  window.confirm = () => true;
  changeMode($, 'light.kitchen', 'excluded'); await settle();
  assert.equal($('#ef-status').getAttribute('data-kind'), 'error');
  assert.notEqual($('#ef-status').textContent, M.saved);
  assert.ok(calls(hass).every(message => [DOCUMENT + 'list', DOCUMENT + 'get', DOCUMENT + 'set_mode'].includes(message.type)));
});

for (const error of ['unauthorized', 'storage_error', 'analysis_unavailable']) {
  test(`${error} on write never presents optimistic or saved manual state`, async () => {
    const { hass } = server(); const { $ } = await mount(hass, false, '/all/entities'); await settle();
    hass.handlers[DOCUMENT + 'set_mode'] = () => fail(error);
    changeMode($, 'sensor.future', 'pinned'); await settle();
    assert.equal(writes(hass).length, 1);
    assert.equal($('#ef-status').getAttribute('data-kind'), 'error');
    assert.notEqual($('#ef-status').textContent, M.saved);
    assert.ok(!mode($, 'sensor.future') || mode($, 'sensor.future').value === 'automatic');
  });
}

test('an unconfirmed storage response requires reload and cannot be shown as saved', async () => {
  const current = server(); const { hass } = current; const { $ } = await mount(hass, false, '/all/entities'); await settle();
  hass.handlers[DOCUMENT + 'set_mode'] = message => ({ ...current.write(message), stored: false });
  changeMode($, 'sensor.future', 'pinned'); await settle();
  assert.equal(writes(hass).length, 1);
  assert.equal($('#ef-status').getAttribute('data-kind'), 'error');
  assert.notEqual($('#ef-status').textContent, M.saved);
  assert.equal($('#ef-add').disabled, true);
  assert.equal($('#ef-entities').children.length, 0);
  assert.equal(reads(hass).length, 1, 'unconfirmed writes do not trigger an implicit retry or merge');
  click($('#ef-reload')); await settle();
  assert.equal(mode($, 'sensor.future').value, 'pinned', 'reload shows authoritative facts rather than replaying the write');
  assert.equal(writes(hass).length, 1);
});

test('a malformed dashboard list, a malformed entity or a readback of another document leaves nothing to edit', async () => {
  const refused = $ => {
    assert.equal($('#ef-status').getAttribute('data-kind'), 'error');
    assert.equal($('#ef-entities').children.length, 0);
    assert.equal($('#ef-add').disabled, true);
  };
  const listed = server();
  const list = listed.hass.handlers[DOCUMENT + 'list'];
  listed.hass.handlers[DOCUMENT + 'list'] = message => ({ ...list(message), serving: true });
  const listedView = await mount(listed.hass, false, '/all/entities'); await settle();
  refused(listedView.$);
  const odd = server();
  odd.hass.handlers[DOCUMENT + 'get'] = message => { const reply = odd.read(message); delete reply.entities.items[0].pinned; return reply; };
  const oddView = await mount(odd.hass, false, '/all/entities'); await settle();
  refused(oddView.$);
  const replaced = server(); const view = await mount(replaced.hass, false, '/all/entities'); await settle();
  replaced.hass.handlers[DOCUMENT + 'get'] = message => {
    const reply = replaced.read(message);
    return { ...reply, document: { ...reply.document, incarnation: 'incarnation-new' } };
  };
  changeMode(view.$, 'sensor.future', 'pinned'); await settle();
  refused(view.$);
});

test('an old asynchronous dashboard result cannot replace the selection or leak its proof', async () => {
  const current = server(); const { hass } = current;
  let release; let first = true;
  hass.handlers[DOCUMENT + 'get'] = message => {
    if (first) { first = false; return new Promise(resolve => { release = () => resolve(current.read(message)); }); }
    return current.read(message);
  };
  const { $, panel } = await mount(hass, false, '/all/entities'); await settle();
  panel.route = { path: '/all/settings' };
  panel.route = { path: '/all/entities' }; await settle();
  selectDashboard($, 'rooms'); await settle();
  assert.equal(reads(hass).at(-1).dashboard, 'rooms');
  release(); await settle();
  assert.equal($('#ef-dashboard').value, 'rooms');
  changeMode($, 'sensor.future', 'pinned'); await settle();
  assert.equal(writes(hass).length, 1);
  assert.equal(writes(hass)[0].dashboard, 'rooms');
  assert.equal(writes(hass)[0].incarnation, 'incarnation-rooms');
});

test('invalid IDs do not write and read failures do not claim success', async () => {
  const { hass } = server(); const { $ } = await mount(hass, false, '/all/entities'); await settle();
  add($, 'LIGHT.invalid'); await settle();
  assert.equal(writes(hass).length, 0);
  assert.equal($('#ef-status').textContent, M.invalidEntity);
  const unavailable = fakeHass(); unavailable.handlers[DOCUMENT + 'list'] = () => fail('unauthorized');
  const failed = await mount(unavailable, false, '/all/entities'); await settle();
  assert.equal(failed.$('#ef-status').getAttribute('data-kind'), 'error');
  assert.equal(failed.$('#ef-add').disabled, true);
  assert.equal(failed.$('#ef-entities').children.length, 0);
});

test('entities and findings open first; other diagnostic sections start closed and remember viewer choices', async () => {
  store.clear();
  const { hass } = server(); const { $ } = await mount(hass, false, '/all/entities'); await settle();
  assert.equal($('#ef-entities-card').open, true);
  assert.equal($('#ef-findings-card').open, true);
  assert.equal($('#ef-detail').open, false);
  assert.equal($('#ef-about').open, false);
  assert.equal($('#ef-findings-count').textContent, '1');
  assert.equal($('#ef-about-label').textContent, M.about);
  assert.equal($('#ef-entities').children[0].children[6].getAttribute('class'), 'col-override');
  assert.equal($('#ef-findings').children[0].getAttribute('class'), 'disclosure finding-set');
  assert.equal($('#ef-findings').children[0].open, false, 'a set starts closed');
  $('#ef-findings-card').open = false; $('#ef-findings-card').fire('toggle');
  $('#ef-entities-card').open = false; $('#ef-entities-card').fire('toggle');
  const again = await mount(server().hass, false, '/all/entities'); await settle();
  assert.equal(again.$('#ef-findings-card').open, false);
  assert.equal(again.$('#ef-entities-card').open, false);
  assert.equal(again.$('#ef-detail').open, false);
  store.clear();
});

test('default sections and editing remain usable when preference storage throws', async () => {
  const saved = globalThis.localStorage;
  globalThis.localStorage = { getItem() { throw Error('blocked'); }, setItem() { throw Error('blocked'); } };
  try {
    const { hass } = server(); const { $ } = await mount(hass, false, '/all/entities'); await settle();
    assert.equal($('#ef-entities-card').open, true);
    assert.equal($('#ef-findings-card').open, true);
    $('#ef-detail').open = true; $('#ef-detail').fire('toggle');
    changeMode($, 'sensor.future', 'pinned'); await settle();
    assert.equal(writes(hass).length, 1);
    assert.equal(mode($, 'sensor.future').value, 'pinned');
  } finally { globalThis.localStorage = saved; }
});

test('a refresh or live invalidation with unchanged data keeps every entity and finding row node', async () => {
  const { hass } = server(); const { $ } = await mount(hass, false, '/all/entities'); await settle();
  const entities = [...$('#ef-entities').children], findings = [...$('#ef-findings').children];
  assert.equal(entities.length, 3); assert.equal(findings.length, 1);
  await hass.push(); await settle();
  hass.connection.subscriptions.find(sub => sub.message.type === DOCUMENT + 'subscribe').callback({ type: 'invalidate' }); await settle();
  assert.ok(reads(hass).length >= 2, 'the live invalidation read the document again');
  assert.deepEqual($('#ef-entities').children, entities, 'same entity row nodes');
  assert.deepEqual($('#ef-findings').children, findings, 'same finding row nodes');
  entities.forEach((row, index) => assert.equal($('#ef-entities').children[index], row));
  findings.forEach((row, index) => assert.equal($('#ef-findings').children[index], row));
  // A kept row still edits the entity it shows, from the newly read document.
  changeMode($, 'sensor.future', 'pinned'); await settle();
  assert.deepEqual(writes(hass).map(({ entity_id, mode }) => ({ entity_id, mode })), [{ entity_id: 'sensor.future', mode: 'pinned' }]);
});

const invalidate = hass => hass.connection.subscriptions.find(sub => sub.message.type === DOCUMENT + 'subscribe').callback({ type: 'invalidate' });
for (const [name, list, status] of [
  ['an empty dashboard list', () => ({ read_only: true, serving: false, documents: { items: [], total: 0, next_offset: null } }), M.noDashboards],
  ['an unavailable dashboard list', () => ({ read_only: true, serving: false, unavailable: true, documents: { items: [], total: 0, next_offset: null } }), M.unavailable],
]) {
  test(`a live refresh that returns ${name} removes the document shown before and its edit controls`, async () => {
    const { hass } = server();
    const { $ } = await mount(hass, false, '/all/entities'); await settle();
    assert.ok($('#ef-entities').children.length > 0);
    assert.equal($('#ef-add').disabled, false);
    hass.handlers[DOCUMENT + 'list'] = list;
    invalidate(hass); await settle();
    assert.equal($('#ef-entities').children.length, 0);
    // The entity card stays drawn, empty, with its edits off; the document's other cards go.
    assert.equal($('#ef-entities-card').hidden, false);
    assert.equal($('#ef-findings-card').hidden, true);
    assert.equal($('#ef-add').disabled, true);
    assert.equal($('#ef-dashboard').value, '');
    assert.equal(plain($('#ef-status').textContent), status);
  });
}

test('a live refresh whose document read fails removes the document shown before until an explicit reload', async () => {
  const { hass } = server();
  const { $ } = await mount(hass, false, '/all/entities'); await settle();
  assert.ok($('#ef-entities').children.length > 0);
  hass.handlers[DOCUMENT + 'get'] = () => { throw fail('unknown_error'); };
  invalidate(hass); await settle();
  assert.equal($('#ef-entities').children.length, 0);
  assert.equal($('#ef-entities-card').hidden, false);
  assert.equal($('#ef-detail').hidden, true);
  assert.equal($('#ef-add').disabled, true);
});

test('the entity card is drawn, empty, before the dashboard list answers and is filled in place when it does', async () => {
  const { hass } = server();
  const list = hass.handlers[DOCUMENT + 'list'];
  let answer;
  hass.handlers[DOCUMENT + 'list'] = message => new Promise(resolve => { answer = () => resolve(list(message)); });
  const { $ } = await mount(hass, false, '/all/entities'); await settle();
  assert.ok(answer, 'the list was asked for');
  const card = $('#ef-entities-card');
  assert.equal($('#all-entities').hidden, false);
  assert.equal(card.hidden, false);
  assert.equal($('#ef-entities').children.length, 0);
  // Zero entities is not "no entities": that line waits for a dashboard's answer.
  assert.equal($('#ef-no-entities').hidden, true);
  assert.equal($('#ef-add').disabled, true);
  answer(); await settle();
  assert.equal($('#ef-entities-card'), card);
  assert.equal(card.hidden, false);
  assert.ok($('#ef-entities').children.length > 0);
  assert.equal($('#ef-add').disabled, false);
});

test('another dashboard opens with its finding sets closed', async () => {
  const { hass } = server(); const { $ } = await mount(hass, false, '/all/entities'); await settle();
  await openSets($, settle);
  assert.deepEqual(reads(hass).at(-1).finding_cards, { other: 0 });
  selectDashboard($, 'rooms'); await settle();
  assert.equal(reads(hass).at(-1).dashboard, 'rooms');
  assert.deepEqual(reads(hass).at(-1).finding_cards, {});
  assert.equal($('#ef-findings').children[0].open, false);
});
