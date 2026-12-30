import test from 'node:test';
import assert from 'node:assert/strict';
import { FRONTEND_TRANSLATIONS } from '../src/translations/index.mjs';
import { frontendMessages } from '../src/frontend-localization.mjs';
import {
  markup, store, pushed, replaced, intervals, timeouts, retry, SIDEBAR_MESSAGES, RELAY_TYPE, RETRY_MS, UPDATES_TYPE, parsePanels,
  embedToken, versionText, openingText, PanelAssistantSidebar, tick, TOKEN, TOKEN2, url, row, fakeHass, mount, frameWindow,
  fromWindow, served, moved } from './fixtures/sidebar-harness.mjs';

// What would ask Home Assistant again on its own: any interval, and any retry. An open's deadlines
// (SILENT_MS, OPEN_MS) only mark a silent frame failed and ask nothing.
const waiting = () => [...intervals, ...timeouts.filter(handle => handle.ms === RETRY_MS)].filter(handle => !handle.cleared);


test('panel list parser keeps the display contract and rejects anything else', () => {
  assert.deepEqual(parsePanels({ panels: [{ ...row('A_1-b'), extra: 'drop' }] }), [{ ...row('A_1-b'), catalog: 0 }]);
  assert.deepEqual(parsePanels({ panels: [{ ...row('x'), catalog: 7 }] }), [{ ...row('x'), catalog: 7 }]);
  const bad = { catalog: { panels: [{ ...row('x'), catalog: -1 }] }, catalogText: { panels: [{ ...row('x'), catalog: '7' }] }, notArray: { panels: { length: 0, map: () => [] } }, tooMany: { panels: Array.from({ length: 201 }, (_, i) => row(`p${i}`)) },
    state: { panels: [row('x', 'online')] }, duplicate: { panels: [row('x'), row('x')] }, title: { panels: [{ ...row('x'), title: 7 }] },
    entryId: { panels: [row('../x')] }, longTitle: { panels: [row('x', 'reachable', 'x'.repeat(257))] } };
  for (const [name, value] of Object.entries(bad)) assert.throws(() => parsePanels(value), undefined, name);
});

test('only the embed view root URL yields a token', () => {
  assert.equal(embedToken(url(TOKEN)), TOKEN);
  for (const value of [`https://evil.example${url(TOKEN)}`, url('a'.repeat(42)), `${url(TOKEN)}x`, `/api/other/embed/${TOKEN}/`, null]) {
    assert.equal(embedToken(value), null, String(value));
  }
});

test('copy is keyed, markup carries no text and the frame is a titled iframe sandboxed without the same origin', async () => {
  markup.length = 0;
  const { $ } = await mount(fakeHass());
  assert.doesNotMatch(markup[0].replace(/<style>[^]*?<\/style>/, ''), />\s*[^<\s]/, 'fixed markup contains no copy');
  assert.equal($('#add-label').textContent, SIDEBAR_MESSAGES.addPanel);
  assert.equal($('#settings').getAttribute('aria-label'), SIDEBAR_MESSAGES.integrationSettings);
  assert.equal($('#settings').getAttribute('title'), SIDEBAR_MESSAGES.integrationSettings);
  assert.equal($('#github').getAttribute('aria-label'), SIDEBAR_MESSAGES.community);
  assert.equal($('#github').getAttribute('title'), SIDEBAR_MESSAGES.community);
  assert.equal($('#github').getAttribute('href'), null);
  assert.equal($('#device').getAttribute('aria-label'), SIDEBAR_MESSAGES.showDevice);
  assert.equal($('#device').getAttribute('title'), SIDEBAR_MESSAGES.device);
  assert.equal($('#frame').getAttribute('title'), SIDEBAR_MESSAGES.frameTitle);
  assert.deepEqual($('#frame').getAttribute('sandbox').split(' ').sort(), ['allow-downloads', 'allow-forms', 'allow-modals', 'allow-popups', 'allow-popups-to-escape-sandbox', 'allow-scripts']);
});

test('a non-administrator sees the admin message and no WebSocket call is made', async () => {
  const hass = fakeHass({ admin: false });
  const { $, subs } = await mount(hass);
  assert.equal($('#status').textContent, SIDEBAR_MESSAGES.admin);
  assert.equal(subs.length, 0);
  assert.equal(hass.calls, 0);
  assert.deepEqual(waiting(), [], 'nothing waits to ask later');
});

test('panel titles render as text and the first panel opens a session', async () => {
  markup.length = 0;
  const evil = '<img src=x onerror=alert(1)>';
  const hass = fakeHass({ panels: [row('one', 'reachable', evil), row('two', 'unreachable')], dark: true, language: 'de' });
  const { $, subs } = await mount(hass);
  const [all, group] = $('#panels').children;
  assert.equal(all.value, 'all', 'All panels comes first, apart from the panels');
  assert.equal(all.textContent, frontendMessages('allPanels', 'de').allPanels);
  assert.equal(group.tagName, 'optgroup');
  assert.equal(group.getAttribute('label'), frontendMessages('allPanels', 'de').panelsGroup);
  const options = group.children;
  assert.equal(options[0].textContent, evil, 'a reachable panel gets no state suffix');
  assert.equal(options[1].textContent, `two (${frontendMessages('sidebar', 'de').unreachable})`);
  assert.ok(!markup.some(html => html.includes(evil)), 'a title never reaches innerHTML');
  assert.deepEqual(subs.map(s => [s.message, s.options]), [[
    { type: 'panel_assistant/embed_session', entry_id: 'one', language: 'de', theme: 'dark' }, { resubscribe: false }]]);
  assert.equal($('#loading').hidden, false, 'the spinner shows while the session is opening');
  assert.equal($('#loading-text').textContent, openingText(evil, 'de'));
  assert.ok(!markup.some(html => html.includes(evil)), 'the opening panel title never reaches innerHTML either');
  subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  assert.equal($('#frame').getAttribute('src'), url(TOKEN));
  assert.equal($('#status').hidden, true);
  assert.equal($('#loading').hidden, false, 'a URL does not mean the panel page has loaded');
  // A sandboxed document is cross-origin to the sidebar, which cannot read it.
  $('#frame').contentDocument = null;
  $('#frame').contentWindow = frameWindow();
  $('#frame').fire('load');
  assert.equal($('#loading').hidden, false, 'a load alone does not say the document is a page');
  fromWindow($('#frame').contentWindow, { type: 'panel-assistant-ready' });
  assert.equal($('#loading').hidden, true, 'the waiting view clears when the panel page says it loaded');
});

test('an opened event with a foreign URL never loads the frame', async () => {
  const { $, subs } = await mount(fakeHass());
  assert.equal($('#announce').textContent, openingText('one'));
  subs[0].callback({ kind: 'opened', url: 'https://evil.example/' });
  assert.equal($('#frame').getAttribute('src'), null);
  assert.equal($('#status').textContent, SIDEBAR_MESSAGES.failed);
  assert.equal($('#announce').textContent, SIDEBAR_MESSAGES.failed);
  assert.equal($('#failure').hidden, false);
  assert.equal($('#failure-status').textContent, SIDEBAR_MESSAGES.failed);
  assert.equal($('#next-step').textContent, SIDEBAR_MESSAGES.failedNext);
});

test('a reconnect resumes the token and reloads the frame only for a different URL', async () => {
  const hass = fakeHass();
  const { $, subs } = await mount(hass);
  const frame = $('#frame'); let sets = 0;
  const setAttribute = frame.setAttribute.bind(frame);
  frame.setAttribute = (name, value) => { if (name === 'src') sets++; setAttribute(name, value); };
  subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  hass.connection.listeners.get('ready')(); await tick();
  assert.equal(subs[1].message.resume, TOKEN);
  assert.equal(subs[0].unsubscribed, 0, 'a dead subscription is not unsubscribed on the new socket');
  subs[1].callback({ kind: 'opened', url: url(TOKEN) });
  subs[0].callback({ kind: 'opened', url: url(TOKEN2) });
  assert.equal(sets, 1);
  subs[1].callback({ kind: 'opened', url: url(TOKEN2) });
  assert.notEqual($('#frame'), frame, 'a new URL loads in a fresh frame, which adds no history entry');
  assert.equal($('#frame').getAttribute('src'), url(TOKEN2));
});

test('the panel list is one subscription Home Assistant pushes to; an open panel waits on no timer', async () => {
  const hass = fakeHass();
  const { $, subs } = await mount(hass);
  assert.equal(hass.calls, 1);
  assert.deepEqual(hass.lists[0].message, { type: UPDATES_TYPE });
  subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  served($('#frame'), '');
  assert.deepEqual(waiting(), [], 'a shown panel leaves nothing to run later');
  assert.deepEqual(hass.ws, [], 'and asks Home Assistant nothing');
  // A pushed list that changes nothing the picker shows rebuilds nothing and reopens nothing.
  const options = $('#panels').children;
  await hass.push([{ ...row('one'), catalog: 1 }, row('two')]);
  assert.equal($('#panels').children, options);
  assert.equal(subs.length, 1);
  await hass.push([row('one', 'unreachable', 'One'), row('two')]);
  assert.equal($('#panels').children[1].children[0].textContent, `One (${SIDEBAR_MESSAGES.unreachable})`);
  assert.equal(subs[0].unsubscribed, 1, 'a pushed unreachable state ends the session at once');
});

test('a closed session clears the frame, waits for the pushed list and reopens once reachable', async () => {
  const hass = fakeHass();
  const { $, subs } = await mount(hass);
  subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  subs[0].callback({ kind: 'closed', reason: 'entry_unloaded' }); await tick();
  assert.equal($('#frame').getAttribute('src'), null);
  assert.equal(subs.length, 1);
  assert.equal(hass.calls, 1, 'the list is not asked for again');
  assert.equal($('#status').textContent, SIDEBAR_MESSAGES.closed);
  assert.equal($('#failure').hidden, false);
  assert.equal($('#failure-status').textContent, SIDEBAR_MESSAGES.closed);
  assert.equal($('#next-step').textContent, SIDEBAR_MESSAGES.closedNext);
  await hass.push([row('one', 'not_loaded'), row('two')]);
  assert.equal(subs.length, 1);
  await hass.push([row('one'), row('two')]);
  assert.equal(subs.length, 2);
  assert.equal(subs[1].message.resume, undefined);
  assert.equal($('#failure').hidden, true);
  assert.equal(await retry(), 1, 'the retry kept for a list that never came');
  assert.equal(subs.length, 2, 'finds the session already open and opens nothing');
});

test('a close Home Assistant sends no list for is retried once, later', async () => {
  const hass = fakeHass();
  const { subs } = await mount(hass);
  subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  subs[0].callback({ kind: 'closed', reason: 'expired' }); await tick();
  assert.deepEqual(waiting().map(handle => handle.ms), [RETRY_MS]);
  assert.equal(await retry(), 1);
  assert.equal(subs.length, 2);
  assert.equal(subs[1].message.entry_id, 'one');
});

test('a rejected subscription shows a message and is retried later, never sooner', async () => {
  const hass = fakeHass();
  const subscribe = hass.connection.subscribeMessage.bind(hass.connection);
  hass.connection.subscribeMessage = function (callback, message, options) {
    if (message.type === UPDATES_TYPE) return subscribe(callback, message, options);
    const sub = { callback, message }; this.subscriptions.push(sub);
    return Promise.reject({ code: 'not_loaded', message: 'no' });
  };
  const { $, subs } = await mount(hass);
  assert.equal($('#status').textContent, SIDEBAR_MESSAGES.notLoadedBody);
  await tick(); await tick();
  assert.equal(subs.length, 1);
  assert.deepEqual(waiting().map(handle => handle.ms), [RETRY_MS]);
  assert.equal(await retry(), 1);
  assert.equal(subs.length, 2);
});

// Home Assistant refuses every session with this code.
const refusing = code => {
  const hass = fakeHass();
  const subscribe = hass.connection.subscribeMessage.bind(hass.connection);
  hass.connection.subscribeMessage = (callback, message, options) => message.type === UPDATES_TYPE
    ? subscribe(callback, message, options) : Promise.reject({ code, message: 'no' });
  return hass;
};

test('a panel and Panel Assistant that cannot work together name the side to update', async () => {
  for (const [code, name] of [['panel_app_too_old', 'appTooOld'], ['panel_app_too_new', 'appTooNew']]) {
    const { $, panel } = await mount(refusing(code));
    assert.equal($('#failure').hidden, false);
    assert.equal($('#failure-status').textContent, SIDEBAR_MESSAGES[name]);
    assert.equal($('#next-step').textContent, SIDEBAR_MESSAGES[`${name}Next`]);
    assert.equal($('#failure-pill').textContent, SIDEBAR_MESSAGES.pillUpdate);
    assert.equal($('#frame').hidden, true);
    panel.disconnectedCallback();
  }
  assert.match(SIDEBAR_MESSAGES.appTooNewNext, /Panel Assistant.*restart Home Assistant/);
});

