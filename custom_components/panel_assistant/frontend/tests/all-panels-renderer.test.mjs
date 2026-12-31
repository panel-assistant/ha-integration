import test from 'node:test';
import assert from 'node:assert/strict';
import { markup, tick, fakeHass, mount, row, leaveSettings } from './fixtures/sidebar-harness.mjs';
import { frontendMessages, formatFrontendMessage } from '../src/frontend-localization.mjs';

const M = frontendMessages('allPanels', 'en');
const EVIL = '<b>Kitchen</b> & co';
const HALL = '<i>Hall</i>';
const VALUES = { dashboard_theme: 'Follow Home Assistant', dashboard_idle_return_min: 10, dashboard_fullscreen: true, dashboard_native_kiosk: false };

// What Panel Assistant sends (renderer_settings.py async_view).
function renderer(overrides = {}) {
  return {
    seeded: true, keys: Object.keys(VALUES), values: { ...VALUES }, defaults: { ...VALUES, dashboard_idle_return_min: 0 },
    differs: {}, following: 3, pending: [], read: 3, ambient_off: [], bars: 3, older: [], panels: 3, ...overrides,
  };
}

function settingsHass(view, panels) {
  const hass = fakeHass(panels ? { panels } : {});
  hass.handlers['panel_assistant/fleet_log_policy'] = () => ({
    policy: { destination: 'none', host: '', port: 514, app_level: 5, system_level: 0, also_home_assistant: false }, saved: [], panels: [],
  });
  hass.state = view;
  hass.handlers['panel_assistant/renderer'] = () => structuredClone(hass.state);
  return hass;
}

// The Configure page's remembered view, as config-view.mjs reads it.
function remember(advanced) {
  const stored = JSON.stringify({ advanced, descriptions: true, revealed: [], filter: '' });
  globalThis.localStorage = { getItem: () => stored, setItem: () => {} };
}

const texts = node => [node.textContent, ...node.children.flatMap(texts)].filter(Boolean);
const sent = (hass, type) => hass.ws.filter(message => message.type === type);
const lines = ($, key) => $(`#renderer-differs-${key}`).children;

test('the Built-in renderer card shows the All panels values and the panels that differ', async () => {
  markup.length = 0;
  remember(false);
  try {
    const hass = settingsHass(renderer({
      values: { ...VALUES, dashboard_theme: 'Ambient' },
      differs: {
        dashboard_theme: [{ entry_id: 'one', panel: HALL, value: 'Dark' }],
        dashboard_native_kiosk: [{ entry_id: 'two', panel: EVIL, value: true }],
      },
      ambient_off: [HALL, EVIL], bars: 2, older: [EVIL],
    }));
    const { $ } = await mount(hass, false, '/all/settings');
    await tick();
    assert.equal($('#renderer-card').hidden, false);
    assert.equal($('#renderer-card-title').textContent, M.rendererCard);
    assert.deepEqual($('#renderer-theme').children.map(option => [option.value, option.textContent]),
      [['Follow Home Assistant', 'Follow Home Assistant'], ['Dark', 'Dark'], ['Light', 'Light'], ['Ambient', 'Ambient']]);
    assert.equal($('#renderer-theme').value, 'Ambient');
    assert.equal($('#renderer-idle').value, '10');
    assert.equal($('#renderer-bars').checked, true);
    assert.equal($('#renderer-nav').checked, false);
    // Ambient chosen: the note names the panels that cannot use it.
    assert.equal($('#renderer-ambient-note').hidden, false);
    assert.equal($('#renderer-ambient-note').textContent,
      `Ambient needs Auto-brightness. ${HALL}, ${EVIL} have it off, so they follow Home Assistant.`);
    // One following panel has no Android bars.
    assert.equal($('#renderer-bars-note').hidden, false);
    assert.equal($('#renderer-bars-note').textContent, 'Applies to 2 panels with Android bars; the others have none to hide.');
    // Differs lines, exactly like the Gestures card's.
    const [theme] = lines($, 'dashboard_theme');
    assert.equal(theme.getAttribute('class'), 'cfg-row-message');
    assert.deepEqual(texts(theme), ['Differs', `${HALL}: Dark. `, 'Reset']);
    assert.equal(theme.children[0].getAttribute('class'), 'pill dot');
    assert.equal(theme.children[2].getAttribute('aria-label'), `Reset Dashboard theme on ${HALL} to the All panels value`);
    assert.deepEqual(texts(lines($, 'dashboard_native_kiosk')[0]), ['Differs', `${EVIL}: On. `, 'Reset']);
    assert.equal(lines($, 'dashboard_idle_return_min').length, 0);
    assert.equal($('#renderer-following').textContent, '✓ 3 panels use these settings.');
    assert.equal($('#renderer-older').textContent, `${EVIL} needs an app update to follow these settings.`);
    // The advanced label keeps its last word with the mark.
    assert.equal($('#label-renderer-bars').textContent, 'Hide Android system ');
    assert.equal($('#tail-renderer-bars').textContent, 'bars');
    assert.equal($('#mark-renderer-bars').getAttribute('aria-label'), M.rendererAdvancedMark);
    assert.ok(!markup.some(html => html.includes(EVIL) || html.includes(HALL)), 'panel names never reach markup');
  } finally {
    delete globalThis.localStorage;
  }
});

