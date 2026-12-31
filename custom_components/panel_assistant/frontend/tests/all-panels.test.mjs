import test from 'node:test';
import assert from 'node:assert/strict';
import { markup, pushed, replaced, tick, row, fakeHass, mount, leaveSettings } from './fixtures/sidebar-harness.mjs';
import { frontendMessages } from '../src/frontend-localization.mjs';
import { ALL_PANELS_MARKUP } from '../src/all-panels.mjs';
import { eventTime, RECORD_CAP } from '../src/logs-view.mjs';

const M = frontendMessages('allPanels', 'en');
const EVIL = '<b>Kitchen</b>';

function view({ destination = 'home_assistant', logs = 'sending', saved = [] } = {}) {
  return {
    policy: { destination, host: '', port: 514, app_level: 5, system_level: 0, also_home_assistant: false },
    saved,
    panels: [{ entry_id: 'one', title: EVIL, logs }, { entry_id: 'two', title: 'Office', logs }],
  };
}

function withPolicy(hass, value = view()) {
  hass.handlers['panel_assistant/fleet_log_policy'] = () => structuredClone(value);
  return hass;
}

const record = (entry_id, panel, seconds, changes = {}) => ({
  entry_id, panel, sequence: seconds, timestamp: `2026-11-11T12:00:${String(seconds).padStart(2, '0')}.000Z`,
  source: 'app', priority: 5, tag: 'Transport', pid: 10, message: `${entry_id} at ${seconds}`, ...changes,
});

const lines = $ => $('#log-list').children.map(line => line.children.map(part => part.textContent));
const click = (element, event = {}) => { let prevented = false; element.fire('click', { button: 0, preventDefault: () => { prevented = true; }, ...event }); return prevented; };
const logSubs = subs => subs.filter(sub => sub.message.type === 'panel_assistant/fleet_logs');

test('the All panels Logs tab shows two panels\' lines newest first and filters them', async () => {
  markup.length = 0;
  const hass = withPolicy(fakeHass({ panels: [row('one', 'reachable', EVIL), row('two', 'reachable', 'Office')] }));
  const { $, subs } = await mount(hass, false, '/all/logs');
  await tick();
  assert.equal($('#panels').value, 'all');
  assert.equal($('#all').hidden, false);
  assert.equal($('#all-logs').hidden, false);
  assert.equal($('#all-settings').hidden, true);
  assert.equal($('#tab-logs').getAttribute('class'), 'active');
  assert.equal($('#tab-logs').getAttribute('href'), '/panel-assistant/all/logs');
  assert.equal(subs.filter(sub => sub.message.type === 'panel_assistant/embed_session').length, 0);
  const [logs] = logSubs(subs);
  assert.deepEqual([logs.message, logs.options], [{ type: 'panel_assistant/fleet_logs' }, { resubscribe: false }]);

  logs.callback({ kind: 'backlog', epoch: 'router-one', records: [record('one', EVIL, 1), record('two', 'Office', 3, { source: 'system', priority: 6, tag: 'Zygote', pid: 77 })] });
  assert.deepEqual(lines($), [
    [eventTime('2026-11-11T12:00:03.000Z'), 'Office', 'system E/Zygote(77)', 'two at 3'],
    [eventTime('2026-11-11T12:00:01.000Z'), EVIL, 'app W/Transport(10)', 'one at 1'],
  ]);
  assert.equal($('#log-list').children[0].getAttribute('class'), 'lg-line lg-E');
  // A live batch joins in time order, even when it carries a line older than one shown.
  logs.callback({ kind: 'records', epoch: 'router-one', records: [record('one', EVIL, 4), record('one', EVIL, 2, { priority: 4 })] });
  assert.deepEqual(lines($).map(line => line[3]), ['one at 4', 'two at 3', 'one at 2', 'one at 1']);
  assert.ok(!markup.some(html => html.includes(EVIL)), 'panel text never reaches markup');

  $('#log-panel').fire('change', { target: { value: 'two' } });
  assert.deepEqual(lines($).map(line => line[3]), ['two at 3']);
  $('#log-panel').fire('change', { target: { value: '' } });
  $('#log-source').fire('change', { target: { value: 'app' } });
  assert.deepEqual(lines($).map(line => line[3]), ['one at 4', 'one at 2', 'one at 1']);
  $('#log-priority').fire('change', { target: { value: '5' } });
  assert.deepEqual(lines($).map(line => line[3]), ['one at 4', 'one at 1']);
  $('#log-source').fire('change', { target: { value: '' } });
  $('#log-priority').fire('change', { target: { value: '6' } });
  assert.deepEqual(lines($).map(line => line[3]), ['two at 3']);
  $('#log-panel').fire('change', { target: { value: 'one' } });
  assert.deepEqual(lines($), []);
  assert.equal($('#logs-empty').hidden, false);
  assert.equal($('#logs-empty').textContent, M.logsEmpty);
  const panelChoices = $('#log-panel').children.map(option => [option.value, option.textContent]);
  assert.deepEqual(panelChoices, [['', M.allPanels], ['one', EVIL], ['two', 'Office']]);

  // A malformed or oversized delivery is bounded and never breaks the view.
  logs.callback({ kind: 'records', epoch: 'router-one', records: [{ entry_id: 'one' }, null, ...Array.from({ length: RECORD_CAP + 10 }, (_, n) => record('one', EVIL, 5, { message: `bulk ${n}` }))] });
  $('#log-panel').fire('change', { target: { value: '' } });
  $('#log-priority').fire('change', { target: { value: '2' } });
  assert.equal($('#log-list').children.length, 1000);
  assert.equal(lines($)[0][3], `bulk ${RECORD_CAP + 9}`);
  $('#log-source').fire('change', { target: { value: 'system' } });
  assert.deepEqual(lines($), [], 'the view keeps only the newest records once it holds its cap');
  $('#log-source').fire('change', { target: { value: '' } });

  // Leaving the tab ends the subscription; coming back opens a fresh one whose backlog replaces the lines.
  assert.equal(click($('#tab-settings')), true);
  await tick();
  assert.equal(logs.unsubscribed, 1);
  assert.deepEqual(pushed.at(-1).slice(2), ['/panel-assistant/all/settings'], 'a tab is a move Back returns from');
  assert.equal($('#all-settings').hidden, false);
  click($('#tab-logs')); await tick();
  const [, again] = logSubs(subs);
  again.callback({ kind: 'backlog', epoch: 'router-one', records: [record('two', 'Office', 9)] });
  assert.deepEqual(lines($).map(line => line[3]), ['two at 9']);
});

