import { ProfilesLibrary, PROFILES_CSS, PROFILES_MARKUP } from './profiles-library.mjs';
import { frontendMessages } from './frontend-localization.mjs';
import { EntityFilter, ENTITY_FILTER_CSS, ENTITY_FILTER_MARKUP } from './entity-filter.mjs';
import { PanelBackups, BACKUPS_CSS, BACKUPS_MARKUP } from './panel-backups.mjs';
import { PanelOverview, OVERVIEW_CSS, OVERVIEW_MARKUP } from './overview.mjs';
import { alignCardColumns } from './card-column-alignment.mjs';
import { setAttr, setHidden, setText } from './dom-update.mjs';
import { tabBar } from './tab-bar.mjs';
import { APP_TEXT_BASE } from './page-base.mjs';
import { GesturesCard, GESTURES_CSS, GESTURES_MARKUP, GESTURE_HELP_MARKUP, GESTURES_TEXT } from './gestures-card.mjs';
import { VoiceCard, VOICE_CSS, VOICE_MARKUP, VOICE_TEXT } from './voice-card.mjs';
import { SearchCard, SEARCH_MARKUP, SEARCH_TEXT } from './search-card.mjs';
import { LogsView, LOGS_CSS, LOGS_MARKUP, LOGS_TEXT } from './logs-view.mjs';
import { LoggingCard, LOGGING_HELP_MARKUP, LOGGING_MARKUP, LOGGING_TEXT } from './logging-card.mjs';
import { ASSIST_GROUP, BEHAVIOUR_GROUP, BLUETOOTH_GROUP, CentralCard, RENDERER_GROUP, SYSTEM_GROUP } from './central-card.mjs';
import { PanelUpdatesRow } from './panel-updates-row.mjs';
import { PROFILE_PARTS_CSS } from './profile-styles.mjs';
// "All panels" in the sidebar's panel picker: Panel Assistant's own page for what applies to every
// panel, with the same tab bar as a panel's pages: the app's .topbar component, sticky in #all, collapsing
// to the same menu button when the tabs do not fit one line (tab-bar.mjs). The tabs cover an overview card per
// panel (the default), shared settings, entity-filter proposals, panel backups and logs received over report_log.
// Panel text is only ever assigned as text, never markup.

export const ALL = 'all';
export const ALL_TABS = Object.freeze(['overview', 'settings', 'entities', 'profiles', 'backups', 'logs']);
export const DEFAULT_ALL_TAB = 'overview';

export const allTabPath = tab => `/panel-assistant/${ALL}/${tab}`;

