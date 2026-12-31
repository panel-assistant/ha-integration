import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { markup, tick, mount as mountSidebar } from './fixtures/sidebar-harness.mjs';
import { DOCUMENT, EVIL, fail, document, server } from './fixtures/entity-filter-document.mjs';
import { frontendMessages } from '../src/frontend-localization.mjs';

const RETIRED = DOCUMENT + 'retired/';
const OLD = '1'.repeat(32), CURRENT = 'c'.repeat(32), OTHER = '2'.repeat(32);
const AT = '2026-11-14T12:00:00Z';
const settle = async () => { for (let n = 0; n < 8; n++) await tick(); };
const deferred = () => { let resolve; const promise = new Promise(yes => { resolve = yes; }); return { promise, resolve }; };
const descendants = element => element ? [element, ...element.children.flatMap(descendants)] : [];
// Fact lines hold each fact and its separator in their own spans; compare the text with spacing collapsed.
const plain = value => String(value ?? '').replace(/\s+/g, ' ').trim();
const text = element => plain(descendants(element).map(child => child.textContent).join(' '));
const click = element => { assert.ok(element, 'expected visible retired removal action'); element.fire('click', { button: 0, preventDefault() {} }); };
const usable = element => !!element && !element.hidden && !element.disabled;
const calls = (current, name) => current.hass.ws.filter(message => message.type === RETIRED + name);
const writes = (current, name) => current.hass.ws.filter(message => message.type === DOCUMENT + name);
const row = ($, incarnation = OLD) => $('#ef-retired-items').children.find(item => item.getAttribute('data-retired') === incarnation);
const action = ($, name, incarnation = OLD) => descendants(row($, incarnation)).find(item => item.getAttribute('data-action') === name);
const mode = ($, id = 'sensor.future') => descendants($('#ef-entities')).find(item => item.getAttribute('data-entity') === id);
const page = (items, offset, limit) => ({ items: items.slice(offset, offset + limit), total: items.length,
  next_offset: offset + limit < items.length ? offset + limit : null });
const hash = (kind, value) => createHash('sha256').update(kind + JSON.stringify(value)).digest('hex');
const archive = (values = {}) => ({ dashboard: 'lovelace', identity: 'storage:lovelace', incarnation: OLD,
  retired_at: '2026-11-13T12:00:00Z', edit_revision: 77, pins: ['sensor.archived'], exclusions: ['switch.archived'], ...values });
const snapshot = item => { const { removal, ...content } = item; return hash('archive:', content); };
const pending = (values = {}) => { const item = archive(values); return { ...item, removal: { snapshot: snapshot(item), actor: EVIL, at: AT } }; };
const mounted = [];
test.beforeEach(() => { window.confirm = () => true; });
test.afterEach(() => { for (const panel of mounted.splice(0)) { panel.isConnected = false; panel.disconnectedCallback(); } });