test('the Logs tab announces an empty log only after it has been read', async () => {
  const { $, subs } = await mount(withPolicy(fakeHass({ panels: [row('one')] })), false, '/all/logs');
  await tick();
  assert.equal($('#logs-empty').hidden, false);
  assert.equal($('#logs-live').textContent, '');
  const [logs] = logSubs(subs);
  logs.callback({ kind: 'backlog', epoch: 'router-one', records: [] });
  assert.equal($('#logs-live').textContent, M.logsEmpty);
  logs.callback({ kind: 'records', epoch: 'router-one', records: [record('one', 'One', 1)] });
  assert.equal($('#logs-live').textContent, '');
});

test('a policy that sends nothing says so on the Logs tab with a link to Settings', async () => {
  const hass = withPolicy(fakeHass(), view({ destination: 'none', logs: 'off' }));
  const { $ } = await mount(hass, false, '/all/logs');
  await tick();
  assert.equal($('#logs-note').hidden, false);
  assert.equal($('#logs-note-text').textContent, M.logsOff);
  assert.equal($('#logs-note-link').hidden, false);
  assert.equal($('#logs-note-link').textContent, M.openSettings);
  assert.equal(click($('#logs-note-link')), true);
  await tick();
  assert.equal($('#all-settings').hidden, false);
  assert.equal($('#all-logs').hidden, true);

  // With forwarding on, a chosen panel that cannot send says why, without the Settings link.
  const other = withPolicy(fakeHass(), { ...view(), panels: [{ entry_id: 'one', title: 'Hall', logs: 'not_offered' }, { entry_id: 'two', title: 'Office', logs: 'not_connected' }] });
  const second = await mount(other, false, '/all/logs');
  await tick();
  assert.equal(second.$('#logs-note').hidden, true);
  second.$('#log-panel').fire('change', { target: { value: 'one' } });
  assert.equal(second.$('#logs-note-text').textContent, M.logsNotOffered.replace('{panel}', 'Hall'));
  assert.equal(second.$('#logs-note-link').hidden, true);
  second.$('#log-panel').fire('change', { target: { value: 'two' } });
  assert.equal(second.$('#logs-note-text').textContent, M.logsNotConnected.replace('{panel}', 'Office'));
});

const sets = hass => hass.ws.filter(message => message.type === 'panel_assistant/fleet_log_policy/set');
const commit = (element, value) => {
  if (typeof value === 'boolean') element.checked = value; else element.value = value;
  element.fire('input', { target: element });
  element.fire('change', { target: element });
};

test('the Settings tab shows the fleet log policy and applies each row as it is committed', async () => {
  const saved = [{ did: 'd1', panel: 'Office', protocol: 'udp', host: 'logs.lan', port: 5514 }];
  const hass = withPolicy(fakeHass(), view({ destination: 'none', logs: 'off', saved }));
  const { $ } = await mount(hass, false, '/all/settings');
  await tick();
  assert.equal($('#tab-settings').getAttribute('class'), 'active');
  assert.equal($('#log-card-title').textContent, M.logsCard);
  assert.equal($('#log-destination').value, 'none');
  assert.deepEqual($('#log-destination').children.map(option => option.value), ['none', 'home_assistant', 'udp', 'tcp', 'http', 'saved:d1']);
  assert.equal($('#log-destination').children[5].textContent, 'logs.lan:5514 (udp), saved on Office');
  assert.equal($('#log-app-level').value, '5');
  assert.equal($('#log-system-level').value, '0');
  assert.equal($('#row-host').hidden, true);

  assert.ok(!ALL_PANELS_MARKUP.includes('log-save'), 'there is no Save button');
  hass.handlers['panel_assistant/fleet_log_policy/set'] = message => {
    const result = view({ destination: message.destination });
    Object.assign(result.policy, { host: message.host ?? '', port: message.port ?? 514, system_level: message.system_level, also_home_assistant: message.also_home_assistant });
    return result;
  };
  // Choosing TCP with no host yet is half entered: nothing is sent and the row says what is missing.
  commit($('#log-destination'), 'tcp');
  await tick(); await tick();
  assert.equal($('#row-host').hidden, false);
  assert.equal(sets(hass).length, 0);
  assert.equal($('#log-result').textContent, M.errorHost);
  assert.equal($('#log-result').getAttribute('data-kind'), 'error');
  // Typing the host sends nothing until it is committed.
  $('#log-host').value = 'collector.lan';
  $('#log-host').fire('input', { target: $('#log-host') });
  await tick();
  assert.equal(sets(hass).length, 0);
  $('#log-port').value = '6514';
  $('#log-port').fire('input', { target: $('#log-port') });
  $('#log-also').checked = true;
  $('#log-host').fire('change', { target: $('#log-host') });
  await tick(); await tick();
  assert.equal(sets(hass).length, 1);
  commit($('#log-system-level'), '6');
  await tick(); await tick();
  assert.equal(sets(hass).length, 2, 'one message for one menu change');
  assert.deepEqual(hass.ws.at(-1), {
    type: 'panel_assistant/fleet_log_policy/set', destination: 'tcp', app_level: 5, system_level: 6,
    also_home_assistant: true, host: 'collector.lan', port: 6514,
  });
  assert.equal($('#log-result').textContent, M.saved);
  assert.equal($('#log-destination').value, 'tcp');

  hass.handlers['panel_assistant/fleet_log_policy/set'] = () => { throw Object.assign(Error('refused'), { code: 'log_host_required' }); };
  $('#log-host').value = ' ';
  commit($('#log-port'), '7514');
  await tick(); await tick();
  assert.equal(sets(hass).length, 2, 'a cleared host is half entered again');
  assert.equal($('#log-result').textContent, M.errorHost);
  $('#log-host').value = '';
  commit($('#log-destination'), 'home_assistant');
  await tick(); await tick();
  assert.equal($('#log-result').textContent, M.errorHost, 'a refusal shows in the status line');
  assert.equal($('#log-result').getAttribute('data-kind'), 'error');
});