test('a panel whose session cannot serve the sidebar shows the retrying failure, not a blank frame', async () => {
  const hass = fakeHass();
  const commands = [];
  const callWS = hass.callWS;
  hass.callWS = message => {
    commands.push(message.type);
    return callWS(message);
  };
  const subscribe = hass.connection.subscribeMessage.bind(hass.connection);
  hass.connection.subscribeMessage = function (callback, message, options) {
    if (message.type === UPDATES_TYPE) return subscribe(callback, message, options);
    const sub = { callback, message }; this.subscriptions.push(sub);
    return Promise.reject({ code: 'panel_unavailable', message: 'The panel cannot be reached now.' });
  };
  const { $, subs } = await mount(hass);
  await tick(); await tick();
  assert.equal($('#failure').hidden, false);
  assert.equal($('#failure-status').textContent, SIDEBAR_MESSAGES.failed);
  assert.equal($('#failure-pill').textContent, SIDEBAR_MESSAGES.pillRetrying);
  assert.equal($('#frame').getAttribute('src'), null);
  // Its session opening is pushed (the rows can read the same), which retries at once.
  await hass.push();
  assert.equal(subs.length, 2);
  assert.equal(await retry(), 1);
  assert.equal(subs.length, 3, 'and the retry it was waiting on tries again too');
  assert.equal(await retry(), 1);
  assert.equal(subs.length, 4, 'consecutive failures keep the existing recovery retry');
  assert.equal(hass.calls, 1, 'the pushed roster keeps its original subscription');
  assert.ok(!commands.includes('panel_assistant/embed_panels'), 'embed retries do not fetch a fresh roster');
});

test('a list subscription Home Assistant refuses says so and subscribes again later', async () => {
  const hass = fakeHass();
  hass.listFails = true;
  const { $, subs } = await mount(hass);
  await tick();
  assert.equal($('#failure').hidden, false);
  assert.equal($('#failure-status').textContent, SIDEBAR_MESSAGES.listFailed);
  assert.equal($('#next-step').textContent, SIDEBAR_MESSAGES.listFailedNext);
  assert.equal($('#failure-pill').textContent, SIDEBAR_MESSAGES.pillNotLoaded);
  assert.equal(subs.length, 0);
  hass.listFails = false;
  assert.equal(await retry(), 1);
  assert.equal(hass.calls, 2);
  assert.equal(subs.length, 1, 'the pushed list opens the panel');
  assert.deepEqual(waiting(), []);
});

test('opening the sidebar shows All panels; choosing a panel opens its session and nothing is remembered', async () => {
  store.clear();
  const hass = fakeHass();
  const { $, subs } = await mount(hass, false, '');
  const sessions = list => list.filter(sub => sub.message.type === 'panel_assistant/embed_session');
  assert.equal($('#panels').value, 'all');
  assert.equal(sessions(subs).length, 0, 'All panels opens no panel session');
  assert.equal($('#all').hidden, false);
  assert.equal($('#all-overview').hidden, false, 'All panels opens at its Overview');
  assert.equal($('#frame').hidden, true);
  $('#panels').fire('change', { target: { value: 'one' } }); await tick();
  assert.equal(sessions(subs)[0].message.entry_id, 'one');
  assert.equal($('#all').hidden, true);
  $('#panels').fire('change', { target: { value: 'all' } }); await tick();
  assert.equal(sessions(subs)[0].unsubscribed, 1);
  assert.equal($('#all').hidden, false);
  assert.deepEqual(pushed.at(-1).slice(2), ['/panel-assistant/all/overview'], 'choosing All panels is a move Back returns from');
  assert.equal(store.size, 0);
  assert.equal(sessions((await mount(fakeHass(), false, '')).subs).length, 0, 'a later visit opens All panels again');
});

test('a device route opens its panel and can change in place', async () => {
  const hass = fakeHass();
  const { panel, $, subs } = await mount(hass, false, '/two');
  assert.equal(subs[0].message.entry_id, 'two');
  assert.equal($('#panels').value, 'two');
  panel.route = { path: '/one' }; await tick();
  assert.equal(subs[0].unsubscribed, 1);
  assert.equal(subs[1].message.entry_id, 'one');
  $('#panels').fire('change', { target: { value: 'two' } }); await tick();
  panel.route = { path: '/one' }; await tick();
  await hass.push();
  assert.equal(subs.length, 3, 'the same route and a pushed list do not undo a manual choice');
  assert.equal($('#panels').value, 'two');
  panel.isConnected = false; panel.disconnectedCallback(); await tick();
  store.clear();
});

test('an unknown device route opens All panels', async () => {
  const { panel, $, subs } = await mount(fakeHass(), false, '/missing');
  assert.equal(subs.filter(sub => sub.message.type === 'panel_assistant/embed_session').length, 0);
  assert.equal($('#panels').value, 'all');
  panel.isConnected = false; panel.disconnectedCallback(); await tick();
});

const CARD = 'cfg-proximity-learning';

test('a Repair link opens its panel at the Configure card once; a reconnect keeps the page', async () => {
  const hass = fakeHass();
  const { $, subs } = await mount(hass, false, `/two/configure/${CARD}`);
  assert.equal(subs[0].message.entry_id, 'two');
  subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  assert.equal($('#frame').getAttribute('src'), `${url(TOKEN)}configure#${CARD}`);
  hass.connection.listeners.get('ready')(); await tick();
  subs[1].callback({ kind: 'opened', url: url(TOKEN) });
  assert.equal($('#frame').getAttribute('src'), `${url(TOKEN)}configure#${CARD}`, 'a resumed session keeps the page');
  subs[1].callback({ kind: 'opened', url: url(TOKEN2) });
  assert.equal($('#frame').getAttribute('src'), `${url(TOKEN2)}configure`, 'a later session keeps the page, not the card');
  store.clear();
});

test('the panel picker keeps the served tab, drops its anchor, and follows later frame navigation', async () => {
  const { $, subs } = await mount(fakeHass(), false, `/one/configure/${CARD}`);
  subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  served($('#frame'), 'configure');
  const first = $('#frame');
  $('#panels').fire('change', { target: { value: 'two' } }); await tick();
  assert.equal(subs[1].message.entry_id, 'two');
  subs[1].callback({ kind: 'opened', url: url(TOKEN2) });
  assert.equal($('#frame').getAttribute('src'), `${url(TOKEN2)}configure`);
  served(first, 'install'); // A late page in the replaced frame cannot replace the tab.
  served($('#frame'), 'entities');
  $('#panels').fire('change', { target: { value: 'one' } }); await tick();
  subs[2].callback({ kind: 'opened', url: url(TOKEN) });
  assert.equal($('#frame').getAttribute('src'), `${url(TOKEN)}entities`);
  served($('#frame'), '');
  served($('#frame'), '../configure');
  $('#panels').fire('change', { target: { value: 'two' } }); await tick();
  subs[3].callback({ kind: 'opened', url: url(TOKEN2) });
  assert.equal($('#frame').getAttribute('src'), url(TOKEN2), 'the default tab and invalid pages never add a path');
  store.clear();
});

test('a list, panel or Entity filter asked for while Home Assistant is away is asked for once, when it is back', async () => {
  const back = async hass => { hass.connection.connected = true; hass.connection.listeners.get('ready')(); await tick(); };
  // The list's first request goes with the connection, and its retry falls due before Home Assistant is back.
  const lost = fakeHass();
  const subscribe = lost.connection.subscribeMessage;
  lost.connection.subscribeMessage = () => Promise.reject(Error('Connection lost'));
  await mount(lost); await tick();
  lost.connection.subscribeMessage = subscribe;
  lost.connection.connected = false;
  await retry();
  await back(lost);
  assert.equal(lost.lists.filter(list => !list.unsubscribed).length, 1);
  for (const [path, type] of [['/two', 'panel_assistant/embed_session'], ['/all/entities', 'panel_assistant/entity_filter/document/subscribe']]) {
    const hass = fakeHass();
    const { panel, subs } = await mount(hass, false, '/all/settings');
    const live = () => subs.filter(sub => sub.message.type === type && !sub.unsubscribed).length;
    hass.connection.connected = false;
    panel.route = { path }; await tick();
    await back(hass);
    assert.equal(live(), 1, type);
    panel.route = { path: '/all/settings' }; await tick();
    assert.equal(live(), 0, `${type} is ended with its page`);
  }
});

test('the panel picker keeps the tab after the sidebar connection resumes', async () => {
  const hass = fakeHass();
  const { $, subs } = await mount(hass, false, '/one');
  subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  served($('#frame'), 'entities');
  hass.connection.listeners.get('ready')(); await tick();
  subs[1].callback({ kind: 'opened', url: url(TOKEN) });
  $('#panels').fire('change', { target: { value: 'two' } }); await tick();
  subs[2].callback({ kind: 'opened', url: url(TOKEN2) });
  assert.equal($('#frame').getAttribute('src'), `${url(TOKEN2)}entities`);
  store.clear();
});

test('a Repair link to the panel already shown opens the card on the same session', async () => {
  const { panel, $, subs } = await mount(fakeHass(), false, '/one');
  subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  served($('#frame'), '');
  panel.route = { path: `/one/configure/${CARD}` }; await tick();
  assert.equal(subs.length, 1);
  assert.equal(subs[0].unsubscribed, 0);
  assert.equal($('#frame').getAttribute('src'), `${url(TOKEN)}configure#${CARD}`);
  store.clear();
});

test('a Repair link falls back safely: unknown panel, another choice, unreachable panel, malformed route', async () => {
  let mounted = await mount(fakeHass(), false, `/missing/configure/${CARD}`);
  assert.equal(mounted.subs.filter(sub => sub.message.type === 'panel_assistant/embed_session').length, 0, 'an unknown panel opens All panels');
  assert.equal(mounted.$('#panels').value, 'all');

  mounted = await mount(fakeHass(), false, `/one/configure/${CARD}`);
  mounted.$('#panels').fire('change', { target: { value: 'two' } }); await tick();
  mounted.subs[1].callback({ kind: 'opened', url: url(TOKEN) });
  assert.equal(mounted.$('#frame').getAttribute('src'), url(TOKEN), 'another panel chosen by hand opens at its first page');

  const hass = fakeHass({ panels: [row('one', 'unreachable')] });
  mounted = await mount(hass, false, `/one/configure/${CARD}`);
  assert.equal(mounted.subs.length, 0);
  assert.equal(mounted.$('#status').textContent, SIDEBAR_MESSAGES.unreachableBody);
  await hass.push([row('one')]);
  mounted.subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  assert.equal(mounted.$('#frame').getAttribute('src'), `${url(TOKEN)}configure#${CARD}`, 'the link waits for the panel to be reachable');

  for (const [path, suffix] of [['/one/unknown/x', ''], ['/one/configure/%22x', 'configure'], ['/one/configure', 'configure']]) {
    mounted = await mount(fakeHass(), false, path);
    mounted.subs[0].callback({ kind: 'opened', url: url(TOKEN) });
    assert.equal(mounted.$('#frame').getAttribute('src'), url(TOKEN) + suffix, path);
  }
  store.clear();
});

test('language or theme changes reopen without resume; other hass updates do not', async () => {
  const hass = fakeHass();
  const { panel, subs } = await mount(hass);
  subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  panel.hass = { ...hass, states: {} }; await tick();
  assert.equal(subs.length, 1);
  assert.equal(hass.calls, 1);
  panel.hass = { ...hass, language: 'fr' }; await tick();
  assert.equal(subs[0].unsubscribed, 1);
  assert.deepEqual([subs[1].message.language, subs[1].message.resume], ['fr', undefined]);
  panel.hass = { ...hass, language: 'fr', themes: { darkMode: true } }; await tick();
  assert.equal(subs[2].message.theme, 'dark');
});

test('unreachable and not-loaded panels open no session; a refresh to reachable does', async () => {
  const hass = fakeHass({ panels: [row('one', 'unreachable')] });
  const { $, subs } = await mount(hass);
  assert.equal($('#status').textContent, SIDEBAR_MESSAGES.unreachableBody);
  await hass.push([row('one', 'not_loaded')]);
  assert.equal($('#status').textContent, SIDEBAR_MESSAGES.notLoadedBody);
  assert.equal(subs.length, 0);
  assert.deepEqual(waiting(), [], 'a panel that cannot open waits for Home Assistant, not a timer');
  await hass.push([row('one')]);
  assert.equal(subs.length, 1);
});

