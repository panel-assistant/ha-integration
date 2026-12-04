import test from 'node:test';
import assert from 'node:assert/strict';
import { markup, tick, mount as mountSidebar } from './fixtures/sidebar-harness.mjs';
import { DOCUMENT, EVIL, PROOF, fail, document, server, openSets } from './fixtures/entity-filter-document.mjs';
import { frontendMessages } from '../src/frontend-localization.mjs';

const ID = '1'.repeat(64), OTHER = '2'.repeat(64), STALE = '3'.repeat(64), ABSENT = '4'.repeat(64);
const TOKEN = 'e'.repeat(64);
const settle = async () => { for (let n = 0; n < 5; n++) await tick(); };
const click = element => { assert.ok(element, 'expected visible action'); element.fire('click', { button: 0, preventDefault() {} }); };
const descendants = element => [element, ...element.children.flatMap(descendants)];
// Fact lines hold each fact and its separator in their own spans; compare the text with spacing collapsed.
const plain = value => String(value ?? '').replace(/\s+/g, ' ').trim();
const text = element => plain(descendants(element).map(child => child.textContent).join(' '));
const row = ($, id = ID) => descendants($('#ef-findings')).find(element => element.getAttribute('data-finding') === id);
const set = ($, key = 'broad') => $('#ef-findings').children.find(element => element.getAttribute('data-finding-set') === key);
const dismiss = ($, key = 'broad') => { const parent = set($, key); return parent && descendants(parent).find(element => element.getAttribute('data-action') === 'dismiss_set'); };
const dismissedLine = ($, key = 'broad') => $('#ef-findings-dismissed').children.find(element => element.getAttribute('data-finding-set') === key);
const showAgain = ($, key = 'broad') => { const line = dismissedLine($, key); return line && descendants(line).find(element => element.getAttribute('data-action') === 'show_set'); };
const action = ($, name, id = ID) => { const parent = row($, id); return parent && descendants(parent).find(element => element.getAttribute('data-action') === name); };
const mode = ($, id) => descendants($('#ef-entities')).find(element => element.getAttribute('data-entity') === id);
const setMode = ($, id, value) => { const select = mode($, id); assert.ok(select); select.value = value; select.fire('change', { target: select }); };
const commands = (hass, name) => hass.ws.filter(message => message.type === DOCUMENT + name);
const deferred = () => { let resolve; const promise = new Promise(yes => { resolve = yes; }); return { promise, resolve }; };
const finding = (values = {}) => ({ id: ID, type: 'broad_selector', view: 'Kitchen', source: 'views[0].cards[2]', reason: EVIL,
  size: 501, limit: 250, present: true, acknowledged: false, accepted: false, acceptance_stale: false,
  acceptance_confirmation: TOKEN, ...values });
const mounted = [];
test.beforeEach(() => { window.confirm = () => true; });
test.afterEach(() => { for (const panel of mounted.splice(0)) { panel.isConnected = false; panel.disconnectedCallback(); } });

