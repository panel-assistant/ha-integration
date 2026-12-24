import test from 'node:test';
import assert from 'node:assert/strict';
import { markup, tick, fakeHass, mount } from './fixtures/sidebar-harness.mjs';
import { frontendMessages } from '../src/frontend-localization.mjs';
import { languageName } from '../src/central-card.mjs';
import { ALL_PANELS_MARKUP } from '../src/all-panels.mjs';

const M = frontendMessages('allPanels', 'en');
const EVIL = '<b>Kitchen</b> & co';
const HALL = '<i>Hall</i>';
const VALUES = { ui_language: 'auto', notifications_enabled: true, dashboard_network_warning: true, adb_keep_off: true };

// What Panel Assistant sends (central_settings.py async_view for system_settings.SYSTEM).
function system(overrides = {}) {
  return {
    seeded: true, keys: Object.keys(VALUES), values: { ...VALUES }, defaults: { ...VALUES, notifications_enabled: false, adb_keep_off: false },
    differs: {}, following: 7, pending: [], read: 7, older: [], panels: 7, adb_capable: 6,
    options: { ui_language: ['auto', 'en', 'de', 'fr', 'zh-Hans', 'pt-BR'] }, ...overrides,
  };
}

function settingsHass(view) {
  const hass = fakeHass({});
  hass.handlers['panel_assistant/fleet_log_policy'] = () => ({
    policy: { destination: 'none', host: '', port: 514, app_level: 5, system_level: 0, also_home_assistant: false }, saved: [], panels: [],
  });
  hass.state = view;
  hass.handlers['panel_assistant/system'] = () => structuredClone(hass.state);
  return hass;
}

function remember(advanced) {
  const stored = JSON.stringify({ advanced, descriptions: true, revealed: [], filter: '' });
  globalThis.localStorage = { getItem: () => stored, setItem: () => {} };
}

const texts = node => [node.textContent, ...node.children.flatMap(texts)].filter(Boolean);
const sent = (hass, type) => hass.ws.filter(message => message.type === type);
const lines = ($, key) => $(`#system-differs-${key}`).children;

test('the System card shows the All panels values, the notes and the panels that differ', async () => {
  markup.length = 0;
  remember(false);
  try {
    const hass = settingsHass(system({
      differs: {
        notifications_enabled: [{ entry_id: 'one', panel: HALL, value: false }],
        adb_keep_off: [{ entry_id: 'two', panel: EVIL, value: false, network_adb: true }],
        ui_language: [{ entry_id: 'one', panel: HALL, value: 'de' }],
      },
      older: [EVIL],
    }));
    const { $ } = await mount(hass, false, '/all/settings');
    await tick();
    assert.equal($('#system-card').hidden, false);
    assert.equal($('#system-card-title').textContent, 'System');
    // The languages are the panels' own, each named in itself; Automatic is the catalogue's.
    assert.deepEqual($('#system-language').children.map(option => [option.value, option.textContent]),
      [['auto', 'Automatic'], ['en', 'English'], ['de', 'Deutsch'], ['fr', 'Français'], ['zh-Hans', '简体中文'], ['pt-BR', 'Português (Brasil)']]);
    assert.equal($('#system-language').value, 'auto');
    assert.equal($('#system-language-note').textContent, 'Automatic follows the language of the Home Assistant user each panel signs in as.');
    assert.equal($('#system-notifications').checked, true);
    assert.equal($('#system-warning').checked, true);
    assert.equal($('#system-adb').checked, true);
    assert.equal($('#system-adb-note').hidden, false);
    assert.equal($('#system-adb-note').textContent,
      'Applies to 6 panels that can control ADB. A panel where you turn on Network ADB keeps its own Off.');
    const [notifications] = lines($, 'notifications_enabled');
    assert.equal(notifications.getAttribute('class'), 'cfg-row-message');
    assert.deepEqual(texts(notifications), ['Differs', `${HALL}: Off. `, 'Reset']);
    assert.equal(notifications.children[0].getAttribute('class'), 'pill dot');
    assert.equal(notifications.children[2].getAttribute('aria-label'), `Reset Panel notifications on ${HALL} to the All panels value`);
    assert.deepEqual(texts(lines($, 'adb_keep_off')[0]), ['Differs', `${EVIL}: Off (Network ADB on). `, 'Reset']);
    assert.deepEqual(texts(lines($, 'ui_language')[0]), ['Differs', `${HALL}: Deutsch. `, 'Reset']);
    assert.equal(lines($, 'dashboard_network_warning').length, 0);
    assert.equal($('#system-following').textContent, '✓ 7 panels use these settings.');
    // Two panels keep their own value, one of them for two settings.
    assert.equal($('#system-own').textContent, '2 panels choose their own value for a setting.');
    assert.equal($('#system-older').textContent, `${EVIL} needs an app update to follow these settings.`);
    assert.equal($('#system-more').textContent, 'Show 3 advanced settings');
    assert.equal($('#label-system-adb').textContent, 'Keep ADB ');
    assert.equal($('#tail-system-adb').textContent, 'off');
    assert.equal($('#mark-system-adb').getAttribute('aria-label'), M.rendererAdvancedMark);
    assert.ok(!markup.some(html => html.includes(EVIL) || html.includes(HALL)), 'panel names never reach markup');
  } finally {
    delete globalThis.localStorage;
  }
});