test('a port outside the allowed range asks to check the host, URL and port', async () => {
  const hass = withPolicy(fakeHass(), view({ destination: 'tcp' }));
  const { $ } = await mount(hass, false, '/all/settings');
  await tick();
  hass.handlers['panel_assistant/fleet_log_policy/set'] = () => { throw Object.assign(Error('refused'), { code: 'invalid_format' }); };
  $('#log-host').value = 'collector.lan';
  commit($('#log-port'), '70000');
  await tick(); await tick();
  assert.equal(sets(hass)[0].port, 70000);
  assert.equal($('#log-result').textContent, M.errorInvalid);
});

test('the Logging card stays hidden until its policy is read, so a change cannot replace it with empty values', async () => {
  const hass = fakeHass();
  hass.handlers['panel_assistant/fleet_log_policy'] = () => { throw Error('refused'); };
  const { $ } = await mount(hass, false, '/all/settings');
  await tick();
  assert.equal($('#log-card').hidden, true);
  const read = withPolicy(fakeHass());
  const shown = await mount(read, false, '/all/settings');
  await tick();
  assert.equal(shown.$('#log-card').hidden, false);
});

test('a refresh leaves a host being typed alone', async () => {
  const hass = withPolicy(fakeHass(), view({ destination: 'udp' }));
  const { $ } = await mount(hass, false, '');
  await tick();
  $('#log-host').value = 'half.typ';
  $('#log-host').fire('input', { target: $('#log-host') });
  await hass.push(); await tick();
  assert.equal($('#log-host').value, 'half.typ');
  assert.equal(sets(hass).length, 0);
});

test('a reconnect reopens the Logs subscription without ending the one the socket took', async () => {
  const hass = withPolicy(fakeHass());
  const { panel, subs } = await mount(hass, false, '/all/logs');
  await tick();
  const [first] = logSubs(subs);
  hass.connection.listeners.get('ready')(); await tick();
  const [, second] = logSubs(subs);
  assert.ok(second, 'a new subscription opens');
  assert.equal(first.unsubscribed, 0);
  panel.isConnected = false; panel.disconnectedCallback(); await tick();
  assert.equal(second.unsubscribed, 1);
});

test('a Logs or Overview tab opened while Home Assistant is away subscribes once, when it is back', async () => {
  for (const [tab, type] of [['logs', 'panel_assistant/fleet_logs'], ['overview', 'panel_assistant/overview']]) {
    const hass = withPolicy(fakeHass());
    const { $, subs } = await mount(hass, false, '/all/settings');
    const asked = () => subs.filter(sub => sub.message.type === type);
    // Home Assistant's connection holds a request made now and sends it once it is back.
    hass.connection.connected = false;
    click($(`#tab-${tab}`)); await tick();
    hass.connection.connected = true;
    hass.connection.listeners.get('ready')(); await tick();
    assert.equal(asked().filter(sub => !sub.unsubscribed).length, 1, `${tab} is received once`);
    click($('#tab-settings')); await tick();
    assert.equal(asked().filter(sub => !sub.unsubscribed).length, 0, `${tab} is ended with its tab`);
  }
});

test('a Logs or Overview feed something else on the page ended is subscribed again once', async () => {
  for (const [tab, type] of [['logs', 'panel_assistant/fleet_logs'], ['overview', 'panel_assistant/overview']]) {
    const hass = withPolicy(fakeHass());
    const { $, subs } = await mount(hass, false, `/all/${tab}`);
    await tick();
    const asked = () => subs.filter(sub => sub.message.type === type);
    asked()[0].callback({ kind: 'ended' }); await tick();
    assert.equal(asked().length, 2, tab);
    assert.equal(asked()[0].unsubscribed, 0, 'Home Assistant has already ended it');
    click($('#tab-settings')); await tick();
    assert.equal(asked()[1].unsubscribed, 1, `${tab} is ended with its tab`);
    asked()[1].callback({ kind: 'ended' }); await tick();
    assert.equal(asked().length, 2, `${tab} stays ended`);
  }
});

test('lines still arriving on the subscription a reconnect replaced are ignored, and a refused one is asked for again', async () => {
  const hass = withPolicy(fakeHass());
  const { $, subs } = await mount(hass, false, '/all/logs');
  await tick();
  const [first] = logSubs(subs);
  hass.connection.listeners.get('ready')(); await tick();
  const [, second] = logSubs(subs);
  second.callback({ kind: 'backlog', epoch: 'router-one', records: [record('one', EVIL, 1)] });
  first.callback({ kind: 'records', epoch: 'router-one', records: [record('two', 'Office', 2)] });
  assert.deepEqual(lines($).map(line => line[3]), ['one at 1']);

  const subscribe = hass.connection.subscribeMessage;
  click($('#tab-settings')); await tick();
  hass.connection.subscribeMessage = function (callback, message, options) {
    return message.type === 'panel_assistant/fleet_logs' ? Promise.reject(Error('refused')) : subscribe.call(this, callback, message, options);
  };
  $('#log-clear').fire('click', { button: 0, preventDefault() {} });
  click($('#tab-logs')); await tick(); await tick();
  assert.deepEqual([$('#logs-empty').hidden, $('#logs-empty').textContent], [false, M.logsFailed], 'the owner is not told to wait for lines that cannot come');
  hass.connection.subscribeMessage = subscribe;
  const before = logSubs(subs).length;
  $('#tab-logs').fire('click', { button: 0, preventDefault() {} }); await tick();
  assert.equal(logSubs(subs).length, before + 1);
  logSubs(subs).at(-1).callback({ kind: 'backlog', epoch: 'router-one', records: [] });
  assert.equal($('#logs-empty').textContent, M.logsEmpty);
});

test('Clear while paused empties the held lines too', async () => {
  const hass = withPolicy(fakeHass());
  const { $, subs } = await mount(hass, false, '/all/logs');
  await tick();
  const [logs] = logSubs(subs);
  logs.callback({ kind: 'backlog', epoch: 'router-one', records: [record('one', EVIL, 1)] });
  click($('#log-pause')); click($('#log-clear'));
  assert.deepEqual(lines($), []);
  assert.equal($('#log-pause').textContent, M.resume, 'still paused');
});

