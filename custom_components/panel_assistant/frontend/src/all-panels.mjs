import { ProfilesLibrary, PROFILES_MARKUP } from './profiles-library.mjs';
import { frontendMessages, formatFrontendMessage } from './frontend-localization.mjs';
import { EntityFilter, ENTITY_FILTER_MARKUP } from './entity-filter.mjs';
import { PanelBackups, BACKUPS_MARKUP } from './panel-backups.mjs';
import { PanelOverview, OVERVIEW_CSS, OVERVIEW_MARKUP } from './overview.mjs';
import { alignCardColumns } from './card-column-alignment.mjs';
import { keyedRows, setAttr, setHidden, setText } from './dom-update.mjs';
import { tabBar } from './tab-bar.mjs';
import { APP_TEXT_BASE } from './page-base.mjs';
import { GesturesCard, GESTURES_CSS, GESTURES_MARKUP, GESTURE_HELP_MARKUP, GESTURES_TEXT } from './gestures-card.mjs';
import { VoiceCard, VOICE_CSS, VOICE_MARKUP, VOICE_TEXT } from './voice-card.mjs';
import { SearchCard, SEARCH_MARKUP, SEARCH_TEXT } from './search-card.mjs';
import { fill, showHelp } from './dom-build.mjs';
import { CentralCard, RENDERER_GROUP, SYSTEM_GROUP } from './central-card.mjs';
import { PanelUpdatesRow } from './panel-updates-row.mjs';
// "All panels" in the sidebar's panel picker: Panel Assistant's own page for what applies to every
// panel, with the same tab bar as a panel's pages: the app's .topbar component, sticky in #all, collapsing
// to the same menu button when the tabs do not fit one line (tab-bar.mjs). The tabs cover an overview card per
// panel (the default), shared settings, entity-filter proposals, panel backups and logs received over report_log.
// Panel text is only ever assigned as text, never markup.

export const ALL = 'all';
export const ALL_TABS = Object.freeze(['overview', 'settings', 'entities', 'profiles', 'backups', 'logs']);
export const DEFAULT_ALL_TAB = 'overview';
// Panel Assistant keeps at most 500 records a panel; the view keeps what a fleet of ten holds.
export const RECORD_CAP = 5000;
// Rows drawn at once after filtering, newest first.
export const ROW_LIMIT = 1000;
// Within this many pixels of the top, the newest line is in view and Follow resumes, as on the panel's own page.
const NEWEST_SLACK = 40;
const LEVELS = [2, 3, 4, 5, 6, 7];
const LETTERS = { 2: 'V', 3: 'D', 4: 'I', 5: 'W', 6: 'E', 7: 'F' };
const LEVEL_KEYS = { 2: 'levelVerbose', 3: 'levelDebug', 4: 'levelInfo', 5: 'levelWarning', 6: 'levelError', 7: 'levelFatal' };
const ENDPOINTS = new Set(['udp', 'tcp', 'http']);
const ERRORS = { log_host_required: 'errorHost', log_sink_unavailable: 'errorSaved', log_destination_invalid: 'errorInvalid' };
// The Built-in renderer card's four settings, in card order (central-card.mjs).
export const RENDERER_KEYS = Object.freeze([...RENDERER_GROUP.keys]);

export const allTabPath = tab => `/panel-assistant/${ALL}/${tab}`;

