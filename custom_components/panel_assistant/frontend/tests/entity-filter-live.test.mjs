import test from 'node:test';
import assert from 'node:assert/strict';
import { tick, mount as mountSidebar, UPDATES_TYPE } from './fixtures/sidebar-harness.mjs';
import { DOCUMENT, PROOF, fail, entity, document, server, openSets } from './fixtures/entity-filter-document.mjs';
import { EntityFilter, ENTITY_FILTER_MARKUP } from '../src/entity-filter.mjs';
import { frontendMessages } from '../src/frontend-localization.mjs';

const SUBSCRIBE = DOCUMENT + 'subscribe';
const settle = async () => { for (let n = 0; n < 4; n++) await tick(); };
const click = element => element.fire('click', { button: 0, preventDefault() {} });
const descendants = element => [element, ...element.children.flatMap(descendants)];
const mode = ($, id) => descendants($('#ef-entities')).find(element => element.getAttribute('data-entity') === id);
const changeMode = ($, id, value) => { const control = mode($, id); assert.ok(control, `missing entity ${id}`); control.value = value; control.fire('change', { target: control }); };
const search = ($, value) => { $('#ef-search').value = value; $('#ef-search').fire('input', { target: $('#ef-search') }); };
const choose = ($, value) => { $('#ef-dashboard').value = value; $('#ef-dashboard').fire('change', { target: $('#ef-dashboard') }); };
const calls = (current, command) => current.hass.ws.filter(message => message.type === DOCUMENT + command);
const deferred = () => { let resolve, reject; const promise = new Promise((yes, no) => { resolve = yes; reject = no; }); return { promise, resolve, reject }; };
const mounted = [];
test.beforeEach(() => { window.confirm = () => true; });
test.afterEach(() => { for (const dispose of mounted.splice(0)) dispose(); });

// Exercise the public controller on mounted markup and actual event handlers. Only the
// authenticated WS host is simulated; its ID reuse models home-assistant-js-websocket.
function live(options = {}, { pending = false, initial = true, refusal } = {}) {
  const current = server(options);
  const connection = current.hass.connection;
  const feeds = [], events = [], active = new Map();
  let epoch = 0;
  const sidebarList = connection.subscribeMessage.bind(connection);
  connection.subscribeMessage = (callback, message, subscribeOptions) => {
    // The mounted sidebar's own panel list goes to the shared harness.
    if (message.type === UPDATES_TYPE) return sidebarList(callback, message, subscribeOptions);
    if (message.type !== SUBSCRIBE) throw Error(`unexpected subscription ${message.type}`);
    const gate = deferred();
    const feed = { callback, message, options: subscribeOptions, gate, epoch, unsubscribed: 0 };
    feeds.push(feed); active.set(1, feed);
    feed.hint = () => { events.push({ epoch: feed.epoch, type: 'invalidate' }); callback({ type: 'invalidate' }); };
    feed.establish = () => gate.resolve(() => {
      feed.unsubscribed++;
      active.delete(1); // Old unsubscribe would incorrectly remove a reused successor ID.
      return Promise.resolve();
    });
    if (initial && !refusal) feed.hint();
    if (refusal) gate.reject(Object.assign(Error(refusal), { code: refusal }));
    else if (!pending) feed.establish();
    return gate.promise;
  };
  const element = new HTMLElement();
  element.attachShadow(); element.shadowRoot.innerHTML = ENTITY_FILTER_MARKUP;
  let hass = current.hass;
  const view = new EntityFilter(element.shadowRoot, { hass: () => hass });
  const $ = selector => element.shadowRoot.querySelector(selector);
  const hide = () => view.hide();
  mounted.push(hide);
  return { ...current, view, $, feeds, events, active,
    reconnect() { epoch++; active.clear(); view.reconnected(); },
    replace(next) { hass = next; view.show(); },
    refuse(value) { refusal = value; },
  };
}

