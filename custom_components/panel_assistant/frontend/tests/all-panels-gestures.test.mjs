import test from 'node:test';
import assert from 'node:assert/strict';
import { markup, tick, fakeHass, mount, leaveSettings } from './fixtures/sidebar-harness.mjs';
import { frontendMessages } from '../src/frontend-localization.mjs';
import { gestureKey } from '../src/gestures-card.mjs';

const M = frontendMessages('allPanels', 'en');
const EVIL = '<b>Goodnight</b> & bye';
const PANEL = '<i>Hall</i>';
const TRIGGERS = ['edge_top', 'edge_left', 'edge_right', 'two_left', 'two_right', 'two_up', 'two_down', 'two_double_tap',
  'hold_top_left', 'hold_top_right', 'hold_bottom_left', 'hold_bottom_right', 'wave'];
const DEFAULTS = Object.fromEntries(TRIGGERS.map(trigger => [trigger, { edge_top: 'reload', wave: 'wake' }[trigger] ?? 'none']));

// What Panel Assistant sends (gesture_actions.py): the fixed actions by group, targets with their names.
function gestures(bindings = {}, differs = {}) {
  const fixed = actions => actions.map(action => ({ action }));
  return {
    triggers: TRIGGERS, defaults: DEFAULTS, bindings: { ...DEFAULTS, ...bindings }, differs,
    menu: [
      { group: 'navigation', options: fixed(['back', 'next_view', 'previous_view', 'default_dashboard', 'reload', 'search']) },
      { group: 'dashboards', options: [{ action: 'dashboard:lovelace', name: 'Overview' }] },
      { group: 'screen', options: fixed(['wake', 'screen_off', 'screensaver', 'brightness_up', 'brightness_down']) },
      { group: 'panel', options: fixed(['navbar', 'settings', 'launcher', 'lock', 'guide']) },
      { group: 'cameras', options: [] },
      { group: 'assist', options: fixed(['assist', 'assist_stop']) },
      { group: 'scripts', options: [{ action: 'script:script.goodnight', name: EVIL, ha: true }] },
      { group: 'automations', options: [] },
      { group: 'area', options: [{ action: 'area:lights_off', ha: true }, { action: 'area:lights_on', ha: true }] },
      { group: 'home_assistant', options: [{ action: 'event', ha: true }] },
      { group: 'media', options: fixed(['play_pause']) },
    ],
  };
}

function settingsHass(view) {
  const hass = fakeHass();
  hass.handlers['panel_assistant/fleet_log_policy'] = () => ({
    policy: { destination: 'none', host: '', port: 514, app_level: 5, system_level: 0, also_home_assistant: false }, saved: [], panels: [],
  });
  hass.state = view;
  hass.handlers['panel_assistant/gestures'] = () => structuredClone(hass.state);
  return hass;
}

const rowIds = $ => $('#gesture-rows').children.map(row => row.getAttribute('id'));
const label = row => row.children[0];
const control = row => row.children[1].children[0];
const rowOf = ($, trigger) => $('#gesture-rows').children.find(row => row.getAttribute('id') === `gesture-${trigger}`);
const texts = node => [node.textContent, ...node.children.flatMap(texts)].filter(Boolean);
const sent = (hass, type) => hass.ws.filter(message => message.type === type);
// The panels that differ: a list under the row, beside the label and the menu rather than inside the label.
const exceptions = row => row.children.find(node => node.getAttribute('class') === 'gesture-exceptions');
// Add: choosing a gesture shows its drawing and an Add button under the menu; Add shows the gesture's row.
const preview = $ => rowOf($, 'add').children.find(node => node.getAttribute('class') === 'gesture-preview');
function addGesture($, trigger) {
  control(rowOf($, 'add')).fire('change', { target: { value: trigger } });
  preview($).children.at(-1).children.at(-1).fire('click');
}

