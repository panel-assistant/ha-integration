import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { tick, fakeHass, mount as mountSidebar } from './fixtures/sidebar-harness.mjs';
import { DOCUMENT, PROOF, fail, document, entity, server } from './fixtures/entity-filter-document.mjs';
import { frontendMessages } from '../src/frontend-localization.mjs';

const CURRENT = 'c'.repeat(32), AT = '2026-11-12T12:00:00Z';
const settle = async () => { for (let n = 0; n < 7; n++) await tick(); };
const deferred = () => { let resolve; const promise = new Promise(yes => { resolve = yes; }); return { promise, resolve }; };
const descendants = element => [element, ...element.children.flatMap(descendants)];
const calls = (current, command) => current.hass.ws.filter(message => message.type === DOCUMENT + command);
const mode = ($, id = 'light.kitchen') => descendants($('#ef-entities')).find(child => child.getAttribute('data-entity') === id);
const click = element => { assert.ok(element, 'expected explicit Clear learned observations action'); element.fire('click', { button: 0, preventDefault() {} }); };
const choose = (element, value) => { assert.ok(element); element.value = value; element.fire('change', { target: element }); };
const usable = element => Boolean(element && !element.hidden && !element.disabled);
const mounted = [];
test.beforeEach(() => { window.confirm = () => true; });
test.afterEach(() => { for (const panel of mounted.splice(0)) { panel.isConnected = false; panel.disconnectedCallback(); } });

// Selected admin wire overlay only; actual owner persistence and source fencing
// are independently qualified against Core, not by this mounted client fixture.
function host(options = {}) {
  const current = server({ documents: [document({ incarnation: CURRENT, report_day: 9,
    raw_diagnostics: { ids: 7, bytes: 123, dropped: { client: 2 } },
    entities: options.entities ?? [entity('light.kitchen', { static: true, pinned: true, observed: true,
      last_read_report_day: 0, exclusion_confirmation: PROOF, manual: { mode: 'pinned', actor: 'original-admin', at: AT } }),
    entity('sensor.learned', { observed: true, last_read_report_day: 1 }),
    entity('sensor.future', { candidate: true }), entity('switch.blocked', { excluded: true, observed: true,
      manual: { mode: 'excluded', actor: 'original-admin', at: AT } })],
  }), document({ dashboard: 'rooms', incarnation: 'r'.repeat(32) })] });
  const proof = doc => createHash('sha256').update(JSON.stringify([doc.dashboard, doc.incarnation,
    doc.edit_revision, doc.audit_generation, doc.entities.filter(item => item.observed)])).digest('hex');
  const read = message => {
    const reply = current.read(message), doc = current.get(message.dashboard);
    if (!Object.hasOwn(options, 'confirmation')) reply.clear_observed_confirmation = {
      snapshot: proof(doc), count: doc.entities.filter(item => item.observed).length };
    else if (options.confirmation !== undefined) reply.clear_observed_confirmation = structuredClone(options.confirmation);
    return reply;
  };
  const clear = message => {
    assert.deepEqual(Object.keys(message).sort(), ['type', 'dashboard', 'incarnation', 'edit_revision', 'observed_snapshot'].sort(), 'only selected whole-map authority is sent');
    const doc = current.get(message.dashboard); if (!doc) return fail('not_found');
    if (message.incarnation !== doc.incarnation) return fail('stale_incarnation');
    if (message.edit_revision !== doc.edit_revision) return fail('conflict');
    if (message.observed_snapshot !== proof(doc)) return fail('snapshot_changed');
    const count = doc.entities.filter(item => item.observed).length;
    const removed = doc.entities.some(item => item.observed && !item.static && !item.pinned && !item.excluded);
    for (const item of doc.entities) { item.observed = false; delete item.last_read_report_day; }
    doc.entities = doc.entities.filter(item => item.static || item.candidate || item.pinned || item.excluded || item.inactive_exclusion);
    if (count) { doc.edit_revision++; doc.audit_generation++; if (removed) doc.revision++; }
    return { dashboard: doc.dashboard, incarnation: doc.incarnation, edit_revision: doc.edit_revision,
      revision: doc.revision, audit_generation: doc.audit_generation, changed: count > 0,
      cleared_observed: count, stored: true, serving: false };
  };
  current.hass.handlers[DOCUMENT + 'get'] = read;
  current.hass.handlers[DOCUMENT + 'clear_observed'] = clear;
  return { ...current, readCurrent: read, clear, proof };
}
async function mount(current, language = 'en') {
  current.hass.language = language;
  const view = await mountSidebar(current.hass, false, '/all/entities'); mounted.push(view.panel); await settle();
  return { ...view, hint() {
    const feed = current.hass.connection.subscriptions.find(sub => sub.message.type === DOCUMENT + 'subscribe');
    assert.ok(feed, 'mounted document invalidation feed'); feed.callback({ type: 'invalidate' });
  } };
}
const held = $ => { assert.notEqual($('#ef-status').getAttribute('data-kind'), 'ok', 'unconfirmed clear must not publish success'); assert.equal($('#ef-add').disabled, true, 'uncertain clear requires explicit Reload'); };

