import test from 'node:test';
import assert from 'node:assert/strict';
import { markup, tick, mount as mountSidebar } from './fixtures/sidebar-harness.mjs';
import { DOCUMENT, EVIL, document, entity, server } from './fixtures/entity-filter-document.mjs';
import { frontendMessages, formatFrontendMessage } from '../src/frontend-localization.mjs';

const AT = '2026-11-14T12:00:00Z';
const settle = async () => { for (let n = 0; n < 7; n++) await tick(); };
const deferred = () => { let resolve; const promise = new Promise(yes => { resolve = yes; }); return { promise, resolve }; };
const descendants = element => [element, ...element.children.flatMap(descendants)];
// Fact lines hold each fact and its separator in their own spans; compare the text with spacing collapsed.
const plain = value => String(value ?? '').replace(/\s+/g, ' ').trim();
const text = element => plain(descendants(element).map(child => child.textContent).join(' '));
const click = element => element.fire('click', { button: 0, preventDefault() {} });
const choose = ($, dashboard) => { $('#ef-dashboard').value = dashboard; $('#ef-dashboard').fire('change', { target: $('#ef-dashboard') }); };
const row = ($, id) => $('#ef-entities').children.find(item => item.getAttribute('data-entity-row') === id);
const reportDay = ($, id) => {
  const found = row($, id); assert.ok(found, 'expected current entity row');
  const status = descendants(found).find(item => item.getAttribute('data-report-day') !== null);
  assert.ok(status, 'expected per-entity promoted report-day status'); return plain(status.textContent);
};
const unavailable = value => assert.match(value, /unavailable/i);
const statusDocument = (values = {}) => document({ title: 'Registered Kitchen', registration_status: 'registered', report_day: 0,
  coverage: { status: 'unqualified' }, panel_status: { status: 'unavailable' }, ...values });
const host = (documents = [statusDocument()]) => server({ documents });
const mounted = [];
test.afterEach(() => { for (const panel of mounted.splice(0)) { panel.isConnected = false; panel.disconnectedCallback(); } });
async function mount(current, language = 'en') {
  current.hass.language = language;
  const view = await mountSidebar(current.hass, false, '/all/entities'); mounted.push(view.panel); await settle(); return view;
}
const details = $ => ['ef-dashboard-title', 'ef-document-key', 'ef-registration', 'ef-observed-count', 'ef-report-day',
  'ef-last-change', 'ef-coverage', 'ef-panel-convergence'].map(id => $('#' + id).textContent).join('\n');

// Frozen read-status wire projections exercise the mounted existing consumer.
// Registry truth, promoted observation policy and persistence are Core-owned proof.
test('Details uses current document title key and registration rather than conflicting list metadata without extra commands', async () => {
  const current = host(), list = current.hass.handlers[DOCUMENT + 'list'];
  current.hass.handlers[DOCUMENT + 'list'] = message => {
    const reply = list(message);
    for (const item of reply.documents.items) Object.assign(item, { title: 'Conflicting list title', registration_status: 'replaced', report_day: 9876 });
    return reply;
  };
  const { $ } = await mount(current);
  assert.ok($('#ef-dashboard-title').textContent.includes('Registered Kitchen'));
  assert.ok($('#ef-document-key').textContent.includes('lovelace'));
  assert.match($('#ef-registration').textContent, /registered/i);
  assert.ok(!details($).includes('Conflicting list title')); assert.ok(!details($).includes('9876'));
  assert.deepEqual(current.hass.ws.filter(message => message.type.startsWith(DOCUMENT)).map(message => message.type), [DOCUMENT + 'list', DOCUMENT + 'get']);
  assert.ok(current.hass.ws.every(message => [DOCUMENT + 'list', DOCUMENT + 'get', 'panel_assistant/fleet_log_policy'].includes(message.type)));
  assert.equal(current.hass.connection.subscriptions.filter(item => item.message.type === DOCUMENT + 'subscribe').length, 1);
});

test('registration identity states are explicit and legacy unknown or malformed titles remain unavailable', async () => {
  for (const state of ['missing', 'replaced', 'unavailable', 'unexpected', undefined]) {
    const current = host([statusDocument({ registration_status: state, title: 'Replacement title must not attach' })]);
    const { $ } = await mount(current);
    unavailable($('#ef-dashboard-title').textContent);
    assert.ok(!details($).includes('Replacement title must not attach'));
    assert.match($('#ef-registration').textContent, new RegExp(['missing', 'replaced'].includes(state) ? state : 'unavailable', 'i'));
  }
  for (const title of [null, '', 42, {}]) {
    const { $ } = await mount(host([statusDocument({ title })])); unavailable($('#ef-dashboard-title').textContent);
  }
});

