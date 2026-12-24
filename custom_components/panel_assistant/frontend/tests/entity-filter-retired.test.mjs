import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { markup, tick, mount as mountSidebar } from './fixtures/sidebar-harness.mjs';
import { DOCUMENT, EVIL, fail, document, entity, server } from './fixtures/entity-filter-document.mjs';
import { frontendMessages } from '../src/frontend-localization.mjs';

const RETIRED = DOCUMENT + 'retired/';
const OLD = '1'.repeat(32), OTHER = '2'.repeat(32), CURRENT = 'c'.repeat(32);
const FINDING = 'f'.repeat(64);
const settle = async () => { for (let n = 0; n < 6; n++) await tick(); };
const deferred = () => { let resolve; const promise = new Promise(yes => { resolve = yes; }); return { promise, resolve }; };
const click = element => { assert.ok(element, 'expected visible retired action'); element.fire('click', { button: 0, preventDefault() {} }); };
const descendants = element => [element, ...element.children.flatMap(descendants)];
// Fact lines hold each fact and its separator in their own spans; compare the text with spacing collapsed.
const plain = value => String(value ?? '').replace(/\s+/g, ' ').trim();
const text = element => plain(descendants(element).map(child => child.textContent).join(' '));
const calls = (current, name) => current.hass.ws.filter(message => message.type === RETIRED + name);
const writes = (current, name) => current.hass.ws.filter(message => message.type === DOCUMENT + name);
const inspect = ($, incarnation = OLD) => {
  const row = $('#ef-retired-items').children.find(child => child.getAttribute('data-retired') === incarnation);
  return row && descendants(row).find(child => child.getAttribute('data-action') === 'inspect');
};
const mode = ($, id) => descendants($('#ef-entities')).find(child => child.getAttribute('data-entity') === id);
const findingAction = ($, name) => descendants($('#ef-findings')).find(child => child.getAttribute('data-action') === name);
const canAdopt = $ => !$('#ef-retired-adopt').hidden && !$('#ef-retired-adopt').disabled;
const page = (items, offset, limit) => ({ items: items.slice(offset, offset + limit), total: items.length,
  next_offset: offset + limit < items.length ? offset + limit : null });
const digest = (kind, value) => createHash('sha256').update(kind + JSON.stringify(value)).digest('hex');
const archive = (values = {}) => ({ dashboard: 'lovelace', identity: 'storage:lovelace', incarnation: OLD,
  retired_at: '2026-11-13T12:00:00Z', edit_revision: 77, pins: ['sensor.dormant', 'sensor.future'],
  exclusions: ['switch.old_excluded'], manual_entries: { 'sensor.dormant': { mode: 'pinned', actor: EVIL, at: '2026-11-12T12:00:00Z' } }, ...values });
const mounted = [];
test.beforeEach(() => { window.confirm = () => true; });
test.afterEach(() => { for (const panel of mounted.splice(0)) { panel.isConnected = false; panel.disconnectedCallback(); } });