test('the Gestures card lists the gestures that act, their menus, full names and the panels that differ', async () => {
  markup.length = 0;
  const hass = settingsHass(gestures({ two_down: 'script:script.goodnight' }, {
    wave: [{ entry_id: 'one', panel: PANEL, action: 'none' }],
    edge_right: [{ entry_id: 'two', panel: 'Office', action: 'dashboard:lovelace' }],
  }));
  const { $ } = await mount(hass, false, '/all/settings');
  await tick();
  assert.equal($('#gesture-card').hidden, false);
  assert.equal($('#gesture-card-title').textContent, M.gesturesCard);
  // Set gestures and those a panel differs on, even where All panels does nothing, in trigger order, then Add.
  assert.deepEqual(rowIds($), ['gesture-edge_top', 'gesture-edge_right', 'gesture-two_down', 'gesture-wave', 'gesture-add']);
  // No action of All panels' own: the menu asks for one, and Nothing is offered.
  const edgeRight = control(rowOf($, 'edge_right'));
  assert.equal(edgeRight.value, 'none');
  assert.deepEqual(edgeRight.children.slice(0, 2).map(choice => [choice.value, choice.textContent, Boolean(choice.disabled)]),
    [['none', M.gestureChoose, true], ['ignore', M.gestureNothing, false]]);
  // All panels does nothing there, so the row has nothing to remove; it is listed for the panel that differs.
  assert.ok(!label(rowOf($, 'edge_right')).children.some(node => node.getAttribute('class') === 'cfg-row-message gesture-remove'));
  assert.deepEqual(texts(exceptions(rowOf($, 'edge_right')).children[0]), ['Differs', 'Office: Open Overview. ', 'Reset']);

  const two = rowOf($, 'two_down');
  const menu = control(two);
  assert.equal(menu.getAttribute('class'), 'pkgsel');
  assert.equal(menu.value, 'script:script.goodnight');
  assert.deepEqual([menu.children[0].value, menu.children[0].textContent], ['ignore', M.gestureNothing]);
  // Empty groups are left out; Now playing is never offered.
  assert.deepEqual(menu.children.slice(1).map(group => group.getAttribute('label')),
    ['Navigation', 'Dashboards', 'Screen', 'Panel', 'Assist', 'Scripts', "This panel's area", 'Home Assistant', 'Media']);
  const values = menu.children.slice(1).flatMap(group => group.children.map(option => option.value));
  assert.ok(!values.includes('now_playing'));
  assert.equal(menu.children[6].children[0].textContent, `Run ${EVIL}`);
  // The label's last word keeps its help button; the description, the full choice and the Home Assistant note follow.
  const [head, ...below] = label(two).children;
  assert.equal(head.children[0].textContent, 'Two fingers, swipe ');
  assert.equal(head.children[1].textContent, 'down');
  assert.equal(head.children[1].children[0].getAttribute('class'), 'info-btn');
  assert.deepEqual(below.map(node => [node.getAttribute('class'), texts(node).join('')]), [
    ['fsum', M[gestureKey('Desc', 'two_down')]],
    ['gesture-full', `Run ${EVIL}`],
    ['fsum', M.gestureRunsInHa],
    ['cfg-row-message gesture-remove', M.gestureRemove],
  ]);
  // A short choice is not repeated under the label.
  assert.deepEqual(label(rowOf($, 'edge_top')).children.slice(1).map(node => node.getAttribute('class')), ['fsum', 'cfg-row-message gesture-remove']);

  // The panels that differ run under the row at the card's full width, never inside the label's column.
  const wave = rowOf($, 'wave');
  assert.deepEqual(wave.children.map(node => node.getAttribute('class')), ['flabel', 'fctl', 'gesture-exceptions']);
  assert.ok(!label(wave).children.some(node => node.getAttribute('class') === 'cfg-row-message'));
  const differs = exceptions(wave).children[0];
  assert.equal(differs.getAttribute('class'), 'cfg-row-message');
  assert.deepEqual(texts(differs), ['Differs', `${PANEL}: Off. `, 'Reset']);
  assert.equal(differs.children[0].getAttribute('class'), 'pill dot');
  assert.equal(control(rowOf($, 'wave')).value, 'wake');
  // A wave offers no Nothing: catching it to ignore it would be the same as leaving it.
  assert.equal(control(rowOf($, 'wave')).children[0].tagName, 'optgroup');
  assert.ok(!markup.some(html => html.includes(EVIL) || html.includes(PANEL)), 'Home Assistant and panel names never reach markup');

  // Add lists only the gestures not shown.
  const add = control(rowOf($, 'add'));
  assert.deepEqual(add.children.map(option => option.value), ['', ...TRIGGERS.filter(t => !['edge_top', 'edge_right', 'two_down', 'wave'].includes(t))]);
});

