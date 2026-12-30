import test from 'node:test';
import assert from 'node:assert/strict';
import { fakeHass, mount, tick, TOKEN, TOKEN2, url, store, row, pushed, replaced, served, frameWindow, retry, timeouts, SIDEBAR_MESSAGES } from './fixtures/sidebar-harness.mjs';

for (const failure of ['unreachable', 'session refused', 'invalid embed URL']) {
  test(`the panel picker retains the last served tab through ${failure}`, async t => {
    store.clear();
    const hass = fakeHass({ panels: [row('one'), row('two', failure === 'unreachable' ? 'unreachable' : 'reachable')] });
    if (failure === 'session refused') {
      const subscribe = hass.connection.subscribeMessage.bind(hass.connection);
      hass.connection.subscribeMessage = (callback, message, options) => message.entry_id === 'two'
        ? Promise.reject(new Error('cannot_open')) : subscribe(callback, message, options);
    }
    const { panel, $, subs } = await mount(hass, false, '/one/configure/voice');
    t.after(() => { panel.disconnectedCallback(); store.clear(); });
    subs[0].callback({ kind: 'opened', url: url(TOKEN) });
    served($('#frame'), 'configure');
    const first = $('#frame');
    $('#panels').fire('change', { target: { value: 'two' } }); await tick();
    if (failure === 'invalid embed URL') subs.at(-1).callback({ kind: 'opened', url: '/untrusted' });
    assert.equal($('#failure').hidden, false, 'the intermediate panel actually failed to open');
    served(first, 'install');
    assert.equal(pushed.at(-1)[2], '/panel-assistant/two/configure', 'the picker\'s entry keeps the tab Back returns to');
    const beforeDevice = pushed.length;
    $('#device').fire('click', { button: 0, preventDefault() {} });
    assert.deepEqual(pushed.slice(beforeDevice).map(args => args[2]), ['/config/devices/device/two-device']);
    $('#panels').fire('change', { target: { value: 'one' } }); await tick();
    subs.at(-1).callback({ kind: 'opened', url: url(TOKEN) });
    assert.equal($('#frame').getAttribute('src'), `${url(TOKEN)}configure`, 'return to the served tab without its old anchor');
  });
}

test('successful navigation replaces the retained tab, including Dashboard', async t => {
  store.clear();
  const { panel, $, subs } = await mount(fakeHass());
  t.after(() => { panel.disconnectedCallback(); store.clear(); });
  subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  served($('#frame'), 'configure');
  const first = $('#frame');
  $('#panels').fire('change', { target: { value: 'two' } }); await tick();
  subs[1].callback({ kind: 'opened', url: url(TOKEN2) });
  assert.equal($('#frame').getAttribute('src'), `${url(TOKEN2)}configure`);
  served($('#frame'), 'entities');
  served(first, 'install');
  served($('#frame'), '../configure');
  $('#panels').fire('change', { target: { value: 'one' } }); await tick();
  subs[2].callback({ kind: 'opened', url: url(TOKEN) });
  assert.equal($('#frame').getAttribute('src'), `${url(TOKEN)}entities`, 'only a current valid served page replaces the tab');
  served($('#frame'), '');
  $('#panels').fire('change', { target: { value: 'two' } }); await tick();
  subs[3].callback({ kind: 'opened', url: url(TOKEN2) });
  assert.equal($('#frame').getAttribute('src'), url(TOKEN2), 'served Dashboard clears the previously retained path');
});

test('only a page loaded in the sidebar\'s own frame moves its route', async t => {
  store.clear();
  const { panel, $, subs } = await mount(fakeHass(), false, '/one');
  t.after(() => { panel.disconnectedCallback(); store.clear(); });
  subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  const route = () => replaced.at(-1)?.[2];
  const before = replaced.length;
  // A load of the link from anywhere else is not this frame's document.
  served({ contentWindow: frameWindow() }, 'entities');
  subs[0].callback({ kind: 'page', page: 'entities' });
  assert.equal(replaced.length, before, 'neither another window nor the subscription moves the route');
  served($('#frame'), 'entities');
  assert.equal(route(), '/panel-assistant/one/entities');
  // A page that names no tab (an error page shown in the frame) keeps the current one.
  served($('#frame'), undefined);
  assert.equal(route(), '/panel-assistant/one/entities');
});