test('a restarting panel shows its reason until the list reports return', async () => {
  const hass = fakeHass({ panels: [{ ...row('one', 'restarting'), reason: 'update' }] });
  const { $, subs } = await mount(hass);
  assert.equal($('#status').textContent, 'Restarting (update)');
  assert.equal(subs.length, 0);
  await hass.push([row('one')]);
  assert.equal(subs.length, 1);
  assert.equal($('#status').hidden, true);
});

test('a restarting panel option carries one bracketed qualifier in every language', async () => {
  for (const language of ['en', 'de']) {
    const { $ } = await mount(fakeHass({ panels: [{ ...row('one', 'restarting', 'Lobby screen'), reason: 'recovery' }], language }));
    const text = $('#panels').children[1].children[0].textContent;
    const status = frontendMessages('sidebar', language).restarting.replace('{reason}', frontendMessages('sidebarReason', language).recovery);
    assert.equal(text, `Lobby screen · ${status}`);
    assert.equal(text.split('(').length - 1, 1);
  }
});

test('an open sidebar observes a short restart and its timeout or return', async () => {
  const hass = fakeHass({ panels: [row('one')] });
  const { $, subs } = await mount(hass);
  assert.equal($('#status').hidden, true);
  // Home Assistant pushes the notice when the panel announces it, so even a short one shows.
  await hass.push([{ ...row('one', 'restarting'), reason: 'settings' }]);
  assert.equal($('#status').textContent, 'Restarting (settings)');
  assert.equal(subs[0].unsubscribed, 1);
  await hass.push([row('one', 'unreachable')]);
  assert.equal($('#status').textContent, SIDEBAR_MESSAGES.unreachableBody);
  await hass.push([row('one')]);
  assert.equal($('#status').hidden, true);
  assert.equal(subs.length, 2);
});

test('empty and invalid lists show their messages', async () => {
  const { $ } = await mount(fakeHass({ panels: [] }));
  assert.equal($('#status').textContent, SIDEBAR_MESSAGES.empty);
  assert.equal($('#add').hidden, false);
  assert.equal($('#device').hidden, true, 'no panel selected, nothing to link to');
  const { $: $$ } = await mount(fakeHass({ panels: [row('x', 'online')] }));
  assert.equal($$('#failure-status').textContent, SIDEBAR_MESSAGES.listFailed);
});

test('a list that cannot be read ends its subscription and is asked for again later', async () => {
  const hass = fakeHass();
  const { $ } = await mount(hass);
  await hass.push('invalid'); await tick();
  assert.equal($('#failure-status').textContent, SIDEBAR_MESSAGES.listFailed);
  assert.equal(hass.lists[0].unsubscribed, 1);
  hass.panels = [row('one')];
  assert.equal(await retry(), 1);
  assert.equal(hass.calls, 2);
  assert.equal($('#failure').hidden, true, 'a readable list clears the failure');
});

test('the device link points at the selected panel and navigates inside Home Assistant', async () => {
  const { panel, $ } = await mount(fakeHass());
  assert.equal($('#device').hidden, false);
  assert.equal($('#device').getAttribute('href'), '/config/devices/device/one-device');
  $('#panels').fire('change', { target: { value: 'two' } }); await tick();
  assert.equal($('#device').getAttribute('href'), '/config/devices/device/two-device');
  let changed;
  window.addEventListener('location-changed', event => { changed = event.detail; }, { once: true });
  let prevented = 0;
  $('#device').fire('click', { button: 0, preventDefault: () => prevented++ });
  assert.equal(prevented, 1);
  assert.deepEqual(pushed.at(-1), [null, '', '/config/devices/device/two-device']);
  assert.deepEqual(changed, { replace: false });
  panel.events.length = 0;
  $('#device').fire('click', { button: 0, ctrlKey: true, preventDefault: () => prevented++ });
  assert.equal(prevented, 1, 'a modified click is left to the browser, not intercepted');
  panel.isConnected = false; panel.disconnectedCallback(); await tick();
  store.clear();
});

test('the device link hides, not falls back to a list, when the selected panel has no device yet', async () => {
  const { $ } = await mount(fakeHass({ panels: [row('one', 'reachable', 'one', null)] }));
  assert.equal($('#device').hidden, true);
  assert.equal($('#device').getAttribute('href'), null);
});

test('disconnect unsubscribes the session and the list, stops the retry and listener, and ignores late lists', async () => {
  const hass = fakeHass();
  const { panel, subs } = await mount(hass);
  subs[0].callback({ kind: 'closed', reason: 'expired' }); await tick();
  const pending = waiting();
  assert.equal(pending.length, 1);
  panel.isConnected = false; panel.disconnectedCallback(); await tick();
  assert.equal(hass.lists[0].unsubscribed, 1);
  assert.equal(pending[0].cleared, true);
  assert.equal(hass.connection.listeners.size, 0);
  const late = fakeHass();
  const second = await mount(late);
  second.panel.isConnected = false; second.panel.disconnectedCallback();
  late.lists[0].callback({ kind: 'panels', panels: [row('one')] }); await tick();
  assert.equal(second.subs.length, 1, 'a list arriving after disconnect opens nothing');
  assert.equal(second.subs[0].unsubscribed, 1);
});

test('a connection change moves the ready listener and reloads the list', async () => {
  const hass = fakeHass();
  const { panel, subs } = await mount(hass);
  const next = fakeHass();
  panel.hass = next; await tick();
  assert.equal(hass.connection.listeners.size, 0);
  assert.deepEqual([...next.connection.listeners.keys()], ['ready']);
  assert.equal(subs[0].unsubscribed, 1);
  assert.equal(hass.lists[0].unsubscribed, 1, 'the old connection\'s list ends');
  assert.equal(next.calls, 1);
});

test('with the ordinary sidebar the menu button follows width and links navigate inside Home Assistant', async () => {
  const { panel, $ } = await mount(fakeHass(), true);
  assert.equal($('#menu').hidden, false);
  assert.equal($('#overflow').hidden, false);
  assert.equal($('#title').hidden, true);
  assert.equal($('#version').hidden, true);
  assert.equal($('#more').getAttribute('role'), 'menu');
  for (const id of ['#device', '#github', '#add', '#settings']) assert.equal($(id).getAttribute('role'), 'menuitem', id);
  $('#menu').fire('click');
  assert.deepEqual([panel.events[0].type, panel.events[0].bubbles, panel.events[0].composed], ['hass-toggle-menu', true, true]);
  panel.narrow = false;
  assert.equal($('#menu').hidden, true);
  assert.equal($('#overflow').hidden, true);
  assert.equal($('#title').hidden, false);
  assert.equal($('#version').hidden, false);
  assert.equal($('#more').getAttribute('role'), null, 'wide, the links are inline, not a menu');
  for (const id of ['#device', '#github', '#add', '#settings']) assert.equal($(id).getAttribute('role'), null, id);
  let changed;
  window.addEventListener('location-changed', event => { changed = event.detail; }, { once: true });
  let prevented = 0;
  $('#add').fire('click', { button: 0, preventDefault: () => prevented++ });
  assert.deepEqual(pushed.at(-1), [null, '', '/config/integrations/dashboard/add?domain=panel_assistant']);
  assert.deepEqual(changed, { replace: false });
  assert.equal(prevented, 1);
  assert.equal($('#settings').getAttribute('href'), '/config/integrations/integration/panel_assistant');
  $('#settings').fire('click', { button: 0, ctrlKey: true, preventDefault: () => prevented++ });
  assert.equal(prevented, 1);
});

test('Community opens from the GitHub icon on desktop and inside the phone menu', async () => {
  const repo = 'https://github.com/panel-assistant/ha-integration';
  for (const narrow of [false, true]) {
    const { panel, $ } = await mount(fakeHass(), narrow);
    const open = () => {
      if (narrow) $('#overflow').fire('click');
      $('#github').fire('click');
      assert.equal($('#more').getAttribute('data-open'), null);
      assert.equal($('#github').getAttribute('aria-expanded'), 'true');
      assert.equal($('#community').getAttribute('data-open'), '');
      assert.equal($('#backdrop').hidden, false);
    };
    open();
    for (const [id, label, href] of [
      ['discussions', 'Discussions', repo + '/discussions'],
      ['discord', 'Discord', 'https://panel-assistant.io/go/discord'],
      ['reportProblem', 'Report a problem', 'https://panel-assistant.io/go/report-issue'],
      ['starGithub', 'Star on GitHub', repo],
    ]) {
      const link = $('#' + id);
      assert.equal(link.textContent, label);
      assert.equal(link.getAttribute('href'), href);
      assert.equal(link.getAttribute('target'), '_blank');
      assert.equal(link.getAttribute('rel'), 'noopener');
    }
    $('#community').fire('click');
    assert.equal($('#github').getAttribute('aria-expanded'), 'false');
    open();
    $('#root').fire('keydown', { key: 'Escape' });
    assert.equal($('#community').getAttribute('data-open'), null);
    open();
    $('#backdrop').fire('click');
    assert.equal($('#backdrop').hidden, true);
    assert.equal($('#community').getAttribute('data-open'), null);
    open();
    panel.narrow = !narrow;
    assert.equal($('#community').getAttribute('data-open'), null);
    assert.equal($('#backdrop').hidden, true);
  }
});

test('on a phone the ellipsis opens the links as a menu that any choice, outside tap or Escape closes', async () => {
  const { panel, $ } = await mount(fakeHass(), true);
  const open = () => $('#more').getAttribute('data-open') !== null;
  const expanded = () => $('#overflow').getAttribute('aria-expanded');
  assert.deepEqual([open(), $('#backdrop').hidden, expanded()], [false, true, 'false']);
  assert.equal($('#overflow').getAttribute('aria-haspopup'), 'menu');
  $('#overflow').fire('click');
  assert.deepEqual([open(), $('#backdrop').hidden, expanded()], [true, false, 'true']);
  $('#overflow').fire('click');
  assert.equal(open(), false, 'the ellipsis toggles');
  $('#overflow').fire('click'); $('#backdrop').fire('click');
  assert.deepEqual([open(), $('#backdrop').hidden], [false, true], 'a tap outside, including over the frame, closes it');
  $('#overflow').fire('click'); $('#root').fire('keydown', { key: 'Enter' });
  assert.equal(open(), true, 'only Escape closes from the keyboard');
  $('#root').fire('keydown', { key: 'Escape' });
  assert.equal(open(), false);
  for (const id of ['#device', '#github', '#add', '#settings']) {
    $('#overflow').fire('click');
    $(id).fire('click', { button: 0, preventDefault() {} });
    assert.equal(open(), false, `${id} closes the menu`);
  }
  $('#overflow').fire('click');
  panel.narrow = false;
  assert.deepEqual([open(), $('#backdrop').hidden, expanded()], [false, true, 'false'], 'widening closes it');
  $('#overflow').fire('click');
  assert.equal(open(), false, 'never opens on a wide screen');
});

test('on a phone the menu button carries Home Assistant\'s notification dot', async () => {
  const hass = { ...fakeHass(), localize: key => key === 'ui.notification_drawer.title' ? 'Notifications' : '' };
  let held = [];
  hass.handlers['persistent_notification/get'] = async () => held;
  const asked = () => hass.ws.filter(message => message.type === 'persistent_notification/get').length;
  const { panel, $ } = await mount(hass, true);
  assert.equal($('#dot').hidden, true);
  held = [{ notification_id: 'a' }];
  await hass.notice('notifications');
  assert.equal($('#dot').hidden, false);
  assert.equal($('#menu').getAttribute('aria-label'), `${SIDEBAR_MESSAGES.menu}, Notifications`, 'the name says what the dot shows');
  panel.hass = { ...hass, language: 'de' }; await tick();
  assert.equal($('#menu').getAttribute('aria-label'), 'Navigation öffnen, Notifications', 'a redraw keeps it');
  panel.hass = { ...hass }; await tick();
  held = [];
  await hass.notice('notifications');
  assert.equal($('#dot').hidden, true);
  assert.equal($('#menu').getAttribute('aria-label'), SIDEBAR_MESSAGES.menu);
  const reads = asked();
  panel.hass = { ...hass }; await hass.push(); await hass.notice('search');
  assert.equal(asked(), reads, 'a state update, a panel list or another notice does not ask');

  // One raised while Home Assistant was away, or while the list was being asked for again.
  held = [{ notification_id: 'b' }];
  hass.connection.listeners.get('ready')(); await tick();
  assert.equal($('#dot').hidden, false);
  held = [];
  hass.lists.at(-1).callback({ kind: 'ended' }); await tick();
  assert.equal($('#dot').hidden, true);

  // One raised just before the subscription stands: no notice will name it.
  const { subscribeMessage } = hass.connection;
  hass.connection.subscribeMessage = (...args) => {
    hass.connection.subscribeMessage = subscribeMessage;
    held = [{ notification_id: 'c' }];
    return subscribeMessage.apply(hass.connection, args);
  };
  hass.connection.listeners.get('ready')(); await tick();
  assert.equal($('#dot').hidden, false);

  // Only the latest answer counts, and a failed one changes nothing.
  const answers = [];
  hass.handlers['persistent_notification/get'] = () => new Promise((resolve, reject) => answers.push({ resolve, reject }));
  await hass.notice('notifications'); await hass.notice('notifications');
  answers[1].resolve([{ notification_id: 'c' }]); await tick();
  answers[0].resolve([]); await tick();
  assert.equal($('#dot').hidden, false);
  await hass.notice('notifications');
  answers[2].reject(Error('lost')); await tick();
  assert.equal($('#dot').hidden, false);

  await hass.notice('notifications');
  panel.narrow = false; await tick();
  assert.equal($('#dot').hidden, true, 'a wide screen normally shows Home Assistant\'s own sidebar, so no dot');
  answers[3].resolve([{ notification_id: 'c' }]); await tick();
  assert.equal($('#dot').hidden, true);
  await hass.notice('notifications');
  assert.equal(answers.length, 4, 'nor does it ask');
  panel.narrow = true; await tick();
  answers[4].resolve([{ notification_id: 'c' }]); await tick();
  assert.equal($('#dot').hidden, false);
  const next = fakeHass();
  next.handlers['persistent_notification/get'] = async () => [];
  panel.hass = next; await tick();
  assert.equal($('#dot').hidden, true, 'a new connection is asked');
  next.handlers['persistent_notification/get'] = async () => [{ notification_id: 'd' }];
  await next.notice('notifications');
  assert.equal($('#dot').hidden, false);
  panel.isConnected = false; panel.disconnectedCallback(); await tick();
  assert.equal($('#dot').hidden, true);
});

