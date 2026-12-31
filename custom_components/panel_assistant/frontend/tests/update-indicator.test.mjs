import test from 'node:test';
import assert from 'node:assert/strict';
import { markup, fakeHass, mount, tick, pushed, SIDEBAR_MESSAGES } from './fixtures/sidebar-harness.mjs';
import { ENGLISH_MESSAGES } from '../src/frontend-localization.mjs';
import { parsePending, storeEntity, storeUpdate, notesExcerpt } from '../src/update-indicator.mjs';

// The sidebar as Home Assistant mounts it: its panel config names the version running.
async function open(hass, running = '1.0.4') {
  const mounted = await mount(hass);
  mounted.panel.panel = { config: { version: running, build: 2600 } };
  return mounted;
}

const MESSAGES = ENGLISH_MESSAGES.updateIndicator;
const PENDING = { loaded_version: '1.1.0', loaded_build: 2600, installed_version: '1.1.0', installed_build: 2650 };
const MARKETPLACE_PICTURE = '/api/brands/integration/panel_assistant/icon.png';
const HACS_PICTURE = 'https://brands.home-assistant.io/_/panel_assistant/icon.png';
const STORE_ID = 'update.panel_assistant_update';

function storeState(state = 'on', attributes = {}) {
  return {
    state,
    attributes: { entity_picture: MARKETPLACE_PICTURE, installed_version: '1.0.4', latest_version: '1.1.0',
      release_url: 'https://github.com/panel-assistant/ha-integration/releases/tag/1.1.0', in_progress: false, ...attributes },
  };
}

// Home Assistant with the store's update entity for Panel Assistant beside another integration's.
function withStore(hass, state = storeState()) {
  hass.entities = { [STORE_ID]: { entity_id: STORE_ID, platform: 'marketplace' }, 'update.other_update': { entity_id: 'update.other_update', platform: 'marketplace' } };
  hass.states = { [STORE_ID]: state, 'update.other_update': storeState('on', { entity_picture: '/api/brands/integration/other/icon.png', latest_version: '9.9.9' }) };
  hass.services = [];
  hass.callService = async (domain, service) => { hass.services.push([domain, service]); };
  return hass;
}

// What Home Assistant does on any state change: hands the sidebar a new hass object.
function changed(panel, hass, states) {
  const next = Object.assign(Object.create(Object.getPrototypeOf(hass)), hass, { states: { ...hass.states, ...states } });
  panel.hass = next;
  return next;
}

const integrationStatus = async (hass, event) => {
  hass.lists.filter(sub => !sub.unsubscribed).at(-1).callback({ kind: 'integration', ...event });
  await tick();
};
const pending = (hass, value = PENDING) => integrationStatus(hass, { pending: value });
const visible = $ => !$('#update').hidden;

test('a pushed waiting build parses strictly; anything malformed reads as none', () => {
  assert.deepEqual(parsePending(PENDING), { loadedVersion: '1.1.0', loadedBuild: 2600, installedVersion: '1.1.0', installedBuild: 2650 });
  for (const bad of [null, 'x', {}, { ...PENDING, installed_build: -1 }, { ...PENDING, loaded_version: '<b>' }, { ...PENDING, installed_build: '2650' }]) {
    assert.equal(parsePending(bad), null, JSON.stringify(bad));
  }
});