test('live view has one feed across repeated show and handles initial invalidation before subscribe settles', async () => {
  const current = live({}, { pending: true });
  current.view.show(); current.view.show(); current.view.show(); await settle();
  assert.equal(current.feeds.length, 1);
  assert.deepEqual(current.feeds[0].message, { type: SUBSCRIBE });
  assert.deepEqual(current.feeds[0].options, { resubscribe: false });
  assert.equal(current.events.length, 1, 'the first hint was delivered before establishment');
  assert.ok(calls(current, 'get').length > 0);
  current.get('lovelace').entities.push(entity('sensor.arrived', { candidate: true }));
  current.feeds[0].hint(); await settle();
  current.feeds[0].establish(); await settle();
  assert.ok(mode(current.$, 'sensor.arrived'), 'hints received before subscribe resolution reach the real view');
  assert.equal(current.feeds.length, 1);
  current.view.hide(); await settle();
  assert.equal(current.feeds[0].unsubscribed, 1);
});

test('live invalidation bursts during a blocked read coalesce into one serial follow-up', async () => {
  const current = live(); current.view.show(); await settle();
  const before = calls(current, 'get').length;
  const blocked = deferred(); let started = 0, concurrent = 0, maximum = 0;
  current.hass.handlers[DOCUMENT + 'get'] = async message => {
    concurrent++; maximum = Math.max(maximum, concurrent);
    const reply = current.read(message);
    try { if (++started === 1) await blocked.promise; return reply; }
    finally { concurrent--; }
  };
  current.feeds[0].hint(); await settle();
  assert.equal(started, 1);
  current.get('lovelace').entities.push(entity('sensor.latest', { candidate: true }));
  for (let n = 0; n < 25; n++) current.feeds[0].hint();
  await settle(); assert.equal(started, 1, 'no read starts while the prior one is unresolved');
  blocked.resolve(); await settle();
  assert.equal(calls(current, 'get').length - before, 2);
  assert.equal(maximum, 1);
  assert.ok(mode(current.$, 'sensor.latest'));
  assert.equal(calls(current, 'set_mode').length, 0);
});

test('live refresh preserves selected dashboard, query, entity page and findings on a new whole snapshot', async () => {
  const rows = Array.from({ length: 205 }, (_, n) => entity(`sensor.item_${String(n).padStart(3, '0')}`, { static: true, exclusion_confirmation: PROOF }));
  const findings = Array.from({ length: 105 }, (_, n) => ({ type: 'diagnostic', reason: `finding ${n}`, source: `views[0].cards[${n}]`, view: 'v', present: true }));
  const current = live({ documents: [document(), document({ dashboard: 'rooms', incarnation: 'rooms-incarnation', entities: rows, findings })], present: rows.map(row => row.entity_id) });
  const { $ } = current; current.view.show(); await settle();
  choose($, 'rooms'); await settle(); click($('#ef-next')); await settle();
  await openSets($, settle);
  const setPage = name => descendants($('#ef-findings')).find(node => node.getAttribute('data-action') === name);
  setPage('next').fire('click', {}); await settle();
  search($, 'item_1');
  const old = mode($, 'sensor.item_100'); assert.ok(old);
  const oldSnapshot = calls(current, 'get').at(-1).snapshot;
  current.get('rooms').entities[100].pinned = true;
  current.get('rooms').entities[100].exclusion_confirmation = 'd'.repeat(64);
  current.get('rooms').edit_revision++;
  current.get('rooms').findings[50].reason = 'fresh finding';
  current.feeds[0].hint(); await settle();
  assert.equal($('#ef-dashboard').value, 'rooms');
  assert.equal($('#ef-search').value, 'item_1');
  assert.equal($('#ef-page').textContent, '101–200 of 205');
  assert.equal(mode($, 'sensor.item_100').value, 'pinned');
  assert.match(descendants($('#ef-findings')).map(node => node.textContent).join(' '), /fresh finding/, 'the open set keeps its page');
  assert.notEqual(calls(current, 'get').at(-1).snapshot, oldSnapshot, 'refresh cannot reuse the old snapshot fence');
  old.value = 'excluded'; old.fire('change', { target: old }); await settle();
  assert.equal(calls(current, 'set_mode').length, 0, 'detached controls cannot reuse old exclusion proof');
  changeMode($, 'sensor.item_100', 'excluded'); await settle();
  assert.equal(calls(current, 'set_mode')[0].exclusion_confirmation, 'd'.repeat(64));
  assert.equal($('#ef-status').getAttribute('data-kind'), 'ok');
});

