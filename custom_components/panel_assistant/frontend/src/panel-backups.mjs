import { frontendMessages, formatFrontendMessage, formatFrontendPlural } from './frontend-localization.mjs';
import { keyedRows, setAttr, setHidden, setText } from './dom-update.mjs';
// All panels → Backups: what Panel Assistant keeps of each panel's settings, and the way back.
// One card per panel: its last backup and why it was taken, its last check, the space its backups use,
// Back up now, the kept backups (Download, Restore…, Delete), and on a panel still in Home Assistant a
// restore from another panel's backup, for a replacement. A restore is two steps: the panel previews what
// it would change, then the owner confirms. Read when the tab opens, after each action or when backups change.
// Panel text is only ever assigned as text, never markup.

const PREFIX = 'panel_assistant/panel_backups';
const TRIGGERS = { scheduled: 'triggerScheduled', change: 'triggerChange', before_update: 'triggerBeforeUpdate', before_restore: 'triggerBeforeRestore', manual: 'triggerManual' };
const CHECKS = { stored: 'checkStored', unchanged: 'checkUnchanged', failed: 'checkFailed' };
const RESTORE_RESULTS = new Map([
  ['succeeded', 'restoreDone'], ['partial', 'restorePartial'], ['failed', 'restoreNotRestored'],
]);
const RECLAIM = new Map([
  ['pending', 'reclaimPending'], ['reclaimed', 'reclaimCompleted'],
  ['retained', 'reclaimRetained'], ['failed', 'reclaimFailed'],
]);
const RETAINED_REASONS = new Map([
  ['busy', 'reclaimBusy'], ['unsupported', 'reclaimUnsupported'],
  ['changed', 'reclaimChanged'], ['local-recovery-required', 'reclaimLocalRecovery'],
  ['ambiguous', 'reclaimAmbiguous'], ['delete-failed', 'reclaimDeleteFailed'],
  ['read-only-storage', 'reclaimReadOnly'], ['expired', 'reclaimExpired'],
  ['central-recovery-unavailable', 'reclaimCentralUnavailable'], ['transfer-failed', 'reclaimTransferFailed'],
]);

export const BACKUPS_CSS = `/* Backups: a backup card reads well from about 300 px, so the wall uses narrower tracks than the shared
     400 px card grid and a laptop shows three across (four or five on a wide window). A grid, not a column
     wall: Safari's column balancing poured every card into the first column while the others stood empty,
     on and off as the cards changed (seen 2026-12-11), and a grid's track count follows only its width. */
  .all #pb-panels{grid-template-columns:repeat(auto-fill,minmax(min(300px,100%),1fr))}`;

export const BACKUPS_MARKUP = `<div id="all-backups" hidden>
  <span id="pb-live" class="ov-live" role="status"></span>
  <p id="pb-intro" class="note note-measure"></p>
  <p id="pb-status" class="muted" hidden></p>
  <div id="pb-panels" class="card-grid"></div>
</div>`;

const TEXT = { 'pb-intro': 'intro' };

const time = value => { const at = Date.parse(value ?? ''); return Number.isNaN(at) ? null : at; };

// A moment in the viewer's language and time zone; the year only when it is not this year.
export function backupTime(value, language, options) {
  const at = time(value);
  if (at === null) return String(value ?? '');
  const year = new Date(at).getFullYear() !== new Date().getFullYear() ? { year: 'numeric' } : {};
  try { return new Intl.DateTimeFormat(language || undefined, options ?? { month: 'short', day: 'numeric', ...year, hour: 'numeric', minute: '2-digit' }).format(at); } catch { return new Date(at).toLocaleString(); }
}

// Bytes as the viewer's language writes them: B, kB or MB, one decimal at most.
export function backupSize(bytes, language) {
  const value = Number(bytes) || 0;
  const [unit, amount] = value < 1000 ? ['byte', value] : value < 1e6 ? ['kilobyte', value / 1e3] : ['megabyte', value / 1e6];
  try { return new Intl.NumberFormat(language || undefined, { style: 'unit', unit, maximumFractionDigits: 1 }).format(amount); } catch { return `${amount.toFixed(1)} ${unit}`; }
}