// The header's way to Home Assistant's sidebar, with one notification waiting, on All panels and on a panel.
async function sidebarButton(dockedSidebar, narrow) {
  const shown = {};
  for (const [page, path] of [['all panels', ''], ['a panel', '/one']]) {
    const hass = { ...fakeHass(), dockedSidebar };
    hass.handlers['persistent_notification/get'] = async () => [{ notification_id: 'a' }];
    const { $ } = await mount(hass, narrow, path);
    shown[page] = { menu: !$('#menu').hidden, dot: !$('#dot').hidden };
  }
  return shown;
}
const BOTH = { 'all panels': { menu: true, dot: true }, 'a panel': { menu: true, dot: true } };
const NEITHER = { 'all panels': { menu: false, dot: false }, 'a panel': { menu: false, dot: false } };

test('a wide screen beside Home Assistant\'s own sidebar has no menu button, and a phone always has one', async () => {
  for (const shown of ['docked', 'auto']) assert.deepEqual(await sidebarButton(shown, false), NEITHER, shown);
  for (const any of ['docked', 'auto', 'always_hidden']) assert.deepEqual(await sidebarButton(any, true), BOTH, any);
});

// "Always hide the sidebar" in the Home Assistant profile keeps the sidebar closed at any width, and Home
// Assistant's own pages then show their menu button and its dot at any width.
test('a wide screen with the sidebar always hidden has the menu button and its notification dot', async () => {
  assert.deepEqual(await sidebarButton('always_hidden', false), BOTH);
});

test('changing the sidebar preference updates the button and dot without switching to phone layout', async () => {
  const hass = fakeHass();
  hass.handlers['persistent_notification/get'] = async () => [{ notification_id: 'a' }];
  const { panel, $ } = await mount(hass);
  for (const dockedSidebar of ['always_hidden', 'auto']) {
    panel.hass = { ...hass, dockedSidebar }; await tick();
    assert.equal($('#menu').hidden, dockedSidebar === 'auto');
    assert.equal($('#dot').hidden, dockedSidebar === 'auto');
    if (dockedSidebar === 'always_hidden') {
      $('#menu').fire('click');
      assert.equal(panel.events.at(-1).type, 'hass-toggle-menu');
    }
    assert.equal($('#overflow').hidden, true);
    assert.equal($('#title').hidden, false);
    assert.equal($('#version').hidden, false);
    assert.equal($('#more').getAttribute('role'), null);
  }
});

test('a lost connection keeps the list and session; the reconnect subscribes again and resumes', async () => {
  const hass = fakeHass();
  const { $, subs } = await mount(hass);
  subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  hass.connection.listeners.get('ready')(); await tick();
  assert.equal($('#frame').getAttribute('src'), url(TOKEN));
  assert.equal(subs[1].message.resume, TOKEN);
  assert.equal(hass.calls, 2, 'the list is subscribed again on the new socket');
  assert.equal(hass.lists[0].unsubscribed, 0, 'the old socket\'s list is not unsubscribed on the new one');
  hass.lists[0].callback({ kind: 'panels', panels: [] }); await tick();
  assert.equal(subs[1].unsubscribed, 0, 'the old socket\'s list is no longer heard');
  await hass.push('invalid');
  assert.equal($('#failure-status').textContent, SIDEBAR_MESSAGES.listFailed);
});

test('a panel list something else on the page ended is subscribed again once, and the open panel stays', async () => {
  const hass = fakeHass();
  const { $, subs } = await mount(hass);
  subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  served($('#frame'), '');
  const frame = $('#frame');
  hass.lists[0].callback({ kind: 'ended' }); await tick();
  assert.equal(hass.calls, 2);
  assert.equal(hass.lists[0].unsubscribed, 0, 'Home Assistant has already ended it');
  assert.equal(subs.length, 1, 'the panel keeps its session');
  assert.equal($('#frame'), frame);
  assert.equal(frame.getAttribute('src'), url(TOKEN));
  assert.equal($('#failure').hidden, true);
  await hass.push([row('one', 'reachable', 'Renamed'), row('two')]);
  assert.equal($('#panels').children[1].children[0].textContent, 'Renamed');
});

test('a panel list the sidebar ended itself is not subscribed again', async () => {
  const hass = fakeHass();
  const { panel } = await mount(hass);
  panel.isConnected = false; panel.disconnectedCallback(); await tick();
  assert.equal(hass.lists[0].unsubscribed, 1);
  hass.lists[0].callback({ kind: 'ended' }); await tick();
  assert.equal(hass.calls, 1);
});

test('a panel session something else on the page ended is resumed with its page kept', async () => {
  const hass = fakeHass();
  const { $, subs } = await mount(hass);
  subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  served($('#frame'), '');
  const frame = $('#frame');
  subs[0].callback({ kind: 'ended' }); await tick();
  assert.equal(subs.length, 2);
  assert.equal(subs[1].message.resume, TOKEN);
  assert.equal(subs[0].unsubscribed, 0, 'Home Assistant has already ended it');
  // The connection never went, so what the page asks for meanwhile is passed on and it is told nothing.
  const target = frame.contentWindow, told = target.posted.length;
  hass.handlers['panel_assistant/ui'] = () => ({ command_id: 'c1', outcome: 'applied' });
  fromWindow(target, { type: RELAY_TYPE, frame: { kind: 'command', command_id: 'c1', channel: 'brightness', value: 1 } }); await tick();
  assert.deepEqual(target.posted.slice(told).map(([message]) => message), [{ type: RELAY_TYPE, frame: { command_id: 'c1', outcome: 'applied' } }]);
  subs[1].callback({ kind: 'opened', url: url(TOKEN) });
  assert.equal(target.posted.length, told + 1);
  assert.equal($('#frame'), frame);
  assert.equal(frame.getAttribute('src'), url(TOKEN));
  assert.equal(frame.dataset.ready, 'true');
});

test('the top menu shows the integration version and build from the panel config, as text', () => {
  assert.equal(versionText({ version: '0.2.1', build: 62 }), '0.2.1 build 62');
  assert.equal(versionText({ version: '0.3.0b1', build: 0 }), '0.3.0b1 build 0');
  for (const config of [undefined, {}, { version: '0.2.1' }, { build: 62 }, { version: '0.2.1', build: '62' },
    { version: '0.2.1', build: -1 }, { version: '0.2.1', build: 1.5 }, { version: '<b>1</b>', build: 62 }, { version: '', build: 62 }]) {
    assert.equal(versionText(config), '', JSON.stringify(config));
  }
  const element = new PanelAssistantSidebar();
  const shown = element.shadowRoot.querySelector('#version');
  assert.equal(shown.textContent, '');
  element.panel = { config: { version: '0.2.1', build: 62 } };
  assert.equal(shown.textContent, '0.2.1 build 62');
  assert.equal(element.panel.config.build, 62);
  element.panel = { config: { version: '0.2.1', build: 'x' } };
  assert.equal(shown.textContent, '');
});

test('the loading spinner names the opening panel, as text, with a safe fallback', () => {
  assert.equal(openingText('Example Panel'), 'Opening Example Panel…');
  assert.equal(openingText('<b>evil</b>'), 'Opening <b>evil</b>…');
  for (const title of [undefined, null, 7, {}]) assert.equal(openingText(title), 'Opening …', String(title));
});

// The authoritative English catalogue proves every presentation key is wired.
// Every key drives real component output, and every rendered string traces back to a
// key, so a renamed, deleted or unwired key fails here instead of shipping silently.
test('every SIDEBAR_MESSAGES key renders through the real component; nothing is unkeyed or unresolved', async () => {
  const observed = new Set();
  const seen = text => {
    assert.equal(typeof text, 'string', 'a keyed string must resolve to a string, not a missing key');
    assert.ok(text.length > 0, 'a keyed string must not be empty');
    assert.ok(!text.includes('undefined'), `rendered text leaked a missing key: "${text}"`);
    observed.add(text);
  };

  // Header copy: fixed markup carries no text of its own (proven above); every piece is
  // assigned from SIDEBAR_MESSAGES at construction.
  const bare = new PanelAssistantSidebar();
  const header = bare.shadowRoot.querySelectorAll('[data-message]');
  for (const id of ['setup-title', 'setup-share', 'setup-report', 'setup-dismiss']) {
    seen(bare.shadowRoot.querySelector('#' + id).textContent);
  }
  for (const key of ['title', 'choosePanel', 'addPanel', 'loadingHint', 'pillOpening']) {
    const element = header.find(e => e.dataset.message === key);
    assert.ok(element, `no data-message element for "${key}"`);
    seen(element.textContent);
  }
  seen(bare.shadowRoot.querySelector('#menu').getAttribute('aria-label'));
  seen(bare.shadowRoot.querySelector('#overflow').getAttribute('aria-label'));
  for (const key of ['showDevice', 'community', 'discussions', 'discord', 'reportProblem', 'starGithub', 'integrationSettings']) {
    assert.ok(header.find(e => e.dataset.message === key), `no menu label for "${key}"`);
    seen(header.find(e => e.dataset.message === key).textContent);
  }
  seen(bare.shadowRoot.querySelector('#settings').getAttribute('aria-label'));
  seen(bare.shadowRoot.querySelector('#github').getAttribute('aria-label'));
  seen(bare.shadowRoot.querySelector('#device').getAttribute('title'));
  seen(bare.shadowRoot.querySelector('#frame').getAttribute('title'));
  bare.narrow = true;
  seen(bare.shadowRoot.querySelector('#add-label').textContent);

  // Panel option labels: reachable, unreachable and not_loaded together.
  const entries = [['a', 'reachable'], ['b', 'unreachable'], ['c', 'not_loaded']];
  {
    const hass = fakeHass({ panels: entries.map(([id, state]) => row(id, state)) });
    const { $ } = await mount(hass);
    const options = $('#panels').children[1].children;
    entries.forEach(([id, state], i) => {
      if (state === 'reachable') { assert.equal(options[i].textContent, id, 'reachable gets no suffix'); return; }
      const label = SIDEBAR_MESSAGES[state];
      assert.equal(typeof label, 'string', `SIDEBAR_MESSAGES.${state} must be a string`);
      assert.ok(label.length > 0, `SIDEBAR_MESSAGES.${state} must not be empty`);
      assert.equal(options[i].textContent, `${id} (${label})`);
      observed.add(label);
    });
    // The selected (first, reachable) panel just opened a session: the spinner, not #status.
    assert.equal($('#status').hidden, true);
    assert.equal($('#loading').hidden, false);
    seen($('#loading-text').textContent);
  }

  // Every other status branch #render() can take.
  seen((await mount(fakeHass({ admin: false }))).$('#status').textContent);
  {
    const hass = fakeHass();
    hass.panels = 'invalid';
    const { $ } = await mount(hass);
    seen($('#status').textContent);
    seen($('#failure-pill').textContent);
  }
  seen((await mount(fakeHass({ panels: [] }))).$('#status').textContent);
  seen((await mount(fakeHass({ panels: [row('one', 'unreachable')] }))).$('#status').textContent);
  seen((await mount(fakeHass({ panels: [row('one', 'not_loaded')] }))).$('#status').textContent);
  {
    const { $ } = await mount(fakeHass({ panels: [{ ...row('one', 'restarting'), reason: 'update' }] }));
    const text = $('#loading-text').textContent;
    seen($('#loading-hint').textContent);
    assert.equal(text, SIDEBAR_MESSAGES.restarting.replace('{reason}', 'update'));
    seen(text);
  }
  {
    const { $, subs } = await mount(fakeHass());
    subs[0].callback({ kind: 'opened', url: 'https://evil.example/' });
    seen($('#status').textContent);
    seen($('#next-step').textContent);
    seen($('#failure-pill').textContent);
  }
  {
    const hass = fakeHass();
    const { $, subs } = await mount(hass);
    subs[0].callback({ kind: 'opened', url: url(TOKEN) });
    hass.panels = [row('one', 'not_loaded'), row('two')];
    subs[0].callback({ kind: 'closed', reason: 'entry_unloaded' }); await tick();
    seen($('#status').textContent);
    seen($('#failure-pill').textContent);
  }

  // versionLabel is a template, not a literal; prove it separately.
  assert.equal(versionText({ version: '1.2.3', build: 9 }),
    SIDEBAR_MESSAGES.versionLabel.replace('{version}', '1.2.3').replace('{build}', '9'));

  for (const state of ['unreachable', 'not_loaded']) {
    const { $ } = await mount(fakeHass({ panels: [row('one', state)] }));
    seen($('#failure-pill').textContent);
    seen($('#pickles-story').textContent);
    seen($('#next-step').textContent);
  }
  for (const code of ['panel_app_too_old', 'panel_app_too_new']) {
    const { $ } = await mount(refusing(code));
    for (const part of ['#failure-status', '#next-step', '#failure-pill']) seen($(part).textContent);
  }
  {
    const hass = fakeHass(); hass.listFails = true;
    seen((await mount(hass)).$('#next-step').textContent);
  }
  {
    const hass = fakeHass(); const { $, subs } = await mount(hass);
    hass.panels = [row('one', 'not_loaded')];
    subs[0].callback({ kind: 'closed', reason: 'entry_unloaded' }); await tick();
    seen($('#next-step').textContent);
  }

  for (const [key, value] of Object.entries(SIDEBAR_MESSAGES)) {
    // The connection details and Ask the developer are exercised in their own cases.
    if (key.startsWith('connection') || key.startsWith('report')) continue;
    if (key === 'versionLabel' || key === 'opening' || key === 'restarting') continue;
    assert.ok(observed.has(value), `SIDEBAR_MESSAGES.${key} ("${value}") was never rendered by the sidebar`);
  }
});

