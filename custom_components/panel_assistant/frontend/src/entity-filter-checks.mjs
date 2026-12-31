// What the Entity filter page accepts from Panel Assistant: the shape of each reply, the facts that confirm an edit
// was stored, and which rows and findings carry the proof an edit must send back.
export const MODES = ['automatic', 'pinned', 'excluded'];
export const INACTIVE_REASONS = { panel_conflict: 'inactivePanelConflict', previously_served: 'inactivePreviouslyServed', unverified_import: 'inactiveUnverifiedImport' };
export const PROOF = /^[a-f0-9]{64}$/;
const INCARNATION = /^[a-f0-9]{32}$/;
const ENTITY_ID = /^[a-z0-9_]+\.[a-z0-9_]+$/;
const VOLUME_KEYS = ['changes_1h', 'changes_24h', 'bytes_1h', 'bytes_24h'];
const validVolume = volume => volume === undefined || (volume && typeof volume.recorded === 'boolean'
  && VOLUME_KEYS.every(key => integer(volume[key]) && typeof volume[key + '_rank'] === 'number'
    && volume[key + '_rank'] >= 0 && volume[key + '_rank'] <= 1));
export const integer = value => Number.isSafeInteger(value) && value >= 0;
export const validPage = (page, offset, limit) => page && Array.isArray(page.items) && integer(page.total)
  && page.items.length === Math.min(limit, Math.max(0, page.total - offset))
  && page.next_offset === (offset + limit < page.total ? offset + limit : null);
export const findingIdentity = finding => typeof finding.id === 'string' && PROOF.test(finding.id)
  && ['present', 'acknowledged', 'accepted', 'acceptance_stale'].every(key => typeof finding[key] === 'boolean');
// A server not yet restarted on this version sends no sets: the card says so rather than guessing. A set
// carries a page of its cards only when this view asked for it (an open set).
const validCards = cards => cards === null || (cards && Array.isArray(cards.items) && integer(cards.total)
  && (cards.next_offset === null || integer(cards.next_offset)) && cards.items.every(card => card
    && typeof card.view === 'string' && typeof card.card === 'string' && Array.isArray(card.findings) && card.findings.length > 0));
export const findingSetsOf = reply => {
  const value = reply?.finding_sets;
  return value && integer(value.learned) && Array.isArray(value.sets) && value.sets.every(set => set
    && typeof set.set === 'string' && typeof set.dismissed === 'boolean' && integer(set.cards_total) && integer(set.decided)
    && validCards(set.cards))
    ? value : null;
};
export const canAccept = (finding, doc) => finding.present && finding.type === 'broad_selector'
  && integer(finding.size) && !finding.accepted && doc.analysis_available === true && !doc.unavailable
  && typeof finding.acceptance_confirmation === 'string' && PROOF.test(finding.acceptance_confirmation);
export const validDate = value => typeof value === 'string' && Number.isFinite(Date.parse(value));
const clearObservedSelection = reply => {
  const doc = reply?.document;
  const confirmation = reply?.clear_observed_confirmation;
  return doc && typeof doc.incarnation === 'string' && INCARNATION.test(doc.incarnation)
    && integer(doc.edit_revision) && integer(doc.revision) && integer(doc.audit_generation)
    && integer(doc.counts?.observed) && confirmation && typeof confirmation.snapshot === 'string'
    && PROOF.test(confirmation.snapshot) && integer(confirmation.count) && confirmation.count === doc.counts.observed;
};
export const canClearObserved = reply => clearObservedSelection(reply) && reply.clear_observed_confirmation.count > 0
  && integer(reply.document.edit_revision + 1) && integer(reply.document.audit_generation + 1);
export const inactiveDetails = row => row.inactive_exclusion && typeof row.inactive_exclusion.reason === 'string'
  && Object.hasOwn(INACTIVE_REASONS, row.inactive_exclusion.reason) && validDate(row.inactive_exclusion.at);
export const canActivate = row => !row.excluded && inactiveDetails(row)
  && typeof row.inactive_exclusion.snapshot === 'string' && PROOF.test(row.inactive_exclusion.snapshot)
  && (!row.static || (typeof row.exclusion_confirmation === 'string' && PROOF.test(row.exclusion_confirmation)));
export const retiredIdentity = row => row && typeof row.dashboard === 'string' && /^[a-z0-9_-]{1,256}$/.test(row.dashboard)
  && typeof row.identity === 'string' && Boolean(row.identity) && typeof row.incarnation === 'string'
  && INCARNATION.test(row.incarnation) && validDate(row.retired_at);
export const retiredLocator = row => retiredIdentity(row) && (row.removal === undefined || (row.removal
  && typeof row.removal.snapshot === 'string' && PROOF.test(row.removal.snapshot)
  && typeof row.removal.actor === 'string' && Boolean(row.removal.actor) && validDate(row.removal.at)));

export const validEntityId = id => typeof id === 'string' && id.length <= 255 && ENTITY_ID.test(id);
export const validEntity = row => validEntityId(row.entity_id)
  && ['static', 'candidate', 'pinned', 'excluded', 'observed'].every(key => typeof row[key] === 'boolean')
  && validVolume(row.volume);
