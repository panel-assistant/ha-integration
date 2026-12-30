import test from 'node:test';
import assert from 'node:assert/strict';
import { markup, pushed, tick, row, fakeHass, mount, timeouts } from './fixtures/sidebar-harness.mjs';
import { FRONTEND_TRANSLATIONS } from '../src/translations/index.mjs';
import { frontendMessages } from '../src/frontend-localization.mjs';
import { duration, reading } from '../src/overview.mjs';

const M = frontendMessages('overview', 'en');
const EVIL = '<b>Kitchen</b>';

const all = (element, found = []) => { for (const child of element.children ?? []) { found.push(child); all(child, found); } return found; };
const text = element => [element.textContent, ...(element.children ?? []).map(text)].join('');
const byControl = (card, kind) => all(card).find(element => element.tagName === 'button' && element.getAttribute('data-control') === kind);
const cardFor = ($, entryId) => $('#ov-grid').children.find(card => card.getAttribute('data-entry') === entryId);
const overviewSubs = subs => subs.filter(sub => sub.message.type === 'panel_assistant/overview');

function card(entry_id, changes = {}) {
  return {
    entry_id, title: entry_id, state: 'online', status: 'online', area: 'Kitchen', model: 'Sonoff NSPanel 86',
    version: '1.1.0-rc1', version_code: 2852, update: { available: false, installed: '1.1.0-rc1', latest: '1.1.0-rc1' },
    address: '192.0.2.10', last_seen: null,
    readings: {
      diag_cpu: { value: 22.4, unit: '%' }, diag_memory: { value: 64, unit: '%' }, diag_soc_temp: { value: 57, unit: '°C' },
      diag_wifi_rssi: { value: -58, unit: 'dBm' }, diag_boot: { value: '2026-11-20T10:00:00Z', unit: null }, diag_ip: null,
    },
    screen: { on: true, brightness: 255 },
    controls: ['screen', 'reload', 'dashboard', 'identify', 'back', 'reboot'],
    preview: true, issues: [],
    ...changes,
  };
}

async function open(hass = fakeHass({ panels: [row('one'), row('two')] })) {
  hass.handlers['panel_assistant/overview/command'] = message => { hass.commands = [...(hass.commands ?? []), message]; return null; };
  const mounted = await mount(hass, false, '/all');
  await tick();
  const [sub] = overviewSubs(mounted.subs);
  return { ...mounted, hass, sub };
}

test('All panels opens at the Overview, which subscribes only while shown', async () => {
  const { $, subs, sub } = await open();
  assert.equal($('#tab-overview').getAttribute('class'), 'active');
  assert.equal($('#tab-overview').textContent, frontendMessages('allPanels', 'en').tabOverview);
  assert.equal($('#all-overview').hidden, false);
  assert.equal($('#all-settings').hidden, true);
  assert.deepEqual([sub.message, sub.options], [{ type: 'panel_assistant/overview' }, { resubscribe: false }]);
  $('#tab-settings').fire('click', { button: 0, preventDefault() {} });
  await tick();
  assert.equal(sub.unsubscribed, 1, 'another tab ends the subscription');
  assert.equal($('#all-overview').hidden, true);
  $('#tab-overview').fire('click', { button: 0, preventDefault() {} });
  await tick();
  assert.equal(overviewSubs(subs).length, 2, 'coming back subscribes again');
});

test('an Overview Home Assistant refuses says the panels could not be listed', async () => {
  const hass = fakeHass({ panels: [row('one')] });
  const subscribe = hass.connection.subscribeMessage;
  hass.connection.subscribeMessage = function (callback, message, options) {
    return message.type === 'panel_assistant/overview' ? Promise.reject(Error('refused')) : subscribe.call(this, callback, message, options);
  };
  const { $ } = await mount(hass, false, '/all');
  await tick(); await tick();
  assert.deepEqual([$('#ov-empty').hidden, $('#ov-empty').textContent], [false, M.loadFailed]);
});

test('a card shows the panel\'s facts as text, and a fact opens the panel\'s own pages', async () => {
  markup.length = 0;
  const { $, sub } = await open();
  sub.callback({ panels: [card('one', { title: EVIL, update: { available: true, installed: '1.1.0-rc1', latest: '1.1.0-rc2' } }), card('two', { state: 'offline', status: 'connected', last_seen: new Date(Date.now() - 2 * 3600e3 - 14 * 60e3).toISOString() })] });
  const one = cardFor($, 'one');
  const two = cardFor($, 'two');
  assert.ok(text(one).includes(EVIL), 'the title is shown as text');
  assert.ok(!markup.some(html => html.includes(EVIL)), 'panel text never reaches markup');
  assert.ok(text(one).includes('1.1.0-rc1 · 2852'));
  assert.ok(text(one).includes('update 1.1.0-rc2'));
  assert.ok(text(one).includes('Kitchen · Sonoff NSPanel 86'));
  assert.ok(text(one).includes('22%') && text(one).includes('57°C') && text(one).includes('-58dBm'), 'a reading and its unit');
  assert.ok(text(one).includes(M.statusOnline));
  assert.ok(text(two).includes(M.statusOffline) && text(two).includes('2 h 14 min ago'));
  assert.equal($('#ov-summary').children.map(part => part.textContent).join('|'), '2 panels|1 online|1 offline');

  const facts = all(one).filter(element => element.tagName === 'a' && element.getAttribute('href') === '/panel-assistant/one');
  assert.ok(facts.length >= 8, 'the name, every fact row and every reading open the panel');
  const before = pushed.length;
  let prevented = false;
  facts[1].fire('click', { button: 0, preventDefault() { prevented = true; } });
  assert.equal(prevented, true);
  assert.deepEqual(pushed.at(-1).slice(2), ['/panel-assistant/one']);
  facts[1].fire('click', { button: 0, ctrlKey: true, preventDefault() { assert.fail('a modified click is the browser\'s'); } });
  assert.equal(pushed.length, before + 1);
});