test('retained observed and report-day counters preserve zero while null and malformed counters are unavailable', async () => {
  const { $ } = await mount(host());
  assert.match($('#ef-observed-count').textContent, /\b0\b/);
  assert.match($('#ef-report-day').textContent, /report.day[^\d]*0\b/i);
  assert.doesNotMatch($('#ef-report-day').textContent, /1970|January|calendar/i);
  for (const value of [null, undefined, -1, 1.5, '7', true, Number.MAX_SAFE_INTEGER + 1]) {
    const current = host([statusDocument({ report_day: value })]);
    current.hass.handlers[DOCUMENT + 'get'] = message => {
      const reply = current.read(message); reply.document.counts.observed = value; return reply;
    };
    const view = await mount(current);
    unavailable(view.$('#ef-observed-count').textContent); unavailable(view.$('#ef-report-day').textContent);
  }
});

test('last effective-set change renders its labelled timestamp reasons and counts and rejects malformed or absent change data', async () => {
  const last_change = { at: AT, reasons: ['manual_edit'], added: 3, removed: 0 };
  const { $ } = await mount(host([statusDocument({ last_change })]));
  const rendered = $('#ef-last-change').textContent;
  assert.match(rendered, /last.*(?:set|filter).*change/i);
  assert.ok(rendered.includes(new Date(AT).toLocaleString())); assert.match(rendered, /\b3 added\b/i); assert.match(rendered, /\b0 removed\b/i);
  assert.match(rendered, /manual[ _]edit/i); assert.doesNotMatch(rendered, /applied|converged|panel.*updated/i);
  for (const value of [null, undefined, { ...last_change, at: 'not-a-time' }, { ...last_change, added: -1 },
    { ...last_change, removed: '0' }, { ...last_change, reasons: 'manual_edit' }, { ...last_change, reasons: [5] }]) {
    const view = await mount(host([statusDocument({ last_change: value })])); unavailable(view.$('#ef-last-change').textContent);
  }
});

test('entity report-day text uses only the promoted nullable field and preserves zero without promoting raw diagnostics', async () => {
  const current = host([statusDocument({ report_day: 7, raw_diagnostics: { ids: 44, bytes: 123, dropped: {}, report_day: 9999,
    observed: { 'sensor.raw_only': { last_day: 9999 } } }, entities: [
    entity('sensor.promoted_zero', { observed: true, last_read_report_day: 0 }),
    entity('sensor.promoted_later', { observed: true, last_read_report_day: 6 }),
    entity('sensor.raw_only', { candidate: true, last_read_report_day: null }),
    entity('sensor.legacy', { static: true }),
    entity('sensor.malformed', { pinned: true, last_read_report_day: '8' }),
  ] })]);
  const { $ } = await mount(current);
  assert.match(reportDay($, 'sensor.promoted_zero'), /report.day[^\d]*0\b/i);
  assert.match(reportDay($, 'sensor.promoted_later'), /report.day[^\d]*6\b/i);
  for (const id of ['sensor.raw_only', 'sensor.legacy', 'sensor.malformed']) unavailable(reportDay($, id));
  assert.ok(!text($('#ef-entities')).includes('9999')); assert.match($('#ef-observed-count').textContent, /\b2\b/);
});

test('coverage remains explicitly unqualified and panel convergence unavailable with no optimistic fallback', async () => {
  const { $ } = await mount(host());
  assert.match($('#ef-coverage').textContent, /unqualified/i); unavailable($('#ef-panel-convergence').textContent);
  for (const value of [undefined, null, {}, { status: 'complete' }, { status: 'converged' }, { status: true }]) {
    const view = await mount(host([statusDocument({ coverage: value, panel_status: value })]));
    unavailable(view.$('#ef-coverage').textContent); unavailable(view.$('#ef-panel-convergence').textContent);
    assert.doesNotMatch(view.$('#ef-coverage').textContent + view.$('#ef-panel-convergence').textContent, /complete|converged/i);
  }
});

