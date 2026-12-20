// All panels' tab bar collapses to the app's menu button when its tabs do not fit one line, driven
// through the sidebar itself: the bar is the one its markup declares, measured as a browser would.
import test from 'node:test';
import assert from 'node:assert/strict';
import { tick, fakeHass, mount } from './fixtures/sidebar-harness.mjs';

// The harness elements carry no layout; give the bar, its tabs and the menu button what a browser
// computes. `tabs` is the width the tabs need on one line, `room` the width the bar offers.
function layout($, sizes) {
  const bar = $('#all-topbar'), nav = $('#all-tabs'), burger = $('#all-menu');
  for (const element of [bar, nav]) {
    const names = new Set();
    element.names = names; element.measures = 0;
    element.classList = {
      contains: name => names.has(name), remove: name => names.delete(name),
      add: name => { if (name === 'nav-measure') element.measures++; names.add(name); },
      toggle: (name, on) => { if (on) names.add(name); else names.delete(name); return on; },
    };
  }
  // One line is what .nav-measure asks for; wrapped, the tabs never overflow sideways.
  Object.defineProperty(nav, 'scrollWidth', { get: () => nav.names.has('nav-measure') ? sizes.tabs : Math.min(sizes.tabs, sizes.room) });
  Object.defineProperty(nav, 'clientWidth', { get: () => sizes.room });
  bar.getClientRects = () => [{}];
  burger.focused = 0; burger.focus = () => { burger.focused++; };
  return { bar, nav, burger };
}

async function openAll(sizes) {
  const listeners = {};
  globalThis.document.addEventListener = (name, fn) => { (listeners[name] ??= []).push(fn); };
  const hass = fakeHass();
  hass.handlers['panel_assistant/fleet_log_policy'] = async () => ({ policy: { destination: 'none', host: '', port: 514, app_level: 4, system_level: 0, also_home_assistant: false }, saved: [], panels: [] });
  hass.handlers['panel_assistant/known_panel_search'] = async () => ({ enabled: false });
  const view = await mount(hass, false, '/all/settings');
  const parts = layout(view.$, sizes);
  // A change Home Assistant pushes redraws the page, as a list or a Settings notice does.
  const refresh = async () => { await hass.push(); await hass.notice('logs'); await tick(); await tick(); };
  // Laid out from here: the first render that sees a width fits the bar.
  await refresh();
  return { ...view, ...parts, refresh, fireDocument: event => { for (const fn of listeners[event.type] ?? []) fn(event); } };
}
const press = view => view.burger.fire('click', { stopPropagation() {} });

test('tabs that fit stay a line of tabs; tabs that do not collapse behind the menu button', async () => {
  const wide = await openAll({ tabs: 300, room: 600 });
  assert.equal(wide.nav.measures, 1, 'shown and laid out, the bar is measured once');
  assert.equal(wide.bar.names.has('nav-collapsed'), false);
  assert.equal(wide.nav.names.has('nav-measure'), false, 'the measuring class never stays');
  assert.equal(wide.burger.getAttribute('aria-expanded'), 'false');
  assert.equal(wide.burger.getAttribute('aria-controls'), 'all-tabs');
  assert.equal(wide.burger.getAttribute('aria-label'), 'Menu');

  const narrow = await openAll({ tabs: 400, room: 284 });
  assert.equal(narrow.bar.names.has('nav-collapsed'), true);
  assert.equal(narrow.nav.names.has('nav-measure'), false);
});

test('the menu button opens and closes the tabs; an outside click and Escape close them', async () => {
  const view = await openAll({ tabs: 400, room: 284 });
  press(view);
  assert.equal(view.bar.names.has('nav-open'), true);
  assert.equal(view.burger.getAttribute('aria-expanded'), 'true');
  press(view);
  assert.equal(view.bar.names.has('nav-open'), false);
  assert.equal(view.burger.getAttribute('aria-expanded'), 'false');

  press(view);
  view.fireDocument({ type: 'click' });
  assert.equal(view.bar.names.has('nav-open'), false, 'an outside click closes the menu');

  press(view);
  view.fireDocument({ type: 'keydown', key: 'Enter' });
  assert.equal(view.bar.names.has('nav-open'), true, 'another key leaves it open');
  view.fireDocument({ type: 'keydown', key: 'Escape' });
  assert.equal(view.bar.names.has('nav-open'), false);
  assert.equal(view.burger.getAttribute('aria-expanded'), 'false');
  assert.equal(view.burger.focused, 1, 'Escape returns focus to the menu button');
});

test('a refresh measures nothing; a widened window brings the tabs back and closes the menu', async () => {
  const sizes = { tabs: 400, room: 284 };
  const view = await openAll(sizes);
  press(view);
  await view.refresh();
  assert.equal(view.nav.measures, 1, 'an idle refresh never refits');
  assert.equal(view.bar.names.has('nav-open'), true, 'and leaves the open menu open');

  const timers = [];
  const realSetTimeout = globalThis.setTimeout;
  globalThis.setTimeout = fn => { timers.push(fn); return timers.length; };
  try {
    sizes.room = 600;
    window.dispatchEvent(new Event('resize'));
    for (const fn of timers.splice(0)) fn();
  } finally { globalThis.setTimeout = realSetTimeout; }
  assert.equal(view.nav.measures, 2);
  assert.equal(view.bar.names.has('nav-collapsed'), false);
  assert.equal(view.bar.names.has('nav-open'), false);
  assert.equal(view.burger.getAttribute('aria-expanded'), 'false');
});
