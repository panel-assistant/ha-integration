import test from 'node:test';
import assert from 'node:assert/strict';
import { markup, tick, fakeHass, mount as mountSidebar } from './fixtures/sidebar-harness.mjs';
import { DOCUMENT, EVIL, PROOF, fail, document, entity, server } from './fixtures/entity-filter-document.mjs';
import { frontendMessages } from '../src/frontend-localization.mjs';

const CURRENT = 'c'.repeat(32), TOKEN = 'd'.repeat(64), FINDING = 'f'.repeat(64);
const AT = '2026-11-12T12:00:00Z';
const intent = (values = {}) => ({ reason: 'panel_conflict', at: AT, snapshot: TOKEN, ...values });
const settle = async () => { for (let n = 0; n < 6; n++) await tick(); };
const deferred = () => { let resolve; const promise = new Promise(yes => { resolve = yes; }); return { promise, resolve }; };
const descendants = element => [element, ...element.children.flatMap(descendants)];
// Fact lines hold each fact and its separator in their own spans; compare the text with spacing collapsed.
const plain = value => String(value ?? '').replace(/\s+/g, ' ').trim();
const text = element => plain(descendants(element).map(child => child.textContent).join(' '));
const calls = (current, command) => current.hass.ws.filter(message => message.type === DOCUMENT + command);
const row = ($, id = 'sensor.future') => $('#ef-entities').children.find(child => child.getAttribute('data-entity-row') === id);
const mode = ($, id = 'sensor.future') => descendants($('#ef-entities')).find(child => child.getAttribute('data-entity') === id);
const activate = ($, id = 'sensor.future') => {
  const item = row($, id);
  return item && descendants(item).find(child => child.getAttribute('data-action') === 'activate-exclusion');
};
const click = element => { assert.ok(element, 'expected explicit inactive exclusion action'); element.fire('click', { button: 0, preventDefault() {} }); };
const choose = (element, value) => { assert.ok(element, 'expected entity mode selector'); element.value = value; element.fire('change', { target: element }); };
const usable = element => Boolean(element && !element.hidden && !element.disabled);
const mounted = [];
test.beforeEach(() => { window.confirm = () => true; });
test.afterEach(() => { for (const panel of mounted.splice(0)) { panel.isConnected = false; panel.disconnectedCallback(); } });