// Frozen retired API wire overlay. Core snapshot construction, authorization and
// Store conservation are qualified separately; this host exercises mounted callers.
function host({ archives = [archive()], documents = [document({ incarnation: CURRENT,
  findings: [{ id: FINDING, type: 'template_error', view: 'Kitchen', present: true, acknowledged: false, accepted: false,
    acceptance_stale: false, reason: EVIL, source: 'views[0]' }] })] } = {}) {
  const current = server({ documents });
  const held = structuredClone(archives);
  const schema = (message, keys) => assert.deepEqual(Object.keys(message).filter(key => !keys.includes(key)), [], 'only owner-selected request fields');
  const listRows = () => held.map(({ dashboard, identity, incarnation, retired_at }) => ({ dashboard, identity, incarnation, retired_at }))
    .sort((left, right) => left.dashboard.localeCompare(right.dashboard) || left.incarnation.localeCompare(right.incarnation));
  const find = message => held.find(item => item.dashboard === message.dashboard && item.incarnation === message.retired_incarnation);
  const readList = message => {
    schema(message, ['type', 'offset', 'limit', 'snapshot']);
    const rows = listRows(), snapshot = digest('catalogue:', rows);
    if (message.snapshot !== undefined && message.snapshot !== snapshot) return fail('snapshot_changed');
    return structuredClone({ read_only: true, serving: false, snapshot, retired: page(rows, message.offset ?? 0, message.limit ?? 50) });
  };
  const readArchive = message => {
    schema(message, ['type', 'dashboard', 'retired_incarnation', 'offset', 'limit', 'snapshot']);
    const item = find(message); if (!item) return fail('retired_not_found');
    const snapshot = digest('archive:', item);
    if (message.snapshot !== undefined && message.snapshot !== snapshot) return fail('snapshot_changed');
    const { dashboard, identity, incarnation, retired_at, edit_revision } = item;
    return structuredClone({ read_only: true, serving: false, snapshot,
      document: { dashboard, identity, incarnation, retired_at, edit_revision, counts: { pins: item.pins.length, exclusions: item.exclusions.length } },
      pins: page([...item.pins].sort().map(entity_id => ({ entity_id,
        ...(item.manual_entries[entity_id] ? { manual: item.manual_entries[entity_id] } : {}) })), message.offset ?? 0, message.limit ?? 50) });
  };
  const adopt = message => {
    schema(message, ['type', 'dashboard', 'retired_incarnation', 'retired_snapshot', 'incarnation', 'edit_revision']);
    const item = find(message); if (!item) return fail('retired_not_found');
    if (message.retired_snapshot !== digest('archive:', item)) return fail('snapshot_changed');
    const doc = current.get(message.dashboard); if (!doc) return fail('not_found');
    if (doc.incarnation === item.incarnation) return fail('retirement_pending');
    if (doc.incarnation !== message.incarnation) return fail('stale_incarnation');
    if (doc.edit_revision !== message.edit_revision) return fail('conflict');
    let added = 0, already_pinned = 0, skipped_excluded = 0;
    for (const id of item.pins) {
      let row = doc.entities.find(value => value.entity_id === id);
      if (row?.excluded) { skipped_excluded++; continue; }
      if (row?.pinned) { already_pinned++; continue; }
      if (!row) { row = entity(id); doc.entities.push(row); }
      row.pinned = true; row.manual = { mode: 'pinned', actor: 'u', at: '2026-11-14T12:00:00Z' }; added++;
    }
    if (added) { doc.edit_revision++; doc.revision++; }
    return { dashboard: doc.dashboard, incarnation: doc.incarnation, retired_incarnation: item.incarnation,
      edit_revision: doc.edit_revision, revision: doc.revision, changed: added > 0, added, already_pinned, skipped_excluded, stored: true, serving: false };
  };
  const findingWrite = message => {
    const doc = current.get(message.dashboard);
    if (message.incarnation !== doc.incarnation) return fail('stale_incarnation');
    if (message.edit_revision !== doc.edit_revision) return fail('conflict');
    const item = doc.findings.find(value => value.id === message.finding_id); if (!item) return fail('finding_not_found');
    item.acknowledged = true; doc.edit_revision++;
    return { dashboard: doc.dashboard, incarnation: doc.incarnation, edit_revision: doc.edit_revision,
      revision: doc.revision, finding_id: item.id, action: message.action, changed: true, stored: true, serving: false };
  };
  current.hass.handlers[RETIRED + 'list'] = readList;
  current.hass.handlers[RETIRED + 'get'] = readArchive;
  current.hass.handlers[RETIRED + 'adopt_pins'] = adopt;
  current.hass.handlers[DOCUMENT + 'set_finding'] = findingWrite;
  current.hass.handlers[DOCUMENT + 'set_finding_set'] = message => {
    const doc = current.get(message.dashboard);
    if (message.incarnation !== doc.incarnation) return fail('stale_incarnation');
    if (message.edit_revision !== doc.edit_revision) return fail('conflict');
    for (const item of doc.findings) item.acknowledged = true;
    doc.edit_revision++;
    return { dashboard: doc.dashboard, incarnation: doc.incarnation, edit_revision: doc.edit_revision,
      revision: doc.revision, finding_set: message.finding_set, action: message.action, changed: true, stored: true, serving: false };
  };
  return { ...current, archives: held, readList, readArchive, adopt };
}

async function mount(current, language = 'en') {
  current.hass.language = language;
  const view = await mountSidebar(current.hass, false, '/all/entities'); mounted.push(view.panel); await settle();
  return { ...view, hint() {
    const feed = current.hass.connection.subscriptions.find(sub => sub.message.type === DOCUMENT + 'subscribe');
    assert.ok(feed, 'mounted live document subscription'); feed.callback({ type: 'invalidate' });
  } };
}
async function preview(current, view, incarnation = OLD) {
  click(view.$('#ef-retired-load')); await settle();
  click(inspect(view.$, incarnation)); await settle();
  assert.equal(calls(current, 'get').at(-1).retired_incarnation, incarnation);
}

