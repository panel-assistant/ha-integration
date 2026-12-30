// The sidebar test harness: a minimal shadow DOM and fake Home Assistant shared by the sidebar test files.
import assert from 'node:assert/strict';

// A minimal shadow DOM: fixed markup is parsed for tags, ids and data-message, and every
// innerHTML assignment is recorded so a test can prove panel text never reaches markup.
export const markup = [];
class Element {
  constructor(tag) { this.tagName = tag; this.attributes = new Map(); this.listeners = {}; this.children = []; this.dataset = {}; this.hidden = false; this.textContent = ''; this.value = ''; if (tag === 'iframe') this.contentWindow = frameWindow(); }
  set innerHTML(html) { markup.push(html); }
  addEventListener(name, fn) { (this.listeners[name] ??= []).push(fn); }
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  getAttribute(name) { return this.attributes.has(name) ? this.attributes.get(name) : null; }
  removeAttribute(name) { this.attributes.delete(name); }
  append(...children) { this.children.push(...children); }
  appendChild(child) { this.children.push(child); return child; }
  replaceChildren(...children) { this.children = [...children]; }
  removeChild(child) { this.children = this.children.filter(item => item !== child); return child; }
  insertBefore(child, before) {
    this.removeChild(child);
    this.children.splice(before ? this.children.indexOf(before) : this.children.length, 0, child);
    return child;
  }
  cloneNode() {
    const copy = new Element(this.tagName);
    copy.attributes = new Map(this.attributes);
    copy.dataset = { ...this.dataset };
    copy.hidden = this.hidden;
    return copy;
  }
  replaceWith(element) {
    const index = this.ownerElements.indexOf(this);
    this.ownerElements.splice(index, 1, element);
    element.ownerElements = this.ownerElements;
  }
  // Unlaid out: the tab bar has no width to fit (tab-bar.test.mjs drives the fit with measured boxes).
  getClientRects() { return []; }
  showModal() { this.open = true; }
  close() { this.open = false; }
  focus() {}
  scrollIntoView() {}
  select() { this.selected = true; }
  // Delegated handlers ask the event target for `tag[data-name]`; rows have no parent links, so only the
  // element itself can match.
  closest(selector) {
    const [, tag, name] = /^([a-z]+)\[data-([a-z-]+)\]$/.exec(selector) ?? [];
    return tag === this.tagName && name in this.dataset ? this : null;
  }
  fire(name, event = {}) { for (const fn of this.listeners[name] ?? []) fn({ currentTarget: this, ...event }); }
  // Events an element sends toward Home Assistant (for example hass-more-info), kept for the test to read.
  dispatchEvent(event) { (this.events ??= []).push(event); return true; }
}
globalThis.HTMLElement = class {
  isConnected = false; events = []; attributes = new Map();
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  getAttribute(name) { return this.attributes.get(name) ?? null; }
  dispatchEvent(event) { this.events.push(event); return true; }
  attachShadow() {
    const elements = [];
    this.shadowRoot = {
      set innerHTML(html) {
        markup.push(html);
        for (const [, tag, attrs] of html.replace(/<style>[^]*?<\/style>/, '').matchAll(/<([a-z][a-z0-9]*)([^>]*)>/g)) {
          const element = new Element(tag);
          for (const [, name, value] of attrs.matchAll(/([a-z-]+)="([^"]*)"/g)) {
            if (name === 'data-message') element.dataset.message = value; else element.setAttribute(name, value);
          }
          element.ownerElements = elements;
          elements.push(element);
        }
      },
      querySelectorAll: selector => selector === '[data-message]' ? elements.filter(e => e.dataset.message) : [],
      querySelector: selector => elements.find(e => `#${e.getAttribute('id')}` === selector) ?? assert.fail(`missing ${selector}`),
    };
  }
};
globalThis.document = { createElement: tag => new Element(tag), createElementNS: (_namespace, tag) => new Element(tag), addEventListener() {} };
globalThis.customElements = { get() {}, define() {} };
export const store = new Map();
globalThis.localStorage = { getItem: key => store.get(key) ?? null, setItem: (key, value) => store.set(key, value) };
export const pushed = [];
export const replaced = [];
globalThis.history = { pushState: (...args) => pushed.push(args), replaceState: (...args) => replaced.push(args) };
globalThis.window = new EventTarget();
globalThis.location = { origin: 'http://ha.example', pathname: '/panel-assistant' };
export let intervals = [];
globalThis.setInterval = (fn, ms) => { const handle = { fn, ms, cleared: false }; intervals.push(handle); return handle; };
globalThis.clearInterval = handle => { if (handle) handle.cleared = true; };
// The sidebar's deadlines and retries never fire on their own here: each is kept, so a test can run one
// or prove none is waiting; a test that needs a real clock mocks it.
export let timeouts = [];
globalThis.setTimeout = (fn, ms) => { const handle = { fn, ms, cleared: false }; timeouts.push(handle); return handle; };
globalThis.clearTimeout = handle => { if (handle && typeof handle === 'object') handle.cleared = true; };
// Runs every retry the sidebar is waiting on (RETRY_MS), as if that long had passed.
export async function retry() {
  const due = timeouts.filter(handle => !handle.cleared && handle.ms === RETRY_MS);
  for (const handle of due) { handle.cleared = true; handle.fn(); }
  await tick();
  return due.length;
}