test('a card shows only the controls its panel describes, and none while it is away', async () => {
  const { $, sub } = await open();
  sub.callback({ panels: [card('one', { controls: ['reload', 'reboot'] }), card('two', { state: 'offline', controls: [], preview: false })] });
  const one = cardFor($, 'one');
  assert.deepEqual(one.children.at(-1).children[1].children.map(button => button.getAttribute('data-control')), ['view', 'reboot'], 'Reload is not a card button of its own');
  assert.equal(one.children.at(-1).children[0].hidden, true, 'no screen channel, no screen row');
  const two = cardFor($, 'two');
  assert.equal(two.children.at(-1).children[1].children.length, 0);
  assert.equal(two.children.at(-1).children[2].textContent, M.whyOffline);
  sub.callback({ panels: [card('one', { controls: [], preview: false })] });
  assert.equal(cardFor($, 'one').children.at(-1).children[2].textContent, M.whyNoSession, 'online by its polls, but no session for controls');
  sub.callback({ panels: [card('one', { state: 'not_loaded', controls: [], preview: false })] });
  assert.equal(cardFor($, 'one').children.at(-1).children[2].textContent, M.whyNotLoaded);
  assert.ok(text(two).includes('—'), 'live readings are not shown for an offline panel');
});

test('a connected panel that cannot show its screen keeps its other controls', async () => {
  const { $, sub } = await open();
  sub.callback({ panels: [card('one', { controls: ['screen', 'reboot'], preview: false })] });
  const [screen, buttons, why] = cardFor($, 'one').children.at(-1).children;
  assert.equal(screen.hidden, false);
  assert.deepEqual(buttons.children.map(button => button.getAttribute('data-control')), ['reboot']);
  assert.equal(why.hidden, true);
});

test('a button sends its command, says it ran, and says plainly when it failed', async () => {
  const { $, sub, hass } = await open();
  sub.callback({ panels: [card('one')] });
  const reload = byControl(cardFor($, 'one'), 'dashboard');
  const said = () => all(cardFor($, 'one')).find(element => element.getAttribute('class') === 'ov-live').textContent;
  assert.equal(reload.getAttribute('title'), M.dashboardTitle, 'the one Dashboard button says it shows or reloads');
  reload.fire('click');
  // The button keeps its word (and so its width); its look and the card's live status say what is happening.
  assert.equal(reload.textContent, M.dashboard);
  assert.equal(reload.getAttribute('class'), 'pbtn busy');
  assert.equal(said(), M.sending);
  assert.equal(reload.disabled, true);
  assert.equal(reload.getAttribute('aria-busy'), 'true');
  await tick();
  // The panel decides: it brings its dashboard forward, or reloads it when it is already in front.
  assert.deepEqual(hass.commands.at(-1), { type: 'panel_assistant/overview/command', entry_id: 'one', channel: 'dashboard_or_reload' });
  assert.equal(reload.getAttribute('class'), 'pbtn done');
  assert.equal(said(), M.sentShort);
  // A push while the button reports its result keeps the result.
  sub.callback({ panels: [card('one', { readings: { ...card('one').readings, diag_cpu: { value: 40, unit: '%' } } })] });
  assert.equal(reload.getAttribute('class'), 'pbtn done');
  timeouts.filter(handle => !handle.cleared).forEach(handle => { handle.cleared = true; handle.fn(); });
  assert.equal(reload.getAttribute('class'), 'pbtn');
  assert.equal(said(), '');

  hass.handlers['panel_assistant/overview/command'] = () => { throw Object.assign(Error('no'), { code: 'panel_unavailable' }); };
  const show = byControl(cardFor($, 'one'), 'identify');
  show.fire('click');
  await tick();
  assert.equal(show.getAttribute('class'), 'pbtn fail');
  assert.ok(text(cardFor($, 'one')).includes(M.failed.replace('{panel}', 'one')));
});

test('Identify looks busy for the whole run on the panel, not only until it is applied', async () => {
  const { $, sub, hass } = await open();
  sub.callback({ panels: [card('one')] });
  const identify = byControl(cardFor($, 'one'), 'identify');
  identify.fire('click');
  await tick();
  assert.deepEqual(hass.commands.at(-1), { type: 'panel_assistant/overview/command', entry_id: 'one', channel: 'identify' });
  assert.equal(identify.getAttribute('class'), 'pbtn busy');
  assert.equal(identify.disabled, false, 'a press during the run restarts it on the panel');
  const run = timeouts.find(handle => handle.ms === 10000 && !handle.cleared);
  assert.ok(run, 'it stays busy for the panel\'s 10 s');
  run.cleared = true; run.fn();
  assert.equal(identify.getAttribute('class'), 'pbtn');
});

test('Reboot asks on the card first, and the confirmation lapses by itself', async () => {
  const { $, sub, hass } = await open();
  sub.callback({ panels: [card('one')] });
  const reboot = byControl(cardFor($, 'one'), 'reboot');
  reboot.fire('click');
  await tick();
  assert.equal(hass.commands, undefined, 'the first press only asks');
  assert.equal(reboot.textContent, M.rebootNow);
  const buttons = cardFor($, 'one').children.at(-1).children[1].children;
  assert.deepEqual(buttons.map(button => button.textContent), [M.dashboard, M.identify, M.cancel, M.rebootNow], 'Cancel stands where View and control was');
  const lapse = timeouts.find(handle => handle.ms === 6000 && !handle.cleared);
  lapse.cleared = true; lapse.fn();
  assert.equal(reboot.textContent, M.reboot);
  reboot.fire('click'); reboot.fire('click');
  await tick();
  assert.deepEqual(hass.commands.map(message => message.channel), ['reboot']);
});