const ISSUE = 'https://github.com/panel-assistant/ha-integration/issues/new?title=Panel+problem';
const choose = ($, id) => {
  for (const name of ['#report-automatic', '#report-manual']) $(name).checked = name === id;
  $(id).fire('change');
};

const write = ($, text) => { $('#report-message').value = text; $('#report-message').fire('input'); };
const SEND = 'panel_assistant/sidebar_report/send', COPY = 'panel_assistant/sidebar_report/copy';

test('Ask the developer sends the message with the shown panel on one Submit and shows its reference', async t => {
  const hass = fakeHass();
  const copied = [];
  const clipboard = Object.getOwnPropertyDescriptor(navigator, 'clipboard');
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: {
    async writeText(value) { copied.push(value); },
  } });
  t.after(() => {
    if (clipboard) Object.defineProperty(navigator, 'clipboard', clipboard);
    else delete navigator.clipboard;
  });
  let complete;
  hass.handlers[SEND] = () => new Promise(resolve => { complete = resolve; });
  const { $ } = await mount(hass);
  hass.ws.length = 0;
  assert.equal($('#ask').getAttribute('title'), 'Ask the developer');
  $('#ask').fire('click');
  assert.equal($('#report-dialog').open, true);
  assert.equal($('#report-title').textContent, 'Ask the developer');
  assert.equal($('#report-automatic').checked, true);
  assert.equal($('#report-manual').checked, false);
  assert.equal($('#report-message-label').textContent, SIDEBAR_MESSAGES.reportMessageOptional);
  assert.equal($('#report-disclosure').textContent, SIDEBAR_MESSAGES.reportSendsPanel);
  write($, '  Lovely screensaver ');
  assert.deepEqual(hass.ws, [], 'nothing is asked or sent before Submit');
  $('#send-report').fire('click');
  $('#send-report').fire('click');
  assert.equal($('#report-status').textContent, SIDEBAR_MESSAGES.reportSending);
  assert.equal($('#report-how').disabled, true);
  assert.deepEqual(hass.ws, [{ type: SEND, message: 'Lovely screensaver', entry_id: 'one', connection: false }]);
  complete({ reference: 'PA-123456', issue_url: ISSUE }); await tick();
  assert.equal($('#report-title').textContent, SIDEBAR_MESSAGES.reportSentTitle);
  assert.equal($('#report-support').hidden, true);
  assert.equal($('#report-result').hidden, false);
  assert.match($('#report-receipt').textContent, /PA-123456/);
  assert.match($('#report-quote').textContent, /PA-123456/);
  assert.equal($('#report-issue').getAttribute('href'), ISSUE);
  $('#copy-reference').fire('click'); await tick();
  assert.deepEqual(copied, ['PA-123456']);
  assert.equal($('#report-status').textContent, SIDEBAR_MESSAGES.reportCopied);
  $('#close-report').fire('click');
  assert.equal($('#report-dialog').open, false);
  $('#ask').fire('click');
  assert.equal($('#report-message').value, '', 'a message that was sent does not come back');
});

test('with All panels only a message can go, and the page says so', async () => {
  const hass = fakeHass();
  hass.handlers[SEND] = () => ({ reference: 'PA-123456', issue_url: ISSUE });
  const { $ } = await mount(hass, false, '/all');
  hass.ws.length = 0;
  $('#ask').fire('click');
  assert.equal($('#report-message-label').textContent, SIDEBAR_MESSAGES.reportMessage);
  assert.equal($('#report-disclosure').textContent, SIDEBAR_MESSAGES.reportSendsMessage);
  assert.equal($('#send-report').disabled, true);
  write($, '   ');
  assert.equal($('#send-report').disabled, true);
  write($, 'An idea');
  assert.equal($('#send-report').disabled, false);
  $('#send-report').fire('click'); await tick();
  assert.deepEqual(hass.ws.filter(({ type }) => type === SEND), [{ type: SEND, message: 'An idea' }]);
  assert.equal($('#report-result').hidden, false);
});

test('a panel that does not open sends its connection report, also when that changes while writing', async () => {
  const hass = fakeHass({ panels: [row('one', 'unreachable')] });
  hass.handlers[SEND] = () => { throw new Error('offline'); };
  const { $ } = await mount(hass);
  assert.equal($('#open-report').textContent, 'Ask the developer');
  assert.equal($('#open-report').hidden, false);
  $('#open-report').fire('click');
  assert.equal($('#report-disclosure').textContent, SIDEBAR_MESSAGES.reportSendsConnection);
  $('#send-report').fire('click'); await tick();
  await hass.push([row('one')]);
  assert.equal($('#report-disclosure').textContent, SIDEBAR_MESSAGES.reportSendsPanel);
  $('#send-report').fire('click'); await tick();
  assert.deepEqual(hass.ws.filter(({ type }) => type === SEND).map(request => request.connection), [true, false]);
});

test('Manual shows the text to copy and sends nothing', async t => {
  const hass = fakeHass();
  hass.handlers[COPY] = () => ({ report: 'Note and report' });
  const { $ } = await mount(hass);
  $('#ask').fire('click');
  write($, 'Note');
  choose($, '#report-manual');
  $('#send-report').fire('click'); await tick();
  assert.equal($('#report-title').textContent, SIDEBAR_MESSAGES.reportCopyTitle);
  assert.equal($('#report-copy').hidden, false);
  assert.equal($('#report-fuller').hidden, false);
  assert.equal($('#report-support').hidden, true);
  assert.equal($('#report-text').value, 'Note and report');
  assert.equal($('#send-report').hidden, true);
  $('#copy-report').fire('click'); await tick();
  assert.equal($('#report-text').selected, true, 'without a clipboard the text is selected instead');
  assert.equal($('#report-status').textContent, SIDEBAR_MESSAGES.reportSelected);
  assert.deepEqual(hass.ws.filter(({ type }) => type.includes('sidebar_report')),
    [{ type: COPY, message: 'Note', entry_id: 'one', connection: false }]);
  $('#close-report').fire('click');
  $('#ask').fire('click');
  assert.equal($('#report-automatic').checked, true, 'Automatic is marked again the next time');
  assert.equal($('#report-support').hidden, false);
  assert.equal($('#report-message').value, 'Note', 'a message not copied yet is still there');
  const clipboard = Object.getOwnPropertyDescriptor(navigator, 'clipboard');
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { async writeText() {} } });
  t.after(() => {
    if (clipboard) Object.defineProperty(navigator, 'clipboard', clipboard);
    else delete navigator.clipboard;
  });
  choose($, '#report-manual');
  $('#send-report').fire('click'); await tick();
  $('#copy-report').fire('click'); await tick();
  $('#close-report').fire('click');
  $('#ask').fire('click');
  assert.equal($('#report-message').value, '', 'a copied message does not come back');
});

test('a reachable panel whose page never speaks sends its connection report', async () => {
  const hass = fakeHass();
  hass.handlers[SEND] = () => ({ reference: 'PA-123456', issue_url: ISSUE });
  const { $, subs } = await mount(hass);
  subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  $('#frame').contentDocument = null;
  $('#frame').contentWindow = frameWindow();
  $('#frame').fire('load');
  timeouts.findLast(({ ms }) => ms === 2000).fn();
  assert.equal($('#failure-status').textContent, SIDEBAR_MESSAGES.failed);
  $('#ask').fire('click');
  assert.equal($('#report-disclosure').textContent, SIDEBAR_MESSAGES.reportSendsConnection);
  $('#send-report').fire('click'); await tick();
  assert.deepEqual(hass.ws.filter(({ type }) => type === SEND), [{ type: SEND, message: '', entry_id: 'one', connection: true }]);
});

// Home Assistant refuses a connection report on a panel that is not loaded, so it must never be asked for one.
test('every way a page can fail asks for the report Home Assistant can make', async () => {
  const sessions = {
    opening: () => {},
    closed: sub => sub.callback({ kind: 'closed', reason: 'entry_unloaded' }),
    failed: sub => sub.callback({ kind: 'opened', url: 'https://evil.example/' }),
  };
  for (const [name, happen] of Object.entries(sessions)) for (const state of ['reachable', 'unreachable', 'restarting', 'not_loaded']) {
    const hass = fakeHass();
    hass.handlers[SEND] = () => ({ reference: 'PA-123456', issue_url: ISSUE });
    const { $, subs } = await mount(hass);
    happen(subs[0]);
    if (state !== 'reachable') await hass.push([{ ...row('one', state), ...(state === 'restarting' ? { reason: 'update' } : {}) }]);
    $('#ask').fire('click');
    const drawn = $('#report-disclosure').textContent;
    $('#send-report').fire('click'); await tick();
    const [{ connection }] = hass.ws.filter(({ type }) => type === SEND);
    const expected = state === 'unreachable' || (state !== 'not_loaded' && name === 'closed') || (state === 'reachable' && name === 'failed');
    assert.equal(connection, expected, `${name}, ${state}`);
    assert.equal(drawn, SIDEBAR_MESSAGES[expected ? 'reportSendsConnection' : 'reportSendsPanel'], `${name}, ${state}`);
  }
});

test('a failed send keeps the message, where Submit tries again and Manual still works', async () => {
  const hass = fakeHass();
  const { $ } = await mount(hass);
  $('#ask').fire('click');
  write($, 'My draft');
  // A refusal, or a receipt without a valid reference or GitHub's own address.
  for (const answer of [() => { throw new Error('send_failed'); }, () => ({ reference: 'PA-012345', issue_url: ISSUE }),
    () => ({ reference: 'PA-123456', issue_url: 'https://evil.example/' })]) {
    hass.handlers[SEND] = answer;
    $('#send-report').fire('click'); await tick();
    assert.equal($('#report-error').hidden, false);
    assert.equal($('#report-error').textContent, SIDEBAR_MESSAGES.reportFailed);
    assert.equal($('#report-result').hidden, true);
    assert.equal($('#report-message').value, 'My draft');
    assert.equal($('#report-automatic').checked, true);
    assert.equal($('#send-report').disabled, false);
  }
  choose($, '#report-manual');
  hass.handlers[COPY] = () => { throw new Error('offline'); };
  $('#send-report').fire('click'); await tick();
  assert.equal($('#report-error').textContent, SIDEBAR_MESSAGES.reportLoadFailed);
  $('#close-report').fire('click');
  $('#ask').fire('click');
  assert.equal($('#report-error').hidden, true);
  assert.equal($('#report-message').value, 'My draft', 'closing does not lose what was not sent');
});