// The page starts from the app document's text base, not from what Home Assistant's document passes in.
// Keep isolation:isolate on .all. It keeps the tab bar's z-index below the header's menus, and it keeps the Settings
// cards visible in WebKit. In a CSS column wall WebKit paints positioned boxes of the second and later columns too low
// in their stacking context, below even z-index -1, where Home Assistant draws an opaque backdrop behind every page.
// card-column-alignment.mjs positions whole cards, so without a stacking context here they keep their boxes and are not
// seen. tests/browser/settings-cards-painted.mjs checks it.
export const ALL_PANELS_CSS = `${PROFILE_PARTS_CSS}  .all{isolation:isolate;flex:1;min-height:0;overflow:auto;box-sizing:border-box;padding:0 max(clamp(8px,50vw - 409px,20px),calc(50% - 930px)) clamp(8px,50% - 409px,20px);background:var(--bg);color:var(--text);font-family:system-ui,-apple-system,sans-serif;${APP_TEXT_BASE}}
  /* The app's page padding above the bar is outside its scroller, so the stuck bar meets the frame's top edge;
     here the bar carries it as a margin for the same reason (a sticky bar stops at the scroller's padding). */
  .all>.topbar{margin-top:clamp(8px,50% - 409px,20px)}
  ${LOGS_CSS}
  .all button{min-width:0;min-height:0}
  .all select{min-height:0;flex:initial}

  ${PROFILES_CSS}
  ${BACKUPS_CSS}
  ${ENTITY_FILTER_CSS}
  /* The Configure page's Descriptions switch and its rule, from the app's info.css (not yet in a shared
     component region): with it off, each row's .fsum description is hidden. */
  .all .cfg-tools{display:flex;flex-wrap:wrap;gap:10px 14px;align-items:center;margin:0 0 14px}
  .all .cfg-desc-switch{display:inline-flex;flex-direction:row;white-space:nowrap;margin:0;align-items:center;gap:8px;font-size:.88rem;color:var(--text);cursor:pointer}
  .all .cfg-desc-switch input{position:absolute;opacity:0;width:0;height:0;margin:0}
  .all .cfg-nosum .fsum{display:none}
  ${GESTURES_CSS}
  .all .cfg-row-message .pill{margin-right:6px;vertical-align:baseline}
  .all .linkbtn{font:inherit;color:var(--accent2);background:none;border:0;padding:0;cursor:pointer;text-decoration:underline;text-underline-offset:2px}
  ${VOICE_CSS}
  /* A card with an Advanced part, shown by the page's Advanced view or by the card's own reveal link (the app's
     .cfg-more), and the status lines a central card ends on. */
  .all .vcard:not(.show-adv) .adv{display:none!important}
  .all .vcard.show-adv .basic-only{display:none!important}
  .all .cfg-more[hidden]{display:none}
  .all .cfg-more{display:block;width:100%;margin:8px 0 0;padding:8px 0 0;border:0;border-top:1px solid var(--config-divider);background:none;color:var(--accent2);font:inherit;font-size:.8rem;text-align:left;cursor:pointer}
  .all .vw-status{margin:4px 0 0;padding:9px 0 0;border-top:1px solid var(--config-divider);font-size:13.5px;color:var(--text-soft);display:flex;flex-direction:column;gap:3px}
  .all .vw-status .ok{color:var(--fg-ok)}
  .all .vw-status .warn{color:var(--fg-warn)}
  /* Central settings cards, System and Built-in renderer (the approved card designs, draft 1 of each): a note
     under a setting, and the panels that differ in the Gestures card's status lines. */
  .all .rc-note{display:block;color:var(--text-soft);font-size:.8rem;margin-top:2px}
  .all .rc-differs{display:contents}
  .all .rc .fctl input[type=number]{width:6em;min-width:0;flex:none}
${OVERVIEW_CSS}`;