test('a choice saves on change, one request at a time, and Nothing keeps the row', async () => {
  const hass = settingsHass(gestures());
  const { $ } = await mount(hass, false, '/all/settings');
  await tick();
  const answers = [];
  hass.handlers['panel_assistant/gestures/set'] = message => new Promise(resolve => answers.push(() => {
    hass.state = { ...hass.state, bindings: { ...hass.state.bindings, [message.trigger]: message.action } };
    resolve(structuredClone(hass.state));
  }));

  // Adding a gesture shows its row asking for an action, and saves nothing yet.
  addGesture($, 'hold_top_left');
  assert.deepEqual(rowIds($), ['gesture-edge_top', 'gesture-hold_top_left', 'gesture-wave', 'gesture-add']);
  assert.equal(control(rowOf($, 'hold_top_left')).value, 'none');
  assert.equal(sent(hass, 'panel_assistant/gestures/set').length, 0);

  control(rowOf($, 'hold_top_left')).fire('change', { target: { value: 'area:lights_off' } });
  control(rowOf($, 'edge_top')).fire('change', { target: { value: 'ignore' } });
  await tick();
  // The second change waits for the first answer.
  assert.deepEqual(sent(hass, 'panel_assistant/gestures/set'), [{ type: 'panel_assistant/gestures/set', trigger: 'hold_top_left', action: 'area:lights_off' }]);
  assert.equal($('#gesture-result').textContent, M.saving);
  // Nothing catches the top edge and does nothing there: its row stays, with a note saying so.
  assert.deepEqual(rowIds($), ['gesture-edge_top', 'gesture-hold_top_left', 'gesture-wave', 'gesture-add']);
  answers.shift()();
  await tick();
  assert.deepEqual(sent(hass, 'panel_assistant/gestures/set').map(message => [message.trigger, message.action]),
    [['hold_top_left', 'area:lights_off'], ['edge_top', 'ignore']]);
  answers.shift()();
  await tick();
  assert.equal($('#gesture-result').textContent, M.gestureSaved);
  assert.deepEqual(rowIds($), ['gesture-edge_top', 'gesture-hold_top_left', 'gesture-wave', 'gesture-add']);
  assert.equal(control(rowOf($, 'hold_top_left')).value, 'area:lights_off');
  assert.equal(control(rowOf($, 'edge_top')).value, 'ignore');
  assert.ok(label(rowOf($, 'edge_top')).children.some(node => node.textContent === M.gestureIgnoreNote));

  // Panel Assistant says the map changed elsewhere: the card reads it again.
  const reads = sent(hass, 'panel_assistant/gestures').length;
  await hass.notice('gestures');
  assert.equal(sent(hass, 'panel_assistant/gestures').length, reads + 1);
});

test('a slow read that started before a save does not undo it', async () => {
  const hass = settingsHass(gestures());
  const { $ } = await mount(hass, false, '/all/settings');
  await tick();
  const before = structuredClone(hass.state);
  let finishRead;
  hass.handlers['panel_assistant/gestures'] = () => new Promise(resolve => { finishRead = () => resolve(before); });
  hass.handlers['panel_assistant/gestures/set'] = message => {
    hass.state = { ...hass.state, bindings: { ...hass.state.bindings, [message.trigger]: message.action } };
    return structuredClone(hass.state);
  };

  hass.notice('gestures');
  await tick();
  control(rowOf($, 'edge_top')).fire('change', { target: { value: 'back' } });
  await tick();
  finishRead();
  await tick();
  assert.equal(control(rowOf($, 'edge_top')).value, 'back');
  assert.equal($('#gesture-result').textContent, M.gestureSaved);
});

test('a gesture refused because a panel runs an older app says that panel needs an update', async () => {
  const hass = settingsHass(gestures());
  const { $ } = await mount(hass, false, '/all/settings');
  await tick();
  hass.handlers['panel_assistant/gestures/set'] = () => { throw Object.assign(Error('no'), { code: 'gesture_unavailable' }); };
  control(rowOf($, 'edge_top')).fire('change', { target: { value: 'back' } });
  await tick();
  assert.equal($('#gesture-result').textContent, M.gestureErrorOldApp);
});