test('a message only cancelled is still there when the dialog opens again on the same page', async () => {
  const { $ } = await mount(fakeHass());
  $('#ask').fire('click');
  write($, 'My draft');
  $('#close-report').fire('click');
  $('#ask').fire('click');
  assert.equal($('#report-dialog').open, true);
  assert.equal($('#report-message').value, 'My draft');
});

// Home Assistant takes this page out when another of its pages opens or its browser tab has been hidden for five
// minutes, and on return builds a new one for the same person on the same connection.
test('a message not sent yet is still there after going to another page or browser tab and back', async () => {
  const found = {};
  for (const [way, leave] of Object.entries({
    'cancelled, then another Home Assistant page': $ => $('#close-report').fire('click'),
    'left open in a hidden browser tab': () => {},
  })) {
    const hass = fakeHass();
    const first = await mount(hass);
    first.$('#ask').fire('click');
    write(first.$, 'My draft');
    leave(first.$);
    first.panel.isConnected = false;
    first.panel.disconnectedCallback();
    const { $ } = await mount(hass);
    $('#ask').fire('click');
    assert.equal($('#report-dialog').open, true);
    found[way] = $('#report-message').value;
  }
  assert.deepEqual(found, {
    'cancelled, then another Home Assistant page': 'My draft',
    'left open in a hidden browser tab': 'My draft',
  });
});

test('a draft belongs to the signed-in user and connection', async () => {
  const hass = fakeHass();
  const first = await mount(hass);
  first.$('#ask').fire('click');
  write(first.$, 'Private');
  for (const other of [fakeHass(), { ...hass, user: { ...hass.user, id: 'other' } }]) {
    const { $ } = await mount(other);
    $('#ask').fire('click');
    assert.equal($('#report-message').value, '');
  }
});

test('a send completed after leaving clears only the submitted draft', async () => {
  for (const edit of ['', 'New draft']) {
    const hass = fakeHass();
    let complete;
    hass.handlers[SEND] = () => new Promise(resolve => { complete = resolve; });
    const { $, panel } = await mount(hass);
    $('#ask').fire('click');
    write($, 'First draft');
    $('#send-report').fire('click');
    panel.isConnected = false;
    panel.disconnectedCallback();
    const second = await mount(hass);
    second.$('#ask').fire('click');
    if (edit) write(second.$, edit);
    complete({ reference: 'PA-123456', issue_url: ISSUE }); await tick();
    assert.equal(second.$('#report-message').value, edit, 'the already reopened dialog');
    second.$('#close-report').fire('click');
    const last = await mount(hass);
    last.$('#ask').fire('click');
    assert.equal(last.$('#report-message').value, edit);
  }
});

test('Escape waits for a message being sent, and a panel that leaves takes its report with it', async () => {
  const hass = fakeHass();
  let complete;
  hass.handlers[SEND] = () => new Promise(resolve => { complete = resolve; });
  const { $, panel } = await mount(hass);
  let prevented = 0;
  const escape = () => $('#report-dialog').fire('cancel', { preventDefault() { prevented++; } });
  $('#ask').fire('click');
  write($, 'About one');
  $('#send-report').fire('click');
  escape();
  assert.equal(prevented, 1, 'the browser does not close the dialog itself');
  assert.equal($('#report-dialog').open, true, 'the reference is still to come');
  $('#panels').fire('change', { target: { value: 'two' } }); await tick();
  assert.equal($('#report-dialog').open, false);
  $('#ask').fire('click');
  complete({ reference: 'PA-123456', issue_url: ISSUE }); await tick();
  assert.equal($('#report-message').value, '', 'the message has been sent');
  assert.equal($('#report-result').hidden, true, "the first panel's reference stays off the second panel's report");
  assert.equal($('#send-report').hidden, false);
  escape();
  assert.equal($('#report-dialog').open, false);
  panel.hass = { ...hass, user: { ...hass.user, id: 'someone-else' } };
  assert.equal($('#report-message').value, '', "another person does not see the first one's message");
});

test('both ways in open the same dialog, and only an administrator has them', async () => {
  for (const narrow of [false, true]) {
    const { $ } = await mount(fakeHass(), narrow);
    for (const id of ['#ask', '#ask-menu']) {
      if (narrow) $('#overflow').fire('click');
      if (id === '#ask-menu') $('#github').fire('click');
      assert.equal($(id).hidden, false);
      assert.equal($(id).getAttribute('role'), narrow || id === '#ask-menu' ? 'menuitem' : null);
      $(id).fire('click');
      assert.equal($('#backdrop').hidden, true, 'the menu closes');
      assert.equal($('#report-dialog').open, true);
      $('#close-report').fire('click');
    }
    assert.equal($('#reportProblem').hidden, true);
  }
  const hass = fakeHass(); hass.user = { ...hass.user, is_admin: false };
  const { $ } = await mount(hass);
  assert.equal($('#ask').hidden, true);
  assert.equal($('#ask-menu').hidden, true);
  assert.equal($('#reportProblem').hidden, false, 'the plain GitHub link stays');
});

test('page failures show Pickles, a real diagnostic and a next step; recovery clears them', async () => {
  for (const [state, diagnostic, next] of [
    ['unreachable', 'unreachableBody', 'unreachableNext'],
    ['not_loaded', 'notLoadedBody', 'notLoadedNext'],
  ]) {
    const hass = fakeHass({ panels: [row('one', state, '<img src=x onerror=alert(1)>')] });
    const { $, panel } = await mount(hass);
    assert.equal($('#failure').hidden, false);
    assert.equal($('#pickles').getAttribute('src'), '/panel_assistant/usb/pickles.svg');
    assert.equal($('#pickles-story').textContent, SIDEBAR_MESSAGES.picklesStory);
    assert.equal($('#failure-status').textContent, SIDEBAR_MESSAGES[diagnostic]);
    assert.equal($('#next-step').textContent, SIDEBAR_MESSAGES[next]);
    assert.equal($('#frame').hidden, true);
    await hass.push([row('one')]);
    assert.equal($('#failure').hidden, true);
    assert.equal($('#next-step').textContent, '');
    panel.disconnectedCallback();
  }
  for (const hass of [fakeHass({ admin: false }), fakeHass({ panels: [] }),
    fakeHass({ panels: [{ ...row('one', 'restarting'), reason: 'update' }] }), fakeHass()]) {
    const { $, panel } = await mount(hass);
    assert.equal($('#failure').hidden, true);
    panel.disconnectedCallback();
  }
});

const connectionText = $ => ['poll', 'session', 'attempt'].map(part => $(`#connection-${part}`).textContent).join(' ').trim();

test('a pushed unreachable panel shows its last successful poll, missing session and timed-out address', async t => {
  const now = Date.parse('2026-11-27T14:05:00Z');
  t.mock.method(Date, 'now', () => now);
  const connection = {
    live_session: false,
    last_success: '2026-11-27T14:00:00Z',
    attempt: { address: 'panel.local:8888', outcome: 'timeout', raw: 'private exception detail' },
  };
  const hass = fakeHass({ panels: [row('one')] });
  const { $, panel, subs } = await mount(hass);
  t.after(() => panel.disconnectedCallback());

  await hass.push([{ ...row('one', 'unreachable'), connection }]);
  assert.equal($('#failure').hidden, false);
  assert.equal($('#failure-status').textContent, SIDEBAR_MESSAGES.unreachableBody);
  assert.equal($('#connection-details').hidden, false);
  let text = connectionText($);
  assert.match(text, /last successful (?:health check|poll)/i);
  const localTime = new Intl.DateTimeFormat('en', { dateStyle: 'medium', timeStyle: 'short' })
    .format(Date.parse(connection.last_success));
  assert.ok(text.includes(localTime), 'the last successful health check includes its local date and time');
  assert.match(text, /5 (?:m\b|min\b|minutes?\b)/i);
  assert.match(text, /(?:no live session|session.{0,30}(?:not|no|disconnected))/i);
  assert.match(text, /panel\.local:8888/);
  assert.match(text, /timed out/i);
  assert.doesNotMatch(text, /private exception detail|last_success|live_session|\btimeout\b/);

  await hass.push([{
    ...row('one', 'unreachable'),
    connection: { ...connection, attempt: { address: 'panel.local:8888', outcome: 'refused' } },
  }]);
  text = connectionText($);
  assert.match(text, /refused/i);
  assert.doesNotMatch(text, /timed out/i, 'new evidence replaces the previous failure while still unreachable');

  await hass.push([{ ...row('one'), connection: { ...connection, live_session: true } }]);
  subs.at(-1).callback({ kind: 'opened', url: url(TOKEN) });
  served($('#frame'), '');
  assert.equal($('#frame').hidden, false);
  assert.equal($('#failure').hidden, true);
  assert.equal($('#connection-details').hidden, true);
});

test('the age of the last answer counts up on one timer, which ends with the sidebar', async t => {
  let now = Date.parse('2026-11-27T14:05:00Z');
  t.mock.method(Date, 'now', () => now);
  const connection = { live_session: false, last_success: '2026-11-27T14:00:00Z', attempt: null };
  const hass = fakeHass({ panels: [{ ...row('one', 'unreachable'), connection }] });
  const { $, panel } = await mount(hass);
  const ageing = () => timeouts.filter(handle => handle.ms === 1000 && !handle.cleared);
  await hass.push([{ ...row('one', 'unreachable', 'renamed'), connection }]);
  assert.equal(ageing().length, 1, 'drawing again replaces the timer');
  now += 3600_000;
  const [due] = ageing();
  due.cleared = true; // spent
  due.fn();
  assert.match($('#connection-poll').textContent, /1 (?:h\b|hr\b|hours?\b)/i);
  panel.isConnected = false; panel.disconnectedCallback();
  assert.equal(ageing().length, 0);
});

test('a reachable address with a refused sidebar embed shows its connection evidence', async t => {
  const connection = { live_session: true, last_success: null, attempt: null };
  const hass = fakeHass({ panels: [{ ...row('one'), connection }] });
  const subscribe = hass.connection.subscribeMessage.bind(hass.connection);
  hass.connection.subscribeMessage = (callback, message, options) => message.type === UPDATES_TYPE
    ? subscribe(callback, message, options)
    : Promise.reject({ code: 'panel_unavailable', message: 'private WebSocket failure' });
  const { $, panel } = await mount(hass);
  t.after(() => panel.disconnectedCallback());

  assert.equal($('#failure').hidden, false);
  assert.equal($('#frame').getAttribute('src'), null);
  assert.equal($('#connection-details').hidden, false);
  const text = connectionText($);
  assert.match(text, /no successful (?:health check|poll)/i);
  assert.match(text, /(?:a live session|session.{0,30}(?:open|connected))/i);
  assert.match(text, /no direct health check/i);
  assert.doesNotMatch(text, /no live session|private WebSocket failure/);
});

test('sidebar language switching redraws navigation, accessibility, restart reasons and failure recovery while preserving selection', async () => {
  const { frontendMessages, formatFrontendMessage } = await import('../src/frontend-localization.mjs');
  for (const state of ['unreachable', 'not_loaded', 'restarting']) {
    const panels = [row('other'), { ...row('chosen', state, 'Panel <b>$&</b>'), ...(state === 'restarting' ? { reason: 'settings' } : {}) }];
    const hass = fakeHass({ panels });
    const { panel, $ } = await mount(hass, true, '/chosen');
    const initialCalls = hass.calls;
    for (const language of [...Object.keys(FRONTEND_TRANSLATIONS), 'cs-CZ', 'pt_br-u-nu-latn', 'pt', 'pt-PT']) {
      panel.hass = { ...hass, language };
      await tick();
      const messages = frontendMessages('sidebar', language);
      assert.equal($('#panels').value, 'chosen');
      assert.equal(hass.calls, initialCalls, 'language changes do not refetch or change the selected panel');
      assert.equal($('#menu').getAttribute('aria-label'), messages.menu);
      assert.equal($('#frame').getAttribute('title'), messages.frameTitle);
      assert.equal($('#settings').getAttribute('title'), messages.integrationSettings);
      assert.equal($('#device').getAttribute('aria-label'), messages.showDevice);
      assert.equal($('#device').getAttribute('title'), messages.device);
      const status = state === 'restarting' ? formatFrontendMessage(messages.restarting, { reason: frontendMessages('sidebarReason', language).settings }) : messages[state];
      assert.equal($('#panels').children[1].children[1].textContent, state === 'restarting' ? `Panel <b>$&</b> · ${status}` : `Panel <b>$&</b> (${status})`);
      if (state === 'restarting') assert.equal($('#status').textContent, status);
      else {
        assert.equal($('#failure-status').textContent, messages[state === 'unreachable' ? 'unreachableBody' : 'notLoadedBody']);
        assert.equal($('#next-step').textContent, messages[state === 'unreachable' ? 'unreachableNext' : 'notLoadedNext']);
      }
    }
    panel.disconnectedCallback();
  }
});