test('the screen switch and slider send the screen light\'s value and hold it until the panel reports it', async () => {
  const { $, sub, hass } = await open();
  sub.callback({ panels: [card('one', { screen: { on: true, brightness: 128 } })] });
  const screenRow = cardFor($, 'one').children.at(-1).children[0];
  const [, sw, range, pct] = screenRow.children;
  const toggle = sw.children[0];
  assert.equal(toggle.checked, true);
  assert.equal(range.value, '50');
  assert.equal(pct.textContent, '50%');
  range.value = '80';
  range.fire('input', { target: range });
  sub.callback({ panels: [card('one', { screen: { on: true, brightness: 128 } })] });
  assert.equal(range.value, '80', 'a push during a drag leaves the slider where it is held');
  assert.equal(pct.textContent, '80%');
  range.fire('change', { target: { value: '80' } });
  await tick();
  assert.deepEqual(hass.commands.at(-1), { type: 'panel_assistant/overview/command', entry_id: 'one', channel: 'screen', value: { on: true, brightness: 204 } });
  sub.callback({ panels: [card('one', { screen: { on: true, brightness: 128 } })] });
  assert.equal(range.value, '80', 'the sent position is held until the panel reports it');
  sub.callback({ panels: [card('one', { screen: { on: true, brightness: 204 } })] });
  assert.equal(range.value, '80');
  toggle.fire('change', { target: { checked: false } });
  await tick();
  assert.deepEqual(hass.commands.at(-1).value, { on: false });
});

test('a screen that can only dim says so when it refuses to switch off, and other failures stay generic', async () => {
  const { $, sub, hass } = await open();
  sub.callback({ panels: [card('one', { screen: { on: true, brightness: 128 } })] });
  const toggle = () => cardFor($, 'one').children.at(-1).children[0].children[1].children[0];
  hass.handlers['panel_assistant/overview/command'] = () => { throw Object.assign(Error('no'), { code: 'hardware_unavailable' }); };
  toggle().checked = false;
  toggle().fire('change', { target: { checked: false } });
  await tick();
  assert.ok(text(cardFor($, 'one')).includes('one kept its screen on. It may only be able to dim it, or something on the panel is keeping it on for now.'));
  assert.equal(toggle().checked, true, 'the card shows the panel still on');
  hass.handlers['panel_assistant/overview/command'] = () => { throw Object.assign(Error('no'), { code: 'panel_unavailable' }); };
  toggle().fire('change', { target: { checked: false } });
  await tick();
  assert.ok(text(cardFor($, 'one')).includes(M.failed.replace('{panel}', 'one')));
});

test('a screen change refused while View and control is open says why in the dialog and shows the panel still on', async () => {
  const { $, sub, hass } = await open();
  hass.handlers['panel_assistant/overview/screen'] = () => ({ type: 'image/png', data: 'PNG' });
  sub.callback({ panels: [card('one', { screen: { on: true, brightness: 128 } })] });
  byControl(cardFor($, 'one'), 'view').fire('click');
  await tick(); await tick();
  hass.handlers['panel_assistant/overview/command'] = () => { throw Object.assign(Error('no'), { code: 'hardware_unavailable' }); };
  $('#ov-screen').checked = false;
  $('#ov-screen').fire('change', { target: { checked: false } });
  await tick();
  assert.equal($('#ov-shot-status').textContent, 'one kept its screen on. It may only be able to dim it, or something on the panel is keeping it on for now.');
  assert.equal($('#ov-screen').checked, true);
  hass.handlers['panel_assistant/overview/command'] = () => null;
  const toggle = cardFor($, 'one').children.at(-1).children[0].children[1].children[0];
  toggle.fire('change', { target: { checked: false } });
  await tick();
  assert.equal($('#ov-shot-status').textContent, '');
  assert.equal($('#ov-screen').disabled, true);
  sub.callback({ panels: [card('one')] });
  assert.equal(toggle.disabled, true);
  assert.equal(toggle.getAttribute('aria-busy'), 'true');
  assert.equal(toggle.checked, false);
  sub.callback({ panels: [card('one', { screen: { on: false } })] });
  await tick();
  assert.equal(toggle.disabled, false);
  assert.equal($('#ov-screen').disabled, false);
  assert.equal(toggle.checked, false);
});

test('returning from Settings reconciles a screen change that timed out while hidden', async () => {
  const { $, subs, sub } = await open();
  sub.callback({ panels: [card('one')] });
  const toggle = cardFor($, 'one').children.at(-1).children[0].children[1].children[0];
  toggle.fire('change', { target: { checked: false } });
  $('#tab-settings').fire('click', { button: 0, preventDefault() {} });
  await tick();
  timeouts.filter(handle => !handle.cleared).forEach(handle => { handle.cleared = true; handle.fn(); });
  await tick();
  $('#tab-overview').fire('click', { button: 0, preventDefault() {} });
  await tick();
  overviewSubs(subs).at(-1).callback({ panels: [card('one', { screen: { on: false } })] });
  assert.equal(toggle.checked, false);
  assert.equal(toggle.disabled, false);
  assert.ok(!text(cardFor($, 'one')).includes(M.failed.replace('{panel}', 'one')));
});