test('live refresh clamps a shrinking entity page and lists the shrunk findings with freshly bounded reads', async () => {
  const rows = Array.from({ length: 205 }, (_, n) => entity(`sensor.item_${String(n).padStart(3, '0')}`, { candidate: true }));
  const findings = Array.from({ length: 105 }, (_, n) => ({ type: 'diagnostic', reason: `finding ${n}`, source: `views[0].cards[${n}]`, view: 'v', present: true }));
  const current = live({ documents: [document({ entities: rows, findings })] });
  const { $ } = current; current.view.show(); await settle();
  click($('#ef-next')); await settle(); click($('#ef-next')); await settle();
  assert.equal($('#ef-page').textContent, '201–205 of 205');
  current.get('lovelace').entities.splice(103);
  current.get('lovelace').findings.splice(52);
  current.feeds[0].hint(); await settle();
  assert.equal($('#ef-page').textContent, '101–103 of 103');
  assert.equal($('#ef-findings-count').textContent, '52');
  assert.equal($('#ef-entities').children.length, 3);
  assert.equal($('#ef-next').disabled, true);
  assert.ok(calls(current, 'get').every(message => message.limit <= 100 && message.findings_limit <= 100));
});

test('hints during an edit wait for settled storage and authoritative readback without repeating intent', async () => {
  const current = live(); const { $ } = current; current.view.show(); await settle();
  const blocked = deferred(); let finish;
  current.hass.handlers[DOCUMENT + 'set_mode'] = message => { finish = () => blocked.resolve(current.write(message)); return blocked.promise; };
  const before = calls(current, 'get').length;
  changeMode($, 'sensor.future', 'pinned');
  for (let n = 0; n < 20; n++) current.feeds[0].hint();
  await settle();
  assert.equal(calls(current, 'set_mode').length, 1);
  assert.equal(calls(current, 'get').length, before, 'hints cannot read ahead of unresolved storage');
  finish(); await settle();
  assert.equal(calls(current, 'set_mode').length, 1);
  assert.ok(calls(current, 'get').length > before);
  assert.equal(mode($, 'sensor.future').value, 'pinned');
  assert.equal($('#ef-status').getAttribute('data-kind'), 'ok');
  assert.equal($('#ef-status').textContent, frontendMessages('entityFilter', 'en').saved);
});

test('a choice made while the page refreshes itself is saved, and the older facts of that refresh cannot undo it', async () => {
  const current = live(); const { $ } = current; current.view.show(); await settle();
  current.hass.handlers[DOCUMENT + 'set_mode'] = message => { const reply = current.write(message); current.feeds[0].hint(); return reply; };
  // A refresh names no incarnation, an edit's readback does. Each refresh is held with the facts of its request.
  const refreshes = [];
  current.hass.handlers[DOCUMENT + 'get'] = message => {
    const reply = current.read(message);
    if (message.incarnation !== undefined) return reply;
    const gate = deferred(); refreshes.push(gate);
    return gate.promise.then(() => reply);
  };
  changeMode($, 'sensor.future', 'pinned'); await settle();
  assert.equal(refreshes.length, 1, 'the refresh after the first edit is still reading');
  changeMode($, 'sensor.indoor', 'pinned'); await settle();
  refreshes[0].resolve(); await settle();
  assert.deepEqual({ sent: calls(current, 'set_mode').map(message => message.entity_id), shown: mode($, 'sensor.indoor').value, status: $('#ef-status').textContent },
    { sent: ['sensor.future', 'sensor.indoor'], shown: 'pinned', status: frontendMessages('entityFilter', 'en').saved });
});