test('an administrator waiting for the first panel list sees localized loading rather than a refusal', async () => {
  const { frontendMessages } = await import('../src/frontend-localization.mjs');
  const hass = fakeHass({ language: 'de' });
  hass.holdList = true;
  const { panel, $ } = await mount(hass);
  assert.equal($('#status').hidden, true);
  assert.equal($('#loading').hidden, false);
  assert.equal($('#loading-text').textContent, '');
  assert.equal($('#loading-text').hidden, true);
  assert.equal($('#loading-hint').textContent, frontendMessages('sidebar', 'de').loadingHint);
  panel.hass = { ...hass, language: 'fr' };
  assert.equal($('#loading-text').textContent, '');
  assert.equal($('#loading-hint').textContent, frontendMessages('sidebar', 'fr').loadingHint);
  assert.equal($('#menu').getAttribute('aria-label'), frontendMessages('sidebar', 'fr').menu);
  await hass.push([row('one', 'unreachable')]);
  assert.equal($('#loading').hidden, true);
  assert.equal($('#failure-status').textContent, frontendMessages('sidebar', 'fr').unreachableBody);
  panel.disconnectedCallback();
});

test('the shared card follows Home Assistant light or dark, and each failure names its state in the pill', async () => {
  const hass = fakeHass({ dark: true, panels: [row('one', 'unreachable'), row('two', 'not_loaded')] });
  const { panel, $ } = await mount(hass);
  assert.equal(panel.getAttribute('theme'), 'dark');
  assert.equal($('#failure-pill').textContent, SIDEBAR_MESSAGES.pillUnreachable);
  panel.hass = { ...hass, themes: { darkMode: false } };
  assert.equal(panel.getAttribute('theme'), 'light');
  $('#panels').fire('change', { target: { value: 'two' } }); await tick();
  assert.equal($('#failure-pill').textContent, SIDEBAR_MESSAGES.pillNotLoaded);
  await hass.push([row('one'), row('two')]);
  assert.equal($('#failure').hidden, true);
  assert.equal($('#failure-pill').textContent, '', 'a recovered panel keeps no stale state word');
  panel.disconnectedCallback();
});

// The frame's window as the sidebar sees it, recording what is posted to it.
async function relaying(hass) {
  const relayed = [];
  const list = hass.callWS;
  hass.callWS = message => {
    if (message.type !== 'panel_assistant/ui') return list(message);
    const call = { message }; relayed.push(call);
    return new Promise((resolve, reject) => { call.resolve = resolve; call.reject = reject; });
  };
  const mounted = await mount(hass, false, '/one');
  mounted.subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  const target = frameWindow();
  mounted.$('#frame').contentWindow = target;
  return { ...mounted, relayed, target };
}

test('the relay answers its own frame only and ignores every other source', async () => {
  const hass = fakeHass();
  const { relayed, target } = await relaying(hass);
  const request = { kind: 'manage', command_id: 'r1', op: 'perf', args: {} };
  fromWindow(frameWindow(), { type: RELAY_TYPE, frame: request });
  fromWindow(null, { type: RELAY_TYPE, frame: request });
  fromWindow(target, { type: 'other', frame: request });
  fromWindow(target, { type: RELAY_TYPE });
  await tick();
  assert.equal(relayed.length, 0);

  fromWindow(target, { type: RELAY_TYPE, frame: request }); await tick();
  assert.deepEqual(relayed.map(call => call.message), [{ type: 'panel_assistant/ui', entry_id: 'one', request }]);
  relayed[0].resolve({ command_id: 'r1', outcome: 'applied', result: { cpu: 1 } }); await tick();
  assert.deepEqual(target.posted, [[{ type: RELAY_TYPE, frame: { command_id: 'r1', outcome: 'applied', result: { cpu: 1 } } }, '*']]);

  // A request the relay rejects still answers, so the page's request fails rather than hangs.
  fromWindow(target, { type: RELAY_TYPE, frame: { ...request, command_id: 'r2' } }); await tick();
  relayed[1].reject(Object.assign(Error('no session'), { code: 'panel_unavailable' })); await tick();
  assert.deepEqual(target.posted[1][0], { type: RELAY_TYPE, frame: { command_id: 'r2', outcome: 'failed', code: 'failed' } });
});

// The browser names no source for what a page posts while it is being left, and a page posts its unsubscribes
// then: those must still end the subscriptions, or the panel holds them until it refuses new ones.
test('a page that is being left still ends its subscriptions, and nothing else is taken from it', async () => {
  const hass = fakeHass();
  const { subs, relayed, target } = await relaying(hass);
  fromWindow(target, { type: RELAY_TYPE, frame: { kind: 'manage', command_id: 's1', op: 'subscribe', args: { family: 'perf' } } }); await tick();
  fromWindow(target, { type: RELAY_TYPE, frame: { kind: 'manage', command_id: 's2', op: 'subscribe', args: { family: 'health' } } }); await tick();
  const unsubscribe = id => ({ type: RELAY_TYPE, frame: { kind: 'manage', command_id: `u${id}`, op: 'unsubscribe', args: { subscription: id } } });
  const posted = target.posted.length;

  fromWindow(null, unsubscribe('s1')); await tick();
  assert.equal(subs[1].unsubscribed, 1);
  assert.equal(target.posted.length, posted, 'the answer would reach the next page, which never asked');

  fromWindow(null, unsubscribe('s2'), 'http://elsewhere.example');
  fromWindow(null, unsubscribe('s2'), 'http://ha.example');
  fromWindow(null, { type: RELAY_TYPE, frame: { kind: 'manage', command_id: 'r9', op: 'perf', args: {} } });
  await tick();
  assert.equal(subs[2].unsubscribed, 0, 'another origin ends nothing');
  assert.equal(relayed.length, 0, 'a gone page sends no request');
});

test('a reconnect that reloads the frame posts no open signal, and supersedes an earlier close', async () => {
  const hass = fakeHass();
  const { subs, target } = await relaying(hass);
  fromWindow(target, { type: RELAY_TYPE, frame: { kind: 'manage', command_id: 's1', op: 'subscribe', args: { family: 'perf' } } }); await tick();
  subs[1].callback({ closed: true });
  hass.connection.listeners.get('ready')(); await tick();
  subs[2].callback({ kind: 'opened', url: url(TOKEN2) });
  await hass.push();
  assert.equal(target.posted.filter(([message]) => message.open).length, 0);
});

test('what the page asks for while Home Assistant is away is refused at once, never sent when it is back', async () => {
  const hass = fakeHass();
  const { subs, relayed, target } = await relaying(hass);
  const ask = frame => fromWindow(target, { type: RELAY_TYPE, frame });
  hass.connection.connected = false;
  for (const frame of [{ kind: 'manage', command_id: 's1', op: 'subscribe', args: { family: 'perf' } }, { kind: 'command', command_id: 'c1', channel: 'brightness', value: 1 }]) {
    ask(frame); await tick();
    assert.deepEqual(target.posted.at(-1)[0], { type: RELAY_TYPE, frame: { command_id: frame.command_id, outcome: 'failed', code: 'failed' } });
  }
  hass.connection.connected = true;
  hass.connection.listeners.get('ready')(); await tick();
  assert.equal(relayed.length, 0);
  assert.equal(subs.filter(sub => sub.message.type === 'panel_assistant/ui').length, 0);
  // The page is told its link closed and then that it is open, and asks again itself.
  subs.at(-1).callback({ kind: 'opened', url: url(TOKEN) });
  assert.deepEqual(target.posted.slice(-2).map(([message]) => message), [{ type: RELAY_TYPE, closed: true }, { type: RELAY_TYPE, open: true }]);
});

test('relayed subscriptions forward updates, close on reconnect and end with the frame', async () => {
  const hass = fakeHass();
  let { panel, subs, target, $ } = await relaying(hass);
  const subscribe = { kind: 'manage', command_id: 's1', op: 'subscribe', args: { family: 'perf' } };
  fromWindow(target, { type: RELAY_TYPE, frame: subscribe }); await tick();
  assert.deepEqual([subs[1].message, subs[1].options], [{ type: 'panel_assistant/ui', entry_id: 'one', request: subscribe }, { resubscribe: false }]);
  const update = { subscription: 's1', observations: [{ channel: 'perf', state: 'known', value: 1 }] };
  subs[1].callback(update);
  assert.deepEqual(target.posted.at(-1)[0], { type: RELAY_TYPE, frame: update });

  // The panel's session ended: the page is told its subscriptions closed, and to reopen
  // them once the list shows the panel reachable again; only once.
  subs[1].callback({ closed: true });
  assert.deepEqual(target.posted.at(-1)[0], { type: RELAY_TYPE, closed: true });
  await hass.push();
  assert.deepEqual(target.posted.at(-1)[0], { type: RELAY_TYPE, open: true });
  const reopened = target.posted.length;
  await hass.push();
  assert.equal(target.posted.length, reopened);

  // A reconnect drops every relayed subscription without ending it on the new socket.
  fromWindow(target, { type: RELAY_TYPE, frame: { ...subscribe, command_id: 's2' } }); await tick();
  hass.connection.listeners.get('ready')(); await tick();
  assert.deepEqual(target.posted.at(-1)[0], { type: RELAY_TYPE, closed: true });
  assert.equal(subs[2].unsubscribed, 0);

  // The resumed session keeps the frame's URL, so the page is not reloaded: it is told to reopen.
  subs[3].callback({ kind: 'opened', url: url(TOKEN) });
  assert.deepEqual(target.posted.at(-1)[0], { type: RELAY_TYPE, open: true });

  // The page's own unsubscribe, a panel change and a disconnect each end the browser's subscription.
  fromWindow(target, { type: RELAY_TYPE, frame: { ...subscribe, command_id: 's3' } }); await tick();
  fromWindow(target, { type: RELAY_TYPE, frame: { kind: 'manage', command_id: 'u', op: 'unsubscribe', args: { subscription: 's3' } } }); await tick();
  assert.equal(subs[4].unsubscribed, 1);
  assert.deepEqual(target.posted.at(-1)[0], { type: RELAY_TYPE, frame: { command_id: 'u', outcome: 'applied' } });
  fromWindow(target, { type: RELAY_TYPE, frame: { ...subscribe, command_id: 's4' } }); await tick();
  panel.route = { path: '/two' }; await tick();
  assert.equal(subs[5].unsubscribed, 1);
  subs[6].callback({ kind: 'opened', url: url(TOKEN2) });
  target = $('#frame').contentWindow;
  fromWindow(target, { type: RELAY_TYPE, frame: { ...subscribe, command_id: 's5' } }); await tick();
  panel.isConnected = false; panel.disconnectedCallback(); await tick();
  assert.equal(subs[7].unsubscribed, 1);
  // An update for a subscription that ended reaches no frame.
  const posted = target.posted.length;
  subs[5].callback(update);
  assert.equal(target.posted.length, posted);
});

test('a page whose panel session dropped is told to reopen when the session is back, not while it is away', async () => {
  const hass = fakeHass();
  const { subs, target } = await relaying(hass);
  const ask = async command_id => {
    fromWindow(target, { type: RELAY_TYPE, frame: { kind: 'manage', command_id, op: 'subscribe', args: { family: 'perf' } } });
    await tick();
  };
  await ask('s1');

  // The session ends while the panel still answers polls: Home Assistant closes the subscription, then
  // pushes a list that still reads reachable, and refuses a subscribe until the session is back.
  const subscribe = hass.connection.subscribeMessage;
  hass.connection.subscribeMessage = function (callback, message, options) {
    return message.type === 'panel_assistant/ui'
      ? Promise.reject(Object.assign(Error('away'), { code: 'panel_unavailable' }))
      : subscribe.call(this, callback, message, options);
  };
  subs[1].callback({ closed: true });
  await hass.push([{ ...row('one'), connection: { live_session: false, last_success: null, attempt: null } }, row('two')]);
  await ask('s2');
  assert.deepEqual(target.posted.at(-1)[0], { type: RELAY_TYPE, frame: { command_id: 's2', outcome: 'failed', code: 'failed' } });

  // The session is back: Home Assistant leaves the connection evidence out of the row.
  hass.connection.subscribeMessage = subscribe;
  await hass.push([row('one'), row('two')]);
  assert.deepEqual(target.posted.at(-1)[0], { type: RELAY_TYPE, open: true }, 'the page reopens at once, not at its next retry');
  assert.equal(target.posted.filter(([message]) => message.open).length, 1, 'and is not told so while the panel is away');
});

