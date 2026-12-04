import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { fakeHass } from './sidebar-harness.mjs';

export const PREFIX = 'panel_assistant/entity_filter/';
export const DOCUMENT = PREFIX + 'document/';
export const EVIL = '<img src=x onerror=alert(1)>';
export const PROOF = 'a'.repeat(64);
export const fail = code => { throw Object.assign(Error(code), { code }); };
export const entity = (entity_id, values = {}) => ({ entity_id, manual: null, static: false, candidate: false, pinned: false, excluded: false, observed: false, ...values });
export function document(values = {}) {
  return {
    dashboard: 'lovelace', identity: { mode: 'storage', id: 'lovelace' }, incarnation: 'incarnation-lovelace',
    revision: 17, edit_revision: 4, source_revision: 3, analyzer_version: 'test', audit_generation: 2,
    analysis_available: true, analyzed_at: '2026-11-12T12:00:00Z', structural: true, last_good: false,
    source_binding: { version: 1, hash: 'b'.repeat(64), revision: 3 }, unavailable: null,
    last_change: null, raw_diagnostics: { ids: 0, bytes: 0, dropped: {} },
    entities: [entity('light.kitchen', { static: true, exclusion_confirmation: PROOF }), entity('sensor.future', { candidate: true }), entity('sensor.indoor', { static: true, exclusion_confirmation: 'c'.repeat(64) })],
    findings: [{ type: 'selector_over_budget', view: 'Kitchen', source: 'views[0].cards[2]', reason: EVIL, size: 501, limit: 250, present: true }], ...values,
  };
}

// The finding sets entity_filter_finding_sets.py sends: learned count, then present rows by set and card.
const SET_ORDER = ['dashboard', 'area_rule', 'broad', 'expression', 'template', 'other'];
const setOf = kind => kind === 'runtime_coverage' ? 'learned' : kind === 'unbounded_selector' ? 'area_rule'
  : kind.startsWith('broad_') ? 'broad' : kind === 'opaque_expression' ? 'expression' : kind.startsWith('template_') ? 'template'
    : ['analysis_unavailable', 'result_limit'].includes(kind) ? 'dashboard' : 'other';
const cardOf = source => { const all = [...source.matchAll(/(?:views|sections|cards)\[\d+\]/g)]; const last = all.at(-1); return last ? source.slice(0, last.index + last[0].length) : source.split('.')[0]; };
export const FINDING_CARDS = 50;
// Retained acceptances whose finding left the dashboard stay listed; only sets named in pages carry cards.
export function findingSets(findings, pages = {}) {
  let learned = 0; const sets = new Map();
  for (const row of findings) {
    const key = setOf(row.type); if (key === 'learned') { learned += row.present === true; continue; }
    if (row.present !== true && !row.accepted && !row.acceptance_stale) continue;
    if (!sets.has(key)) sets.set(key, { set: key, findings: 0, present: [], cards: new Map() });
    const entry = sets.get(key);
    if (row.present === true) { entry.findings++; entry.present.push(row.acknowledged === true); }
    const card = JSON.stringify([row.view, cardOf(row.source)]);
    if (!entry.cards.has(card)) entry.cards.set(card, { view: row.view, card: cardOf(row.source), findings: [] });
    entry.cards.get(card).findings.push(row);
  }
  return { learned, sets: SET_ORDER.filter(key => sets.has(key)).map(key => {
    const entry = sets.get(key); const cards = [...entry.cards.values()]; const offset = pages[key];
    // A dismissed set pages only the cards holding an Include all, so each stays undoable.
    const decided = cards.filter(card => card.findings.some(row => row.accepted || row.acceptance_stale));
    const dismissed = entry.present.length > 0 && entry.present.every(Boolean);
    const shown = dismissed ? decided : cards;
    return { set: key, findings: entry.findings, cards_total: cards.length, decided: decided.length, dismissed,
      cards: offset === undefined ? null : { items: shown.slice(offset, offset + FINDING_CARDS), total: shown.length,
        next_offset: offset + FINDING_CARDS < shown.length ? offset + FINDING_CARDS : null } };
  }) };
}

