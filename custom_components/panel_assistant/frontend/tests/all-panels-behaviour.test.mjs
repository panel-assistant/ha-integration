import test from 'node:test';
import assert from 'node:assert/strict';
import { markup, tick, fakeHass, mount } from './fixtures/sidebar-harness.mjs';
import { ALL_PANELS_MARKUP } from '../src/all-panels.mjs';

const HALL = '<i>Hall</i>';
const VALUES = { dark_mode: true, touch_sound: true, silence_boot_chime: true, kiosk_lock: false };
const LABELS = { dark: 'Dark mode', touch: 'Touch sound', chime: 'Silence boot chime', kiosk: 'Lock Android to dashboard' };

// What Panel Assistant sends (central_settings.py async_view for behaviour_settings.BEHAVIOUR).
const behaviour = (overrides = {}) => ({
  seeded: true, keys: Object.keys(VALUES), values: { ...VALUES }, defaults: { ...VALUES }, differs: {}, following: 3, pending: [], read: 3,
  older: [], panels: 3, capable: { dark_mode: 3, touch_sound: 3, silence_boot_chime: 3, kiosk_lock: 3 }, ...overrides,
});
const SYSTEM = {
  seeded: true, keys: ['ui_language', 'notifications_enabled', 'dashboard_network_warning', 'adb_keep_off'],
  values: { ui_language: 'auto', notifications_enabled: true, dashboard_network_warning: true, adb_keep_off: true }, defaults: {},
  differs: { adb_keep_off: [{ entry_id: 'one', panel: HALL, value: false }] }, following: 3, pending: [], read: 3, older: [], panels: 3,
  adb_capable: 3, options: { ui_language: ['auto'] },
};

async function settings(view, advanced = false, system = SYSTEM) {
  markup.length = 0;
  globalThis.localStorage = { getItem: () => JSON.stringify({ advanced, descriptions: true, revealed: [], filter: '' }), setItem: () => {} };
  const hass = fakeHass({});
  hass.handlers['panel_assistant/fleet_log_policy'] = () => ({
    policy: { destination: 'none', host: '', port: 514, app_level: 5, system_level: 0, also_home_assistant: false }, saved: [], panels: [],
  });
  hass.handlers['panel_assistant/system'] = () => structuredClone(system);
  if (view) hass.handlers['panel_assistant/behaviour'] = () => structuredClone(view);
  const { $ } = await mount(hass, false, '/all/settings');
  await tick();
  return { hass, $ };
}

const texts = node => [node.textContent, ...node.children.flatMap(texts)].filter(Boolean);
const sent = (hass, type) => hass.ws.filter(message => message.type === type);

test.afterEach(() => { delete globalThis.localStorage; });