test('a relayed subscription ended by its number opens again with the page\'s others, and one the page ended says nothing', async () => {
  const { subs, target } = await relaying(fakeHass());
  const relayed = () => subs.filter(sub => sub.message.type === 'panel_assistant/ui');
  for (const id of ['s1', 's2', 's3']) fromWindow(target, { type: RELAY_TYPE, frame: { kind: 'manage', command_id: id, op: 'subscribe', args: { family: id } } });
  await tick();

  // Home Assistant's server says its last word on every end, before it answers it: the page's own is no news to it.
  fromWindow(target, { type: RELAY_TYPE, frame: { kind: 'manage', command_id: 'u', op: 'unsubscribe', args: { subscription: 's1' } } }); await tick();
  const posted = target.posted.length;
  relayed()[0].callback({ kind: 'ended' });
  assert.equal(target.posted.length, posted);

  relayed()[1].callback({ kind: 'ended' }); await tick();
  assert.deepEqual(target.posted.slice(posted).map(([message]) => message), [{ type: RELAY_TYPE, closed: true }, { type: RELAY_TYPE, open: true }]);
  assert.deepEqual(relayed().map(sub => sub.unsubscribed), [1, 0, 1], 'the page opens them all again, so the ones left are ended');
  relayed()[2].callback({ kind: 'ended' });
  assert.equal(target.posted.length, posted + 2);
});

function signInWindows(t, blocked = false) {
  const original = window.open;
  const opened = [];
  window.open = (url, target) => {
    if (blocked) return null;
    const popup = { url, target, opener: window, closed: false, destinations: [], close() { this.closed = true; } };
    popup.location = { replace(destination) { popup.destinations.push(destination); } };
    opened.push(popup);
    return popup;
  };
  t.after(() => { if (original === undefined) delete window.open; else window.open = original; });
  return opened;
}

const startSignIn = (target, command_id = 'oauth') => fromWindow(target, {
  type: RELAY_TYPE, frame: { kind: 'manage', command_id, op: 'ha.oauth.start', args: { ha_url: 'https://ha.example' } },
});

test('a sidebar Reconnect reserves a detached tab before the panel answers, then opens authorization', async t => {
  const opened = signInWindows(t);
  const { relayed, target } = await relaying(fakeHass());
  startSignIn(target);
  assert.equal(opened.length, 1, 'the tab is reserved synchronously during the frame request');
  assert.equal(opened[0].opener, null);
  assert.equal(opened[0].url, '');
  assert.equal(opened[0].target, '_blank');
  assert.deepEqual(opened[0].destinations, [], 'no destination exists until the panel responds');
  await tick();
  const reply = { command_id: 'oauth', outcome: 'applied', result: { authorization_url: 'https://ha.example/auth/authorize?state=one-use' } };
  relayed[0].resolve(reply); await tick();
  assert.deepEqual(opened[0].destinations, [reply.result.authorization_url]);
  assert.equal(opened[0].closed, false);
  assert.deepEqual(target.posted.at(-1), [{ type: RELAY_TYPE, frame: reply }, '*']);
});

test('a sign-in asked for while Home Assistant is away fails without opening a tab', async t => {
  const opened = signInWindows(t);
  const hass = fakeHass();
  const { relayed, target } = await relaying(hass);
  hass.connection.connected = false;
  startSignIn(target); await tick();
  assert.equal(opened.length, 0);
  assert.equal(relayed.length, 0);
  assert.deepEqual(target.posted.at(-1)[0], { type: RELAY_TYPE, frame: { command_id: 'oauth', outcome: 'failed', code: 'failed' } });
});

test('a refused or interrupted sign-in closes its reserved sidebar tab', async t => {
  const opened = signInWindows(t);
  const { relayed, target } = await relaying(fakeHass());
  startSignIn(target, 'refused'); await tick();
  relayed[0].resolve({ command_id: 'refused', outcome: 'refused', result: { error: 'invalid-panel-origin' } }); await tick();
  assert.equal(opened[0].closed, true);
  assert.deepEqual(opened[0].destinations, []);
  startSignIn(target, 'interrupted'); await tick();
  relayed[1].reject(Error('connection closed')); await tick();
  assert.equal(opened[1].closed, true);
  assert.deepEqual(opened[1].destinations, []);
  assert.equal(target.posted.at(-1)[0].frame.outcome, 'failed');
});

test('panel-supplied script, data, relative and malformed destinations never run in the sidebar sign-in tab', async t => {
  const opened = signInWindows(t);
  const { relayed, target } = await relaying(fakeHass());
  for (const [index, authorization_url] of ['javascript:alert(document.domain)', 'data:text/html,<script>alert(1)</script>', '/auth/authorize', 'not a URL', undefined].entries()) {
    startSignIn(target, `invalid-${index}`); await tick();
    relayed[index].resolve({ command_id: `invalid-${index}`, outcome: 'applied', result: { authorization_url } }); await tick();
    assert.equal(opened[index].closed, true, String(authorization_url));
    assert.deepEqual(opened[index].destinations, [], String(authorization_url));
  }
});

test('a blocked sidebar popup still returns the authorization URL for the page fallback', async t => {
  const opened = signInWindows(t, true);
  const { relayed, target } = await relaying(fakeHass());
  startSignIn(target); await tick();
  const reply = { command_id: 'oauth', outcome: 'applied', result: { authorization_url: 'http://ha.example/auth/authorize' } };
  relayed[0].resolve(reply); await tick();
  assert.equal(opened.length, 0);
  assert.deepEqual(target.posted.at(-1), [{ type: RELAY_TYPE, frame: reply }, '*']);
});

test('switching panels closes a pending sign-in tab when the old panel finally answers', async t => {
  const opened = signInWindows(t);
  const { panel, relayed, target } = await relaying(fakeHass());
  startSignIn(target); await tick();
  panel.route = { path: '/two' }; await tick();
  const posted = target.posted.length;
  relayed[0].resolve({ command_id: 'oauth', outcome: 'applied', result: { authorization_url: 'https://ha.example/auth/authorize' } }); await tick();
  assert.equal(opened[0].closed, true);
  assert.deepEqual(opened[0].destinations, []);
  assert.equal(target.posted.length, posted, 'the old answer cannot reach the new panel page');
});

test('a foreign window cannot make the sidebar open a sign-in tab', async t => {
  const opened = signInWindows(t);
  const { relayed } = await relaying(fakeHass());
  startSignIn(frameWindow()); await tick();
  assert.equal(opened.length, 0);
  assert.equal(relayed.length, 0);
});


test('the device icon adds only its own entry: Back returns to the entry naming the selected panel and served tab', async () => {
  const { panel, $, subs } = await mount(fakeHass(), false, '/one');
  const first = $('#frame');
  $('#panels').fire('change', { target: { value: 'two' } }); await tick();
  subs[1].callback({ kind: 'opened', url: url(TOKEN) });
  served($('#frame'), '');
  moved($('#frame'), 'entities');
  served($('#frame'), 'entities');
  served(first, 'configure');
  served($('#frame'), '../config');
  assert.equal(replaced.at(-1)[2], '/panel-assistant/two/entities', 'the current entry is the panel at its served tab');
  const before = pushed.length;
  $('#device').fire('click', { button: 0, preventDefault() {} });
  assert.deepEqual(pushed.slice(before).map(args => args[2]), ['/config/devices/device/two-device']);
  panel.isConnected = false; panel.disconnectedCallback(); await tick(); store.clear();
});

test('legacy panel Profile bookmarks open the native Profiles tab', async () => {
  const { panel, $, subs } = await mount(fakeHass(), false, '/one/profiles');
  assert.equal($('#panels').value, 'all');
  assert.equal($('#all-profiles').hidden, false);
  assert.equal($('#frame').getAttribute('src'), null);
  assert.equal(subs.length, 0);
  assert.equal(replaced.at(-1)[2], '/panel-assistant/all/profiles');

  panel.route = { path: '/one' }; await tick();
  subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  panel.route = { path: '/one/profiles/managed' }; await tick();
  assert.equal($('#all-profiles').hidden, false);
  assert.equal($('#frame').getAttribute('src'), null);
  assert.equal(subs[0].unsubscribed, 1);
  assert.equal(replaced.at(-1)[2], '/panel-assistant/all/profiles');
  panel.disconnectedCallback(); store.clear();
});

test('served tabs replace the reload route without adding history or accepting stale pages', async () => {
  const { panel, $, subs } = await mount(fakeHass(), false, '/one/configure/voice');
  subs[0].callback({ kind: 'opened', url: url(TOKEN) });
  const before = replaced.length, historyBefore = pushed.length;
  for (const page of ['configure', 'profiles', 'entities', 'install', 'logs', '']) served($('#frame'), page);
  assert.deepEqual(replaced.slice(before).map(args => args[2]),
    ['configure/voice', 'entities', 'install', ''].map(page => '/panel-assistant/one' + (page ? '/' + page : '')),
    'the card a route named stays in the address until the frame leaves its page');
  const first = $('#frame');
  $('#panels').fire('change', { target: { value: 'two' } }); await tick();
  subs[1].callback({ kind: 'opened', url: url(TOKEN2) });
  served($('#frame'), 'entities');
  const count = replaced.length;
  served(first, 'install');
  served($('#frame'), '../config');
  assert.equal(replaced.length, count);
  assert.equal(replaced.at(-1)[2], '/panel-assistant/two/entities');
  assert.deepEqual(pushed.slice(historyBefore).map(args => args[2]), ['/panel-assistant/two'],
    'only the picker adds an entry; tab reporting adds none');
  panel.disconnectedCallback(); store.clear();
});

test('Configure preferences are shared by panels and survive remount with foreign messages ignored', async () => {
  store.clear();
  const value = { advanced: true, descriptions: false, revealed: ['Display'], filter: 'brightness' };
  let mounted = await relaying(fakeHass());
  fromWindow(frameWindow(), { type: 'panel-assistant-config-view', value });
  fromWindow(mounted.target, { type: 'panel-assistant-config-view', read: true });
  assert.deepEqual(mounted.target.posted.at(-1)?.[0], { type: 'panel-assistant-config-view', value: null });
  fromWindow(mounted.target, { type: 'panel-assistant-config-view', value });
  mounted.$('#panels').fire('change', { target: { value: 'two' } }); await tick();
  mounted.subs[1].callback({ kind: 'opened', url: url(TOKEN2) });
  mounted.target = mounted.$('#frame').contentWindow;
  fromWindow(mounted.target, { type: 'panel-assistant-config-view', read: true });
  assert.deepEqual(mounted.target.posted.at(-1)[0], { type: 'panel-assistant-config-view', value });
  mounted.panel.disconnectedCallback();
  mounted = await relaying(fakeHass());
  fromWindow(mounted.target, { type: 'panel-assistant-config-view', value: { advanced: 'yes', descriptions: false, revealed: [], filter: '' } });
  fromWindow(mounted.target, { type: 'panel-assistant-config-view', read: true });
  assert.deepEqual(mounted.target.posted.at(-1)[0], { type: 'panel-assistant-config-view', value });
  mounted.panel.disconnectedCallback(); store.clear();
});

test('a stored Configure view a page has read outlives the storage', async t => {
  const value = { advanced: true, descriptions: false, revealed: [], filter: '' };
  store.set('ha-paneld.configure.view.v1', JSON.stringify(value));
  t.after(() => store.delete('ha-paneld.configure.view.v1'));
  const { panel, target } = await relaying(fakeHass());
  const read = () => {
    fromWindow(target, { type: 'panel-assistant-config-view', read: true });
    return target.posted.at(-1)?.[0].value;
  };
  assert.deepEqual(read(), value);
  t.mock.method(localStorage, 'getItem', () => { throw Error('denied'); });
  assert.deepEqual(read(), value);
  panel.disconnectedCallback();
});

test('storage refusal still retains Configure preferences while switching panels', async t => {
  const mounted = await relaying(fakeHass());
  t.mock.method(localStorage, 'getItem', () => { throw Error('denied'); });
  t.mock.method(localStorage, 'setItem', () => { throw Error('denied'); });
  const value = { advanced: false, descriptions: false, revealed: [], filter: '' };
  fromWindow(mounted.target, { type: 'panel-assistant-config-view', value });
  mounted.$('#panels').fire('change', { target: { value: 'two' } }); await tick();
  mounted.subs[1].callback({ kind: 'opened', url: url(TOKEN2) });
  mounted.target = mounted.$('#frame').contentWindow;
  fromWindow(mounted.target, { type: 'panel-assistant-config-view', read: true });
  assert.deepEqual(mounted.target.posted.at(-1)?.[0], { type: 'panel-assistant-config-view', value });
  mounted.panel.disconnectedCallback();
});
