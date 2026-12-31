import test from 'node:test';
import assert from 'node:assert/strict';
import { markup, tick, row, fakeHass, mount } from './fixtures/sidebar-harness.mjs';
import { frontendMessages, formatFrontendMessage, formatFrontendPlural } from '../src/frontend-localization.mjs';
import { backupTime, lastCheck, previewLines, sourcesFor } from '../src/panel-backups.mjs';

const M = frontendMessages('backups', 'en');
const EVIL = '<b>Panel A</b>';
const snap = (id, taken_at, trigger = 'scheduled', changes = {}) => ({ id, taken_at, trigger, version_code: 1500, archive_size: 41200, new_bytes: 0, ...changes });

function list() {
  return { panels: [
    { entry_id: 'one', name: EVIL, removed_at: null, stored_bytes: 1200000,
      snapshots: [snap('s1', '2026-11-16T03:00:00Z'), snap('s2', '2026-11-18T09:30:00Z', 'change')],
      log: [{ at: '2026-11-18T09:30:00Z', event: 'stored', detail: 's2' }, { at: '2026-11-17T03:00:00Z', event: 'unchanged', detail: 's1' }] },
    { entry_id: 'two', name: 'Panel B', removed_at: null, stored_bytes: 0, snapshots: [], log: [] },
    { entry_id: 'gone', name: 'Panel C', removed_at: '2026-11-10T12:00:00Z', delete_after: '2026-12-10T12:00:00Z', stored_bytes: 50000, snapshots: [snap('old', '2026-11-09T03:00:00Z', 'before_update')], log: [] },
  ] };
}

// The harness has no selectors below the fixed markup; dynamic rows are walked through children.
const walk = (element, out = []) => { out.push(element); for (const child of element.children ?? []) walk(child, out); return out; };
const cards = $ => $('#pb-panels').children;
const card = ($, entry) => cards($).find(c => c.getAttribute('data-entry') === entry);
const buttons = element => walk(element).filter(e => e.tagName === 'button');
const press = (element, text) => { const found = buttons(element).find(b => b.textContent === text); assert.ok(found, `no ${text} button`); found.fire('click'); };
const texts = element => walk(element).map(e => e.textContent).filter(Boolean);

async function open(handlers = {}, panels = [row('one', 'reachable', EVIL), row('two')], path = '/all/backups') {
  markup.length = 0;
  const hass = fakeHass({ panels });
  hass.handlers['panel_assistant/panel_backups'] = () => structuredClone(list());
  Object.assign(hass.handlers, handlers);
  const mounted = await mount(hass, false, path);
  await tick();
  return { hass, ...mounted };
}

test('the Backups tab lists each panel with its last backup, last check, space used and its backups newest first', async () => {
  const { $, hass } = await open();
  assert.equal($('#tab-backups').getAttribute('class'), 'active');
  assert.equal($('#tab-backups').getAttribute('href'), '/panel-assistant/all/backups');
  assert.equal($('#all-backups').hidden, false);
  assert.ok(hass.ws.some(m => m.type === 'panel_assistant/panel_backups'));
  assert.deepEqual(cards($).map(c => c.getAttribute('data-entry')), ['one', 'two', 'gone']);
  const one = card($, 'one');
  const shown = texts(one);
  assert.equal(shown[0], EVIL);
  assert.ok(shown.includes(formatFrontendMessage(M.lastBackup, { time: backupTime('2026-11-18T09:30:00Z', 'en'), reason: M.triggerChange })));
  assert.ok(shown.includes(formatFrontendMessage(M.checkStored, { time: backupTime('2026-11-18T09:30:00Z', 'en') })));
  assert.ok(shown.some(text => text.startsWith('Its backups use 1.2')));
  const rows = walk(one).filter(e => e.getAttribute('data-snapshot'));
  assert.deepEqual(rows.map(r => r.getAttribute('data-snapshot')), ['s2', 's1']);
  assert.deepEqual(buttons(rows[0]).map(b => b.textContent), [M.download, M.restore, M.delete]);
  assert.equal(buttons(rows[0]).at(-1).getAttribute('class'), 'pbtn danger');
  // An empty panel says when its first backup comes; a removed one is marked, says when it goes and offers no restore onto it.
  assert.ok(texts(card($, 'two')).includes(M.noBackups) && texts(card($, 'two')).includes(M.whenBackedUp));
  const gone = card($, 'gone');
  assert.ok(texts(gone).includes(M.removed));
  assert.ok(texts(gone).some(text => text.includes(backupTime('2026-12-10T12:00:00Z', 'en', { dateStyle: 'medium' }))));
  assert.ok(!buttons(gone).some(b => b.textContent === M.backUpNow || b.textContent === M.restore));
  assert.ok(!markup.some(html => html.includes(EVIL)), 'panel text never reaches markup');
});

