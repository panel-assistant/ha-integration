import { frontendMessages, frontendLocale, formatFrontendMessage } from './frontend-localization.mjs';
import { TOKENS_CSS, COMPONENTS_CSS } from './tokens.mjs';
import { appRem } from './page-base.mjs';
import { BRAND_ICON, versionText } from './wizard-look.mjs';
import { UPDATE_CSS, UPDATE_MARKUP, UpdateIndicator } from './update-indicator.mjs';
import { AllPanels, ALL, ALL_TABS, ALL_PANELS_CSS, ALL_PANELS_MARKUP, DEFAULT_ALL_TAB, allTabPath } from './all-panels.mjs';
import { feedbackCss, feedbackMarkup, setupFeedback } from './feedback.mjs';
import { panelPath } from './overview.mjs';
// The Panel Assistant sidebar: a top menu owned by the integration above a
// sandboxed frame of the selected panel's own interface, served by Home
// Assistant from the panel's session. The frame's requests reach the panel
// through this element (relayFrame below). Copy follows the current Home
// Assistant user language.


// Same Octocat path as the panel's own on-device shell (PaneldServer.kt).
const REPO_URL = 'https://github.com/panel-assistant/ha-integration';
const SETUP_PROMPT_KEY = 'panel_assistant_setup_feedback';
const GH_ICON = 'M12 .297c-6.63 0-12 5.373-12 12 0 5.303 3.438 9.8 8.205 11.385.6.113.82-.258.82-.577 0-.285-.01-1.04-.015-2.04-3.338.724-4.042-1.61-4.042-1.61C4.422 18.07 3.633 17.7 3.633 17.7c-1.087-.744.084-.729.084-.729 1.205.084 1.838 1.236 1.838 1.236 1.07 1.835 2.809 1.305 3.495.998.108-.776.417-1.305.76-1.605-2.665-.3-5.466-1.332-5.466-5.93 0-1.31.465-2.38 1.235-3.22-.135-.303-.54-1.523.105-3.176 0 0 1.005-.322 3.3 1.23.96-.267 1.98-.399 3-.405 1.02.006 2.04.138 3 .405 2.28-1.552 3.285-1.23 3.285-1.23.645 1.653.24 2.873.12 3.176.765.84 1.23 1.91 1.23 3.22 0 4.61-2.805 5.625-5.475 5.92.42.36.81 1.096.81 2.22 0 1.606-.015 2.896-.015 3.286 0 .315.21.69.825.57C20.565 22.092 24 17.592 24 12.297c0-6.627-5.373-12-12-12';

export const RELAY_TYPE = 'panel-assistant-ui';
const CONFIG_VIEW_TYPE = 'panel-assistant-config-view';
const CONFIG_VIEW_KEY = 'ha-paneld.configure.view.v1';
function configView(value) {
  if (!value || typeof value.advanced !== 'boolean' || typeof value.descriptions !== 'boolean' ||
    !Array.isArray(value.revealed) || value.revealed.length > 100 ||
    !value.revealed.every(group => typeof group === 'string' && group.length <= 128) ||
    (value.filter !== undefined && (typeof value.filter !== 'string' || value.filter.length > 512))) return null;
  return { advanced: value.advanced, descriptions: value.descriptions, revealed: value.revealed, filter: value.filter ?? '' };
}
// What the embed view's retry document posts: the panel is not back yet.
const WAIT_TYPE = 'panel-assistant-wait';
// What every page the embed view serves posts from its own load: it is a page to show.
const READY_TYPE = 'panel-assistant-ready';
// What a served page posts when a person follows one of its links to another of the panel's pages. The page
// replaces itself rather than adding a frame history entry, which would go dead with the frame; the sidebar
// gives the move its one top-level entry instead (embed.py _MOVE_SCRIPT).
const MOVE_TYPE = 'panel-assistant-move';
// What the sidebar tells each served page from its ready message: it takes moves. A page without this word
// (a frame of an older sidebar, or the page open in a tab of its own) keeps the browser's own link handling.
const MOVES_TYPE = 'panel-assistant-moves';
// A served page's link to a tab of All panels, such as Configure's "Change in All panels".
const OPEN_ALL_TYPE = 'panel-assistant-open-all';
// A card on a panel's page a route or a move may name (the route's third part).
const ANCHOR = /^[A-Za-z0-9_-]{1,64}$/;
// A frame document that has loaded and said neither (an error status, a network error page) is a
// failed open, not a slow one. Its word can follow its load (WebKit); this long it may lag.
const SILENT_MS = 2000;
// WebKit fires no load for a frame whose connection fails, so a frame URL that has said nothing
// this long has failed too. The slowest real first page waits on a page answer (10 s deadline plus
// 5 s grace) and the panel's bundle upload (120 s plus 5 s, ui_relay.py).
const OPEN_MS = 150_000;
// The frame's own sandbox, the same tokens as the embed view's sandbox header (embed.py
// SECURITY_HEADERS): never allow-same-origin, so a page never runs on Home Assistant's
// origin even if a response reached the frame without that header.
export const FRAME_SANDBOX = 'allow-scripts allow-forms allow-downloads allow-modals allow-popups allow-popups-to-escape-sandbox';
export const ADD_PANEL_PATH = '/config/integrations/dashboard/add?domain=panel_assistant';
export const SETTINGS_PATH = '/config/integrations/integration/panel_assistant';
const STATES = new Set(['reachable', 'unreachable', 'not_loaded', 'restarting']);
const REASONS = new Set(['update', 'settings', 'recovery', 'reboot']);
// Home Assistant pushes the panel list, and says when a tab's data changed, over this subscription.
export const UPDATES_TYPE = 'panel_assistant/sidebar_updates';
// Nothing is asked on a timer while all is well. A failed open, or a list that could not be
// subscribed, is tried again after this long, until it works.
export const RETRY_MS = 5000;
const NOTIFICATION_EVENTS = new Set(['current', 'added', 'updated', 'removed']);

const CONNECTION_OUTCOMES = new Map([
  ['timeout', 'connectionTimeout'], ['refused', 'connectionRefused'],
  ['tls', 'connectionTls'], ['dns', 'connectionDns'], ['invalid', 'connectionInvalid'],
  ['identity', 'connectionIdentity'], ['failed', 'connectionFailed'], ['answered', 'connectionAnswered'],
]);

function parseAttempt(attempt) {
  return typeof attempt?.address === 'string' && attempt.address.length > 0 &&
    attempt.address.length <= 512 && CONNECTION_OUTCOMES.has(attempt.outcome)
    ? { address: attempt.address, outcome: attempt.outcome } : null;
}

function parseConnection(value) {
  if (typeof value?.live_session !== 'boolean') return undefined;
  return {
    live_session: value.live_session,
    last_success: typeof value.last_success === 'string' && Number.isFinite(Date.parse(value.last_success))
      ? value.last_success : null,
    attempt: parseAttempt(value.attempt),
    recovery: Array.isArray(value.recovery) ? value.recovery.slice(0, 8).map(parseAttempt).filter(Boolean) : [],
  };
}

function pollAge(time, messages, language) {
  const seconds = Math.max(0, Math.floor((Date.now() - time) / 1000));
  const [size, key] = [[86400, 'connectionDays'], [3600, 'connectionHours'],
    [60, 'connectionMinutes'], [1, 'connectionSeconds']].find(([size]) => seconds >= size)
    ?? [1, 'connectionSeconds'];
  const count = new Intl.NumberFormat(frontendLocale(language)).format(Math.floor(seconds / size));
  return formatFrontendMessage(messages[key], { count });
}


export function parsePanels(value) {
  if (!value || !Array.isArray(value.panels) || value.panels.length > 200) throw Error('invalid panels');
  const ids = new Set();
  return value.panels.map(row => {
    if (!row || typeof row.entry_id !== 'string' || !/^[A-Za-z0-9_-]{1,64}$/.test(row.entry_id) || ids.has(row.entry_id) ||
      typeof row.title !== 'string' || row.title.length > 256 || !STATES.has(row.state) ||
      (row.state === 'restarting' && !REASONS.has(row.reason)) ||
      (row.device_id !== null && row.device_id !== undefined && typeof row.device_id !== 'string') ||
      (row.catalog !== undefined && !(Number.isSafeInteger(row.catalog) && row.catalog >= 0))) throw Error('invalid panel');
    ids.add(row.entry_id);
    // `catalog` moves whenever the panel's profile catalogue may have changed (the Profiles tab reads it then).
    const connection = parseConnection(row.connection);
    const feedback = row.setup_feedback;
    const drafts = typeof feedback?.discussion === 'string' && feedback.discussion.startsWith(REPO_URL + '/discussions/new?') &&
      typeof feedback.report === 'string' && feedback.report.startsWith(REPO_URL + '/issues/new?');
    return { entry_id: row.entry_id, title: row.title, state: row.state, device_id: row.device_id ?? null,
      ...(drafts ? { feedback } : {}),
      catalog: row.catalog ?? 0, ...(connection ? { connection } : {}), ...(row.state === 'restarting' ? { reason: row.reason } : {}) };
  });
}