// The page starts from the app document's text base, not from what Home Assistant's document passes in.
export const ALL_PANELS_CSS = `
  .all{flex:1;min-height:0;overflow:auto;box-sizing:border-box;padding:0 max(clamp(8px,50vw - 409px,20px),calc(50% - 930px)) clamp(8px,50% - 409px,20px);background:var(--bg);color:var(--text);font-family:system-ui,-apple-system,sans-serif;${APP_TEXT_BASE}}
  /* The app's page padding above the bar is outside its scroller, so the stuck bar meets the frame's top edge;
     here the bar carries it as a margin for the same reason (a sticky bar stops at the scroller's padding). */
  .all>.topbar{margin-top:clamp(8px,50% - 409px,20px)}
  /* Follow holds the reading position itself, measured from the rows' offsets within the list. */
  .all .logview{position:relative;overflow-anchor:none}
  .all button{min-width:0;min-height:0}
  .all select{min-height:0;flex:initial}

  .all #all-profiles .note,.all #all-profiles pre{overflow-wrap:anywhere}
  /* Backups: a backup card reads well from about 300 px, so the wall uses narrower tracks than the shared
     400 px card grid and a laptop shows three across (four or five on a wide window). A grid, not a column
     wall: Safari's column balancing poured every card into the first column while the others stood empty,
     on and off as the cards changed (seen 2026-12-11), and a grid's track count follows only its width. */
  .all #pb-panels{grid-template-columns:repeat(auto-fill,minmax(min(300px,100%),1fr))}
  /* Findings: a set's explanation reads like the card's own notes, not the dimmer disclosure text. */
  .all .finding-set>p.note{color:var(--ok-dim);font-size:.82rem;line-height:normal}
  /* Check, Send, Panel tools and Recovery: one row of four when four fit, else two by two, else one column.
     Four fit from 1610 px: the Check card's panel menu and button need 389 px on one line (355 px measured in
     WebKit, plus 34 px of card padding and border), and four cards take three 18 px gaps. */
  .all #all-profiles{container:prtab/inline-size}
  .all .pr-steps{grid-template-columns:minmax(0,1fr)}
  @container prtab (min-width:618px){.all .pr-steps{grid-template-columns:repeat(2,minmax(0,1fr))}}
  @container prtab (min-width:1610px){.all .pr-steps{grid-template-columns:repeat(4,minmax(0,1fr))}}
  /* Profiles tab (2026-11 redesign): the order of work runs down the page. A numbered step sits before
     its card title; the four cards after the editor share rows as width allows and stack on a phone. */
  .all #all-profiles>.card,.all #all-profiles>.pr-warning{margin:0 0 18px}
  .all .pr-step::before{content:attr(data-step)}
  .all .pr-step{display:inline-grid;place-items:center;width:1.35em;height:1.35em;margin-right:6px;border-radius:50%;background:var(--primary);color:var(--primary-text);font-size:.78em;letter-spacing:0;vertical-align:.1em}
  .all .pr-warning{background:var(--setup-bg);color:var(--setup-fg);border-radius:10px;padding:10px 14px}
  .all .pr-quiet{color:var(--dim);font-size:.82rem;margin:4px 0}
  .all #pr-panels-section>summary .pill{font-weight:400;text-transform:none;letter-spacing:0}
  .all .pr-attention{color:var(--fg-warn);font-weight:600}
  /* A menu and the button beside it share the label's text baseline, not the row's centre line. */
  .all #all-profiles .frow-field>.fctl{align-items:baseline}
  /* Your panels: one grid per row, with the same column widths in every row so the menus line up. */
  .all .pr-prow{display:grid;grid-template-columns:minmax(9em,1fr) minmax(14em,1.6fr) 19em;gap:4px 16px;align-items:baseline;padding:10px 0;border-top:1px solid var(--config-divider)}
  .all .pr-prow-head{border-top:0;padding:0 0 4px;margin-top:10px;font-size:.75rem;color:var(--dim);text-transform:uppercase;letter-spacing:.04em}
  .all .pr-prow-head>:last-child,.all .pr-pstate{justify-self:end;text-align:right}
  .all .pr-pname{font-weight:600;min-width:0;overflow-wrap:anywhere}
  .all .pr-pname small{display:block;font-weight:400;color:var(--dim);font-size:.78rem}
  .all .pr-pchoice{min-width:0}
  .all .pr-pchoice select{max-width:100%}
  .all .pr-pstate{display:flex;gap:10px;align-items:center;justify-content:flex-end}
  .all .pr-pstate small{display:block;color:var(--dim);font-size:.75rem;margin-top:2px}
  .all .pr-chip{display:inline-block;font-size:.72rem;line-height:1.3;padding:1px 7px;border-radius:10px;border:1px solid var(--border-strong);color:var(--text-soft);white-space:nowrap}
  .all .pr-chip.ok{color:var(--fg-ok);border-color:currentColor}
  .all .pr-chip.wait{color:var(--fg-warn);border-color:currentColor}
  .all .pr-chip.bad{color:var(--fg-bad);border-color:currentColor}
  .all .pr-chip.run{background:var(--primary);border-color:var(--primary);color:var(--primary-text)}
  /* Viewport queries, not a container: a container would hold the full-window editor inside it. */
  @media (max-width:760px){
    .all .pr-prow{grid-template-columns:minmax(0,1fr) fit-content(60%)}
    .all .pr-prow-head{display:none}
    .all .pr-pchoice{grid-column:1 / -1;grid-row:2}
    .all .pr-pchoice select{width:100%;min-width:0}
    .all .pr-pstate{min-width:0;overflow-wrap:anywhere}
    .all .pr-pstate .pr-chip{white-space:normal}
  }
  /* Edit: the editor keeps the height its bar was dragged to; over the whole window it fills it. */
  .all .pr-editor-head{display:flex;justify-content:space-between;align-items:baseline;gap:8px;flex-wrap:wrap;margin:10px 0 6px;font-size:.82rem;color:var(--dim)}
  .all .pr-editor-frame{border:1px solid var(--border);border-bottom:0;border-radius:8px 8px 0 0;overflow:hidden}
  .all .pr-editor-frame .profile-editor,.all .pr-editor-frame .profile-source-fallback{height:100%;min-height:0}
  .all .pr-grip{display:flex;flex-direction:column;align-items:center;gap:3px;font-size:.72rem;color:var(--dim);border:1px solid var(--border);border-radius:0 0 8px 8px;padding:4px 0 5px;cursor:ns-resize;user-select:none;touch-action:none;background:var(--input-bg)}
  .all .pr-grip-bar{width:40px;height:4px;border-radius:2px;background:var(--border-strong)}
  .all .pr-grip:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
  .all .pr-edit-foot{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:baseline;justify-content:space-between;margin-top:10px}
  .all .pr-edit-foot .note{margin:0}
  .all .pr-full{position:fixed;inset:0;z-index:20;background:var(--bg);display:grid;grid-template-columns:minmax(0,1fr);grid-template-rows:auto minmax(0,1fr);gap:10px;padding:12px max(16px,env(safe-area-inset-right,0px)) 12px max(16px,env(safe-area-inset-left,0px))}
  .all .pr-full[hidden]{display:none}
  .all .pr-full:focus{outline:none}
  .all .pr-full-bar{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:baseline}
  .all .pr-full-bar b{margin-right:auto}
  .all .pr-full-home{min-height:0;min-width:0}
  .all .pr-editor-frame.pr-editor-full{height:100%!important;border-bottom:1px solid var(--border);border-radius:8px}
  /* Check: problems, then the changes against what the panel runs. */
  .all .pr-result{display:grid;gap:10px}
  /* Send: buttons and their descriptions top-aligned, descriptions sharing one left edge. */
  .all .pr-send{display:grid;grid-template-columns:fit-content(45%) minmax(0,1fr);column-gap:14px;align-items:start}
  .all .pr-send .pbtn{white-space:normal;height:auto;min-height:32px;text-align:left}
  /* The type menu takes a line of its own under its button and help, across the card, so a long type name is not cut. */
  .all .pr-send-row>.pr-type-pick{grid-column:1/-1;border-top:0;padding-top:0}
  /* A menu sizes itself to its longest choice; at 100% of its cell it takes the column's width instead of setting it. */
  .all .pr-type-pick select{width:100%;min-width:0}
  .all .pr-send-row{display:contents}
  .all .pr-send-row>*{padding:10px 0;border-top:1px solid var(--config-divider)}
  .all .pr-send-row:first-child>*{border-top:0;padding-top:0}
  .all .pr-send-row p{margin:0;font-size:.85rem;color:var(--text-soft);line-height:1.4}
  @media (max-width:560px){.all .pr-send{grid-template-columns:minmax(0,1fr)}.all .pr-send-row>p{border-top:0;padding-top:0}}
  /* Panel tools: one line per listed profile, its own button at the end. */
  .all .pr-irow{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:2px 12px;align-items:center;padding:8px 0;border-top:1px solid var(--config-divider)}
  .all .pr-irow:first-child{border-top:0}
  .all .pr-iname{font-weight:600}
  .all .pr-irow small{grid-column:1;color:var(--dim);font-size:.78rem;overflow-wrap:anywhere}
  .all .pr-irow>.pbtn{grid-column:2;grid-row:1 / span 2}
  /* The entity table here shows two periods where the panel's own shows three, so on a wide table its
     figure columns are narrower and the name and the reason take the room. Narrow tables keep the shared widths. */
  @container entitytable (width > 710px){.all .entity-table .col-access{width:120px}.all .entity-table .col-rate{width:140px}.all .entity-table .col-reason{width:175px}.all .entity-table td.col-reason{white-space:normal}}
  .all .entity-table .entity-name{display:block;overflow:hidden;text-overflow:ellipsis}
  /* The shared table drops its Last read column at 1126 px and below; the same fact then sits under the id. */
  .all .entity-table .entity-last{display:none;margin-top:2px;color:var(--dim);font-size:.8em;overflow:hidden;text-overflow:ellipsis}
  @container entitytable (width <= 1126px){.all .entity-table .entity-last{display:block}}
  .all #ef-about-label{max-width:100%;white-space:normal;overflow-wrap:anywhere}
  /* While the Entity filter is shown its scroller keeps the scrollbar's gutter whether or not the page overflows,
     so the emptied entity card has the width its remembered height was measured at (card-size-memory.mjs) and the
     page does not widen and narrow as the entities are drawn. Overlay scrollbars take no gutter either way. */
  .all:has(>#all-entities:not([hidden])){scrollbar-gutter:stable}
  @media (max-width:600px){
    .all #ef-add,.all #ef-retired-load,.all #ef-clear-observed{white-space:normal;overflow-wrap:anywhere}
    .all #ef-add{height:auto;min-height:32px}
    /* On a phone the reloaded message takes two lines where Loading takes one; both get two, so the entity
       card below does not move down when the data lands. */
    .all #all-entities .profile-toolbar-status{min-height:2lh}
  }
  /* A dormant exclusion's explanation and its button are read in full, never clipped to the cell. */
  .all .entity-table td.col-entity .fact-line{display:block;white-space:normal}
  .all .entity-table td.col-override{white-space:normal}
  .all .entity-table td.col-override .pbtn{margin-top:6px;white-space:normal}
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
    <section class="card" id="log-card"><h2 id="log-card-title"></h2>
      <div class="frow"><div class="flabel"><span><span class="flabel-tail"><span id="label-destination"></span><button class="info-btn" id="log-help-button" type="button" aria-expanded="false" aria-controls="log-help"></button></span></span><small id="desc-destination" class="fsum"></small></div><div class="fctl"><select id="log-destination" aria-labelledby="label-destination"></select></div></div>
      <div class="frow" id="row-host"><div class="flabel"><span><label for="log-host" id="label-host"></label></span><small id="desc-host" class="fsum"></small></div><div class="fctl"><input id="log-host" type="text" size="1" autocomplete="off" spellcheck="false"></div></div>
      <div class="frow" id="row-port"><div class="flabel"><span><label for="log-port" id="label-port"></label></span><small id="desc-port" class="fsum"></small></div><div class="fctl"><input id="log-port" type="number" min="1" max="65535"></div></div>
      <div class="frow frow-compact" id="row-also"><div class="flabel"><span><label for="log-also" id="label-also"></label></span><small id="desc-also" class="fsum"></small></div><label class="fctl" id="also-switch"><input id="log-also" type="checkbox"><span class="toggle"></span></label></div>
      <div class="frow"><div class="flabel"><span><label for="log-app-level" id="label-app"></label></span><small id="desc-app" class="fsum"></small></div><div class="fctl"><select id="log-app-level"></select></div></div>
      <div class="frow"><div class="flabel"><span><label for="log-system-level" id="label-system"></label></span><small id="desc-system" class="fsum"></small></div><div class="fctl"><select id="log-system-level"></select></div></div>
      <div id="row-result" class="frow" hidden><p id="log-result" class="flabel muted" role="status" aria-live="polite"></p></div>
    </section>
    </div>
    <div class="cfg-help" id="log-help" role="dialog" aria-labelledby="log-help-title"><div class="cfg-help-head"><b id="log-help-title"></b><button class="cfg-help-close" id="log-help-close" type="button"></button></div><div class="cfg-help-body"><p id="log-card-help"></p></div></div>
    ${GESTURE_HELP_MARKUP}
  </div>
  ${PROFILES_MARKUP}
  ${BACKUPS_MARKUP}
  <div id="all-logs" hidden>
    <p id="logs-note" class="notice" hidden><span id="logs-note-text" class="notice-text"></span> <span class="notice-action"><a id="logs-note-link"></a></span></p>
    <section class="card"><h2 id="logs-title"></h2>
      <div class="log-toolbar log-toolbar-even">
        <label class="log-source"><span id="label-filter-panel" class="muted"></span><select id="log-panel"></select></label>
        <label class="log-source"><span id="label-filter-source" class="muted"></span><select id="log-source"></select></label>
        <label class="log-source"><span id="label-filter-priority" class="muted"></span><select id="log-priority"></select></label>
        <input id="log-filter" class="log-filter" type="search" autocomplete="off" spellcheck="false">
        <span class="log-actions"><label class="log-follow"><input id="log-follow" type="checkbox"><span id="label-follow"></span></label><button id="log-pause" class="pbtn" type="button"></button><button id="log-clear" class="pbtn" type="button"></button></span>
      </div>
      <div id="log-list" class="logview" role="log"></div>
      <p id="logs-empty" class="muted" hidden></p>
      <p id="logs-hint" class="note note-measure"></p>
    </section>
  </div>
  ${ENTITY_FILTER_MARKUP}
</section>`;