test('Reset sends the panel back to the All panels value and a refusal says why', async () => {
  const hass = settingsHass(gestures({}, { wave: [{ entry_id: 'one', panel: PANEL, action: 'none' }] }));
  const { $ } = await mount(hass, false, '/all/settings');
  await tick();
  hass.handlers['panel_assistant/gestures/reset'] = () => { throw Object.assign(Error('no'), { code: 'panel_unavailable' }); };
  const reset = () => exceptions(rowOf($, 'wave')).children[0].children[2];
  reset().fire('click');
  await tick();
  assert.deepEqual(sent(hass, 'panel_assistant/gestures/reset'), [{ type: 'panel_assistant/gestures/reset', entry_id: 'one', trigger: 'wave' }]);
  assert.equal($('#gesture-result').textContent, M.gestureErrorPanel);
  assert.equal($('#gesture-result').getAttribute('data-kind'), 'error');

  hass.handlers['panel_assistant/gestures/reset'] = () => gestures();
  reset().fire('click');
  await tick();
  assert.equal($('#gesture-result').textContent, M.gestureResetDone);
  assert.deepEqual(rowIds($), ['gesture-edge_top', 'gesture-wave', 'gesture-add']);
  assert.equal(exceptions(rowOf($, 'wave')), undefined);
});

test('Remove hands a gesture back to the dashboard on every panel and takes its row away', async () => {
  const hass = settingsHass(gestures({ two_down: 'script:script.goodnight' }));
  const { $ } = await mount(hass, false, '/all/settings');
  await tick();
  hass.handlers['panel_assistant/gestures/set'] = message => {
    hass.state = { ...hass.state, bindings: { ...hass.state.bindings, [message.trigger]: message.action } };
    return structuredClone(hass.state);
  };
  // Remove sits in the row's status line, so the label and its menu keep one line.
  const line = label(rowOf($, 'two_down')).children.find(node => node.getAttribute('class') === 'cfg-row-message gesture-remove');
  const remove = line.children[0];
  assert.equal(remove.getAttribute('class'), 'linkbtn');
  assert.equal(remove.textContent, M.gestureRemove);
  assert.equal(remove.getAttribute('aria-label'), `Remove ${M[gestureKey('Trigger', 'two_down')]}`);
  remove.fire('click');
  // The row goes at once; the request is the plain set the menu sends, with nothing of the card's own.
  assert.deepEqual(rowIds($), ['gesture-edge_top', 'gesture-wave', 'gesture-add']);
  await tick();
  assert.deepEqual(sent(hass, 'panel_assistant/gestures/set'), [{ type: 'panel_assistant/gestures/set', trigger: 'two_down', action: 'none' }]);
  assert.equal($('#gesture-result').textContent, M.gestureRemoved);
  assert.ok(control(rowOf($, 'add')).children.some(option => option.value === 'two_down'));

  // A row just added and not yet given an action goes without a request that changes anything.
  addGesture($, 'hold_top_left');
  label(rowOf($, 'hold_top_left')).children.at(-1).children[0].fire('click');
  await tick();
  assert.deepEqual(rowIds($), ['gesture-edge_top', 'gesture-wave', 'gesture-add']);
});

test('choosing a gesture to add shows how it is done and an Add button, and saves nothing', async () => {
  const hass = settingsHass(gestures());
  const { $ } = await mount(hass, false, '/all/settings');
  await tick();
  assert.equal(preview($), undefined);
  control(rowOf($, 'add')).fire('change', { target: { value: 'two_up' } });
  const shown = preview($);
  const [drawing, text] = shown.children;
  assert.equal(drawing.tagName, 'svg');
  assert.equal(drawing.getAttribute('aria-label'), M[gestureKey('Trigger', 'two_up')]);
  // Two fingers, each moving up the screen.
  const fingers = drawing.children.filter(node => node.getAttribute('class') === 'gx-m-two_up');
  assert.equal(fingers.length, 2);
  assert.deepEqual(text.children.map(node => [node.tagName, node.textContent]),
    [['p', M[gestureKey('Desc', 'two_up')]], ['button', M.gestureAddButton]]);
  assert.equal(control(rowOf($, 'add')).value, 'two_up');
  assert.deepEqual(rowIds($), ['gesture-edge_top', 'gesture-wave', 'gesture-add']);

  // Choose… takes the preview away; nothing was sent either way.
  control(rowOf($, 'add')).fire('change', { target: { value: '' } });
  assert.equal(preview($), undefined);
  addGesture($, 'two_up');
  assert.deepEqual(rowIds($), ['gesture-edge_top', 'gesture-two_up', 'gesture-wave', 'gesture-add']);
  assert.equal(preview($), undefined);
  assert.equal(control(rowOf($, 'add')).value, '');
  await tick();
  assert.equal(sent(hass, 'panel_assistant/gestures/set').length, 0);
});

