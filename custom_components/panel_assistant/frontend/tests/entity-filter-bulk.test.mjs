import test from 'node:test';
import assert from 'node:assert/strict';
import { tick, mount as mountSidebar } from './fixtures/sidebar-harness.mjs';
import { DOCUMENT, PROOF, entity, document, server } from './fixtures/entity-filter-document.mjs';
import { FRONTEND_TRANSLATIONS } from '../src/translations/index.mjs';
import { frontendMessages, formatFrontendMessage } from '../src/frontend-localization.mjs';

// Several entities change in one stored edit, and each row shows the recorder's traffic for its entity.
const M = frontendMessages('entityFilter', 'en');
const mounted = [];
const mount = async hass => { const view = await mountSidebar(hass, false, '/all/entities'); mounted.push(view.panel); await settle(); return view; };
test.beforeEach(() => { window.confirm = () => true; });
test.afterEach(() => { for (const panel of mounted.splice(0)) { panel.isConnected = false; panel.disconnectedCallback(); } });
const click = element => element.fire('click', { button: 0, preventDefault() {} });
const settle = async () => { await tick(); await tick(); await tick(); };
const descendants = element => [element, ...element.children.flatMap(child => (typeof child === 'string' ? [] : descendants(child)))];
const text = element => element.children.map(child => (typeof child === 'string' ? child : child.textContent + text(child))).join('');
const row = ($, id) => $('#ef-entities').children.find(item => item.getAttribute('data-entity-row') === id);
const tickBox = ($, id) => descendants(row($, id)).find(element => element.getAttribute('data-select') === id);
const pick = ($, id, checked = true) => { const box = tickBox($, id); box.checked = checked; box.fire('change', { target: box }); };
const cells = ($, id) => Object.fromEntries(row($, id).children.map(cell => [cell.getAttribute('class'), cell]));
const sent = (hass, command) => hass.ws.filter(message => message.type === DOCUMENT + command);
const figures = (changes1h, changes24h, bytes1h, bytes24h, rank = 0) => ({ recorded: true, changes_1h: changes1h, changes_24h: changes24h,
  bytes_1h: bytes1h, bytes_24h: bytes24h, changes_1h_rank: rank, changes_24h_rank: rank, bytes_1h_rank: rank, bytes_24h_rank: rank });
const VOLUME = {
  'light.kitchen': figures(3, 40, 512, 20480, 0.5),
  'sensor.future': figures(120, 2900, 30720, 2097152, 1),
  'sensor.indoor': { ...figures(0, 0, 0, 0), recorded: false },
};

test('each row shows the recorder traffic for its entity, and says so when the recorder leaves an entity out', async () => {
  const { hass } = server({ volume: VOLUME });
  const { $ } = await mount(hass);
  assert.equal(sent(hass, 'get')[0].volume, true);
  assert.equal(text(cells($, 'light.kitchen')['col-access']), '3 / 40');
  assert.equal(text(cells($, 'light.kitchen')['col-rate']), '512 B / 20.0 KB');
  assert.equal(text(cells($, 'sensor.future')['col-access']), '120 / 2,900');
  assert.equal(text(cells($, 'sensor.future')['col-rate']), '30.0 KB / 2.0 MB');
  assert.equal(cells($, 'sensor.future')['col-rate'].children[0].getAttribute('class'), 'metric-rank rank-high');
  assert.equal(cells($, 'light.kitchen')['col-rate'].children[0].getAttribute('class'), 'metric-rank rank-mid');
  assert.equal(text(cells($, 'sensor.indoor')['col-access']), M.notRecorded);
  assert.equal($('#ef-volume-note').textContent, M.volumeNote);
});

test('without a running recorder the traffic cells are empty and the note says why', async () => {
  const { hass } = server();
  const { $ } = await mount(hass);
  assert.equal(text(cells($, 'light.kitchen')['col-access']), '—');
  assert.equal(text(cells($, 'light.kitchen')['col-rate']), '—');
  assert.equal($('#ef-volume-note').textContent, M.volumeUnavailable);
});