const TEXT = {
  'tab-overview': 'tabOverview', 'tab-settings': 'tabSettings', 'tab-entities': 'tabEntities', 'tab-profiles': 'tabProfiles', 'tab-backups': 'tabBackups', 'tab-logs': 'tabLogs', 'logs-title': 'tabLogs', 'log-card-title': 'logsCard', 'log-card-help': 'logsCardHelp',
  'label-destination': 'destination', 'label-host': 'host', 'label-port': 'port', 'label-also': 'alsoHomeAssistant',
  'label-app': 'appLevel', 'label-system': 'systemLevel', 'log-help-title': 'logsCard',
  'desc-destination': 'descDestination', 'desc-host': 'descHost', 'desc-port': 'descPort', 'desc-also': 'descAlso',
  'desc-app': 'descAppLevel', 'desc-system': 'descSystemLevel', 'logs-note-link': 'openSettings',
  'label-filter-panel': 'filterPanel', 'label-filter-source': 'filterSource', 'label-filter-priority': 'filterPriority',
  'logs-hint': 'logsHint', 'logs-empty': 'logsEmpty', 'log-clear': 'clear', 'label-follow': 'follow',
  ...SEARCH_TEXT, 'label-all-desc': 'descriptions', ...GESTURES_TEXT,
  ...VOICE_TEXT,
  'renderer-card-title': 'rendererCard', 'label-renderer-theme': 'rendererTheme', 'desc-renderer-theme': 'rendererThemeDesc',
  'label-renderer-idle': 'rendererIdle', 'desc-renderer-idle': 'rendererIdleDesc',
  'desc-renderer-bars': 'rendererBarsDesc', 'desc-renderer-nav': 'rendererNavDesc',
  'system-card-title': 'systemCard', 'label-system-language': 'systemLanguage', 'desc-system-language': 'systemLanguageDesc',
  'system-language-note': 'systemLanguageNote', 'desc-system-notifications': 'systemNotificationsDesc',
  'desc-system-warning': 'systemWarningDesc', 'desc-system-adb': 'systemAdbDesc',
  'label-system-updates': 'systemUpdates', 'desc-system-updates': 'systemUpdatesDesc',
};

