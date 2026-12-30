// Browser Back across the sidebar: every move a person makes in it is one top-level history entry, and the
// route Back returns to shows that page again without reopening what is already open. Home Assistant's
// router is stood in for by echoRoute: each navigation comes back as the sidebar's route, as it does in HA.
import test from 'node:test';
import assert from 'node:assert/strict';
import { timeouts, fakeHass, mount, tick, TOKEN, TOKEN2, url, store, pushed, replaced, served, moved, echoRoute, fromWindow, frameWindow } from './fixtures/sidebar-harness.mjs';

const click = element => element.fire('click', { button: 0, preventDefault() {} });
const sessions = subs => subs.filter(sub => sub.message.type === 'panel_assistant/embed_session');
const entries = since => pushed.slice(since).map(args => args[2]);

async function mounted(t, path) {
  store.clear();
  const hass = fakeHass();
  const view = await mount(hass, false, path);
  const stop = echoRoute(view.panel);
  t.after(() => { stop(); view.panel.disconnectedCallback(); store.clear(); });
  return view;
}

test('each move adds one history entry, and its own route reopens nothing', async t => {
  const { $, subs } = await mounted(t, '');
  let before = pushed.length;
  click($('#tab-settings')); await tick();
  assert.deepEqual(entries(before), ['/panel-assistant/all/settings'], 'an All panels tab');
  assert.equal($('#all-settings').hidden, false);

  before = pushed.length;
  $('#panels').fire('change', { target: { value: 'one' } }); await tick();
  assert.deepEqual(entries(before), ['/panel-assistant/one'], 'a panel chosen in the picker');
  assert.equal(sessions(subs).length, 1, 'the picker\'s route does not open a second session');
  sessions(subs)[0].callback({ kind: 'opened', url: url(TOKEN) });
  served($('#frame'), '');

  before = pushed.length;
  const shown = $('#frame');
  moved($('#frame'), 'configure'); await tick();
  assert.deepEqual(entries(before), ['/panel-assistant/one/configure'], 'a link followed inside the panel\'s page');
  assert.equal($('#frame'), shown, 'the page moves itself; its route loads nothing more');
  assert.equal(sessions(subs).length, 1);
  served($('#frame'), 'configure');

  before = pushed.length;
  $('#panels').fire('change', { target: { value: 'two' } }); await tick();
  assert.deepEqual(entries(before), ['/panel-assistant/two/configure'], 'another panel, at the same tab');
  assert.equal(sessions(subs).length, 2);
  assert.equal(sessions(subs)[0].unsubscribed, 1);

  before = pushed.length;
  $('#panels').fire('change', { target: { value: 'all' } }); await tick();
  assert.deepEqual(entries(before), ['/panel-assistant/all/settings'], 'All panels, at the tab it last showed');
  assert.equal(sessions(subs)[1].unsubscribed, 1);
  assert.equal(sessions(subs).length, 2);
});

test('Back and Forward between the open panel\'s pages open them in a fresh frame of the same session, without an entry', async t => {
  const { panel, $, subs } = await mounted(t, '/one');
  subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  served($('#frame'), '');
  moved($('#frame'), 'configure'); served($('#frame'), 'configure');
  moved($('#frame'), 'entities'); served($('#frame'), 'entities');
  const before = pushed.length;
  const frames = [$('#frame')];
  for (const [path, page] of [['/one/configure', 'configure'], ['/one', ''], ['/one/configure', 'configure']]) {
    panel.route = { path }; await tick();
    assert.equal($('#frame').getAttribute('src'), url(TOKEN) + page);
    frames.push($('#frame'));
    served($('#frame'), page);
  }
  // A browser restores an earlier entry into the frame that entry names: every frame has a name of its own.
  assert.equal(new Set(frames.map(frame => frame.getAttribute('name'))).size, frames.length);
  assert.equal(sessions(subs).length, 1);
  assert.equal(subs[0].unsubscribed, 0);
  assert.equal(pushed.length, before, 'Back itself adds nothing');
});

test('Back from another page returns to the panel and tab it showed, or to All panels at its tab', async t => {
  const { panel, $, subs } = await mounted(t, '/all/backups');
  panel.route = { path: '/two/entities' }; await tick();
  assert.equal($('#panels').value, 'two');
  subs[0].callback({ kind: 'opened', url: url(TOKEN2) });
  assert.equal($('#frame').getAttribute('src'), `${url(TOKEN2)}entities`);
  panel.route = { path: '/all/backups' }; await tick();
  assert.equal($('#all-backups').hidden, false);
  assert.equal(subs[0].unsubscribed, 1);
  panel.route = { path: '/all/overview' }; await tick();
  assert.equal($('#all-overview').hidden, false);
  assert.equal(sessions(subs).length, 1);
});

