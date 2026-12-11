// Browser-local cosmetic cache for card footprints, ported from the app's card-size-memory.js
// (panel-assistant/android, app/src/main/assets/card-size-memory.js): the same storage schema, key scheme,
// bounds and restore/settle/release/invalidate calls, attached to an element instead of a document id
// because Panel Assistant's pages live in the sidebar's shadow root. Where it differs from the app: a card
// taller than the cap stores the cap, not nothing; invalidate() always drops the hints, not only after a
// settle; there is no timed fallback release, since the page ends every hold itself when its load's outcome
// is known (the app releases after 35 s, which emptied a card whose read was still pending); it never reads the
// app's info.js high-water mark or calls its column alignment; a resize that keeps the layout context (a
// height-only change) keeps the held hints, where the app drops them on every resize; settle() releases the hints
// at once, in the frame the page draws its data, and only the measurement waits for the delay (the app releases at
// that measurement, so redraws arriving within the delay kept a taller page's hint on a shorter one); its window
// resize and pagehide listeners are registered only while hints are held or a settled card can be captured, and
// removed on invalidate(), which the page calls when it is hidden or its sidebar is removed, so a removed sidebar
// leaves none behind and a remount registers one pair. It stores only stable opaque card keys
// and bounded CSS-pixel heights; card text and settings never enter storage. A remembered height is a
// temporary first-paint hint, not layout authority, and is released when the page has drawn its data.
// The root names its page in data-card-size-page and its markup epoch in data-card-size-epoch; its direct
// `.card` children with a data-layout-key are the cards remembered.
const SCHEMA = 1;
const MAX_AGE_MS = 30 * 24 * 60 * 60 * 1000;
const MIN_HEIGHT = 48;
const MAX_HEIGHT = 2400;
const MAX_CARDS = 40;
const TOKEN = /^[a-z0-9][a-z0-9._-]{0,31}$/;
const KEY = /^[a-z0-9][a-z0-9._-]{0,63}$/;
const instances = new WeakMap();

const finiteNumber = value => typeof value === 'number' && Number.isFinite(value);
const storageKey = (page, view) => 'ha-paneld.card-sizes.v1.' + page + (view ? '.' + view : '');
const viewOf = root => { const view = root.getAttribute('data-card-size-context') || ''; return TOKEN.test(view) ? view : ''; };
const safeStorage = () => { try { return globalThis.localStorage || null; } catch { return null; } };
const rootCards = root => [...root.children].filter(card => card.classList?.contains('card') && card.getAttribute('data-layout-key'));
const visible = card => {
  if (card.hidden || card.style?.display === 'none') return false;
  try { return !globalThis.getComputedStyle || globalThis.getComputedStyle(card).display !== 'none'; } catch { return true; }
};
const box = element => element.getBoundingClientRect?.() ?? null;

function context(root) {
  const card = rootCards(root).find(candidate => visible(candidate) && box(candidate)?.width > 0);
  if (!card) return null;
  const rootWidth = box(root)?.width;
  const cardWidth = box(card)?.width;
  if (!finiteNumber(rootWidth) || !finiteNumber(cardWidth) || rootWidth <= 0 || cardWidth <= 0) return null;
  let font = 16;
  try { font = parseFloat(globalThis.getComputedStyle(globalThis.document.documentElement).fontSize) || 16; } catch { /* default */ }
  return { view: viewOf(root), columns: Math.max(1, Math.round(rootWidth / cardWidth)), cardWidth: Math.round(cardWidth * 10) / 10,
    rootFont: Math.round(font * 10) / 10, dpr: Math.round((globalThis.devicePixelRatio || 1) * 100) / 100 };
}
const sameContext = (a, b) => !!(a && b && (a.view || '') === (b.view || '') && a.columns === b.columns && Math.abs(a.cardWidth - b.cardWidth) <= 2
  && Math.abs(a.rootFont - b.rootFont) <= 0.1 && Math.abs(a.dpr - b.dpr) <= 0.01);

function read(page, epoch, ctx) {
  const storage = safeStorage();
  if (!storage || !ctx) return null;
  try {
    const value = JSON.parse(storage.getItem(storageKey(page, ctx.view)) || 'null');
    const age = Date.now() - value?.savedAt;
    if (!value || value.schema !== SCHEMA || value.epoch !== epoch || !finiteNumber(value.savedAt) || age < 0 || age > MAX_AGE_MS
      || !sameContext(value.context, ctx) || !value.cards || typeof value.cards !== 'object') return null;
    const clean = Object.create(null);
    let count = 0;
    for (const [key, height] of Object.entries(value.cards)) {
      if (count >= MAX_CARDS || !KEY.test(key) || !finiteNumber(height) || height < MIN_HEIGHT || height > MAX_HEIGHT) continue;
      clean[key] = Math.round(height); count++;
    }
    return clean;
  } catch { return null; }
}
function write(page, epoch, ctx, cards) {
  const storage = safeStorage();
  if (!storage || !ctx) return;
  try { storage.setItem(storageKey(page, ctx.view), JSON.stringify({ schema: SCHEMA, epoch, savedAt: Date.now(), context: ctx, cards })); } catch { /* this view only */ }
}