// Expectations were sent independently before the retired implementation was read.
test('retired catalogue loads explicitly and later pages echo its catalogue snapshot', async () => {
  const archives = Array.from({ length: 151 }, (_, n) => archive({ incarnation: (n + 1).toString(16).padStart(32, '0') }));
  const current = host({ archives }); const view = await mount(current), { $ } = view;
  assert.equal(calls(current, 'list').length, 0);
  click($('#ef-retired-load')); await settle();
  const first = calls(current, 'list')[0], firstReply = current.readList(first);
  assert.ok(first.limit > 0 && first.limit <= 100);
  const detached = inspect($, firstReply.retired.items[0].incarnation); assert.ok(detached);
  click($('#ef-retired-next')); await settle();
  assert.deepEqual(calls(current, 'list')[1], { type: RETIRED + 'list', offset: firstReply.retired.next_offset,
    limit: first.limit, snapshot: firstReply.snapshot });
  const before = calls(current, 'get').length;
  click(detached); await settle();
  assert.equal(calls(current, 'get').length, before, 'a row detached by catalogue paging cannot inspect an archive');
  current.hass.handlers[RETIRED + 'list'] = message => ({ ...current.readList(message), snapshot: 'b'.repeat(64) });
  click($('#ef-retired-previous')); await settle();
  assert.equal($('#ef-retired-status').getAttribute('data-kind'), 'error');
  assert.equal(canAdopt($), false);
  assert.equal($('#ef-add').disabled, false, 'catalogue failure leaves the valid current document editable');
});

test('paged preview confirms the full archive count and adoption sends owner tokens without client pins', async () => {
  const pins = ['light.kitchen', 'sensor.indoor', 'sensor.future', ...Array.from({ length: 148 }, (_, n) => `sensor.archived_${String(n).padStart(3, '0')}`)];
  const doc = document({ incarnation: CURRENT }); doc.entities[0].excluded = true; doc.entities[2].pinned = true;
  const current = host({ archives: [archive({ pins })], documents: [doc] }); const view = await mount(current), { $ } = view;
  await preview(current, view);
  const first = calls(current, 'get')[0], firstReply = current.readArchive(first);
  assert.ok(first.limit > 0 && first.limit <= 100);
  click($('#ef-retired-pins-next')); await settle();
  assert.deepEqual(calls(current, 'get')[1], { type: RETIRED + 'get', dashboard: 'lovelace', retired_incarnation: OLD,
    offset: firstReply.pins.next_offset, limit: first.limit, snapshot: firstReply.snapshot });
  assert.notEqual(firstReply.snapshot, current.readList(calls(current, 'list')[0]).snapshot);
  assert.equal($('#ef-retired-status').textContent, 'lovelace: 51–100 of 151', 'the pins page read is said, not only the wait for it');
  const prompts = []; window.confirm = message => { prompts.push(message); return false; };
  click($('#ef-retired-adopt')); await settle();
  assert.equal(calls(current, 'adopt_pins').length, 0);
  assert.ok(prompts[0].includes('151') && prompts[0].includes('lovelace') && prompts[0].includes(OLD));
  assert.match(prompts[0], /exclu/i); assert.match(prompts[0], /approv|finding/i);
  window.confirm = () => true;
  click($('#ef-retired-adopt')); await settle();
  assert.deepEqual(calls(current, 'adopt_pins'), [{ type: RETIRED + 'adopt_pins', dashboard: 'lovelace',
    retired_incarnation: OLD, retired_snapshot: firstReply.snapshot, incarnation: CURRENT, edit_revision: 4 }]);
  assert.equal(mode($, 'light.kitchen').value, 'excluded');
  assert.equal($('#ef-status').getAttribute('data-kind'), 'ok');
  assert.match($('#ef-status').textContent, /stor|sav|adopt/i);
  assert.doesNotMatch($('#ef-status').textContent, /applied|serving/i);
  assert.equal(writes(current, 'get').at(-1).dashboard, 'lovelace', 'success follows a fresh current document read');
});