test('new traffic figures are written into the kept row, and an unchanged refresh rewrites nothing', async () => {
  const { hass, setVolume } = server({ volume: VOLUME });
  const { $ } = await mount(hass);
  const kept = row($, 'light.kitchen'), cell = cells($, 'light.kitchen')['col-access'], first = cell.children[0];
  const reread = async () => { hass.connection.subscriptions.find(sub => sub.message.type === DOCUMENT + 'subscribe').callback({ type: 'invalidate' }); await settle(); };
  await reread();
  assert.equal(sent(hass, 'get').length, 2);
  assert.equal(row($, 'light.kitchen'), kept);
  assert.equal(cells($, 'light.kitchen')['col-access'].children[0], first, 'unchanged figures leave the cell alone');
  setVolume({ ...VOLUME, 'light.kitchen': figures(4, 41, 600, 21000, 0.5) });
  await reread();
  assert.equal(row($, 'light.kitchen'), kept, 'same row node');
  assert.equal(text(cell), '4 / 41');
});

test('a renamed entity and a changed language redraw the row, and a low-traffic entity is coloured low', async () => {
  const { hass } = server({ volume: { ...VOLUME, 'light.kitchen': figures(3, 40, 512, 20480, 0.3) } });
  hass.states = { 'light.kitchen': { attributes: { friendly_name: 'Kitchen' } } };
  const { panel, $ } = await mount(hass);
  const label = () => tickBox($, 'light.kitchen').getAttribute('aria-label');
  assert.equal(cells($, 'light.kitchen')['col-access'].children[0].getAttribute('class'), 'metric-rank rank-low');
  hass.states = { 'light.kitchen': { attributes: { friendly_name: 'Worktop' } } };
  hass.connection.subscriptions.find(sub => sub.message.type === DOCUMENT + 'subscribe').callback({ type: 'invalidate' }); await settle();
  assert.match(text(cells($, 'light.kitchen')['col-entity']), /Worktop/);
  panel.hass = { ...hass, language: 'de' }; await settle();
  assert.equal(label(), formatFrontendMessage(frontendMessages('entityFilter', 'de').selectEntity, { entity: 'light.kitchen' }));
});

test('a heading sorts the whole document on the server: traffic heaviest first, a second press reversed', async () => {
  const { hass } = server({ volume: VOLUME });
  const { $ } = await mount(hass);
  assert.deepEqual([sent(hass, 'get')[0].sort, sent(hass, 'get')[0].descending], ['entity_id', false]);
  click($('#ef-sort-bytes')); await settle();
  assert.deepEqual([sent(hass, 'get').at(-1).sort, sent(hass, 'get').at(-1).descending, sent(hass, 'get').at(-1).offset], ['bytes', true, 0]);
  assert.equal($('#ef-entities').children[0].getAttribute('data-entity-row'), 'sensor.future');
  assert.equal($('#ef-sort-bytes').getAttribute('class'), 'sorted');
  assert.equal($('#ef-sort-bytes').getAttribute('data-dir'), 'desc');
  click($('#ef-sort-bytes')); await settle();
  assert.equal(sent(hass, 'get').at(-1).descending, false);
  assert.equal($('#ef-sort-bytes').getAttribute('data-dir'), 'asc');
  click($('#ef-sort-entity_id')); await settle();
  assert.deepEqual([sent(hass, 'get').at(-1).sort, sent(hass, 'get').at(-1).descending], ['entity_id', false]);
  assert.equal($('#ef-sort-bytes').getAttribute('class'), '');
});

test('the selected entities change in one stored edit, never one request each', async () => {
  const { hass, get } = server();
  const { $ } = await mount(hass);
  assert.equal($('#ef-bulk-pinned').disabled, true);
  assert.equal($('#ef-selected').textContent, M.selectedNone);
  pick($, 'light.kitchen'); pick($, 'sensor.future');
  assert.equal($('#ef-selected').textContent, formatFrontendMessage(M.selectedOther, { count: 2 }));
  assert.equal($('#ef-bulk-pinned').disabled, false);
  const revision = get('lovelace').edit_revision;
  click($('#ef-bulk-pinned')); await settle();
  assert.equal(sent(hass, 'set_mode').length, 0);
  assert.deepEqual(sent(hass, 'set_modes').map(({ mode, entity_ids, edit_revision }) => ({ mode, entity_ids, edit_revision })),
    [{ mode: 'pinned', entity_ids: ['light.kitchen', 'sensor.future'], edit_revision: revision }]);
  assert.equal(get('lovelace').edit_revision, revision + 1);
  assert.deepEqual(get('lovelace').entities.filter(item => item.pinned).map(item => item.entity_id).sort(), ['light.kitchen', 'sensor.future']);
  assert.equal($('#ef-status').textContent, formatFrontendMessage(M.bulkSaved, { changed: 2, requested: 2 }));
  assert.equal($('#ef-selected').textContent, M.selectedNone);
  assert.equal(tickBox($, 'light.kitchen').checked, false);
  assert.equal($('#ef-bulk-pinned').disabled, true);
});

