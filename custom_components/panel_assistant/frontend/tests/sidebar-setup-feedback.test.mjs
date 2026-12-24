import test from 'node:test';
import assert from 'node:assert/strict';
import { fakeHass, mount, row, SIDEBAR_MESSAGES, store, tick } from './fixtures/sidebar-harness.mjs';

const repo = 'https://github.com/panel-assistant/ha-integration';
const discussion = repo + '/discussions/new?category=general&title=My+setup&body=TPA10+1.2.3+4.5.6';
const report = repo + '/issues/new?template=owner_hardware_report.md&title=TPA10';
const panel = row('one', 'reachable', 'Private kitchen');
const eligible = { ...panel, setup_feedback: { discussion, report } };

function owner(panels, data = new Map()) {
  const hass = fakeHass({ panels });
  hass.handlers['frontend/get_user_data'] = ({ key }) => ({ value: data.get(key) ?? null });
  hass.handlers['frontend/set_user_data'] = ({ key, value }) => data.set(key, value);
  return hass;
}

test('the sidebar offers feedback only while setup is eligible', async () => {
  store.clear();
  const hass = owner([panel]);
  const { $ } = await mount(hass);
  assert.equal($('#setup-feedback').hidden, true);
  await hass.push([eligible]);
  assert.equal($('#setup-title').textContent, SIDEBAR_MESSAGES.setupQuestion);
  assert.equal($('#setup-feedback').hidden, false);
  for (const [id, label, url] of [
    ['#setup-share', 'Share your setup', discussion],
    ['#setup-report', 'Something went wrong', report],
  ]) {
    assert.equal($(id).textContent, label);
    assert.equal($(id).getAttribute('href'), url);
    assert.equal($(id).getAttribute('target'), '_blank');
  }
  assert.equal($('#setup-dismiss').textContent, 'Dismiss');
  await hass.push([panel]);
  assert.equal($('#setup-feedback').hidden, true);
});

for (const action of ['share', 'report', 'dismiss']) {
  test(`${action} retires setup feedback across panel updates and browsers for this owner`, async () => {
    store.clear();
    const data = new Map();
    const hass = owner([eligible], data);
    const { $, panel: sidebar } = await mount(hass);
    assert.equal($('#setup-feedback').hidden, false);
    $('#setup-' + action).fire('click');
    await tick();
    assert.equal($('#setup-feedback').hidden, true);
    assert.equal(data.get('panel_assistant_setup_feedback'), true);
    await hass.push([eligible, row('two')]);
    assert.equal($('#setup-feedback').hidden, true);
    sidebar.disconnectedCallback();
    store.clear();
    const next = await mount(owner([eligible], data));
    assert.equal(next.$('#setup-feedback').hidden, true);
  });
}

test('a late owner preference cannot show a card for a panel that disappeared', async () => {
  store.clear();
  const hass = owner([eligible]);
  let answer;
  hass.handlers['frontend/get_user_data'] = () => new Promise(resolve => { answer = resolve; });
  const { $ } = await mount(hass);
  assert.equal($('#setup-feedback').hidden, true);
  await hass.push([]);
  answer({ value: null });
  await tick();
  assert.equal($('#setup-feedback').hidden, true);
});

test('an owner preference lost with the connection is asked for once more after the reconnect', async () => {
  store.clear();
  const hass = owner([eligible]);
  const asked = () => hass.ws.filter(message => message.type === 'frontend/get_user_data').length;
  const answer = hass.handlers['frontend/get_user_data'];
  // Home Assistant's connection refuses every pending request when it drops.
  let drop;
  hass.handlers['frontend/get_user_data'] = () => new Promise((_, reject) => { drop = () => reject(Error('Connection lost')); });
  const { $ } = await mount(hass);
  drop(); await tick();
  await hass.push();
  assert.equal(asked(), 1, 'a refused read is not repeated on every redraw');
  assert.equal($('#setup-feedback').hidden, true);
  hass.handlers['frontend/get_user_data'] = answer;
  hass.connection.listeners.get('ready')(); await tick();
  assert.equal($('#setup-feedback').hidden, false);
  $('#setup-dismiss').fire('click'); await tick();
  hass.connection.listeners.get('ready')(); await tick();
  assert.equal($('#setup-feedback').hidden, true);
  assert.equal(asked(), 2, 'a known choice is not asked for again');
});

test('a failed preference write stays dismissed on this browser for this owner only', async () => {
  store.clear();
  const hass = owner([eligible]);
  hass.handlers['frontend/set_user_data'] = () => { throw Error('disconnected'); };
  const { $ } = await mount(hass);
  $('#setup-dismiss').fire('click');
  await tick();
  assert.equal((await mount(owner([eligible]))).$('#setup-feedback').hidden, true);
  const another = owner([eligible]);
  another.user.id = 'different';
  assert.equal((await mount(another)).$('#setup-feedback').hidden, false);
});