test('only the store entity picturing Panel Assistant is ours, from Marketplace or HACS', () => {
  for (const [platform, picture] of [['marketplace', MARKETPLACE_PICTURE], ['hacs', HACS_PICTURE]]) {
    const hass = { entities: { 'update.x': { platform } }, states: { 'update.x': storeState('on', { entity_picture: picture }) } };
    assert.equal(storeEntity(hass), 'update.x', platform);
  }
  const queried = { entities: { 'update.x': { platform: 'marketplace' } }, states: { 'update.x': storeState('on', { entity_picture: `${MARKETPLACE_PICTURE}?placeholder=no` }) } };
  assert.equal(storeEntity(queried), 'update.x', 'Core adds a query to some brand pictures');
  assert.equal(storeEntity({ entities: { 'update.x': { platform: 'mqtt' } }, states: { 'update.x': storeState() } }), null, 'not a store');
  assert.equal(storeEntity({ entities: { 'update.x': { platform: 'hacs' } }, states: { 'update.x': storeState('on', { entity_picture: '/api/brands/integration/panel_assistant_x/icon.png' }) } }), null);
  assert.equal(storeEntity({ entities: { 'sensor.x': { platform: 'hacs' } }, states: { 'sensor.x': storeState() } }), null, 'not an update entity');
  assert.equal(storeEntity({}), null);
  const at = state => ({ states: { 'update.x': state } });
  assert.equal(storeUpdate(at(storeState('off')), 'update.x', '1.0.4'), null, 'nothing newer');
  assert.equal(storeUpdate(at(storeState('unavailable')), 'update.x', '1.0.4'), null, 'store unreachable');
  assert.equal(storeUpdate(at(storeState('on', { release_url: 'javascript:alert(1)' })), 'update.x', '1.0.4').releaseUrl, null);
  assert.equal(storeUpdate(at(storeState()), 'update.x', '1.1.0-rc1'), null, 'a build copied in outside the store: its offer may be older');
  assert.equal(storeUpdate(at(storeState()), 'update.x', '1.0.4').latest, '1.1.0');
  assert.equal(storeUpdate(at(storeState('on', { installed_version: 'v1.0.4', latest_version: 'v1.1.0' })), 'update.x', '1.0.4').latest, 'v1.1.0', 'a store showing the tag');
});

test('release notes become a few plain lines, never markup', () => {
  const notes = '# 1.1.0\n\nPanels **tell you** when [Home Assistant](https://x) restarts.\n\n- One\n* `Two`\n\n<img src=x onerror=alert(1)>\n---\n- Three\n- Four\n- Five\n- Six';
  assert.deepEqual(notesExcerpt(notes), ['Panels tell you when Home Assistant restarts.', 'One', 'Two', 'Three', 'Four']);
  assert.equal(notesExcerpt(`- ${'x'.repeat(500)}`)[0].length, 200);
  assert.deepEqual(notesExcerpt(null), []);
});

test('nothing waiting and no store release shows nothing beside the build number', async () => {
  const { $ } = await open(fakeHass());
  assert.equal(visible($), false);
  const { $: $2 } = await open(withStore(fakeHass(), storeState('off')));
  assert.equal(visible($2), false);
});

test('the store setting is reachable without an update and follows store changes', async () => {
  const hass = withStore(fakeHass(), storeState('off'));
  const { $ } = await open(hass);
  assert.equal(visible($), false);
  const url = '/config/devices/device/abcdef';
  await integrationStatus(hass, { pending: null, store_prerelease: { state: 'off', url } });
  assert.equal(visible($), true);
  assert.equal($('#update-button').getAttribute('aria-label'), 'Panel Assistant updates');
  assert.equal($('#update-dot').hidden, true);
  $('#update-button').fire('click');
  assert.equal($('#update-pop').hidden, false);
  assert.equal($('#update-actions').hidden, true);
  assert.equal($('#update-prerelease').textContent, 'Pre-release updates are off.');

  await integrationStatus(hass, { pending: null, store_prerelease: { state: 'on', url } });
  assert.equal($('#update-pop').hidden, false);
  assert.equal($('#update-prerelease').textContent, 'Pre-release updates are on.');
  await integrationStatus(hass, { pending: null, store_prerelease: { state: 'unknown', url } });
  assert.equal($('#update-prerelease').textContent, 'Pre-release status is unavailable.');
  await integrationStatus(hass, { pending: null, store_prerelease: { store: 'hacs', state: 'disabled', url } });
  assert.match($('#update-prerelease').textContent, /Disabled entities.*Pre-release.*Enabled/);
  const link = $('#update-store-link');
  assert.equal(link.textContent, 'Open HACS device');
  assert.equal(link.getAttribute('href'), url);
  const entries = pushed.length;
  link.fire('click', { button: 0, ctrlKey: true });
  assert.equal(pushed.length, entries, 'modified clicks keep the browser navigation');
  link.fire('click', { button: 0, preventDefault() {} });
  assert.equal(pushed.length, entries + 1);
  assert.equal(pushed.at(-1)[2], url);
  assert.equal($('#update-pop').hidden, true);
  assert.deepEqual(hass.ws, []);
  assert.deepEqual(hass.services, []);

  await integrationStatus(hass, { pending: null, store_prerelease: null });
  assert.equal(visible($), false);
});