test('a removed panel leaves the Logs filter instead of hiding every other panel', async () => {
  const hass = withPolicy(fakeHass());
  const { $, subs } = await mount(hass, false, '/all/logs');
  await tick();
  const [logs] = logSubs(subs);
  logs.callback({ kind: 'backlog', epoch: 'router-one', records: [record('one', EVIL, 1), record('two', 'Office', 2)] });
  $('#log-panel').fire('change', { target: { value: 'one' } });
  assert.deepEqual(lines($).map(line => line[3]), ['one at 1']);
  withPolicy(hass, { ...view(), panels: [{ entry_id: 'two', title: 'Office', logs: 'sending' }] });
  await hass.push(); await tick();
  assert.equal($('#log-panel').value, '');
  assert.deepEqual(lines($).map(line => line[3]), ['two at 2', 'one at 1']);
});

test('a log host still being typed survives a policy change made elsewhere, and unchanged menus keep their options', async () => {
  const hass = withPolicy(fakeHass(), view({ destination: 'udp' }));
  const { $ } = await mount(hass, false, '/all/settings');
  await tick();
  const options = [...$('#log-destination').children];
  $('#log-host').value = 'logs.exam'; $('#log-host').fire('input');
  const elsewhere = view({ destination: 'udp' }); elsewhere.policy.host = 'other.example';
  withPolicy(hass, elsewhere);
  await hass.notice('logs'); await tick();
  assert.equal($('#log-host').value, 'logs.exam');
  assert.ok(options.length > 0 && options.every((option, index) => option === $('#log-destination').children[index]));
});

test('Escape closes the Logging card\'s help', async () => {
  const { $ } = await mount(withPolicy(fakeHass()), false, '/all/settings');
  await tick();
  click($('#log-help-button'));
  assert.equal($('#log-help').getAttribute('class'), 'cfg-help open');
  $('#log-help').fire('keydown', { key: 'Escape' });
  assert.equal($('#log-help').getAttribute('class'), 'cfg-help');
  assert.equal($('#log-help-button').getAttribute('aria-expanded'), 'false');
});

test('an edit made while a save is on its way stays on screen', async () => {
  const hass = withPolicy(fakeHass());
  const { $ } = await mount(hass, false, '');
  await tick();
  let answer;
  hass.handlers['panel_assistant/fleet_log_policy/set'] = () => new Promise(resolve => { answer = resolve; });
  commit($('#log-system-level'), '6'); await tick();
  commit($('#log-app-level'), '7'); await tick();
  assert.equal(sets(hass).length, 1, 'the second change waits for the first answer');
  answer(view()); await tick(); await tick();
  assert.equal($('#log-app-level').value, '7');
  assert.equal(sets(hass).length, 2, 'then goes on its own');
  assert.equal(sets(hass)[1].app_level, 7);
  const settled = view(); settled.policy.app_level = 7; settled.policy.system_level = 6;
  answer(settled); await tick(); await tick();
  assert.equal($('#log-app-level').value, '7');
  assert.equal($('#log-result').textContent, M.saved);
});

test('Pause holds the lines on screen until Resume, Clear empties the view and the text filter matches panel, tag or message', async () => {
  const hass = withPolicy(fakeHass());
  const { $, subs } = await mount(hass, false, '/all/logs');
  await tick();
  const [logs] = logSubs(subs);
  logs.callback({ kind: 'backlog', epoch: 'router-one', records: [record('one', EVIL, 1), record('two', 'Office', 2, { tag: 'Watchdog' })] });
  assert.equal($('#log-pause').textContent, M.pause);
  click($('#log-pause'));
  assert.equal($('#log-pause').textContent, M.resume);
  logs.callback({ kind: 'records', epoch: 'router-one', records: [record('two', 'Office', 3)] });
  assert.deepEqual(lines($).map(line => line[3]), ['two at 2', 'one at 1'], 'paused: new lines wait');
  $('#log-filter').value = 'watchdog';
  $('#log-filter').fire('input', { target: $('#log-filter') });
  assert.deepEqual(lines($).map(line => line[3]), ['two at 2'], 'the filter still applies while paused');
  click($('#log-pause'));
  assert.equal($('#log-pause').textContent, M.pause);
  $('#log-filter').value = 'OFFICE';
  $('#log-filter').fire('input', { target: $('#log-filter') });
  assert.deepEqual(lines($).map(line => line[3]), ['two at 3', 'two at 2'], 'resumed lines arrive; the panel name matches, ignoring case');
  $('#log-filter').value = 'one at';
  $('#log-filter').fire('input', { target: $('#log-filter') });
  assert.deepEqual(lines($).map(line => line[3]), ['one at 1'], 'the message matches');
  $('#log-filter').value = '';
  $('#log-filter').fire('input', { target: $('#log-filter') });

  click($('#log-clear'));
  assert.deepEqual(lines($), []);
  logs.callback({ kind: 'records', epoch: 'router-one', records: [record('one', EVIL, 4)] });
  assert.deepEqual(lines($).map(line => line[3]), ['one at 4'], 'lines after Clear show');
  // Coming back to the tab sends Panel Assistant's backlog again; what was cleared stays cleared.
  click($('#tab-settings')); await tick();
  click($('#tab-logs')); await tick();
  const [, again] = logSubs(subs);
  again.callback({ kind: 'backlog', epoch: 'router-one', records: [record('one', EVIL, 1), record('two', 'Office', 3), record('one', EVIL, 4)] });
  assert.deepEqual(lines($).map(line => line[3]), ['one at 4']);
  assert.equal($('#log-filter').getAttribute('placeholder'), M.filterText);
});