// Fixed markup only; every id is looked up once by the controller below.
export const ALL_PANELS_MARKUP = `<section id="all" class="all" hidden>
  <div class="topbar" id="all-topbar"><button id="all-menu" class="navburger pbtn"></button><div class="nav" id="all-tabs"><a id="tab-overview"></a><a id="tab-settings"></a><a id="tab-entities"></a><a id="tab-profiles"></a><a id="tab-backups"></a><a id="tab-logs"></a></div></div>
  ${OVERVIEW_MARKUP}
  <div id="all-settings" hidden>
    <div class="cfg-tools"><label class="cfg-desc-switch" for="all-desc"><input id="all-desc" type="checkbox"><span class="toggle"></span><span id="label-all-desc"></span></label></div>
    <div id="all-settings-cards" class="cards">
    <!-- First, as in its approved design. -->
    <section class="card vcard rc" id="system-card" hidden><h2 id="system-card-title"></h2>
      <div class="frow" id="system-row-ui_language"><div class="flabel"><span><label for="system-language" id="label-system-language"></label></span><small id="desc-system-language" class="fsum"></small><small id="system-language-note" class="rc-note"></small><div id="system-differs-ui_language" class="rc-differs"></div></div><div class="fctl"><select id="system-language"></select></div></div>
      <div class="frow frow-compact" id="system-row-auto_update" hidden><div class="flabel"><span><label for="system-updates" id="label-system-updates"></label></span><small id="desc-system-updates" class="fsum"></small><small id="system-updates-result" class="rc-note" role="status" aria-live="polite" hidden></small></div><label class="fctl"><input id="system-updates" type="checkbox"><span class="toggle"></span></label></div>
      <div id="behaviour-card" hidden>
        <div class="frow frow-compact" id="behaviour-row-dark_mode"><div class="flabel"><span><label for="behaviour-dark" id="label-behaviour-dark"></label></span><small id="desc-behaviour-dark" class="fsum"></small><small id="behaviour-dark-note" class="rc-note" hidden></small><div id="behaviour-differs-dark_mode" class="rc-differs"></div></div><label class="fctl"><input id="behaviour-dark" type="checkbox"><span class="toggle"></span></label></div>
        <div class="frow frow-compact" id="behaviour-row-touch_sound"><div class="flabel"><span><label for="behaviour-touch" id="label-behaviour-touch"></label></span><small id="desc-behaviour-touch" class="fsum"></small><small id="behaviour-touch-note" class="rc-note" hidden></small><div id="behaviour-differs-touch_sound" class="rc-differs"></div></div><label class="fctl"><input id="behaviour-touch" type="checkbox"><span class="toggle"></span></label></div>
        <div class="frow frow-compact adv" id="behaviour-row-silence_boot_chime"><div class="flabel"><span><label for="behaviour-chime"><span><span id="label-behaviour-chime"></span><span class="flabel-tail"><span id="tail-behaviour-chime"></span><span class="adv-mark" id="mark-behaviour-chime" role="img"></span></span></span></label></span><small id="desc-behaviour-chime" class="fsum"></small><small id="behaviour-chime-note" class="rc-note" hidden></small><div id="behaviour-differs-silence_boot_chime" class="rc-differs"></div></div><label class="fctl"><input id="behaviour-chime" type="checkbox"><span class="toggle"></span></label></div>
        <div class="frow frow-compact adv" id="behaviour-row-kiosk_lock"><div class="flabel"><span><label for="behaviour-kiosk"><span><span id="label-behaviour-kiosk"></span><span class="flabel-tail"><span id="tail-behaviour-kiosk"></span><span class="adv-mark" id="mark-behaviour-kiosk" role="img"></span></span></span></label></span><small id="desc-behaviour-kiosk" class="fsum"></small><small id="behaviour-kiosk-note" class="rc-note" hidden></small><div id="behaviour-differs-kiosk_lock" class="rc-differs"></div></div><label class="fctl"><input id="behaviour-kiosk" type="checkbox"><span class="toggle"></span></label></div>
        <div id="row-behaviour-result" class="frow" hidden><p id="behaviour-result" class="flabel muted" role="status" aria-live="polite"></p></div>
        <p id="behaviour-status" class="vw-status" role="status" aria-live="polite" hidden><span id="behaviour-pending"></span><span id="behaviour-older"></span></p>
      </div>
      <div class="frow frow-compact adv" id="system-row-notifications_enabled"><div class="flabel"><span><label for="system-notifications"><span><span id="label-system-notifications"></span><span class="flabel-tail"><span id="tail-system-notifications"></span><span class="adv-mark" id="mark-system-notifications" role="img"></span></span></span></label></span><small id="desc-system-notifications" class="fsum"></small><div id="system-differs-notifications_enabled" class="rc-differs"></div></div><label class="fctl"><input id="system-notifications" type="checkbox"><span class="toggle"></span></label></div>
      <div class="frow frow-compact adv" id="system-row-dashboard_network_warning"><div class="flabel"><span><label for="system-warning"><span><span id="label-system-warning"></span><span class="flabel-tail"><span id="tail-system-warning"></span><span class="adv-mark" id="mark-system-warning" role="img"></span></span></span></label></span><small id="desc-system-warning" class="fsum"></small><div id="system-differs-dashboard_network_warning" class="rc-differs"></div></div><label class="fctl"><input id="system-warning" type="checkbox"><span class="toggle"></span></label></div>
      <div class="frow frow-compact adv" id="system-row-adb_keep_off"><div class="flabel"><span><label for="system-adb"><span><span id="label-system-adb"></span><span class="flabel-tail"><span id="tail-system-adb"></span><span class="adv-mark" id="mark-system-adb" role="img"></span></span></span></label></span><small id="desc-system-adb" class="fsum"></small><small id="system-adb-note" class="rc-note"></small><div id="system-differs-adb_keep_off" class="rc-differs"></div></div><label class="fctl"><input id="system-adb" type="checkbox"><span class="toggle"></span></label></div>
      <div id="row-system-result" class="frow" hidden><p id="system-result" class="flabel muted" role="status" aria-live="polite"></p></div>
      <p id="system-status" class="vw-status" role="status" aria-live="polite"><span id="system-following" class="ok"></span><span id="system-own"></span><span id="system-pending"></span><span id="system-older"></span></p>
      <button class="cfg-more" id="system-more" type="button" aria-expanded="false"></button>
    </section>
    <!-- Before the log card: after it, WebKit's column balancing set it 18px lower than the log card. -->
    ${SEARCH_MARKUP}
    ${VOICE_MARKUP}
    ${GESTURES_MARKUP}
    <section class="card vcard rc" id="renderer-card" hidden><h2 id="renderer-card-title"></h2>
      <div class="frow" id="renderer-row-dashboard_theme"><div class="flabel"><span><label for="renderer-theme" id="label-renderer-theme"></label></span><small id="desc-renderer-theme" class="fsum"></small><small id="renderer-ambient-note" class="rc-note" hidden></small><div id="renderer-differs-dashboard_theme" class="rc-differs"></div></div><div class="fctl"><select id="renderer-theme"></select></div></div>
      <div class="frow" id="renderer-row-dashboard_idle_return_min"><div class="flabel"><span><label for="renderer-idle" id="label-renderer-idle"></label></span><small id="desc-renderer-idle" class="fsum"></small><div id="renderer-differs-dashboard_idle_return_min" class="rc-differs"></div></div><div class="fctl"><input id="renderer-idle" type="number" min="0" max="1440" step="1"></div></div>
      <div class="frow frow-compact adv" id="renderer-row-dashboard_fullscreen"><div class="flabel"><span><label for="renderer-bars"><span><span id="label-renderer-bars"></span><span class="flabel-tail"><span id="tail-renderer-bars"></span><span class="adv-mark" id="mark-renderer-bars" role="img"></span></span></span></label></span><small id="desc-renderer-bars" class="fsum"></small><small id="renderer-bars-note" class="rc-note" hidden></small><div id="renderer-differs-dashboard_fullscreen" class="rc-differs"></div></div><label class="fctl"><input id="renderer-bars" type="checkbox"><span class="toggle"></span></label></div>
      <div class="frow frow-compact adv" id="renderer-row-dashboard_native_kiosk"><div class="flabel"><span><label for="renderer-nav"><span><span id="label-renderer-nav"></span><span class="flabel-tail"><span id="tail-renderer-nav"></span><span class="adv-mark" id="mark-renderer-nav" role="img"></span></span></span></label></span><small id="desc-renderer-nav" class="fsum"></small><div id="renderer-differs-dashboard_native_kiosk" class="rc-differs"></div></div><label class="fctl"><input id="renderer-nav" type="checkbox"><span class="toggle"></span></label></div>
      <div id="row-renderer-result" class="frow" hidden><p id="renderer-result" class="flabel muted" role="status" aria-live="polite"></p></div>
      <p id="renderer-status" class="vw-status" role="status" aria-live="polite"><span id="renderer-following" class="ok"></span><span id="renderer-pending"></span><span id="renderer-older"></span></p>
      <button class="cfg-more" id="renderer-more" type="button" aria-expanded="false"></button>
    </section>
    <section class="card vcard rc" id="bluetooth-card" hidden><h2 id="bluetooth-card-title"></h2>
      <div class="frow frow-compact" id="bluetooth-row-bluetooth_proxy"><div class="flabel"><span><label for="bluetooth-proxy" id="label-bluetooth-proxy"></label></span><small id="desc-bluetooth-proxy" class="fsum"></small><small id="bluetooth-capable-note" class="rc-note"></small><div id="bluetooth-waiting" class="rc-differs"></div><div id="bluetooth-differs-bluetooth_proxy" class="rc-differs"></div></div><label class="fctl"><input id="bluetooth-proxy" type="checkbox"><span class="toggle"></span></label></div>
      <div id="row-bluetooth-result" class="frow" hidden><p id="bluetooth-result" class="flabel muted" role="status" aria-live="polite"></p></div>
      <p id="bluetooth-status" class="vw-status" role="status" aria-live="polite"><span id="bluetooth-following" class="ok"></span><span id="bluetooth-pending"></span><span id="bluetooth-older"></span></p>
      <button class="cfg-more" id="bluetooth-more" type="button" aria-expanded="false" hidden></button>
    </section>
    ${LOGGING_MARKUP}
    </div>
    ${LOGGING_HELP_MARKUP}
    ${GESTURE_HELP_MARKUP}
  </div>
  ${PROFILES_MARKUP}
  ${BACKUPS_MARKUP}
  ${LOGS_MARKUP}
  ${ENTITY_FILTER_MARKUP}
</section>`;