test('a move is heard only from the frame\'s own open page and only to one of the panel\'s pages', async t => {
  const { $, subs } = await mounted(t, '/one');
  const before = pushed.length;
  moved($('#frame'), 'configure');
  assert.deepEqual(entries(before), [], 'nothing while the session is still opening');
  subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  served($('#frame'), 'configure');
  fromWindow(frameWindow(), { type: 'panel-assistant-move', page: 'entities' });
  for (const page of ['configure', 'logs', 'profiles', '../config', undefined]) moved($('#frame'), page);
  assert.deepEqual(entries(before), [], 'another window, the page already shown, or no tab of the panel');
  moved($('#frame'), '');
  assert.deepEqual(entries(before), ['/panel-assistant/one']);
});

test('a tab already shown adds no entry', async t => {
  const { $ } = await mounted(t, '/all/overview');
  const before = pushed.length;
  click($('#tab-overview')); await tick();
  assert.deepEqual(entries(before), []);
});

test('the device icon adds only its own entry after moves, and a return entry after a frame that moved by itself', async t => {
  const { $, subs } = await mounted(t, '/one');
  subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  served($('#frame'), '');
  moved($('#frame'), 'configure'); served($('#frame'), 'configure');
  let before = pushed.length;
  click($('#device'));
  assert.deepEqual(entries(before), ['/config/devices/device/one-device']);
  // An older embed view's page has no move script: its link adds a frame entry and only its load is heard.
  served($('#frame'), 'entities');
  before = pushed.length;
  click($('#device'));
  assert.deepEqual(entries(before), ['/panel-assistant/one/entities', '/config/devices/device/one-device']);
});

test('a route naming no tab is given the tab it shows, so Back to it shows that tab', async t => {
  const { panel, $ } = await mounted(t, '');
  assert.equal(replaced.at(-1)[2], '/panel-assistant/all/overview', 'the sidebar\'s menu entry names its tab');
  click($('#tab-settings')); await tick();
  panel.route = { path: '/all/overview' }; await tick();
  assert.equal($('#all-overview').hidden, false, 'Back shows the tab the menu entry opened');
  click($('#tab-settings')); await tick();
  const before = pushed.length;
  panel.route = { path: '' }; await tick();
  assert.equal($('#all-settings').hidden, false, 'the menu entry keeps the tab last shown');
  assert.equal(replaced.at(-1)[2], '/panel-assistant/all/settings');
  assert.equal(pushed.length, before);
});

test('a link to a card on another page is one entry naming the card, and Back returns to that card', async t => {
  const { panel, $, subs } = await mounted(t, '/one');
  subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  served($('#frame'), '');
  let before = pushed.length;
  fromWindow($('#frame').contentWindow, { type: 'panel-assistant-move', page: 'configure', anchor: 'cfg-dashboard_package' }); await tick();
  assert.deepEqual(entries(before), ['/panel-assistant/one/configure/cfg-dashboard_package']);
  served($('#frame'), 'configure');
  assert.equal(replaced.at(-1)[2], '/panel-assistant/one/configure/cfg-dashboard_package', 'the page\'s load keeps the card in the address');
  moved($('#frame'), 'entities'); served($('#frame'), 'entities');
  panel.route = { path: '/one/configure/cfg-dashboard_package' }; await tick();
  assert.equal($('#frame').getAttribute('src'), `${url(TOKEN)}configure#cfg-dashboard_package`);
  served($('#frame'), 'configure');
  before = pushed.length;
  fromWindow($('#frame').contentWindow, { type: 'panel-assistant-move', page: 'install', anchor: 'not a card' }); await tick();
  assert.deepEqual(entries(before), ['/panel-assistant/one/install'], 'an anchor no route can carry is left out');
});

test('each served page, and only a page, is told the sidebar takes its moves', async t => {
  const { $, subs } = await mounted(t, '/one');
  subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  const frame = $('#frame').contentWindow;
  fromWindow(frame, { type: 'panel-assistant-wait' });
  assert.deepEqual(frame.posted.filter(([message]) => message.type === 'panel-assistant-moves'), []);
  served($('#frame'), '');
  assert.deepEqual(frame.posted.filter(([message]) => message.type === 'panel-assistant-moves'), [[{ type: 'panel-assistant-moves', opens: ['panel-assistant-open-all'] }, '*']]);
});