// Selected inactive API wire overlay. Historical records are fixture facts, not
// a public importer. Actual Store/source authorization is qualified separately.
function host({ entities, analysis_available = true, unavailable = null } = {}) {
  const current = server({ documents: [document({ incarnation: CURRENT, analysis_available, unavailable,
    entities: entities ?? [entity('light.kitchen', { static: true, exclusion_confirmation: PROOF }),
      entity('sensor.future', { candidate: true, inactive_exclusion: intent() })],
    findings: [{ id: FINDING, type: 'template_error', view: 'Kitchen', present: true, acknowledged: false,
      accepted: false, acceptance_stale: false, source: 'views[0]', reason: EVIL }],
  })] });
  const schema = (message, keys) => assert.deepEqual(Object.keys(message).filter(key => !keys.includes(key)), [], 'only selected activation API fields');
  const read = message => {
    const reply = current.read(message);
    reply.document.counts.inactive_exclusions = current.get(message.dashboard).entities.filter(item => item.inactive_exclusion).length;
    return reply;
  };
  const owner = message => {
    const doc = current.get(message.dashboard); if (!doc) return fail('not_found');
    if (message.incarnation !== doc.incarnation) return fail('stale_incarnation');
    if (message.edit_revision !== doc.edit_revision) return fail('conflict');
    return doc;
  };
  const ordinary = message => {
    const doc = owner(message), item = doc.entities.find(value => value.entity_id === message.entity_id);
    if (item?.inactive_exclusion && message.mode === 'excluded') return fail('inactive_confirmation_required');
    const held = item?.inactive_exclusion && structuredClone(item);
    const result = current.write(message);
    if (held && !doc.entities.some(value => value.entity_id === message.entity_id)) {
      doc.entities.push({ ...held, pinned: false, excluded: false, manual: null });
    }
    return result;
  };
  const activation = message => {
    schema(message, ['type', 'dashboard', 'entity_id', 'incarnation', 'edit_revision', 'inactive_snapshot', 'exclusion_confirmation']);
    const doc = owner(message), item = doc.entities.find(value => value.entity_id === message.entity_id);
    if (!item?.inactive_exclusion) return fail('inactive_exclusion_not_found');
    if (message.inactive_snapshot !== item.inactive_exclusion.snapshot) return fail('inactive_confirmation_required');
    if (!doc.analysis_available || doc.unavailable) return fail('analysis_unavailable');
    if (item.static && message.exclusion_confirmation !== item.exclusion_confirmation) return fail('exclusion_confirmation_required');
    const effective = item.static || item.candidate || item.pinned;
    delete item.inactive_exclusion; item.pinned = false; item.excluded = true;
    item.manual = { mode: 'excluded', actor: 'u', at: '2026-11-14T12:00:00Z' };
    doc.edit_revision++; if (effective) doc.revision++;
    return { dashboard: doc.dashboard, incarnation: doc.incarnation, entity_id: item.entity_id,
      mode: 'excluded', edit_revision: doc.edit_revision, revision: doc.revision, changed: true, stored: true, serving: false };
  };
  const finding = message => {
    const doc = owner(message), item = doc.findings.find(value => value.id === message.finding_id);
    if (!item) return fail('finding_not_found');
    item.acknowledged = true; doc.edit_revision++;
    return { dashboard: doc.dashboard, incarnation: doc.incarnation, finding_id: item.id, action: message.action,
      edit_revision: doc.edit_revision, revision: doc.revision, changed: true, stored: true, serving: false };
  };
  current.hass.handlers[DOCUMENT + 'get'] = read;
  current.hass.handlers[DOCUMENT + 'set_mode'] = ordinary;
  current.hass.handlers[DOCUMENT + 'activate_exclusion'] = activation;
  current.hass.handlers[DOCUMENT + 'set_finding'] = finding;
  current.hass.handlers[DOCUMENT + 'set_finding_set'] = message => {
    const doc = owner(message);
    for (const item of doc.findings) item.acknowledged = true;
    doc.edit_revision++;
    return { dashboard: doc.dashboard, incarnation: doc.incarnation, finding_set: message.finding_set, action: message.action,
      edit_revision: doc.edit_revision, revision: doc.revision, changed: true, stored: true, serving: false };
  };
  return { ...current, readCurrent: read, ordinary, activation };
}

async function mount(current, language = 'en') {
  current.hass.language = language;
  const view = await mountSidebar(current.hass, false, '/all/entities'); mounted.push(view.panel); await settle();
  return { ...view, hint() {
    const feed = current.hass.connection.subscriptions.find(sub => sub.message.type === DOCUMENT + 'subscribe');
    assert.ok(feed, 'mounted document invalidation feed'); feed.callback({ type: 'invalidate' });
  } };
}