const TEXT = {
  'tab-overview': 'tabOverview', 'tab-settings': 'tabSettings', 'tab-entities': 'tabEntities', 'tab-profiles': 'tabProfiles', 'tab-backups': 'tabBackups', 'tab-logs': 'tabLogs',
  ...SEARCH_TEXT, 'label-all-desc': 'descriptions', ...GESTURES_TEXT,
  ...VOICE_TEXT, ...LOGGING_TEXT, ...LOGS_TEXT,
  'renderer-card-title': 'rendererCard', 'label-renderer-theme': 'rendererTheme', 'desc-renderer-theme': 'rendererThemeDesc',
  'label-renderer-idle': 'rendererIdle', 'desc-renderer-idle': 'rendererIdleDesc',
  'desc-renderer-bars': 'rendererBarsDesc', 'desc-renderer-nav': 'rendererNavDesc',
  'system-card-title': 'systemCard', 'label-system-language': 'systemLanguage', 'desc-system-language': 'systemLanguageDesc',
  'system-language-note': 'systemLanguageNote', 'desc-system-notifications': 'systemNotificationsDesc',
  'desc-system-warning': 'systemWarningDesc', 'desc-system-adb': 'systemAdbDesc',
  'label-system-updates': 'systemUpdates', 'desc-system-updates': 'systemUpdatesDesc',
  'label-behaviour-dark': 'behaviourDark', 'desc-behaviour-dark': 'behaviourDarkDesc',
  'label-behaviour-touch': 'behaviourTouch', 'desc-behaviour-touch': 'behaviourTouchDesc',
  'desc-behaviour-chime': 'behaviourChimeDesc', 'desc-behaviour-kiosk': 'behaviourKioskDesc',
  'bluetooth-card-title': 'bluetoothCard', 'label-bluetooth-proxy': 'bluetoothProxy', 'desc-bluetooth-proxy': 'bluetoothProxyDesc',
};