// Selected retired/remove wire overlay only. Real Store/index durability and actor
// authorization are independently qualified through Core, not this mounted host.
function host({ archives = [archive()], documents = [document({ incarnation: CURRENT })] } = {}) {
  const current = server({ documents }), held = structuredClone(archives);
  const schema = (message, keys) => assert.deepEqual(Object.keys(message).filter(key => !keys.includes(key)), [], 'only selected owner fields');
  const find = message => held.find(item => item.dashboard === message.dashboard && item.incarnation === message.retired_incarnation);
  const listRows = () => held.map(({ dashboard, identity, incarnation, retired_at, removal }) => ({ dashboard, identity, incarnation, retired_at,
    ...(removal === undefined ? {} : { removal }) })).sort((a, b) => a.dashboard.localeCompare(b.dashboard) || a.incarnation.localeCompare(b.incarnation));
  const readList = message => {
    schema(message, ['type', 'offset', 'limit', 'snapshot']);
    const rows = listRows(), token = hash('catalogue:', rows);
    if (message.snapshot !== undefined && message.snapshot !== token) return fail('snapshot_changed');
    return structuredClone({ read_only: true, serving: false, snapshot: token, retired: page(rows, message.offset ?? 0, message.limit ?? 50) });
  };
  const readArchive = message => {
    schema(message, ['type', 'dashboard', 'retired_incarnation', 'offset', 'limit', 'snapshot']);
    const item = find(message); if (!item) return fail('retired_not_found');
    if (item.removal !== undefined) return fail('removal_pending');
    const token = snapshot(item); if (message.snapshot !== undefined && message.snapshot !== token) return fail('snapshot_changed');
    const { dashboard, identity, incarnation, retired_at, edit_revision } = item;
    return structuredClone({ read_only: true, serving: false, snapshot: token,
      document: { dashboard, identity, incarnation, retired_at, edit_revision, counts: { pins: item.pins.length, exclusions: item.exclusions.length } },
      pins: page([...item.pins].sort().map(entity_id => ({ entity_id })), message.offset ?? 0, message.limit ?? 50) });
  };
  const remove = message => {
    schema(message, ['type', 'dashboard', 'retired_incarnation', 'retired_snapshot']);
    const item = find(message); if (!item) return fail('retired_not_found');
    if (message.retired_snapshot !== (item.removal?.snapshot ?? snapshot(item))) return fail('snapshot_changed');
    if (current.get(message.dashboard)?.incarnation === item.incarnation) return fail('retirement_pending');
    held.splice(held.indexOf(item), 1);
    return { dashboard: item.dashboard, retired_incarnation: item.incarnation, removed: true, stored: true, serving: false };
  };
  current.hass.handlers[RETIRED + 'list'] = readList;
  current.hass.handlers[RETIRED + 'get'] = readArchive;
  current.hass.handlers[RETIRED + 'remove'] = remove;
  current.hass.handlers[RETIRED + 'adopt_pins'] = message => { if (find(message)?.removal !== undefined) return fail('removal_pending'); return fail('unexpected_adoption'); };
  return { ...current, archives: held, readList, readArchive, remove };
}
async function mount(current, language = 'en') {
  current.hass.language = language;
  const view = await mountSidebar(current.hass, false, '/all/entities'); mounted.push(view.panel); await settle();
  return { ...view, hint() { const feed = current.hass.connection.subscriptions.find(item => item.message.type === DOCUMENT + 'subscribe');
    assert.ok(feed); feed.callback({ type: 'invalidate' }); } };
}
async function load(view) { click(view.$('#ef-retired-load')); await settle(); }
async function preview(current, view, incarnation = OLD) {
  await load(view); click(action(view.$, 'inspect', incarnation)); await settle();
  assert.equal(calls(current, 'get').at(-1).retired_incarnation, incarnation);
}
function heldForReload(current, view, count = 1) {
  assert.equal(view.$('#ef-retired-status').getAttribute('data-kind'), 'error');
  assert.equal(view.$('#ef-add').disabled, true);
  assert.equal(calls(current, 'remove').length, count);
}

for (const sorted of [false, true]) test(`a removal lost with the connection waits for Reload and says so${sorted ? ', even after a sort pressed while away' : ''}`, async () => {
  const current = host(), view = await mount(current), { hass } = current;
  await preview(current, view);
  const kept = { ...hass.handlers };
  for (const type of Object.keys(kept)) if (type.startsWith(DOCUMENT)) hass.handlers[type] = () => { hass.connection.connected = false; return Promise.reject(3); };
  click(view.$('#ef-retired-remove')); await settle();
  if (sorted) { click(view.$('#ef-sort-entity_id')); await settle(); }
  Object.assign(hass.handlers, kept);
  hass.connection.connected = true;
  const before = writes(current, 'get').length;
  hass.connection.listeners.get('ready')(); await settle();
  assert.equal(writes(current, 'get').length, before);
  assert.equal(view.$('#ef-add').disabled, true);
  assert.equal(view.$('#ef-status').getAttribute('data-kind'), 'error', 'the page says why it is locked');
  assert.equal(view.$('#ef-status').textContent, frontendMessages('entityFilter', 'en').failed);
  assert.equal(calls(current, 'remove').length, 1);
});