// The newest attempt that asked the panel for its settings: a backup kept, nothing changed, or a failure.
export function lastCheck(log) {
  return (Array.isArray(log) ? log : []).filter(row => CHECKS[row?.event] && time(row.at) !== null)
    .reduce((newest, row) => (!newest || time(row.at) > time(newest.at) ? row : newest), null);
}


const newestFirst = snapshots => [...(Array.isArray(snapshots) ? snapshots : [])].sort((a, b) => (time(b.taken_at) ?? 0) - (time(a.taken_at) ?? 0));

// The backups another panel's restore may start from: every other panel's, removed ones included, newest
// first. Where both panels name their hardware profile, only the same hardware is offered.
export function sourcesFor(panels, target) {
  const own = panels.find(panel => panel.entry_id === target)?.profile ?? null;
  return panels.filter(panel => panel.entry_id !== target && panel.snapshots.length
    && (own === null || panel.profile === null || panel.profile === own))
    .map(panel => ({ panel, snapshots: newestFirst(panel.snapshots) }));
}

function validPanels(view) {
  if (!Array.isArray(view?.panels)) return null;
  return view.panels.filter(panel => panel && typeof panel.entry_id === 'string').map(panel => ({
    entry_id: panel.entry_id, name: typeof panel.name === 'string' && panel.name ? panel.name : panel.entry_id,
    removed_at: typeof panel.removed_at === 'string' ? panel.removed_at : null, stored_bytes: Number(panel.stored_bytes) || 0,
    delete_after: typeof panel.delete_after === 'string' ? panel.delete_after : null,
    profile: typeof panel.profile === 'string' && panel.profile ? panel.profile : null,
    snapshots: newestFirst((Array.isArray(panel.snapshots) ? panel.snapshots : []).filter(s => s && typeof s.id === 'string')),
    log: Array.isArray(panel.log) ? panel.log : [],
    registered: panel.registered !== false,
    reclaim: panel.reclaim,
    recovery_files: Array.isArray(panel.recovery_files)
      ? panel.recovery_files.filter(file => typeof file?.digest === 'string' && /^[a-f0-9]{64}$/.test(file.digest))
      : [],
    automatic_backups_available: panel.automatic_backups_available !== false,
  }));
}

function el(tag, attrs = {}, text) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs)) element.setAttribute(name, value);
  if (text !== undefined) element.textContent = text;
  return element;
}

const button = (text, kind, onClick) => {
  const element = el('button', { class: kind ? `pbtn ${kind}` : 'pbtn', type: 'button' }, text);
  element.addEventListener('click', onClick);
  return element;
};

// The facts a restore preview reports (the panel's dry run), as plain lines; anything else it says is left out.
export function previewLines(result, m) {
  const lines = [];
  if (!result || typeof result !== 'object') return lines;
  const count = (key, value) => { if (Number.isInteger(value)) lines.push(formatFrontendMessage(m[key], { count: value })); };
  count('previewSettings', result.config_keys);
  if (result.profile_revisions > 0) count('previewProfiles', result.profile_revisions);
  if (result.wake_words > 0) count('previewWakeWords', result.wake_words);
  if (Number(result.companion_files) > 0 || (typeof result.companion_pkg === 'string' && result.companion_pkg)) lines.push(m.previewCompanion);
  const list = value => (Array.isArray(value) ? value : []).map(String).filter(Boolean);
  const skipped = list(result.config_skipped);
  if (skipped.length) lines.push(formatFrontendMessage(m.previewSkipped, { count: skipped.length }));
  // A skipped setting is counted above; its own warning would only repeat it by its internal name.
  for (const warning of list(result.config_warnings)) if (!skipped.some(name => warning.startsWith(`${name}:`))) lines.push(warning);
  if (result.profile_restart_required === true) lines.push(m.previewRestart);
  if (result.state_unavailable === true) lines.push(m.previewStateUnavailable);
  return lines;
}