export const validDashboards = (reply, offset, limit) => reply?.read_only === true && reply.serving === false
  && validPage(reply.documents, offset, limit) && reply.documents.items.every(row => typeof row.dashboard === 'string');
// The fence names the document, and the snapshot of it, that the read must continue.
export const validDocument = (reply, dashboard, fence) => {
  const doc = reply?.document;
  return reply?.read_only === true && reply.serving === false && PROOF.test(reply.snapshot)
    && doc?.dashboard === dashboard && typeof doc.incarnation === 'string' && Boolean(doc.incarnation)
    && integer(doc.edit_revision) && integer(doc.revision)
    && (reply.volume === undefined || typeof reply.volume?.available === 'boolean')
    && (!fence.incarnation || doc.incarnation === fence.incarnation)
    && (!fence.snapshot || reply.snapshot === fence.snapshot);
};
// A later page must come from the snapshot the first page named; its caller passes that page's total, which must not move.
const retiredReply = (reply, snapshot) => reply?.read_only === true && reply.serving === false
  && typeof reply.snapshot === 'string' && PROOF.test(reply.snapshot) && (!snapshot || reply.snapshot === snapshot);
export const validCatalogue = (reply, offset, limit, snapshot, total) => retiredReply(reply, snapshot)
  && validPage(reply.retired, offset, limit) && reply.retired.items.every(retiredLocator)
  && (total === undefined || reply.retired.total === total);
const validPin = pin => validEntityId(pin.entity_id) && (pin.manual === undefined || (pin.manual
  && MODES.includes(pin.manual.mode) && typeof pin.manual.actor === 'string' && Boolean(pin.manual.actor)
  && validDate(pin.manual.at)));
export const validArchive = (reply, locator, offset, limit, snapshot, total) => {
  if (!retiredReply(reply, snapshot)) return false;
  const doc = reply.document;
  return retiredIdentity(doc) && doc.dashboard === locator.dashboard && doc.incarnation === locator.incarnation
    && doc.identity === locator.identity && integer(doc.edit_revision)
    && integer(doc.counts?.pins) && integer(doc.counts?.exclusions)
    && validPage(reply.pins, offset, limit) && reply.pins.total === doc.counts.pins
    && (total === undefined || reply.pins.total === total) && reply.pins.items.every(validPin);
};

// The values each edit's reply must repeat.
const ECHOED = {
  set_mode: ['entity_id', 'mode'], set_modes: ['mode'], activate_exclusion: ['entity_id'], clear_observed: [], set_add_only: ['add_only'],
  set_finding: ['finding_id', 'action'], set_finding_set: ['finding_set', 'action'], 'retired/adopt_pins': ['retired_incarnation'],
};
// The reply to an edit says it was stored: on the document shown before it, one revision on when anything changed.
export const confirmsWrite = (reply, command, values, dashboard, before, retiredPins) => {
  const doc = before.document;
  if (reply?.stored !== true || reply.serving !== false || reply.dashboard !== dashboard
    || reply.incarnation !== doc.incarnation || !ECHOED[command].every(key => reply[key] === values[key])
    || !integer(reply.edit_revision) || reply.edit_revision !== doc.edit_revision + (reply.changed ? 1 : 0)
    || !integer(reply.revision) || reply.revision < doc.revision) return false;
  if (command === 'set_modes') return integer(reply.changed) && integer(reply.requested) && reply.changed <= reply.requested
    && reply.requested === values.entity_ids.length
    // A server not yet restarted on this version sends no left-out count.
    && (reply.skipped === undefined || (integer(reply.skipped) && reply.changed + reply.skipped <= reply.requested));
  if (typeof reply.changed !== 'boolean') return false;
  if (command === 'activate_exclusion') return reply.mode === 'excluded' && reply.changed;
  if (command === 'clear_observed') return reply.changed && reply.cleared_observed === before.clear_observed_confirmation.count
    && integer(reply.audit_generation) && reply.audit_generation === doc.audit_generation + 1
    && reply.revision <= doc.revision + 1;
  if (command === 'retired/adopt_pins') return ['added', 'already_pinned', 'skipped_excluded'].every(key => integer(reply[key]))
    && reply.changed === (reply.added > 0)
    && reply.added + reply.already_pinned + reply.skipped_excluded === retiredPins;
  return true;
};
// The page read after an edit shows it. After Clear observed or Activate, no later edit
// may have followed on the document.
export const confirmsReadback = (shown, reply, command, values) => {
  const doc = shown.document;
  if (doc.edit_revision < reply.edit_revision) return false;
  if (command === 'clear_observed') return clearObservedSelection(shown) && doc.counts.observed === 0
    && !shown.entities.items.some(item => item.observed) && doc.edit_revision === reply.edit_revision
    && doc.revision === reply.revision && doc.audit_generation === reply.audit_generation;
  if (command === 'set_add_only') return doc.add_only === values.add_only;
  if (command === 'activate_exclusion') {
    const entity = shown.entities.items.find(item => item.entity_id === values.entity_id);
    return doc.edit_revision === reply.edit_revision && entity?.excluded === true
      && entity.pinned === false && entity.inactive_exclusion === undefined;
  }
  return true;
};