// Frozen before the inactive-exclusion frontend implementation.
test('dormant historical rows show inactive reason and date as localized text without active subtraction', async () => {
  markup.length = 0;
  const current = host({ entities: [entity('sensor.future', { candidate: true, inactive_exclusion: intent() }),
    entity('switch.historical', { inactive_exclusion: intent({ reason: 'previously_served', snapshot: 'e'.repeat(64) }) }),
    entity('light.kitchen', { static: true, exclusion_confirmation: PROOF })] });
  current.hass.states['sensor.future'] = { attributes: { friendly_name: EVIL } };
  const { $ } = await mount(current);
  for (const id of ['sensor.future', 'switch.historical']) {
    assert.ok(usable(activate($, id)), 'historical presence is not required for explicit activation');
    assert.ok(text(row($, id)).includes(id));
    assert.ok(text(row($, id)).includes(new Date(AT).toLocaleString()));
    assert.match(text(row($, id)), /inactive/i);
    assert.equal(mode($, id).value, 'automatic');
  }
  assert.match(text(row($, 'sensor.future')), /conflict/i);
  assert.match(text(row($, 'switch.historical')), /previously.*serv/i);
  assert.match($('#ef-summary').textContent, /2.*inactive|inactive.*2/i);
  assert.ok(text(row($, 'sensor.future')).includes(EVIL));
  assert.ok(!markup.some(html => html.includes(EVIL)), 'entity text never enters markup');
  const translated = await mount(host(), 'pl');
  assert.ok(Object.values(frontendMessages('entityFilter', 'pl')).includes(activate(translated.$).textContent));
  assert.equal(activate($, 'light.kitchen'), undefined, 'missing optional metadata leaves an ordinary row');
  assert.ok(mode($, 'light.kitchen').children.some(option => option.value === 'excluded'));
  assert.equal(calls(current, 'activate_exclusion').length, 0);
});

test('Cancel sends zero activation writes and current static confirmation sends only exact owner proofs', async () => {
  const current = host({ entities: [entity('light.kitchen', { static: true, pinned: true,
    exclusion_confirmation: PROOF, inactive_exclusion: intent() })] });
  const { $ } = await mount(current), prompts = [];
  window.confirm = message => { prompts.push(message); return false; };
  click(activate($, 'light.kitchen')); await settle();
  assert.equal(calls(current, 'activate_exclusion').length, 0);
  assert.ok(prompts[0].includes('lovelace') && prompts[0].includes('light.kitchen'));
  assert.ok(prompts[0].includes(new Date(AT).toLocaleString()));
  assert.match(prompts[0], /conflict/i); assert.match(prompts[0], /configur|direct|static/i);
  assert.match(prompts[0], /pin/i);
  window.confirm = () => true;
  click(activate($, 'light.kitchen')); await settle();
  assert.deepEqual(calls(current, 'activate_exclusion'), [{ type: DOCUMENT + 'activate_exclusion', dashboard: 'lovelace',
    entity_id: 'light.kitchen', incarnation: CURRENT, edit_revision: 4, inactive_snapshot: TOKEN, exclusion_confirmation: PROOF }]);
  assert.equal(mode($, 'light.kitchen').value, 'excluded');
  assert.equal(activate($, 'light.kitchen'), undefined);
  assert.equal($('#ef-status').getAttribute('data-kind'), 'ok');
  assert.doesNotMatch($('#ef-status').textContent, /applied|serving/i);
});

test('imported exclusions show review reason and retain intent until explicit confirmed activation', async () => {
  const imported = intent({ reason: 'unverified_import' });
  const current = host({ entities: [entity('light.kitchen', { static: true, pinned: true,
    exclusion_confirmation: PROOF, inactive_exclusion: imported }),
    entity('sensor.future', { candidate: true, inactive_exclusion: intent({ reason: 'invented' }) })] });
  const unknown = structuredClone(current.get('lovelace').entities[1]);
  const { $ } = await mount(current);
  assert.ok(text(row($, 'light.kitchen')).includes('Imported exclusion needs review'));
  assert.ok(text(row($, 'light.kitchen')).includes(new Date(AT).toLocaleString()));
  assert.ok(usable(activate($, 'light.kitchen')));
  assert.equal(usable(activate($)), false, 'unknown reasons remain unavailable');
  assert.deepEqual(mode($, 'light.kitchen').children.map(option => option.value), ['automatic', 'pinned']);
  assert.equal(calls(current, 'activate_exclusion').length, 0, 'reading imported intent never activates it');
  const prompts = [];
  window.confirm = message => { prompts.push(message); return false; };
  click(activate($, 'light.kitchen')); await settle();
  assert.equal(calls(current, 'activate_exclusion').length, 0);
  assert.ok(prompts[0].includes('Imported exclusion needs review'));
  assert.ok(prompts[0].includes('light.kitchen') && prompts[0].includes('lovelace'));
  assert.ok(prompts[0].includes(new Date(AT).toLocaleString()));
  assert.match(prompts[0], /configur|direct|static/i); assert.match(prompts[0], /pin/i);
  choose(mode($, 'light.kitchen'), 'automatic'); await settle();
  choose(mode($, 'light.kitchen'), 'pinned'); await settle();
  assert.deepEqual(current.get('lovelace').entities[0].inactive_exclusion, imported);
  assert.equal(current.get('lovelace').entities[0].excluded, false);
  assert.equal(calls(current, 'activate_exclusion').length, 0);
  window.confirm = () => true;
  click(activate($, 'light.kitchen')); await settle();
  assert.deepEqual(calls(current, 'activate_exclusion'), [{ type: DOCUMENT + 'activate_exclusion', dashboard: 'lovelace',
    entity_id: 'light.kitchen', incarnation: CURRENT, edit_revision: 6, inactive_snapshot: TOKEN, exclusion_confirmation: PROOF }]);
  assert.equal(mode($, 'light.kitchen').value, 'excluded');
  assert.equal(activate($, 'light.kitchen'), undefined);
  assert.equal($('#ef-status').getAttribute('data-kind'), 'ok');
  assert.deepEqual(current.get('lovelace').entities[1], unknown, 'unrelated unknown intent is conserved');
});