test('the notes say nothing when there is nothing to say', async () => {
  remember(false);
  try {
    const hass = settingsHass(renderer({ ambient_off: [HALL] }));
    const { $ } = await mount(hass, false, '/all/settings');
    await tick();
    // Ambient is not chosen, and every following panel has bars.
    assert.equal($('#renderer-ambient-note').hidden, true);
    assert.equal($('#renderer-bars-note').hidden, true);
    assert.equal($('#renderer-older').hidden, true);
    assert.equal($('#renderer-pending').hidden, true);
  } finally {
    delete globalThis.localStorage;
  }
});

test('only panels that applied these values count as using them; the rest are named as not yet', async () => {
  remember(false);
  try {
    const hass = settingsHass(renderer({ following: 1, pending: [HALL, EVIL] }));
    const { $ } = await mount(hass, false, '/all/settings');
    await tick();
    assert.equal($('#renderer-following').textContent, '✓ 1 panel uses these settings.');
    assert.equal($('#renderer-pending').hidden, false);
    assert.equal($('#renderer-pending').textContent, `${HALL}, ${EVIL} have not applied these settings yet.`);

    // None has applied them yet: no tick line, only the panels still to apply them.
    hass.state = renderer({ following: 0, pending: [HALL] });
    await hass.notice('renderer');
    await tick();
    assert.equal($('#renderer-status').hidden, false);
    assert.equal($('#renderer-following').hidden, true);
    assert.equal($('#renderer-pending').textContent, `${HALL} has not applied these settings yet.`);
    assert.ok(!markup.some(html => html.includes(EVIL) || html.includes(HALL)), 'panel names never reach markup');
  } finally {
    delete globalThis.localStorage;
  }
});

test('Ukrainian renderer notices use singular wording only for one named panel', async () => {
  const messages = frontendMessages('allPanels', 'uk');
  const names = Array.from({ length: 21 }, (_, index) => `Panel ${index + 1}`);
  const values = { ...VALUES, dashboard_theme: 'Ambient' };
  const hass = settingsHass(renderer({ values, pending: names, older: names, ambient_off: names }));
  hass.language = 'uk-UA';
  const { $, panel } = await mount(hass, false, '/all/settings');
  const check = (suffix, panels) => {
    for (const [id, key] of [
      ['renderer-pending', 'rendererPending'],
      ['renderer-older', 'rendererOlder'],
      ['renderer-ambient-note', 'rendererAmbientNote'],
    ]) {
      assert.equal($(`#${id}`).textContent, formatFrontendMessage(messages[key + suffix], { panels }));
    }
  };
  try {
    await tick();
    check('Many', names.join(', '));
    const [name] = names;
    hass.state = renderer({ values, pending: [name], older: [name], ambient_off: [name] });
    await hass.notice('renderer');
    await tick();
    check('One', name);
  } finally {
    panel.isConnected = false;
    panel.disconnectedCallback();
  }
});