export class AllPanels {
  #profiles; #root; #host; #tab = DEFAULT_ALL_TAB; #active = false; #settingsShown = false; #overview;
  #logs;
  #entityFilter; #backups; #roster = null;
  // The tab bar's collapse, fitted when it is shown and when its labels or the window width change, never on a refresh.
  #bar; #fitted = null;
  // The Settings cards with a module each, and the panel list that last asked which panels differ from the
  // central settings.
  #gestures; #voice; #search; #logging; #settingsRoster = null;
  // The central settings cards: System, Built-in renderer and Bluetooth; the Assist sounds are rows of the Voice card
  // and the behaviour settings rows of the System card.
  #system; #renderer; #bluetooth; #assist; #behaviour; #updates;
  #$ = id => this.#root.querySelector(`#${id}`);

  // host: hass(), choose(tab), the sidebar's route change for a tab, and openPanel(entryId), which opens
  // one panel's own pages.
  constructor(root, host) {
    this.#root = root;
    this.#host = host;
    this.#overview = new PanelOverview(root, { hass: () => host.hass(), openPanel: entryId => host.openPanel(entryId) });
    this.#entityFilter = new EntityFilter(root, host);
    this.#profiles = new ProfilesLibrary(root,host);
    this.#backups = new PanelBackups(root, host);
    // Every card wall in the view (Settings) keeps its columns on one top edge as its cards change.
    for (const wall of root.querySelectorAll?.('.cards') ?? []) alignCardColumns(wall);
    for (const tab of ALL_TABS) {
      const link = this.#$(`tab-${tab}`);
      link.setAttribute('href', allTabPath(tab));
      link.addEventListener('click', event => this.#follow(event, tab));
    }
    this.#bar = tabBar({ bar: this.#$('all-topbar'), nav: this.#$('all-tabs'), burger: this.#$('all-menu'), doc: document });
    let resized;
    window.addEventListener('resize', () => { clearTimeout(resized); resized = setTimeout(() => { if (this.#active) this.#bar.fit(); }, 120); });
    const settingsLink = this.#$('logs-note-link');
    settingsLink.setAttribute('href', allTabPath('settings'));
    settingsLink.addEventListener('click', event => this.#follow(event, 'settings'));
    const central = {
      hass: () => host.hass(), advanced: () => host.advanced?.() === true, active: () => this.#active, render: () => this.render(),
    };
    this.#search = new SearchCard(root, central);
    this.#voice = new VoiceCard(root, central);
    this.#gestures = new GesturesCard(root, central);
    this.#behaviour = new CentralCard(root, central, BEHAVIOUR_GROUP);
    this.#system = new CentralCard(root, central, SYSTEM_GROUP, [this.#behaviour]);
    this.#renderer = new CentralCard(root, central, RENDERER_GROUP);
    this.#bluetooth = new CentralCard(root, central, BLUETOOTH_GROUP);
    this.#assist = new CentralCard(root, central, ASSIST_GROUP);
    this.#updates = new PanelUpdatesRow(root, central);
    this.#logging = new LoggingCard(root, central);
    this.#logs = new LogsView(root, central);
    // The Configure page's Descriptions switch: one stored choice for both pages.
    const descriptions = this.#$('all-desc');
    descriptions.checked = host.descriptions?.() !== false;
    descriptions.addEventListener('change', () => {
      host.setDescriptions?.(descriptions.checked === true);
      this.render();
    });
  }

  get #messages() { return frontendMessages('allPanels', this.#host.hass()?.language); }

  // A link to one panel's logs.
  choosePanel(entryId) {
    this.#logs.choosePanel(entryId);
    if (this.#active) this.#loadPolicy();
  }
  localized() { this.#overview.localized(); }

  #follow(event, tab) {
    if (event?.defaultPrevented || event?.button > 0 || event?.metaKey || event?.ctrlKey || event?.shiftKey || event?.altKey) return;
    event?.preventDefault?.();
    this.#host.choose(tab);
  }

  // The sidebar shows All panels at `tab`; a hidden view holds no subscription.
  show(tab) {
    const previous = this.#tab;
    this.#tab = ALL_TABS.includes(tab) ? tab : DEFAULT_ALL_TAB;
    const opening = !this.#active;
    this.#active = true;
    // The Configure page may have changed the shared Descriptions choice meanwhile.
    this.#$('all-desc').checked = this.#host.descriptions?.() !== false;
    // Settings and Logs read when they are opened: while another tab was shown, nothing kept them
    // current. Profiles, Entity filter and Backups read on their own opening.
    if ((opening || previous !== this.#tab) && (this.#tab === 'settings' || this.#tab === 'logs')) this.load();
    this.#logs.sync(this.#active && this.#tab === 'logs');
    this.render();
  }

  hide() {
    this.#active = false;
    this.#fitted = null;
    this.#entityFilter.hide();
    this.#profiles.hide();
    this.#backups.hide();
    this.#overview.hide();
    this.#logs.sync(false);
    this.render();
  }

  // The WebSocket came back: a subscription made with resubscribe:false is gone and its
  // unsubscribe must not be called, because command ids restart per socket.
  reconnected() {
    this.#logs.lost();
    this.#entityFilter.reconnected();
    this.#overview.reconnected();
    this.#logs.sync(this.#active && this.#tab === 'logs');
    if (this.#active) this.load();
  }

  // What the shown tab needs, read when it opens and after a reconnect. Afterwards it is read again
  // only when Home Assistant says it changed (panels() and changed()), never on a timer.
  async load() {
    if (!this.#active || !this.#host.hass()?.callWS) return;
    if (this.#tab === 'profiles') { await this.#profiles.load(); return; }
    if (this.#tab === 'backups') { await this.#backups.load(); return; }
    // The search switch and the gestures are shown, and so asked for, on the Settings tab alone. The
    // gestures ask the connected panels which differ, so nothing else waits for them.
    if (this.#tab === 'settings') {
      this.#gestures.load();
      this.#voice.load();
      this.#system.load();
      this.#updates.load();
      this.#renderer.load();
      this.#bluetooth.load();
      this.#assist.load();
      this.#behaviour.load();
      await this.#search.load();
    }
    await this.#loadPolicy();
  }

  // The panel list Home Assistant pushed. Panel sessions decide which panels can send logs and
  // their saved destinations, and which panels the Profiles tab can read.
  panels(rows) {
    this.#profiles.panels(rows);
    // A panel connecting, leaving or renamed changes which panels can say they differ, and the names they
    // are listed by. A panel that answers polls is reachable before its session opens, and only the session says.
    // The list is remembered while the tab is closed too: the list that opens the tab arrives first, and opening the tab has just asked, so only a later change reads again.
    const connected = JSON.stringify((Array.isArray(rows) ? rows : []).map(row => [row?.entry_id, row?.state, row?.title, row?.connection?.live_session]));
    const moved = this.#settingsRoster !== null && connected !== this.#settingsRoster;
    this.#settingsRoster = connected;
    if (!this.#active) return;
    // A panel added, renamed or removed changes the Backups list (a removed panel's backups stay, marked removed).
    const roster = JSON.stringify((Array.isArray(rows) ? rows : []).map(row => [row?.entry_id, row?.title]));
    // The first list only seeds the comparison: opening the tab has just read the backups.
    if (roster !== this.#roster) { const first = this.#roster === null; this.#roster = roster; if (!first && this.#tab === 'backups') this.#backups.load(); }
    if (this.#tab === 'settings' || this.#tab === 'logs') this.#loadPolicy();
    if (this.#tab === 'settings' && moved) { this.#gestures.load(); this.#voice.load(); this.#system.load(); this.#updates.load(); this.#renderer.load(); this.#bluetooth.load(); this.#assist.load(); this.#behaviour.load(); }
  }

  // Home Assistant says what one tab shows has changed: `logs` (the fleet log policy), `search`
  // (the known-panel search switch), `gestures` (the fleet gesture map) or `profiles` (the profile library).
  changed(topic) {
    if (!this.#active) return;
    if (topic === 'logs' && (this.#tab === 'settings' || this.#tab === 'logs')) this.#loadPolicy();
    else if (topic === 'search' && this.#tab === 'settings') this.#search.load();
    else if (topic === 'gestures' && this.#tab === 'settings') this.#gestures.load();
    else if (topic === 'voice' && this.#tab === 'settings') this.#voice.load();
    else if (topic === 'renderer' && this.#tab === 'settings') this.#renderer.load();
    else if (topic === 'bluetooth' && this.#tab === 'settings') this.#bluetooth.load();
    else if (topic === 'assist' && this.#tab === 'settings') this.#assist.load();
    else if (topic === 'behaviour' && this.#tab === 'settings') this.#behaviour.load();
    else if (topic === 'system' && this.#tab === 'settings') { this.#system.load(); this.#updates.load(); }
    else if (topic === 'profiles' && this.#tab === 'profiles') this.#profiles.changed();
    else if (topic === 'backups' && this.#tab === 'backups') this.#backups.load();
  }

  // The log policy, which the Logs tab reads too: which panels can send, and whether anything is sent.
  #loadPolicy() { return this.#logging.load(this.#logs.rosterAsked()); }

  // Writes only what differs: a pushed change often leaves most of the page as it was.
  render() {
    const root = this.#root;
    const messages = this.#messages;
    setHidden(root.querySelector('#all'), !this.#active);
    for (const [id, key] of Object.entries(TEXT)) setText(this.#$(id), messages[key]);
    this.#logging.labels(messages);
    setAttr(this.#$('all-menu'), 'aria-label', messages.menu);
    setText(this.#$('all-menu'), '☰');
    for (const tab of ALL_TABS) {
      const link = this.#$(`tab-${tab}`);
      setAttr(link, 'class', tab === this.#tab ? 'active' : null);
      setAttr(link, 'aria-current', tab === this.#tab ? 'page' : null);
    }
    const labels = ALL_TABS.map(tab => messages[TEXT[`tab-${tab}`]]).join('\n');
    if (this.#active && labels !== this.#fitted && this.#bar.fit()) this.#fitted = labels;
    setHidden(this.#$('all-settings'), this.#tab !== 'settings');
    setHidden(this.#$('all-logs'), this.#tab !== 'logs');
    // A finished message goes when the owner leaves Settings; one that comes while they are away waits for them.
    const settings = this.#active && this.#tab === 'settings';
    if (this.#settingsShown && !settings) for (const card of [this.#logging, this.#gestures, this.#voice, this.#system, this.#behaviour, this.#updates, this.#renderer, this.#bluetooth, this.#assist, this.#search]) card.left();
    this.#settingsShown = settings;
    if (this.#active && this.#tab === 'entities') this.#entityFilter.show();
    else this.#entityFilter.hide();
    if (this.#active && this.#tab === 'profiles') this.#profiles.show(); else this.#profiles.hide();
    if (this.#active && this.#tab === 'backups') this.#backups.show(); else this.#backups.hide();
    if (this.#active && this.#tab === 'overview') this.#overview.show(); else this.#overview.hide();
    if (!this.#active) return;
    setAttr(this.#$('all-settings-cards'), 'class', this.#$('all-desc').checked === false ? 'cards cfg-nosum' : 'cards');
    this.#logging.render(messages);
    this.#gestures.render(messages);
    this.#voice.render(messages);
    this.#system.render(messages);
    this.#behaviour.render(messages);
    this.#updates.render(messages);
    this.#renderer.render(messages);
    this.#bluetooth.render(messages);
    this.#assist.render(messages);
    this.#search.render(messages);
    this.#logs.render(messages, this.#logging.view);
  }
}