test('a mismatched archive page cannot mix pin snapshots or retain adoption authority', async () => {
  const pins = Array.from({ length: 151 }, (_, n) => `sensor.archived_${String(n).padStart(3, '0')}`);
  const current = host({ archives: [archive({ pins })] }); const view = await mount(current), { $ } = view;
  await preview(current, view);
  current.hass.handlers[RETIRED + 'get'] = message => ({ ...current.readArchive(message), snapshot: 'b'.repeat(64) });
  click($('#ef-retired-pins-next')); await settle();
  assert.equal($('#ef-retired-status').getAttribute('data-kind'), 'error');
  assert.equal(canAdopt($), false); assert.equal($('#ef-add').disabled, false);
  click($('#ef-retired-adopt')); await settle(); assert.equal(calls(current, 'adopt_pins').length, 0);
});

test('a later page whose total differs from the page before it is refused', async () => {
  const archives = Array.from({ length: 151 }, (_, n) => archive({ incarnation: (n + 1).toString(16).padStart(32, '0') }));
  const listed = host({ archives }); const { $ } = await mount(listed);
  click($('#ef-retired-load')); await settle();
  listed.hass.handlers[RETIRED + 'list'] = message => { const reply = listed.readList(message); return { ...reply, retired: { ...reply.retired, total: 152 } }; };
  click($('#ef-retired-next')); await settle();
  assert.equal($('#ef-retired-status').getAttribute('data-kind'), 'error');
  const pins = Array.from({ length: 151 }, (_, n) => `sensor.archived_${String(n).padStart(3, '0')}`);
  const current = host({ archives: [archive({ pins })] }); const view = await mount(current);
  await preview(current, view);
  current.hass.handlers[RETIRED + 'get'] = message => {
    const reply = current.readArchive(message);
    return { ...reply, document: { ...reply.document, counts: { ...reply.document.counts, pins: 152 } }, pins: { ...reply.pins, total: 152 } };
  };
  click(view.$('#ef-retired-pins-next')); await settle();
  assert.equal(view.$('#ef-retired-status').getAttribute('data-kind'), 'error');
  assert.equal(canAdopt(view.$), false);
});

test('retired previews remain readable without a current document and adopt only into the selected same route', async () => {
  for (const documents of [[], [document({ dashboard: 'rooms', incarnation: CURRENT })], [document({ incarnation: OLD })]]) {
    const current = host({ documents }); const view = await mount(current), { $ } = view;
    await preview(current, view);
    assert.ok(text($('#ef-retired-pins')).includes('sensor.dormant'));
    assert.equal(canAdopt($), false);
    click($('#ef-retired-adopt')); await settle();
    assert.equal(calls(current, 'adopt_pins').length, 0);
  }
});

test('late archive detail replies cannot replace a newer selected archive or its adoption proof', async () => {
  const current = host({ archives: [archive(), archive({ incarnation: OTHER, pins: ['sensor.new_source'] })] });
  const view = await mount(current), { $ } = view;
  click($('#ef-retired-load')); await settle();
  const blocked = deferred(); let finish;
  current.hass.handlers[RETIRED + 'get'] = message => {
    if (message.retired_incarnation !== OLD) return current.readArchive(message);
    finish = () => blocked.resolve(current.readArchive(message)); return blocked.promise;
  };
  click(inspect($, OLD)); await settle();
  click(inspect($, OTHER)); await settle();
  assert.equal(calls(current, 'get').length, 1, 'retired browsing is serialized while an inspection is pending');
  current.hass.connection.listeners.get('ready')(); await settle();
  click($('#ef-retired-load')); await settle();
  click(inspect($, OTHER)); await settle();
  finish(); await settle();
  assert.ok(text($('#ef-retired-pins')).includes('sensor.new_source'));
  assert.ok(!text($('#ef-retired-pins')).includes('sensor.dormant'));
  click($('#ef-retired-adopt')); await settle();
  assert.equal(calls(current, 'adopt_pins')[0].retired_incarnation, OTHER);
});

test('archive read failures and malformed pages cannot replace current edit custody or authorize adoption', async () => {
  const patches = [reply => ({ ...reply, serving: true }), reply => ({ ...reply, snapshot: 'bad' }),
    reply => ({ ...reply, document: { ...reply.document, incarnation: OTHER } }),
    reply => ({ ...reply, pins: { ...reply.pins, total: reply.pins.total + 1 } })];
  for (const patch of patches) {
    const current = host(); const view = await mount(current), { $ } = view;
    current.hass.handlers[RETIRED + 'get'] = message => patch(current.readArchive(message));
    await preview(current, view);
    assert.equal($('#ef-retired-status').getAttribute('data-kind'), 'error');
    assert.equal(canAdopt($), false); assert.equal($('#ef-add').disabled, false);
    assert.equal(calls(current, 'adopt_pins').length, 0);
  }
  const current = host(); const view = await mount(current), { $ } = view;
  current.hass.handlers[RETIRED + 'get'] = () => fail('retired_not_found');
  await preview(current, view);
  assert.equal($('#ef-retired-status').getAttribute('data-kind'), 'error');
  assert.equal($('#ef-add').disabled, false);
});