test('Back up now asks Panel Assistant for a backup of that panel and reads the list again', async () => {
  const { $, hass } = await open({ 'panel_assistant/panel_backups/back_up': () => ({ snapshot_id: 'new' }) });
  hass.ws.length = 0;
  press(card($, 'two'), M.backUpNow);
  await tick(); await tick();
  assert.deepEqual(hass.ws.map(m => m.type), ['panel_assistant/panel_backups/back_up', 'panel_assistant/panel_backups']);
  assert.equal(hass.ws[0].entry_id, 'two');
  assert.ok(texts(card($, 'two')).includes(M.backedUp));
  assert.equal($('#pb-live').textContent, M.backedUp);
});

test('a panel without automatic backups shows one explanation and still offers Back up now', async () => {
  const { $, hass } = await open({
    'panel_assistant/panel_backups': () => {
      const view = list();
      view.panels[0].automatic_backups_available = true;
      view.panels[1].automatic_backups_available = false;
      return view;
    },
    'panel_assistant/panel_backups/back_up': () => ({ snapshot_id: 'new' }),
  });
  const note = M.automaticBackupsUnavailable;
  assert.equal(texts(card($, 'two')).filter(text => text === note).length, 1);
  assert.ok(!texts(card($, 'two')).includes(M.whenBackedUp));
  assert.ok(!texts(card($, 'one')).includes(note));
  assert.ok(!texts(card($, 'gone')).includes(note));
  press(card($, 'two'), M.backUpNow);
  await tick();
  assert.ok(hass.ws.some(msg => msg.type === 'panel_assistant/panel_backups/back_up' && msg.entry_id === 'two'));
});

test('a restore previews what the panel would change, and only a confirmation applies it', async () => {
  const preview = { ok: true, dry_run: true, config_keys: 42, config_warnings: [], config_skipped: ['screen_rotation'], profile_revisions: 1, profile_restart_required: false, wake_words: 0, state_unavailable: false };
  const { $, hass } = await open({ 'panel_assistant/panel_backups/restore': m => (m.dry_run ? preview : { status: 'started' }) });
  hass.ws.length = 0;
  const target = walk(card($, 'one')).find(e => e.getAttribute('data-snapshot') === 's1');
  press(target, M.restore);
  await tick();
  assert.deepEqual(hass.ws, [{ type: 'panel_assistant/panel_backups/restore', entry_id: 'one', source_entry_id: 'one', snapshot_id: 's1', dry_run: true }]);
  const box = walk(card($, 'one')).find(e => e.getAttribute('data-phase'));
  assert.equal(box.getAttribute('data-phase'), 'preview');
  assert.ok(texts(box).includes('Settings to restore: 42'));
  assert.ok(texts(box).includes(formatFrontendMessage(M.previewSkipped, { count: 1 })));
  assert.ok(!texts(box).some(text => text.includes('screen_rotation')), 'a setting is never named by its internal id');
  assert.ok($('#pb-live').textContent.includes('Settings to restore: 42'), 'what it would change is also announced');
  press(box, M.restoreNow);
  await tick(); await tick();
  assert.deepEqual(hass.ws[1], { type: 'panel_assistant/panel_backups/restore', entry_id: 'one', source_entry_id: 'one', snapshot_id: 's1', dry_run: false });
  const done = walk(card($, 'one')).find(e => e.getAttribute('data-phase'));
  assert.equal(done.getAttribute('data-phase'), 'started');
  // After an app restart or a timeout the panel's reply has no final outcome.
  const check = formatFrontendMessage('The restore started, but the result is unknown. Check the settings on {panel} before trying again.', { panel: EVIL });
  assert.ok(texts(done).includes(check), texts(done).join(' '));
  assert.ok($('#pb-live').textContent.includes(check));
  for (const tab of ['logs', 'backups']) { $(`#tab-${tab}`).fire('click', { button: 0, preventDefault() {} }); await tick(); await tick(); }
  assert.ok(!walk(card($, 'one')).some(e => e.getAttribute('data-phase')), 'and the outcome is gone on the next visit');
});

for (const [ended, detail] of [
  ['succeeded', '{panel} was restored.'],
  ['partial', '{panel} was partly restored.'],
  ['failed', '{panel} was not restored.'],
  ['unrecognized', M.restoreStarted],
]) {
  test(`the restore box and announcement report the panel outcome: ${ended}`, async () => {
    const { $ } = await open({ 'panel_assistant/panel_backups/restore': m => (m.dry_run ? { config_keys: 3 } : { status: 'started', ended }) });
    press(walk(card($, 'one')).find(e => e.getAttribute('data-snapshot') === 's1'), M.restore);
    await tick();
    press(card($, 'one'), M.restoreNow);
    await tick(); await tick();
    const expected = formatFrontendMessage(detail, { panel: EVIL });
    const box = walk(card($, 'one')).find(e => e.getAttribute('data-phase'));
    assert.ok(texts(box).includes(expected));
    assert.ok($('#pb-live').textContent.includes(expected));
    press(box, M.close);
    assert.ok(!walk(card($, 'one')).some(e => e.getAttribute('data-phase')));
  });
}