function pad(number, width = 2) { return String(number).padStart(width, '0'); }

// Event time in the viewer's time zone, in logcat's own order: date, time, milliseconds.
export function eventTime(timestamp) {
  const date = new Date(timestamp);
  if (Number.isNaN(date.getTime())) return String(timestamp ?? '');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}.${pad(date.getMilliseconds(), 3)}`;
}

function validRecord(record) {
  return record && typeof record.entry_id === 'string' && typeof record.panel === 'string' && typeof record.timestamp === 'string' &&
    (record.source === 'app' || record.source === 'system') && LEVELS.includes(record.priority) &&
    typeof record.tag === 'string' && typeof record.message === 'string' && Number.isInteger(record.pid);
}

// Newest first by event time; records of one instant keep their arrival order, newest first.
export function mergeRecords(held, incoming, replace = false) {
  let order = replace ? 0 : held.reduce((top, record) => Math.max(top, record.order), 0);
  const fresh = (Array.isArray(incoming) ? incoming : []).filter(validRecord)
    .map(record => ({ ...record, time: Date.parse(record.timestamp) || 0, order: ++order }));
  return [...(replace ? [] : held), ...fresh]
    .sort((a, b) => b.time - a.time || b.order - a.order)
    .slice(0, RECORD_CAP);
}

// The panel's WebView console messages: their own tag, or Chromium's console line from older apps.
export function isConsole(record) {
  return record.source === 'app' && (record.tag === 'webview/console' || (record.tag === 'chromium' && record.message.startsWith('[INFO:CONSOLE')));
}

function sourceMatches(record, source) {
  if (!source) return true;
  if (source === 'console') return isConsole(record);
  return record.source === source && !(source === 'app' && isConsole(record));
}

// Text matches the panel's name, the tag or the message, ignoring case.
export function filterRecords(records, { panel = '', source = '', priority = 2, text = '' } = {}) {
  const needle = text.trim().toLowerCase();
  return records.filter(record => (!panel || record.entry_id === panel) && sourceMatches(record, source) && record.priority >= priority &&
    (!needle || [record.panel, record.tag, record.message].some(value => value.toLowerCase().includes(needle))));
}

export class AllPanels {
  #profiles; #root; #host; #tab = DEFAULT_ALL_TAB; #active = false; #overview;
  #view = null; #dirty = false; #saving = false; #queued = false; #result = null;
  #records = []; #subscription = null; #filters = { panel: '', source: '', priority: 2, text: '' };
  // Pause and Clear belong to this view only. The router assigns receipt sequences so Clear
  // covers even records outside the display cap, without comparing different panels' clocks.
  // Follow keeps the newest line in view; scrolling away turns it off and holds the line being read.
  // #placed is where the view last put the list itself, so that scroll is not read as the user's.
  #following = true; #placed = null; #awaitedPanel = null;
  #frozen = null; #epoch = null; #newestSeen = 0; #clearedUpTo = null; #optionsSignature = ''; #edits = 0;
  #entityFilter; #backups; #roster = null;
  // The tab bar's collapse, fitted when it is shown and when its labels or the window width change, never on a refresh.
  #bar; #fitted = null;
  // The Settings cards with a module each, and the panel list that last asked which panels differ from the
  // central settings.
  #gestures; #voice; #search; #settingsRoster = null;
  // The central settings cards: System and Built-in renderer.
  #system; #renderer; #updates;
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
    // Close, Escape or a second press shuts a card's help.
    const help = this.#$('log-help');
    const helpButton = this.#$('log-help-button');
    helpButton.addEventListener('click', () => showHelp(help, helpButton, helpButton.getAttribute('aria-expanded') !== 'true'));
    this.#$('log-help-close').addEventListener('click', () => showHelp(help, helpButton, false));
    help.addEventListener('keydown', event => { if (event?.key === 'Escape') showHelp(help, helpButton, false); });
    const central = {
      hass: () => host.hass(), advanced: () => host.advanced?.() === true, active: () => this.#active, render: () => this.render(),
    };
    this.#search = new SearchCard(root, central);
    this.#voice = new VoiceCard(root, central);
    this.#gestures = new GesturesCard(root, central);
    this.#system = new CentralCard(root, central, SYSTEM_GROUP);
    this.#renderer = new CentralCard(root, central, RENDERER_GROUP);
    this.#updates = new PanelUpdatesRow(root, central);
    // The Configure page's Descriptions switch: one stored choice for both pages.
    const descriptions = this.#$('all-desc');
    descriptions.checked = host.descriptions?.() !== false;
    descriptions.addEventListener('change', () => {
      host.setDescriptions?.(descriptions.checked === true);
      this.render();
    });
    // Each row applies when it is committed, as the panel's own Settings rows do: a menu or switch on
    // change, host and port on change (leaving the field or Enter), never on every keystroke. Typing
    // only marks the form edited, so a refresh leaves it alone.
    for (const id of ['log-destination', 'log-host', 'log-port', 'log-also', 'log-app-level', 'log-system-level']) {
      const control = this.#$(id);
      control.addEventListener('input', () => { this.#dirty = true; this.#edits++; });
      control.addEventListener('change', () => { this.#dirty = true; this.#edits++; this.#save(); });
    }
    this.#$('log-filter').addEventListener('input', event => {
      this.#filters.text = String(event?.target?.value ?? this.#$('log-filter').value ?? '');
      this.render();
    });
    const follow = this.#$('log-follow');
    follow.checked = true;
    follow.addEventListener('change', () => {
      this.#following = follow.checked === true;
      if (this.#following) this.#place(0);
    });
    this.#$('log-list').addEventListener('scroll', () => {
      const top = this.#$('log-list').scrollTop;
      // The view's own move is skipped once; the reader's next scroll counts again.
      const placed = this.#placed;
      this.#placed = null;
      if (top === placed) return;
      const atNewest = top < NEWEST_SLACK;
      if (atNewest === this.#following) return;
      this.#following = atNewest;
      follow.checked = atNewest;
    });
    this.#$('log-pause').addEventListener('click', () => {
      this.#frozen = this.#frozen ? null : this.#records;
      this.render();
    });
    this.#$('log-clear').addEventListener('click', () => {
      this.#clearedUpTo = this.#newestSeen;
      this.#records = [];
      if (this.#frozen) this.#frozen = [];
      this.render();
    });
    for (const [id, key] of [['log-panel', 'panel'], ['log-source', 'source'], ['log-priority', 'priority']]) {
      this.#$(id).addEventListener('change', event => {
        const value = event?.target?.value ?? this.#$(id).value;
        this.#filters[key] = key === 'priority' ? Number(value) || 2 : value;
        this.render();
      });
    }
  }

  get #messages() { return frontendMessages('allPanels', this.#host.hass()?.language); }

  // The Logs tab's Panel filter, chosen for a link to one panel's logs; a panel Home Assistant
  // does not list falls back to All panels once the list is read.
  // A panel named by a link stays chosen until a roster asked for after the link can say whether it exists.
  choosePanel(entryId) {
    this.#filters.panel = entryId;
    this.#awaitedPanel = entryId;
    this.#optionsSignature = '';
    if (this.#active) this.#loadPolicy();
  }
  get tab() { return this.#tab; }
  localized() { this.#overview.localized(); }
  get records() { return this.#records; }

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
    this.#syncSubscription();
    this.render();
  }

  hide() {
    this.#active = false;
    this.#fitted = null;
    this.#entityFilter.hide();
    this.#profiles.hide();
    this.#backups.hide();
    this.#overview.hide();
    this.#endSubscription(true);
    this.render();
  }

  // The WebSocket came back: a subscription made with resubscribe:false is gone and its
  // unsubscribe must not be called, because command ids restart per socket.
  reconnected() {
    this.#endSubscription(false);
    this.#entityFilter.reconnected();
    this.#overview.reconnected();
    this.#syncSubscription();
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
      await this.#search.load();
    }
    await this.#loadPolicy();
  }

  // The panel list Home Assistant pushed. Panel sessions decide which panels can send logs and
  // their saved destinations, and which panels the Profiles tab can read.
  panels(rows) {
    this.#profiles.panels(rows);
    // A panel connecting, leaving or renamed changes which panels can say they differ, and the names they
    // are listed by. The list is remembered while the tab is closed too: the list that opens the tab
    // arrives first, and opening the tab has just asked, so only a later change reads again.
    const connected = JSON.stringify((Array.isArray(rows) ? rows : []).map(row => [row?.entry_id, row?.state, row?.title]));
    const moved = this.#settingsRoster !== null && connected !== this.#settingsRoster;
    this.#settingsRoster = connected;
    if (!this.#active) return;
    // A panel added, renamed or removed changes the Backups list (a removed panel's backups stay, marked removed).
    const roster = JSON.stringify((Array.isArray(rows) ? rows : []).map(row => [row?.entry_id, row?.title]));
    // The first list only seeds the comparison: opening the tab has just read the backups.
    if (roster !== this.#roster) { const first = this.#roster === null; this.#roster = roster; if (!first && this.#tab === 'backups') this.#backups.load(); }
    if (this.#tab === 'settings' || this.#tab === 'logs') this.#loadPolicy();
    if (this.#tab === 'settings' && moved) { this.#gestures.load(); this.#voice.load(); this.#system.load(); this.#updates.load(); this.#renderer.load(); }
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
    else if (topic === 'system' && this.#tab === 'settings') { this.#system.load(); this.#updates.load(); }
    else if (topic === 'profiles' && this.#tab === 'profiles') this.#profiles.changed();
    else if (topic === 'backups' && this.#tab === 'backups') this.#backups.load();
  }

  // The policy, its saved destinations and which panels send logs.
  async #loadPolicy() {
    const awaited = this.#awaitedPanel;
    try {
      const view = await this.#host.hass().callWS({ type: 'panel_assistant/fleet_log_policy' });
      if (!this.#active || !view?.policy || !Array.isArray(view.panels)) return;
      this.#view = view;
      if (awaited !== null && awaited === this.#awaitedPanel) { this.#awaitedPanel = null; this.#optionsSignature = ''; }
      if (!this.#dirty && !this.#saving) this.#fillForm(view.policy);
    } catch { /* Keep what is shown; the next change asks again. */ }
    this.render();
  }

  #syncSubscription() {
    const hass = this.#host.hass();
    const wanted = this.#active && this.#tab === 'logs' && hass?.connection?.subscribeMessage;
    if (!wanted) { this.#endSubscription(true); return; }
    if (this.#subscription?.connection === hass.connection) return;
    this.#endSubscription(true);
    const subscription = { connection: hass.connection, unsubscribe: null };
    this.#subscription = subscription;
    subscription.unsubscribe = Promise.resolve().then(() => hass.connection.subscribeMessage(event => {
      if (this.#subscription !== subscription || !event) return;
      if (event.kind !== 'backlog' && event.kind !== 'records') return;
      // A router reload starts a new receipt sequence; the old Clear boundary no longer applies.
      const epoch = typeof event.epoch === 'string' ? event.epoch : null;
      if (epoch !== this.#epoch) {
        this.#epoch = epoch;
        this.#newestSeen = 0;
        this.#clearedUpTo = null;
      }
      const fresh = (Array.isArray(event.records) ? event.records : []).filter(validRecord).filter(record => {
        // Older servers without receipt metadata remain readable; never hide their unseen lines.
        if (!epoch || !Number.isSafeInteger(record.sequence) || record.sequence < 1) return true;
        this.#newestSeen = Math.max(this.#newestSeen, record.sequence);
        return this.#clearedUpTo === null || record.sequence > this.#clearedUpTo;
      });
      if (event.kind === 'backlog') this.#records = mergeRecords([], fresh, true);
      else if (event.kind === 'records') this.#records = mergeRecords(this.#records, fresh);
      else return;
      this.render();
    }, { type: 'panel_assistant/fleet_logs' }, { resubscribe: false }));
    subscription.unsubscribe.catch(() => { if (this.#subscription === subscription) this.#subscription = null; });
  }

  #endSubscription(unsubscribe) {
    const subscription = this.#subscription;
    this.#subscription = null;
    if (unsubscribe) subscription?.unsubscribe?.then(end => end()).catch(() => {});
  }

  #fillForm(policy) {
    this.#fillOptions();
    this.#$('log-destination').value = policy.destination;
    this.#$('log-host').value = policy.host ?? '';
    this.#$('log-port').value = String(policy.port ?? 514);
    this.#$('log-also').checked = policy.also_home_assistant === true;
    this.#$('log-app-level').value = String(policy.app_level);
    this.#$('log-system-level').value = String(policy.system_level);
  }

  // Options are rebuilt only when they change, so an open menu survives incoming lines.
  #fillOptions() {
    const messages = this.#messages;
    const signature = JSON.stringify([messages, this.#view?.saved ?? [], this.#view?.panels?.map(panel => [panel.entry_id, panel.title]) ?? []]);
    if (signature === this.#optionsSignature) return;
    this.#optionsSignature = signature;
    const levels = LEVELS.map(level => [String(level), messages[LEVEL_KEYS[level]]]);
    fill(this.#$('log-destination'), [
      ['none', messages.destinationOff], ['home_assistant', messages.destinationHomeAssistant],
      ['udp', messages.destinationUdp], ['tcp', messages.destinationTcp], ['http', messages.destinationHttp],
      ...(this.#view?.saved ?? []).map(sink => [`saved:${sink.did}`, formatFrontendMessage(messages.destinationSaved,
        { endpoint: `${sink.host}:${sink.port}`, protocol: sink.protocol, panel: sink.panel })]),
    ]);
    fill(this.#$('log-app-level'), levels);
    fill(this.#$('log-system-level'), [['0', messages.levelOff], ...levels]);
    fill(this.#$('log-source'), [['', messages.sourceAll], ['app', messages.sourceApp], ['system', messages.sourceSystem], ['console', messages.sourceConsole]]);
    fill(this.#$('log-priority'), levels);
    this.#$('log-priority').value = String(this.#filters.priority);
    const panels = this.#view?.panels ?? [];
    // A panel removed from Home Assistant leaves the filter, so the view never sticks to it.
    if (this.#view && this.#filters.panel && this.#filters.panel !== this.#awaitedPanel
      && !panels.some(panel => panel.entry_id === this.#filters.panel)) this.#filters.panel = '';
    fill(this.#$('log-panel'), [['', messages.allPanels], ...panels.map(panel => [panel.entry_id, panel.title])]);
    this.#$('log-panel').value = this.#filters.panel;
  }

  // One request at a time: a change committed while one is on its way goes when it answers, so two
  // quick changes cannot reach Panel Assistant out of order.
  async #save() {
    const hass = this.#host.hass();
    if (!hass?.callWS) return;
    if (this.#saving) { this.#queued = true; return; }
    const destination = this.#$('log-destination').value;
    // A network destination with no host yet is half entered: nothing is sent, and the row says what
    // is missing until the host is committed.
    if (ENDPOINTS.has(destination) && !this.#$('log-host').value.trim()) {
      this.#result = { kind: 'error', key: 'errorHost' };
      this.render();
      return;
    }
    this.#saving = true;
    const edits = this.#edits;
    this.#result = { kind: 'busy', key: 'saving' };
    this.render();
    const message = {
      type: 'panel_assistant/fleet_log_policy/set', destination,
      app_level: Number(this.#$('log-app-level').value), system_level: Number(this.#$('log-system-level').value),
      also_home_assistant: this.#$('log-also').checked === true,
    };
    if (ENDPOINTS.has(destination)) {
      message.host = this.#$('log-host').value;
      message.port = Number(this.#$('log-port').value) || 514;
    }
    try {
      const view = await hass.callWS(message);
      this.#view = view;
      // An edit made while the save was on its way stays on screen, still unsaved.
      if (this.#edits === edits) {
        this.#dirty = false;
        this.#fillForm(view.policy);
      }
      this.#result = { kind: 'ok', key: 'saved' };
    } catch (error) {
      this.#result = { kind: 'error', key: ERRORS[error?.code] ?? 'errorFailed' };
    } finally {
      this.#saving = false;
    }
    if (this.#queued) { this.#queued = false; this.#save(); return; }
    this.render();
  }

  // Why the shown panels send nothing: the policy asks for nothing, or one chosen panel cannot send.
  #note() {
    const panels = this.#view?.panels;
    if (!panels) return null;
    if (this.#view.policy?.destination === 'none') return { key: 'logsOff', settings: true };
    const chosen = panels.find(panel => panel.entry_id === this.#filters.panel);
    if (chosen?.logs === 'not_connected') return { key: 'logsNotConnected', panel: chosen.title };
    if (chosen?.logs === 'not_offered') return { key: 'logsNotOffered', panel: chosen.title };
    if (chosen?.logs === 'off') return { key: 'logsOff', settings: true };
    return null;
  }

  // Writes only what differs: a pushed change often leaves most of the page as it was.
  render() {
    const root = this.#root;
    const messages = this.#messages;
    setHidden(root.querySelector('#all'), !this.#active);
    for (const [id, key] of Object.entries(TEXT)) setText(this.#$(id), messages[key]);
    setAttr(this.#$('log-help-button'), 'aria-label', messages.logsHelp);
    setAttr(this.#$('log-help-close'), 'aria-label', messages.close);
    setAttr(this.#$('all-menu'), 'aria-label', messages.menu);
    setText(this.#$('all-menu'), '☰');
    setText(this.#$('log-help-close'), '×');
    for (const tab of ALL_TABS) {
      const link = this.#$(`tab-${tab}`);
      setAttr(link, 'class', tab === this.#tab ? 'active' : null);
      setAttr(link, 'aria-current', tab === this.#tab ? 'page' : null);
    }
    const labels = ALL_TABS.map(tab => messages[TEXT[`tab-${tab}`]]).join('\n');
    if (this.#active && labels !== this.#fitted && this.#bar.fit()) this.#fitted = labels;
    setHidden(this.#$('all-settings'), this.#tab !== 'settings');
    setHidden(this.#$('all-logs'), this.#tab !== 'logs');
    if (this.#active && this.#tab === 'entities') this.#entityFilter.show();
    else this.#entityFilter.hide();
    if (this.#active && this.#tab === 'profiles') this.#profiles.show(); else this.#profiles.hide();
    if (this.#active && this.#tab === 'backups') this.#backups.show(); else this.#backups.hide();
    if (this.#active && this.#tab === 'overview') this.#overview.show(); else this.#overview.hide();
    if (!this.#active) return;
    // Rebuilding options keeps each select's value (fill), and follows the user's language.
    this.#fillOptions();
    const destination = this.#$('log-destination').value;
    setHidden(this.#$('row-host'), !ENDPOINTS.has(destination));
    setHidden(this.#$('row-port'), !ENDPOINTS.has(destination));
    setHidden(this.#$('row-also'), !ENDPOINTS.has(destination) && !destination.startsWith('saved:'));
    const result = this.#$('log-result');
    setText(result, this.#result ? messages[this.#result.key] : '');
    // The status row shows only while it has something to say, so an idle card ends on its last setting.
    setHidden(this.#$('row-result'), !this.#result);
    setAttr(result, 'data-kind', this.#result ? this.#result.kind : null);
    setAttr(this.#$('all-settings-cards'), 'class', this.#$('all-desc').checked === false ? 'cards cfg-nosum' : 'cards');
    this.#gestures.render(messages);
    this.#voice.render(messages);
    this.#system.render(messages);
    this.#updates.render(messages);
    this.#renderer.render(messages);
    this.#search.render(messages);
    const note = this.#note();
    setHidden(this.#$('logs-note'), !note);
    setText(this.#$('logs-note-text'), note ? formatFrontendMessage(messages[note.key], { panel: note.panel ?? '' }) : '');
    setHidden(this.#$('logs-note-link'), !note?.settings);
    const pause = this.#$('log-pause');
    setText(pause, this.#frozen ? messages.resume : messages.pause);
    setAttr(pause, 'class', this.#frozen ? 'pbtn on' : 'pbtn');
    setAttr(pause, 'aria-pressed', String(Boolean(this.#frozen)));
    setAttr(this.#$('log-filter'), 'placeholder', messages.filterText);
    setAttr(this.#$('log-filter'), 'aria-label', messages.filterText);
    const shown = filterRecords(this.#frozen ?? this.#records, this.#filters).slice(0, ROW_LIMIT);
    const list = this.#$('log-list');
    // Not following: the first row in view keeps its place on screen as lines arrive above it.
    const anchor = this.#following ? null : firstInView(list);
    // A held record keeps its line; only new records add lines.
    keyedRows(list, shown, record => record, () => '', record => {
      const line = document.createElement('div');
      line.setAttribute('class', `lg-line lg-${LETTERS[record.priority]}`);
      const parts = [
        ['lg-meta', eventTime(record.timestamp)], ['lg-panel', record.panel],
        ['lg-meta', `${record.source} ${LETTERS[record.priority]}/${record.tag}(${record.pid})`], ['lg-msg', record.message],
      ];
      for (const [kind, text] of parts) {
        const part = document.createElement('span');
        part.setAttribute('class', kind);
        part.textContent = text;
        line.append(part);
      }
      return line;
    });
    setHidden(list, shown.length === 0);
    setHidden(this.#$('logs-empty'), shown.length !== 0);
    if (this.#following) this.#place(0);
    else if (anchor && Array.from(list.children).includes(anchor.row)) this.#place(anchor.row.offsetTop - anchor.offset);
  }

  #place(top) {
    const list = this.#$('log-list');
    if (list.scrollTop === top) return;
    this.#placed = top;
    list.scrollTop = top;
    // The browser may clamp the position; its scroll event, when it comes later, reports what it kept.
    if (this.#placed !== null) this.#placed = list.scrollTop;
  }
}

function firstInView(list) {
  const top = list.scrollTop;
  for (const row of list.children) if (row.offsetTop + row.offsetHeight > top) return { row, offset: row.offsetTop - top };
  return null;
}