// This wire host supplies owner-projected finding pages and confirmed storage replies.
// Actual Core authorization, finding identity and persistence are qualified separately.
function host({ findings = [finding()], ...values } = {}) {
  const current = server({ documents: [document({ findings, ...values })] });
  const write = message => {
    assert.deepEqual(Object.keys(message).filter(key => !['type', 'dashboard', 'finding_id', 'action', 'incarnation', 'edit_revision', 'acceptance_confirmation'].includes(key)), []);
    const doc = current.get(message.dashboard); if (!doc) return fail('not_found');
    if (message.incarnation !== doc.incarnation) return fail('stale_incarnation');
    if (message.edit_revision !== doc.edit_revision) return fail('conflict');
    const item = doc.findings.find(value => value.id === message.finding_id); if (!item) return fail('finding_not_found');
    if (message.action === 'accept' && message.acceptance_confirmation !== item.acceptance_confirmation) return fail('acceptance_confirmation_required');
    if (message.action === 'acknowledge') item.acknowledged = true;
    else if (message.action === 'accept') { item.accepted = true; item.acceptance_stale = false; }
    else if (message.action === 'restore') {
      item.acknowledged = false; item.accepted = false; item.acceptance_stale = false;
      if (!item.present) doc.findings = doc.findings.filter(value => value !== item);
    } else return fail('invalid_edit');
    doc.edit_revision++;
    return { dashboard: doc.dashboard, incarnation: doc.incarnation, edit_revision: doc.edit_revision,
      revision: doc.revision, finding_id: item.id, action: message.action, changed: true, stored: true, serving: false };
  };
  // Dismiss and Show again acknowledge or clear every present finding of one set, as the owner does by (type, view).
  const kinds = { dashboard: kind => ['analysis_unavailable', 'result_limit'].includes(kind), broad: kind => kind.startsWith('broad_'), template: kind => kind.startsWith('template_'), area_rule: kind => kind === 'unbounded_selector' };
  const writeSet = message => {
    assert.deepEqual(Object.keys(message).filter(key => !['type', 'dashboard', 'finding_set', 'action', 'incarnation', 'edit_revision'].includes(key)), []);
    const doc = current.get(message.dashboard); if (!doc) return fail('not_found');
    if (message.incarnation !== doc.incarnation) return fail('stale_incarnation');
    if (message.edit_revision !== doc.edit_revision) return fail('conflict');
    const members = doc.findings.filter(item => kinds[message.finding_set]?.(item.type) && item.present);
    if (!members.length) return fail('finding_not_found');
    for (const item of members) item.acknowledged = message.action === 'dismiss_set';
    doc.edit_revision++;
    return { dashboard: doc.dashboard, incarnation: doc.incarnation, edit_revision: doc.edit_revision,
      revision: doc.revision, finding_set: message.finding_set, action: message.action, changed: true, stored: true, serving: false };
  };
  current.hass.handlers[DOCUMENT + 'set_finding'] = write;
  current.hass.handlers[DOCUMENT + 'set_finding_set'] = writeSet;
  return { ...current, writeFinding: write, writeSet };
}

async function mount(current, language = 'en', { open = true } = {}) {
  current.hass.language = language;
  const view = await mountSidebar(current.hass, false, '/all/entities'); mounted.push(view.panel); await settle();
  if (open) await openSets(view.$, settle);
  return { ...view, hint() {
    const feed = view.subs.find(subscription => subscription.message.type === DOCUMENT + 'subscribe');
    assert.ok(feed, 'the live document consumer is mounted'); feed.callback({ type: 'invalidate' });
  } };
}

test('Dismiss stores one set decision with the shared edit revision, and Show again brings the set back', async () => {
  const current = host(); const { $ } = await mount(current, 'en', { open: false });
  assert.equal(set($).open, false, 'a set starts closed');
  assert.equal(row($), undefined, 'a closed set reads no cards');
  click(dismiss($)); await settle();
  assert.deepEqual(commands(current.hass, 'set_finding_set'), [{ type: DOCUMENT + 'set_finding_set', dashboard: 'lovelace',
    finding_set: 'broad', action: 'dismiss_set', incarnation: 'incarnation-lovelace', edit_revision: 4 }]);
  assert.equal(set($), undefined);
  assert.match(text(dismissedLine($)), /Dismissed: Rules that match many entities \(1\)/);
  assert.equal($('#ef-status').getAttribute('data-kind'), 'ok');
  assert.match($('#ef-status').textContent, /stored|saved/i);
  assert.doesNotMatch($('#ef-status').textContent, /applied|serving/i);
  click(showAgain($)); await settle();
  assert.equal(commands(current.hass, 'set_finding_set')[1].action, 'show_set');
  assert.equal(commands(current.hass, 'set_finding_set')[1].edit_revision, 5);
  assert.ok(dismiss($));
  assert.equal(dismissedLine($), undefined);
});

test('Include all requires explicit size and source confirmation and sends the owner token without client membership', async () => {
  const current = host(); const { $ } = await mount(current);
  const prompts = [];
  window.confirm = message => { prompts.push(message); return false; };
  click(action($, 'accept')); await settle();
  assert.equal(commands(current.hass, 'set_finding').length, 0);
  assert.match(prompts[0], /501/);
  assert.ok(prompts[0].includes('views[0].cards[2]'));
  assert.match(prompts[0], /stor|sav/i);
  window.confirm = () => true;
  click(action($, 'accept')); await settle();
  assert.deepEqual(commands(current.hass, 'set_finding'), [{ type: DOCUMENT + 'set_finding', dashboard: 'lovelace',
    finding_id: ID, action: 'accept', incarnation: 'incarnation-lovelace', edit_revision: 4, acceptance_confirmation: TOKEN }]);
  assert.match(text(row($)), /included/i);
  assert.equal($('#ef-status').getAttribute('data-kind'), 'ok');
  click(action($, 'restore')); await settle();
  assert.equal(commands(current.hass, 'set_finding')[1].action, 'restore');
  assert.ok(action($, 'accept'));
});