test('a refresh that finds the analysis gone says so instead of keeping the last saved choice', async () => {
  const current = live(); const { $ } = current; const doc = current.get('lovelace'); doc.add_only = false;
  current.hass.handlers[DOCUMENT + 'set_add_only'] = ({ add_only }) => {
    Object.assign(doc, { add_only, edit_revision: doc.edit_revision + 1, revision: doc.revision + 1 });
    return { dashboard: doc.dashboard, incarnation: doc.incarnation, edit_revision: doc.edit_revision, revision: doc.revision, add_only, changed: true, stored: true, serving: false };
  };
  current.view.show(); await settle();
  $('#ef-add-only').checked = true; $('#ef-add-only').fire('change', { target: $('#ef-add-only') }); await settle();
  const messages = frontendMessages('entityFilter', 'en');
  assert.equal($('#ef-status').textContent, messages.addOnlySaved);
  doc.analysis_available = false; current.feeds[0].hint(); await settle();
  assert.equal($('#ef-status').textContent, messages.unavailable);
});

test('a refresh that brings someone else\'s change no longer says the last choice was saved', async () => {
  const current = live(); const { $ } = current; current.view.show(); await settle();
  const messages = frontendMessages('entityFilter', 'en');
  changeMode($, 'sensor.future', 'pinned'); await settle();
  current.feeds[0].hint(); await settle();
  assert.equal($('#ef-status').textContent, messages.saved, 'the refresh the save itself causes keeps it');
  const doc = current.get('lovelace'); const row = doc.entities.find(entity => entity.entity_id === 'sensor.future');
  Object.assign(row, { pinned: false, manual: null }); doc.edit_revision++; doc.revision++;
  current.feeds[0].hint(); await settle();
  assert.equal(mode($, 'sensor.future').value, 'automatic');
  assert.equal($('#ef-status').textContent, messages.refreshed);
});

test('a choice made while someone else\'s change is being read is refused without emptying the page', async () => {
  const current = live(); const { $ } = current; current.view.show(); await settle();
  const gate = deferred(); let held = 0;
  current.hass.handlers[DOCUMENT + 'get'] = message => {
    if (message.incarnation === undefined && !held++) return gate.promise.then(() => current.read(message));
    return current.read(message);
  };
  const theirs = current.get('lovelace'); theirs.edit_revision++; theirs.revision++;
  current.feeds[0].hint(); await settle();
  changeMode($, 'sensor.future', 'pinned'); await settle();
  assert.equal($('#ef-status').textContent, frontendMessages('entityFilter', 'en').conflict);
  changeMode($, 'sensor.future', 'pinned'); await settle();
  gate.resolve(); await settle();
  assert.equal(mode($, 'sensor.future').value, 'pinned', 'the page was read again, so the second try is stored');
  assert.equal($('#ef-status').textContent, frontendMessages('entityFilter', 'en').saved);
});

for (const error of ['conflict', 'exclusion_confirmation_required']) {
  test(`${error} reload hold survives live hints and reconnect without replaying an edit`, async () => {
    const current = live(); const { $ } = current; current.view.show(); await settle();
    current.hass.handlers[DOCUMENT + 'set_mode'] = () => fail(error);
    changeMode($, error === 'conflict' ? 'sensor.future' : 'light.kitchen', error === 'conflict' ? 'pinned' : 'excluded'); await settle();
    const before = calls(current, 'get').length;
    const status = $('#ef-status').textContent;
    current.feeds[0].hint(); current.reconnect(); await settle();
    current.feeds.at(-1).hint(); await settle();
    assert.equal(calls(current, 'get').length, before, 'live change cannot silently clear a deliberate reload hold');
    assert.equal($('#ef-status').textContent, status);
    assert.equal($('#ef-add').disabled, true);
    assert.equal(calls(current, 'set_mode').length, 1);
    click($('#ef-reload')); await settle();
    assert.ok(calls(current, 'get').length > before);
    assert.equal($('#ef-add').disabled, false);
    assert.equal(calls(current, 'set_mode').length, 1);
  });
}

