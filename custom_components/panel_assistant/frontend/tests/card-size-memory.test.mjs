import test from 'node:test';
import assert from 'node:assert/strict';

// Laid-out stand-ins: a root and its cards with fixed boxes, browser storage, timers run on demand.
const store = new Map();
globalThis.localStorage = { getItem: key => store.get(key) ?? null, setItem: (key, value) => store.set(key, value) };
let timers = [];
globalThis.setTimeout = fn => { const handle = { fn }; timers.push(handle); return handle; };
globalThis.clearTimeout = handle => { timers = timers.filter(timer => timer !== handle); };
globalThis.requestAnimationFrame = fn => { fn(); return 1; };
const events = new EventTarget();
// The window listeners registered and not yet removed, by event name.
const live = new Map();
globalThis.addEventListener = (name, fn) => { events.addEventListener(name, fn); (live.get(name) ?? live.set(name, new Set()).get(name)).add(fn); };
globalThis.removeEventListener = (name, fn) => { events.removeEventListener(name, fn); live.get(name)?.delete(fn); };
const listeners = () => [...live.values()].reduce((sum, set) => sum + set.size, 0);
const resize = () => events.dispatchEvent(new Event('resize'));
const runTimers = () => { const due = timers; timers = []; for (const timer of due) timer.fn(); };
const { cardSizeMemory } = await import('../src/card-size-memory.mjs');

class Box {
  constructor(attributes, width, height, children = []) {
    this.attributes = new Map(Object.entries(attributes)); this.width = width; this.height = height; this.children = children;
    this.style = { minHeight: '' }; this.hidden = false;
    this.classList = { contains: name => (this.attributes.get('class') ?? '').split(' ').includes(name) };
  }
  getAttribute(name) { return this.attributes.get(name) ?? null; }
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  removeAttribute(name) { this.attributes.delete(name); }
  getBoundingClientRect() { return { width: this.width, height: this.height }; }
}
let page = 0;
const wall = (height = 900) => {
  const card = new Box({ class: 'card', 'data-layout-key': 'entities' }, 800, height);
  const root = new Box({ 'data-card-size-page': `test-${++page}`, 'data-card-size-epoch': '1' }, 800, 0, [card]);
  return { root, card, memory: cardSizeMemory(root) };
};

test('a settled card height is reserved on the next first paint and released once the page settles again', () => {
  const first = wall(900);
  assert.equal(first.memory.restore(), false, 'nothing remembered yet');
  first.memory.settle(1200); runTimers();
  // A later visit: the same page, the card empty before its data.
  const again = new Box({ class: 'card', 'data-layout-key': 'entities' }, 800, 320);
  const root = new Box({ ...Object.fromEntries(first.root.attributes) }, 800, 0, [again]);
  const memory = cardSizeMemory(root);
  assert.equal(memory.restore(), true);
  assert.equal(again.style.minHeight, '900px');
  assert.equal(again.getAttribute('data-card-size-hint'), '900');
  again.height = 900;
  memory.settle(1200); runTimers();
  assert.equal(again.style.minHeight, '');
  assert.equal(again.getAttribute('data-card-size-hint'), null);
});

test('restore waits for invalidate after a settle, and invalidate drops the hints', () => {
  const { card, memory } = wall(700);
  memory.settle(0); runTimers();
  assert.equal(memory.restore(), false, 'a settled page is not given hints');
  memory.invalidate();
  assert.equal(memory.restore(), true);
  assert.equal(card.style.minHeight, '700px');
  memory.invalidate();
  assert.equal(card.style.minHeight, '');
});

test('a card taller than the cap keeps the cap; a card under the floor and a changed width keep nothing', () => {
  const tall = wall(5000);
  tall.memory.settle(0); runTimers(); tall.memory.invalidate();
  assert.equal(tall.memory.restore(), true);
  assert.equal(tall.card.style.minHeight, '2400px');
  const short = wall(30);
  short.memory.settle(0); runTimers(); short.memory.invalidate();
  assert.equal(short.memory.restore(), false);
  const narrow = wall(600);
  narrow.memory.settle(0); runTimers(); narrow.memory.invalidate();
  narrow.card.width = 400; narrow.root.width = 400;
  assert.equal(narrow.memory.restore(), false, 'another layout context');
});