const { ENGLISH_MESSAGES: { sidebar: SIDEBAR_MESSAGES } } = await import('../../src/frontend-localization.mjs');
export { SIDEBAR_MESSAGES };
export const { UPDATES_TYPE, RETRY_MS, embedToken, versionText, openingText, PanelAssistantSidebar } = await import('../../src/sidebar-panel.mjs');
export const { RELAY_TYPE } = await import('../../src/frame-relay.mjs');
export const { parsePanels } = await import('../../src/panel-list.mjs');

export const tick = () => new Promise(resolve => setImmediate(resolve));
export const TOKEN = 'a'.repeat(43);
export const TOKEN2 = 'b'.repeat(43);
export const url = token => `/api/panel_assistant/embed/${token}/`;
export const row = (entry_id, state = 'reachable', title = entry_id, device_id = `${entry_id}-device`) => ({ entry_id, title, state, device_id });

export function fakeHass({ panels = [row('one'), row('two')], admin = true, language = 'en', dark = false } = {}) {
  const connection = {
    subscriptions: [], listeners: new Map(),
    addEventListener(name, fn) { this.listeners.set(name, fn); },
    removeEventListener(name, fn) { if (this.listeners.get(name) === fn) this.listeners.delete(name); },
    subscribeMessage(callback, message, options) {
      const sub = { callback, message, options, unsubscribed: 0 };
      sub.promise = new Promise((resolve, reject) => { sub.resolve = resolve; sub.reject = reject; });
      sub.resolve(() => { sub.unsubscribed++; return Promise.reject(Error('gone')); });
      // The panel list subscription is kept apart, so `subscriptions` holds only what a test opens through the sidebar.
      if (message?.type === UPDATES_TYPE) {
        assert.deepEqual(message, { type: UPDATES_TYPE });
        assert.equal(options?.resubscribe, false);
        hass.calls++;
        hass.lists.push(sub);
        if (hass.listFails) { sub.promise = Promise.reject(Object.assign(Error('refused'), { code: 'unknown_error' })); return sub.promise; }
        // Home Assistant answers the subscription, then sends the whole list as its first event.
        sub.promise.then(() => { if (!sub.unsubscribed && !hass.holdList) callback({ kind: 'panels', panels: hass.panels }); });
        return sub.promise;
      }
      this.subscriptions.push(sub);
      return sub.promise;
    },
  };
  // `calls` counts panel list subscriptions; `push()` sends the current `panels` as Home Assistant does
  // when the list changes, and `notice(topic)` a tab's change notice. Any command goes to a test's
  // handler and is kept in `ws`; the panel list is never asked for.
  const hass = { user: { id: 'u', is_admin: admin }, language, themes: { darkMode: dark }, connection, calls: 0, panels, ws: [], handlers: {}, lists: [], listFails: false, holdList: false };
  const live = () => hass.lists.filter(sub => !sub.unsubscribed).at(-1);
  hass.push = async (panels = hass.panels) => { hass.panels = panels; live()?.callback({ kind: 'panels', panels }); await tick(); };
  hass.notice = async topic => { live()?.callback({ kind: 'changed', topic }); await tick(); };
  hass.callWS = async message => {
    assert.notEqual(message.type, 'panel_assistant/embed_panels', 'the sidebar never asks for the panel list');
    hass.ws.push(message);
    const handler = hass.handlers[message.type];
    if (!handler) throw Object.assign(Error('unknown command'), { code: 'unknown_command' });
    return handler(message);
  };
  return hass;
}

// A route names the first panel unless a test gives one: a route naming no panel opens All panels.
export async function mount(hass, narrow = false, path = `/${hass.panels[0]?.entry_id ?? ''}`) {
  intervals = [];
  timeouts = [];
  const panel = new PanelAssistantSidebar();
  panel.hass = hass; panel.narrow = narrow; panel.route = { path };
  panel.isConnected = true; panel.connectedCallback(); await tick();
  const $ = selector => panel.shadowRoot.querySelector(selector);
  return { panel, $, subs: hass.connection.subscriptions };
}

export function frameWindow() {
  return { posted: [], postMessage(message, origin) { this.posted.push([message, origin]); } };
}
// What a served page posts when a person follows its link to another of the panel's pages.
export function moved(frame, page) {
  fromWindow(frame.contentWindow, { type: 'panel-assistant-move', page });
}
// Home Assistant's router: a navigation the sidebar makes comes back to it as its route.
export function echoRoute(panel) {
  const echo = () => { panel.route = { path: pushed.at(-1)[2].replace('/panel-assistant', '') }; };
  window.addEventListener('location-changed', echo);
  return () => window.removeEventListener('location-changed', echo);
}
// The frame's pages are sandboxed, so what they post names the opaque origin "null".
export function fromWindow(source, data, origin = 'null') {
  const event = new Event('message');
  Object.assign(event, { source, data, origin });
  window.dispatchEvent(event);
}
// What a page loaded in this frame posts from its own load: it is a page, and the tab it is.
export function served(frame, page) {
  fromWindow(frame.contentWindow, { type: 'panel-assistant-ready', page });
}

// The owner opens another tab of All panels and comes back to Settings.
export const leaveSettings = async $ => {
  for (const tab of ['logs', 'settings']) { $(`#tab-${tab}`).fire('click', { button: 0, preventDefault() {} }); await tick(); await tick(); }
};