for (const lost of ['the first read', 'a later page', 'another dashboard', 'a read whose tab was then hidden']) {
  test(`${lost} lost with the connection is read again when Home Assistant is back`, async () => {
    const current = live(); const { $, hass } = current;
    const read = hass.handlers[DOCUMENT + 'get'], list = hass.handlers[DOCUMENT + 'list'];
    const drop = () => {
      hass.connection.connected = false;
      hass.handlers[DOCUMENT + 'get'] = hass.handlers[DOCUMENT + 'list'] = () => Promise.reject(3);
    };
    if (lost === 'a later page') { current.view.show(); await settle(); drop(); click($('#ef-sort-entity_id')); }
    else if (lost === 'another dashboard') { current.view.show(); await settle(); drop(); choose($, 'rooms'); }
    else { drop(); current.view.show(); }
    await settle();
    assert.equal($('#ef-status').getAttribute('data-kind'), 'error');
    if (lost.endsWith('hidden')) current.view.hide();
    Object.assign(hass.handlers, { [DOCUMENT + 'get']: read, [DOCUMENT + 'list']: list });
    hass.connection.connected = true;
    current.reconnect();
    if (lost.endsWith('hidden')) current.view.show();
    await settle();
    assert.ok(descendants($('#ef-entities')).some(element => element.getAttribute('data-entity')), 'the entities are shown without pressing Reload');
    assert.notEqual($('#ef-status').getAttribute('data-kind'), 'error');
  });
}

test('a read that failed for another reason waits for Reload across a reconnect and a hidden tab', async () => {
  const current = live(); const { $, hass } = current;
  const read = hass.handlers[DOCUMENT + 'get'];
  hass.handlers[DOCUMENT + 'get'] = () => fail('storage_error');
  current.view.show(); await settle();
  hass.handlers[DOCUMENT + 'get'] = read;
  const before = calls(current, 'get').length;
  current.reconnect(); await settle();
  current.view.hide(); current.view.show(); await settle();
  assert.equal(calls(current, 'get').length, before);
  assert.equal($('#ef-add').disabled, true);
});

test('an edit lost with the connection keeps the Reload hold, because it may have been stored', async () => {
  const current = live(); const { $, hass } = current; current.view.show(); await settle();
  hass.handlers[DOCUMENT + 'set_mode'] = () => { hass.connection.connected = false; return Promise.reject(3); };
  changeMode($, 'sensor.future', 'pinned'); await settle();
  const before = calls(current, 'get').length;
  hass.connection.connected = true; current.reconnect(); await settle();
  assert.equal(calls(current, 'get').length, before);
  assert.equal($('#ef-status').getAttribute('data-kind'), 'error');
  assert.equal($('#ef-add').disabled, true);
});

for (const pending of [false, true]) {
  test(`reconnect protects reused subscription IDs from ${pending ? 'pending' : 'active'} old unsubscribe and callbacks`, async () => {
    const current = live({}, { pending }); current.view.show(); await settle();
    const first = current.feeds[0];
    current.reconnect(); await settle();
    const second = current.feeds[1]; assert.ok(second);
    second.establish(); if (pending) first.establish(); await settle();
    assert.equal(first.unsubscribed, 0, 'the new socket owns the reused ID');
    assert.equal(current.active.get(1), second);
    const before = calls(current, 'get').length;
    first.hint(); await settle();
    assert.equal(calls(current, 'get').length, before, 'retired callback cannot repaint or initiate work');
    current.view.hide(); current.view.hide(); await settle();
    assert.equal(second.unsubscribed, 1);
    assert.equal(current.active.size, 0);
  });
}

test('a feed something else on the page ended is opened again once, and reads what changed meanwhile', async () => {
  const current = live(); current.view.show(); await settle();
  current.get('lovelace').entities.push(entity('sensor.arrived', { candidate: true }));
  current.feeds[0].callback({ kind: 'ended' }); await settle();
  assert.equal(current.feeds.length, 2);
  assert.equal(current.feeds[0].unsubscribed, 0, 'Home Assistant has already ended it');
  assert.ok(mode(current.$, 'sensor.arrived'));
  current.view.hide(); await settle();
  assert.equal(current.feeds[1].unsubscribed, 1);
  current.feeds[1].callback({ kind: 'ended' }); await settle();
  assert.equal(current.feeds.length, 2);
});