test('the install offer and pre-release status use the same store', async () => {
  const hass = withStore(fakeHass(), storeState('on'));
  hass.entities[STORE_ID].platform = 'hacs';
  hass.entities['update.marketplace_pa'] = { platform: 'marketplace' };
  hass.states['update.marketplace_pa'] = storeState('off');
  const { $ } = await open(hass);
  assert.equal($('#update-dot').hidden, false);
  await integrationStatus(hass, {
    pending: null,
    store_prerelease: { store: 'marketplace', state: 'off', url: '/marketplace/repository/1354504334' },
  });
  assert.equal($('#update-dot').hidden, true);
  $('#update-button').fire('click');
  assert.equal($('#update-actions').hidden, true);
});

test('a build waiting for a restart shows both builds and restarts only after a second, confirming press', async () => {
  const hass = withStore(fakeHass(), storeState('off'));
  const { $ } = await open(hass);
  await pending(hass);
  assert.equal(visible($), true);
  assert.equal($('#update-button').getAttribute('aria-label'), MESSAGES.updateRestartTitle);
  assert.equal($('#update-dot').hidden, true);
  assert.equal($('#update-pop').hidden, true, 'the card waits for a hover, focus or click');
  $('#update').fire('mouseenter');
  assert.equal($('#update-pop').hidden, false);
  assert.equal($('#update-title').textContent, MESSAGES.updateRestartTitle);
  assert.equal($('#update-detail').textContent, '1.1.0 build 2650 is installed, but 1.1.0 build 2600 keeps running until Home Assistant restarts.');
  assert.equal($('#update-link').hidden, true);
  $('#update-action').fire('click');
  assert.equal($('#update-detail').textContent, MESSAGES.updateRestartConfirm);
  assert.equal($('#update-confirm').hidden, false);
  assert.deepEqual(hass.services, [], 'the first press only asks');
  $('#update').fire('mouseleave');
  assert.equal($('#update-pop').hidden, false, 'a question being asked stays open');
  $('#update-cancel').fire('click');
  assert.equal($('#update-confirm').hidden, true);
  assert.deepEqual(hass.services, []);
  $('#update-action').fire('click');
  $('#update-restart').fire('click'); await tick();
  assert.deepEqual(hass.services, [['homeassistant', 'restart']]);

  await pending(hass, null);
  assert.equal(visible($), false, 'the build is running: nothing to say');
});

test('discussion follows the offered version even without store notes and clears on restart', async () => {
  const hass = withStore(fakeHass());
  const { panel, $ } = await open(hass);
  const discuss = $('#update-discuss');
  assert.equal(discuss.hidden, false);
  assert.equal(discuss.getAttribute('href'), 'https://panel-assistant.io/go/discuss?v=1.1.0');
  changed(panel, hass, { [STORE_ID]: storeState('on', { latest_version: 'v1.2.0-rc.1+42', release_url: null }) });
  assert.equal($('#update-link').hidden, true);
  assert.equal(discuss.hidden, false);
  assert.equal(discuss.getAttribute('href'), 'https://panel-assistant.io/go/discuss?v=1.2.0-rc.1%2B42');
  await pending(hass);
  assert.equal(discuss.hidden, true);
  assert.equal(discuss.getAttribute('href'), null);
});

test('a store release shows its version, notes and Home Assistant\'s own update dialog', async () => {
  markup.length = 0;
  const hass = withStore(fakeHass());
  hass.handlers['update/release_notes'] = message => {
    assert.equal(message.entity_id, STORE_ID);
    return '## What changed\n- <b>Restarts</b> show in the title';
  };
  const { panel, $ } = await open(hass);
  assert.equal(visible($), true);
  assert.equal($('#update-dot').hidden, false);
  assert.equal($('#update-button').getAttribute('aria-label'), 'Panel Assistant 1.1.0 is available');
  assert.equal(hass.ws.length, 0, 'notes are not fetched until the card opens');
  $('#update-button').fire('click'); await tick();
  assert.equal($('#update-detail').textContent, 'You have 1.0.4.');
  assert.equal($('#update-link').getAttribute('href'), 'https://github.com/panel-assistant/ha-integration/releases/tag/1.1.0');
  assert.deepEqual($('#update-notes').children.map(item => item.textContent), ['<b>Restarts</b> show in the title']);
  assert.ok(!markup.some(html => html.includes('Restarts')), 'notes never reach innerHTML');
  $('#update-button').fire('click');
  $('#update').fire('mouseenter'); await tick();
  assert.equal(hass.ws.filter(m => m.type === 'update/release_notes').length, 1, 'asked once per release');

  $('#update-action').fire('click');
  const event = panel.events.at(-1);
  assert.equal(event.type, 'hass-more-info');
  assert.deepEqual(event.detail, { entityId: STORE_ID });
  assert.equal(event.bubbles && event.composed, true);
  assert.equal($('#update-pop').hidden, true);

  // The store installs it: no action while it does, then the build waits for a restart.
  const installing = changed(panel, hass, { [STORE_ID]: storeState('on', { in_progress: true }) });
  assert.equal($('#update-button').getAttribute('aria-label'), 'Installing Panel Assistant 1.1.0…');
  assert.equal($('#update-action').hidden, true);
  changed(panel, installing, { [STORE_ID]: storeState('off', { installed_version: '1.1.0' }) });
  assert.equal(visible($), false);
});