test('excluding entities the dashboard references asks once and sends each one its own review token', async () => {
  const { hass, get } = server();
  const { $ } = await mount(hass);
  pick($, 'light.kitchen'); pick($, 'sensor.indoor'); pick($, 'sensor.future');
  const prompts = [];
  window.confirm = message => { prompts.push(message); return false; };
  click($('#ef-bulk-excluded')); await settle();
  assert.equal(prompts.length, 1);
  assert.ok(prompts[0].includes(formatFrontendMessage(M.bulkExcludeConfirmOther, { count: 3 })));
  assert.ok(prompts[0].includes(formatFrontendMessage(M.bulkExcludeReferenced, { count: 2 })));
  assert.equal(sent(hass, 'set_modes').length, 0, 'declined: nothing sent');
  assert.equal(tickBox($, 'light.kitchen').checked, true, 'declined: the selection stays');
  window.confirm = () => true;
  click($('#ef-bulk-excluded')); await settle();
  assert.deepEqual(sent(hass, 'set_modes')[0].exclusion_confirmations, { 'light.kitchen': PROOF, 'sensor.indoor': 'c'.repeat(64) });
  assert.equal(get('lovelace').entities.filter(item => item.excluded).length, 3);
});

test('the heading tick then Pin pins every entity on the page and leaves out a row that is not an entity', async () => {
  const { hass, get } = server({ present: ['light.kitchen', 'sensor.indoor'] });
  const { $, panel } = await mount(hass);
  const all = $('#ef-select-page'); all.checked = true; all.fire('change', { target: all });
  const shown = get('lovelace').entities.map(item => item.entity_id);
  assert.ok(shown.includes('sensor.future'), 'a listed name Home Assistant has no entity for');
  click($('#ef-bulk-pinned')); await settle();
  assert.equal(sent(hass, 'set_modes').length, 1);
  const menu = id => descendants(row($, id)).find(element => element.getAttribute('data-entity') === id).value;
  assert.equal(menu('light.kitchen'), 'pinned');
  assert.equal(menu('sensor.indoor'), 'pinned');
  assert.equal(menu('sensor.future'), 'automatic');
  const reply = { changed: get('lovelace').entities.filter(item => item.pinned).length, requested: shown.length };
  assert.equal($('#ef-status').textContent, formatFrontendMessage(M.bulkSavedSkippedOne, { ...reply, skipped: 1 }));
  assert.equal($('#ef-selected').textContent, M.selectedNone);
  panel.hass = { ...hass, language: 'zh-Hans' };
  await settle();
  const chinese = frontendMessages('entityFilter', 'zh-Hans');
  assert.equal($('#ef-status').textContent, formatFrontendMessage(chinese.bulkSavedSkippedOne, { ...reply, skipped: 1 }));
  assert.equal(sent(hass, 'set_modes').length, 1);
});

test('the count of rows left out stays on screen after the refresh the stored edit itself causes', async () => {
  const { hass } = server({ present: ['light.kitchen', 'sensor.indoor'] });
  const { $ } = await mount(hass);
  const stored = hass.handlers[DOCUMENT + 'set_modes'];
  // Home Assistant tells every open page about a stored edit, the page that made it included.
  hass.handlers[DOCUMENT + 'set_modes'] = message => {
    const reply = stored(message);
    hass.connection.subscriptions.find(sub => sub.message.type === DOCUMENT + 'subscribe').callback({ type: 'invalidate' });
    return reply;
  };
  const before = sent(hass, 'get').length;
  const all = $('#ef-select-page'); all.checked = true; all.fire('change', { target: all });
  click($('#ef-bulk-pinned')); await settle(); await settle();
  assert.equal(sent(hass, 'get').length - before, 2, 'the readback, then the refresh');
  assert.equal($('#ef-status').textContent, formatFrontendMessage(M.bulkSavedSkippedOne, { changed: 2, requested: 3, skipped: 1 }));
});