test('a refused before-restore backup says nothing was restored', async () => {
  const { $ } = await open({ 'panel_assistant/panel_backups/restore': m => {
    if (m.dry_run) return { config_keys: 3 };
    throw Object.assign(Error('The panel could not be backed up first, so nothing was restored.'), { code: 'panel_backup_failed' });
  } });
  press(walk(card($, 'one')).find(e => e.getAttribute('data-snapshot') === 's2'), M.restore);
  await tick();
  press(walk(card($, 'one')).find(e => e.getAttribute('data-phase')), M.restoreNow);
  await tick(); await tick();
  const box = walk(card($, 'one')).find(e => e.getAttribute('data-phase'));
  assert.equal(box.getAttribute('data-phase'), 'error');
  assert.ok(texts(box).includes(M.restoreNotBackedUp));
});

// Home Assistant and the panel stay up while only this browser's connection drops: the reply to `command` is
// held, `finished` is what the list reads once Home Assistant has done the work, and the drop refuses the
// pending request as the connection library does. Without `lost` the same work is answered normally.
async function workWhileConnected({ command, reply, finished, begin, lost }) {
  const view = list();
  let up = true;
  let settle;
  const { $, hass } = await open({
    // A request sent while the connection is down gets no answer from it.
    'panel_assistant/panel_backups': () => (up ? structuredClone(view) : new Promise(() => {})),
    [command]: m => (m.dry_run ? { config_keys: 3 } : new Promise((resolve, reject) => { settle = { resolve, reject }; })),
  });
  await begin($);
  assert.ok(settle, 'the request is waiting for its reply');
  if (lost) {
    up = false;
    hass.connection.connected = false;
    hass.connection.listeners.get('disconnected')?.();
    settle.reject({ type: 'result', success: false, error: { code: 3, message: 'Connection lost' } });
    await tick(); await tick();
  }
  finished(view.panels[0]);
  if (lost) {
    up = true;
    hass.connection.connected = true;
    hass.connection.listeners.get('ready')();
  } else settle.resolve(reply);
  await tick(); await tick();
  return texts(card($, 'one'));
}

for (const lost of [false, true]) {
  test(`a restore the panel completed is not reported as nothing changed ${lost ? 'after the browser lost its connection' : 'while the browser stays connected'}`, async () => {
    const shown = await workWhileConnected({
      lost, command: 'panel_assistant/panel_backups/restore', reply: { status: 'started' },
      begin: async $ => {
        press(walk(card($, 'one')).find(e => e.getAttribute('data-snapshot') === 's1'), M.restore);
        await tick();
        press(walk(card($, 'one')).find(e => e.getAttribute('data-phase')), M.restoreNow);
        await tick();
      },
      finished: panel => {
        panel.snapshots.push(snap('before', '2026-11-19T10:00:00Z', 'before_restore'));
        panel.log.unshift({ at: '2026-11-19T10:00:05Z', event: 'restored', detail: 'one/s1' }, { at: '2026-11-19T10:00:00Z', event: 'stored', detail: 'before' });
      },
    });
    assert.ok(shown.includes(formatFrontendMessage(M.lastBackup, { time: backupTime('2026-11-19T10:00:00Z', 'en'), reason: M.triggerBeforeRestore })), 'the list was read again after the restore');
    assert.ok(!shown.includes(M.restoreFailed), `the panel was restored, but the page says: ${M.restoreFailed}`);
  });

  test(`a backup Home Assistant kept is not reported as failed ${lost ? 'after the browser lost its connection' : 'while the browser stays connected'}`, async () => {
    const shown = await workWhileConnected({
      lost, command: 'panel_assistant/panel_backups/back_up', reply: { snapshot_id: 'new' },
      begin: async $ => { press(card($, 'one'), M.backUpNow); await tick(); },
      finished: panel => {
        panel.snapshots.push(snap('new', '2026-11-19T10:00:00Z', 'manual'));
        panel.log.unshift({ at: '2026-11-19T10:00:00Z', event: 'stored', detail: 'new' });
      },
    });
    assert.ok(shown.includes(formatFrontendMessage(M.lastBackup, { time: backupTime('2026-11-19T10:00:00Z', 'en'), reason: M.triggerManual })), 'the list was read again after the backup');
    assert.ok(!shown.includes(M.backUpFailed), `the backup was kept, but the page says: ${M.backUpFailed}`);
  });

  test(`a backup Home Assistant deleted is not reported as kept ${lost ? 'after the browser lost its connection' : 'while the browser stays connected'}`, async () => {
    globalThis.window.confirm = () => true;
    const shown = await workWhileConnected({
      lost, command: 'panel_assistant/panel_backups/delete', reply: {},
      begin: async $ => { press(walk(card($, 'one')).find(e => e.getAttribute('data-snapshot') === 's1'), M.delete); await tick(); },
      finished: panel => { panel.snapshots = panel.snapshots.filter(kept => kept.id !== 's1'); },
    });
    assert.ok(shown.includes(formatFrontendPlural(M, 'backups', 'backupsMany', 1, { count: 1 })), 'the list was read again after the delete');
    assert.ok(!shown.includes(M.deleteFailed), `the backup was deleted, but the page says: ${M.deleteFailed}`);
    assert.ok(shown.includes(lost ? M.deleteUnknown : M.deleted));
  });
}