// Core 2026.12 (#178125) answers with an object; earlier Cores answer with the Markdown string.
test('notes show when Home Assistant answers with release notes and messages', async () => {
  const hass = withStore(fakeHass());
  hass.handlers['update/release_notes'] = () => ({
    release_notes: '## What changed\n- Restarts show in the title',
    messages: [{ severity: 'warning', message: 'Do not interrupt the update.' }],
  });
  const { $ } = await open(hass);
  $('#update-button').fire('click'); await tick();
  assert.deepEqual($('#update-notes').children.map(item => item.textContent), ['Restarts show in the title']);
  assert.equal($('#update-notes').hidden, false);
});

test('a waiting restart comes before a newer store release, and a new subscription forgets it', async () => {
  const hass = withStore(fakeHass());
  const { panel, $ } = await open(hass);
  await pending(hass);
  assert.equal($('#update-button').getAttribute('aria-label'), MESSAGES.updateRestartTitle);
  // A reconnect subscribes again; Home Assistant says nothing while no restart waits.
  panel.hass = { ...hass, connection: { ...hass.connection } };
  await tick();
  assert.equal($('#update-button').getAttribute('aria-label'), 'Panel Assistant 1.1.0 is available');
});

test('a hover opens the card for a moment; a click keeps it open and Escape closes it', async () => {
  const hass = withStore(fakeHass());
  const { $ } = await open(hass);
  $('#update').fire('mouseenter');
  $('#update').fire('mouseleave');
  assert.equal($('#update-pop').hidden, true);
  $('#update-button').fire('click');
  assert.equal($('#update-button').getAttribute('aria-expanded'), 'true');
  $('#update').fire('mouseleave');
  assert.equal($('#update-pop').hidden, false);
  $('#update').fire('keydown', { key: 'Escape' });
  assert.equal($('#update-pop').hidden, true);
  assert.equal($('#update-button').getAttribute('aria-expanded'), 'false');
});

test('every indicator string renders, in the owner\'s language', async () => {
  const seen = new Set();
  const read = $ => { for (const id of ['#update-title', '#update-detail', '#update-link', '#update-discuss', '#update-prerelease', '#update-store-link', '#update-action', '#update-cancel', '#update-restart']) seen.add($(id).textContent); seen.add($('#update-button').getAttribute('aria-label')); };
  const restart = withStore(fakeHass(), storeState('off'));
  const one = await open(restart);
  await pending(restart);
  read(one.$);
  one.$('#update-action').fire('click');
  read(one.$);
  restart.callService = async () => { throw Error('refused'); };
  one.$('#update-restart').fire('click');
  read(one.$);
  await tick();
  read(one.$);
  const store = withStore(fakeHass());
  const two = await open(store);
  read(two.$);
  changed(two.panel, store, { [STORE_ID]: storeState('on', { in_progress: true }) });
  read(two.$);
  const idle = withStore(fakeHass(), storeState('off'));
  const statusCard = await open(idle);
  for (const state of ['on', 'off', 'unknown', 'disabled']) {
    await integrationStatus(idle, { pending: null, store_prerelease: { state, url: '/config/devices/device/abcdef' } });
    read(statusCard.$);
  }
  for (const [key, value] of Object.entries(MESSAGES)) {
    const shown = [...seen].some(text => text === value || (value.includes('{') && text.startsWith(value.split('{')[0])));
    assert.ok(shown, `updateIndicator.${key} ("${value}") was never rendered`);
  }
  assert.ok(SIDEBAR_MESSAGES.versionLabel.includes('{build}'));

  const german = withStore(fakeHass({ language: 'de' }), storeState('off'));
  const three = await open(german);
  await pending(german);
  assert.match(three.$('#update-detail').textContent, /2650/);
});