test('sets list present findings once per card with plain place and reason; a retained Include all stays listed to undo', async () => {
  const current = host({ findings: [finding({ id: OTHER, type: 'template_error', reason: 'entity-list template could not render', source: 'dashboard.views[1].sections[0].cards[3].cards[0]' }),
    finding({ id: STALE, acknowledged: false, acceptance_stale: true, acceptance_confirmation: undefined }),
    finding({ id: ABSENT, present: false, acknowledged: true, acceptance_stale: true, acceptance_confirmation: undefined }),
    finding({ id: '5'.repeat(64), type: 'unbounded_selector', reason: 'area has no static id', source: 'dashboard.views[0].cards[1].all_series_config' }),
    finding({ id: '6'.repeat(64), type: 'unbounded_selector', reason: 'exclusion cannot be proven exact', source: 'dashboard.views[0].cards[1].filter.exclude[0]' }),
    finding({ id: '7'.repeat(64), type: 'runtime_coverage', reason: 'custom:mushroom-light-card' })] });
  const { $ } = await mount(current);
  assert.deepEqual($('#ef-findings').children.map(element => element.getAttribute('data-finding-set')), ['area_rule', 'broad', 'template']);
  assert.match($('#ef-findings-learned').textContent, /learned as the panel runs: 1\./);
  assert.equal($('#ef-findings-count').textContent, '3');
  assert.equal(descendants(set($, 'area_rule')).filter(element => element.getAttribute('data-finding')).length, 1, 'two rules on one card are one row');
  assert.match(text(set($, 'area_rule')), /View Kitchen · card 2 · Area chosen when the dashboard runs · Exclusion rule cannot be checked in advance/);
  assert.match(text(set($, 'template')), /View Kitchen · section 1 › card 4 › card 1 · Template could not be worked out/);
  assert.equal(action($, 'accept', OTHER), undefined, 'a token cannot turn unsupported findings into finite selectors');
  assert.ok(dismiss($, 'template'));
  assert.match(text(row($, STALE)), /changed/i);
  assert.equal(action($, 'accept', STALE), undefined);
  assert.ok(action($, 'restore', STALE));
  // Each rule an owner decides on is its own row, numbered on a shared card; an absent rule keeps its Undo.
  assert.match(text(row($, STALE)), /card 3 · rule 1/);
  assert.match(text(row($, ABSENT)), /card 3 · rule 2 · .*No longer on the dashboard/);
  assert.ok(action($, 'restore', ABSENT));
  click(action($, 'restore', ABSENT)); await settle();
  assert.deepEqual(commands(current.hass, 'set_finding').map(message => [message.finding_id, message.action]), [[ABSENT, 'restore']]);
  assert.equal(row($, ABSENT), undefined, 'an undone absent rule leaves the list');
  assert.match(text(row($, STALE)), /card 3 · /);
  assert.doesNotMatch(text(row($, STALE)), /rule 1/, 'a card with one rule left is not numbered');
});