// Public expectations were frozen with the implementation owner before edits.
test('Cancel preserves the archive and explicit removal sends its full inspected proof without changing the current replacement', async () => {
  const current = host(), view = await mount(current), { $ } = view; await preview(current, view);
  const before = structuredClone(current.get('lovelace')), prompts = [];
  const proof = current.readArchive(calls(current, 'get')[0]).snapshot;
  window.confirm = message => { prompts.push(message); return false; };
  click($('#ef-retired-remove')); await settle();
  assert.equal(calls(current, 'remove').length, 0); assert.equal(current.archives.length, 1);
  assert.ok(prompts[0].includes('lovelace') && prompts[0].includes(OLD));
  assert.match(prompts[0], /permanent|cannot.*undo/i); assert.match(prompts[0], /current|panel/i);
  window.confirm = () => true; click($('#ef-retired-remove')); await settle();
  assert.deepEqual(calls(current, 'remove'), [{ type: RETIRED + 'remove', dashboard: 'lovelace', retired_incarnation: OLD, retired_snapshot: proof }]);
  assert.deepEqual(current.get('lovelace'), before);
  assert.equal(mode($).value, 'automatic');
  assert.equal($('#ef-retired-status').getAttribute('data-kind'), 'ok');
  assert.equal(row($), undefined); assert.ok(writes(current, 'get').length >= 2);
  const select = mode($); select.value = 'pinned'; select.fire('change', { target: select }); await settle();
  assert.equal(writes(current, 'set_mode')[0].incarnation, CURRENT); assert.equal(writes(current, 'set_mode')[0].edit_revision, 4);
});

test('pending removal is visible escaped text and retries only explicitly with the original marker snapshot', async () => {
  markup.length = 0;
  const current = host({ archives: [pending()] }), view = await mount(current, 'pl'), { $ } = view;
  await load(view); const retry = action($, 'retry-remove'); assert.ok(usable(retry));
  assert.ok(text(row($)).includes(EVIL)); assert.ok(text(row($)).includes(new Date(AT).toLocaleString()));
  assert.ok(!markup.some(html => html.includes(EVIL)));
  assert.ok(Object.values(frontendMessages('entityFilter', 'pl')).includes(retry.textContent));
  assert.equal(usable(action($, 'inspect')), false); assert.equal(usable($('#ef-retired-adopt')), false);
  if (action($, 'inspect')) click(action($, 'inspect'));
  click($('#ef-retired-adopt')); await settle();
  assert.equal(calls(current, 'get').length, 0); assert.equal(calls(current, 'adopt_pins').length, 0);
  const prompts = []; window.confirm = message => { prompts.push(message); return false; };
  click(retry); await settle(); assert.equal(calls(current, 'remove').length, 0);
  assert.ok(prompts[0].includes(OLD) && prompts[0].includes('lovelace'));
  window.confirm = () => true; click(retry); await settle();
  assert.deepEqual(calls(current, 'remove'), [{ type: RETIRED + 'remove', dashboard: 'lovelace', retired_incarnation: OLD,
    retired_snapshot: pending().removal.snapshot }]);
  assert.equal(calls(current, 'get').length, 0); assert.equal($('#ef-retired-status').getAttribute('data-kind'), 'ok');
});

test('malformed pending markers cannot become readable archives or usable removal authority', async () => {
  for (const removal of [null, {}, { ...pending().removal, snapshot: 'bad' }, { ...pending().removal, actor: 4 }, { ...pending().removal, at: 'invalid' }]) {
    const current = host({ archives: [archive({ removal })] }), view = await mount(current), { $ } = view; await load(view);
    assert.equal(usable(action($, 'retry-remove')), false); assert.equal(usable(action($, 'inspect')), false);
    if (action($, 'retry-remove')) click(action($, 'retry-remove'));
    click($('#ef-retired-remove')); await settle();
    assert.equal(calls(current, 'remove').length, 0); assert.equal(calls(current, 'get').length, 0);
  }
});