test('a replacement panel restores from another panel\'s backup chosen in a pop-up menu, removed panels included', async () => {
  const { $, hass } = await open({ 'panel_assistant/panel_backups/restore': () => ({ config_keys: 7 }) });
  const two = card($, 'two');
  assert.ok(!walk(two).some(e => e.tagName === 'input' && e.getAttribute('type') === 'radio'));
  const menu = walk(two).find(e => e.tagName === 'select');
  const groups = menu.children.filter(e => e.tagName === 'optgroup');
  assert.deepEqual(groups.map(g => g.getAttribute('label')), [EVIL, formatFrontendMessage(M.removedPanelName, { panel: 'Panel C' })]);
  assert.deepEqual(groups[0].children.map(o => o.getAttribute('value')), ['one\ns2', 'one\ns1']);
  hass.ws.length = 0;
  menu.fire('change', { target: { value: 'gone\nold' } });
  await tick();
  assert.deepEqual(hass.ws, [{ type: 'panel_assistant/panel_backups/restore', entry_id: 'two', source_entry_id: 'gone', snapshot_id: 'old', dry_run: true }]);
  const box = walk(card($, 'two')).find(e => e.getAttribute('data-phase'));
  assert.ok(texts(box).includes(formatFrontendMessage(M.restoreTitleOther, { panel: 'Panel B', source: 'Panel C', time: backupTime('2026-11-09T03:00:00Z', 'en') })));
});

test('Delete asks first and removes only that backup', async () => {
  const { $, hass } = await open({ 'panel_assistant/panel_backups/delete': () => ({}) });
  const asked = [];
  window.confirm = question => { asked.push(question); return asked.length > 1; };
  const row = walk(card($, 'one')).find(e => e.getAttribute('data-snapshot') === 's1');
  hass.ws.length = 0;
  press(row, M.delete);
  await tick();
  assert.equal(hass.ws.length, 0, 'declined: nothing is deleted');
  press(walk(card($, 'one')).find(e => e.getAttribute('data-snapshot') === 's1'), M.delete);
  await tick(); await tick();
  assert.deepEqual(hass.ws[0], { type: 'panel_assistant/panel_backups/delete', entry_id: 'one', snapshot_id: 's1' });
  assert.ok(asked[0].includes(backupTime('2026-11-16T03:00:00Z', 'en')));
});

test('the same result twice in a row is announced twice: the status line is emptied before each action', async () => {
  const { $, hass } = await open({ 'panel_assistant/panel_backups/delete': () => ({}) });
  window.confirm = () => true;
  hass.fetchWithAuth = async () => ({ ok: false, status: 500 });
  const snapshot = id => walk(card($, 'one')).find(e => e.getAttribute('data-snapshot') === id);
  for (const [action, said] of [[M.delete, M.deleted], [M.download, M.downloadFailed]]) {
    for (const id of ['s1', 's2']) {
      press(snapshot(id), action);
      assert.equal($('#pb-live').textContent, '', `${action} ${id}`);
      await tick(); await tick();
      assert.equal($('#pb-live').textContent, said);
    }
  }
});

test('Download fetches the kept archive with the signed-in user and saves it under the snapshot id', async () => {
  const { $, hass } = await open();
  const fetched = [];
  const clicked = [];
  hass.fetchWithAuth = async path => { fetched.push(path); return { ok: true, blob: async () => new Blob(['zip']) }; };
  const createElement = document.createElement;
  document.createElement = tag => { const element = createElement(tag); if (tag === 'a') element.click = () => clicked.push(element.getAttribute('download')); return element; };
  try {
    press(walk(card($, 'one')).find(e => e.getAttribute('data-snapshot') === 's2'), M.download);
    await tick(); await tick();
  } finally { document.createElement = createElement; }
  assert.deepEqual(fetched, ['/api/panel_assistant/panel_backups/one/s2']);
  assert.deepEqual(clicked, ['panel-backup-s2.zip']);
});