test('the System card carries the four settings, their notes and the panels that differ', async () => {
  const { $ } = await settings(behaviour({
    differs: { touch_sound: [{ entry_id: 'two', panel: HALL, value: false }], kiosk_lock: [{ entry_id: 'one', panel: HALL, value: true }] },
    capable: { dark_mode: 1, touch_sound: 3, silence_boot_chime: 2, kiosk_lock: 1 },
  }));
  assert.equal($('#behaviour-card').hidden, false);
  assert.equal($('#label-behaviour-dark').textContent, LABELS.dark);
  assert.equal($('#label-behaviour-touch').textContent, LABELS.touch);
  for (const id of ['chime', 'kiosk']) {
    assert.equal(`${$(`#label-behaviour-${id}`).textContent}${$(`#tail-behaviour-${id}`).textContent}`, LABELS[id]);
    assert.equal($(`#mark-behaviour-${id}`).getAttribute('aria-label'), 'Advanced setting');
  }
  assert.deepEqual(['dark', 'touch', 'chime', 'kiosk'].map(id => $(`#behaviour-${id}`).checked), [true, true, true, false]);
  assert.deepEqual(['dark', 'touch', 'chime', 'kiosk'].map(id => $(`#behaviour-${id}-note`).hidden), [false, true, false, false]);
  assert.equal($('#behaviour-dark-note').textContent, '1 panel can use this.');
  assert.equal($('#behaviour-chime-note').textContent, '2 panels can use this.');
  assert.equal($('#behaviour-kiosk-note').textContent, '1 panel can use this.');
  const [line] = $('#behaviour-differs-kiosk_lock').children;
  assert.deepEqual(texts(line), ['Differs', `${HALL}: On. `, 'Reset']);
  assert.equal(line.children[2].getAttribute('aria-label'), `Reset Lock Android to dashboard on ${HALL} to the All panels value`);
  // Two panels keep their own value, one of them for a setting of each group.
  assert.equal($('#system-own').textContent, '2 panels choose their own value for a setting.');
  assert.ok(!markup.some(html => html.includes(HALL)), 'panel names never reach markup');
});

test('a switch sets every panel, and Reset asks the panel that differs to follow again', async () => {
  const { hass, $ } = await settings(behaviour({ differs: { dark_mode: [{ entry_id: 'two', panel: HALL, value: false }] } }), true);
  hass.handlers['panel_assistant/behaviour/set'] = message => behaviour({ values: { ...VALUES, [message.key]: message.value } });
  $('#behaviour-kiosk').checked = true;
  $('#behaviour-kiosk').fire('change');
  await tick();
  assert.deepEqual(sent(hass, 'panel_assistant/behaviour/set'), [{ type: 'panel_assistant/behaviour/set', key: 'kiosk_lock', value: true }]);
  assert.equal($('#behaviour-kiosk').checked, true);
  assert.deepEqual(sent(hass, 'panel_assistant/system/set'), []);

  hass.handlers['panel_assistant/behaviour'] = () => behaviour({ differs: { dark_mode: [{ entry_id: 'two', panel: HALL, value: false }] } });
  await hass.notice('behaviour');
  hass.handlers['panel_assistant/behaviour/reset'] = () => { throw Object.assign(Error('no'), { code: 'behaviour_reset_refused' }); };
  $('#behaviour-differs-dark_mode').children[0].children[2].fire('click');
  await tick();
  assert.deepEqual(sent(hass, 'panel_assistant/behaviour/reset'), [{ type: 'panel_assistant/behaviour/reset', entry_id: 'two', key: 'dark_mode' }]);
  assert.equal($('#behaviour-result').textContent, 'The panel did not reset its own value. Try again.');
  hass.handlers['panel_assistant/behaviour/reset'] = () => behaviour();
  $('#behaviour-differs-dark_mode').children[0].children[2].fire('click');
  await tick();
  assert.equal($('#behaviour-differs-dark_mode').children.length, 0);
});

test('the reveal counts the advanced rows it opens, with the group and without it', async () => {
  const { $ } = await settings(behaviour());
  assert.equal($('#system-more').textContent, 'Show 5 advanced settings');
  $('#system-more').fire('click');
  assert.equal($('#system-card').getAttribute('class'), 'card vcard rc show-adv');
  // An older Panel Assistant, or no panel: the rows are hidden and not counted.
  for (const view of [undefined, behaviour({ panels: 0, read: 0, following: 0 })]) {
    const without = await settings(view);
    assert.equal(without.$('#behaviour-card').hidden, true);
    assert.equal(without.$('#system-more').textContent, 'Show 3 advanced settings');
    assert.equal(without.$('#system-own').textContent, '1 panel chooses its own value for a setting.');
  }
});

test('a panel too old for both groups is named once, and one too old for these alone beside them', async () => {
  const system = { ...SYSTEM, older: ['Shed'], pending: ['Loft'] };
  const { $ } = await settings(behaviour({ older: ['Porch', 'Shed'], pending: ['Loft'] }), false, system);
  assert.equal($('#behaviour-older').textContent, 'Porch needs an app update to follow these settings.');
  assert.equal($('#behaviour-pending').hidden, true);
  assert.equal($('#system-older').textContent, 'Shed needs an app update to follow these settings.');
  const same = await settings(behaviour({ older: ['Shed'], pending: ['Loft'] }), false, system);
  assert.equal(same.$('#behaviour-status').hidden, true);
});

test('a setting none of the panels that answered can use is not shown or counted', async () => {
  const { $ } = await settings(behaviour({ capable: { dark_mode: 0, touch_sound: 3, silence_boot_chime: 1, kiosk_lock: 0 } }));
  assert.deepEqual(Object.keys(VALUES).map(key => $(`#behaviour-row-${key}`).hidden), [true, false, false, true]);
  assert.equal($('#system-more').textContent, 'Show 4 advanced settings');
  // Before any panel has answered nothing is known, so every row stays.
  const silent = await settings(behaviour({ read: 0, pending: ['Loft'], capable: { dark_mode: 0, touch_sound: 0, silence_boot_chime: 0, kiosk_lock: 0 } }));
  assert.deepEqual(Object.keys(VALUES).map(key => silent.$(`#behaviour-row-${key}`).hidden), [false, false, false, false]);
  assert.equal(silent.$('#system-more').textContent, 'Show 5 advanced settings');
});

test('the rows sit in the System card, basic with basic and advanced with advanced', () => {
  const card = ALL_PANELS_MARKUP.slice(ALL_PANELS_MARKUP.indexOf('id="system-card"'), ALL_PANELS_MARKUP.indexOf('id="system-more"'));
  const rows = [...card.matchAll(/<div class="(frow[^"]*)" id="(?:system|behaviour)-row-([^"]+)"/g)];
  assert.deepEqual(rows.map(([, style, key]) => [key, style.includes('adv')]), [
    ['ui_language', false], ['auto_update', false], ['dark_mode', false], ['touch_sound', false],
    ['silence_boot_chime', true], ['kiosk_lock', true], ['notifications_enabled', true], ['dashboard_network_warning', true], ['adb_keep_off', true],
  ]);
});