test('an unresolved adoption serializes current edits and live hints until its authoritative readback', async () => {
  const current = host(); const view = await mount(current), { $ } = view; await preview(current, view);
  const blocked = deferred(); let finish;
  current.hass.handlers[RETIRED + 'adopt_pins'] = message => { finish = () => blocked.resolve(current.adopt(message)); return blocked.promise; };
  const oldMode = mode($, 'sensor.future'), oldFinding = findingAction($, 'dismiss_set');
  const before = writes(current, 'get').length;
  click($('#ef-retired-adopt')); click($('#ef-retired-adopt'));
  oldMode.value = 'pinned'; oldMode.fire('change', { target: oldMode }); click(oldFinding);
  for (let n = 0; n < 20; n++) view.hint();
  await settle();
  assert.equal(calls(current, 'adopt_pins').length, 1);
  assert.equal(writes(current, 'set_mode').length, 0); assert.equal(writes(current, 'set_finding_set').length, 0);
  assert.equal(writes(current, 'get').length, before);
  finish(); await settle();
  assert.equal(calls(current, 'adopt_pins').length, 1);
  assert.ok(writes(current, 'get').length > before);
  assert.equal($('#ef-status').getAttribute('data-kind'), 'ok');
});

test('mode and finding decisions share their latest edit counter with adoption', async () => {
  const current = host(); const view = await mount(current), { $ } = view; await preview(current, view);
  const select = mode($, 'sensor.future'); select.value = 'pinned'; select.fire('change', { target: select }); await settle();
  click(findingAction($, 'dismiss_set')); await settle();
  if (!canAdopt($)) await preview(current, view);
  click($('#ef-retired-adopt')); await settle();
  assert.equal(writes(current, 'set_mode')[0].edit_revision, 4);
  assert.equal(writes(current, 'set_finding_set')[0].edit_revision, 5);
  assert.equal(calls(current, 'adopt_pins')[0].edit_revision, 6);
});

test('an adoption result cannot show saved success before authoritative current readback completes', async () => {
  const current = host(); const view = await mount(current), { $ } = view; await preview(current, view);
  const blocked = deferred(); let release;
  current.hass.handlers[DOCUMENT + 'get'] = message => { release = () => blocked.resolve(current.read(message)); return blocked.promise; };
  click($('#ef-retired-adopt')); await settle();
  assert.equal(calls(current, 'adopt_pins').length, 1);
  assert.notEqual($('#ef-status').getAttribute('data-kind'), 'ok');
  release(); await settle();
  assert.equal($('#ef-status').getAttribute('data-kind'), 'ok');
  assert.equal(mode($, 'sensor.dormant').value, 'pinned');
});

for (const code of ['conflict', 'snapshot_changed', 'retirement_pending']) {
  test(`${code} adoption refusal holds for explicit Reload without replaying historical intent`, async () => {
    const current = host(); const view = await mount(current), { $ } = view; await preview(current, view);
    if (code === 'conflict') current.get('lovelace').edit_revision++;
    else if (code === 'snapshot_changed') current.archives[0].pins.push('sensor.archive_changed');
    else current.hass.handlers[RETIRED + 'adopt_pins'] = () => fail(code);
    click($('#ef-retired-adopt')); await settle();
    assert.equal(calls(current, 'adopt_pins').length, 1);
    assert.equal($('#ef-status').getAttribute('data-kind'), 'error'); assert.equal($('#ef-add').disabled, true);
    const before = writes(current, 'get').length; view.hint(); await settle();
    assert.equal(writes(current, 'get').length, before);
    click($('#ef-retired-adopt')); await settle(); assert.equal(calls(current, 'adopt_pins').length, 1);
    click($('#ef-reload')); await settle();
    assert.equal($('#ef-add').disabled, false); assert.equal(calls(current, 'adopt_pins').length, 1);
  });
}