test('malformed inactive authority and missing current static proof cannot authorize activation', async () => {
  for (const values of [{ inactive_exclusion: intent({ snapshot: 'bad' }) },
    { inactive_exclusion: intent({ reason: 'invented' }) }, { inactive_exclusion: intent({ at: 'not-a-date' }) },
    { static: true, inactive_exclusion: intent() }]) {
    const current = host({ entities: [entity('sensor.future', values)] }); const { $ } = await mount(current);
    const button = activate($); assert.equal(usable(button), false);
    if (button) click(button); await settle();
    assert.equal(calls(current, 'activate_exclusion').length, 0);
  }
});

test('Automatic and Pinned retain dormant intent across their authoritative readbacks', async () => {
  const current = host(); const { $ } = await mount(current);
  choose(mode($), 'pinned'); await settle();
  assert.equal(mode($).value, 'pinned'); assert.ok(usable(activate($)));
  assert.deepEqual(current.get('lovelace').entities.find(item => item.entity_id === 'sensor.future').inactive_exclusion, intent());
  choose(mode($), 'automatic'); await settle();
  assert.equal(mode($).value, 'automatic'); assert.ok(usable(activate($)));
  assert.deepEqual(current.get('lovelace').entities.find(item => item.entity_id === 'sensor.future').inactive_exclusion, intent());
  assert.deepEqual(calls(current, 'set_mode').map(message => message.mode), ['pinned', 'automatic']);
  assert.equal(calls(current, 'activate_exclusion').length, 0);
});

test('inactive mode choices omit Excluded and a forged ordinary change cannot consume dormant intent', async () => {
  const current = host(); const { $ } = await mount(current);
  assert.deepEqual(mode($).children.map(option => option.value), ['automatic', 'pinned']);
  choose(mode($), 'excluded'); await settle();
  assert.equal(calls(current, 'activate_exclusion').length, 0);
  assert.equal(calls(current, 'set_mode').length, 0, 'ordinary Excluded is not an alternate activation control');
  assert.ok(usable(activate($))); assert.equal(mode($).value, 'automatic');
});

test('activation shares the latest manual and finding counter and advances subsequent manual custody', async () => {
  const current = host(); const { $ } = await mount(current);
  choose(mode($), 'pinned'); await settle();
  const dismiss = descendants($('#ef-findings')).find(item => item.getAttribute('data-action') === 'dismiss_set');
  click(dismiss); await settle();
  click(activate($)); await settle();
  assert.equal(calls(current, 'set_mode')[0].edit_revision, 4);
  assert.equal(calls(current, 'set_finding_set')[0].edit_revision, 5);
  assert.equal(calls(current, 'activate_exclusion')[0].edit_revision, 6);
  choose(mode($), 'automatic'); await settle();
  assert.equal(calls(current, 'set_mode')[1].edit_revision, 7);
});