test('helpers: the last check, the restore sources and the preview lines', () => {
  assert.equal(lastCheck([{ at: '2026-11-18T01:00:00Z', event: 'deleted' }, { at: '2026-11-17T01:00:00Z', event: 'failed' }, { at: '2026-11-16T01:00:00Z', event: 'unchanged' }]).event, 'failed');
  assert.equal(lastCheck([{ at: 'x', event: 'stored' }]), null);
  const { panels } = list();
  assert.deepEqual(sourcesFor(panels, 'two').map(s => s.panel.entry_id), ['one', 'gone']);
  assert.deepEqual(sourcesFor(panels, 'one').map(s => s.panel.entry_id), ['gone']);
  assert.deepEqual(previewLines({ config_keys: 0, profile_restart_required: true, mystery: 'x' }, M), ['Settings to restore: 0', M.previewRestart]);
  assert.deepEqual(previewLines(null, M), []);
  assert.deepEqual(previewLines({ config_skipped: ['adb_enabled', 'ha_ca'], config_warnings: ['adb_enabled: kept off', 'Sign in again after the restore'] }, M),
    [formatFrontendMessage(M.previewSkipped, { count: 2 }), 'Sign in again after the restore'], 'a skipped setting is counted, not repeated');
});

test('a restore being applied is never replaced by another preview, and its outcome still shows', async () => {
  let finish;
  const { $, hass } = await open({ 'panel_assistant/panel_backups/restore': m => (m.dry_run ? { config_keys: 1 } : new Promise(resolve => { finish = resolve; })) });
  press(walk(card($, 'one')).find(e => e.getAttribute('data-snapshot') === 's2'), M.restore);
  await tick();
  press(walk(card($, 'one')).find(e => e.getAttribute('data-phase')), M.restoreNow);
  await tick();
  hass.ws.length = 0;
  press(walk(card($, 'one')).find(e => e.getAttribute('data-snapshot') === 's1'), M.restore);
  walk(card($, 'two')).find(e => e.tagName === 'select').fire('change', { target: { value: 'one\ns1' } });
  await tick();
  assert.equal(hass.ws.filter(m => m.type === 'panel_assistant/panel_backups/restore').length, 0, 'no second restore while one is applied');
  finish({ status: 'started' });
  await tick(); await tick();
  assert.equal(walk(card($, 'one')).find(e => e.getAttribute('data-phase')).getAttribute('data-phase'), 'started');
});

test('a panel without room for the restore says so, in the preview and when it is applied', async () => {
  for (const refusedAt of [true, false]) {
    const { $ } = await open({ 'panel_assistant/panel_backups/restore': msg => {
      if (msg.dry_run === refusedAt) throw Object.assign(Error('insufficient-storage'), { code: 'panel_storage_full' });
      return { dry_run: true };
    } });
    press(walk(card($, 'one')).find(e => e.getAttribute('data-snapshot') === 's1'), M.restore);
    await tick();
    if (!refusedAt) { press(card($, 'one'), M.restoreNow); await tick(); }
    const box = walk(card($, 'one')).find(e => e.getAttribute('data-phase'));
    assert.ok(texts(box).includes(M.restoreNoSpace));
  }
});

test('a preview the panel refuses shows the panel\'s own reason', async () => {
  const reason = 'invalid backup config';
  const { $ } = await open({ 'panel_assistant/panel_backups/restore': () => { throw Object.assign(Error(reason), { code: 'panel_restore_failed' }); } });
  press(walk(card($, 'one')).find(e => e.getAttribute('data-snapshot') === 's1'), M.restore);
  await tick();
  const box = walk(card($, 'one')).find(e => e.getAttribute('data-phase'));
  assert.equal(box.getAttribute('data-phase'), 'error');
  assert.ok(texts(box).includes(formatFrontendMessage(M.restoreRefused, { reason })), texts(box).join(' | '));
  assert.ok(!buttons(box).some(b => b.textContent === M.restoreNow));
});

test('a preview that got no answer says nothing was changed', async () => {
  for (const code of ['panel_not_connected', 'panel_restore_unconfirmed']) {
    const { $ } = await open({ 'panel_assistant/panel_backups/restore': () => { throw Object.assign(Error('no answer'), { code }); } });
    press(walk(card($, 'one')).find(e => e.getAttribute('data-snapshot') === 's1'), M.restore);
    await tick();
    const box = walk(card($, 'one')).find(e => e.getAttribute('data-phase'));
    assert.ok(texts(box).includes(M.previewFailed), code);
    assert.ok(!buttons(box).some(b => b.textContent === M.restoreNow));
  }
});

test('Back up now that fails also points at Home Assistant storage, not only the connection', async () => {
  const { $ } = await open({ 'panel_assistant/panel_backups/back_up': () => { throw Object.assign(Error('The panel could not be backed up.'), { code: 'panel_backup_failed' }); } });
  press(card($, 'one'), M.backUpNow);
  await tick(); await tick(); await tick();
  assert.ok(texts(card($, 'one')).some(text => text.includes('check that Home Assistant has free storage space')));
});


test('a replacement is offered only backups taken on the same hardware, where both say', () => {
  const panel = (entry_id, profile, ids = ['s']) => ({ entry_id, profile, snapshots: ids.map(id => ({ id, taken_at: '2026-11-01T00:00:00Z' })) });
  const panels = [panel('new', 'sonoff-86'), panel('same', 'sonoff-86'), panel('other', 'tuya-tpa10'), panel('unknown', null)];
  assert.deepEqual(sourcesFor(panels, 'new').map(s => s.panel.entry_id), ['same', 'unknown']);
  assert.deepEqual(sourcesFor([panel('bare', null), ...panels], 'bare').map(s => s.panel.entry_id), ['new', 'same', 'other', 'unknown']);
});

