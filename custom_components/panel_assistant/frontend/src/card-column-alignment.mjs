// The masonry column alignment, ported from the app's card-column-alignment.js (panel-assistant/android,
// app/src/main/assets/card-column-alignment.js): the first card in each column of a `.cards` wall sits on
// one top edge. WebKit can keep a stale fragment origin after a card hydrates, which sets a column's
// first card lower than the others (18px under the previous card's margin, measured in WebKit). The
// correction re-runs whenever the wall's own cards change: a card added or removed, shown, hidden or
// resized, or the wall's width. Only the wall and its direct children are observed, never their subtree.
// One animation frame plus one delayed pass covers WebKit's late fragmentation.
const attached = new WeakMap();
const SETTLE_MS = 120;

const isCard = node => !!node?.classList?.contains?.('card');

export function normalizeCardColumns(root) {
  const cards = [...root.children].filter(node => isCard(node) && node.style.display !== 'none');
  for (const card of cards) { card.style.position = ''; card.style.top = ''; }
  if (cards.length < 2) return;
  const columns = new Map();
  for (const card of cards) {
    const rect = card.getBoundingClientRect();
    // A card hidden by a class or an ancestor has no box; it must not pose as a column at the origin.
    if (!(rect.width > 0 || rect.height > 0)) continue;
    const key = Math.round(rect.left);
    const column = columns.get(key) ?? { top: rect.top, cards: [] };
    column.top = Math.min(column.top, rect.top);
    column.cards.push(card);
    columns.set(key, column);
  }
  if (columns.size < 2) return;
  const target = Math.min(...[...columns.values()].map(column => column.top));
  for (const column of columns.values()) {
    const delta = column.top - target;
    if (delta <= 0.5) continue;
    for (const card of column.cards) { card.style.position = 'relative'; card.style.top = `${-delta}px`; }
  }
}

// Attach once per wall; returns the wall's scheduler for a caller that already knows its layout changed.
export function alignCardColumns(root) {
  if (!root?.children) return null;
  if (attached.has(root)) return attached.get(root);
  const frame = globalThis.requestAnimationFrame?.bind(globalThis) ?? (callback => setTimeout(callback, 0));
  let settle = null;
  let pending = false;
  const schedule = () => {
    if (settle !== null) { clearTimeout(settle); settle = null; }
    if (pending) return;
    pending = true;
    frame(() => {
      pending = false;
      normalizeCardColumns(root);
      settle = setTimeout(() => { settle = null; normalizeCardColumns(root); }, SETTLE_MS);
    });
  };
  attached.set(root, schedule);
  // Position and top move a card without resizing it, so the correction never re-triggers these observers.
  const resize = typeof globalThis.ResizeObserver === 'function' ? new globalThis.ResizeObserver(schedule) : null;
  if (resize) {
    resize.observe(root);
    for (const node of root.children) if (isCard(node)) resize.observe(node);
  }
  if (typeof globalThis.MutationObserver === 'function') {
    new globalThis.MutationObserver(records => {
      for (const record of records) {
        if (!resize) break;
        for (const node of record.addedNodes) if (isCard(node)) resize.observe(node);
        for (const node of record.removedNodes) if (isCard(node)) resize.unobserve(node);
      }
      schedule();
    }).observe(root, { childList: true });
  }
  globalThis.document?.fonts?.ready?.then?.(schedule);
  schedule();
  return schedule;
}
