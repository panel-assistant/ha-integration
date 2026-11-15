import test from 'node:test';
import assert from 'node:assert/strict';
import { markup, tick, mount as mountSidebar } from './fixtures/sidebar-harness.mjs';
import { DOCUMENT, EVIL, PROOF, fail, document, server } from './fixtures/entity-filter-document.mjs';
import { frontendMessages } from '../src/frontend-localization.mjs';

const ID = '1'.repeat(64), OTHER = '2'.repeat(64), STALE = '3'.repeat(64), ABSENT = '4'.repeat(64);
const TOKEN = 'e'.repeat(64);
const settle = async () => { for (let n = 0; n < 5; n++) await tick(); };
const click = element => { assert.ok(element, 'expected visible action'); element.fire('click', { button: 0, preventDefault() {} }); };
const descendants = element => [element, ...element.children.flatMap(descendants)];
// Fact lines keep each fact whole with no-break spaces and word joiners; compare their plain text.
const plain = value => String(value ?? '').replaceAll('\u00a0', ' ').replaceAll('\u2060', '');
const text = element => descendants(element).map(child => plain(child.textContent)).join(' ');
const row = ($, id = ID) => $('#ef-findings').children.find(element => element.getAttribute('data-finding') === id);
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
  current.hass.handlers[DOCUMENT + 'set_finding'] = write;
  return { ...current, writeFinding: write };
}

async function mount(current, language = 'en') {
  current.hass.language = language;
  const view = await mountSidebar(current.hass, false, '/all/entities'); mounted.push(view.panel); await settle();
  return { ...view, hint() {
    const feed = view.subs.find(subscription => subscription.message.type === DOCUMENT + 'subscribe');
    assert.ok(feed, 'the live document consumer is mounted'); feed.callback({ type: 'invalidate' });
  } };
}

test('Acknowledge stores only the current owner ID and shared edit revision, then Restore removes the decision', async () => {
  const current = host(); const { $ } = await mount(current);
  click(action($, 'acknowledge')); await settle();
  assert.deepEqual(commands(current.hass, 'set_finding'), [{ type: DOCUMENT + 'set_finding', dashboard: 'lovelace',
    finding_id: ID, action: 'acknowledge', incarnation: 'incarnation-lovelace', edit_revision: 4 }]);
  assert.match(text(row($)), /acknowledged/i);
  assert.doesNotMatch(text(row($)), /accepted/i, 'acknowledging a diagnostic does not accept its matches');
  assert.equal($('#ef-status').getAttribute('data-kind'), 'ok');
  assert.match($('#ef-status').textContent, /stored|saved/i);
  assert.doesNotMatch($('#ef-status').textContent, /applied|serving/i);
  click(action($, 'restore')); await settle();
  assert.equal(commands(current.hass, 'set_finding')[1].action, 'restore');
  assert.equal(commands(current.hass, 'set_finding')[1].edit_revision, 5);
  assert.ok(action($, 'acknowledge'));
});

test('Accept requires explicit size and source confirmation and sends the owner token without client membership', async () => {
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
  assert.match(text(row($)), /accepted/i);
  assert.equal($('#ef-status').getAttribute('data-kind'), 'ok');
  click(action($, 'restore')); await settle();
  assert.equal(commands(current.hass, 'set_finding')[1].action, 'restore');
  assert.ok(action($, 'accept'));
});

test('unsupported, stale and retained absent findings expose their state and only eligible owner actions', async () => {
  const current = host({ findings: [finding({ id: OTHER, type: 'template_error' }),
    finding({ id: STALE, acknowledged: true, acceptance_stale: true, acceptance_confirmation: undefined }),
    finding({ id: ABSENT, present: false, acknowledged: true, acceptance_stale: true, acceptance_confirmation: undefined })] });
  const { $ } = await mount(current);
  assert.equal(action($, 'accept', OTHER), undefined, 'a token cannot turn unsupported findings into finite selectors');
  assert.ok(action($, 'acknowledge', OTHER));
  assert.match(text(row($, STALE)), /stale|source.*changed|changed.*source/i);
  assert.equal(action($, 'accept', STALE), undefined);
  assert.ok(action($, 'restore', STALE));
  assert.match(text(row($, ABSENT)), /absent|no longer|not present/i);
  assert.equal(action($, 'accept', ABSENT), undefined);
  click(action($, 'restore', ABSENT)); await settle();
  assert.equal(commands(current.hass, 'set_finding')[0].finding_id, ABSENT);
  assert.equal(row($, ABSENT), undefined, 'restoring an absent retained decision follows authoritative readback');
});