test('a dashboard with only learned findings says nothing needs the owner; an unrestarted server says so', async () => {
  const learned = host({ findings: [finding({ type: 'runtime_coverage', reason: 'custom:button-card' })] });
  const { $ } = await mount(learned);
  assert.equal($('#ef-findings').children.length, 0);
  assert.equal($('#ef-no-findings').hidden, false);
  assert.equal($('#ef-no-findings').textContent, 'Nothing here needs you.');
  assert.equal($('#ef-findings-count').hidden, true);
  // Core refuses the set keys on a server not yet restarted; the page is read again without them.
  const old = host({ noSets: true }); const view = await mount(old);
  assert.equal(view.$('#ef-no-findings').textContent, 'Findings show after Home Assistant restarts.');
  assert.equal(view.$('#ef-findings-learned').hidden, true);
  assert.equal(view.$('#ef-entities').children.length, 3, 'the entities still load');
  assert.notEqual(view.$('#ef-status').getAttribute('data-kind'), 'error');
  const reads = commands(old.hass, 'get');
  assert.equal(reads[0].finding_sets, true);
  assert.ok(reads.slice(1).length > 0 && reads.slice(1).every(message => !('finding_sets' in message) && !('finding_cards' in message)));
  // Home Assistant restarts into this version: the reconnected tab asks for sets again and shows them.
  old.get('lovelace').noSets = false;
  old.hass.connection.listeners.get('ready')(); await settle();
  assert.equal(commands(old.hass, 'get').at(-1).finding_sets, true);
  assert.ok(view.$('#ef-findings').children.length > 0, 'findings return after the restart');
  assert.equal(view.$('#ef-no-findings').hidden, true);
});

test('dashboard problems are dismissed like any other set and name no view', async () => {
  const current = host({ findings: [finding({ type: 'analysis_unavailable', view: 'dashboard', source: 'dashboard', reason: 'external Streamline templates unavailable' })] });
  const { $ } = await mount(current);
  assert.match(text(set($, 'dashboard')), /Whole dashboard/);
  assert.doesNotMatch(text(set($, 'dashboard')), /View dashboard/, 'a whole-dashboard finding names no view');
  click(dismiss($, 'dashboard')); await settle();
  assert.equal(commands(current.hass, 'set_finding_set')[0].finding_set, 'dashboard');
  assert.equal(set($, 'dashboard'), undefined);
  assert.match(text(dismissedLine($, 'dashboard')), /Dismissed: Problems reading this dashboard \(1\)/);
});

test('malformed IDs, missing owner state, invalid tokens and unavailable analysis cannot expose Include all', async () => {
  const cases = [finding({ id: 'not-an-owner-id' }), finding({ acknowledged: undefined }),
    finding({ acceptance_confirmation: 'e'.repeat(63) }), finding({ size: null }), finding({ size: Infinity })];
  for (const item of cases) {
    const current = host({ findings: [item] }); const { $ } = await mount(current);
    assert.equal(action($, 'accept', item.id), undefined);
    if (item.id === 'not-an-owner-id' || item.acknowledged === undefined) {
      assert.equal(descendants(set($)).filter(element => element.tagName === 'button' && element.getAttribute('data-action') !== 'dismiss_set').length, 0);
    }
    assert.equal(commands(current.hass, 'set_finding').length, 0);
  }
  const unavailable = host({ analysis_available: false }); const { $ } = await mount(unavailable);
  assert.equal(action($, 'accept'), undefined);
  assert.ok(dismiss($), 'dismissing a set stays separate from including its matches');
});

test('detached finding buttons cannot reuse old source proof after a live snapshot replacement', async () => {
  const current = host(); const { $, hint } = await mount(current);
  const old = action($, 'accept'); assert.ok(old);
  current.get('lovelace').findings[0].acceptance_confirmation = PROOF;
  current.get('lovelace').edit_revision++;
  hint(); await settle();
  click(old); await settle();
  assert.equal(commands(current.hass, 'set_finding').length, 0);
  click(action($, 'accept')); await settle();
  assert.equal(commands(current.hass, 'set_finding')[0].acceptance_confirmation, PROOF);
  assert.equal(commands(current.hass, 'set_finding')[0].edit_revision, 5);
});

test('entity edits and finding decisions use the same authoritative edit counter', async () => {
  const current = host(); const { $ } = await mount(current);
  setMode($, 'sensor.future', 'pinned'); await settle();
  assert.equal(commands(current.hass, 'set_mode')[0].edit_revision, 4);
  click(dismiss($)); await settle();
  assert.equal(commands(current.hass, 'set_finding_set')[0].edit_revision, 5);
  setMode($, 'sensor.indoor', 'pinned'); await settle();
  assert.equal(commands(current.hass, 'set_mode')[1].edit_revision, 6);
});