test('a busy panel says so, at the preview and at the restore', async () => {
  const busy = () => { throw Object.assign(Error('The panel is busy with another operation; nothing was changed.'), { code: 'panel_busy' }); };
  const previewing = await open({ 'panel_assistant/panel_backups/restore': busy });
  press(walk(card(previewing.$, 'one')).find(e => e.getAttribute('data-snapshot') === 's2'), M.restore);
  await tick(); await tick();
  const preview = walk(card(previewing.$, 'one')).find(e => e.getAttribute('data-phase'));
  assert.equal(preview.getAttribute('data-phase'), 'error');
  assert.ok(texts(preview).includes(M.panelBusy));

  const { $ } = await open({ 'panel_assistant/panel_backups/restore': m => (m.dry_run ? { config_keys: 3 } : busy()) });
  press(walk(card($, 'one')).find(e => e.getAttribute('data-snapshot') === 's2'), M.restore);
  await tick();
  press(walk(card($, 'one')).find(e => e.getAttribute('data-phase')), M.restoreNow);
  await tick(); await tick();
  const box = walk(card($, 'one')).find(e => e.getAttribute('data-phase'));
  assert.equal(box.getAttribute('data-phase'), 'error');
  assert.ok(texts(box).includes(M.panelBusy));
});

test('a backup that can no longer be used says to choose another, at the preview and at the restore', async () => {
  const unusable = () => { throw Object.assign(Error('That backup is no longer kept.'), { code: 'panel_backup_not_found' }); };
  const previewing = await open({ 'panel_assistant/panel_backups/restore': unusable });
  press(walk(card(previewing.$, 'one')).find(e => e.getAttribute('data-snapshot') === 's2'), M.restore);
  await tick(); await tick();
  assert.ok(texts(walk(card(previewing.$, 'one')).find(e => e.getAttribute('data-phase'))).includes(M.restoreBackupUnusable));

  const { $ } = await open({ 'panel_assistant/panel_backups/restore': m => (m.dry_run ? { config_keys: 3 } : unusable()) });
  press(walk(card($, 'one')).find(e => e.getAttribute('data-snapshot') === 's2'), M.restore);
  await tick();
  press(walk(card($, 'one')).find(e => e.getAttribute('data-phase')), M.restoreNow);
  await tick(); await tick();
  assert.ok(texts(walk(card($, 'one')).find(e => e.getAttribute('data-phase'))).includes(M.restoreBackupUnusable));
});

test('a restore the panel did not confirm is not reported as refused', async () => {
  const { $ } = await open({ 'panel_assistant/panel_backups/restore': m => {
    if (m.dry_run) return { config_keys: 3 };
    throw Object.assign(Error('The panel did not confirm the restore.'), { code: 'panel_restore_unconfirmed' });
  } });
  press(walk(card($, 'one')).find(e => e.getAttribute('data-snapshot') === 's2'), M.restore);
  await tick();
  press(walk(card($, 'one')).find(e => e.getAttribute('data-phase')), M.restoreNow);
  await tick(); await tick();
  assert.ok(texts(walk(card($, 'one')).find(e => e.getAttribute('data-phase'))).includes(M.restoreFailed));
});

test('Back up now on a busy panel says it is busy', async () => {
  const { $ } = await open({ 'panel_assistant/panel_backups/back_up': () => { throw Object.assign(Error('busy'), { code: 'panel_busy' }); } });
  press(card($, 'one'), M.backUpNow);
  await tick(); await tick(); await tick();
  assert.ok(texts(card($, 'one')).includes(M.panelBusy));
});

test('backup cleanup reports pending work, freed space and why a local copy was kept', async () => {
  const { $ } = await open({
    'panel_assistant/panel_backups': () => {
      const view = list();
      view.panels[0].reclaim = { status: 'pending', reclaimed_bytes: 0, reason: 'busy' };
      view.panels[1].reclaim = { status: 'reclaimed', reclaimed_bytes: 2400000, reason: null };
      view.panels[2].reclaim = { status: 'retained', reclaimed_bytes: 0, reason: 'local-recovery-required' };
      return view;
    },
  });
  assert.ok(texts(card($, 'one')).includes('Panel backup cleanup is pending.'));
  assert.ok(texts(card($, 'one')).includes('The panel is busy.'));
  assert.ok(texts(card($, 'two')).includes('Freed 2.4 MB on the panel.'));
  assert.ok(texts(card($, 'gone')).includes('The panel still needs a local recovery copy.'));
});