test('malformed IDs, missing owner state, invalid tokens and unavailable analysis cannot expose Accept', async () => {
  const cases = [finding({ id: 'not-an-owner-id' }), finding({ acknowledged: undefined }),
    finding({ acceptance_confirmation: 'e'.repeat(63) }), finding({ size: null }), finding({ size: Infinity })];
  for (const item of cases) {
    const current = host({ findings: [item] }); const { $ } = await mount(current);
    assert.equal(action($, 'accept', item.id), undefined);
    if (item.id === 'not-an-owner-id' || item.acknowledged === undefined) {
      assert.equal(descendants($('#ef-findings')).filter(element => element.tagName === 'button').length, 0);
    }
    assert.equal(commands(current.hass, 'set_finding').length, 0);
  }
  const unavailable = host({ analysis_available: false }); const { $ } = await mount(unavailable);
  assert.equal(action($, 'accept'), undefined);
  assert.ok(action($, 'acknowledge'), 'diagnostic acknowledgement remains separate from accepting matches');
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
  click(action($, 'acknowledge')); await settle();
  assert.equal(commands(current.hass, 'set_finding')[0].edit_revision, 5);
  setMode($, 'sensor.indoor', 'pinned'); await settle();
  assert.equal(commands(current.hass, 'set_mode')[1].edit_revision, 6);
});

test('an unresolved finding write serializes mode changes and live hints until confirmed readback', async () => {
  const current = host(); const { $, hint } = await mount(current);
  const blocked = deferred(); let finish;
  current.hass.handlers[DOCUMENT + 'set_finding'] = message => { finish = () => blocked.resolve(current.writeFinding(message)); return blocked.promise; };
  const oldAck = action($, 'acknowledge'), oldAccept = action($, 'accept'), oldMode = mode($, 'sensor.future');
  const before = commands(current.hass, 'get').length;
  click(oldAck);
  click(oldAccept); oldMode.value = 'pinned'; oldMode.fire('change', { target: oldMode });
  for (let n = 0; n < 20; n++) hint();
  await settle();
  assert.equal(commands(current.hass, 'set_finding').length, 1);
  assert.equal(commands(current.hass, 'set_mode').length, 0);
  assert.equal(commands(current.hass, 'get').length, before);
  assert.notEqual($('#ef-status').getAttribute('data-kind'), 'ok');
  finish(); await settle();
  assert.ok(commands(current.hass, 'get').length > before);
  assert.match(text(row($)), /acknowledged/i);
  assert.equal(commands(current.hass, 'set_finding').length, 1);
  assert.equal($('#ef-status').getAttribute('data-kind'), 'ok');
});

test('a stored finding result is not shown as success before authoritative readback completes', async () => {
  const current = host(); const { $ } = await mount(current);
  const blocked = deferred(); let release;
  current.hass.handlers[DOCUMENT + 'get'] = message => { release = () => blocked.resolve(current.read(message)); return blocked.promise; };
  click(action($, 'acknowledge')); await settle();
  assert.equal(commands(current.hass, 'set_finding').length, 1);
  assert.notEqual($('#ef-status').getAttribute('data-kind'), 'ok');
  release(); await settle();
  assert.equal($('#ef-status').getAttribute('data-kind'), 'ok');
  assert.match(text(row($)), /acknowledged/i);
});