// Public wire shape from entity_filter_admin.py. This fixture does not qualify actual Core/storage.
export function server({ documents = [document(), document({ dashboard: 'rooms', incarnation: 'incarnation-rooms' })], present = ['light.kitchen', 'sensor.indoor', 'sensor.future', 'switch.registry_only'], volume = null } = {}) {
  const hass = fakeHass();
  hass.states = { 'light.kitchen': { attributes: { friendly_name: EVIL } } };
  const held = new Map(documents.map(doc => [doc.dashboard, structuredClone(doc)]));
  const known = new Set(present);
  const page = (items, offset, limit) => ({ items: items.slice(offset, offset + limit), total: items.length, next_offset: offset + limit < items.length ? offset + limit : null });
  const metadata = doc => {
    const { entities, findings, noSets, ...result } = structuredClone(doc);
    result.counts = Object.fromEntries(['static', 'candidates', 'pins', 'exclusions', 'observed'].map(key => [key, entities.filter(row => row[{ candidates: 'candidate', pins: 'pinned', exclusions: 'excluded' }[key] ?? key]).length]));
    return result;
  };
  const volumes = { current: volume };
  const fingerprint = doc => createHash('sha256').update(JSON.stringify(doc)).digest('hex');
  const schema = (message, allowed) => assert.deepEqual(Object.keys(message).filter(key => !allowed.includes(key)), [], 'only authoritative API keys are sent');
  const read = message => {
    schema(message, ['type', 'dashboard', 'incarnation', 'snapshot', 'offset', 'limit', 'findings_offset', 'findings_limit', 'finding_sets', 'finding_cards', 'volume', 'sort', 'descending']);
    const doc = held.get(message.dashboard); if (!doc) return fail('not_found');
    // A server not yet restarted on this version: Core refuses keys its schema does not name.
    if (doc.noSets && ('finding_sets' in message || 'finding_cards' in message)) return fail('invalid_format');
    if (message.incarnation !== undefined && message.incarnation !== doc.incarnation) return fail('stale_incarnation');
    if (message.snapshot !== undefined && message.snapshot !== fingerprint(doc)) return fail('snapshot_changed');
    // Recorder traffic rides beside the document facts and is not part of the snapshot.
    const figures = volumes.current;
    const metric = { changes: 'changes_24h', bytes: 'bytes_24h' }[message.sort];
    const weight = row => (figures?.[row.entity_id]?.recorded ? figures[row.entity_id][metric] : -1);
    const ordered = [...doc.entities].sort((a, b) => (metric ? weight(a) - weight(b) : 0) || a.entity_id.localeCompare(b.entity_id));
    if (message.descending) ordered.reverse();
    const rows = ordered.map(row => (message.volume && figures?.[row.entity_id] ? { ...row, volume: figures[row.entity_id] } : row));
    return structuredClone({ read_only: true, serving: false, snapshot: fingerprint(doc), document: metadata(doc), entities: page(rows, message.offset ?? 0, message.limit ?? 50), findings: page(doc.findings, message.findings_offset ?? 0, message.findings_limit ?? 50), ...(!message.finding_sets ? {} : { finding_sets: findingSets(doc.findings, message.finding_cards) }), ...(message.volume ? { volume: { available: figures !== null, generated_at: figures ? '2026-11-16T10:00:00+00:00' : null } } : {}) });
  };
  const write = message => {
    schema(message, ['type', 'dashboard', 'incarnation', 'edit_revision', 'entity_id', 'mode', 'exclusion_confirmation']);
    const doc = held.get(message.dashboard); if (!doc) return fail('not_found');
    if (message.incarnation !== doc.incarnation) return fail('stale_incarnation');
    if (message.edit_revision !== doc.edit_revision) return fail('conflict');
    let row = doc.entities.find(row => row.entity_id === message.entity_id);
    const previous = row?.excluded ? 'excluded' : row?.pinned ? 'pinned' : 'automatic';
    if (message.mode !== 'automatic' && message.mode !== previous && !known.has(message.entity_id)) return fail('unknown_entity');
    if (message.mode === 'excluded' && !doc.analysis_available) return fail('analysis_unavailable');
    if (message.mode === 'excluded' && row?.static && message.exclusion_confirmation !== row.exclusion_confirmation) return fail('exclusion_confirmation_required');
    if (!row) { row = entity(message.entity_id); doc.entities.push(row); }
    row.pinned = message.mode === 'pinned'; row.excluded = message.mode === 'excluded';
    row.manual = { mode: message.mode, actor: 'u', at: '2026-11-13T20:00:00Z' };
    const changed = previous !== message.mode;
    if (changed) { doc.edit_revision++; doc.revision++; }
    if (message.mode === 'automatic' && !row.static && !row.candidate && !row.observed) doc.entities = doc.entities.filter(item => item !== row);
    return { dashboard: doc.dashboard, incarnation: doc.incarnation, edit_revision: doc.edit_revision, revision: doc.revision, entity_id: message.entity_id, mode: message.mode, changed, stored: true, serving: false };
  };
  hass.handlers[DOCUMENT + 'list'] = message => {
    schema(message, ['type', 'offset', 'limit']);
    return { read_only: true, serving: false, unavailable: null, documents: page([...held.values()].sort((a, b) => a.dashboard.localeCompare(b.dashboard)).map(metadata), message.offset ?? 0, message.limit ?? 50) };
  };
  hass.handlers[DOCUMENT + 'get'] = read;
  hass.handlers[DOCUMENT + 'set_mode'] = write;
  // One edit: a refusal stores nothing, a name that is not an entity is left out and counted, and the edit revision moves once.
  hass.handlers[DOCUMENT + 'set_modes'] = message => {
    schema(message, ['type', 'dashboard', 'incarnation', 'edit_revision', 'mode', 'entity_ids', 'exclusion_confirmations']);
    const doc = held.get(message.dashboard); if (!doc) return fail('not_found');
    if (message.incarnation !== doc.incarnation) return fail('stale_incarnation');
    if (message.edit_revision !== doc.edit_revision) return fail('conflict');
    const ids = message.entity_ids;
    const modeOf = row => (row?.excluded ? 'excluded' : row?.pinned ? 'pinned' : 'automatic');
    for (const id of ids) {
      const row = doc.entities.find(item => item.entity_id === id);
      if (message.mode === 'excluded' && !doc.analysis_available) return fail('analysis_unavailable');
      if (message.mode === 'excluded' && row?.inactive_exclusion !== undefined) return fail('inactive_confirmation_required');
      if (message.mode === 'excluded' && row?.static && message.exclusion_confirmations?.[id] !== row.exclusion_confirmation) return fail('exclusion_confirmation_required');
    }
    let changed = 0; let skipped = 0;
    for (const id of ids) {
      let row = doc.entities.find(item => item.entity_id === id);
      if (modeOf(row) === message.mode) continue;
      if (message.mode !== 'automatic' && !known.has(id)) { skipped++; continue; }
      if (!row) { row = entity(id); doc.entities.push(row); }
      row.pinned = message.mode === 'pinned'; row.excluded = message.mode === 'excluded';
      row.manual = { mode: message.mode, actor: 'u', at: '2026-11-13T20:00:00Z' };
      changed++;
      if (message.mode === 'automatic' && !row.static && !row.candidate && !row.observed) doc.entities = doc.entities.filter(item => item !== row);
    }
    if (changed) { doc.edit_revision++; doc.revision++; }
    return { dashboard: doc.dashboard, incarnation: doc.incarnation, edit_revision: doc.edit_revision, revision: doc.revision, mode: message.mode, requested: ids.length, changed, skipped, stored: true, serving: false };
  };
  return { hass, read, write, get: id => held.get(id), set: doc => held.set(doc.dashboard, structuredClone(doc)), setVolume: next => { volumes.current = next; } };
}

// Finding sets start closed and read their cards when opened, as an owner opens the disclosure.
export async function openSets($, settle, keys = null) {
  for (const element of $('#ef-findings').children) {
    if (element.open || (keys && !keys.includes(element.getAttribute('data-finding-set')))) continue;
    element.open = true; element.fire('toggle');
  }
  await settle();
}