test('a card a route named stays in the address across a new session, for a reload or a later Back', async t => {
  const { panel, $, subs } = await mounted(t, '/one');
  sessions(subs)[0].callback({ kind: 'opened', url: url(TOKEN) });
  served($('#frame'), '');
  // Back from a Home Assistant page: a new sidebar session opens the panel at the card.
  panel.route = { path: '/all/overview' }; await tick();
  panel.route = { path: '/one/configure/cfg-card' }; await tick();
  sessions(subs).at(-1).callback({ kind: 'opened', url: url(TOKEN2) });
  assert.equal($('#frame').getAttribute('src'), `${url(TOKEN2)}configure#cfg-card`);
  served($('#frame'), 'configure');
  assert.equal(replaced.at(-1)[2], '/panel-assistant/one/configure/cfg-card');
});

test('after a reconnect Back still knows the card and the entries of the page that stayed open', async t => {
  const { panel, $, subs } = await mounted(t, '/one/configure');
  const reconnect = async (token = TOKEN) => {
    panel.hass.connection.listeners.get('ready')(); await tick();
    sessions(subs).at(-1).callback({ kind: 'opened', url: url(token) });
  };
  subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  served($('#frame'), 'configure');
  fromWindow($('#frame').contentWindow, { type: 'panel-assistant-move', page: 'configure', anchor: 'display' }); await tick();
  await reconnect();
  const shown = $('#frame');
  panel.route = { path: '/one/configure' }; await tick();
  assert.notEqual($('#frame'), shown, 'Back leaves the card in a fresh frame');
  assert.equal($('#frame').getAttribute('src'), url(TOKEN) + 'configure');
  served($('#frame'), 'configure');

  // A frame that moved by itself still needs its return entry when the device link leaves it.
  served($('#frame'), 'entities');
  await reconnect();
  let before = pushed.length;
  click($('#device'));
  assert.deepEqual(entries(before), ['/panel-assistant/one/entities', '/config/devices/device/one-device']);

  // A fresh frame has no entries of its own, whether Back or a session at a new address opens it.
  for (const [open, page] of [[async () => { panel.route = { path: '/one/configure' }; await tick(); }, 'configure'], [() => reconnect(TOKEN2), 'entities']]) {
    served($('#frame'), 'entities');
    await open();
    served($('#frame'), page);
    before = pushed.length;
    click($('#device'));
    assert.deepEqual(entries(before), ['/config/devices/device/one-device']);
  }
});

test('a page opened in a fresh frame of the same session is not failed by the earlier frame\'s deadline', async t => {
  const { panel, $, subs } = await mounted(t, '/one');
  sessions(subs)[0].callback({ kind: 'opened', url: url(TOKEN) });
  const earlier = $('#frame');
  earlier.fire('load', { currentTarget: earlier });
  served(earlier, '');
  moved(earlier, 'configure');
  // Configure has loaded in the earlier frame but not yet said it is a page.
  earlier.fire('load', { currentTarget: earlier });
  // Back before the Configure page answered: Dashboard opens in a fresh frame and answers.
  panel.route = { path: '/one' }; await tick();
  served($('#frame'), '');
  for (const handle of timeouts.filter(handle => !handle.cleared)) handle.fn();
  assert.equal(sessions(subs)[0].unsubscribed, 0);
  assert.equal($('#failure').hidden, true, 'the earlier frame\'s silence fails nothing');
  assert.equal($('#frame').hidden, false);
});

test('a served page\'s link to an All panels tab opens that tab, heard only from the frame and only for a tab', async t => {
  const { $, subs } = await mounted(t, '/one');
  subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  served($('#frame'), '');
  const before = pushed.length;
  fromWindow(frameWindow(), { type: 'panel-assistant-open-all', tab: 'settings' }); await tick();
  assert.deepEqual(entries(before), [], 'another window');
  for (const tab of ['voice', '../config', undefined]) fromWindow($('#frame').contentWindow, { type: 'panel-assistant-open-all', tab });
  await tick();
  assert.deepEqual(entries(before), [], 'not a tab of All panels');
  fromWindow($('#frame').contentWindow, { type: 'panel-assistant-open-all', tab: 'settings' }); await tick();
  assert.deepEqual(entries(before), ['/panel-assistant/all/settings']);
  assert.equal($('#all-settings').hidden, false);
});