test('removal serializes edits adoption and live hints and waits for fresh catalogue and current readback', async () => {
  const current = host(), view = await mount(current), { $ } = view; await preview(current, view);
  const blocked = deferred(); let finish;
  current.hass.handlers[RETIRED + 'remove'] = message => { finish = () => blocked.resolve(current.remove(message)); return blocked.promise; };
  const oldMode = mode($), oldAdopt = $('#ef-retired-adopt'); const before = writes(current, 'get').length;
  click($('#ef-retired-remove')); click($('#ef-retired-remove'));
  oldMode.value = 'pinned'; oldMode.fire('change', { target: oldMode }); click(oldAdopt);
  for (let n = 0; n < 12; n++) view.hint(); await settle();
  assert.equal(calls(current, 'remove').length, 1); assert.equal(writes(current, 'set_mode').length, 0);
  assert.equal(calls(current, 'adopt_pins').length, 0); assert.equal(writes(current, 'get').length, before);
  const catalogue = deferred(), readback = deferred(); let releaseList, releaseCurrent;
  current.hass.handlers[RETIRED + 'list'] = message => { releaseList = () => catalogue.resolve(current.readList(message)); return catalogue.promise; };
  current.hass.handlers[DOCUMENT + 'get'] = message => { releaseCurrent = () => readback.resolve(current.read(message)); return readback.promise; };
  finish(); await settle(); assert.notEqual($('#ef-retired-status').getAttribute('data-kind'), 'ok');
  assert.ok(releaseList || releaseCurrent, 'authoritative readback must be requested');
  if (releaseList) {
    releaseList(); await settle(); assert.notEqual($('#ef-retired-status').getAttribute('data-kind'), 'ok');
    assert.ok(releaseCurrent); releaseCurrent();
  } else {
    releaseCurrent(); await settle(); assert.notEqual($('#ef-retired-status').getAttribute('data-kind'), 'ok');
    assert.ok(releaseList); releaseList();
  }
  await settle();
  assert.equal($('#ef-retired-status').getAttribute('data-kind'), 'ok'); assert.equal(calls(current, 'remove').length, 1);
});

test('nonstored nonremoved serving or mismatched removal replies hold Reload without success or replay', async () => {
  for (const patch of [{ stored: false }, { removed: false }, { serving: true }, { stored: 1 }, { removed: 1 }, { serving: undefined }, { dashboard: 'rooms' }, { retired_incarnation: OTHER }]) {
    const current = host(), view = await mount(current), { $ } = view; await preview(current, view);
    current.hass.handlers[RETIRED + 'remove'] = message => ({ ...current.remove(message), ...patch });
    click($('#ef-retired-remove')); await settle(); heldForReload(current, view);
    view.hint(); click($('#ef-retired-remove')); await settle(); assert.equal(calls(current, 'remove').length, 1);
    click($('#ef-reload')); await settle(); assert.equal($('#ef-add').disabled, false); assert.equal(calls(current, 'remove').length, 1);
  }
});

test('success requires coherent fresh catalogue absence across all pages and a usable current readback', async () => {
  for (const fault of ['still-present-on-later-page', 'changed-page-snapshot', 'changed-page-total', 'malformed-catalogue', 'failed-current-readback']) {
    const archives = [archive(), ...Array.from({ length: 101 }, (_, n) => archive({ dashboard: 'aaa', incarnation: (n + 16).toString(16).padStart(32, '0') }))];
    const current = host({ archives }), view = await mount(current), { $ } = view;
    await load(view); while (!action($, 'inspect')) { click($('#ef-retired-next')); await settle(); }
    click(action($, 'inspect')); await settle();
    if (fault === 'still-present-on-later-page') current.hass.handlers[RETIRED + 'remove'] = () => ({ dashboard: 'lovelace', retired_incarnation: OLD, stored: true, serving: false, removed: true });
    const realRemove = current.hass.handlers[RETIRED + 'remove'];
    current.hass.handlers[RETIRED + 'remove'] = message => {
      const reply = realRemove(message);
      if (fault === 'changed-page-snapshot') current.hass.handlers[RETIRED + 'list'] = input => ({ ...current.readList(input), ...(input.offset === 100 ? { snapshot: 'b'.repeat(64) } : {}) });
      if (fault === 'changed-page-total') current.hass.handlers[RETIRED + 'list'] = input => { const page = current.readList(input); return input.offset === 50 ? { ...page, retired: { ...page.retired, total: page.retired.total + 1 } } : page; };
      if (fault === 'malformed-catalogue') current.hass.handlers[RETIRED + 'list'] = input => ({ ...current.readList(input), serving: true });
      if (fault === 'failed-current-readback') current.hass.handlers[DOCUMENT + 'get'] = () => fail('storage_error');
      return reply;
    };
    const beforeList = calls(current, 'list').length;
    click($('#ef-retired-remove')); await settle(); heldForReload(current, view);
    const fresh = calls(current, 'list').slice(beforeList).filter(message => message.snapshot !== undefined);
    if (fault === 'still-present-on-later-page') assert.ok(fresh.length > 0, 'absence checking crosses catalogue pages');
    click($('#ef-retired-remove')); await settle(); assert.equal(calls(current, 'remove').length, 1);
  }
});