test('an unresolved finding write serializes mode changes and live hints until confirmed readback', async () => {
  const current = host(); const { $, hint } = await mount(current);
  const blocked = deferred(); let finish;
  current.hass.handlers[DOCUMENT + 'set_finding_set'] = message => { finish = () => blocked.resolve(current.writeSet(message)); return blocked.promise; };
  const oldDismiss = dismiss($), oldAccept = action($, 'accept'), oldMode = mode($, 'sensor.future');
  const before = commands(current.hass, 'get').length;
  click(oldDismiss);
  click(oldAccept); oldMode.value = 'pinned'; oldMode.fire('change', { target: oldMode });
  for (let n = 0; n < 20; n++) hint();
  await settle();
  assert.equal(commands(current.hass, 'set_finding_set').length, 1);
  assert.equal(commands(current.hass, 'set_finding').length, 0);
  assert.equal(commands(current.hass, 'set_mode').length, 0);
  assert.equal(commands(current.hass, 'get').length, before);
  assert.notEqual($('#ef-status').getAttribute('data-kind'), 'ok');
  finish(); await settle();
  assert.ok(commands(current.hass, 'get').length > before);
  assert.ok(dismissedLine($));
  assert.equal(commands(current.hass, 'set_finding_set').length, 1);
  assert.equal($('#ef-status').getAttribute('data-kind'), 'ok');
});

test('a stored finding result is not shown as success before authoritative readback completes', async () => {
  const current = host(); const { $ } = await mount(current);
  const blocked = deferred(); let release;
  current.hass.handlers[DOCUMENT + 'get'] = message => { release = () => blocked.resolve(current.read(message)); return blocked.promise; };
  click(dismiss($)); await settle();
  assert.equal(commands(current.hass, 'set_finding_set').length, 1);
  assert.notEqual($('#ef-status').getAttribute('data-kind'), 'ok');
  release(); await settle();
  assert.equal($('#ef-status').getAttribute('data-kind'), 'ok');
  assert.ok(dismissedLine($));
});

for (const error of ['conflict', 'acceptance_confirmation_required']) {
  test(`${error} on a finding action holds for explicit Reload without retrying the decision`, async () => {
    const current = host(); const { $, hint } = await mount(current);
    const command = error === 'conflict' ? 'set_finding_set' : 'set_finding';
    if (error === 'conflict') current.get('lovelace').edit_revision++;
    else current.get('lovelace').findings[0].acceptance_confirmation = PROOF;
    click(error === 'conflict' ? dismiss($) : action($, 'accept')); await settle();
    assert.equal(commands(current.hass, command).length, 1);
    assert.equal($('#ef-status').getAttribute('data-kind'), 'error');
    assert.equal($('#ef-add').disabled, true);
    const before = commands(current.hass, 'get').length;
    hint(); await settle();
    assert.equal(commands(current.hass, 'get').length, before);
    click($('#ef-reload')); await settle();
    assert.equal(commands(current.hass, command).length, 1);
    assert.equal($('#ef-add').disabled, false);
  });
}

test('nonstored or mismatched finding replies cannot produce saved success or replay intent', async () => {
  for (const patch of [{ stored: false }, { serving: true }, { finding_set: 'template' }, { action: 'show_set' },
    { incarnation: 'replacement' }, { edit_revision: 3 }]) {
    const current = host(); const { $, hint } = await mount(current);
    current.hass.handlers[DOCUMENT + 'set_finding_set'] = message => ({ ...current.writeSet(message), ...patch });
    click(dismiss($)); await settle();
    assert.equal(commands(current.hass, 'set_finding_set').length, 1);
    assert.equal($('#ef-status').getAttribute('data-kind'), 'error');
    assert.equal($('#ef-add').disabled, true);
    hint(); await settle();
    assert.equal(commands(current.hass, 'set_finding_set').length, 1);
  }
  for (const patch of [{ finding_id: OTHER }, { action: 'restore' }]) {
    const current = host(); const { $ } = await mount(current);
    current.hass.handlers[DOCUMENT + 'set_finding'] = message => ({ ...current.writeFinding(message), ...patch });
    click(action($, 'accept')); await settle();
    assert.equal($('#ef-status').getAttribute('data-kind'), 'error');
  }
});