test('backup cleanup shows an expired request as the reason a local copy was kept', async () => {
  const { $ } = await open({
    'panel_assistant/panel_backups': () => {
      const view = list();
      view.panels[0].reclaim = { status: 'retained', reclaimed_bytes: 0, reason: 'expired' };
      return view;
    },
  });
  assert.ok(texts(card($, 'one')).includes('The cleanup request expired.'));
});

test('a manual recovery file can be downloaded after its panel and settings backups are gone', async () => {
  const digest = 'ab'.repeat(32);
  const { $, hass } = await open({
    'panel_assistant/panel_backups': () => ({
      panels: [{
        entry_id: 'retired', registered: false, snapshots: [],
        recovery_files: [{ digest, size: 41200, stored_at: '2026-11-20T12:00:00Z' }],
      }],
    }),
  }, [], '/all/settings');
  const link = $('#empty-backups');
  assert.equal(link.hidden, false);
  assert.equal(link.getAttribute('href'), '/panel-assistant/all/backups');
  link.fire('click', { button: 0, preventDefault() {} });
  await tick();
  const retired = card($, 'retired');
  assert.ok(texts(retired).includes('Manual recovery files'));
  assert.ok(!texts(retired).includes(M.noBackups));
  assert.deepEqual(buttons(retired).map(element => element.textContent), [M.download, M.delete]);
  const fetched = [];
  const clicked = [];
  hass.fetchWithAuth = async path => { fetched.push(path); return { ok: true, blob: async () => new Blob(['sqlite']) }; };
  const createElement = document.createElement;
  document.createElement = tag => { const element = createElement(tag); if (tag === 'a') element.click = () => clicked.push(element.getAttribute('download')); return element; };
  try {
    press(retired, M.download);
    await tick(); await tick();
  } finally { document.createElement = createElement; }
  assert.deepEqual(fetched, [`/api/panel_assistant/panel_backups/retired/recovery/${digest}`]);
  assert.deepEqual(clicked, [`panel-recovery-${digest}.sqlite`]);
});

test('manual recovery deletion asks for confirmation and sends the chosen file only', async () => {
  const digest = 'a'.repeat(64);
  const pinned = 'b'.repeat(64);
  const { $, hass } = await open({
    'panel_assistant/panel_backups': () => {
      const view = list();
      view.panels[2].snapshots = [];
      view.panels[2].recovery_files = [
        { digest, size: 41200, stored_at: '2026-11-20T12:00:00Z' },
        { digest: pinned, size: 8800, stored_at: '2026-11-21T12:00:00Z', pinned: true },
      ];
      return view;
    },
    'panel_assistant/panel_backups/delete': () => ({}),
  });
  const retired = card($, 'gone');
  assert.ok(texts(retired).some(text => text.startsWith('Its backups use')));
  assert.equal(buttons(retired).filter(b => b.textContent === M.delete).length, 1);
  const previousConfirm = window.confirm;
  try {
    hass.ws.length = 0;
    window.confirm = () => false;
    press(retired, M.delete);
    await tick();
    assert.deepEqual(hass.ws, []);
    window.confirm = () => true;
    press(retired, M.delete);
    await tick();
    assert.deepEqual(hass.ws[0], {
      type: 'panel_assistant/panel_backups/delete',
      entry_id: 'gone',
      recovery_digest: digest,
    });
  } finally {
    window.confirm = previousConfirm;
  }
});

test('a failed Back up now goes when the panel is checked again, or when the owner leaves', async () => {
  const view = list();
  const { $, hass } = await open({
    'panel_assistant/panel_backups': () => structuredClone(view),
    'panel_assistant/panel_backups/back_up': () => { throw Object.assign(Error('no'), { code: 'panel_not_connected' }); },
  });
  const failed = () => texts(card($, 'one')).includes(M.backUpFailed);
  const fail = async () => { press(card($, 'one'), M.backUpNow); await tick(); await tick(); };
  await fail();
  await hass.notice('backups'); await tick();
  assert.ok(failed(), 'a refresh with nothing newer keeps it');
  view.panels[0].snapshots.push(snap('new', '2026-11-19T10:00:00Z', 'change'));
  view.panels[0].log.unshift({ at: '2026-11-19T10:00:00Z', event: 'stored', detail: 'new' });
  await hass.notice('backups'); await tick();
  assert.ok(!failed());
  assert.equal($('#pb-live').textContent, '');
  await fail();
  assert.ok(failed());
  for (const tab of ['logs', 'backups']) { $(`#tab-${tab}`).fire('click', { button: 0, preventDefault() {} }); await tick(); await tick(); }
  assert.ok(!failed());
});

