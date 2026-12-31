import test from 'node:test';
import assert from 'node:assert/strict';
import { tick, fakeHass, mount, row } from './fixtures/sidebar-harness.mjs';

const PANELS = [['one', 'Kitchen'], ['two', 'Office']];
const SYSTEM = { ui_language: 'auto', notifications_enabled: true, dashboard_network_warning: true, adb_keep_off: true };
const RENDERER = { dashboard_theme: 'Follow Home Assistant', dashboard_idle_return_min: 10, dashboard_fullscreen: true, dashboard_native_kiosk: false };

// Home Assistant just after a restart. As in central_settings.py and gesture_actions.py, a card's view
// is built from the panels whose session is open when it is asked for; Kitchen keeps its own choices.
function restartedHass() {
  const hass = fakeHass({ panels: PANELS.map(([id, title]) => row(id, 'not_loaded', title)) });
  const open = new Set();
  const own = (key, value, field = 'value') => open.has('one') ? { [key]: [{ entry_id: 'one', panel: 'Kitchen', [field]: value }] } : {};
  const central = (values, differs) => ({
    seeded: true, keys: Object.keys(values), values, defaults: values, differs,
    following: open.size, pending: [], read: open.size, older: [], panels: PANELS.length,
  });
  hass.handlers['panel_assistant/system'] = () => ({
    ...central(SYSTEM, own('notifications_enabled', false)), adb_capable: open.size,
    options: { ui_language: open.size ? ['auto', 'en', 'de'] : ['auto'] },
  });
  hass.handlers['panel_assistant/renderer'] = () => ({
    ...central(RENDERER, own('dashboard_theme', 'Dark')), ambient_off: [], bars: open.size,
  });
  hass.handlers['panel_assistant/gestures'] = () => ({
    triggers: ['edge_top', 'wave'], defaults: { edge_top: 'reload', wave: 'wake' }, bindings: { edge_top: 'reload', wave: 'wake' },
    differs: own('wave', 'none', 'action'),
    // Actions newer than the original set are offered only while every panel is connected to report them.
    menu: [{ group: 'navigation', options: [{ action: 'reload' }] },
      { group: 'screen', options: ['wake', ...(open.size === PANELS.length ? ['screensaver'] : [])].map(action => ({ action })) }],
  });
  // The list as embed.py panel_rows sends it: a session opening moves `connection` and `catalog`.
  const list = state => hass.push(PANELS.map(([id, title]) => ({
    ...row(id, state(id), title), catalog: open.has(id) ? 1 : 0,
    connection: { live_session: open.has(id), last_success: null, attempt: null },
  })));
  return { hass, open, list };
}

const texts = node => [node.textContent, ...node.children.flatMap(texts)].filter(Boolean);
const values = node => [node.value, ...node.children.flatMap(values)].filter(Boolean);

// What the owner reads in the three cards.
function shown($) {
  const wave = $('#gesture-rows').children.find(node => node.getAttribute('id') === 'gesture-wave');
  return {
    system: $('#system-differs-notifications_enabled').children.flatMap(texts),
    systemFollowing: $('#system-following').textContent,
    languages: $('#system-language').children.map(option => option.value),
    renderer: $('#renderer-differs-dashboard_theme').children.flatMap(texts),
    rendererFollowing: $('#renderer-following').textContent,
    gesture: wave.children.filter(node => node.getAttribute('class') === 'gesture-exceptions').flatMap(texts),
    screensaver: values(wave).includes('screensaver'),
  };
}

const CONNECTED = {
  system: ['Differs', 'Kitchen: Off. ', 'Reset'],
  systemFollowing: '✓ 2 panels use these settings.',
  languages: ['auto', 'en', 'de'],
  renderer: ['Differs', 'Kitchen: Dark. ', 'Reset'],
  rendererFollowing: '✓ 2 panels use these settings.',
  gesture: ['Differs', 'Kitchen: Off. ', 'Reset'],
  screensaver: true,
};

// `polled` is the state each panel's row has once its entry is loaded and before its session opens.
async function settingsAfterRestart(polled) {
  const { hass, open, list } = restartedHass();
  const { $ } = await mount(hass, false, '/all/settings');
  await tick();
  await list(() => polled);
  await tick();
  for (const [id] of PANELS) {
    open.add(id);
    await list(other => open.has(other) ? 'reachable' : polled);
    await tick();
  }
  await tick();
  return shown($);
}

test('control: panels that answered no poll are in the Settings cards once their sessions open', async () => {
  assert.deepEqual(await settingsAfterRestart('unreachable'), CONNECTED);
});

test('panels that answered a poll first are in the Settings cards once their sessions open', async () => {
  assert.deepEqual(await settingsAfterRestart('reachable'), CONNECTED);
});