test('Clear stays cleared when Panel Assistant replays a backlog larger than the view holds', async () => {
  const hass = withPolicy(fakeHass());
  const { $, subs } = await mount(hass, false, '/all/logs');
  await tick();
  // Eleven panels at their 500-record bound: more than the view keeps.
  const at = (panel, n) => record(`p${panel}`, `Panel ${panel}`, 0, { sequence: n * 11 + panel + 1, timestamp: new Date(Date.UTC(2026, 10, 11, 12, 0, 0, n * 11 + panel)).toISOString(), message: `p${panel} line ${n}` });
  const backlog = Array.from({ length: 11 }, (_, panel) => Array.from({ length: 500 }, (_, n) => at(panel, n))).flat();
  assert.ok(backlog.length > RECORD_CAP);
  const [logs] = logSubs(subs);
  logs.callback({ kind: 'backlog', epoch: 'router-one', records: backlog });
  click($('#log-clear'));
  // A line that arrives after Clear, even one stamped before it (a panel catching up), stays.
  const late = record('p3', 'Panel 3', 0, { sequence: 5501, timestamp: '2026-11-11T11:59:00.000Z', message: 'caught up' });
  logs.callback({ kind: 'records', epoch: 'router-one', records: [late] });
  click($('#tab-settings')); await tick();
  click($('#tab-logs')); await tick();
  const [, again] = logSubs(subs);
  again.callback({ kind: 'backlog', epoch: 'router-one', records: [...backlog, late] });
  assert.deepEqual(lines($).map(line => line[3]), ['caught up']);
});


test('Clear keeps unseen older-clock and identical lines received while away, and accepts a new router lifetime', async () => {
  const { $, subs } = await mount(withPolicy(fakeHass()), false, '/all/logs');
  await tick();
  const [logs] = logSubs(subs);
  const original = record('one', 'Kitchen', 50, { sequence: 100 });
  logs.callback({ kind: 'backlog', epoch: 'router-one', records: [original] });
  click($('#log-clear'));
  click($('#tab-settings')); await tick();
  click($('#tab-logs')); await tick();
  const [, again] = logSubs(subs);
  const slower = record('two', 'Office', 1, { sequence: 101 });
  const identical = { ...original, sequence: 102 };
  again.callback({ kind: 'backlog', epoch: 'router-one', records: [original, slower, identical] });
  assert.deepEqual(lines($).map(line => line[3]), ['one at 50', 'two at 1'], 'new receipts survive even with old or identical panel timestamps');
  click($('#log-clear'));
  assert.deepEqual(lines($), []);
  click($('#tab-settings')); await tick();
  click($('#tab-logs')); await tick();
  const [, , restarted] = logSubs(subs);
  restarted.callback({ kind: 'backlog', epoch: 'router-two', records: [record('one', 'Kitchen', 0, { sequence: 1 })] });
  assert.deepEqual(lines($).map(line => line[3]), ['one at 0'], 'Core/router reload resets the old Clear boundary');
});

test('a modified click on an All panels tab is left to the browser', async () => {
  const { $ } = await mount(withPolicy(fakeHass()), false, '');
  await tick();
  assert.equal(click($('#tab-logs'), { ctrlKey: true }), false);
  assert.equal($('#all-logs').hidden, true);
  assert.equal($('#tab-overview').getAttribute('aria-current'), 'page', 'All panels opens at its Overview');
});

test('a saved destination asks only whether to also write to Home Assistant, which itself asks nothing more', async () => {
  const saved = [{ did: 'd1', panel: 'Office', protocol: 'udp', host: 'logs.lan', port: 5514 }];
  const { $ } = await mount(withPolicy(fakeHass(), view({ saved })), false, '');
  await tick();
  const shown = () => ['row-host', 'row-port', 'row-also'].filter(id => !$(`#${id}`).hidden);
  assert.deepEqual(shown(), []);
  $('#log-destination').value = 'saved:d1';
  $('#log-destination').fire('change', { target: $('#log-destination') });
  assert.deepEqual(shown(), ['row-also']);
});

test('a refresh with unchanged data keeps every log line node and filter option', async () => {
  const hass = withPolicy(fakeHass({ panels: [row('one'), row('two', 'reachable', 'Office')] }));
  const { $, subs } = await mount(hass, false, '/all/logs');
  await tick();
  logSubs(subs)[0].callback({ kind: 'backlog', epoch: 'router-one', records: [record('one', 'One', 1), record('two', 'Office', 3)] });
  const shown = [...$('#log-list').children], options = [...$('#log-panel').children];
  assert.equal(shown.length, 2);
  await hass.push(); await tick();
  shown.forEach((line, index) => assert.equal($('#log-list').children[index], line));
  options.forEach((option, index) => assert.equal($('#log-panel').children[index], option));
  // A new record adds its line and keeps the others.
  logSubs(subs)[0].callback({ kind: 'records', epoch: 'router-one', records: [record('one', 'One', 4)] });
  assert.equal($('#log-list').children.length, 3);
  assert.equal($('#log-list').children[1], shown[0]);
  assert.equal($('#log-list').children[2], shown[1]);
});

test('the All panels Settings tab turns the search for panels other apps know on and off', async () => {
  markup.length = 0;
  const hass = withPolicy(fakeHass({ panels: [row('one', 'reachable', 'Office')] }));
  let enabled = false;
  hass.handlers['panel_assistant/known_panel_search'] = () => ({ enabled, default: true });
  hass.handlers['panel_assistant/known_panel_search/set'] = message => { enabled = message.enabled; return { enabled, default: true }; };
  const { $ } = await mount(hass, false, '/all/settings');
  await tick(); await tick();
  assert.equal($('#search-card').hidden, false);
  assert.equal($('#search-card-title').textContent, M.searchCard);
  assert.equal($('#desc-search').textContent, M.descSearch);
  assert.equal($('#search-on').checked, false, 'off as Panel Assistant answered');
  assert.equal($('#row-search-result').hidden, true);

  commit($('#search-on'), true);
  await tick(); await tick();
  assert.deepEqual(hass.ws.filter(message => message.type === 'panel_assistant/known_panel_search/set'), [
    { type: 'panel_assistant/known_panel_search/set', enabled: true },
  ]);
  assert.equal(enabled, true);
  assert.equal($('#search-on').checked, true);
  assert.equal($('#search-result').textContent, M.searchSaved);

  hass.handlers['panel_assistant/known_panel_search/set'] = () => { throw Error('refused'); };
  commit($('#search-on'), false);
  await tick(); await tick();
  assert.equal($('#search-on').checked, true, 'a refused change shows what Panel Assistant kept');
  assert.equal($('#search-result').textContent, M.errorFailed);
  assert.equal($('#search-result').getAttribute('data-kind'), 'error');
});

