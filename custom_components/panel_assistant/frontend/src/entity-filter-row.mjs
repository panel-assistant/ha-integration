// One entity's row on the Entity filter page: what the dashboard read of it, its traffic and its mode menu.
import { factLine, node } from './dom-build.mjs';
import { setDisabled } from './dom-update.mjs';
import { formatFrontendMessage } from './frontend-localization.mjs';
import { canActivate, INACTIVE_REASONS, inactiveDetails, integer, MODES } from './entity-filter-checks.mjs';

// Sizes as the panel's Entities page writes them.
const displayBytes = value => value >= 1073741824 ? `${(value / 1073741824).toFixed(1)} GB`
  : value >= 1048576 ? `${(value / 1048576).toFixed(1)} MB` : value >= 1024 ? `${(value / 1024).toFixed(1)} KB` : `${value} B`;
// A third of the listed entities in each colour, as on the panel: low, middle and high traffic.
const rankClass = rank => `metric-rank rank-${rank <= 1 / 3 ? 'low' : rank <= 2 / 3 ? 'mid' : 'high'}`;
const withoutVolume = ({ volume, ...facts }) => facts;
const modeOf = row => row.excluded ? 'excluded' : row.pinned ? 'pinned' : 'automatic';
const cell = (className, ...children) => { const td = node('td', undefined, className); td.append(...children); return td; };

// What a kept row is built from; traffic and the selection are written into it by updateRow().
export const rowSignature = (item, name, language) => JSON.stringify([withoutVolume(item), name ?? null, language]);

// current: the row's facts as last read, for an event that comes later. on: select(item, chosen), setMode(mode, item)
// and activate(item, row).
export function entityRow(item, current, name, messages, on) {
  const text = (key, values) => formatFrontendMessage(messages[key], values);
  const id = item.entity_id;
  const inactive = item.inactive_exclusion !== undefined;
  const row = node('tr');
  row.setAttribute('data-entity-row', id);
  const pick = node('input');
  pick.setAttribute('type', 'checkbox'); pick.setAttribute('data-select', id);
  pick.setAttribute('aria-label', text('selectEntity', { entity: id }));
  pick.addEventListener('change', () => on.select(current(), pick.checked));
  const identity = cell('col-entity');
  if (name) {
    const shown = node('span', name, 'entity-name'); shown.setAttribute('title', name);
    identity.append(shown);
  }
  const code = node('code', id); code.setAttribute('title', id);
  identity.append(code);
  if (inactive) identity.append(factLine(inactiveDetails(item) ? text('inactiveLabel', {
    reason: messages[INACTIVE_REASONS[item.inactive_exclusion.reason]], time: new Date(item.inactive_exclusion.at).toLocaleString(),
  }) : messages.inactiveUnknown));
  // The Last read column is dropped on a narrow table; this line carries the same fact there.
  const lastRead = node('small', text('lastReadReportDay', { day: integer(item.last_read_report_day)
    ? text('reportDay', { day: item.last_read_report_day }) : messages.statusUnavailable }), 'entity-last');
  identity.append(lastRead);
  // Why the entity is listed: words where there is room, the panel's glyphs where there is not.
  const reasons = [item.static ? ['▦', messages.configReference] : null, item.candidate ? ['◌', messages.candidate] : null,
    item.observed ? ['↯', messages.observed] : null].filter(Boolean);
  if (!reasons.length) reasons.push(['●', messages.manual]);
  // The separator stays with the reason before it, so a wrapped line never starts with one.
  const reasonText = node('span', reasons.map(reason => reason[1]).join('\u00a0· '), 'reason-text');
  reasonText.setAttribute('title', reasonText.textContent);
  const icons = node('span', undefined, 'reason-icons');
  for (const [glyph, label] of reasons) {
    const icon = node('span', glyph, 'reason-icon');
    icon.setAttribute('role', 'img'); icon.setAttribute('title', label); icon.setAttribute('aria-label', label);
    icons.append(icon);
  }
  const reportDay = node('span', integer(item.last_read_report_day)
    ? text('reportDay', { day: item.last_read_report_day }) : messages.statusUnavailable);
  reportDay.setAttribute('data-report-day', '');
  const select = node('select');
  select.setAttribute('aria-label', text('modeFor', { entity: id }));
  select.setAttribute('data-entity', id);
  for (const mode of MODES) {
    if (inactive && mode === 'excluded') continue;
    const option = node('option', messages[mode]); option.value = mode; select.append(option);
  }
  select.value = modeOf(item);
  select.addEventListener('change', event => on.setMode(event.target.value, current()));
  const control = cell('col-override', select);
  row.controls = [select];
  if (canActivate(item)) {
    const activate = node('button', messages.activateExclusion, 'pbtn');
    activate.setAttribute('type', 'button'); activate.setAttribute('data-action', 'activate-exclusion');
    activate.setAttribute('aria-label', `${messages.activateExclusion}: ${id}`);
    activate.addEventListener('click', () => on.activate(current(), row));
    control.append(activate);
    row.controls.push(activate);
  }
  row.pick = pick;
  row.traffic = [cell('col-access'), cell('col-rate')];
  row.append(cell('col-select', pick), identity, ...row.traffic, cell('col-reason', reasonText, icons),
    cell('col-last', reportDay), control);
  return row;
}

// Writes what changes on a kept row: its menu, its selection and its traffic, once the recorder's figures are available.
export function updateRow(row, { selected, locked, available, language, messages }) {
  const count = value => value.toLocaleString(language);
  // A refused edit leaves a kept row's menu on the stored mode.
  if (row.controls[0].value !== modeOf(row.item)) row.controls[0].value = modeOf(row.item);
  for (const control of row.controls) setDisabled(control, locked);
  if (row.pick.checked !== selected) row.pick.checked = selected;
  setDisabled(row.pick, locked);
  const volume = available ? row.item.volume : undefined;
  const signature = JSON.stringify([volume ?? null, language]);
  if (row.trafficSignature !== signature) {
    row.trafficSignature = signature;
    const [changes, bytes] = row.traffic;
    const pair = (target, key, format) => target.replaceChildren(
      node('span', format(volume[key + '_1h']), rankClass(volume[key + '_1h_rank'])), ' / ',
      node('span', format(volume[key + '_24h']), rankClass(volume[key + '_24h_rank'])));
    if (volume?.recorded) { pair(changes, 'changes', count); pair(bytes, 'bytes', displayBytes); }
    else {
      changes.replaceChildren(node('span', volume ? messages.notRecorded : '—', 'muted'));
      bytes.replaceChildren(node('span', '—', 'muted'));
    }
  }
}