test('Dashboard settling cannot erase a newer Screen failure before its late report', async () => {
  const { $, sub, hass } = await open();
  hass.handlers['panel_assistant/overview/screen'] = () => ({ type: 'image/png', data: 'AA==' });
  sub.callback({ panels: [card('one')] });
  byControl(cardFor($, 'one'), 'view').fire('click');
  await tick();
  const start = timeouts.length;
  const fireTimer = async ms => {
    const timer = timeouts.slice(start).find(item => item.ms === ms && !item.cleared);
    timer.cleared = true;
    timer.fn();
    await tick();
  };
  $('#ov-screen').fire('change', { target: { checked: false } });
  $('#ov-home').fire('click');
  await tick();
  await fireTimer(700); // Dashboard refresh
  await fireTimer(31000); // Screen report deadline
  const failure = $('#ov-shot-status').textContent;
  assert.ok(failure.includes(M.failed.replace('{panel}', 'one')));
  await fireTimer(2200); // Dashboard settles
  assert.ok(text(cardFor($, 'one')).includes(failure));
  sub.callback({ panels: [card('one', { screen: { on: false } })] });
  assert.equal($('#ov-screen').checked, false);
  assert.equal($('#ov-shot-status').textContent, '');
  assert.ok(!text(cardFor($, 'one')).includes(failure));
});

test('a missing screen report releases the switch and restores the last reported state', async () => {
  const { $, sub, hass } = await open();
  sub.callback({ panels: [card('one')] });
  const toggle = cardFor($, 'one').children.at(-1).children[0].children[1].children[0];
  toggle.fire('change', { target: { checked: false } });
  toggle.fire('change', { target: { checked: true } });
  await tick();
  assert.equal(hass.commands.length, 1);
  timeouts.filter(handle => !handle.cleared).forEach(handle => { handle.cleared = true; handle.fn(); });
  await tick();
  assert.equal(toggle.checked, true);
  assert.equal(toggle.disabled, false);
  assert.ok(text(cardFor($, 'one')).includes(M.failed.replace('{panel}', 'one')));
});

test('an open Repair reads as attention with its own title and a link to Repairs', async () => {
  const hass = fakeHass({ panels: [row('one')] });
  hass.localize = () => '';
  hass.loadBackendTranslation = () => Promise.resolve();
  const { $, sub, panel } = await open(hass);
  sub.callback({ panels: [card('one', { status: 'not_signed_in', issues: [
    { issue_id: 'not_signed_in_one', translation_key: 'panel_not_signed_in', placeholders: { panel: 'one' }, severity: 'error' },
    { issue_id: 'x_one', translation_key: 'unknown', placeholders: {}, severity: 'warning' },
  ] })] });
  assert.ok(text(cardFor($, 'one')).includes(M.repairOpen), 'until Home Assistant has the Repairs text');
  // Home Assistant hands down a new hass once its translations are loaded.
  panel.hass = { ...hass, localize: (key, values) => key === 'component.panel_assistant.issues.panel_not_signed_in.title' ? `Sign ${values.panel} in` : '' };
  const one = cardFor($, 'one');
  assert.ok(text(one).includes(M.statusAttention));
  assert.ok(text(one).includes('Sign one in (+1 more)'));
  assert.ok(all(one).some(element => element.tagName === 'a' && element.getAttribute('href') === '/config/repairs'));
});

test('View and control shows the screenshot, taps where clicked, and never resends a tap', async () => {
  const { $, sub, hass } = await open();
  const shots = [];
  hass.handlers['panel_assistant/overview/screen'] = message => { shots.push(message); return { tapped: Boolean(message.tap), type: 'image/png', data: `PNG${shots.length}` }; };
  sub.callback({ panels: [card('one')] });
  byControl(cardFor($, 'one'), 'view').fire('click');
  await tick(); await tick();
  assert.equal($('#ov-dialog').open, true);
  assert.equal($('#ov-dialog-title').textContent, 'one');
  assert.deepEqual(shots[0], { type: 'panel_assistant/overview/screen', entry_id: 'one' });
  assert.equal($('#ov-shot-img').getAttribute('src'), 'data:image/png;base64,PNG1');
  const image = $('#ov-shot-img');
  Object.assign(image, { naturalWidth: 480, naturalHeight: 480, getBoundingClientRect: () => ({ left: 100, top: 50, width: 240, height: 240 }) });
  $('#ov-shot').fire('click', { clientX: 160, clientY: 170 });
  await tick(); await tick();
  assert.deepEqual(shots[1].tap, { x: 120, y: 240 });
  assert.equal($('#ov-shot-status').textContent, M.tapDone);
  hass.handlers['panel_assistant/overview/screen'] = message => { shots.push(message); if (message.tap) throw Error('lost'); return { type: 'image/png', data: 'PNG-after' }; };
  $('#ov-shot').fire('click', { clientX: 110, clientY: 60 });
  await tick(); await tick(); await tick();
  assert.deepEqual(shots.slice(2).map(message => Boolean(message.tap)), [true, false], 'an unknown tap is followed by a screenshot, not another tap');
  assert.equal($('#ov-shot-status').textContent, M.tapUnknownDone);
  $('#ov-close').fire('click');
  assert.equal($('#ov-dialog').open, false);
});

test('a dialog closed while its screenshot is on the way opens again normally', async () => {
  const { $, sub, hass } = await open();
  let answer;
  const shots = [];
  hass.handlers['panel_assistant/overview/screen'] = message => { shots.push(message); return new Promise(resolve => { answer = resolve; }); };
  sub.callback({ panels: [card('one'), card('two')] });
  byControl(cardFor($, 'one'), 'view').fire('click');
  await tick();
  $('#ov-close').fire('click');
  answer({ type: 'image/png', data: 'late' });
  await tick();
  byControl(cardFor($, 'two'), 'view').fire('click');
  await tick();
  assert.deepEqual(shots.map(message => message.entry_id), ['one', 'two'], 'the second panel asks for its own screenshot');
});

