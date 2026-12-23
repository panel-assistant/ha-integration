// What the Entity filter page accepts from Panel Assistant: the shape of each reply, and which rows and findings
// carry the proof an edit must send back.
export const INACTIVE_REASONS = { panel_conflict: 'inactivePanelConflict', previously_served: 'inactivePreviouslyServed', unverified_import: 'inactiveUnverifiedImport' };
export const PROOF = /^[a-f0-9]{64}$/;
const INCARNATION = /^[a-f0-9]{32}$/;
const VOLUME_KEYS = ['changes_1h', 'changes_24h', 'bytes_1h', 'bytes_24h'];
export const validVolume = volume => volume === undefined || (volume && typeof volume.recorded === 'boolean'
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
export const clearObservedSelection = reply => {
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