test("a gesture's help shows how it is done above its description", async () => {
  const hass = settingsHass(gestures());
  const { $ } = await mount(hass, false, '/all/settings');
  await tick();
  const [head] = label(rowOf($, 'edge_top')).children;
  head.children.at(-1).children[0].fire('click');
  const [drawing] = $('#gesture-help-drawing').children;
  assert.equal(drawing.tagName, 'svg');
  assert.equal(drawing.getAttribute('aria-label'), M[gestureKey('Trigger', 'edge_top')]);
  assert.ok(drawing.children.some(node => node.getAttribute('class') === 'gx-band'), 'the top edge is marked');
  assert.equal($('#gesture-help-text').textContent, M[gestureKey('Desc', 'edge_top')]);
});

test('the Descriptions switch hides every description on the Settings tab and is remembered', async () => {
  const hass = settingsHass(gestures());
  let remembered = null;
  const { $ } = await mount(hass, false, '/all/settings');
  await tick();
  assert.equal($('#label-all-desc').textContent, M.descriptions);
  assert.equal($('#all-desc').checked, true);
  assert.equal($('#all-settings-cards').getAttribute('class'), 'cards');
  assert.equal($('#desc-destination').getAttribute('class'), 'fsum');
  globalThis.localStorage = { getItem: () => remembered, setItem: (key, value) => { remembered = value; } };
  try {
    $('#all-desc').checked = false;
    $('#all-desc').fire('change');
    assert.equal($('#all-settings-cards').getAttribute('class'), 'cards cfg-nosum');
    // The Configure page's own stored view carries the choice, so both pages agree.
    assert.deepEqual(JSON.parse(remembered), { advanced: false, revealed: [], filter: '', descriptions: false });
  } finally {
    delete globalThis.localStorage;
  }
});

test('an older Panel Assistant without a gesture map keeps the card hidden', async () => {
  const hass = settingsHass(gestures());
  delete hass.handlers['panel_assistant/gestures'];
  const { $ } = await mount(hass, false, '/all/settings');
  await tick();
  assert.equal($('#gesture-card').hidden, true);
  assert.equal($('#log-card').hidden, false);
});

test('a saved action outside the panel menu stays readable but cannot be picked', async () => {
  const view = gestures({ edge_top: 'play_pause', two_up: 'camera:camera.door' });
  view.menu = [{ group: 'screen', options: [{ action: 'wake' }] }];
  const hass = settingsHass(view);
  const { $ } = await mount(hass, false, '/all/settings');
  await tick();
  for (const [trigger, title] of [['edge_top', M.gestureActionPlayPause], ['two_up', 'camera.door']]) {
    const menu = control(rowOf($, trigger));
    const options = menu.children.flatMap(node => node.tagName === 'optgroup' ? node.children : [node]);
    assert.equal(options.find(item => item.value === menu.value)?.textContent, title);
    assert.deepEqual(options.filter(item => !item.disabled).map(item => item.value), ['ignore', 'wake']);
  }
  assert.equal(sent(hass, 'panel_assistant/gestures/set').length, 0);
});

test('a refused gesture Reset is not still shown on the next visit', async () => {
  const hass = settingsHass(gestures({}, { wave: [{ entry_id: 'one', panel: PANEL, action: 'none' }] }));
  const { $ } = await mount(hass, false, '/all/settings'); await tick();
  hass.handlers['panel_assistant/gestures/reset'] = () => { throw Object.assign(Error('no'), { code: 'panel_unavailable' }); };
  exceptions(rowOf($, 'wave')).children[0].children[2].fire('click'); await tick();
  assert.equal($('#gesture-result').textContent, M.gestureErrorPanel);
  await leaveSettings($);
  assert.equal($('#row-gesture-result').hidden, true);
});

test('when no shared actions are available the card names the panels that need an update', async () => {
  const view = gestures();
  for (const group of view.menu) group.options = [];
  const hass = settingsHass({ ...view, older: [PANEL, 'Porch'] });
  const { $ } = await mount(hass, false, '/all/settings');
  await tick();
  addGesture($, 'two_up');
  const menu = control(rowOf($, 'two_up'));
  assert.deepEqual(menu.children.filter(option => !option.disabled).map(option => option.textContent), [M.gestureNothing]);
  assert.equal($('#gesture-older').textContent, `${PANEL}, Porch need an app update to follow these settings.`);
  assert.equal($('#gesture-older').hidden, false);

  hass.state = gestures();
  await leaveSettings($);
  assert.equal($('#gesture-older').hidden, true);
});