test('the summary counts in the singular too', async () => {
  const { $, sub } = await open();
  sub.callback({ panels: [card('one', { status: 'not_signed_in' })] });
  assert.equal($('#ov-summary').children.map(part => part.textContent).join('|'), '1 panel|0 online|1 needs attention');
});

test('readings and durations are formatted for a card', () => {
  assert.equal(reading({ value: 22.6, unit: '%' }), '23%');
  assert.equal(reading({ value: -61, unit: 'dBm' }), '-61 dBm');
  assert.equal(reading({ value: null, unit: '%' }), null);
  assert.equal(reading(null), null);
  const now = Date.parse('2026-11-27T12:00:00Z');
  assert.equal(duration('2026-11-24T08:00:00Z', now), '3 d 4 h');
  assert.equal(duration('2026-11-27T09:46:00Z', now), '2 h 14 min');
  assert.equal(duration('2026-11-27T11:59:40Z', now), '<1 min');
  assert.equal(duration('bad', now), '');
});

test('the screen view is offered only where the panel can show its screen, and as View where it cannot take taps', async () => {
  const { $, sub } = await open();
  sub.callback({ panels: [card('one', { preview: true, preview_control: true }), card('two', { preview: true, preview_control: false }), card('three', { preview: false, preview_control: false })] });
  assert.equal(byControl(cardFor($, 'one'), 'view').textContent, M.view);
  assert.equal(byControl(cardFor($, 'two'), 'view').textContent, M.viewOnly);
  assert.ok(!cardFor($, 'three').children.at(-1).children[1].children.some(button => button.getAttribute('data-control') === 'view'), 'no screen mirroring, no button');
});

test('a successful screen command keeps the view-only hint', async () => {
  const { $, sub, hass } = await open();
  hass.handlers['panel_assistant/overview/screen'] = () => ({ type: 'image/png', data: 'AA==' });
  sub.callback({ panels: [card('one', { preview_control: false })] });
  byControl(cardFor($, 'one'), 'view').fire('click');
  await tick();
  $('#ov-screen').fire('change', { target: { checked: false } });
  sub.callback({ panels: [card('one', { preview_control: false, screen: { on: false } })] });
  await tick();
  assert.equal($('#ov-shot-status').textContent, M.viewOnlyHint);
});

test('the dialog of a view-only panel never sends a tap, and offers the panel commands it describes', async () => {
  const { $, sub, hass } = await open();
  const shots = [];
  hass.handlers['panel_assistant/overview/screen'] = message => { shots.push(message); return { tapped: Boolean(message.tap), type: 'image/png', data: 'AA==' }; };
  sub.callback({ panels: [card('two', { preview: true, preview_control: false, controls: ['screen', 'dashboard', 'back', 'launcher', 'android_settings'] })] });
  byControl(cardFor($, 'two'), 'view').fire('click');
  await tick();
  assert.equal($('#ov-shot-status').textContent, M.viewOnlyHint);
  assert.equal($('#ov-shot').disabled, true, 'a picture that takes no tap is not offered as a button to press');
  assert.equal($('#ov-shot').getAttribute('aria-label'), M.viewOnly);
  const image = $('#ov-shot-img');
  Object.assign(image, { naturalWidth: 100, naturalHeight: 100, getBoundingClientRect: () => ({ left: 0, top: 0, width: 100, height: 100 }) });
  $('#ov-shot').fire('click', { clientX: 10, clientY: 10 });
  await tick();
  assert.ok(shots.every(message => !message.tap), 'no tap is sent');
  for (const id of ['ov-back', 'ov-home', 'ov-launcher', 'ov-settings']) assert.equal($(`#${id}`).hidden, false, id);
  assert.deepEqual([$('#ov-launcher').textContent, $('#ov-settings').textContent], [M.launcher, M.androidSettings]);
  $('#ov-settings').fire('click');
  $('#ov-home').fire('click');
  await tick();
  assert.deepEqual(hass.commands.map(message => message.channel), ['android_settings', 'dashboard_or_reload']);
  sub.callback({ panels: [card('two', { preview: true, preview_control: false, controls: ['screen', 'dashboard'] })] });
  assert.equal($('#ov-launcher').hidden, true, 'kiosk lock (no launcher control) hides it');
});

test('the grid is never narrower than the widest button row in the current language', async () => {
  const { $, sub } = await open();
  const widths = { [M.dashboard]: 90, [M.identify]: 70, [M.view]: 130, [M.cancel]: 60, [M.reboot]: 62, [M.rebootNow]: 96 };
  const original = $('#ov-measure').replaceChildren;
  $('#ov-measure').replaceChildren = function (...buttons) {
    for (const button of buttons) button.getBoundingClientRect = () => ({ width: widths[button.textContent] ?? 0 });
    return original.apply(this, buttons);
  };
  const set = [];
  $('#ov-grid').style = { setProperty: (name, value) => set.push([name, value]) };
  sub.callback({ panels: [card('one')] });
  // Dashboard + Identify + the wider of View and control or Cancel + the wider of Reboot now or Reboot, three gaps, the card's edge.
  assert.deepEqual(set.at(-1), ['--ov-min', `${90 + 70 + 130 + 96 + 3 * 6 + 34}px`]);
});