test('the System card comes first in Settings, before the Built-in renderer', () => {
  const at = id => ALL_PANELS_MARKUP.indexOf(`id="${id}"`);
  const cards = [...ALL_PANELS_MARKUP.slice(at('all-settings-cards')).matchAll(/<section class="[^"]*" id="([^"]+)"/g)].map(match => match[1]);
  assert.equal(cards[0], 'system-card');
  assert.ok(at('system-card') < at('renderer-card'));
});

test('with no panel reporting its languages only Automatic is offered, and quiet notes stay hidden', async () => {
  remember(false);
  try {
    const hass = settingsHass(system({ options: { ui_language: ['auto'] }, read: 0, following: 0, adb_capable: 0, pending: [] }));
    const { $ } = await mount(hass, false, '/all/settings');
    await tick();
    assert.deepEqual($('#system-language').children.map(option => option.value), ['auto']);
    assert.equal($('#system-adb-note').hidden, true);
    assert.equal($('#system-own').hidden, true);
    assert.equal($('#system-status').hidden, true);
  } finally {
    delete globalThis.localStorage;
  }
});

test('the advanced settings follow the Configure view, and Basic has its own reveal', async () => {
  remember(false);
  try {
    const hass = settingsHass(system());
    const { $ } = await mount(hass, false, '/all/settings');
    await tick();
    assert.equal($('#system-card').getAttribute('class'), 'card vcard rc');
    assert.equal($('#system-more').hidden, false);
    $('#system-more').fire('click');
    assert.equal($('#system-card').getAttribute('class'), 'card vcard rc show-adv');
    assert.equal($('#system-more').getAttribute('aria-expanded'), 'true');
    // The renderer card's own reveal is untouched.
    assert.equal($('#renderer-card').hidden, true);
  } finally {
    delete globalThis.localStorage;
  }
  remember(true);
  try {
    const hass = settingsHass(system());
    const { $ } = await mount(hass, false, '/all/settings');
    await tick();
    assert.equal($('#system-card').getAttribute('class'), 'card vcard rc show-adv');
    assert.equal($('#system-more').hidden, true);
  } finally {
    delete globalThis.localStorage;
  }
});

test('a change saves through the System commands, and Reset says why it was refused', async () => {
  remember(true);
  try {
    const hass = settingsHass(system({ differs: { adb_keep_off: [{ entry_id: 'one', panel: HALL, value: false }] } }));
    const { $ } = await mount(hass, false, '/all/settings');
    await tick();
    hass.handlers['panel_assistant/system/set'] = message => {
      hass.state = { ...hass.state, values: { ...hass.state.values, [message.key]: message.value } };
      return structuredClone(hass.state);
    };
    $('#system-language').fire('change', { target: { value: 'de' } });
    await tick();
    $('#system-adb').checked = false;
    $('#system-adb').fire('change');
    await tick();
    assert.deepEqual(sent(hass, 'panel_assistant/system/set'), [
      { type: 'panel_assistant/system/set', key: 'ui_language', value: 'de' },
      { type: 'panel_assistant/system/set', key: 'adb_keep_off', value: false },
    ]);
    assert.equal($('#system-result').textContent, M.rendererSaved);
    assert.equal($('#system-language').value, 'de');

    hass.handlers['panel_assistant/system/reset'] = () => { throw Object.assign(Error('no'), { code: 'system_reset_refused' }); };
    lines($, 'adb_keep_off')[0].children[2].fire('click');
    await tick();
    assert.deepEqual(sent(hass, 'panel_assistant/system/reset'),
      [{ type: 'panel_assistant/system/reset', entry_id: 'one', key: 'adb_keep_off' }]);
    assert.equal($('#system-result').textContent, M.rendererErrorRefused);
    hass.handlers['panel_assistant/system/reset'] = () => system();
    lines($, 'adb_keep_off')[0].children[2].fire('click');
    await tick();
    assert.equal($('#system-result').textContent, M.rendererResetDone);
    assert.equal(lines($, 'adb_keep_off').length, 0);
    // Panel Assistant says the System settings changed elsewhere: the card reads them again.
    const reads = sent(hass, 'panel_assistant/system').length;
    await hass.notice('system');
    assert.equal(sent(hass, 'panel_assistant/system').length, reads + 1);
  } finally {
    delete globalThis.localStorage;
  }
});

test('the card is hidden with no panel, and on an older Panel Assistant', async () => {
  const hass = settingsHass(system({ panels: 0, following: 0, read: 0 }));
  const { $ } = await mount(hass, false, '/all/settings');
  await tick();
  assert.equal($('#system-card').hidden, true);
  const older = settingsHass(system());
  delete older.handlers['panel_assistant/system'];
  const second = await mount(older, false, '/all/settings');
  await tick();
  assert.equal(second.$('#system-card').hidden, true);
});

test('a language is named in itself, and a tag the browser does not know is shown as it is', () => {
  assert.equal(languageName('auto', M), 'Automatic');
  assert.equal(languageName('cs', M), 'Čeština');
  assert.equal(languageName('uk', M), 'Українська');
  assert.equal(languageName('not a tag', M), 'not a tag');
});