for (const [action, refused, act, shown] of [
  ['back_up', 'panel_not_connected', one => press(one, M.backUpNow), M.backUpFailed],
  ['delete', 'panel_not_connected', one => press(one, M.delete), M.deleteFailed],
  ['restore', 'panel_restore_failed', async (one, $) => { press(one, M.restore); await tick(); press(card($, 'one'), M.restoreNow); }, 'Not enough memory.'],
]) {
  test(`a refused ${action} is shown before the list is read again, so leaving clears only what was seen`, async t => {
    const previousConfirm = window.confirm;
    t.after(() => { window.confirm = previousConfirm; });
    window.confirm = () => true;
    let hold = false; const waiting = [];
    const { $ } = await open({
      'panel_assistant/panel_backups': () => hold ? new Promise(resolve => waiting.push(() => resolve(structuredClone(list())))) : structuredClone(list()),
      [`panel_assistant/panel_backups/${action}`]: message => {
        if (message.dry_run) return { config_keys: 1 };
        hold = true;
        throw Object.assign(Error('Not enough memory.'), { code: refused });
      },
    });
    await act(card($, 'one'), $); await tick(); await tick();
    assert.equal(waiting.length, 1, 'the list is still being read');
    assert.ok(texts(card($, 'one')).some(text => text.includes(shown)), 'the card gives the outcome');
    assert.ok($('#pb-live').textContent.includes(shown), 'and so does the status line');
  });
}

test('a restore refused while the owner is on another tab says so when they come back', async () => {
  let refuse;
  const { $ } = await open({ 'panel_assistant/panel_backups/restore': message => message.dry_run ? { config_keys: 1 }
    : new Promise((_, reject) => { refuse = () => reject(Object.assign(Error('Not enough memory.'), { code: 'panel_restore_failed' })); }) });
  const go = async tab => { $(`#tab-${tab}`).fire('click', { button: 0, preventDefault() {} }); await tick(); await tick(); };
  press(card($, 'one'), M.restore); await tick();
  press(card($, 'one'), M.restoreNow); await tick();
  await go('logs'); refuse(); await tick(); await go('backups');
  assert.ok(texts(card($, 'one')).includes(formatFrontendMessage(M.restoreRefused, { reason: 'Not enough memory.' })));
});

test('a Back up now that failed while the owner is on another tab says so, though the failure itself was logged', async () => {
  const view = list();
  let refuse;
  const { $, hass } = await open({
    'panel_assistant/panel_backups': () => structuredClone(view),
    'panel_assistant/panel_backups/back_up': () => new Promise((_, reject) => { refuse = () => {
      view.panels[0].log.unshift({ at: '2026-11-19T10:00:00Z', event: 'failed', detail: 'unreadable' });
      reject(Object.assign(Error('no'), { code: 'panel_backup_failed' }));
    }; }),
  });
  const go = async tab => { $(`#tab-${tab}`).fire('click', { button: 0, preventDefault() {} }); await tick(); await tick(); };
  press(card($, 'one'), M.backUpNow); await tick();
  await go('logs'); refuse(); await tick(); await go('backups');
  assert.ok(texts(card($, 'one')).includes(M.backUpFailed));
  assert.equal($('#pb-live').textContent, M.backUpFailed);
  view.panels[0].log.unshift({ at: '2026-11-19T11:00:00Z', event: 'unchanged', detail: 's2' });
  await hass.notice('backups'); await tick();
  assert.ok(!texts(card($, 'one')).includes(M.backUpFailed), 'a later check still clears it');
});

test('a refused restore stays on the card when the backup kept first pushed the restored one off the list', async () => {
  const view = list();
  const { $ } = await open({
    'panel_assistant/panel_backups': () => structuredClone(view),
    'panel_assistant/panel_backups/restore': message => {
      if (message.dry_run) return { config_keys: 1 };
      view.panels[0].snapshots = [snap('kept', '2026-11-19T10:00:00Z', 'before_restore'), snap('s2', '2026-11-18T09:30:00Z', 'change')];
      throw Object.assign(Error('Not enough memory.'), { code: 'panel_restore_failed' });
    },
  });
  press(walk(card($, 'one')).find(e => e.getAttribute('data-snapshot') === 's1'), M.restore); await tick();
  press(card($, 'one'), M.restoreNow); await tick(); await tick();
  assert.ok(!walk(card($, 'one')).some(e => e.getAttribute('data-snapshot') === 's1'));
  const boxes = walk(card($, 'one')).filter(e => e.getAttribute('data-phase'));
  assert.equal(boxes.length, 1);
  assert.ok(texts(boxes[0]).includes(formatFrontendMessage(M.restoreRefused, { reason: 'Not enough memory.' })));
});

test('the first check a panel ever has clears its failed Back up now', async () => {
  const view = list();
  const { $, hass } = await open({
    'panel_assistant/panel_backups': () => structuredClone(view),
    'panel_assistant/panel_backups/back_up': () => { throw Object.assign(Error('no'), { code: 'panel_not_connected' }); },
  });
  press(card($, 'two'), M.backUpNow); await tick(); await tick();
  assert.ok(texts(card($, 'two')).includes(M.backUpFailed));
  view.panels[1].log.unshift({ at: '2026-11-19T11:00:00Z', event: 'stored', detail: 'new' });
  await hass.notice('backups'); await tick();
  assert.ok(!texts(card($, 'two')).includes(M.backUpFailed));
});