test('the System card turns automatic panel updates on and off', async () => {
  markup.length = 0;
  const hass = withPolicy(fakeHass({ panels: [row('one', 'reachable', 'Office')] }));
  let enabled = false;
  hass.handlers['panel_assistant/panel_updates'] = () => ({ enabled });
  hass.handlers['panel_assistant/panel_updates/set'] = message => { enabled = message.enabled; return { enabled }; };
  const { $ } = await mount(hass, false, '/all/settings');
  await tick(); await tick();
  assert.equal($('#system-row-auto_update').hidden, false);
  assert.equal($('#label-system-updates').textContent, M.systemUpdates);
  assert.equal($('#desc-system-updates').textContent, M.systemUpdatesDesc);
  assert.equal($('#system-updates').checked, false);

  commit($('#system-updates'), true);
  await tick(); await tick();
  assert.deepEqual(hass.ws.filter(message => message.type === 'panel_assistant/panel_updates/set'), [
    { type: 'panel_assistant/panel_updates/set', enabled: true },
  ]);
  assert.equal($('#system-updates').checked, true);
  assert.equal($('#system-updates-result').hidden, true);

  hass.handlers['panel_assistant/panel_updates/set'] = () => { throw Error('refused'); };
  commit($('#system-updates'), false);
  await tick(); await tick();
  assert.equal($('#system-updates').checked, true, 'a refused change shows what Panel Assistant kept');
  assert.equal($('#system-updates-result').hidden, false);
  assert.equal($('#system-updates-result').textContent, M.errorFailed);
});

test('the System card names the panel whose unanswered update stops the others', async () => {
  markup.length = 0;
  const hass = withPolicy(fakeHass({ panels: [row('one', 'reachable', 'Office')] }));
  let view = { enabled: true, stopped_by: ['Attic', 'Porch'] };
  hass.handlers['panel_assistant/panel_updates'] = () => view;
  hass.handlers['panel_assistant/panel_updates/set'] = message => (view = { enabled: message.enabled, stopped_by: [] });
  const { $ } = await mount(hass, false, '/all/settings');
  await tick(); await tick();
  assert.equal($('#system-updates-result').hidden, false);
  assert.equal($('#system-updates-result').textContent, M.systemUpdatesStopped.replace('{panel}', 'Attic, Porch'));
  assert.match($('#system-updates-result').textContent, /^Stopped by Attic, Porch: /);

  // Turned off, nothing is stopped: there is nothing to say.
  commit($('#system-updates'), false);
  await tick(); await tick();
  assert.equal($('#system-updates-result').hidden, true);
  assert.equal($('#system-updates-result').textContent, '');
});

test('the automatic updates row stays hidden when Panel Assistant has no such setting', async () => {
  const hass = withPolicy(fakeHass({ panels: [row('one', 'reachable', 'Office')] }));
  const { $ } = await mount(hass, false, '/all/settings');
  await tick(); await tick();
  assert.equal($('#system-row-auto_update').hidden, true);
});

test('the search card stays hidden when Panel Assistant has no such setting', async () => {
  const hass = withPolicy(fakeHass({ panels: [row('one', 'reachable', 'Office')] }));
  const { $ } = await mount(hass, false, '/all/settings');
  await tick(); await tick();
  assert.equal($('#search-card').hidden, true);
  assert.equal($('#log-card').hidden, false);
});

test('the search switch appears when Settings is chosen after another tab', async () => {
  const hass = withPolicy(fakeHass({ panels: [row('one', 'reachable', 'Office')] }));
  hass.handlers['panel_assistant/known_panel_search'] = () => ({ enabled: true, default: false });
  const { $ } = await mount(hass, false, '/all/logs');
  await tick(); await tick();
  assert.ok(!hass.ws.some(message => message.type === 'panel_assistant/known_panel_search'));
  click($('#tab-settings'));
  await tick(); await tick();
  assert.equal($('#search-card').hidden, false);
  assert.equal($('#search-on').checked, true);
});

// What All panels asked Home Assistant, by command type.
const asked = (hass, type) => hass.ws.filter(message => message.type === type).length;

test('Settings reads its policy and switch on opening, then only on a pushed change; idle asks nothing', async () => {
  const hass = withPolicy(fakeHass());
  hass.handlers['panel_assistant/known_panel_search'] = () => ({ enabled: true, default: true });
  await mount(hass, false, '/all/settings');
  await tick(); await tick();
  assert.equal(asked(hass, 'panel_assistant/fleet_log_policy'), 1);
  assert.equal(asked(hass, 'panel_assistant/known_panel_search'), 1);
  // Re-renders of the shown tab ask nothing.
  hass.ws.length = 0;
  for (let n = 0; n < 5; n++) await tick();
  assert.deepEqual(hass.ws, []);
  // Panel sessions decide which panels can send logs: a pushed list reads the policy again.
  await hass.push(); await tick();
  assert.equal(asked(hass, 'panel_assistant/fleet_log_policy'), 1);
  assert.equal(asked(hass, 'panel_assistant/known_panel_search'), 0);
  await hass.notice('logs'); await tick();
  assert.equal(asked(hass, 'panel_assistant/fleet_log_policy'), 2);
  await hass.notice('search'); await tick();
  assert.equal(asked(hass, 'panel_assistant/known_panel_search'), 1);
  await hass.notice('profiles'); await tick();
  assert.equal(hass.ws.length, 3, 'another tab\'s notice asks Settings nothing');
});

test('a notice changes what Settings shows: another browser turning the search off', async () => {
  const hass = withPolicy(fakeHass());
  let enabled = true;
  hass.handlers['panel_assistant/known_panel_search'] = () => ({ enabled, default: true });
  const { $ } = await mount(hass, false, '/all/settings');
  await tick(); await tick();
  assert.equal($('#search-on').checked, true);
  enabled = false;
  await hass.notice('search'); await tick();
  assert.equal($('#search-on').checked, false);
});

test('Logs reads the policy on opening and when the list or the policy changes, never on a tab re-render', async () => {
  const hass = withPolicy(fakeHass());
  const { $ } = await mount(hass, false, '/all/logs');
  await tick(); await tick();
  assert.equal(asked(hass, 'panel_assistant/fleet_log_policy'), 1);
  assert.equal(asked(hass, 'panel_assistant/known_panel_search'), 0, 'the switch is a Settings control');
  withPolicy(hass, view({ logs: 'not_connected' }));
  $('#log-panel').fire('change', { target: { value: 'one' } });
  await hass.push([row('one', 'unreachable', EVIL), row('two')]); await tick();
  assert.equal(asked(hass, 'panel_assistant/fleet_log_policy'), 2);
  assert.equal($('#logs-note').hidden, false, 'the pushed session loss shows the panel cannot send');
  await hass.notice('search'); await tick();
  assert.equal(asked(hass, 'panel_assistant/fleet_log_policy'), 2);
});