test('a reply without a left-out count, from a server not yet restarted, is still a stored edit', async () => {
  const { hass } = server();
  const stored = hass.handlers[DOCUMENT + 'set_modes'];
  hass.handlers[DOCUMENT + 'set_modes'] = message => { const { skipped, ...reply } = stored(message); return reply; };
  const { $ } = await mount(hass);
  pick($, 'light.kitchen');
  click($('#ef-bulk-pinned')); await settle();
  assert.equal($('#ef-status').textContent, formatFrontendMessage(M.bulkSaved, { changed: 1, requested: 1 }));
});

test('a refused bulk edit stores nothing and says why', async () => {
  const { hass, get } = server();
  hass.handlers[DOCUMENT + 'set_modes'] = () => { throw Object.assign(Error('refused'), { code: 'unknown_entity' }); };
  const { $ } = await mount(hass);
  pick($, 'light.kitchen'); pick($, 'sensor.future');
  click($('#ef-bulk-pinned')); await settle();
  assert.equal(sent(hass, 'set_modes').length, 1);
  assert.equal(get('lovelace').entities.some(item => item.pinned), false, 'all or nothing');
  assert.equal($('#ef-status').textContent, M.unknownEntity);
  assert.equal(tickBox($, 'light.kitchen').checked, true, 'the selection is kept for another try');
});

test('an exclusion waiting to be activated is never swept up by a bulk exclude', async () => {
  const waiting = { reason: 'not_yet_static', at: '2026-11-13T20:00:00Z', snapshot: PROOF };
  const { hass } = server({ documents: [document({ entities: [entity('light.kitchen', { static: true, exclusion_confirmation: PROOF }),
    entity('sensor.future', { candidate: true, inactive_exclusion: waiting })] })] });
  const { $ } = await mount(hass);
  pick($, 'light.kitchen'); pick($, 'sensor.future');
  click($('#ef-bulk-excluded')); await settle();
  assert.equal(sent(hass, 'set_modes').length, 0);
  assert.equal($('#ef-status').textContent, formatFrontendMessage(M.bulkInactive, { count: 1 }));
});

test('ticks are kept from page to page, and the heading tick takes every entity shown', async () => {
  const entities = Array.from({ length: 130 }, (_, n) => entity(`sensor.item_${String(n).padStart(3, '0')}`, { candidate: true }));
  const { hass } = server({ documents: [document({ entities, findings: [] })], present: entities.map(item => item.entity_id) });
  const { $ } = await mount(hass);
  pick($, 'sensor.item_004');
  click($('#ef-next')); await settle();
  assert.equal($('#ef-selected').textContent, formatFrontendMessage(M.selectedOne, { count: 1 }));
  $('#ef-search').value = 'item_12'; $('#ef-search').fire('input', { target: $('#ef-search') });
  assert.equal($('#ef-entities').children.length, 10);
  const all = $('#ef-select-page'); all.checked = true; all.fire('change', { target: all });
  assert.equal($('#ef-selected').textContent, formatFrontendMessage(M.selectedOther, { count: 11 }));
  click($('#ef-bulk-pinned')); await settle();
  const ids = sent(hass, 'set_modes')[0].entity_ids;
  assert.equal(ids.length, 11);
  assert.ok(ids.includes('sensor.item_004') && ids.includes('sensor.item_129') && !ids.includes('sensor.item_119'));
  assert.equal($('#ef-page').textContent, '101–130 of 130', 'the page shown is kept');
});

const paged = async () => {
  const entities = Array.from({ length: 130 }, (_, n) => entity(`sensor.item_${String(n).padStart(3, '0')}`, { candidate: true }));
  const { hass, get } = server({ documents: [document({ entities, findings: [] })], present: entities.map(item => item.entity_id) });
  const { $ } = await mount(hass);
  const menu = id => row($, id) && descendants(row($, id)).find(element => element.getAttribute('data-entity') === id);
  const seen = id => ({ page: $('#ef-page').textContent, mode: menu(id)?.value ?? 'row not shown', status: $('#ef-status').textContent });
  const refresh = async () => { hass.connection.subscriptions.find(sub => sub.message.type === DOCUMENT + 'subscribe').callback({ type: 'invalidate' }); await settle(); };
  return { $, hass, get, menu, seen, refresh };
};