// Only the embed view's own root path is ever loaded into the frame.
export function embedToken(url) {
  return typeof url === 'string' ? url.match(/^\/api\/panel_assistant\/embed\/([A-Za-z0-9_-]{43})\/$/)?.[1] ?? null : null;
}

// A route `/<entry>/<page>/<anchor>` opens that panel at one of its pages, scrolled to the element
// the anchor names (a Repair's link to a settings card). Anything else after the entry is ignored.
// `/all/<tab>` opens All panels at one of its tabs; a route naming no panel opens All panels too.
const ROUTE_PAGES = new Set(['configure', 'setup', 'install', 'entities']);
export function routeTarget(path) {
  const [entryId = '', page, anchor] = typeof path === 'string' ? path.slice(1).split('/') : [];
  if (entryId === ALL) return { entryId, suffix: ALL_TABS.includes(page) ? page : '' };
  // Bookmarks to the old embedded Profile page now open the central library.
  if (entryId && page === 'profiles') return { entryId: ALL, suffix: page, replace: true };
  // The panel's own Logs page is retired too: All panels' Logs tab opens with that panel chosen.
  if (entryId && page === 'logs') return { entryId: ALL, suffix: page, replace: true, panel: entryId };
  if (!ROUTE_PAGES.has(page)) return { entryId, suffix: '' };
  return { entryId, suffix: /^[A-Za-z0-9_-]{1,64}$/.test(anchor ?? '') ? `${page}#${anchor}` : page };
}

export { versionText };

// The selected panel's title, safely interpolated (textContent, never markup) into the loading copy.
export function openingText(title, language = 'en') {
  return formatFrontendMessage(frontendMessages('sidebar', language).opening, { panel: typeof title === 'string' ? title : '' });
}

// Every frame any sidebar makes in this document has its own name (see #clearFrame).
let frames = 0;
const frameName = () => `panel-assistant-${++frames}`;

const panelRoute = (entryId, page, anchor) => `${panelPath(entryId)}${page ? '/' + page : ''}${page && anchor ? '/' + anchor : ''}`;

export function navigate(path) {
  history.pushState(null, '', path);
  window.dispatchEvent(new CustomEvent('location-changed', { detail: { replace: false } }));
}