test('a card shows its model\'s product picture, and Panel Assistant\'s icon when there is none or it fails to load', async () => {
  const { $, sub } = await open();
  const url = 'https://assets.panel-assistant.io/published-images/' + 'a'.repeat(64) + '.png';
  sub.callback({ panels: [card('one', { hero: url }), card('two', { hero: null })] });
  const picture = c => all(cardFor($, c)).find(element => element.tagName === 'img');
  const square = c => all(cardFor($, c)).find(element => String(element.getAttribute('class')).startsWith('ov-hero'));
  assert.equal(picture('one').getAttribute('src'), url);
  assert.equal(picture('one').getAttribute('referrerpolicy'), 'no-referrer');
  assert.equal(square('one').getAttribute('class'), 'ov-hero');
  assert.match(picture('two').getAttribute('src'), /^data:image\/svg\+xml,/);
  assert.equal(square('two').getAttribute('class'), 'ov-hero icon');
  picture('one').fire('error');
  assert.match(picture('one').getAttribute('src'), /^data:image\/svg\+xml,/, 'a picture that fails falls back to the icon');
  sub.callback({ panels: [card('one', { hero: url })] });
  assert.match(picture('one').getAttribute('src'), /^data:image\/svg\+xml,/, 'and is not retried on every push');
});

test('on a dark theme a card shows its model\'s dark-background hero, else its hero', async () => {
  const { $, sub, panel, hass } = await open();
  const pic = letter => 'https://assets.panel-assistant.io/published-images/' + letter.repeat(64) + '.png';
  const panels = () => [card('one', { hero: pic('a'), hero_dark: pic('b') }), card('two', { hero: pic('c'), hero_dark: null })];
  sub.callback({ panels: panels() });
  const picture = c => all(cardFor($, c)).find(element => element.tagName === 'img');
  assert.equal(picture('one').getAttribute('src'), pic('a'), 'the light theme keeps the hero');
  panel.hass = { ...hass, themes: { darkMode: true } }; await tick();
  const [live] = overviewSubs(panel.hass.connection.subscriptions).slice(-1);
  // no push: the theme change alone re-renders
  assert.equal(picture('one').getAttribute('src'), pic('b'), 'switching to dark shows the dark hero');
  assert.equal(picture('two').getAttribute('src'), pic('c'), 'a model without one keeps its hero');
  picture('one').fire('error');
  assert.equal(picture('one').getAttribute('src'), pic('a'), 'a dark hero that fails falls back to the hero');
  picture('one').fire('error');
  assert.match(picture('one').getAttribute('src'), /^data:image\/svg\+xml,/, 'and when that fails too, the icon');
  live.callback({ panels: panels() });
  assert.match(picture('one').getAttribute('src'), /^data:image\/svg\+xml,/, 'with neither retried on a push');
});

test('the square prefers the model\'s icon to its hero, and on a dark theme its dark icon', async () => {
  const { $, sub, panel, hass } = await open();
  const pic = letter => 'https://assets.panel-assistant.io/published-images/' + letter.repeat(64) + '.png';
  const panels = () => [
    card('one', { hero: pic('a'), hero_dark: pic('b'), icon: pic('c'), icon_dark: pic('d') }),
    card('two', { hero: pic('e'), hero_dark: pic('f'), icon: pic('1'), icon_dark: null }),
  ];
  sub.callback({ panels: panels() });
  const picture = c => all(cardFor($, c)).find(element => element.tagName === 'img');
  assert.equal(picture('one').getAttribute('src'), pic('c'), 'the light theme shows the icon');
  panel.hass = { ...hass, themes: { darkMode: true } }; await tick();
  assert.equal(picture('one').getAttribute('src'), pic('d'), 'the dark theme shows the dark icon');
  assert.equal(picture('two').getAttribute('src'), pic('1'), 'one icon serves both themes');
  picture('one').fire('error');
  assert.equal(picture('one').getAttribute('src'), pic('c'), 'a dark icon that fails falls back to the icon');
  picture('one').fire('error');
  assert.equal(picture('one').getAttribute('src'), pic('b'), 'then to the dark hero');
});

test('with an update due, the app line opens Home Assistant\'s update dialog instead of the panel', async () => {
  const { $, sub } = await open();
  const update = { available: true, installed: '1.1.0-rc1', latest: '1.1.0-rc2', entity_id: 'update.kitchen_panel_app' };
  sub.callback({ panels: [card('one', { update })] });
  const one = cardFor($, 'one');
  const app = all(one).filter(element => element.tagName === 'a' && element.getAttribute('href') === '/panel-assistant/one')[1];
  assert.equal(app.getAttribute('title'), M.updateOpen);
  const before = pushed.length;
  let prevented = false;
  app.fire('click', { button: 0, preventDefault() { prevented = true; } });
  assert.equal(prevented, true);
  assert.equal(pushed.length, before, 'it does not open the panel');
  const opened = one.events.at(-1);
  assert.equal(opened.type, 'hass-more-info');
  assert.deepEqual(opened.detail, { entityId: 'update.kitchen_panel_app' });
  assert.equal(opened.bubbles && opened.composed, true, 'it reaches Home Assistant from inside the panel');
  // Up to date, the line opens the panel as every other fact does.
  sub.callback({ panels: [card('one', { update: { ...update, available: false } })] });
  app.fire('click', { button: 0, preventDefault() {} });
  assert.equal(pushed.length, before + 1);
  assert.equal(app.getAttribute('title'), null);
});