test('control: the second page stays on screen through a live refresh and a bulk edit of one of its entities', async () => {
  const { $, seen, refresh } = await paged();
  click($('#ef-next')); await settle();
  await refresh();
  assert.equal(seen('sensor.item_120').page, '101–130 of 130');
  pick($, 'sensor.item_120');
  click($('#ef-bulk-pinned')); await settle();
  assert.deepEqual(seen('sensor.item_120'),
    { page: '101–130 of 130', mode: 'pinned', status: formatFrontendMessage(M.bulkSaved, { changed: 1, requested: 1 }) });
});

test('changing one entity\'s mode on the second page keeps that page and the changed row on screen', async () => {
  const { $, hass, get, menu, seen, refresh } = await paged();
  click($('#ef-next')); await settle();
  assert.equal(seen('sensor.item_120').page, '101–130 of 130');
  const select = menu('sensor.item_120');
  select.value = 'pinned'; select.fire('change', { target: select }); await settle();
  assert.equal(sent(hass, 'set_mode').length, 1);
  assert.equal(get('lovelace').entities.find(item => item.entity_id === 'sensor.item_120').pinned, true, 'the edit is stored');
  const after = seen('sensor.item_120');
  await refresh();
  const { page, mode } = seen('sensor.item_120');
  assert.deepEqual({ after, afterRefresh: { page, mode } },
    { after: { page: '101–130 of 130', mode: 'pinned', status: M.saved }, afterRefresh: { page: '101–130 of 130', mode: 'pinned' } });
});

test('a pushed panel list or another tab\'s notice reads nothing on this tab: figures move on Reload or a stored change', async () => {
  const { hass } = server({ volume: VOLUME });
  await mount(hass);
  const before = sent(hass, 'get').length;
  await hass.push();
  for (const topic of ['logs', 'search', 'profiles']) await hass.notice(topic);
  await settle();
  assert.equal(sent(hass, 'get').length, before);
});

test('a ticked entity takes the review token of the page as last read, not the one it was ticked with', async () => {
  const { hass, get, set } = server();
  const { $ } = await mount(hass);
  pick($, 'light.kitchen');
  const next = get('lovelace');
  next.entities.find(item => item.entity_id === 'light.kitchen').exclusion_confirmation = 'd'.repeat(64);
  set(next);
  hass.connection.subscriptions.find(sub => sub.message.type === DOCUMENT + 'subscribe').callback({ type: 'invalidate' }); await settle();
  assert.equal(tickBox($, 'light.kitchen').checked, true, 'the tick survives the reread');
  click($('#ef-bulk-excluded')); await settle();
  assert.deepEqual(sent(hass, 'set_modes')[0].exclusion_confirmations, { 'light.kitchen': 'd'.repeat(64) });
  assert.equal(get('lovelace').entities.find(item => item.entity_id === 'light.kitchen').excluded, true);
});

test('a stored bulk result uses the new language and its actual skipped count when redrawn', async t => {
  const catalogue = FRONTEND_TRANSLATIONS.uk.entityFilter;
  const key = 'bulkSavedSkipped.one';
  const original = catalogue[key];
  catalogue[key] = '{changed}/{requested} saved; {skipped} skipped.';
  t.after(() => {
    if (original === undefined) delete catalogue[key];
    else catalogue[key] = original;
  });
  const entities = [entity('light.kitchen'), ...Array.from({ length: 21 }, (_, i) => entity(`sensor.absent_${i}`))];
  const { hass } = server({ documents: [document({ entities })], present: ['light.kitchen'] });
  const { $, panel } = await mount(hass);
  const all = $('#ef-select-page');
  all.checked = true;
  all.fire('change', { target: all });
  click($('#ef-bulk-pinned')); await settle();
  const values = { changed: 1, requested: 22, skipped: 21 };
  assert.equal($('#ef-status').textContent, formatFrontendMessage(M.bulkSavedSkippedOther, values));
  panel.hass = { ...hass, language: 'uk-UA' };
  await settle();
  assert.equal($('#ef-status').textContent, '1/22 saved; 21 skipped.');
  assert.equal(sent(hass, 'set_modes').length, 1);
});