test('a pending finding reply cannot reopen a hidden view or replay the action on return', async () => {
  const current = host(); const { $, panel } = await mount(current);
  const blocked = deferred(); let finish;
  current.hass.handlers[DOCUMENT + 'set_finding_set'] = message => { finish = () => blocked.resolve(current.writeSet(message)); return blocked.promise; };
  click(dismiss($));
  panel.route = { path: '/all/settings' }; await settle();
  finish(); await settle();
  assert.equal($('#all-entities').hidden, true);
  panel.route = { path: '/all/entities' }; await settle();
  assert.equal(commands(current.hass, 'set_finding_set').length, 1);
  assert.ok(dismissedLine($), 'returning reads confirmed facts without resending the decision');
});

test('reconnect makes a late failed finding reply inert and a detached action cannot retry it', async () => {
  const current = host(); const { $, panel } = await mount(current);
  const blocked = deferred();
  current.hass.handlers[DOCUMENT + 'set_finding_set'] = () => blocked.promise;
  const old = dismiss($); click(old);
  current.hass.connection.listeners.get('ready')(); await settle();
  blocked.resolve({ stored: false }); await settle();
  assert.ok(dismiss($));
  assert.notEqual($('#ef-status').getAttribute('data-kind'), 'error');
  click(old); await settle();
  assert.equal(commands(current.hass, 'set_finding_set').length, 1);
  assert.equal(panel.route.path, '/all/entities');
});

test('a set remembers being opened across a re-render', async () => {
  const current = host(); const { $, hint } = await mount(current);
  set($).open = true; set($).fire('toggle');
  current.get('lovelace').findings[0].acceptance_confirmation = PROOF;
  hint(); await settle();
  assert.equal(set($).open, true);
});

test('finding content remains text while action labels use the configured catalogue', async () => {
  markup.length = 0;
  const current = host({ findings: [finding({ accepted: true }), finding({ id: OTHER, type: 'unbounded_selector', view: EVIL, reason: EVIL })] });
  const { $ } = await mount(current, 'pl');
  assert.ok(text(row($, OTHER)).includes(EVIL));
  assert.ok(!markup.some(html => html.includes(EVIL)), 'owner text never enters markup');
  const messages = frontendMessages('entityFilter', 'pl');
  const buttons = descendants($('#ef-findings')).filter(element => element.tagName === 'button');
  assert.equal(buttons.length, 3, 'an included selector offers Undo, and each set Dismiss');
  for (const button of buttons) {
    assert.ok(button.textContent.length > 0);
    assert.ok(Object.values(messages).includes(button.textContent), 'action label comes from the configured entity-filter catalogue');
    assert.doesNotMatch(button.textContent, /undefined/);
  }
});

test('a closed set reads no cards; an open set reads one page and every card stays reachable', async () => {
  const many = Array.from({ length: 60 }, (_, n) => finding({ id: n.toString(16).padStart(64, 'a'), source: `views[0].cards[${n}]` }));
  const current = host({ findings: many }); const { $ } = await mount(current, 'en', { open: false });
  const reads = () => commands(current.hass, 'get');
  assert.equal(reads().at(-1).finding_sets, true);
  assert.deepEqual(reads().at(-1).finding_cards, {}, 'no set is open, so no cards are asked for');
  assert.match(set($).children[0].textContent, /· 60$/);
  assert.equal($('#ef-findings-count').textContent, '60');
  await openSets($, settle);
  assert.deepEqual(reads().at(-1).finding_cards, { broad: 0 });
  const rows = () => descendants(set($)).filter(element => element.getAttribute('data-finding'));
  assert.equal(rows().length, 50);
  const pageButton = name => descendants(set($)).find(element => element.getAttribute('data-action') === name);
  assert.equal(pageButton('previous').disabled, true);
  click(pageButton('next')); await settle();
  assert.deepEqual(reads().at(-1).finding_cards, { broad: 50 });
  assert.equal(rows().length, 10);
  assert.equal(rows()[9].getAttribute('data-finding'), many[59].id);
  assert.match(text(set($)), /51.*60.*60/);
  click(pageButton('previous')); await settle();
  assert.deepEqual(reads().at(-1).finding_cards, { broad: 0 });
  set($).open = false; set($).fire('toggle'); await settle();
  assert.equal(rows().length, 50, 'closing keeps the shown page until the next read');
});