test('a panel renamed in Home Assistant is shown by its new name', async () => {
  remember(false);
  try {
    const differs = name => ({ dashboard_theme: [{ entry_id: 'one', panel: name, value: 'Dark' }] });
    const hass = settingsHass(renderer({ differs: differs('Kitchen') }), [row('one', 'reachable', 'Kitchen'), row('two')]);
    const { $ } = await mount(hass, false, '/all/settings');
    await tick();
    assert.deepEqual(texts(lines($, 'dashboard_theme')[0]), ['Differs', 'Kitchen: Dark. ', 'Reset']);
    // Renamed, nothing else changed: the card reads the names again.
    hass.state = renderer({ differs: differs('New kitchen') });
    const reads = sent(hass, 'panel_assistant/renderer').length;
    await hass.push([row('one', 'reachable', 'New kitchen'), row('two')]);
    await tick();
    await tick();
    assert.equal(sent(hass, 'panel_assistant/renderer').length, reads + 1);
    const [line] = lines($, 'dashboard_theme');
    assert.deepEqual(texts(line), ['Differs', 'New kitchen: Dark. ', 'Reset']);
    assert.equal(line.children[2].getAttribute('aria-label'), 'Reset Dashboard theme on New kitchen to the All panels value');
  } finally {
    delete globalThis.localStorage;
  }
});

test('the advanced settings follow the Configure view, and Basic has its own reveal', async () => {
  remember(false);
  try {
    const hass = settingsHass(renderer());
    const { $ } = await mount(hass, false, '/all/settings');
    await tick();
    assert.equal($('#renderer-card').getAttribute('class'), 'card vcard rc');
    assert.equal($('#renderer-more').hidden, false);
    assert.equal($('#renderer-more').textContent, 'Show 2 advanced settings');
    assert.equal($('#renderer-more').getAttribute('aria-expanded'), 'false');
    $('#renderer-more').fire('click');
    assert.equal($('#renderer-card').getAttribute('class'), 'card vcard rc show-adv');
    assert.equal($('#renderer-more').textContent, M.rendererHideAdvanced);
    assert.equal($('#renderer-more').getAttribute('aria-expanded'), 'true');
  } finally {
    delete globalThis.localStorage;
  }
  remember(true);
  try {
    const hass = settingsHass(renderer());
    const { $ } = await mount(hass, false, '/all/settings');
    await tick();
    assert.equal($('#renderer-card').getAttribute('class'), 'card vcard rc show-adv');
    assert.equal($('#renderer-more').hidden, true);
  } finally {
    delete globalThis.localStorage;
  }
});

test('a change saves one request at a time, and bad minutes are refused', async () => {
  remember(true);
  try {
    const hass = settingsHass(renderer());
    const { $ } = await mount(hass, false, '/all/settings');
    await tick();
    const answers = [];
    hass.handlers['panel_assistant/renderer/set'] = message => new Promise(resolve => answers.push(() => {
      hass.state = { ...hass.state, values: { ...hass.state.values, [message.key]: message.value } };
      resolve(structuredClone(hass.state));
    }));
    $('#renderer-theme').fire('change', { target: { value: 'Dark' } });
    $('#renderer-nav').checked = true;
    $('#renderer-nav').fire('change');
    await tick();
    assert.deepEqual(sent(hass, 'panel_assistant/renderer/set'), [{ type: 'panel_assistant/renderer/set', key: 'dashboard_theme', value: 'Dark' }]);
    assert.equal($('#renderer-result').textContent, M.saving);
    // The waiting choice is shown, not undone by the render.
    assert.equal($('#renderer-nav').checked, true);
    answers.shift()();
    await tick();
    assert.deepEqual(sent(hass, 'panel_assistant/renderer/set').at(-1), { type: 'panel_assistant/renderer/set', key: 'dashboard_native_kiosk', value: true });
    answers.shift()();
    await tick();
    assert.equal($('#renderer-result').textContent, M.rendererSaved);
    assert.equal($('#renderer-theme').value, 'Dark');

    // A second choice made while the first is on its way stays shown when the first is answered.
    $('#renderer-theme').fire('change', { target: { value: 'Light' } });
    await tick();
    $('#renderer-theme').fire('change', { target: { value: 'Ambient' } });
    await tick();
    answers.shift()();
    await tick();
    assert.equal(hass.state.values.dashboard_theme, 'Light');
    assert.equal($('#renderer-theme').value, 'Ambient');
    answers.shift()();
    await tick();
    assert.deepEqual(sent(hass, 'panel_assistant/renderer/set').slice(2).map(message => message.value), ['Light', 'Ambient']);

    for (const bad of ['-1', '1441', '2.5', 'ten', '']) {
      $('#renderer-idle').value = bad;
      $('#renderer-idle').fire('change');
      await tick();
      assert.equal($('#renderer-result').textContent, M.rendererIdleInvalid, bad);
      assert.equal($('#renderer-idle').value, '10', bad);
    }
    assert.equal(sent(hass, 'panel_assistant/renderer/set').length, 4);
    $('#renderer-idle').value = '30';
    $('#renderer-idle').fire('change');
    await tick();
    assert.deepEqual(sent(hass, 'panel_assistant/renderer/set').at(-1), { type: 'panel_assistant/renderer/set', key: 'dashboard_idle_return_min', value: 30 });
    answers.shift()();
    await tick();
    // Panel Assistant says the settings changed elsewhere: the card reads them again.
    const reads = sent(hass, 'panel_assistant/renderer').length;
    await hass.notice('renderer');
    assert.equal(sent(hass, 'panel_assistant/renderer').length, reads + 1);
  } finally {
    delete globalThis.localStorage;
  }
});