// The connection dropped before the answer came. The work may have been done, or never asked for.
const replyLost = error => error?.error?.code === 3;

export class PanelBackups {
  #root; #host; #shown = false; #panels = null; #error = false; #request = 0;
  // Per panel: the action under way or its result ({ kind, key, values }); the backups list left open;
  // the backup chosen in its "from another panel" menu.
  #status = new Map(); #open = new Set(); #recoveryOpen = new Set(); #choice = new Map();
  // The one restore in progress: { target, source, snapshot, phase: previewing|preview|applying|started|error, lines, key, values }.
  #restore = null;
  // Its box, as last drawn.
  #box = null;
  // The action or restore that spoke last. A card is rebuilt with its message in it, which a screen reader may
  // miss, so the message is also written to the page's one lasting status line.
  #said = null;
  #$ = id => this.#root.querySelector(`#${id}`);

  constructor(root, host) { this.#root = root; this.#host = host; }

  get #language() { const hass = this.#host.hass(); return hass?.locale?.language ?? hass?.language; }
  get #m() { return frontendMessages('backups', this.#host.hass()?.language); }

  show() { const opening = !this.#shown; this.#shown = true; if (opening) this.load(); this.render(); }
  hide() { if (this.#shown) this.#left(); this.#shown = false; this.#request++; this.render(); }

  // The owner left Backups: what has finished goes. Work under way and an undecided restore stay.
  #left() {
    for (const [id, said] of this.#status) if (said.kind !== 'busy') this.#status.delete(id);
    if (['started', 'error'].includes(this.#restore?.phase)) this.#cancel();
    this.#said = null;
  }

  async load() {
    const hass = this.#host.hass();
    if (!this.#shown || !hass?.callWS) return;
    const request = ++this.#request;
    try {
      const panels = validPanels(await hass.callWS({ type: PREFIX }));
      if (request !== this.#request) return;
      this.#panels = panels ?? this.#panels;
      // A failed Back up now goes once the panel has been checked since. The first list after it may hold the
      // failed check itself, so later ones are compared with that.
      if (panels) for (const [id, said] of this.#status) if ('checked' in said) {
        const checked = lastCheck(this.#panel(id)?.log)?.at ?? null;
        if (said.checked === undefined) said.checked = checked;
        if (said.checked !== checked) { this.#status.delete(id); if (this.#said === said) this.#said = null; }
      }
      this.#error = !panels;
    } catch {
      if (request !== this.#request) return;
      this.#error = true;
    }
    this.render();
  }

  #panel(entryId) { return this.#panels?.find(panel => panel.entry_id === entryId); }
  // Drawn at once, before the list is read again: leaving Backups clears a result, so it must have been seen.
  #say(entryId, kind, key, values = {}) { this.#said = { kind, key, values }; this.#status.set(entryId, this.#said); this.render(); }
  // Before an action whose result may read the same as the last: the status line announces only a change.
  #unsay() { this.#said = null; this.render(); }
  #phase(restore, changes) { this.#said = Object.assign(restore, changes); }

  async #backUp(entryId) {
    this.#say(entryId, 'busy', 'backingUp');
    try {
      await this.#host.hass().callWS({ type: `${PREFIX}/back_up`, entry_id: entryId });
      this.#say(entryId, 'ok', 'backedUp');
    } catch (error) {
      this.#say(entryId, 'error', replyLost(error) ? 'backUpUnknown' : error?.code === 'panel_busy' ? 'panelBusy' : 'backUpFailed');
      this.#said.checked = undefined;
    }
    await this.load();
  }

  async #delete(entryId, takenAt, target) {
    const m = this.#m;
    if (!window.confirm(formatFrontendMessage(m.deleteConfirm, { time: backupTime(takenAt, this.#language) }))) return;
    this.#unsay();
    try {
      await this.#host.hass().callWS({ type: `${PREFIX}/delete`, entry_id: entryId, ...target });
      this.#say(entryId, 'ok', 'deleted');
    } catch (error) {
      const key = replyLost(error) ? 'deleteUnknown' : error?.code === 'panel_backup_pinned' ? 'backupPinned'
        : error?.code === 'panel_backup_not_found' ? 'notKept' : 'deleteFailed';
      this.#say(entryId, 'error', key);
    }
    await this.load();
  }

  async #download(entryId, path, filename) {
    this.#unsay();
    const hass = this.#host.hass();
    try {
      const response = await hass.fetchWithAuth(`/api/${PREFIX}/${encodeURIComponent(entryId)}/${path}`);
      if (!response.ok) throw Error(String(response.status));
      const url = URL.createObjectURL(await response.blob());
      const link = el('a', { href: url, download: filename });
      this.#root.append?.(link);
      link.click();
      link.remove?.();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch {
      this.#say(entryId, 'error', 'downloadFailed');
    }
  }

  // Step one: the target panel says what this backup would change. Nothing changes on the panel.
  async #preview(target, source, snapshotId) {
    const snapshot = this.#panel(source)?.snapshots.find(s => s.id === snapshotId);
    // A restore being applied is never replaced: its outcome is still to come.
    if (!snapshot || this.#restore?.phase === 'applying') return;
    const restore = { target, source, snapshot };
    this.#restore = restore;
    this.#phase(restore, { phase: 'previewing' });
    this.render();
    try {
      const result = await this.#host.hass().callWS({ type: `${PREFIX}/restore`, entry_id: target, source_entry_id: source, snapshot_id: snapshot.id, dry_run: true });
      if (this.#restore !== restore) return;
      this.#phase(restore, { phase: 'preview', lines: previewLines(result, this.#m) });
    } catch (error) {
      if (this.#restore !== restore) return;
      const key = { panel_backup_not_found: 'restoreBackupUnusable', panel_busy: 'panelBusy', panel_storage_full: 'restoreNoSpace', panel_restore_failed: error?.message && 'restoreRefused' }[error?.code] || 'previewFailed';
      this.#phase(restore, { phase: 'error', key, values: { reason: error?.message } });
    }
    this.render();
  }

  // Step two, after the owner confirms: Panel Assistant keeps a "before restore" backup, then the panel restores.
  async #apply() {
    const restore = this.#restore;
    if (restore?.phase !== 'preview') return;
    this.#phase(restore, { phase: 'applying' });
    this.render();
    try {
      const result = await this.#host.hass().callWS({ type: `${PREFIX}/restore`, entry_id: restore.target, source_entry_id: restore.source, snapshot_id: restore.snapshot.id, dry_run: false });
      if (this.#restore !== restore) return;
      this.#phase(restore, { phase: 'started', key: RESTORE_RESULTS.get(result?.ended) ?? 'restoreStarted' });
    } catch (error) {
      if (this.#restore !== restore) return;
      this.#phase(restore, { phase: 'error', ...this.#failure(error) });
    }
    this.render();
    await this.load();
    // The backup kept first adds a row above the outcome, which can push it out of view.
    if (this.#restore === restore) this.#box?.scrollIntoView({ block: 'nearest' });
  }

  #failure(error) {
    if (error?.code === 'panel_backup_not_found') return { key: 'restoreBackupUnusable', values: {} };
    if (error?.code === 'panel_backup_failed') return { key: 'restoreNotBackedUp', values: {} };
    if (error?.code === 'panel_not_connected') return { key: 'notConnected', values: {} };
    if (error?.code === 'panel_busy') return { key: 'panelBusy', values: {} };
    if (error?.code === 'panel_storage_full') return { key: 'restoreNoSpace', values: {} };
    if (error?.code === 'panel_restore_failed' && error?.message) return { key: 'restoreRefused', values: { reason: error.message } };
    if (replyLost(error)) return { key: 'restoreUnknown', values: {} };
    return { key: 'restoreFailed', values: {} };
  }

  // Closing a restore also clears the menu it was chosen in, so the same backup can be chosen again.
  #cancel() { if (this.#restore) this.#choice.delete(this.#restore.target); this.#restore = null; this.render(); }

  #lastSaid(m, language) {
    const said = this.#said;
    if (!said?.phase) return said ? formatFrontendMessage(m[said.key], said.values) : '';
    if (said !== this.#restore) return '';
    const { title, lines, detail } = this.#restoreText(m, language);
    return [title, ...lines, detail].join(' ');
  }

  render() {
    setHidden(this.#$('all-backups'), !this.#shown);
    if (!this.#shown) return;
    const m = this.#m;
    for (const [id, key] of Object.entries(TEXT)) setText(this.#$(id), m[key]);
    const status = this.#$('pb-status');
    const statusKey = this.#error ? 'loadFailed' : this.#panels === null ? 'loading' : this.#panels.length ? '' : 'noPanels';
    setText(status, statusKey ? m[statusKey] : '');
    setAttr(status, 'data-kind', this.#error ? 'error' : null);
    setHidden(status, !statusKey);
    const panels = this.#panels ?? [];
    const language = this.#language;
    setText(this.#$('pb-live'), statusKey ? m[statusKey] : this.#lastSaid(m, language));
    keyedRows(this.#$('pb-panels'), panels, panel => panel.entry_id,
      panel => JSON.stringify([panel, this.#status.get(panel.entry_id), this.#restore?.target === panel.entry_id ? this.#restore : null,
        panel.registered && !panel.removed_at ? sourcesFor(panels, panel.entry_id) : null, this.#open.has(panel.entry_id),
        this.#recoveryOpen.has(panel.entry_id), m.intro, language]),
      panel => this.#card(panel, panels, m, language));
  }

  #card(panel, panels, m, language) {
    const live = panel.registered && !panel.removed_at;
    const card = el('section', { class: 'card', 'data-entry': panel.entry_id });
    const title = el('h2', {}, panel.name);
    if (!live) title.append(el('span', { class: 'pill' }, m.removed));
    card.append(title);

    // Summary: the newest backup and why it was taken, the last check, the space used; Back up now.
    const newest = panel.snapshots[0];
    const summary = el('div', { class: 'frow frow-action' });
    const label = el('div', { class: 'flabel' });
    if (newest || live) label.append(el('span', {}, newest
      ? formatFrontendMessage(m.lastBackup, { time: backupTime(newest.taken_at, language), reason: m[TRIGGERS[newest.trigger]] ?? newest.trigger })
      : m.noBackups));
    const check = lastCheck(panel.log);
    if (live || check) {
      label.append(el('small', {}, check
        ? formatFrontendMessage(m[CHECKS[check.event]], { time: backupTime(check.at, language) })
        : m.notChecked));
    }
    if (panel.snapshots.length || panel.recovery_files.length) label.append(el('small', {}, formatFrontendMessage(m.spaceUsed, { size: backupSize(panel.stored_bytes, language) })));
    if (panel.removed_at && panel.delete_after) {
      label.append(el('small', {}, formatFrontendMessage(m.removedNote, {
        removed: backupTime(panel.removed_at, language, { dateStyle: 'medium' }), due: backupTime(panel.delete_after, language, { dateStyle: 'medium' }),
      })));
    } else if (live && !panel.automatic_backups_available) {
      label.append(el('small', {}, m.automaticBackupsUnavailable));
    } else if (live && !newest) label.append(el('small', {}, m.whenBackedUp));
    const reclaim = RECLAIM.get(panel.reclaim?.status);
    if (reclaim) {
      if (panel.reclaim.reason !== 'unsupported') label.append(el('small', {}, m[reclaim]));
      if (panel.reclaim.reclaimed_bytes > 0) {
        label.append(el('small', {}, formatFrontendMessage(m.reclaimBytes, {
          size: backupSize(panel.reclaim.reclaimed_bytes, language),
        })));
      }
      const reason = RETAINED_REASONS.get(panel.reclaim.reason);
      if (reason) label.append(el('small', {}, m[reason]));
    }
    summary.append(label);
    if (live) {
      const control = el('div', { class: 'fctl' });
      const busy = this.#status.get(panel.entry_id)?.kind === 'busy';
      const backUp = button(m.backUpNow, '', () => { if (!busy) this.#backUp(panel.entry_id); });
      backUp.disabled = busy;
      control.append(backUp);
      summary.append(control);
    }
    if (label.children.length || live) card.append(summary);
    const said = this.#status.get(panel.entry_id);
    if (said) {
      const line = el('p', { class: 'muted', 'data-kind': said.kind }, formatFrontendMessage(m[said.key], said.values));
      card.append(line);
    }

    // A restore of this panel's own backup is shown under the backup it restores, any other at the end of the card.
    const restore = this.#restore?.target === panel.entry_id ? this.#restore : null;
    let shown = !restore;
    // The kept backups, newest first, behind a disclosure so a fleet's cards stay short.
    if (panel.snapshots.length) {
      const list = el('details', { class: 'disclosure' });
      list.open = this.#open.has(panel.entry_id);
      list.addEventListener('toggle', () => { if (list.open) this.#open.add(panel.entry_id); else this.#open.delete(panel.entry_id); });
      list.append(el('summary', {}, formatFrontendPlural(m, 'backups', 'backupsMany', panel.snapshots.length, { count: panel.snapshots.length })));
      const rows = el('div', { class: 'fact-rows' });
      for (const snapshot of panel.snapshots) {
        rows.append(this.#snapshotRow(panel, snapshot, m, language));
        if (restore?.source === panel.entry_id && restore.snapshot.id === snapshot.id) { rows.append(this.#restoreBox(m, language)); shown = true; }
      }
      list.append(rows);
      card.append(list);
    }

    if (panel.recovery_files.length) card.append(this.#recoveryFiles(panel, m, language));

    // A replacement panel starts from another panel's backup, a removed panel's included.
    const sources = live ? sourcesFor(panels, panel.entry_id) : [];
    if (sources.length) {
      const row = el('div', { class: 'frow frow-action' });
      const id = `pb-source-${panel.entry_id}`;
      const fieldLabel = el('div', { class: 'flabel' });
      const name = el('span');
      name.append(el('label', { for: id }, m.fromAnother));
      fieldLabel.append(name, el('small', {}, m.fromAnotherHelp));
      const control = el('div', { class: 'fctl' });
      const menu = el('select', { id });
      menu.append(el('option', { value: '' }, m.chooseBackup));
      for (const { panel: source, snapshots } of sources) {
        const group = el('optgroup', { label: source.removed_at ? formatFrontendMessage(m.removedPanelName, { panel: source.name }) : source.name });
        for (const snapshot of snapshots) {
          group.append(el('option', { value: `${source.entry_id}\n${snapshot.id}` },
            `${backupTime(snapshot.taken_at, language)} · ${m[TRIGGERS[snapshot.trigger]] ?? snapshot.trigger}`));
        }
        menu.append(group);
      }
      menu.value = this.#choice.get(panel.entry_id) ?? '';
      // Choosing a backup asks for its preview at once: a preview changes nothing on the panel.
      menu.addEventListener('change', event => {
        const value = String(event?.target?.value ?? menu.value ?? '');
        if (value) this.#choice.set(panel.entry_id, value); else this.#choice.delete(panel.entry_id);
        const [source, snapshotId] = value.split('\n');
        if (source && snapshotId) this.#preview(panel.entry_id, source, snapshotId);
        else if (this.#restore?.target === panel.entry_id && this.#restore.phase !== 'applying') this.#cancel();
      });
      control.append(menu);
      row.append(fieldLabel, control);
      card.append(row);
    }

    // The backup kept before a restore can push the restored one off the list.
    if (!shown) card.append(this.#restoreBox(m, language));
    return card;
  }

  #snapshotRow(panel, snapshot, m, language) {
    const row = el('div', { class: 'frow frow-action', 'data-snapshot': snapshot.id });
    const label = el('div', { class: 'flabel' });
    label.append(el('span', {}, backupTime(snapshot.taken_at, language)));
    const facts = [m[TRIGGERS[snapshot.trigger]] ?? snapshot.trigger];
    if (Number.isInteger(snapshot.version_code)) facts.push(formatFrontendMessage(m.appBuild, { build: snapshot.version_code }));
    facts.push(backupSize(snapshot.archive_size, language));
    label.append(el('small', {}, facts.join(' · ')));
    const control = el('div', { class: 'fctl' });
    control.append(button(m.download, '', () => this.#download(panel.entry_id,
      encodeURIComponent(snapshot.id), `panel-backup-${snapshot.id}.zip`)));
    // A removed panel has nothing to restore onto; its backups are offered on other panels instead.
    if (panel.registered && !panel.removed_at) control.append(button(m.restore, '', () => this.#preview(panel.entry_id, panel.entry_id, snapshot.id)));
    control.append(button(m.delete, 'danger', () => this.#delete(panel.entry_id, snapshot.taken_at, { snapshot_id: snapshot.id })));
    row.append(label, control);
    return row;
  }

  #recoveryFiles(panel, m, language) {
    const list = el('details', { class: 'disclosure' });
    list.open = this.#recoveryOpen.has(panel.entry_id);
    list.addEventListener('toggle', () => {
      if (list.open) this.#recoveryOpen.add(panel.entry_id);
      else this.#recoveryOpen.delete(panel.entry_id);
    });
    list.append(el('summary', {}, m.recoveryFiles), el('p', { class: 'muted' }, m.recoveryFilesHelp));
    const rows = el('div', { class: 'fact-rows' });
    for (const file of panel.recovery_files) {
      const row = el('div', { class: 'frow frow-action' });
      const label = el('div', { class: 'flabel' });
      label.append(el('span', {}, backupTime(file.stored_at, language)),
        el('small', {}, `${file.digest.slice(0, 12)} · ${backupSize(file.size, language)}`));
      const control = el('div', { class: 'fctl' });
      control.append(button(m.download, '', () => this.#download(panel.entry_id,
        `recovery/${file.digest}`, `panel-recovery-${file.digest}.sqlite`)));
      if (!file.pinned) control.append(button(m.delete, 'danger',
        () => this.#delete(panel.entry_id, file.stored_at, { recovery_digest: file.digest })));
      row.append(label, control);
      rows.append(row);
    }
    list.append(rows);
    return list;
  }

  // What the restore says: its question, what it would change, and where it stands.
  #restoreText(m, language) {
    const { target, source, snapshot, phase, lines, key, values } = this.#restore;
    const name = entryId => this.#panel(entryId)?.name ?? entryId;
    const say = text => formatFrontendMessage(m[text], { panel: name(target), source: name(source), time: backupTime(snapshot.taken_at, language), ...values });
    const detail = { previewing: 'previewing', preview: 'restoreSafety', applying: 'restoring' }[phase] ?? key;
    return {
      title: say(source === target ? 'restoreTitle' : 'restoreTitleOther'),
      lines: phase !== 'preview' ? [] : lines.length ? lines : [m.previewNoSummary],
      detail: say(detail),
    };
  }

  #restoreBox(m, language) {
    const { phase } = this.#restore;
    const { title, lines, detail } = this.#restoreText(m, language);
    const box = el('div', { class: 'notice', 'data-phase': phase });
    this.#box = box;
    const text = el('div', { class: 'notice-text' });
    text.append(el('div', { class: 'notice-title' }, title), ...lines.map(line => el('div', {}, line)), el('div', { class: 'notice-detail' }, detail));
    const action = el('div', { class: 'notice-action' });
    if (phase === 'preview') action.append(button(m.restoreNow, 'primary', () => this.#apply()), button(m.cancel, '', () => this.#cancel()));
    else if (phase === 'started' || phase === 'error') action.append(button(m.close, '', () => this.#cancel()));
    box.append(text);
    if (action.children.length) box.append(action);
    return box;
  }
}