// Independent observable expectations frozen before the clear-observed subject.
test('nonzero owner selection exposes the localized explicit clear action without a passive mutation', async () => {
  const current = host(), { $ } = await mount(current);
  assert.ok(usable($('#ef-clear-observed')), 'nonzero owner selection exposes explicit clear');
  assert.equal($('#ef-clear-observed').textContent, 'Clear learned observations');
  assert.equal(mode($).value, 'pinned'); assert.equal(mode($, 'switch.blocked').value, 'excluded');
  assert.equal(calls(current, 'clear_observed').length, 0);
  const translated = await mount(host(), 'pl');
  assert.ok(Object.values(frontendMessages('entityFilter', 'pl')).includes(translated.$('#ef-clear-observed').textContent));
});

test('Cancel sends no write; explicit whole-map confirmation sends exact authority and retains manual choices', async () => {
  const current = host(), token = current.proof(current.get('lovelace')), { $ } = await mount(current), prompts = [];
  window.confirm = message => { prompts.push(message); return false; };
  click($('#ef-clear-observed')); await settle();
  assert.equal(calls(current, 'clear_observed').length, 0, 'Cancel must send no clear command');
  assert.ok(prompts[0].includes('lovelace')); assert.match(prompts[0], /\b3\b/);
  assert.match(prompts[0], /raw diagnostic/i); assert.match(prompts[0], /manual/i); assert.match(prompts[0], /retain|remain|kept/i);
  window.confirm = () => true; click($('#ef-clear-observed')); await settle();
  assert.deepEqual(calls(current, 'clear_observed'), [{ type: DOCUMENT + 'clear_observed', dashboard: 'lovelace',
    incarnation: CURRENT, edit_revision: 4, observed_snapshot: token }]);
  assert.equal($('#ef-status').getAttribute('data-kind'), 'ok'); assert.match($('#ef-observed-count').textContent, /\b0\b/);
  assert.equal(mode($).value, 'pinned'); assert.equal(mode($, 'switch.blocked').value, 'excluded');
  assert.equal(mode($, 'sensor.learned'), undefined); assert.match($('#ef-report-day').textContent, /\b9\b/);
  assert.doesNotMatch($('#ef-status').textContent, /applied|serving|erased/i);
});

test('legacy, malformed, empty and mismatched owner selections cannot authorize a clear', async () => {
  for (const confirmation of [undefined, null, {}, { snapshot: 'bad', count: 3 }, { snapshot: 'D'.repeat(64), count: 3 },
    ...[0, -1, 1.5, '3', Number.MAX_SAFE_INTEGER + 1, 2].map(count => ({ snapshot: 'd'.repeat(64), count }))]) {
    const current = host({ confirmation }), { $ } = await mount(current);
    assert.equal(usable($('#ef-clear-observed')), false, 'unusable owner selection is not destructive authority');
    click($('#ef-clear-observed')); await settle(); assert.equal(calls(current, 'clear_observed').length, 0);
  }
});