test('registered title and change reasons remain text and fixed status labels use the selected locale', async () => {
  markup.length = 0;
  const { $ } = await mount(host([statusDocument({ title: EVIL, last_change: { at: AT, reasons: [EVIL], added: 0, removed: 0 } })]), 'pl');
  assert.ok($('#ef-dashboard-title').textContent.includes(EVIL)); assert.ok($('#ef-last-change').textContent.includes(EVIL));
  assert.ok(!markup.some(html => html.includes(EVIL)), 'owner status text never enters markup');
  const messages = frontendMessages('entityFilter', 'pl');
  assert.equal($('#ef-coverage').textContent, formatFrontendMessage(messages.coverageStatus, { status: messages.coverageUnqualified }));
  assert.equal($('#ef-panel-convergence').textContent, formatFrontendMessage(messages.panelConvergence, { status: messages.statusUnavailable }));
});

test('document switching and retired older responses cannot replace the selected current status or introduce commands', async () => {
  const current = host([statusDocument(), statusDocument({ dashboard: 'rooms', incarnation: 'rooms-current', title: 'Current Rooms', report_day: 12 })]);
  const view = await mount(current), { $, panel } = view;
  const blocked = deferred(); let held;
  current.hass.handlers[DOCUMENT + 'get'] = message => {
    const reply = current.read(message); held = () => blocked.resolve(reply); return blocked.promise;
  };
  click($('#ef-reload')); await settle(); assert.ok(held);
  current.hass.handlers[DOCUMENT + 'get'] = current.read;
  panel.route = { path: '/all/settings' }; panel.route = { path: '/all/entities' }; await settle();
  choose($, 'rooms'); await settle();
  assert.ok($('#ef-dashboard-title').textContent.includes('Current Rooms')); assert.ok($('#ef-document-key').textContent.includes('rooms'));
  assert.match($('#ef-report-day').textContent, /report.day[^\d]*12\b/i);
  const before = details($), commandCount = current.hass.ws.length;
  held(); await settle(); assert.equal(details($), before); assert.equal(current.hass.ws.length, commandCount);
  // The visit to Settings asks for its own switch, gestures, voice and central settings; the filter itself sends nothing else.
  assert.ok(current.hass.ws.every(message => [DOCUMENT + 'list', DOCUMENT + 'get', 'panel_assistant/fleet_log_policy', 'panel_assistant/known_panel_search', 'panel_assistant/gestures', 'panel_assistant/voice', 'panel_assistant/system', 'panel_assistant/panel_updates', 'panel_assistant/renderer', 'panel_assistant/bluetooth', 'panel_assistant/assist', 'panel_assistant/behaviour'].includes(message.type)));
});

test('How entities are found shows each discovery place, its time and what is outside the filter', async () => {
  const messages = frontendMessages('entityFilter', 'en');
  const empty = await mount(host());
  assert.equal(empty.$('#ef-discovery').open, true, 'the discovery card starts open');
  assert.equal(empty.$('#ef-discovery-server').textContent, messages.discoveryServerNever);
  assert.equal(empty.$('#ef-discovery-panel').textContent, messages.discoveryPanelNone);
  assert.equal(empty.$('#ef-discovery-browser').textContent, messages.discoveryBrowserNone);
  const discovery = {
    server: { read_at: AT, analyzed_at: AT, static: 53 },
    panel: { ids: 19, missing: 2, outside: 1, added: 3, last: AT },
    browser: { ids: 0, missing: 0, outside: 0, last: null },
  };
  const { $ } = await mount(host([statusDocument({ discovery })]));
  const server = $('#ef-discovery-server').textContent;
  assert.match(server, /last read .*2026/);
  assert.match(server, /\b53 entities\b/);
  assert.match($('#ef-discovery-panel').textContent, /reported 19 entities.*\b3 joined the filter.*\b1 are not in the filter/);
  assert.equal($('#ef-discovery-browser').textContent, messages.discoveryBrowserNone);
  for (const bad of [{ server: { read_at: 'not a date', static: 3 } }, { panel: { ids: '19', outside: 0, last: AT } }]) {
    const view = await mount(host([statusDocument({ discovery: bad })]));
    assert.equal(view.$('#ef-discovery-server').textContent, messages.discoveryServerNever);
    assert.equal(view.$('#ef-discovery-panel').textContent, messages.discoveryPanelNone);
  }
});