for (const error of ['conflict', 'acceptance_confirmation_required']) {
  test(`${error} on a finding action holds for explicit Reload without retrying the decision`, async () => {
    const current = host(); const { $, hint } = await mount(current);
    if (error === 'conflict') current.get('lovelace').edit_revision++;
    else current.get('lovelace').findings[0].acceptance_confirmation = PROOF;
    click(action($, error === 'conflict' ? 'acknowledge' : 'accept')); await settle();
    assert.equal(commands(current.hass, 'set_finding').length, 1);
    assert.equal($('#ef-status').getAttribute('data-kind'), 'error');
    assert.equal($('#ef-add').disabled, true);
    const before = commands(current.hass, 'get').length;
    hint(); await settle();
    assert.equal(commands(current.hass, 'get').length, before);
    click($('#ef-reload')); await settle();
    assert.equal(commands(current.hass, 'set_finding').length, 1);
    assert.equal($('#ef-add').disabled, false);
  });
}

test('nonstored or mismatched finding replies cannot produce saved success or replay intent', async () => {
  for (const patch of [{ stored: false }, { serving: true }, { finding_id: OTHER }, { action: 'restore' },
    { incarnation: 'replacement' }, { edit_revision: 3 }]) {
    const current = host(); const { $, hint } = await mount(current);
    current.hass.handlers[DOCUMENT + 'set_finding'] = message => ({ ...current.writeFinding(message), ...patch });
    click(action($, 'acknowledge')); await settle();
    assert.equal(commands(current.hass, 'set_finding').length, 1);
    assert.equal($('#ef-status').getAttribute('data-kind'), 'error');
    assert.equal($('#ef-add').disabled, true);
    hint(); await settle();
    assert.equal(commands(current.hass, 'set_finding').length, 1);
  }
});

test('a pending finding reply cannot reopen a hidden view or replay the action on return', async () => {
  const current = host(); const { $, panel } = await mount(current);
  const blocked = deferred(); let finish;
  current.hass.handlers[DOCUMENT + 'set_finding'] = message => { finish = () => blocked.resolve(current.writeFinding(message)); return blocked.promise; };
  click(action($, 'acknowledge'));
  panel.route = { path: '/all/settings' }; await settle();
  finish(); await settle();
  assert.equal($('#all-entities').hidden, true);
  panel.route = { path: '/all/entities' }; await settle();
  assert.equal(commands(current.hass, 'set_finding').length, 1);
  assert.match(text(row($)), /acknowledged/i, 'returning reads confirmed facts without resending the decision');
});

test('reconnect makes a late failed finding reply inert and a detached action cannot retry it', async () => {
  const current = host(); const { $, panel } = await mount(current);
  const blocked = deferred();
  current.hass.handlers[DOCUMENT + 'set_finding'] = () => blocked.promise;
  const old = action($, 'acknowledge'); click(old);
  current.hass.connection.listeners.get('ready')(); await settle();
  blocked.resolve({ stored: false }); await settle();
  assert.ok(action($, 'acknowledge'));
  assert.notEqual($('#ef-status').getAttribute('data-kind'), 'error');
  click(old); await settle();
  assert.equal(commands(current.hass, 'set_finding').length, 1);
  assert.equal(panel.route.path, '/all/entities');
});

test('finding content remains text while action labels use the configured catalogue', async () => {
  markup.length = 0;
  const current = host({ findings: [finding({ acknowledged: true, acknowledgement: { actor: EVIL, at: '2026-11-14T10:00:00Z' } })] });
  const { $ } = await mount(current, 'pl');
  assert.ok(text(row($)).includes(EVIL));
  assert.ok(!markup.some(html => html.includes(EVIL)), 'owner text never enters markup');
  const messages = frontendMessages('entityFilter', 'pl');
  const buttons = descendants(row($)).filter(element => element.tagName === 'button');
  assert.equal(buttons.length, 2, 'an acknowledged eligible selector offers Accept and Restore');
  for (const button of buttons) {
    assert.ok(button.textContent.length > 0);
    assert.ok(Object.values(messages).includes(button.textContent), 'action label comes from the configured entity-filter catalogue');
    assert.doesNotMatch(button.textContent, /undefined/);
  }
});