test('switching back to Settings reads it again; while hidden nothing is read', async () => {
  const hass = withPolicy(fakeHass());
  hass.handlers['panel_assistant/known_panel_search'] = () => ({ enabled: true, default: true });
  const { $ } = await mount(hass, false, '/all/settings');
  await tick(); await tick();
  click($('#tab-profiles')); await tick();
  hass.ws.length = 0;
  await hass.push(); await hass.notice('logs'); await hass.notice('search'); await tick();
  assert.equal(asked(hass, 'panel_assistant/fleet_log_policy') + asked(hass, 'panel_assistant/known_panel_search'), 0);
  click($('#tab-settings')); await tick(); await tick();
  assert.equal(asked(hass, 'panel_assistant/fleet_log_policy'), 1);
  assert.equal(asked(hass, 'panel_assistant/known_panel_search'), 1);
  $('#panels').fire('change', { target: { value: 'one' } }); await tick();
  hass.ws.length = 0;
  await hass.push(); await hass.notice('logs'); await tick();
  assert.deepEqual(hass.ws.filter(message => message.type !== 'panel_assistant/profiles'), [], 'a panel shown: All panels reads nothing');
});

const choose = (select, value) => { select.value = value; select.fire('change', { target: select }); };

test('Browser console shows the panel\'s WebView console lines, and App shows the other app lines', async () => {
  const hass = withPolicy(fakeHass());
  const { $, subs } = await mount(hass, false, '/all/logs');
  await tick();
  const [logs] = logSubs(subs);
  logs.callback({ kind: 'backlog', epoch: 'router-one', records: [
    record('one', EVIL, 1, { tag: 'webview/console', priority: 6, message: 'Uncaught TypeError' }),
    record('one', EVIL, 2, { tag: 'chromium', priority: 4, message: '[INFO:CONSOLE(12)] "ready", source: x.js (12)' }),
    record('one', EVIL, 3, { tag: 'chromium', priority: 4, message: '[WARNING:gpu] not a console line' }),
    record('one', EVIL, 4, { message: 'transport line' }),
    record('one', EVIL, 5, { source: 'system', tag: 'webview/console', message: 'system line' }),
  ] });
  const options = $('#log-source').children.map(option => [option.value, option.textContent]);
  assert.deepEqual(options.at(-1), ['console', M.sourceConsole]);
  const messages = () => lines($).map(line => line[3]);
  assert.equal(messages().length, 5, 'All shows everything');
  choose($('#log-source'), 'console');
  assert.deepEqual(messages(), ['[INFO:CONSOLE(12)] "ready", source: x.js (12)', 'Uncaught TypeError']);
  choose($('#log-source'), 'app');
  assert.deepEqual(messages(), ['transport line', '[WARNING:gpu] not a console line']);
  choose($('#log-source'), 'system');
  assert.deepEqual(messages(), ['system line']);
});

test('Follow keeps the newest line in view, turns off when scrolled away and holds the line being read', async () => {
  const hass = withPolicy(fakeHass());
  const { $, subs } = await mount(hass, false, '/all/logs');
  await tick();
  const [logs] = logSubs(subs);
  const list = $('#log-list');
  // The harness has no layout: each row is 20px tall, stacked in list order.
  const proto = Object.getPrototypeOf(list);
  Object.defineProperty(proto, 'offsetTop', { configurable: true, get() { return Math.max(0, list.children.indexOf(this)) * 20; } });
  Object.defineProperty(proto, 'offsetHeight', { configurable: true, get() { return 20; } });
  // As in a browser, any change of position, the page's own included, fires a scroll event.
  let position = 0;
  Object.defineProperty(list, 'scrollTop', { configurable: true, get: () => position, set(value) { if (value !== position) { position = value; list.fire('scroll'); } } });
  try {
    const follow = $('#log-follow');
    assert.equal(follow.checked, true, 'on by default');
    assert.equal($('#label-follow').textContent, M.follow);
    logs.callback({ kind: 'backlog', epoch: 'router-one', records: Array.from({ length: 10 }, (_, i) => record('one', EVIL, i + 1)) });
    assert.equal(list.scrollTop, 0);

    list.scrollTop = 100;
    assert.equal(follow.checked, false, 'scrolling away turns Follow off');
    const reading = lines($)[5][3];
    logs.callback({ kind: 'records', epoch: 'router-one', records: [11, 12, 13].map(s => record('one', EVIL, s)) });
    assert.equal(list.scrollTop, 160, 'three lines above move the view down three rows');
    assert.equal(lines($)[8][3], reading, 'the line being read stays where it was');

    assert.equal(follow.checked, false, 'its own hold leaves Follow off');
    list.scrollTop = 10;
    assert.equal(follow.checked, true, 'back at the newest line, Follow resumes');
    logs.callback({ kind: 'records', epoch: 'router-one', records: [record('one', EVIL, 14)] });
    assert.equal(list.scrollTop, 0, 'following shows the newest line');

    follow.checked = false; follow.fire('change');
    logs.callback({ kind: 'records', epoch: 'router-one', records: [record('one', EVIL, 15)] });
    assert.equal(list.scrollTop, 20, 'unticked, the view holds even at the top');
    assert.equal(follow.checked, false, 'a hold near the top does not tick Follow again');
    logs.callback({ kind: 'records', epoch: 'router-one', records: [record('one', EVIL, 16)] });
    assert.equal(list.scrollTop, 40, 'and keeps holding as more lines arrive');
    assert.equal(follow.checked, false);
    follow.checked = true; follow.fire('change');
    assert.equal(list.scrollTop, 0, 'ticking Follow shows the newest line');
    list.scrollTop = 100;
    assert.equal(follow.checked, false, 'scrolling away after Follow placed the list turns it off');
    list.scrollTop = 0;
    assert.equal(follow.checked, true, 'and scrolling back to the newest line turns it on again');
  } finally {
    delete proto.offsetTop; delete proto.offsetHeight;
  }
});