// The root's memory, made once per root; null when the root does not name a valid page and epoch.
export function cardSizeMemory(root) {
  if (!root) return null;
  if (instances.has(root)) return instances.get(root);
  const page = root.getAttribute('data-card-size-page') || '';
  const epoch = Number(root.getAttribute('data-card-size-epoch') || 0);
  if (!TOKEN.test(page) || !Number.isFinite(epoch) || epoch < 1) return null;
  let timer = null;
  let frame = null;
  let canWrite = false;
  // The layout context the applied hints were remembered for; null when no hint is held.
  let held = null;
  const release = () => {
    held = null;
    for (const card of rootCards(root)) {
      const hint = card.getAttribute('data-card-size-hint');
      if (!hint) continue;
      if (card.style?.minHeight === hint + 'px') card.style.minHeight = '';
      card.removeAttribute('data-card-size-hint');
    }
  };
  const stop = () => {
    if (timer !== null) { clearTimeout(timer); timer = null; }
    if (frame !== null && globalThis.cancelAnimationFrame) globalThis.cancelAnimationFrame(frame);
    frame = null;
  };
  const restore = () => {
    if (canWrite) return false;
    const ctx = context(root);
    const remembered = read(page, epoch, ctx);
    if (!remembered) return false;
    let applied = false;
    for (const card of rootCards(root)) {
      const height = remembered[card.getAttribute('data-layout-key')];
      if (!height || !card.style) continue;
      card.style.minHeight = height + 'px';
      card.setAttribute('data-card-size-hint', String(height));
      applied = true;
    }
    if (applied) held = ctx;
    return applied;
  };
  const capture = immediate => {
    stop();
    release();
    const run = () => {
      frame = null;
      const ctx = context(root);
      if (!ctx) return;
      const sizes = Object.create(null);
      let count = 0;
      for (const card of rootCards(root)) {
        if (count >= MAX_CARDS || !visible(card)) continue;
        const key = card.getAttribute('data-layout-key');
        const height = box(card)?.height;
        if (!KEY.test(key) || !finiteNumber(height) || height < MIN_HEIGHT) continue;
        // Unlike the app's walls, a card here can be a whole page of a table, taller than the cap: it keeps
        // the cap, which still fills any screen, rather than nothing.
        sizes[key] = Math.round(Math.min(height, MAX_HEIGHT)); count++;
      }
      write(page, epoch, ctx, sizes);
    };
    if (immediate) run();
    else frame = (globalThis.requestAnimationFrame ?? (callback => setTimeout(callback, 0)))(run);
  };
  const schedule = delay => { if (timer !== null) clearTimeout(timer); timer = setTimeout(() => { timer = null; capture(); }, Math.max(0, delay || 0)); };
  // A resize that leaves the layout context as it was (a height-only change) keeps the held hints: they are still
  // the right footprint, and the page ends the hold itself. One that changes it drops them.
  // A hold dropped here leaves nothing to serve, so the listeners go with it (sync).
  const onResize = () => {
    if (canWrite) { release(); schedule(700); return; }
    if (held && !sameContext(held, context(root))) { release(); sync(); }
  };
  const onPageHide = () => { if (canWrite) capture(true); else { release(); sync(); } };
  // The window listeners exist only while there is a hold or a capture to serve; they close over the root.
  let listening = false;
  const listen = on => {
    if (on === listening) return;
    listening = on;
    const method = on ? 'addEventListener' : 'removeEventListener';
    globalThis[method]?.('resize', onResize);
    globalThis[method]?.('pagehide', onPageHide);
  };
  const sync = () => listen(canWrite || held !== null);
  // The page has drawn its data: the hint has done its work and goes now, so a shorter page shrinks the card in the
  // frame it is drawn. The capture follows after the delay (each call restarts it); restore waits for invalidate.
  const settle = delay => { canWrite = true; release(); listen(true); schedule(delay); };
  // The drawn footprint is not one to remember (a filter, a closed card, a reload under way, the page hidden or
  // removed): drop the hints, the pending capture and the listeners, and let the next restore apply the memory again.
  const invalidate = () => { stop(); release(); canWrite = false; listen(false); };
  const api = { settle, capture, release, restore: () => { const applied = restore(); if (applied) listen(true); return applied; }, invalidate };
  instances.set(root, api);
  return api;
}