export class PanelAssistantSidebar extends HTMLElement {
  get #messages() { return frontendMessages('sidebar', this.#hass?.language); }
  #hass; #panel; #route; #narrow = false; #connection; #panels = null; #listState = 'loading'; #listGeneration = 0;
  #signature = ''; #selected = null; #deepLink = null; #frameUrl = null; #session = null; #retry = null; #alerts = null;
  // The panel list subscription (Home Assistant pushes the list), on its connection.
  #list = null;
  #connectionAge = null;
  #feedback;
  #report = null;
  #feedbackDismissed;
  #onDisconnected = () => this.#closeReport();
  // A panel that never serves a page must not erase the tab carried by the picker.
  #servedPage;
  // All panels: the tab shown and its view (all-panels.mjs).
  #allTab = DEFAULT_ALL_TAB; #allPanels;
  // The title's update indicator (update-indicator.mjs).
  #update;
  #onReady = () => this.#reconnected();
  #onFrameLoad = event => {
    const frame = this.shadowRoot.querySelector('#frame');
    if (event.currentTarget !== frame || !frame.getAttribute('src')) return;
    const load = ++this.#frameLoads;
    this.#failUnless(() => this.#frameWords >= load, SILENT_MS);
  };
  // Relayed subscriptions by the page's command ID; a new generation drops late answers.
  #relays = new Map(); #relayGeneration = 0;
  // Set when the panel's session closed the relayed subscriptions: the page reopens them
  // once the list shows the panel reachable again.
  #relaysClosed = false;
  #configView = null;
  // Each document the frame loads posts one word (ready or wait); loads that outnumber words
  // mean a document said nothing. Both count from the frame's last clear.
  #frameLoads = 0; #frameWords = 0;
  #storedConfigView() {
    try { return configView(JSON.parse(localStorage.getItem(CONFIG_VIEW_KEY))) ?? this.#configView; } catch { return this.#configView; }
  }
  #onMessage = event => {
    const frame = this.shadowRoot.querySelector('#frame');
    const kind = event.data?.type;
    if (event.data?.type === CONFIG_VIEW_TYPE && event.source && event.source === frame.contentWindow && this.#session?.state === 'open') {
      if (event.data.read === true) {
        try { this.#configView = configView(JSON.parse(localStorage.getItem(CONFIG_VIEW_KEY))) ?? this.#configView; } catch { /* storage unavailable */ }
        this.#postToFrame({ type: CONFIG_VIEW_TYPE, value: this.#configView });
      } else {
        const value = configView(event.data.value);
        if (!value) return;
        this.#configView = value;
        try { localStorage.setItem(CONFIG_VIEW_KEY, JSON.stringify(value)); } catch { /* keep this sidebar's view */ }
      }
    } else if (kind === MOVE_TYPE && event.source && event.source === frame.contentWindow) {
      const session = this.#session;
      const page = event.data.page;
      const anchor = ROUTE_PAGES.has(page) && ANCHOR.test(event.data.anchor ?? '') ? event.data.anchor : '';
      if (session?.state !== 'open' || !(page === '' || ROUTE_PAGES.has(page)) ||
        (page === session.page && anchor === (session.anchor ?? ''))) return;
      session.page = this.#servedPage = page;
      session.anchor = anchor;
      navigate(panelRoute(session.entryId, page, anchor));
    } else if (kind === OPEN_ALL_TYPE && event.source && event.source === frame.contentWindow && ALL_TABS.includes(event.data.tab)) {
      navigate(allTabPath(event.data.tab));
    } else if ((kind === WAIT_TYPE || kind === READY_TYPE) && event.source && event.source === frame.contentWindow) {
      // Each document says what it is. The frame's load event cannot: WebKit delivers the
      // retry document's message after that document's load, and Chromium before it.
      if (frame.getAttribute('src')) {
        frame.dataset.ready = String(kind === READY_TYPE);
        this.#frameWords++;
        // A retry document refreshes itself; the refresh must answer too.
        if (kind === WAIT_TYPE) this.#failSilentOpen();
        else {
          this.#servedTab(event.data.page);
          this.#postToFrame({ type: MOVES_TYPE, opens: [OPEN_ALL_TYPE] });
        }
      }
      this.#render();
    } else this.#relayFrame(event);
  };
  constructor() {
    super();
    this.attachShadow({ mode: 'open' });
    // Only fixed markup is HTML. Copy and panel titles are assigned as text.
    this.shadowRoot.innerHTML = `<style>${appRem(TOKENS_CSS + COMPONENTS_CSS + ALL_PANELS_CSS)}
      :host{display:block;height:100vh;height:100dvh;overflow:hidden;color:var(--primary-text-color,#212121)}
      [hidden]{display:none!important}
      .root{display:flex;flex-direction:column;height:100%;overflow:hidden}
      header{position:relative;display:flex;flex-wrap:wrap;flex-shrink:0;align-items:center;gap:8px;min-height:56px;padding:4px 12px 4px 20px;font-size:1rem;background:var(--app-header-background-color,var(--primary-color,#03a9f4));color:var(--app-header-text-color,#fff);border-bottom:1px solid var(--divider-color,#e0e0e0);box-sizing:border-box}
      h1{font-size:1.25rem;font-weight:400;margin:0}
      #icon{width:48px;height:36px;flex-shrink:0}
      #version{margin:0 8px 0 0;font-size:.875rem;opacity:.8}
      /* The header's own controls. All panels' links and its tab bar's menu button are the app's components and take nothing from these. */
      button:where(:not(.navburger)),select,header a{font:inherit;font-size:1rem;min-height:44px;box-sizing:border-box;border-radius:6px}
      button:where(:not(.navburger)){display:inline-flex;align-items:center;justify-content:center;min-width:44px;padding:0;color:inherit;background:transparent;border:0;cursor:pointer}
      button svg{width:24px;height:24px;fill:currentColor}
      #menu,#overflow{position:relative;flex-shrink:0;width:48px;height:48px;border-radius:50%}
      /* The alert dot is Home Assistant's own menu-button dot. */
      #dot{pointer-events:none;position:absolute;top:9px;inset-inline-end:7px;width:12px;height:12px;box-sizing:content-box;background:var(--accent-color,#ff9800);border-radius:50%;border:2px solid var(--app-header-background-color,var(--primary-color,#03a9f4))}
      label{display:flex;align-items:center;gap:8px;flex:0 0 auto;max-width:100%;min-width:0}
      select{flex:1 1 auto;width:auto;min-width:0;max-width:100%;text-overflow:ellipsis;padding:0 8px;color-scheme:light;color:#212121;background:#fff;border:1px solid rgba(0,0,0,.15)}
      #spacer{flex:1 1 auto}
      header a{display:inline-flex;align-items:center;gap:6px;min-height:44px;padding:0 12px;color:inherit;text-decoration:none}
      header a svg{width:20px;height:20px;fill:currentColor}
      #github,#add,#settings,#device{min-height:36px}
      #github{min-width:36px;padding:0;justify-content:center}
      #github svg{width:20px;height:20px}
      #add{background:#fff;color:#0288d1;padding:0 14px}
      #add svg{width:18px;height:18px}
      #settings{min-width:36px;padding:0;justify-content:center}
      #settings svg{width:22px;height:22px}
      #device{min-width:36px;padding:0;justify-content:center}
      #device svg{width:20px;height:20px}
      #slot,#more{display:contents}
      .menu-icon,.item-label,#backdrop{display:none}
      #add-label{display:inline}
      /* Loading and failure fill the pane as one shared card: a pill word, one line, a quiet next step. */
      .state{box-sizing:border-box;flex:1;min-height:0;overflow:auto;display:flex;align-items:center;justify-content:safe center;padding:20px}
      .state .card{width:100%;max-width:520px;margin:0;display:flex;flex-direction:column;align-items:flex-start;gap:12px;color:var(--text)}
      .state .card p{margin:0;line-height:1.5}
      .state .title{font-size:1.5rem;font-weight:300;line-height:1.25;overflow-wrap:anywhere}
      .state .dim{color:var(--dim)}
      #connection-details{max-width:100%;overflow-wrap:anywhere}
      ${feedbackCss}
      #setup-feedback{display:flex;align-items:center;flex-wrap:wrap;gap:8px 16px;margin:8px 12px;max-height:40%;overflow:auto;color:var(--text)}
      #setup-feedback h2{margin:0;margin-inline-end:auto}
      #report-dialog{box-sizing:border-box;width:min(520px,calc(100% - 32px));max-height:calc(100% - 32px);overflow:auto;border:1px solid var(--divider-color);border-radius:12px;padding:20px;background:var(--card-background-color);color:var(--primary-text-color)}
      #report-dialog::backdrop{background:#0008}
      #report-dialog h2{margin:0}
      #report-dialog textarea,#report-dialog input{box-sizing:border-box;width:100%;margin:8px 0;font:inherit;color:inherit;background:var(--primary-background-color)}
      #report-dialog textarea{resize:vertical}
      #report-dialog label{display:block}
      .report-actions{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}
      .report-button{font:inherit;padding:8px 12px;border:1px solid var(--divider-color);border-radius:6px;color:inherit;background:var(--primary-background-color)}
      .report-button:not(:disabled){cursor:pointer}
      .report-button:disabled{opacity:.6}
      #connection-details h2{font-size:1rem;margin:0 0 6px}
      #connection-details ul{margin:0;padding-inline-start:1.35em;line-height:1.5}
      #pickles{width:180px;max-width:100%;height:180px;object-fit:contain;flex-shrink:0;align-self:center}
      #status{margin:0;padding:16px;color:var(--secondary-text-color,#727272)}
      #empty-backups{align-self:flex-start;margin:0 16px;color:var(--link-text-color,var(--primary-color,#0288d1))}
      iframe{flex:1;min-height:0;border:0;width:100%;display:block;background:var(--bg);color-scheme:light}
      :host([theme="dark"]) iframe{color-scheme:dark}
      /* On a phone the header is one row like Home Assistant's own panels: menu button, picker, and a
         vertical ellipsis that opens the remaining links as a menu. The picker caption stays for screen readers. */
      [data-narrow] header{flex-wrap:nowrap;gap:4px;padding:3px 4px}
      [data-narrow] #icon,[data-narrow] #spacer{display:none}
      [data-narrow] #picker{flex:1 1 auto;min-width:0}
      [data-narrow] #picker>span{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap}
      [data-narrow] select{flex:1 1 auto;width:100%;min-width:0;text-overflow:ellipsis}
      [data-narrow] #more,#community{display:none}
      #more[data-open],#community[data-open]{max-height:calc(100dvh - 60px);overflow:auto;display:flex;flex-direction:column;position:absolute;z-index:2;top:calc(100% - 4px);inset-inline-end:4px;min-width:200px;max-width:calc(100% - 8px);padding:8px 0;box-sizing:border-box;background:var(--card-background-color,#fff);color:var(--primary-text-color,#212121);border-radius:4px;box-shadow:0 2px 4px -1px rgba(0,0,0,.2),0 4px 5px rgba(0,0,0,.14),0 1px 10px rgba(0,0,0,.12)}
      :is(#more,#community)[role="menu"] [role="menuitem"]{justify-content:flex-start;gap:16px;width:100%;min-height:48px;padding:0 16px;border-radius:0;background:none;color:inherit}
      :is(#more,#community)[role="menu"] [role="menuitem"]:is(:focus-visible,:hover){background:var(--secondary-background-color,rgba(0,0,0,.06))}
      [data-narrow] #more svg{width:24px;height:24px;flex-shrink:0;fill:var(--secondary-text-color,#727272)}
      [data-narrow] #more .menu-icon{display:block}
      [data-narrow] #more .wide-icon{display:none}
      [data-narrow] #more .item-label{display:inline}
      [data-narrow] #device{order:1}
      [data-narrow] #add{order:2}
      [data-narrow] #settings{order:3}
      [data-narrow] #github{order:4}
      #feedback{gap:6px;padding:0 8px}
      #feedback .item-label{display:inline}
      [data-narrow] #feedback{order:5}
      #backdrop:not([hidden]){display:block;position:fixed;inset:0;z-index:1}${UPDATE_CSS}
    </style><div class="root" id="root"><header>
      <button id="menu" type="button"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3,6H21V8H3V6M3,11H21V13H3V11M3,16H21V18H3V16Z"/></svg><span id="dot"></span></button>
      <img id="icon" src="${BRAND_ICON}" alt="">
      <h1 id="title" data-message="title"></h1><span id="version"></span>${UPDATE_MARKUP}
      <label id="picker"><span data-message="choosePanel"></span><select id="panels"></select></label>
      <button id="overflow" type="button" aria-haspopup="menu" aria-expanded="false" aria-controls="more"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12,16A2,2 0 0,1 14,18A2,2 0 0,1 12,20A2,2 0 0,1 10,18A2,2 0 0,1 12,16M12,10A2,2 0 0,1 14,12A2,2 0 0,1 12,14A2,2 0 0,1 10,12A2,2 0 0,1 12,10M12,4A2,2 0 0,1 14,6A2,2 0 0,1 12,8A2,2 0 0,1 10,6A2,2 0 0,1 12,4Z"/></svg></button>
      <div id="backdrop"></div>
      <div id="more">
      <a id="device"><svg class="wide-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M8.59,16.58L13.17,12L8.59,7.41L10,6L16,12L10,18L8.59,16.58Z"/></svg><svg class="menu-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M19,18H5V6H19M21,4H3C1.89,4 1,4.89 1,6V18A2,2 0 0,0 3,20H21A2,2 0 0,0 23,18V6C23,4.89 22.1,4 21,4Z"/></svg><span class="item-label" data-message="showDevice"></span></a>
      <div id="spacer"></div>
      <button id="feedback" type="button" aria-controls="feedback-form" hidden><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 3h18v14H9l-6 5V3zm2 2v13l3-3h11V5H5zm2 3h10v2H7zm0 4h7v1H7z"/></svg><span class="item-label" data-message="feedback"></span></button>
      <button id="github" type="button" aria-haspopup="menu" aria-expanded="false" aria-controls="community"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="${GH_ICON}"/></svg><span class="item-label" data-message="community"></span></button>
      <a id="add"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M19,13H13V19H11V13H5V11H11V5H13V11H19V13Z"/></svg><span id="add-label" class="item-label" data-message="addPanel"></span></a>
      <a id="settings"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12,15.5A3.5,3.5 0 0,1 8.5,12A3.5,3.5 0 0,1 12,8.5A3.5,3.5 0 0,1 15.5,12A3.5,3.5 0 0,1 12,15.5M19.43,12.97C19.47,12.65 19.5,12.33 19.5,12C19.5,11.67 19.47,11.34 19.43,11L21.54,9.37C21.73,9.22 21.78,8.95 21.66,8.73L19.66,5.27C19.54,5.05 19.27,4.96 19.05,5.05L16.56,6.05C16.04,5.66 15.5,5.32 14.87,5.07L14.5,2.42C14.46,2.18 14.25,2 14,2H10C9.75,2 9.54,2.18 9.5,2.42L9.13,5.07C8.5,5.32 7.96,5.66 7.44,6.05L4.95,5.05C4.73,4.96 4.46,5.05 4.34,5.27L2.34,8.73C2.22,8.95 2.27,9.22 2.46,9.37L4.57,11C4.53,11.34 4.5,11.67 4.5,12C4.5,12.33 4.53,12.65 4.57,12.97L2.46,14.63C2.27,14.78 2.22,15.05 2.34,15.27L4.34,18.73C4.46,18.95 4.73,19.03 4.95,18.95L7.44,17.94C7.96,18.34 8.5,18.68 9.13,18.93L9.5,21.58C9.54,21.82 9.75,22 10,22H14C14.25,22 14.46,21.82 14.5,21.58L14.87,18.93C15.5,18.68 16.04,18.34 16.56,17.94L19.05,18.95C19.27,19.03 19.54,18.95 19.66,18.73L21.66,15.27C21.78,15.05 21.73,14.78 21.54,14.63L19.43,12.97Z"/></svg><span class="item-label" data-message="integrationSettings"></span></a>
      </div>
      <div id="community" role="menu" aria-labelledby="github">
        <a id="discussions" role="menuitem" href="${REPO_URL}/discussions" target="_blank" rel="noopener" data-message="discussions"></a>
        <a id="discord" role="menuitem" href="https://panel-assistant.io/go/discord" target="_blank" rel="noopener" data-message="discord"></a>
        <a id="reportProblem" role="menuitem" href="https://panel-assistant.io/go/report-issue" target="_blank" rel="noopener" data-message="reportProblem"></a>
        <a id="starGithub" role="menuitem" href="${REPO_URL}" target="_blank" rel="noopener" data-message="starGithub"></a>
      </div>
      <div id="slot"></div>
    </header>
    ${feedbackMarkup}
    <section id="setup-feedback" class="card" aria-labelledby="setup-title" hidden>
      <h2 id="setup-title" data-message="setupQuestion"></h2>
      <a id="setup-share" class="pbtn" target="_blank" rel="noopener noreferrer" data-message="setupShare"></a>
      <a id="setup-report" class="linkbtn" target="_blank" rel="noopener noreferrer" data-message="setupReport"></a>
      <button id="setup-dismiss" type="button" class="linkbtn" data-message="setupDismiss"></button>
    </section>
    <div id="failure" class="state" hidden><section class="card"><span id="failure-pill" class="pill dot"></span><img id="pickles" src="/panel_assistant/usb/pickles.svg" alt=""><p id="failure-status" class="title" role="status" aria-live="polite"></p><p id="pickles-story" data-message="picklesStory"></p><section id="connection-details" hidden><h2 data-message="connectionDetails"></h2><ul><li id="connection-poll"></li><li id="connection-session"></li><li id="connection-attempt"></li></ul></section><p id="next-step" class="dim"></p><button id="open-report" type="button" class="report-button" data-message="reportOpen" aria-haspopup="dialog" hidden></button></section></div><p id="status" role="status" aria-live="polite"></p><a id="empty-backups" href="${allTabPath('backups')}" hidden></a><div id="loading" class="state" hidden><section class="card"><span id="loading-pill" class="pill dot" data-message="pillOpening"></span><p id="loading-text" class="title" role="status" aria-live="polite"></p><p id="loading-hint" class="wiz-status dim" data-message="loadingHint"></p></section></div>${ALL_PANELS_MARKUP}<iframe id="frame" sandbox="${FRAME_SANDBOX}"></iframe></div>
      <dialog id="report-dialog" aria-labelledby="report-title" aria-describedby="report-disclosure">
        <h2 id="report-title" data-message="reportOpen"></h2>
        <p id="report-disclosure" data-message="reportDisclosure"></p>
        <div id="report-preview" hidden>
          <label for="report-text" data-message="reportPreview"></label>
          <textarea id="report-text" readonly rows="6"></textarea>
          <button id="copy-report" type="button" class="report-button" data-message="reportCopy"></button>
        </div>
        <p id="report-status" role="status"></p>
        <div id="report-result" hidden>
          <label for="report-reference" data-message="reportReference"></label>
          <input id="report-reference" type="text" readonly>
          <button id="copy-reference" type="button" class="report-button" data-message="reportCopyReference"></button>
        </div>
        <p id="report-copy-status" role="status"></p>
        <div class="report-actions">
          <button id="close-report" type="button" class="report-button" data-message="reportClose" autofocus></button>
          <button id="send-report" type="button" class="report-button" data-message="reportSend" disabled></button>
        </div>
      </dialog>`;
    // Pickles art: https://github.com/maxlyth/pickles. Refresh static/pickles.svg with: node sync-widgets.mjs <android checkout> <commit>
    const root = this.shadowRoot;
    this.#feedback = setupFeedback(root, this, () => this.#messages);
    root.querySelector('#feedback').addEventListener('click', () => {
      this.#showMenu();
      if (this.#admin()) this.#feedback.open();
    });
    this.#update = new UpdateIndicator(root, { host: this, hass: () => this.#hass, running: () => this.#panel?.config?.version, navigate });
    // All panels Settings shares the Configure page's Descriptions choice: one stored view for both.
    this.#allPanels = new AllPanels(root, {
      hass: () => this.#hass, choose: tab => this.#chooseAll(tab), openPanel: entryId => navigate(panelPath(entryId)),
      descriptions: () => this.#storedConfigView()?.descriptions ?? true,
      // The Configure page's remembered Basic or Advanced view, which All panels cards with advanced settings follow.
      advanced: () => this.#storedConfigView()?.advanced === true,
      setDescriptions: descriptions => {
        const value = { ...(this.#storedConfigView() ?? { advanced: false, revealed: [], filter: '' }), descriptions };
        this.#configView = value;
        try { localStorage.setItem(CONFIG_VIEW_KEY, JSON.stringify(value)); } catch { /* kept for this sidebar */ }
      },
    });
    for (const element of root.querySelectorAll('[data-message]')) element.textContent = this.#messages[element.dataset.message];
    for (const id of ['setup-share', 'setup-report', 'setup-dismiss']) {
      const action = root.querySelector('#' + id);
      action.addEventListener('click', () => this.#dismissFeedback());
      action.addEventListener('auxclick', event => { if (event.button === 1) this.#dismissFeedback(); });
    }
    root.querySelector('#open-report').addEventListener('click', () => this.#openReport());
    root.querySelector('#close-report').addEventListener('click', () => this.#closeReport());
    root.querySelector('#send-report').addEventListener('click', () => this.#sendReport());
    root.querySelector('#copy-report').addEventListener('click', () => this.#copyReportField('#report-text'));
    root.querySelector('#copy-reference').addEventListener('click', () => this.#copyReportField('#report-reference'));
    root.querySelector('#report-dialog').addEventListener('cancel', event => {
      event.preventDefault();
      if (this.#report?.status !== 'reportSending') this.#closeReport();
    });
    const menu = root.querySelector('#menu');
    menu.setAttribute('aria-label', this.#messages.menu);
    menu.hidden = true;
    menu.addEventListener('click', () => this.dispatchEvent(new CustomEvent('hass-toggle-menu', { bubbles: true, composed: true })));
    const overflow = root.querySelector('#overflow');
    overflow.setAttribute('aria-label', this.#messages.more);
    overflow.setAttribute('title', this.#messages.more);
    overflow.hidden = true;
    root.querySelector('#backdrop').hidden = true;
    root.querySelector('#dot').hidden = true;
    overflow.addEventListener('click', () => this.#showMenu(this.#narrow && !this.#menuOpen() ? 'more' : null));
    // The backdrop covers the frame too, so a tap anywhere outside the menu closes it.
    root.querySelector('#backdrop').addEventListener('click', () => this.#showMenu());
    root.querySelector('#root').addEventListener('keydown', event => {
      if (event.key !== 'Escape' || !this.#menuOpen()) return;
      this.#showMenu();
      (this.#narrow ? overflow : github).focus();
    });
    root.querySelector('#frame').setAttribute('title', this.#messages.frameTitle);
    root.querySelector('#frame').setAttribute('name', frameName());
    // The embed token can open before the panel returns. Its self-refreshing retry document
    // is not a usable page and stays behind the shared Notice: the frame shows only once its
    // sandboxed document, which the sidebar cannot read, says it is a page (see #onMessage).
    // A loaded document that never says anything fails the open, which is retried (#retryLater).
    root.querySelector('#frame').addEventListener('load', this.#onFrameLoad);
    const settings = root.querySelector('#settings');
    settings.setAttribute('aria-label', this.#messages.integrationSettings);
    settings.setAttribute('title', this.#messages.integrationSettings);
    const github = root.querySelector('#github');
    github.setAttribute('aria-label', this.#messages.community);
    github.setAttribute('title', this.#messages.community);
    github.addEventListener('click', () => {
      this.#showMenu('community');
      root.querySelector('#discussions').focus();
    });
    root.querySelector('#community').addEventListener('click', () => this.#showMenu());
    const device = root.querySelector('#device');
    device.setAttribute('aria-label', this.#messages.device);
    device.setAttribute('title', this.#messages.device);
    device.addEventListener('click', event => {
      const path = device.getAttribute('href');
      this.#showMenu();
      if (!path || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      // A frame that moved by itself (a page from an embed view without the move script) holds history
      // entries of its own, which WebKit can drop on unmount: Back then needs a top-level return entry.
      if (this.#session?.frameHistory) history.pushState(history.state, '', panelRoute(this.#selected, this.#servedPage));
      navigate(path);
    });
    for (const [id, path] of [['add', ADD_PANEL_PATH], ['settings', SETTINGS_PATH]]) {
      const link = root.querySelector(`#${id}`);
      link.setAttribute('href', path);
      link.addEventListener('click', event => {
        this.#showMenu();
        if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        navigate(path);
      });
    }
    root.querySelector('#empty-backups').addEventListener('click', event => {
      if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      this.#chooseAll('backups');
    });
    root.querySelector('#panels').addEventListener('change', event => {
      const entryId = event.target.value;
      if (entryId === ALL) { this.#chooseAll(this.#allTab); return; }
      const page = this.#servedPage;
      this.#deepLink = page ? { entryId, suffix: page } : null;
      const shown = this.#selected;
      this.#choose(entryId);
      // Each choice is a page Back returns from, as a link to it would be.
      if (this.#selected !== shown) navigate(panelRoute(entryId, page));
    });
    this.#render();
  }

  get hass() { return this.#hass; }
  set hass(value) {
    const previous = this.#hass;
    this.#hass = value;
    // The shared tokens follow Home Assistant's own light or dark choice, not only the device's.
    const dark = value?.themes?.darkMode;
    if (typeof dark === 'boolean') this.setAttribute?.('theme', dark ? 'dark' : 'light');
    if (!this.isConnected) return;
    this.#update.refresh();
    this.#syncAlerts();
    // Home Assistant's translations arrive in a later hass; the Overview reads Repairs titles from them,
    // and picks each card's picture for the light or dark theme.
    if (previous?.localize !== value?.localize || Boolean(previous?.themes?.darkMode) !== Boolean(dark)) this.#allPanels.localized();
    if (previous?.connection !== value?.connection || previous?.user?.id !== value?.user?.id ||
      previous?.user?.is_admin !== value?.user?.is_admin) { this.#restart(); return; }
    if (previous?.devices !== value?.devices) this.#feedback.showDetails();
    if (previous?.language !== value?.language || Boolean(previous?.themes?.darkMode) !== Boolean(value?.themes?.darkMode)) {
      this.#endSession();
      this.#reconcile();
    }
  }
  get panel() { return this.#panel; }
  set panel(value) {
    this.#panel = value;
    this.#feedback.showDetails();
    this.shadowRoot.querySelector('#version').textContent = versionText(value?.config, this.#hass?.language);
    this.#update.refresh();
  }
  get route() { return this.#route; }
  set route(value) {
    const previous = this.#route?.path;
    this.#route = value;
    if (previous === value?.path) return;
    this.#closeReport();
    const target = routeTarget(value?.path);
    if (target.entryId === ALL || !target.entryId) {
      this.#deepLink = null;
      if (target.panel) this.#allPanels.choosePanel(target.panel);
      const tab = target.suffix || this.#allTab;
      // A route naming no tab (the sidebar's own menu entry) is given the tab it shows, so Back to it shows that tab.
      const address = target.replace || !target.suffix ? 'replace' : null;
      // The route of a move this sidebar made itself (or Back to the tab shown) has nothing left to do.
      if (this.#selected !== ALL || tab !== this.#allTab) this.#chooseAll(tab, address);
      else if (address) history.replaceState(history.state, '', allTabPath(tab));
      return;
    }
    // Another page of the panel already open (Back or Forward between its pages) opens in a fresh frame on
    // the same session. The browser's own traversal may also restore the old frame's earlier document (Chromium
    // does); a fresh, newly named frame is one load that no history entry can reach.
    const session = this.#session;
    if (target.entryId === this.#selected && session?.state === 'open') {
      const [page, anchor = ''] = target.suffix.split('#');
      if (page === session.page && anchor === (session.anchor ?? '')) return;
      this.#endRelays(true);
      this.#clearFrame();
      this.#load(session, target.suffix);
      this.#servedPage = page;
      session.anchor = anchor;
      this.#render();
      return;
    }
    if (target.entryId === this.#selected && session?.state === 'opening') {
      // The open under way takes the route's page (a move this sidebar made already set it).
      this.#deepLink = target.suffix ? target : null;
      return;
    }
    this.#deepLink = target.suffix ? target : null;
    this.#choose(target.entryId);
  }
  get narrow() { return this.#narrow; }
  set narrow(value) {
    if (this.#narrow !== (value === true)) this.#showMenu();
    this.#narrow = value === true;
    const root = this.shadowRoot;
    const box = root.querySelector('#root');
    if (this.#narrow) box.setAttribute('data-narrow', ''); else box.removeAttribute('data-narrow');
    root.querySelector('#menu').hidden = !this.#narrow;
    root.querySelector('#overflow').hidden = !this.#narrow;
    root.querySelector('#title').hidden = this.#narrow;
    root.querySelector('#version').hidden = this.#narrow;
    // The same links are inline on a wide screen and menu items on a phone.
    const more = root.querySelector('#more');
    if (this.#narrow) more.setAttribute('role', 'menu'); else more.removeAttribute('role');
    for (const id of ['device', 'github', 'add', 'settings', 'feedback']) {
      const link = root.querySelector(`#${id}`);
      if (this.#narrow) link.setAttribute('role', 'menuitem'); else link.removeAttribute('role');
    }
    this.#syncAlerts();
  }

  #menuOpen() { return !this.shadowRoot.querySelector('#backdrop').hidden; }
  #showMenu(active) {
    const root = this.shadowRoot;
    for (const [id, trigger] of [['more', 'overflow'], ['community', 'github']]) {
      const menu = root.querySelector('#' + id);
      if (active === id) menu.setAttribute('data-open', ''); else menu.removeAttribute('data-open');
      root.querySelector('#' + trigger).setAttribute('aria-expanded', String(active === id));
    }
    root.querySelector('#backdrop').hidden = !active;
  }

  // Home Assistant's menu button shows a dot while persistent notifications exist; on a phone this
  // header replaces it, so it keeps the dot from the same subscription.
  #syncAlerts() {
    const connection = this.isConnected && this.#narrow ? this.#hass?.connection : undefined;
    const alerts = this.#alerts;
    if (alerts?.connection === connection) return;
    if (alerts) {
      this.#alerts = null;
      alerts.unsubscribe?.then(unsubscribe => unsubscribe()).catch(() => {});
      this.shadowRoot.querySelector('#dot').hidden = true;
    }
    if (!connection?.subscribeMessage) return;
    const next = { connection, notifications: {}, unsubscribe: null };
    this.#alerts = next;
    next.unsubscribe = Promise.resolve()
      .then(() => connection.subscribeMessage(event => this.#onNotifications(next, event), { type: 'persistent_notification/subscribe' }));
    next.unsubscribe.catch(() => {});
  }

  #onNotifications(alerts, event) {
    if (this.#alerts !== alerts || !NOTIFICATION_EVENTS.has(event?.type) || !event.notifications || typeof event.notifications !== 'object') return;
    // `current` is the server's whole snapshot (also after a reconnect resubscribes), so it replaces what is held.
    if (event.type === 'current') alerts.notifications = { ...event.notifications };
    else if (event.type === 'removed') for (const id of Object.keys(event.notifications)) delete alerts.notifications[id];
    else alerts.notifications = { ...alerts.notifications, ...event.notifications };
    this.shadowRoot.querySelector('#dot').hidden = Object.keys(alerts.notifications).length === 0;
  }

  connectedCallback() {
    window.addEventListener('message', this.#onMessage);
    this.#restart();
    this.#syncAlerts();
  }
  disconnectedCallback() {
    window.removeEventListener('message', this.#onMessage);
    this.#feedback.reset();
    this.#closeReport();
    this.#update.close();
    clearTimeout(this.#connectionAge);
    clearTimeout(this.#retry);
    this.#retry = null;
    this.#listGeneration++;
    this.#endList(true);
    this.#detach();
    this.#endSession();
    this.#allPanels.hide();
    this.#syncAlerts();
  }

  #admin() { return this.#hass?.user?.is_admin === true; }
  #detach() {
    this.#connection?.removeEventListener?.('ready', this.#onReady);
    this.#connection?.removeEventListener?.('disconnected', this.#onDisconnected);
    this.#connection = undefined;
  }
  #restart() {
    this.#feedback.reset();
    this.#closeReport();
    this.#detach();
    this.#endSession();
    this.#endList(true);
    this.#panels = null;
    this.#feedbackDismissed = undefined;
    this.#signature = '';
    this.#listState = 'loading';
    if (this.#admin() && this.#hass.connection) {
      this.#connection = this.#hass.connection;
      this.#connection.addEventListener('ready', this.#onReady);
      this.#connection.addEventListener('disconnected', this.#onDisconnected);
    }
    this.#render();
    this.#subscribeList();
  }

  // The list arrives whole as the subscription's first event, then again whenever Home Assistant
  // sees it change: a session opening, closing or announcing a restart, a poll that changes a
  // panel's reachability, a rename, an entry loading or unloading. Nothing is asked on a timer.
  #subscribeList() {
    clearTimeout(this.#retry);
    this.#retry = null;
    this.#endList(true);
    const generation = ++this.#listGeneration;
    // A new subscription reads the current restart and store status from Home Assistant.
    this.#update.setIntegrationStatus(null);
    if (!this.#admin()) { this.#render(); return; }
    const connection = this.#hass.connection;
    const list = { connection, unsubscribe: null };
    this.#list = list;
    list.unsubscribe = Promise.resolve()
      .then(() => connection.subscribeMessage(event => this.#onList(list, event), { type: UPDATES_TYPE }, { resubscribe: false }));
    list.unsubscribe.catch(() => {
      if (this.#list !== list || generation !== this.#listGeneration) return;
      this.#list = null;
      // A subscription lost in transit (a WebSocket outage) keeps the last list and its session,
      // so the reconnect can still resume the frame; with no list yet, the sidebar says it failed.
      if (!this.#panels) {
        this.#listState = 'failed';
        this.#endSession();
        this.#render();
      }
      this.#retryLater();
    });
  }

  // After a reconnect the old socket's subscription is gone and its unsubscribe must not be called.
  #endList(unsubscribe) {
    const list = this.#list;
    this.#list = null;
    if (unsubscribe) list?.unsubscribe?.then(end => end()).catch(() => {});
  }

  #onList(list, event) {
    if (this.#list !== list || !event) return;
    if (event.kind === 'changed') {
      if (this.#selected === ALL) this.#allPanels.changed(event.topic);
      return;
    }
    if (event.kind === 'integration') { this.#update.setIntegrationStatus(event); return; }
    if (event.kind !== 'panels') return;
    let panels;
    try {
      panels = parsePanels(event);
    } catch {
      this.#panels = null;
      this.#listState = 'failed';
      this.#endSession();
      this.#render();
      return;
    }
    this.#panels = panels;
    this.#listState = panels.length ? 'ready' : 'empty';
    if (this.#selected !== ALL && !panels.some(panel => panel.entry_id === this.#selected)) {
      // A route that names an attached panel opens it; anything else opens All panels.
      const requested = routeTarget(this.#route?.path).entryId;
      this.#selected = panels.some(panel => panel.entry_id === requested) ? requested : ALL;
    }
    // Before the tab is shown, so a tab opened by this list reads once, on opening.
    this.#allPanels.panels(panels);
    this.#reconcile();
    const session = this.#session;
    if (this.#relaysClosed && session?.state === 'open' &&
      panels.some(panel => panel.entry_id === session.entryId && panel.state === 'reachable')) {
      this.#relaysClosed = false;
      this.#postToFrame({ type: RELAY_TYPE, open: true });
    }
  }

  // Tries a failed open again once, later; a pushed list that changes the panel retries it sooner.
  #retryLater() {
    if (this.#retry !== null || !this.isConnected) return;
    this.#retry = setTimeout(() => {
      this.#retry = null;
      if (!this.isConnected) return;
      if (!this.#list) { this.#subscribeList(); return; }
      if (['failed', 'closed'].includes(this.#session?.state)) this.#reconcile();
    }, RETRY_MS);
  }

  #choose(entryId) {
    // A deep link belongs to its route's panel; choosing another panel drops it.
    if (this.#deepLink?.entryId !== entryId) this.#deepLink = null;
    if (!this.#panels?.some(panel => panel.entry_id === entryId)) return;
    // A deep link to the panel already shown reopens it there.
    if (entryId === this.#selected && !this.#deepLink) return;
    this.#selected = entryId;
    this.#endSession();
    this.#reconcile();
  }

  // All panels at `tab`. Choosing it from the picker or a tab is a move Back returns from, so it adds
  // one history entry ('push'); a route already carries its address (null), and a retired route's
  // address is corrected in place ('replace').
  #chooseAll(tab, address = 'push') {
    const shown = this.#selected === ALL ? this.#allTab : null;
    this.#allTab = ALL_TABS.includes(tab) ? tab : DEFAULT_ALL_TAB;
    this.#selected = ALL;
    if (address === 'replace') history.replaceState(history.state, '', allTabPath(this.#allTab));
    else if (address === 'push' && shown !== this.#allTab) navigate(allTabPath(this.#allTab));
    this.#endSession();
    this.#reconcile();
  }

  // Opens a session when the selected panel is reachable and none is live for it.
  #reconcile() {
    if (this.#selected === ALL) { this.#render(); return; }
    const panel = this.#panels?.find(row => row.entry_id === this.#selected);
    const session = this.#session;
    if (!panel || panel.state !== 'reachable') {
      if (session && !(session.state === 'closed' && session.entryId === panel?.entry_id)) this.#endSession();
    } else if (!session || session.entryId !== panel.entry_id || !['opening', 'open'].includes(session.state)) {
      this.#endSession();
      this.#subscribe(panel.entry_id, null, null);
    }
    this.#render();
  }

  #subscribe(entryId, resume, url) {
    const hass = this.#hass;
    // A resumed session follows a closed signal to the page (see #reconnected).
    const session = { entryId, token: resume, url, state: 'opening', code: null, unsubscribe: null, reopen: Boolean(resume), page: resume ? this.#session?.page : undefined };
    this.#session = session;
    const message = {
      type: 'panel_assistant/embed_session', entry_id: entryId, language: hass.language,
      theme: hass.themes?.darkMode ? 'dark' : 'light', ...(resume ? { resume } : {}),
    };
    session.unsubscribe = Promise.resolve()
      .then(() => hass.connection.subscribeMessage(event => this.#onEvent(session, event), message, { resubscribe: false }));
    session.unsubscribe.catch(error => {
      if (this.#session !== session) return;
      session.state = 'failed';
      session.code = error?.code ?? null;
      this.#clearFrame();
      this.#render();
      this.#retryLater();

    });
  }

  #onEvent(session, event) {
    if (this.#session !== session || !event) return;
    if (event.kind === 'opened') {
      const token = embedToken(event.url);
      if (!token) {
        this.#endSession();
        this.#session = { entryId: session.entryId, state: 'failed', code: null, unsubscribe: null };
        this.#render();
        this.#retryLater();
        return;
      }
      session.token = token;
      session.url = event.url;
      session.state = 'open';
      const frame = this.shadowRoot.querySelector('#frame');
      // A new URL reloads the page; the same one keeps it, so it is told to reopen what closed.
      if (this.#frameUrl !== event.url) {
        // A deep link for this panel opens its page once; later sessions open the panel's first page.
        const suffix = this.#deepLink?.entryId === session.entryId ? this.#deepLink.suffix : '';
        if (suffix) this.#deepLink = null;
        // A frame already holding a page (a session resumed under a new URL) would add a history entry for the
        // new one: a fresh frame does not.
        if (this.#frameUrl) this.#clearFrame();
        this.#load(session, suffix);
      }
      else {
        if (session.reopen) this.#postToFrame({ type: RELAY_TYPE, open: true });
        // A frame still without a page (its connection went with Home Assistant) must answer again.
        if (frame.dataset.ready !== 'true') this.#failSilentOpen();
      }
      session.reopen = false;
      this.#render();
    } else if (event.kind === 'closed') {
      // The server has ended this subscription; drop it and let the list decide when to reopen.
      // The list Home Assistant pushes for the same change usually follows; the retry covers one that does not.
      this.#postToFrame({ type: RELAY_TYPE, closed: true });
      this.#endSession();
      this.#session = { entryId: session.entryId, state: 'closed', code: null, unsubscribe: null };
      this.#render();
      this.#retryLater();
    }
  }

  // The connection came back; subscriptions made with resubscribe:false are gone, and
  // their unsubscribe functions must not be called: command ids restart per socket.
  #reconnected() {
    if (this.isConnected) {
      // The list went with the old socket; the new subscription's first event is the whole list.
      this.#endList(false);
      this.#subscribeList();
      this.#allPanels.reconnected();
    }
    const session = this.#session;
    if (!this.isConnected || !session || !['opening', 'open'].includes(session.state)) return;
    // The relayed subscriptions went with the old socket; the page opens them again.
    this.#endRelays(false);
    this.#postToFrame({ type: RELAY_TYPE, closed: true });
    this.#subscribe(session.entryId, session.token, session.url);
    this.#render();
  }

  #endSession() {
    this.#endRelays(true);
    const session = this.#session;
    this.#session = null;
    if (!session) return;
    session.state = 'ended';
    // A failed subscription has nothing to end, and the server has already ended a closed one.
    session.unsubscribe?.then(unsubscribe => unsubscribe()).catch(() => {});
    this.#clearFrame();
  }

  // A page this frame loaded names itself, so the tab follows the frame's own navigation, which the
  // sidebar cannot read from the opaque frame. Only this frame's window is heard: a load of the link
  // anywhere else, or by a frame already replaced, moves nothing here.
  #servedTab(page) {
    const session = this.#session;
    if (session?.state !== 'open' || !(page === '' || ROUTE_PAGES.has(page))) return;
    // A page the frame reached by itself (not a link it reported as a move) added a frame history entry.
    if (session.page !== undefined && page !== session.page) { session.frameHistory = true; session.anchor = ''; }
    this.#servedPage = session.page = page;
    // The address stays current for a reload without adding a history entry.
    history.replaceState(history.state, '', panelRoute(session.entryId, page, session.anchor));
  }

  // Fails the open, after `ms`, unless `spoke()` by then or another session has taken the frame.
  #failUnless(spoke, ms) {
    const session = this.#session;
    // Scoped to this frame: a page opened in a fresh frame of the same session has a deadline of its own.
    const frame = this.shadowRoot.querySelector('#frame');
    setTimeout(() => {
      if (this.#session !== session || this.shadowRoot.querySelector('#frame') !== frame || spoke()) return;
      session.state = 'failed';
      session.code = null;
      this.#clearFrame();
      this.#render();
      this.#retryLater();
    }, ms);
  }

  // The frame has no page yet: its next document must answer within the slowest real first page.
  #failSilentOpen() {
    const words = this.#frameWords;
    this.#failUnless(() => this.#frameWords > words, OPEN_MS);
  }

  // The frame shows `suffix` of the session's pages; it must say it is a page within the slowest real first page.
  #load(session, suffix) {
    const frame = this.shadowRoot.querySelector('#frame');
    delete frame.dataset.ready;
    this.#frameUrl = session.url;
    this.#failSilentOpen();
    const [page, anchor = ''] = suffix.split('#');
    session.page = page;
    // The card a route named stays in the address, so a reload or a later Back returns to it.
    session.anchor = ANCHOR.test(anchor) ? anchor : '';
    frame.setAttribute('src', session.url + suffix);
  }

  #clearFrame() {
    const frame = this.shadowRoot.querySelector('#frame');
    delete frame.dataset.ready;
    this.#frameUrl = null;
    this.#frameLoads = this.#frameWords = 0;
    frame.removeAttribute('src');
    // WebKit can discard a new navigation while cancelling this frame's pending one.
    // A fresh browsing context also prevents the previous page from speaking for the next.
    const next = frame.cloneNode();
    // Its own name: a browser restores a history entry into the frame it names (Chromium and WebKit name an unnamed
    // frame by its place), so a later frame in the same place would be sent an earlier frame's page on Back.
    next.setAttribute('name', frameName());
    next.addEventListener('load', this.#onFrameLoad);
    frame.replaceWith(next);
  }

  // The frame's pages run with an opaque origin (the embed view's sandbox header), which no target origin
  // but '*' names; the message goes to this frame's own window only.
  #postToFrame(message) {
    this.shadowRoot.querySelector('#frame').contentWindow?.postMessage(message, '*');
  }

  // Ends every relayed subscription; after a reconnect they are already gone and must not be ended.
  #endRelays(unsubscribe) {
    this.#relayGeneration++;
    this.#relaysClosed = false;
    const relays = [...this.#relays.values()];
    this.#relays.clear();
    if (unsubscribe) for (const relay of relays) relay.then(end => end()).catch(() => {});
  }

  // A request from the frame's page goes to panel_assistant/ui; its answer, and a subscription's
  // updates, go back to that frame only. Messages from anywhere else are ignored.
  #relayFrame(event) {
    const source = this.shadowRoot.querySelector('#frame').contentWindow;
    const request = event.data?.frame;
    const session = this.#session;
    if (!source || event.data?.type !== RELAY_TYPE || !request || typeof request !== 'object') return;
    // A page the frame is leaving ends its subscriptions as it goes, and by the time they arrive the browser
    // names no source for them. Only those are taken from a gone page of the frame: they can end nothing but
    // this sidebar's own subscriptions, and left unread they would hold the panel's subscriptions until the
    // panel refuses new ones. The frame's sandboxed pages have the opaque origin "null".
    const leaving = event.source === null && event.origin === 'null' && request.op === 'unsubscribe';
    if (event.source !== source && !leaving) return;
    const generation = this.#relayGeneration;
    const post = frame => { if (!leaving && generation === this.#relayGeneration) this.#postToFrame({ type: RELAY_TYPE, frame }); };
    const failed = () => post({ command_id: request.command_id, outcome: 'failed', code: 'failed' });
    if (session?.state !== 'open') { failed(); return; }
    const message = { type: 'panel_assistant/ui', entry_id: session.entryId, request };
    const connection = this.#hass.connection;
    if (request.op === 'unsubscribe') {
      const relay = this.#relays.get(request.args?.subscription);
      this.#relays.delete(request.args?.subscription);
      relay?.then(end => end()).catch(() => {});
      post({ command_id: request.command_id, outcome: 'applied' });
    } else if (request.op === 'subscribe') {
      const relay = Promise.resolve().then(() => connection.subscribeMessage(update => {
        if (update?.closed === true) {
          this.#relays.delete(request.command_id);
          if (generation !== this.#relayGeneration) return;
          this.#relaysClosed = true;
          this.#postToFrame({ type: RELAY_TYPE, closed: true });
        } else post(update);
      }, message, { resubscribe: false }));
      this.#relays.set(request.command_id, relay);
      relay.catch(() => { if (this.#relays.get(request.command_id) === relay) this.#relays.delete(request.command_id); failed(); });
    } else {
      // Reserve sign-in during the frame's click, before the asynchronous panel answer. The
      // opaque frame cannot detach an escaped popup's opener; its same-origin parent can.
      let signInWindow = null;
      if (request.op === 'ha.oauth.start') {
        try {
          signInWindow = window.open('', '_blank');
          if (signInWindow) signInWindow.opener = null;
        } catch {
          signInWindow?.close();
          signInWindow = null;
        }
      }
      Promise.resolve().then(() => this.#hass.callWS(message)).then(reply => {
        if (signInWindow && !signInWindow.closed) {
          let url;
          try { url = new URL(reply?.result?.authorization_url); } catch { /* A failed start has no destination. */ }
          // The page is supplied by the panel: a script URL must never execute in this blank HA tab.
          if (generation === this.#relayGeneration && reply?.outcome === 'applied' && ['http:', 'https:'].includes(url?.protocol)) {
            signInWindow.location.replace(url.href);
          } else signInWindow.close();
        }
        post(reply);
      }, () => { signInWindow?.close(); failed(); });
    }
  }

  #showConnectionDetails(evidence, messages, language) {
    clearTimeout(this.#connectionAge);
    const root = this.shadowRoot;
    root.querySelector('#connection-details').hidden = !evidence;
    if (!evidence) return;
    const { last_success: lastSuccess, live_session: live, attempt, recovery } = evidence;
    const poll = root.querySelector('#connection-poll');
    poll.textContent = messages.connectionNoPoll;
    if (lastSuccess) {
      const time = Date.parse(lastSuccess);
      const date = new Intl.DateTimeFormat(frontendLocale(language), { dateStyle: 'medium', timeStyle: 'short' }).format(time);
      const showAge = () => {
        poll.textContent = formatFrontendMessage(messages.connectionPoll, { time: date, age: pollAge(time, messages, language) });
        if (this.isConnected) this.#connectionAge = setTimeout(showAge, 1000);
      };
      showAge();
    }
    root.querySelector('#connection-session').textContent = live ? messages.connectionSessionUp : messages.connectionSessionDown;
    const describe = ({ address, outcome }) =>
      formatFrontendMessage(messages.connectionAttempt, { address, outcome: messages[CONNECTION_OUTCOMES.get(outcome)] });
    const direct = root.querySelector('#connection-attempt');
    direct.textContent = attempt ? describe(attempt) : messages.connectionNoAttempt;
    for (const row of root.querySelectorAll('.connection-alternate')) row.remove();
    for (const alternate of recovery) {
      const row = document.createElement('li');
      row.className = 'connection-alternate';
      row.textContent = describe(alternate);
      direct.parentNode.append(row);
    }
  }

  #showFeedback(panels) {
    const card = this.shadowRoot.querySelector('#setup-feedback');
    const drafts = panels.find(panel => panel.feedback)?.feedback;
    card.hidden = !drafts || this.#feedbackDismissed !== false;
    if (!drafts || this.#feedbackDismissed) return;
    if (this.#feedbackDismissed === undefined) {
      // Keep the invitation hidden until HA has read this owner's choice.
      this.#feedbackDismissed = true;
      const generation = this.#listGeneration;
      this.#hass.callWS({ type: 'frontend/get_user_data', key: SETUP_PROMPT_KEY }).then(({ value }) => {
        if (value || generation !== this.#listGeneration || !this.#admin()) return;
        this.#feedbackDismissed = false;
        // Retry a choice made just as the previous connection went away.
        try {
          if (localStorage.getItem(SETUP_PROMPT_KEY + '.' + this.#hass.user.id)) return this.#dismissFeedback();
        } catch { /* HA still holds the cross-browser preference. */ }
        this.#showFeedback(this.#panels ?? []);
      }).catch(() => { /* No invitation if the preference is unavailable. */ });
      return;
    }
    this.shadowRoot.querySelector('#setup-share').setAttribute('href', drafts.discussion);
    this.shadowRoot.querySelector('#setup-report').setAttribute('href', drafts.report);
  }

  #dismissFeedback() {
    if (this.#feedbackDismissed !== false) return;
    this.#feedbackDismissed = true;
    this.shadowRoot.querySelector('#setup-feedback').hidden = true;
    try { localStorage.setItem(SETUP_PROMPT_KEY + '.' + this.#hass.user.id, '1'); } catch { /* Storage unavailable. */ }
    this.#hass.callWS({ type: 'frontend/set_user_data', key: SETUP_PROMPT_KEY, value: true })
      .catch(() => { /* Retry from local storage on the next visit. */ });
  }

  async #openReport() {
    const root = this.shadowRoot;
    if (!this.isConnected || this.#report || root.querySelector('#open-report').hidden || !this.#selected) return;
    const report = { entryId: this.#selected, status: 'reportLoading' };
    this.#report = report;
    this.#renderReport();
    root.querySelector('#report-dialog').showModal();
    try {
      const reply = await this.#hass.callWS({ type: 'panel_assistant/sidebar_report', entry_id: report.entryId });
      if (this.#report !== report) return;
      if (typeof reply?.token !== 'string' || !reply.token || typeof reply?.report !== 'string' || !reply.report) {
        throw new Error('Invalid report preview');
      }
      report.token = reply.token;
      report.text = reply.report;
      report.status = '';
    } catch (error) {
      if (this.#report !== report) return;
      report.status = ['stale_report', 'not_available'].includes(error?.code) ? 'reportRefresh' : 'reportLoadFailed';
    }
    this.#renderReport();
  }

  async #sendReport() {
    const report = this.#report;
    if (!report?.token || report.status === 'reportSending') return;
    report.status = 'reportSending';
    report.copyStatus = '';
    this.#renderReport();
    try {
      const reply = await this.#hass.callWS({
        type: 'panel_assistant/sidebar_report/send', entry_id: report.entryId, token: report.token,
      });
      if (this.#report !== report) return;
      if (!/^PA-[1-9][0-9]{5}$/.test(reply?.reference)) throw new Error('Invalid report reference');
      report.reference = reply.reference;
      report.token = null;
      report.status = 'reportSent';
    } catch (error) {
      if (this.#report !== report) return;
      if (['stale_report', 'not_available'].includes(error?.code)) {
        report.token = null;
        report.status = 'reportRefresh';
      } else {
        report.status = 'reportSendFailed';
      }
    }
    this.#renderReport();
    if (report.reference) this.shadowRoot.querySelector('#report-reference').focus();
  }

  async #copyReportField(selector) {
    const report = this.#report;
    const field = this.shadowRoot.querySelector(selector);
    if (!report || !field.value) return;
    try {
      await navigator.clipboard.writeText(field.value);
      if (this.#report !== report) return;
      report.copyStatus = 'reportCopied';
    } catch {
      if (this.#report !== report) return;
      field.focus();
      field.select();
      report.copyStatus = 'reportSelected';
    }
    this.#renderReport();
  }

  #closeReport() {
    if (!this.#report) return;
    this.#report = null;
    const root = this.shadowRoot;
    root.querySelector('#report-dialog').close();
    root.querySelector('#report-text').value = '';
    root.querySelector('#report-reference').value = '';
  }

  #renderReport() {
    const report = this.#report;
    if (!report) return;
    const root = this.shadowRoot;
    const messages = this.#messages;
    const sending = report.status === 'reportSending';
    const preview = root.querySelector('#report-text');
    if (preview.value !== (report.text ?? '')) preview.value = report.text ?? '';
    const reference = root.querySelector('#report-reference');
    if (reference.value !== (report.reference ?? '')) reference.value = report.reference ?? '';
    root.querySelector('#report-preview').hidden = !report.text;
    root.querySelector('#report-result').hidden = !report.reference;
    const status = root.querySelector('#report-status');
    const copyStatus = root.querySelector('#report-copy-status');
    const statusText = messages[report.status] ?? '';
    const copyText = messages[report.copyStatus] ?? '';
    if (status.textContent !== statusText) status.textContent = statusText;
    if (copyStatus.textContent !== copyText) copyStatus.textContent = copyText;
    root.querySelector('#close-report').disabled = sending;
    root.querySelector('#send-report').disabled = sending || !report.token;
    root.querySelector('#send-report').hidden = Boolean(report.reference);
  }

  #render() {
    const root = this.shadowRoot;
    const language = this.#hass?.language;
    if (this.isConnected) this.setAttribute?.('lang', frontendLocale(language));
    const messages = this.#messages;
    for (const node of root.querySelectorAll('[data-message]')) node.textContent = messages[node.dataset.message];
    for (const [id, key] of [['menu', 'menu'], ['overflow', 'more'], ['settings', 'integrationSettings'], ['github', 'community'], ['feedback', 'feedback'], ['device', 'device'], ['add', 'addPanel']]) {
      root.querySelector(`#${id}`).setAttribute('aria-label', messages[key]);
      root.querySelector(`#${id}`).setAttribute('title', messages[key]);
    }
    root.querySelector('#frame').setAttribute('title', messages.frameTitle);
    root.querySelector('#version').textContent = versionText(this.#panel?.config, language);
    const select = root.querySelector('#panels');
    const panels = this.#admin() ? this.#panels ?? [] : [];
    this.#showFeedback(panels);
    const signature = JSON.stringify([panels.map(({ entry_id, title, state, reason }) => [entry_id, title, state, reason]), frontendLocale(language)]);
    if (signature !== this.#signature) {
      this.#signature = signature;
      select.replaceChildren();
      // All panels comes first and apart: the panels follow under their own heading.
      const allMessages = frontendMessages('allPanels', language);
      root.querySelector('#empty-backups').textContent = allMessages.tabBackups;
      const all = document.createElement('option');
      all.value = ALL;
      all.textContent = allMessages.allPanels;
      const group = document.createElement('optgroup');
      group.setAttribute('label', allMessages.panelsGroup);
      select.append(all);
      select.append(group);
      for (const panel of panels) {
        const option = document.createElement('option');
        option.value = panel.entry_id;
        // Reachable is the expected, silent case; only a problem state earns a suffix.
        option.textContent = panel.state === 'reachable' ? panel.title : panel.state === 'restarting'
          ? `${panel.title} · ${formatFrontendMessage(this.#messages.restarting, { reason: frontendMessages('sidebarReason', language)[panel.reason] })}`
          : `${panel.title} (${this.#messages[panel.state]})`;
        group.append(option);
      }
    }
    select.value = this.#selected ?? '';
    root.querySelector('#picker').hidden = panels.length === 0;
    const panel = panels.find(row => row.entry_id === this.#selected);
    root.querySelector('#feedback').hidden = !this.#admin();
    this.#feedback.update(panel ?? (panels.length === 1 ? panels[0] : null), panels.length > 1);
    const device = root.querySelector('#device');
    device.hidden = !panel?.device_id;
    if (panel?.device_id) device.setAttribute('href', `/config/devices/device/${encodeURIComponent(panel.device_id)}`);
    const session = this.#session;
    const frame = root.querySelector('#frame');
    const emptyBackups = this.#listState === 'empty' && this.#allTab === 'backups' && this.#selected === ALL;
    let key = '';
    let opening = false;
    if (!this.#admin()) key = 'admin';
    else if (this.#listState === 'loading') opening = true;
    else if (this.#listState !== 'ready' && !emptyBackups) key = this.#listState;
    else if (this.#selected === ALL) key = ALL;
    else if (session?.state === 'closed' && session.entryId === panel?.entry_id) key = 'closed';
    else if (panel?.state === 'restarting') key = 'restarting';
    else if (panel?.state === 'unreachable') key = 'unreachableBody';
    else if (panel?.state === 'not_loaded') key = 'notLoadedBody';
    else if (session?.state === 'failed') key = session.code === 'not_loaded' ? 'notLoadedBody' : 'failed';
    else if (frame.dataset.ready !== 'true') opening = true;
    const showAll = key === ALL;
    if (showAll) {
      this.#allPanels.show(this.#allTab);
      key = '';
    } else this.#allPanels.hide();
    root.querySelector('#empty-backups').hidden = key !== 'empty';
    const status = root.querySelector('#status');
    status.textContent = key === 'restarting' ? formatFrontendMessage(this.#messages.restarting, { reason: frontendMessages('sidebarReason', language)[panel.reason] }) : key ? this.#messages[key] : '';
    const failure = ['unreachableBody', 'notLoadedBody', 'failed', 'closed'].includes(key);
    root.querySelector('#failure').hidden = !failure;
    const showEvidence = key === 'unreachableBody' || key === 'closed' ||
      (key === 'failed' && session?.code === 'panel_unavailable');
    this.#showConnectionDetails(showEvidence ? panel?.connection : undefined, messages, language);
    root.querySelector('#open-report').hidden = !showEvidence || !panel;
    if (this.#report && this.#report.entryId !== panel?.entry_id) this.#closeReport();
    this.#renderReport();

    root.querySelector('#failure-status').textContent = failure ? status.textContent : '';
    root.querySelector('#next-step').textContent = failure ? this.#messages[{ unreachableBody: 'unreachableNext', notLoadedBody: 'notLoadedNext', failed: 'failedNext', closed: 'closedNext' }[key]] : '';
    root.querySelector('#failure-pill').textContent = failure ? this.#messages[{ unreachableBody: 'pillUnreachable', notLoadedBody: 'pillNotLoaded', failed: 'pillRetrying', closed: 'pillClosed' }[key]] : '';
    status.hidden = !key || failure || key === 'restarting';
    const loading = root.querySelector('#loading');
    const restarting = key === 'restarting';
    loading.hidden = !opening && !restarting;
    const loadingText = root.querySelector('#loading-text');
    loadingText.hidden = !panel;
    if (opening || restarting) loadingText.textContent = restarting ? status.textContent : panel ? openingText(panel.title, language) : '';
    root.querySelector('#loading-hint').textContent = panel && (opening || restarting) ? messages.restartingNext : messages.loadingHint;
    root.querySelector('#loading-pill').textContent = restarting ? frontendMessages('sidebarReason', language)[panel.reason] : messages.pillOpening;
    frame.hidden = showAll || Boolean(key) || opening || frame.dataset.ready !== 'true';
  }
}

if (!customElements.get('panel-assistant-sidebar')) customElements.define('panel-assistant-sidebar', PanelAssistantSidebar);