test('nonstored or mismatched adoption replies cannot show saved success or replay intent', async () => {
  for (const patch of [{ stored: false }, { serving: true }, { dashboard: 'rooms' }, { retired_incarnation: OTHER },
    { incarnation: OTHER }, { edit_revision: 3 }, { added: -1 }, { added: 0 }, { already_pinned: 9 }]) {
    const current = host(); const view = await mount(current), { $ } = view; await preview(current, view);
    current.hass.handlers[RETIRED + 'adopt_pins'] = message => ({ ...current.adopt(message), ...patch });
    click($('#ef-retired-adopt')); await settle();
    assert.equal($('#ef-status').getAttribute('data-kind'), 'error'); assert.equal($('#ef-add').disabled, true);
    view.hint(); await settle();
    assert.equal(calls(current, 'adopt_pins').length, 1);
  }
});

test('hiding a pending adoption suppresses stale results and returning reads facts without replay', async () => {
  const current = host(); const view = await mount(current), { $, panel } = view; await preview(current, view);
  const blocked = deferred(); let finish;
  current.hass.handlers[RETIRED + 'adopt_pins'] = message => { finish = () => blocked.resolve(current.adopt(message)); return blocked.promise; };
  click($('#ef-retired-adopt')); panel.route = { path: '/all/settings' }; await settle();
  finish(); await settle();
  assert.equal($('#all-entities').hidden, true);
  panel.route = { path: '/all/entities' }; await settle();
  assert.equal(calls(current, 'adopt_pins').length, 1);
  assert.equal(mode($, 'sensor.dormant').value, 'pinned');
});

test('reconnect retires old preview callbacks and pending adoption errors without an automatic retry', async () => {
  const current = host(); const view = await mount(current), { $, panel } = view; await preview(current, view);
  const detached = inspect($), blocked = deferred();
  current.hass.handlers[RETIRED + 'adopt_pins'] = () => blocked.promise;
  click($('#ef-retired-adopt'));
  current.hass.connection.listeners.get('ready')(); await settle();
  blocked.resolve({ stored: false }); await settle();
  assert.notEqual($('#ef-status').getAttribute('data-kind'), 'error');
  const before = calls(current, 'get').length; click(detached); await settle();
  assert.equal(calls(current, 'get').length, before);
  assert.equal(calls(current, 'adopt_pins').length, 1);
  assert.equal(panel.route.path, '/all/entities');
});

test('admin loss and disconnection make retained retired controls inert', async () => {
  for (const transition of ['admin', 'disconnect']) {
    const current = host(); const view = await mount(current), { $, panel } = view; await preview(current, view);
    const oldInspect = inspect($), oldAdopt = $('#ef-retired-adopt');
    if (transition === 'admin') panel.hass = { ...current.hass, user: { id: 'u', is_admin: false } };
    else { panel.isConnected = false; panel.disconnectedCallback(); }
    await settle(); const before = calls(current, 'get').length;
    click(oldInspect); click(oldAdopt); await settle();
    assert.equal(calls(current, 'get').length, before); assert.equal(calls(current, 'adopt_pins').length, 0);
  }
});

test('retired metadata remains escaped text and its controls use the selected catalogue', async () => {
  markup.length = 0;
  const current = host({ archives: [archive({ identity: EVIL })] }); const view = await mount(current, 'pl'), { $ } = view;
  await preview(current, view);
  assert.ok((text($('#ef-retired-items')) + text($('#ef-retired-pins'))).includes(EVIL));
  assert.ok(!markup.some(html => html.includes(EVIL)), 'retired owner text never enters markup');
  const messages = frontendMessages('entityFilter', 'pl');
  for (const button of [$('#ef-retired-load'), inspect($), $('#ef-retired-adopt')]) {
    assert.ok(button.textContent.length > 0);
    assert.ok(Object.values(messages).includes(button.textContent), 'retired label comes from configured catalogue');
  }
});

test('a refresh with unchanged data keeps the retired catalogue and pin row nodes', async () => {
  const current = host(); const view = await mount(current);
  await preview(current, view);
  const items = [...view.$('#ef-retired-items').children], pins = [...view.$('#ef-retired-pins').children];
  assert.equal(items.length, 1); assert.equal(pins.length, 2);
  await current.hass.push(); await settle();
  items.forEach((row, index) => assert.equal(view.$('#ef-retired-items').children[index], row));
  pins.forEach((row, index) => assert.equal(view.$('#ef-retired-pins').children[index], row));
  assert.equal(view.$('#ef-retired-items').children.length, 1);
  assert.equal(view.$('#ef-retired-pins').children.length, 2);
});