test('pending activation serializes edits and hints and waits for authoritative readback before success', async () => {
  const current = host(); const view = await mount(current), { $ } = view;
  const blocked = deferred(), readback = deferred(); let finish, release;
  current.hass.handlers[DOCUMENT + 'activate_exclusion'] = message => { finish = () => blocked.resolve(current.activation(message)); return blocked.promise; };
  const oldButton = activate($), oldMode = mode($), before = calls(current, 'get').length;
  click(oldButton); click(oldButton); choose(oldMode, 'pinned');
  for (let n = 0; n < 20; n++) view.hint(); await settle();
  assert.equal(calls(current, 'activate_exclusion').length, 1); assert.equal(calls(current, 'set_mode').length, 0);
  assert.equal(calls(current, 'get').length, before);
  current.hass.handlers[DOCUMENT + 'get'] = message => { release = () => readback.resolve(current.readCurrent(message)); return readback.promise; };
  finish(); await settle();
  assert.notEqual($('#ef-status').getAttribute('data-kind'), 'ok');
  assert.equal(calls(current, 'get').length, before + 1);
  current.hass.handlers[DOCUMENT + 'get'] = current.readCurrent;
  release(); await settle();
  assert.equal($('#ef-status').getAttribute('data-kind'), 'ok'); assert.equal(mode($).value, 'excluded');
  assert.equal(calls(current, 'activate_exclusion').length, 1);
  assert.equal(calls(current, 'get').length, before + 2, 'pending hints coalesce after authoritative write readback');
});

test('unconfirmed or mismatched activation replies and stale readback cannot publish saved success', async () => {
  for (const patch of [{ stored: false }, { serving: true }, { entity_id: 'sensor.other' }, { mode: 'pinned' },
    { incarnation: 'e'.repeat(32) }, { edit_revision: 4 }, { revision: 16 }]) {
    const current = host(); const view = await mount(current), { $ } = view;
    current.hass.handlers[DOCUMENT + 'activate_exclusion'] = message => ({ ...current.activation(message), ...patch });
    click(activate($)); await settle();
    assert.equal($('#ef-status').getAttribute('data-kind'), 'error'); assert.equal($('#ef-add').disabled, true);
    view.hint(); await settle(); assert.equal(calls(current, 'activate_exclusion').length, 1);
  }
  const target = reply => reply.entities.items.find(item => item.entity_id === 'sensor.future');
  const readbacks = [
    ['older counter', reply => { reply.document.edit_revision = 4; }],
    ['unconsumed inactive intent', reply => { Object.assign(target(reply), { excluded: false, pinned: true, inactive_exclusion: intent() }); }],
    ['pin remains', reply => { target(reply).pinned = true; }],
    ['active exclusion absent', reply => { target(reply).excluded = false; }],
    ['inactive intent remains', reply => { target(reply).inactive_exclusion = intent(); }],
    ['a later counter cannot attest this activation', reply => { reply.document.edit_revision++; }],
    ['target missing from readback', reply => {
      reply.entities.items = reply.entities.items.filter(item => item.entity_id !== 'sensor.future'); reply.entities.total--;
    }],
  ];
  for (const [context, patch] of readbacks) {
    const current = host(); const view = await mount(current), { $ } = view;
    current.hass.handlers[DOCUMENT + 'get'] = message => { const reply = current.readCurrent(message); patch(reply); return reply; };
    click(activate($)); await settle();
    assert.equal($('#ef-status').getAttribute('data-kind'), 'error', context);
    assert.equal($('#ef-add').disabled, true, context);
    const reads = calls(current, 'get').length; view.hint(); await settle();
    assert.equal(calls(current, 'get').length, reads, 'a rejected readback holds until explicit Reload');
    assert.equal(calls(current, 'activate_exclusion').length, 1);
    current.hass.handlers[DOCUMENT + 'get'] = current.readCurrent;
    click($('#ef-reload')); await settle();
    assert.equal(mode($).value, 'excluded'); assert.equal($('#ef-add').disabled, false);
    assert.equal(calls(current, 'activate_exclusion').length, 1, 'Reload reads facts without replaying activation');
  }
});