test('malformed or nonstored clear acknowledgements fail closed and never replay on hints', async () => {
  for (const patch of [{ stored: false }, { serving: true }, { dashboard: 'rooms' }, { incarnation: 'wrong' },
    { changed: false }, { cleared_observed: 2 }, { cleared_observed: '3' }, { edit_revision: 4 }, { edit_revision: 6 },
    { audit_generation: 2 }, { audit_generation: 4 }, { revision: 16 }, { revision: Number.MAX_SAFE_INTEGER + 1 }]) {
    const current = host(), view = await mount(current), { $ } = view;
    current.hass.handlers[DOCUMENT + 'clear_observed'] = message => ({ ...current.clear(message), ...patch });
    click($('#ef-clear-observed')); await settle(); held($);
    const before = calls(current, 'get').length; view.hint(); click($('#ef-clear-observed')); await settle();
    assert.equal(calls(current, 'clear_observed').length, 1); assert.equal(calls(current, 'get').length, before);
  }
});

test('success waits for fresh zero-observed readback and rejects contradictory edit, audit and effective counters', async () => {
  const current = host(), { $ } = await mount(current), blocked = deferred(); let release;
  current.hass.handlers[DOCUMENT + 'get'] = message => { release = () => blocked.resolve(current.readCurrent(message)); return blocked.promise; };
  click($('#ef-clear-observed')); await settle(); assert.notEqual($('#ef-status').getAttribute('data-kind'), 'ok');
  release(); await settle(); assert.equal($('#ef-status').getAttribute('data-kind'), 'ok');
  for (const patch of [{ counts: { observed: 1 } }, { edit_revision: 4 }, { edit_revision: 6 },
    { audit_generation: 2 }, { audit_generation: 4 }, { revision: 17 }, { revision: 19 }]) {
    const owner = host(), view = await mount(owner);
    owner.hass.handlers[DOCUMENT + 'get'] = message => {
      const reply = owner.readCurrent(message);
      reply.document = { ...reply.document, ...patch, counts: { ...reply.document.counts, ...patch.counts } };
      return reply;
    };
    click(view.$('#ef-clear-observed')); await settle(); held(view.$);
    view.hint(); await settle(); assert.equal(calls(owner, 'clear_observed').length, 1);
  }
});

test('stale selections, refusal and a lost acknowledgement require Reload without automatic retry', async () => {
  for (const code of ['snapshot_changed', 'conflict', 'stale_incarnation', 'storage_error', 'unauthorized', 'result_limit', 'lost_ack']) {
    const current = host(), view = await mount(current), { $ } = view;
    current.hass.handlers[DOCUMENT + 'clear_observed'] = message => { if (code === 'lost_ack') current.clear(message); return fail(code); };
    click($('#ef-clear-observed')); await settle(); held($);
    const before = calls(current, 'get').length; view.hint(); click($('#ef-clear-observed')); await settle();
    assert.equal(calls(current, 'get').length, before); assert.equal(calls(current, 'clear_observed').length, 1);
    click($('#ef-reload')); await settle(); assert.ok(calls(current, 'get').length > before);
    assert.equal(calls(current, 'clear_observed').length, 1, 'Reload reads authority rather than replaying a destructive command');
  }
});

test('document, lifecycle, admin, connection and control replacement during confirmation retire the action', async () => {
  for (const change of [view => choose(view.$('#ef-dashboard'), 'rooms'), view => click(view.$('#ef-reload')),
    view => { view.panel.route = { path: '/all/settings' }; },
    (view, current) => current.hass.connection.listeners.get('ready')(),
    (view, current) => { view.panel.hass = { ...current.hass, user: { id: 'u', is_admin: false } }; },
    (_view, current) => { current.hass.connection = fakeHass().connection; },
    view => { const old = view.$('#ef-clear-observed'); old.replaceWith(old.cloneNode()); }]) {
    const current = host(), view = await mount(current);
    window.confirm = () => { change(view, current); return true; };
    click(view.$('#ef-clear-observed')); await settle();
    assert.equal(calls(current, 'clear_observed').length, 0, 'confirmation cannot transfer authority to a changed document or control');
  }
});