test('a root without a page or epoch has no memory', () => {
  assert.equal(cardSizeMemory(new Box({}, 800, 0, [])), null);
  assert.equal(cardSizeMemory(new Box({ 'data-card-size-page': 'x', 'data-card-size-epoch': '0' }, 800, 0, [])), null);
});

test('a restored hint is held until the page settles or invalidates, never released on a timer', () => {
  const { card, memory } = wall(800);
  memory.settle(0); runTimers(); memory.invalidate();
  assert.equal(memory.restore(), true);
  assert.equal(timers.length, 0, 'no release scheduled');
  runTimers();
  assert.equal(card.style.minHeight, '800px');
  memory.invalidate();
  assert.equal(card.style.minHeight, '');
});

test('a resize keeps held hints while the layout context matches and drops them when it changes', () => {
  const { root, card, memory } = wall(900);
  memory.settle(0); runTimers(); memory.invalidate();
  assert.equal(memory.restore(), true);
  resize();
  assert.equal(card.style.minHeight, '900px', 'a height-only resize keeps the hint');
  card.width = 500; root.width = 500;
  resize();
  assert.equal(card.style.minHeight, '');
  assert.equal(card.getAttribute('data-card-size-hint'), null);
});

test('settle releases the hint at once, before the delayed capture, so a shorter page shrinks the card when drawn', () => {
  const { card, memory } = wall(2000);
  memory.settle(0); runTimers(); memory.invalidate();
  assert.equal(memory.restore(), true);
  assert.equal(card.style.minHeight, '2000px');
  // The reread draws one row; live rereads keep redrawing it within the capture delay.
  card.height = 300;
  memory.settle(1200);
  assert.equal(card.style.minHeight, '', 'released in the frame the page is drawn');
  assert.equal(card.getAttribute('data-card-size-hint'), null);
  memory.settle(1200); memory.settle(1200);
  assert.equal(timers.length, 1, 'one capture pending');
  runTimers(); memory.invalidate();
  assert.equal(memory.restore(), true);
  assert.equal(card.style.minHeight, '300px', 'the shorter page is the one remembered');
  memory.invalidate();
});

test('window listeners exist only while a hint is held or a settled card can be captured, one pair per memory', () => {
  const before = listeners();
  const first = wall(900);
  assert.equal(listeners(), before, 'creating a memory registers nothing');
  first.memory.settle(0); runTimers();
  assert.equal(listeners(), before + 2);
  first.memory.settle(0); runTimers();
  assert.equal(listeners(), before + 2, 'a second settle adds no second pair');
  first.memory.invalidate();
  assert.equal(listeners(), before, 'invalidate (the page hidden or its sidebar removed) removes them');
  assert.equal(first.memory.restore(), true);
  assert.equal(listeners(), before + 2);
  // A remounted sidebar: a new root and memory, the old one invalidated on removal.
  const second = wall(900);
  second.memory.settle(0);
  first.memory.invalidate();
  assert.equal(listeners(), before + 2, 'only the mounted memory listens');
  second.memory.invalidate();
  assert.equal(listeners(), before);
});

test('a hold dropped by a width change or pagehide removes the listeners, and the next settle registers them again', () => {
  // Memories left holding by earlier tests answer pagehide too: let them first, so the count below is this memory's.
  events.dispatchEvent(new Event('pagehide'));
  const before = listeners();
  const { root, card, memory } = wall(900);
  memory.settle(0); runTimers(); memory.invalidate();
  assert.equal(memory.restore(), true);
  assert.equal(listeners(), before + 2);
  card.width = 500; root.width = 500;
  resize();
  assert.equal(card.style.minHeight, '');
  assert.equal(listeners(), before, 'a width change ends the hold and its listeners');
  card.width = 800; root.width = 800;
  assert.equal(memory.restore(), true);
  assert.equal(listeners(), before + 2);
  events.dispatchEvent(new Event('pagehide'));
  assert.equal(card.style.minHeight, '');
  assert.equal(listeners(), before, 'pagehide during a hold ends it and its listeners');
  memory.settle(0);
  assert.equal(listeners(), before + 2, 'the drawn page registers them again');
  memory.invalidate();
  assert.equal(listeners(), before);
});