test('Reset sends the panel back to the All panels value and a refusal says why', async () => {
  remember(false);
  try {
    const hass = settingsHass(renderer({ differs: { dashboard_idle_return_min: [{ entry_id: 'one', panel: HALL, value: 2 }] } }));
    const { $ } = await mount(hass, false, '/all/settings');
    await tick();
    hass.handlers['panel_assistant/renderer/reset'] = () => { throw Object.assign(Error('no'), { code: 'renderer_reset_refused' }); };
    const reset = () => lines($, 'dashboard_idle_return_min')[0].children[2];
    reset().fire('click');
    await tick();
    assert.deepEqual(sent(hass, 'panel_assistant/renderer/reset'),
      [{ type: 'panel_assistant/renderer/reset', entry_id: 'one', key: 'dashboard_idle_return_min' }]);
    assert.equal($('#renderer-result').textContent, M.rendererErrorRefused);
    assert.equal($('#renderer-result').getAttribute('data-kind'), 'error');

    hass.handlers['panel_assistant/renderer/reset'] = () => renderer();
    reset().fire('click');
    await tick();
    assert.equal($('#renderer-result').textContent, M.rendererResetDone);
    assert.equal(lines($, 'dashboard_idle_return_min').length, 0);
  } finally {
    delete globalThis.localStorage;
  }
});

test('the card is hidden with no panel, and on an older Panel Assistant', async () => {
  const hass = settingsHass(renderer({ panels: 0, following: 0, bars: 0 }));
  const { $ } = await mount(hass, false, '/all/settings');
  await tick();
  assert.equal($('#renderer-card').hidden, true);

  const older = settingsHass(renderer());
  delete older.handlers['panel_assistant/renderer'];
  const second = await mount(older, false, '/all/settings');
  await tick();
  assert.equal(second.$('#renderer-card').hidden, true);
  assert.equal(second.$('#log-card').hidden, false);
});

test('a refused Reset is not still shown after leaving Settings, but one refused meanwhile is', async () => {
  const hass = settingsHass(renderer({ differs: { dashboard_theme: [{ entry_id: 'one', panel: HALL, value: 'Dark' }] } }));
  const { $ } = await mount(hass, false, '/all/settings'); await tick();
  let refuse;
  hass.handlers['panel_assistant/renderer/reset'] = () => new Promise((_, reject) => { refuse = () => reject(Object.assign(Error('no'), { code: 'panel_unavailable' })); });
  lines($, 'dashboard_theme')[0].children[2].fire('click'); await tick();
  $('#tab-logs').fire('click', { button: 0, preventDefault() {} }); await tick();
  refuse(); await tick();
  $('#tab-settings').fire('click', { button: 0, preventDefault() {} }); await tick();
  assert.equal($('#renderer-result').textContent, M.rendererErrorPanel, 'not read yet');
  await leaveSettings($);
  assert.equal($('#row-renderer-result').hidden, true);
});