test('a link to one panel\'s retired Logs page opens All panels Logs with that panel chosen', async () => {
  const hass = withPolicy(fakeHass({ panels: [row('one', 'reachable', EVIL), row('two', 'reachable', 'Office')] }));
  const { panel, $, subs } = await mount(hass, false, '/one/logs');
  await tick();
  assert.equal($('#panels').value, 'all');
  assert.equal($('#all-logs').hidden, false);
  assert.equal($('#frame').getAttribute('src'), null);
  assert.equal(subs.filter(sub => sub.message.type === 'panel_assistant/embed_session').length, 0);
  assert.equal(replaced.at(-1)[2], '/panel-assistant/all/logs');
  assert.equal($('#log-panel').value, 'one');
  const [logs] = logSubs(subs);
  logs.callback({ kind: 'backlog', epoch: 'router-one', records: [record('one', EVIL, 1), record('two', 'Office', 2)] });
  assert.deepEqual(lines($).map(line => line[3]), ['one at 1']);
  // A later link names another panel.
  panel.route = { path: '/two/logs' }; await tick();
  assert.equal($('#log-panel').value, 'two');
  assert.deepEqual(lines($).map(line => line[3]), ['two at 2']);
  assert.equal(replaced.at(-1)[2], '/panel-assistant/all/logs');
});

test('a Logs link to a panel added while the sidebar stayed open chooses it once a fresh roster names it', async () => {
  const hass = withPolicy(fakeHass({ panels: [row('one', 'reachable', EVIL), row('two', 'reachable', 'Office')] }));
  const { panel, $, subs } = await mount(hass, false, '/all/logs');
  await tick();
  // The reader moves to one panel's page, keeping the sidebar and its loaded roster.
  panel.route = { path: '/one' }; await tick();
  // A third panel is added: the sidebar learns it, and the policy answers with it from now on.
  const added = view();
  added.panels.push({ entry_id: 'three', title: 'Hall', logs: 'sending' });
  withPolicy(hass, added);
  await hass.push([...hass.panels, row('three', 'reachable', 'Hall')]);
  panel.route = { path: '/three/logs' }; await tick(); await tick();
  assert.equal($('#log-panel').value, 'three', 'the chosen panel survives the roster loaded before it was added');
  const logs = logSubs(subs).at(-1);
  logs.callback({ kind: 'backlog', epoch: 'router-one', records: [record('one', EVIL, 1), record('three', 'Hall', 3)] });
  assert.deepEqual(lines($).map(line => line[3]), ['three at 3']);
});

test('a policy read already on its way when a Logs link is followed does not undo the link', async () => {
  const hass = withPolicy(fakeHass({ panels: [row('one', 'reachable', EVIL), row('two', 'reachable', 'Office'), row('three', 'reachable', 'Hall')] }));
  const { panel, $ } = await mount(hass, false, '/all/logs');
  await tick();
  const reads = [];
  hass.handlers['panel_assistant/fleet_log_policy'] = () => new Promise(resolve => reads.push(resolve));
  await hass.notice('logs'); await tick();
  panel.route = { path: '/three/logs' }; await tick();
  assert.ok(reads.length > 1, 'the link asks again');
  reads.shift()(view()); await tick();
  const named = view(); named.panels.push({ entry_id: 'three', title: 'Hall', logs: 'sending' });
  for (const answer of reads) answer(named);
  await tick();
  assert.equal($('#log-panel').value, 'three');
});

test('a link to the Logs page of a panel Home Assistant no longer lists shows every panel', async () => {
  const hass = withPolicy(fakeHass({ panels: [row('one', 'reachable', EVIL), row('two', 'reachable', 'Office')] }));
  const { $, subs } = await mount(hass, false, '/gone/logs');
  await tick();
  assert.equal($('#panels').value, 'all');
  assert.equal($('#all-logs').hidden, false);
  assert.equal($('#log-panel').value, '');
  const [logs] = logSubs(subs);
  logs.callback({ kind: 'backlog', epoch: 'router-one', records: [record('one', EVIL, 1), record('two', 'Office', 2)] });
  assert.deepEqual(lines($).map(line => line[3]), ['two at 2', 'one at 1']);
});

test('an old search error is gone on the next visit', async () => {
  const hass = withPolicy(fakeHass());
  hass.handlers['panel_assistant/known_panel_search'] = () => ({ enabled: true });
  hass.handlers['panel_assistant/known_panel_search/set'] = () => { throw Error('refused'); };
  const { $ } = await mount(hass, false, '/all/settings'); await tick(); await tick();
  commit($('#search-on'), false); await tick(); await tick();
  assert.equal($('#search-result').textContent, M.errorFailed);
  await leaveSettings($);
  assert.equal($('#row-search-result').hidden, true);
});

test('an old update-switch error does not hide which panel stopped the updates', async () => {
  const hass = withPolicy(fakeHass());
  let view = { enabled: true, stopped_by: [] };
  hass.handlers['panel_assistant/panel_updates'] = () => view;
  hass.handlers['panel_assistant/panel_updates/set'] = () => { throw Error('refused'); };
  const { $ } = await mount(hass, false, '/all/settings'); await tick(); await tick();
  commit($('#system-updates'), false); await tick(); await tick();
  assert.equal($('#system-updates-result').textContent, M.errorFailed);
  view = { enabled: true, stopped_by: ['Attic'] };
  await leaveSettings($);
  assert.equal($('#system-updates-result').textContent, M.systemUpdatesStopped.replace('{panel}', 'Attic'));
});

test('Logging drops an old Saved, but keeps the reason an entry is unsaved', async () => {
  const hass = withPolicy(fakeHass());
  hass.handlers['panel_assistant/fleet_log_policy/set'] = () => view();
  const { $ } = await mount(hass, false, '/all/settings'); await tick();
  commit($('#log-app-level'), '5'); await tick(); await tick();
  assert.equal($('#log-result').textContent, M.saved);
  await leaveSettings($);
  assert.equal($('#row-result').hidden, true);
  commit($('#log-destination'), 'tcp'); await tick();
  await leaveSettings($);
  assert.equal($('#log-destination').value, 'tcp');
  assert.equal($('#log-result').textContent, M.errorHost);
});
