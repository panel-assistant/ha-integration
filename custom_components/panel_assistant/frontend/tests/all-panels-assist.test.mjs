import test from 'node:test';
import assert from 'node:assert/strict';
import { markup, tick, fakeHass, mount } from './fixtures/sidebar-harness.mjs';

const KEY = 'voice_thinking_sound';
const view = (overrides = {}) => ({
  seeded: true, keys: [KEY], values: { [KEY]: true }, defaults: { [KEY]: true }, differs: {}, following: 2, pending: [], read: 2,
  older: [], panels: 2, ...overrides,
});

function assistHass(state) {
  const hass = fakeHass({});
  hass.handlers['panel_assistant/fleet_log_policy'] = () => ({
    policy: { destination: 'none', host: '', port: 514, app_level: 5, system_level: 0, also_home_assistant: false }, saved: [], panels: [],
  });
  hass.state = state;
  hass.handlers['panel_assistant/assist'] = () => structuredClone(hass.state);
  return hass;
}

async function settings(state) {
  markup.length = 0;
  globalThis.localStorage = { getItem: () => JSON.stringify({ advanced: false, descriptions: true, revealed: [], filter: '' }), setItem: () => {} };
  const hass = assistHass(state);
  const { $ } = await mount(hass, false, '/all/settings');
  await tick();
  return { hass, $ };
}

test('the thinking sound switch sets every panel, and a panel that differs can be reset', async () => {
  try {
    const { hass, $ } = await settings(view({ differs: { [KEY]: [{ entry_id: 'one', panel: 'Hall', value: false }] }, older: ['Shed'] }));
    assert.equal($('#assist-card').hidden, false);
    assert.equal($('#label-assist-thinking').textContent, 'Thinking sound');
    assert.equal($('#assist-thinking').checked, true);
    assert.equal($('#assist-status').hidden, false);
    const [line] = $(`#assist-differs-${KEY}`).children;
    assert.equal(line.children[1].textContent, 'Hall: Off. ');

    hass.handlers['panel_assistant/assist/reset'] = () => view();
    line.children[2].fire('click');
    await tick();
    assert.deepEqual(hass.ws.filter(message => message.type === 'panel_assistant/assist/reset'),
      [{ type: 'panel_assistant/assist/reset', entry_id: 'one', key: KEY }]);
    assert.equal($('#assist-status').hidden, true);

    hass.handlers['panel_assistant/assist/set'] = () => view({ values: { [KEY]: false } });
    $('#assist-thinking').checked = false;
    $('#assist-thinking').fire('change');
    await tick();
    assert.deepEqual(hass.ws.filter(message => message.type === 'panel_assistant/assist/set'),
      [{ type: 'panel_assistant/assist/set', key: KEY, value: false }]);
    assert.equal($('#assist-thinking').checked, false);
  } finally {
    delete globalThis.localStorage;
  }
});

test('an older Panel Assistant, or no panel that follows, shows no switch', async () => {
  try {
    for (const state of [undefined, view({ panels: 0, following: 0, read: 0 })]) {
      const { $ } = await settings(state);
      assert.equal($('#assist-card').hidden, true);
    }
  } finally {
    delete globalThis.localStorage;
  }
});