test('stale snapshot source refusals and lost acknowledgement require explicit Reload and never replay removal', async () => {
  for (const code of ['snapshot_changed', 'retirement_pending', 'invalid_document', 'storage_error', 'retired_not_found', 'lost_ack']) {
    const current = host(), view = await mount(current), { $ } = view; await preview(current, view);
    current.hass.handlers[RETIRED + 'remove'] = message => { if (code === 'lost_ack') current.remove(message); return fail(code); };
    click($('#ef-retired-remove')); await settle(); heldForReload(current, view);
    const before = writes(current, 'get').length; view.hint(); click($('#ef-retired-remove')); await settle();
    assert.equal(writes(current, 'get').length, before); assert.equal(calls(current, 'remove').length, 1);
    click($('#ef-reload')); await settle(); await load(view);
    assert.equal(calls(current, 'remove').length, 1); assert.equal($('#ef-add').disabled, false);
    assert.equal(!!row($), code !== 'lost_ack');
  }
});

test('detached pending controls and confirmation-time selection retirement cannot reuse archive proof', async () => {
  const current = host({ archives: [pending(), ...Array.from({ length: 60 }, (_, n) => archive({ dashboard: 'zzz', incarnation: (n + 16).toString(16).padStart(32, '0') }))] });
  const view = await mount(current), { $ } = view; await load(view);
  const oldRetry = action($, 'retry-remove'); assert.ok(oldRetry);
  click($('#ef-retired-next')); await settle(); click(oldRetry); await settle(); assert.equal(calls(current, 'remove').length, 0);
  const second = host(), other = await mount(second); await preview(second, other);
  const oldRemove = other.$('#ef-retired-remove'); click(other.$('#ef-reload')); await settle();
  click(oldRemove); await settle(); assert.equal(calls(second, 'remove').length, 0);
  await preview(second, other);
  window.confirm = () => { other.panel.route = { path: '/all/settings' }; return true; };
  click(other.$('#ef-retired-remove')); await settle(); assert.equal(calls(second, 'remove').length, 0);
});

test('hide and reconnect retire pending removal results without stale success or automatic replay', async () => {
  for (const transition of ['hide', 'reconnect']) {
    const current = host(), view = await mount(current), { $, panel } = view; await preview(current, view);
    const blocked = deferred(); let finish;
    current.hass.handlers[RETIRED + 'remove'] = message => { finish = () => blocked.resolve(current.remove(message)); return blocked.promise; };
    click($('#ef-retired-remove')); await settle();
    if (transition === 'hide') panel.route = { path: '/all/settings' }; else current.hass.connection.listeners.get('ready')();
    await settle(); finish(); await settle();
    assert.notEqual($('#ef-retired-status').getAttribute('data-kind'), 'ok');
    if (transition === 'hide') panel.route = { path: '/all/entities' };
    await settle(); await load(view); assert.equal(row($), undefined); assert.equal(calls(current, 'remove').length, 1);
  }
});

test('admin loss and disconnection make retained ordinary and pending removal controls inert', async () => {
  for (const transition of ['admin', 'disconnect']) for (const isPending of [false, true]) {
    const current = host({ archives: [isPending ? pending() : archive()] }), view = await mount(current), { $, panel } = view;
    if (isPending) await load(view); else await preview(current, view);
    const old = isPending ? action($, 'retry-remove') : $('#ef-retired-remove'); assert.ok(old);
    if (transition === 'admin') panel.hass = { ...current.hass, user: { id: 'u', is_admin: false } };
    else { panel.isConnected = false; panel.disconnectedCallback(); }
    await settle(); click(old); await settle(); assert.equal(calls(current, 'remove').length, 0);
  }
});

test('archives without a current document remain removable and passive lifecycle reads never replay pending intent', async () => {
  const current = host({ documents: [], archives: [pending()] }), view = await mount(current), { $ } = view;
  await load(view); view.hint(); await settle(); current.hass.connection.listeners.get('ready')(); await settle(); await load(view);
  assert.equal(calls(current, 'remove').length, 0);
  click(action($, 'retry-remove')); await settle();
  assert.equal(calls(current, 'remove').length, 1); assert.equal($('#ef-retired-status').getAttribute('data-kind'), 'ok');
  assert.equal(row($), undefined); assert.equal(current.get('lovelace'), undefined);
});