test('the mounted Overview selects optional Polish panel count forms and falls back to the generic message', async t => {
  const catalogue = FRONTEND_TRANSLATIONS.pl.overview;
  const originals = { ...catalogue };
  t.after(() => {
    for (const key of ['summaryPanels.few', 'summaryPanels.many']) {
      if (Object.hasOwn(originals, key)) catalogue[key] = originals[key];
      else delete catalogue[key];
    }
  });
  catalogue['summaryPanels.few'] = 'Few: {count}';
  catalogue['summaryPanels.many'] = 'Many: {count}';
  const { $, sub, panel, hass } = await open(fakeHass({ language: 'pl-PL' }));
  t.after(() => panel.disconnectedCallback());
  const show = count => {
    sub.callback({ panels: Array.from({ length: count }, (_, i) => card(`panel-${i}`)) });
    return $('#ov-summary').children[0].textContent;
  };
  assert.equal(show(3), 'Few: 3');
  assert.equal(show(5), 'Many: 5');
  assert.equal(show(22), 'Few: 22');
  delete catalogue['summaryPanels.few'];
  assert.equal(show(22), originals.summaryPanels.replace('{count}', '22'));
  panel.hass = { ...hass, language: 'en' };
  await tick();
  assert.equal(show(22), '22 panels');
});

test('a renderer pin stays visible when blocked and Automatic clears it on this panel only', async () => {
  const { $, hass, sub } = await open();
  const renderer = { preference: 'automatic', order: ['webview', 'gecko'], chosen: 'webview' };
  sub.callback({ panels: [card('one', { renderer }), card('two')] });
  const panel = cardFor($, 'one');
  const menu = all(panel).find(item => item.tagName === 'select');
  assert.deepEqual(menu.children.map(item => item.value), ['automatic', 'webview', 'gecko']);
  const saved = [];
  hass.handlers['panel_assistant/overview/command'] = message => {
    saved.push(message);
    return message.value === 'automatic' ? renderer : { ...renderer, preference: message.value, blocked: 'insufficient_storage' };
  };
  menu.value = 'gecko';
  menu.fire('change');
  await tick();
  assert.equal(menu.value, 'gecko');
  assert.ok(text(panel).includes('Not enough space'));
  assert.ok(text(panel).includes('GeckoView disables notifications.'));
  menu.value = 'automatic';
  menu.fire('change');
  await tick();
  assert.equal(menu.value, 'automatic');
  assert.deepEqual(saved, ['gecko', 'automatic'].map(value => ({
    type: 'panel_assistant/overview/command', entry_id: 'one', channel: 'renderer', value,
  })));
});

for (const retry of [false, true]) {
  test(retry ? 'an earlier renderer error cannot unlock a pending retry'
    : 'a renderer error gives way to refreshed guidance without another save', async () => {
    const { $, hass, sub } = await open();
    const renderer = { preference: 'automatic', order: ['webview', 'gecko'], chosen: 'webview' };
    sub.callback({ panels: [card('one', { renderer })] });
    const panel = cardFor($, 'one');
    const menu = all(panel).find(item => item.tagName === 'select');
    const start = timeouts.length;
    let saves = 0;
    let finish;
    hass.handlers['panel_assistant/overview/command'] = () => {
      if (++saves === 1) throw new Error('profile changed');
      return new Promise(resolve => { finish = resolve; });
    };
    menu.value = 'gecko';
    menu.fire('change');
    await tick();
    assert.equal(menu.value, 'automatic');
    assert.ok(text(panel).includes(M.commandFailed));
    if (retry) {
      menu.value = 'webview';
      menu.fire('change');
      await tick();
    }
    sub.callback({ panels: [card('one', { renderer: { ...renderer, preference: 'gecko', blocked: 'insufficient_storage' } })] });
    for (const timer of timeouts.slice(start).filter(item => !item.cleared)) {
      timer.cleared = true;
      timer.fn();
    }
    if (retry) {
      assert.equal(menu.disabled, true);
      assert.equal(menu.value, 'webview');
      finish({ ...renderer, preference: 'webview' });
      await tick();
      assert.equal(menu.disabled, false);
    } else {
      assert.ok(text(panel).includes(M.rendererSpace));
      assert.ok(text(panel).includes(M.geckoNotifications));
      assert.equal(saves, 1);
    }
  });
}

// The Shelly part of a card whose owner chose nothing, and what pressing its button sends.
async function hidesShellyButtons(showing) {
  const { $, hass, sub } = await open();
  sub.callback({ panels: [card('shelly', { shelly_overlay: { preference: 'hidden', showing } })] });
  const shelly = all(cardFor($, 'shelly')).find(node => node.children?.some(
    child => child.tagName === 'select' && child.getAttribute('aria-label') === M.shellyButtons));
  assert.equal(text(shelly).includes(M.shellyStillShowing), showing === true);
  assert.equal(shelly.hidden, false);
  // The menu already stands on Hidden, and a browser reports no change when the same option is chosen again.
  assert.equal(shelly.children.find(node => node.tagName === 'select').value, 'hidden');
  const action = shelly.children.find(node => node.tagName === 'button');
  assert.equal(action.hidden, false, 'the card offers a way to hide the buttons');
  action.fire('click');
  await tick();
  assert.deepEqual(hass.commands, [
    { type: 'panel_assistant/overview/command', entry_id: 'shelly', channel: 'shelly_overlay', value: 'hidden' },
  ]);
}

test('a card can hide Shelly\'s buttons when they are known to be showing', () => hidesShellyButtons(true));

// A panel that never approved Home Assistant over ADB gives the quiet check no answer.
test('a card can hide Shelly\'s buttons when Home Assistant could not check them', () => hidesShellyButtons(null));