test('hide cleans a pending subscription on its captured live connection once and ignores late hints', async () => {
  const current = live({}, { pending: true }); current.view.show(); await settle();
  const first = current.feeds[0]; current.view.hide(); current.view.hide();
  const before = calls(current, 'get').length;
  first.hint(); first.establish(); await settle();
  assert.equal(first.unsubscribed, 1);
  assert.equal(current.active.size, 0);
  assert.equal(calls(current, 'get').length, before);
  assert.equal(current.$('#all-entities').hidden, true);
});

test('connection replacement cleans its captured connection and ignores late subscription completion', async () => {
  const old = live({}, { pending: true }); old.view.show(); await settle();
  const successor = live({ documents: [document({ entities: [entity('sensor.successor', { candidate: true })] })] });
  old.replace(successor.hass); await settle();
  old.feeds[0].establish(); await settle();
  assert.equal(old.feeds[0].unsubscribed, 1, 'the captured old connection is still safe to clean');
  assert.equal(successor.feeds.length, 1);
  assert.ok(mode(old.$, 'sensor.successor'));
  const before = successor.hass.ws.length;
  old.feeds[0].hint(); await settle();
  assert.equal(successor.hass.ws.length, before);
  old.view.hide(); await settle();
  assert.equal(successor.feeds[0].unsubscribed, 1);
});

test('a read from the retired socket cannot repaint after reconnect reconciles a newer snapshot', async () => {
  const current = live(); current.view.show(); await settle();
  const blocked = deferred(); let started = 0;
  current.hass.handlers[DOCUMENT + 'get'] = message => {
    const reply = current.read(message);
    return ++started === 1 ? blocked.promise.then(() => reply) : reply;
  };
  current.feeds[0].hint(); await settle(); assert.equal(started, 1);
  current.get('lovelace').entities = [entity('sensor.successor', { candidate: true })];
  current.get('lovelace').edit_revision++;
  current.reconnect(); await settle();
  assert.ok(mode(current.$, 'sensor.successor'));
  blocked.resolve(); await settle();
  assert.ok(mode(current.$, 'sensor.successor'));
  assert.equal(mode(current.$, 'sensor.future'), undefined, 'old snapshot cannot resurrect a detached row');
  assert.equal(calls(current, 'set_mode').length, 0);
});

test('mounted sidebar removes the live feed on administrator loss and ignores its old callback', async () => {
  const current = live();
  const { panel, $ } = await mountSidebar(current.hass, false, '/all/entities'); await settle();
  mounted.push(() => { panel.isConnected = false; panel.disconnectedCallback(); });
  assert.equal(current.feeds.length, 1);
  const feed = current.feeds[0];
  panel.hass = { ...current.hass, user: { id: 'u', is_admin: false } }; await settle();
  assert.equal(feed.unsubscribed, 1);
  assert.equal($('#all-entities').hidden, true);
  const before = current.hass.ws.length;
  feed.hint(); await settle();
  assert.equal(current.hass.ws.length, before);
});

for (const refusal of ['analysis_unavailable', 'subscription_unavailable', 'unauthorized']) {
  test(`${refusal} makes live unavailability explicit without an automatic subscription loop`, async () => {
    const current = live({}, { refusal }); current.view.show(); await settle();
    const status = current.$('#ef-live-status');
    assert.ok(status.textContent.length > 0);
    assert.match(status.textContent, /unavailable|stale|not live|not available/i);
    assert.notEqual(status.getAttribute('data-kind'), 'ok');
    for (let n = 0; n < 10; n++) { current.view.show(); await settle(); }
    assert.equal(current.feeds.length, 1, 'render/show does not become a retry loop');
    assert.equal(calls(current, 'set_mode').length, 0);
  });
}

test('an explicit Reload recovers a refused live feed with one new subscription and no edit', async () => {
  const current = live({}, { refusal: 'analysis_unavailable' }); current.view.show(); await settle();
  assert.equal(current.feeds.length, 1);
  current.refuse(undefined);
  click(current.$('#ef-reload')); await settle();
  assert.equal(current.feeds.length, 2);
  assert.ok(mode(current.$, 'sensor.future'));
  assert.doesNotMatch(current.$('#ef-live-status').textContent, /unavailable|stale|not live|not available/i);
  assert.equal(calls(current, 'set_mode').length, 0);
});