const ready = async hass => { hass.connection.listeners.get('ready')(); await tick(); };
for (const [reason, happen] of [
  ['the panel restarts', async ({ hass }) => {
    await hass.push([{ ...row('one', 'restarting'), reason: 'settings' }, row('two')]);
    await hass.push([row('one'), row('two')]);
  }],
  ['Home Assistant turns dark', async ({ hass, panel }) => { panel.hass = { ...hass, themes: { darkMode: true } }; await tick(); }],
  ['the language changes', async ({ hass, panel }) => { panel.hass = { ...hass, language: 'fr' }; await tick(); }],
  ['Home Assistant closes the session', async ({ hass, subs }) => {
    subs[0].callback({ kind: 'closed', reason: 'entry_unloaded' });
    await hass.push();
  }],
  ['a reconnect is given a new address', ({ hass }) => ready(hass)],
  ['a reconnect is refused until the panel is loaded', async ({ hass }) => {
    const subscribe = hass.connection.subscribeMessage;
    hass.connection.subscribeMessage = function (callback, message, options) {
      return message.type === 'panel_assistant/embed_session'
        ? Promise.reject({ code: 'not_loaded' }) : subscribe.call(this, callback, message, options);
    };
    hass.panels = [row('one', 'not_loaded'), row('two')];
    await ready(hass);
    hass.connection.subscribeMessage = subscribe;
    await hass.push([row('one'), row('two')]);
  }],
]) {
  test(`the open page comes back when ${reason}`, async t => {
    store.clear();
    const hass = fakeHass();
    const { panel, $, subs } = await mount(hass, false, '/one/configure/voice');
    t.after(() => { panel.disconnectedCallback(); store.clear(); });
    subs[0].callback({ kind: 'opened', url: url(TOKEN) });
    served($('#frame'), 'configure');
    await happen({ hass, panel, subs });
    assert.equal(subs.length, 2);
    subs[1].callback({ kind: 'opened', url: url(TOKEN2) });
    assert.equal($('#frame').getAttribute('src'), `${url(TOKEN2)}configure`, 'the page, without flashing its card again');
    served($('#frame'), 'configure');
    assert.equal(replaced.at(-1)[2], '/panel-assistant/one/configure');
  });
}

test('a page that never answered is not opened again by the retry', async t => {
  store.clear();
  const { panel, $, subs } = await mount(fakeHass(), false, '/one/configure');
  t.after(() => { panel.disconnectedCallback(); store.clear(); });
  subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  $('#frame').fire('load');
  for (const handle of timeouts.filter(handle => handle.ms === 2000)) handle.fn();
  assert.equal($('#failure-status').textContent, SIDEBAR_MESSAGES.failed);
  await retry();
  subs[1].callback({ kind: 'opened', url: url(TOKEN2) });
  assert.equal($('#frame').getAttribute('src'), url(TOKEN2));
});

test('Back to the first page while the panel restarts wins over the page that was open', async t => {
  store.clear();
  const hass = fakeHass();
  const { panel, $, subs } = await mount(hass, false, '/one/configure');
  t.after(() => { panel.disconnectedCallback(); store.clear(); });
  subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  served($('#frame'), 'configure');
  await hass.push([{ ...row('one', 'restarting'), reason: 'settings' }, row('two')]);
  panel.route = { path: '/one' }; await tick();
  await hass.push([row('one'), row('two')]);
  subs[1].callback({ kind: 'opened', url: url(TOKEN2) });
  assert.equal($('#frame').getAttribute('src'), url(TOKEN2));
});

for (const state of ['refused', 'given a new address', 'given the same address']) {
  test(`Back to the first page wins over the open page while a reconnect is ${state}`, async t => {
    store.clear();
    const hass = fakeHass();
    const { panel, $, subs } = await mount(hass, false, '/one/configure');
    t.after(() => { panel.disconnectedCallback(); store.clear(); });
    subs[0].callback({ kind: 'opened', url: url(TOKEN) });
    served($('#frame'), 'configure');
    const subscribe = hass.connection.subscribeMessage;
    if (state === 'refused') {
      hass.connection.subscribeMessage = (callback, message, options) => message.type === 'panel_assistant/embed_session'
        ? Promise.reject(Object.assign(new Error('refused'), { code: 'panel_unavailable' })) : subscribe.call(hass.connection, callback, message, options);
    }
    hass.connection.listeners.get('ready')(); await tick();
    hass.connection.subscribeMessage = subscribe;
    panel.route = { path: '/one' }; await tick();
    if (state === 'refused') await retry();
    const token = state === 'given the same address' ? TOKEN : TOKEN2;
    subs.at(-1).callback({ kind: 'opened', url: url(token) });
    assert.equal($('#frame').getAttribute('src'), url(token));
  });
}