test('a set holding only Include all choices whose rules left offers Undo and no Dismiss', async () => {
  const current = host({ findings: [finding({ id: ABSENT, present: false, accepted: true, acceptance_confirmation: undefined })] });
  const { $ } = await mount(current);
  assert.match(text(row($, ABSENT)), /Included · No longer on the dashboard/);
  assert.ok(action($, 'restore', ABSENT));
  assert.equal(dismiss($), undefined, 'nothing present to dismiss');
  assert.equal(dismissedLine($), undefined);
});

test('an open set whose page empties shows its last page', async () => {
  const many = Array.from({ length: 60 }, (_, n) => finding({ id: n.toString(16).padStart(64, 'a'), source: `views[0].cards[${n}]` }));
  const current = host({ findings: many }); const view = await mount(current); const { $ } = view;
  descendants(set($)).find(element => element.getAttribute('data-action') === 'next').fire('click', {}); await settle();
  assert.deepEqual(commands(current.hass, 'get').at(-1).finding_cards, { broad: 50 });
  current.get('lovelace').findings = many.slice(0, 30); current.get('lovelace').edit_revision++;
  view.hint(); await settle();
  assert.deepEqual(commands(current.hass, 'get').at(-1).finding_cards, { broad: 0 });
  assert.equal(descendants(set($)).filter(element => element.getAttribute('data-finding')).length, 30);
});

test('a dismissed set keeps each Include all reachable, closed and reading no cards until opened', async () => {
  const current = host({ findings: [finding(), finding({ id: ABSENT, source: 'views[0].cards[5]', present: false, acceptance_stale: true, acceptance_confirmation: undefined })] });
  const { $ } = await mount(current);
  assert.deepEqual(commands(current.hass, 'get').at(-1).finding_cards, { broad: 0 });
  click(dismiss($)); await settle();
  assert.equal(set($), undefined);
  assert.deepEqual(commands(current.hass, 'get').at(-1).finding_cards, {}, 'the dismissed set was open and asks for nothing now');
  const line = dismissedLine($);
  assert.equal(line.tagName, 'details');
  assert.equal(line.open, false);
  assert.match(line.children[0].textContent, /Dismissed: Rules that match many entities \(2\)/);
  line.open = true; line.fire('toggle'); await settle();
  assert.deepEqual(commands(current.hass, 'get').at(-1).finding_cards, { broad: 0 });
  const decided = descendants(dismissedLine($)).filter(element => element.getAttribute('data-finding'));
  assert.deepEqual(decided.map(element => element.getAttribute('data-finding')), [ABSENT], 'only the rule holding a decision is listed');
  click(descendants(dismissedLine($)).find(element => element.getAttribute('data-action') === 'restore')); await settle();
  assert.deepEqual(commands(current.hass, 'set_finding').map(message => [message.finding_id, message.action]), [[ABSENT, 'restore']]);
  assert.equal(dismissedLine($).tagName, 'div', 'with nothing left to undo the set is one line again');
  click(showAgain($)); await settle();
  assert.ok(set($));
});

test('a mounted Findings view asks a replacement connection for sets again', async () => {
  const old = host({ noSets: true });
  const view = await mount(old, 'en', { open: false });
  assert.equal(view.$('#ef-no-findings').textContent, 'Findings show after Home Assistant restarts.');
  const replacement = host();
  view.panel.hass = replacement.hass; await settle();
  const reads = commands(replacement.hass, 'get');
  assert.ok(reads.length > 0 && reads.every(read => read.finding_sets === true));
  assert.ok(set(view.$), 'the set is back without a remount');
  assert.equal(view.$('#ef-no-findings').hidden, true);
});

test('a sidebar reattached after Home Assistant restarted while it was detached asks for sets again', async () => {
  const old = host({ noSets: true });
  const view = await mount(old, 'en', { open: false });
  assert.equal(view.$('#ef-no-findings').textContent, 'Findings show after Home Assistant restarts.');
  view.panel.isConnected = false; view.panel.disconnectedCallback();
  old.get('lovelace').noSets = false;
  const before = commands(old.hass, 'get').length;
  view.panel.isConnected = true; view.panel.connectedCallback(); await settle();
  assert.deepEqual(commands(old.hass, 'get').slice(before).map(read => read.finding_sets), [true]);
  assert.ok(set(view.$));
  assert.equal(view.$('#ef-no-findings').hidden, true);
});
