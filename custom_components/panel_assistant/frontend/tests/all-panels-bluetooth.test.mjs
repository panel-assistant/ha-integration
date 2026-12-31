import test from 'node:test';
import assert from 'node:assert/strict';
import { markup, tick, fakeHass, mount } from './fixtures/sidebar-harness.mjs';
import { frontendMessages } from '../src/frontend-localization.mjs';

const M = frontendMessages('allPanels', 'en');
const EVIL = '<b>Kitchen</b> & co';
const HALL = '<i>Hall</i>';

// What Panel Assistant sends (central_settings.py async_view for bluetooth_settings.BLUETOOTH).
function bluetooth(overrides = {}) {
  return {
    seeded: true, keys: ['bluetooth_proxy'], values: { bluetooth_proxy: false }, defaults: { bluetooth_proxy: false },
    differs: {}, following: 3, pending: [], read: 3, older: [], panels: 4, capable: 3, waiting: [], ...overrides,
  };
}

function settingsHass(view) {
  const hass = fakeHass({});
  hass.handlers['panel_assistant/fleet_log_policy'] = () => ({
    policy: { destination: 'none', host: '', port: 514, app_level: 5, system_level: 0, also_home_assistant: false }, saved: [], panels: [],
  });
  hass.state = view;
  hass.handlers['panel_assistant/bluetooth'] = () => structuredClone(hass.state);
  return hass;
}

const sent = (hass, type) => hass.ws.filter(message => message.type === type);
const waiting = $ => $('#bluetooth-waiting').children.map(line => line.textContent);

test('one switch turns the Bluetooth proxy on for every panel, and Reset drops a panel\'s own choice', async () => {
  const hass = settingsHass(bluetooth({ differs: { bluetooth_proxy: [{ entry_id: 'one', panel: HALL, value: true }] } }));
  const { $ } = await mount(hass, false, '/all/settings');
  await tick();
  assert.equal($('#bluetooth-card').hidden, false);
  assert.equal($('#bluetooth-proxy').checked, false);
  assert.equal($('#bluetooth-capable-note').textContent, 'Applies to 3 panels with Bluetooth.');
  assert.equal($('#bluetooth-more').hidden, true, 'nothing is behind a reveal');
  const [own] = $('#bluetooth-differs-bluetooth_proxy').children;
  assert.equal(own.children[1].textContent, `${HALL}: On. `);

  hass.handlers['panel_assistant/bluetooth/set'] = message => {
    hass.state = bluetooth({ values: { [message.key]: message.value } });
    return structuredClone(hass.state);
  };
  $('#bluetooth-proxy').checked = true;
  $('#bluetooth-proxy').fire('change');
  await tick();
  assert.deepEqual(sent(hass, 'panel_assistant/bluetooth/set'),
    [{ type: 'panel_assistant/bluetooth/set', key: 'bluetooth_proxy', value: true }]);
  assert.equal($('#bluetooth-result').textContent, M.rendererSaved);
  assert.equal($('#bluetooth-proxy').checked, true);

  hass.handlers['panel_assistant/bluetooth/reset'] = () => { throw Object.assign(Error('no'), { code: 'bluetooth_reset_refused' }); };
  own.children[2].fire('click');
  await tick();
  assert.deepEqual(sent(hass, 'panel_assistant/bluetooth/reset'),
    [{ type: 'panel_assistant/bluetooth/reset', entry_id: 'one', key: 'bluetooth_proxy' }]);
  assert.equal($('#bluetooth-result').textContent, M.rendererErrorRefused);
});

test('the card names the panels that are on but not listening, one line for each reason', async () => {
  markup.length = 0;
  const hass = settingsHass(bluetooth({
    values: { bluetooth_proxy: true },
    waiting: [
      { panel: EVIL, status: 'permission_needed' }, { panel: 'Office', status: 'bluetooth_off' }, { panel: HALL, status: 'permission_needed' },
      { panel: 'Attic', status: 'something newer' },
    ],
  }));
  const { $ } = await mount(hass, false, '/all/settings');
  await tick();
  assert.deepEqual(waiting($), [
    `Not listening: ${EVIL}, ${HALL}. On the panel, open Panel Assistant and tap Bluetooth permissions. While Lock Android to dashboard is on, turn that off first.`,
    'Not listening: Office. Turn on Bluetooth in Android\'s settings on the panel.',
  ]);
  assert.ok(!markup.some(html => html.includes(EVIL) || html.includes(HALL)), 'panel names never reach markup');

  // A panel's owner allowed it: Panel Assistant says so, and the open card reads again.
  hass.state = bluetooth({ values: { bluetooth_proxy: true } });
  await hass.notice('bluetooth');
  await tick();
  assert.deepEqual(waiting($), []);
});

test('the card is hidden on a Panel Assistant without the switch', async () => {
  const hass = settingsHass(bluetooth());
  delete hass.handlers['panel_assistant/bluetooth'];
  const { $ } = await mount(hass, false, '/all/settings');
  await tick();
  assert.equal($('#bluetooth-card').hidden, true);
});