test('a store entity whose state arrives after the entity list is still found', async () => {
  const hass = withStore(fakeHass());
  const state = hass.states[STORE_ID];
  delete hass.states[STORE_ID];
  const { panel, $ } = await open(hass);
  assert.equal(visible($), false);
  changed(panel, hass, { [STORE_ID]: state });
  assert.equal(visible($), true);
});

test('a press outside, or focus leaving, closes the card; focus alone never opens it', async () => {
  const hass = withStore(fakeHass());
  const { $ } = await open(hass);
  $('#update-button').fire('focus');
  assert.equal($('#update-pop').hidden, true);
  $('#update-button').fire('click');
  const press = path => { const event = new Event('pointerdown'); event.composedPath = () => path; window.dispatchEvent(event); };
  press([$('#update-pop'), $('#update')]);
  assert.equal($('#update-pop').hidden, false, 'a press inside keeps it');
  press([$('#frame')]);
  assert.equal($('#update-pop').hidden, true);
  $('#update-button').fire('click');
  $('#update').contains = () => false;
  $('#update').fire('focusout', { relatedTarget: null });
  assert.equal($('#update-pop').hidden, false, 'focus with nowhere to go (a hidden button) keeps it');
  $('#update').fire('focusout', { relatedTarget: $('#panels') });
  assert.equal($('#update-pop').hidden, true);
});

test('a restart Home Assistant refuses says so', async () => {
  const hass = withStore(fakeHass(), storeState('off'));
  hass.callService = async () => { throw Error('Unauthorized'); };
  const { $ } = await open(hass);
  await pending(hass);
  $('#update-button').fire('click');
  $('#update-action').fire('click');
  $('#update-restart').fire('click'); await tick();
  assert.equal($('#update-pop').hidden, false);
  assert.equal($('#update-detail').textContent, 'Home Assistant did not restart: Unauthorized');
});

test('the restart question takes focus from the button it hides, and gives it back', async () => {
  const hass = withStore(fakeHass(), storeState('off'));
  const { $ } = await open(hass);
  await pending(hass);
  const focused = [];
  for (const id of ['#update-action', '#update-restart']) $(id).focus = () => focused.push(id);
  $('#update-button').fire('click');
  $('#update-action').fire('click');
  assert.deepEqual(focused, ['#update-restart']);
  $('#update-cancel').fire('click');
  assert.deepEqual(focused, ['#update-restart', '#update-action']);
});

test('notes that failed to load are asked for again on the next opening', async () => {
  const hass = withStore(fakeHass());
  let calls = 0;
  hass.handlers['update/release_notes'] = () => { calls++; if (calls === 1) throw Error('busy'); return '- Back'; };
  const { $ } = await open(hass);
  $('#update-button').fire('click'); await tick();
  $('#update-button').fire('click');
  $('#update-button').fire('click'); await tick();
  assert.equal(calls, 2);
  assert.deepEqual($('#update-notes').children.map(item => item.textContent), ['Back']);
});

test('a confirmed restart is said to be under way and not offered again until Home Assistant is back', async () => {
  const hass = withStore(fakeHass(), storeState('off'));
  const { $ } = await open(hass);
  const offered = () => !$('#update-actions').hidden && !$('#update-action').hidden;
  await pending(hass);
  $('#update-button').fire('click');
  assert.equal(offered(), true);
  $('#update-action').fire('click');
  $('#update-restart').fire('click'); await tick();
  assert.deepEqual(hass.services, [['homeassistant', 'restart']]);
  assert.equal($('#update-pop').hidden, false);
  assert.equal(offered(), false, 'a restart under way is not offered again');
  assert.equal($('#update-detail').textContent, 'Home Assistant is restarting…');
  // The store's setting can still change while Home Assistant shuts down.
  await integrationStatus(hass, { pending: PENDING, store_prerelease: { state: 'on', store: 'hacs', url: '/config/devices/device/x' } });
  assert.equal(offered(), false, 'a push before the restart does not offer it again');
  // Home Assistant is back: what it reports now decides.
  hass.connection.listeners.get('ready')(); await tick();
  assert.equal(visible($), false);
  await pending(hass);
  assert.equal(offered(), true, 'a build still waiting after the reconnect is offered');
});