test('stale intent source or counter refusals hold for explicit Reload without replay', async () => {
  for (const code of ['conflict', 'stale_incarnation', 'inactive_confirmation_required', 'inactive_exclusion_not_found',
    'exclusion_confirmation_required', 'analysis_unavailable', 'storage_error']) {
    const current = host(); const view = await mount(current), { $ } = view;
    current.hass.handlers[DOCUMENT + 'activate_exclusion'] = () => fail(code);
    click(activate($)); await settle();
    assert.equal(calls(current, 'activate_exclusion').length, 1, code);
    assert.equal($('#ef-status').getAttribute('data-kind'), 'error'); assert.equal($('#ef-add').disabled, true);
    const reads = calls(current, 'get').length; view.hint(); await settle();
    assert.equal(calls(current, 'get').length, reads, 'a hint cannot clear the refusal hold');
    click($('#ef-reload')); await settle();
    assert.ok(usable(activate($))); assert.equal(calls(current, 'activate_exclusion').length, 1);
  }
});

test('a search-detached activation row cannot reuse its still-current inactive proof', async () => {
  const current = host(); const { $ } = await mount(current);
  const oldButton = activate($); assert.ok(oldButton);
  $('#ef-search').value = 'light.kitchen'; $('#ef-search').fire('input', { target: $('#ef-search') });
  assert.equal(activate($), undefined);
  click(oldButton); await settle(); assert.equal(calls(current, 'activate_exclusion').length, 0);
  $('#ef-search').value = ''; $('#ef-search').fire('input', { target: $('#ef-search') });
  click(activate($)); await settle(); assert.equal(calls(current, 'activate_exclusion').length, 1);
});

test('hide reconnect admin loss and disconnection retire retained activation callbacks without replay', async () => {
  for (const transition of ['hide', 'admin', 'disconnect', 'connection']) {
    const current = host(); const { $, panel } = await mount(current);
    const oldButton = activate($); assert.ok(oldButton);
    if (transition === 'hide') panel.route = { path: '/all/settings' };
    else if (transition === 'admin') panel.hass = { ...current.hass, user: { id: 'u', is_admin: false } };
    else if (transition === 'connection') current.hass.connection = fakeHass().connection;
    else { panel.isConnected = false; panel.disconnectedCallback(); }
    click(oldButton); await settle(); assert.equal(calls(current, 'activate_exclusion').length, 0, transition);
  }
  for (const transition of ['hide', 'reconnect', 'admin', 'disconnect']) {
    const current = host(); const { $, panel } = await mount(current);
    const oldButton = activate($), blocked = deferred(); assert.ok(oldButton);
    current.hass.handlers[DOCUMENT + 'activate_exclusion'] = () => blocked.promise;
    click(oldButton);
    if (transition === 'hide') panel.route = { path: '/all/settings' };
    else if (transition === 'reconnect') current.hass.connection.listeners.get('ready')();
    else if (transition === 'admin') panel.hass = { ...current.hass, user: { id: 'u', is_admin: false } };
    else { panel.isConnected = false; panel.disconnectedCallback(); }
    await settle(); click(oldButton); blocked.resolve({ stored: false }); await settle();
    assert.equal(calls(current, 'activate_exclusion').length, 1);
    if (transition === 'hide') { panel.route = { path: '/all/entities' }; await settle(); }
    if (transition === 'hide' || transition === 'reconnect') {
      assert.notEqual($('#ef-status').getAttribute('data-kind'), 'error', 'retired response cannot repaint the current session');
      assert.ok(usable(activate($)));
      assert.equal(calls(current, 'activate_exclusion').length, 1);
    }
  }
});
