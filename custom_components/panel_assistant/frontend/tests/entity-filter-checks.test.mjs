// Replies the Entity filter page must refuse, one changed fact at a time.
import test from 'node:test';
import assert from 'node:assert/strict';
import { confirmsReadback, confirmsWrite, validArchive, validDocument } from '../src/entity-filter-checks.mjs';

const SNAPSHOT = 'a'.repeat(64), INCARNATION = 'b'.repeat(32), AT = '2026-12-01T00:00:00Z';
const before = { document: { incarnation: INCARNATION, edit_revision: 4, revision: 7 } };

test('a bulk edit is confirmed only when its counts add up to what was asked', () => {
  const values = { mode: 'pinned', entity_ids: ['light.a', 'light.b', 'light.c'] };
  const confirmed = reply => confirmsWrite({ stored: true, serving: false, dashboard: 'main', incarnation: INCARNATION, mode: 'pinned',
    edit_revision: 5, revision: 8, changed: 2, requested: 3, skipped: 1, ...reply }, 'set_modes', values, 'main', before);
  assert.equal(confirmed({}), true);
  assert.equal(confirmed({ skipped: undefined }), true, 'an older server sends no left-out count');
  for (const wrong of [{ requested: 2 }, { requested: 4 }, { skipped: 2 }, { skipped: -1 }, { changed: 4 }, { mode: 'excluded' }]) {
    assert.equal(confirmed(wrong), false, JSON.stringify(wrong));
  }
});

test('a page read after an edit must not be older than the edit', () => {
  const shown = edit_revision => ({ document: { edit_revision } });
  assert.deepEqual([4, 5, 6].map(revision => confirmsReadback(shown(revision), { edit_revision: 5 }, 'set_mode', {})), [false, true, true]);
});

test('a document is accepted only from the snapshot asked for and with a readable traffic state', () => {
  const accepted = (change, fence = {}) => validDocument({ read_only: true, serving: false, snapshot: SNAPSHOT,
    document: { dashboard: 'main', incarnation: INCARNATION, edit_revision: 4, revision: 7 }, ...change }, 'main', fence);
  assert.equal(accepted({}, { incarnation: INCARNATION, snapshot: SNAPSHOT }), true);
  assert.equal(accepted({}, { snapshot: 'c'.repeat(64) }), false);
  assert.equal(accepted({ volume: { available: false } }), true);
  assert.equal(accepted({ volume: {} }), false);
});

test('an archive is accepted only with both counts and pins whose stored choice is known', () => {
  const locator = { dashboard: 'old', identity: 'storage:old', incarnation: INCARNATION, retired_at: AT };
  const accepted = (counts, manual) => validArchive({ read_only: true, serving: false, snapshot: SNAPSHOT,
    document: { ...locator, edit_revision: 1, counts: { pins: 1, exclusions: 0, ...counts } },
    pins: { items: [{ entity_id: 'light.a', manual: { mode: 'pinned', actor: 'Owner', at: AT, ...manual } }], total: 1, next_offset: null } }, locator, 0, 50);
  assert.equal(accepted(), true);
  assert.equal(accepted({ exclusions: undefined }), false);
  assert.equal(accepted({}, { mode: 'hidden' }), false);
});