test('late clear acknowledgements cannot publish success after hide or reconnect', async () => {
  for (const transition of [(view, _current) => { view.panel.route = { path: '/all/settings' }; },
    (_view, current) => current.hass.connection.listeners.get('ready')()]) {
    const current = host(), view = await mount(current), blocked = deferred(); let result;
    current.hass.handlers[DOCUMENT + 'clear_observed'] = message => { result = current.clear(message); return blocked.promise; };
    const old = view.$('#ef-clear-observed'); click(old); await settle(); transition(view, current); await settle();
    blocked.resolve(result); await settle(); assert.notEqual(view.$('#ef-status').textContent, frontendMessages('entityFilter', 'en').observedCleared, 'retired acknowledgement cannot publish clear success');
    click(old); await settle(); assert.equal(calls(current, 'clear_observed').length, 1);
  }
});

test('clear shares manual write custody and coalesces hints until its authoritative readback settles', async () => {
  const current = host(), view = await mount(current), { $ } = view, manual = deferred(); let finishManual;
  current.hass.handlers[DOCUMENT + 'set_mode'] = message => { finishManual = () => manual.resolve(current.write(message)); return manual.promise; };
  choose(mode($), 'automatic'); click($('#ef-clear-observed')); await settle();
  assert.equal(calls(current, 'set_mode').length, 1); assert.equal(calls(current, 'clear_observed').length, 0);
  finishManual(); await settle();
  const blocked = deferred(), readback = deferred(); let finish, release;
  current.hass.handlers[DOCUMENT + 'clear_observed'] = message => { finish = () => blocked.resolve(current.clear(message)); return blocked.promise; };
  const old = $('#ef-clear-observed'), before = calls(current, 'get').length;
  click(old); click(old); choose(mode($), 'pinned');
  for (let n = 0; n < 20; n++) view.hint(); await settle();
  assert.equal(calls(current, 'clear_observed').length, 1); assert.equal(calls(current, 'clear_observed')[0].edit_revision, 5);
  assert.equal(calls(current, 'set_mode').length, 1); assert.equal(calls(current, 'get').length, before);
  current.hass.handlers[DOCUMENT + 'get'] = message => { release = () => readback.resolve(current.readCurrent(message)); return readback.promise; };
  finish(); await settle(); assert.notEqual($('#ef-status').getAttribute('data-kind'), 'ok');
  current.hass.handlers[DOCUMENT + 'get'] = current.readCurrent;
  release(); await settle(); assert.equal(calls(current, 'get').length, before + 2, 'one authoritative readback plus one coalesced hint refresh');
  assert.equal($('#ef-status').getAttribute('data-kind'), 'ok');
});

test('whole-map clear preserves query and page and clamps a shrinking union using a fresh snapshot', async () => {
  for (const shrink of [false, true]) {
    const entities = Array.from({ length: 120 }, (_, n) => entity('sensor.item_' + String(n).padStart(3, '0'),
      { static: !shrink || n < 10, observed: shrink ? n >= 10 : n === 119 }));
    const current = host({ entities }), { $ } = await mount(current);
    click($('#ef-next')); await settle();
    $('#ef-search').value = 'sensor.item_'; $('#ef-search').fire('input', { target: $('#ef-search') });
    const before = calls(current, 'get').length, fresh = [];
    current.hass.handlers[DOCUMENT + 'get'] = message => { const reply = current.readCurrent(message); fresh.push(reply); return reply; };
    click($('#ef-clear-observed')); await settle();
    const reads = calls(current, 'get').slice(before);
    assert.equal($('#ef-search').value, 'sensor.item_'); assert.equal(reads[0].offset, 100);
    assert.equal(reads[0].snapshot, undefined, 'destructive readback must not reuse the old pagination proof');
    assert.deepEqual(reads.map(message => message.offset), shrink ? [100, 0] : [100]);
    if (shrink) assert.equal(reads[1].snapshot, fresh[0].snapshot, 'clamp is coherent with the first fresh readback');
    assert.equal($('#ef-status').getAttribute('data-kind'), 'ok');
    assert.equal($('#ef-entities').children.length, shrink ? 10 : 20);
  }
});