test('Shelly buttons control appears only on Shelly panels and asks for ADB approval only when needed', async () => {
  const { $, hass, sub } = await open();
  sub.callback({
    panels: [
      card('shelly', { shelly_overlay: { preference: 'hidden', showing: true } }),
      card('sonoff', { shelly_overlay: null }),
    ],
  });
  const sonoffCard = cardFor($, 'sonoff');
  assert.ok(!text(sonoffCard).includes(M.shellyButtons));

  const shellyCard = cardFor($, 'shelly');
  assert.ok(text(shellyCard).includes(M.shellyButtons));
  assert.ok(text(shellyCard).includes(M.shellyStillShowing));
  const hideBtn = all(shellyCard).find(node => node.tagName === 'button' && node.textContent === M.shellyHideNow);
  assert.ok(hideBtn && !hideBtn.hidden);

  const sent = [];
  let calls = 0;
  hass.handlers['panel_assistant/overview/command'] = message => {
    sent.push(message);
    if (++calls === 1) throw Object.assign(new Error('auth'), { code: 'adb_authorization_required' });
    if (calls === 2) return { preference: 'hidden', showing: false };
    return { preference: 'shown', showing: true };
  };

  hideBtn.fire('click');
  await tick();
  assert.equal(hideBtn.textContent, M.shellyAllowOnPanel);
  assert.ok(text(shellyCard).includes(M.shellyAuthorizeNeeded));

  hideBtn.fire('click');
  await tick();
  assert.equal(hideBtn.hidden, true);
  assert.ok(!text(shellyCard).includes(M.shellyStillShowing));

  const shellyMenu = all(shellyCard).find(node => node.tagName === 'select' && node.getAttribute('aria-label') === M.shellyButtons);
  assert.ok(shellyMenu);
  shellyMenu.value = 'shown';
  shellyMenu.fire('change');
  await tick();
  assert.equal(shellyMenu.value, 'shown');
  assert.deepEqual(sent, [
    { type: 'panel_assistant/overview/command', entry_id: 'shelly', channel: 'shelly_overlay', value: 'hidden' },
    { type: 'panel_assistant/overview/command', entry_id: 'shelly', channel: 'shelly_overlay', value: { value: 'hidden', authorize: true } },
    { type: 'panel_assistant/overview/command', entry_id: 'shelly', channel: 'shelly_overlay', value: 'shown' },
  ]);
});

test('after two quick buttons the picture and its words belong to the last one', async () => {
  const { $, sub, hass } = await open();
  let page = 'START', hold = false;
  const waiting = [];
  hass.handlers['panel_assistant/overview/screen'] = () => {
    const reply = { type: 'image/png', data: page };
    return hold ? new Promise(resolve => waiting.push(() => resolve(reply))) : reply;
  };
  sub.callback({ panels: [card('one')] });
  byControl(cardFor($, 'one'), 'view').fire('click');
  await tick(); await tick();
  const wait = () => timeouts.filter(handle => handle.ms === 700).at(-1);
  const fire = async handle => { if (!handle.cleared) { handle.cleared = true; handle.fn(); } await tick(); };
  hold = true;
  $('#ov-back').fire('click'); await tick();
  const first = wait();
  $('#ov-home').fire('click'); await tick();
  const second = wait();
  page = 'BACK';
  await fire(first);
  page = 'HOME';
  await fire(second);
  while (waiting.length) { waiting.shift()(); await tick(); await tick(); }
  // A wait that found a capture still running has been armed again.
  if (!wait().cleared) await fire(wait());
  while (waiting.length) { waiting.shift()(); await tick(); await tick(); }
  assert.equal($('#ov-shot-img').getAttribute('src'), 'data:image/png;base64,HOME');
  assert.equal($('#ov-shot-status').textContent, M.sentDone);
});

test('an earlier button\'s picture does not replace a later button\'s failure', async () => {
  const { $, sub, hass } = await open();
  hass.handlers['panel_assistant/overview/screen'] = () => ({ type: 'image/png', data: 'AA==' });
  sub.callback({ panels: [card('one')] });
  byControl(cardFor($, 'one'), 'view').fire('click');
  await tick(); await tick();
  $('#ov-back').fire('click'); await tick();
  hass.handlers['panel_assistant/overview/screen'] = () => ({ type: 'image/png', data: 'BB==' });
  hass.handlers['panel_assistant/overview/command'] = () => { throw Error('lost'); };
  $('#ov-home').fire('click'); await tick();
  for (const handle of timeouts.filter(item => item.ms === 700 && !item.cleared)) { handle.cleared = true; handle.fn(); }
  await tick(); await tick();
  assert.equal($('#ov-shot-status').textContent, M.failed.replace('{panel}', 'one'));
  assert.ok($('#ov-shot-img').getAttribute('src').endsWith('BB=='), 'the picture still follows the button that worked');
});

test('a failed brightness change is said, then makes way for the panel\'s newer facts', async () => {
  const { $, sub, hass } = await open();
  sub.callback({ panels: [card('one', { screen: { on: true, brightness: 128 } })] });
  hass.handlers['panel_assistant/overview/command'] = () => { throw Error('lost'); };
  const range = cardFor($, 'one').children.at(-1).children[0].children[2];
  range.fire('change', { target: { value: '80' } });
  await tick();
  const failure = M.failed.replace('{panel}', 'one');
  assert.ok(text(cardFor($, 'one')).includes(failure));
  timeouts.filter(handle => handle.ms === 2200 && !handle.cleared).forEach(handle => { handle.cleared = true; handle.fn(); });
  sub.callback({ panels: [card('one', { screen: { on: true, brightness: 204 } })] });
  assert.equal(range.value, '80');
  assert.ok(!text(cardFor($, 'one')).includes(failure));
});
