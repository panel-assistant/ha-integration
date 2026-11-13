import test from 'node:test';
import assert from 'node:assert/strict';
import { markup, replaced, intervals, tick, row, fakeHass, mount } from './fixtures/sidebar-harness.mjs';
import { frontendMessages } from '../src/frontend-localization.mjs';
import { eventTime, RECORD_CAP } from '../src/all-panels.mjs';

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
  assert.deepEqual(replaced.at(-1).slice(2), ['/panel-assistant/all/settings']);
  assert.equal($('#all-settings').hidden, false);
  click($('#tab-logs')); await tick();
  const [, again] = logSubs(subs);
  again.callback({ kind: 'backlog', epoch: 'router-one', records: [record('two', 'Office', 9)] });
  assert.deepEqual(lines($).map(line => line[3]), ['two at 9']);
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

test('the Settings tab shows the fleet log policy and saves it through Panel Assistant', async () => {
  const saved = [{ did: 'd1', panel: 'Office', protocol: 'udp', host: 'logs.lan', port: 5514 }];
  const hass = withPolicy(fakeHass(), view({ destination: 'none', logs: 'off', saved }));
  const { $ } = await mount(hass, false, '');
  await tick();
  assert.equal($('#tab-settings').getAttribute('class'), 'active', 'All panels opens at Settings');
  assert.equal($('#log-card-title').textContent, M.logsCard);
  assert.equal($('#log-destination').value, 'none');
  assert.deepEqual($('#log-destination').children.map(option => option.value), ['none', 'home_assistant', 'udp', 'tcp', 'http', 'saved:d1']);
  assert.equal($('#log-destination').children[5].textContent, 'logs.lan:5514 (udp), saved on Office');
  assert.equal($('#log-app-level').value, '5');
  assert.equal($('#log-system-level').value, '0');
  assert.equal($('#row-host').hidden, true);

  $('#log-destination').value = 'tcp';
  $('#log-destination').fire('change', { target: $('#log-destination') });
  assert.equal($('#row-host').hidden, false);
  $('#log-host').value = 'collector.lan';
  $('#log-port').value = '6514';
  $('#log-also').checked = true;
  $('#log-system-level').value = '6';
  $('#log-system-level').fire('change', { target: $('#log-system-level') });
  hass.handlers['panel_assistant/fleet_log_policy/set'] = message => {
    const result = view({ destination: 'tcp' });
    Object.assign(result.policy, { host: message.host, port: message.port, system_level: message.system_level, also_home_assistant: true });
    return result;
  };
  click($('#log-save')); await tick(); await tick();
  assert.deepEqual(hass.ws.at(-1), {
    type: 'panel_assistant/fleet_log_policy/set', destination: 'tcp', app_level: 5, system_level: 6,
    also_home_assistant: true, host: 'collector.lan', port: 6514,
  });
  assert.equal($('#log-result').textContent, M.saved);
  assert.equal($('#log-destination').value, 'tcp');

  hass.handlers['panel_assistant/fleet_log_policy/set'] = () => { throw Object.assign(Error('refused'), { code: 'log_host_required' }); };
  $('#log-host').value = '';
  $('#log-host').fire('input', {});
  click($('#log-save')); await tick(); await tick();
  assert.equal($('#log-result').textContent, M.errorHost);
  assert.equal($('#log-result').getAttribute('data-kind'), 'error');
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

test('a removed panel leaves the Logs filter instead of hiding every other panel', async () => {
  const hass = withPolicy(fakeHass());
  const { $, subs } = await mount(hass, false, '/all/logs');
  await tick();
  const [logs] = logSubs(subs);
  logs.callback({ kind: 'backlog', epoch: 'router-one', records: [record('one', EVIL, 1), record('two', 'Office', 2)] });
  $('#log-panel').fire('change', { target: { value: 'one' } });
  assert.deepEqual(lines($).map(line => line[3]), ['one at 1']);
  withPolicy(hass, { ...view(), panels: [{ entry_id: 'two', title: 'Office', logs: 'sending' }] });
  intervals.at(-1).fn(); await tick(); await tick();
  assert.equal($('#log-panel').value, '');
  assert.deepEqual(lines($).map(line => line[3]), ['two at 2', 'one at 1']);
});

test('an edit made while a save is on its way stays on screen', async () => {
  const hass = withPolicy(fakeHass());
  const { $ } = await mount(hass, false, '');
  await tick();
  let answer;
  hass.handlers['panel_assistant/fleet_log_policy/set'] = () => new Promise(resolve => { answer = resolve; });
  click($('#log-save')); await tick();
  $('#log-app-level').value = '7';
  $('#log-app-level').fire('change', { target: $('#log-app-level') });
  answer(view()); await tick(); await tick();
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
  assert.equal($('#tab-settings').getAttribute('aria-current'), 'page');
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
