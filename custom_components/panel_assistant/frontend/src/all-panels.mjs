import { ProfilesLibrary, PROFILES_MARKUP } from './profiles-library.mjs';
import { frontendMessages, formatFrontendMessage } from './frontend-localization.mjs';
import { EntityFilter, ENTITY_FILTER_MARKUP } from './entity-filter.mjs';
import { PanelBackups, BACKUPS_MARKUP } from './panel-backups.mjs';
import { PanelOverview, OVERVIEW_CSS, OVERVIEW_MARKUP } from './overview.mjs';
import { alignCardColumns } from './card-column-alignment.mjs';
import { keyedRows, setAttr, setHidden, setText } from './dom-update.mjs';
import { tabBar } from './tab-bar.mjs';
import { APP_TEXT_BASE } from './page-base.mjs';
import PaneldGestureAnimation from './gesture-animation.mjs';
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
const VOICE_ERRORS = { last_wake_word: 'voiceErrorLastWord', wake_word_refused: 'voiceErrorRefused' };
// The Voice card's advanced parts: the word and pipeline list, adding a word, the stop word.
const VOICE_ADVANCED = 3;
const GESTURE_ERRORS = { panel_unavailable: 'gestureErrorPanel', gesture_reset_refused: 'gestureErrorRefused' };
// The Built-in renderer card (renderer_settings.py): its four settings, in card order, with their controls.
export const RENDERER_KEYS = Object.freeze(['dashboard_theme', 'dashboard_idle_return_min', 'dashboard_fullscreen', 'dashboard_native_kiosk']);
const RENDERER_CONTROLS = {
  dashboard_theme: 'renderer-theme', dashboard_idle_return_min: 'renderer-idle',
  dashboard_fullscreen: 'renderer-bars', dashboard_native_kiosk: 'renderer-nav',
};
const RENDERER_LABELS = {
  dashboard_theme: 'rendererTheme', dashboard_idle_return_min: 'rendererIdle',
  dashboard_fullscreen: 'rendererBars', dashboard_native_kiosk: 'rendererNav',
};
const RENDERER_THEMES = { 'Follow Home Assistant': 'rendererThemeFollow', Dark: 'rendererThemeDark', Light: 'rendererThemeLight', Ambient: 'rendererThemeAmbient' };
const RENDERER_ADVANCED = ['dashboard_fullscreen', 'dashboard_native_kiosk'];
const RENDERER_MAX_IDLE = 1440;
const RENDERER_ERRORS = { panel_unavailable: 'rendererErrorPanel', renderer_reset_refused: 'rendererErrorRefused' };
// A chosen action whose text is longer than this is also shown in full under the label, since the menu
// cuts it short (the approved Gestures card design, version 6).
const FULL_NAME_AFTER = 20;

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
  /* Backups: a backup card reads well from about 300 px, so the wall uses narrower columns than the shared
     400 px card wall and a laptop shows three across (four on a wide window). */
  .all #pb-panels{columns:300px}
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
    .all .pr-prow{grid-template-columns:minmax(0,1fr) auto}
    .all .pr-prow-head{display:none}
    .all .pr-pchoice{grid-column:1 / -1;grid-row:2}
    .all .pr-pchoice select{width:100%}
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
  /* Gestures: one menu per row, cut short with an ellipsis like the app's .pkgsel; a long choice is shown
     in full under the label; a panel that differs says so in a status line with the shared pill. */
  .all .frow select.pkgsel{min-width:0;max-width:100%;text-overflow:ellipsis}
  .all #gesture-rows select.pkgsel{width:170px;flex:0 1 auto}
  .all #gesture-rows>.frow:first-child{border-top:0}
  .all .gesture-full{color:var(--text-soft)}
  /* The panels that differ run under the row at the card's full width, each with its Reset. */
  .all .gesture-exceptions{flex:1 0 100%;margin:-4px 0 0;padding:0;list-style:none;font-size:.8em;color:var(--text-soft)}
  .all .gesture-exceptions>li{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 6px;padding:3px 0}
  .all .gesture-exceptions>li>span:nth-child(2){flex:1 1 auto}
  .all .cfg-row-message .pill{margin-right:6px;vertical-align:baseline}
  .all .linkbtn{font:inherit;color:var(--accent2);background:none;border:0;padding:0;cursor:pointer;text-decoration:underline;text-underline-offset:2px}
  /* Voice assistant (the signed-off draft 2c): Basic shows the word chips; Advanced, or the card's own reveal, shows
     one line per word with its pipeline menu, adding a word and the stop word. The reveal link is the app's .cfg-more. */
  .all .vcard:not(.show-adv) .adv{display:none!important}
  .all .vcard.show-adv .basic-only{display:none!important}
  .all .cfg-more[hidden]{display:none}
  .all .cfg-more{display:block;width:100%;margin:8px 0 0;padding:8px 0 0;border:0;border-top:1px solid var(--config-divider);background:none;color:var(--accent2);font:inherit;font-size:.8rem;text-align:left;cursor:pointer}
  .all .vw-chips{display:flex;flex-wrap:wrap;gap:8px;padding:2px 0 10px}
  .all .vw-chip{display:inline-flex;align-items:center;gap:7px;padding:5px 11px 5px 9px;border:1px solid var(--border2);border-radius:999px;font-size:14px;color:var(--text);background:var(--input-bg2);cursor:pointer}
  .all .vw-chip:has(input:checked){border-color:var(--accent);background:var(--info-bg)}
  .all .vw-chip input{margin:0;width:15px;height:15px;accent-color:var(--primary)}
  .all .vw-list{padding:2px 0 6px}
  .all .vw-hrow,.all .vw-row{display:flex;align-items:center;gap:10px;border-bottom:1px solid var(--config-divider)}
  .all .vw-hrow{font-size:12.5px;color:var(--dim);padding:4px 0 6px}
  .all .vw-hrow .vw-name{padding-left:26px}
  .all .vw-row{padding:7px 0}
  .all .vw-row:last-child{border-bottom:0}
  .all .vw-row input[type=checkbox]{margin:0;width:16px;height:16px;flex:none;accent-color:var(--primary)}
  .all .vw-name{flex:1 1 auto;min-width:0}
  .all .vw-name b{font-weight:500;color:var(--text);overflow-wrap:anywhere}
  .all .vw-name small{display:block;color:var(--dim);font-size:12.5px;margin-top:1px;overflow-wrap:anywhere}
  .all .vw-ctl{flex:none;min-width:0}
  .all .vw-ctl select{font:inherit;font-size:14px;height:32px;padding:0 6px;max-width:13em;background:var(--input-bg2);color:var(--text);border:1px solid var(--border2);border-radius:6px;text-overflow:ellipsis}
  .all .vw-ctl select:disabled{color:var(--disabled-fg);background:var(--disabled-bg)}
  .all .vw-stack>.flabel{flex:1 1 100%}
  .all .vw-stack>.fctl{flex:1 1 100%;max-width:100%;justify-content:flex-start;margin-left:0}
  .all .vw-add .fctl{gap:8px;flex-wrap:wrap}
  .all .vw-add select{min-width:0;max-width:100%}
  .all .vw-status{margin:4px 0 0;padding:9px 0 0;border-top:1px solid var(--config-divider);font-size:13.5px;color:var(--text-soft);display:flex;flex-direction:column;gap:3px}
  .all .vw-status .ok{color:var(--fg-ok)}
  .all .vw-status .warn{color:var(--fg-warn)}
  .all .vw-differed{margin:0 0 10px;font-size:13.5px}
  .all .vw-differed .linkbtn{margin-left:6px}
  .all #voice-file{display:none}
  /* Built-in renderer (the approved card design, draft 1): a note under a setting, and the panels that
     differ in the Gestures card's status lines. */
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
    <!-- First: after the log card, WebKit's column balancing set it 18px lower than the log card. -->
    <section class="card" id="search-card"><h2 id="search-card-title"></h2>
      <div class="frow frow-compact"><div class="flabel"><span><label for="search-on" id="label-search"></label></span><small id="desc-search" class="fsum"></small></div><label class="fctl"><input id="search-on" type="checkbox"><span class="toggle"></span></label></div>
      <div id="row-search-result" class="frow" hidden><p id="search-result" class="flabel muted" role="status" aria-live="polite"></p></div>
    </section>
    <section class="card vcard" id="voice-card" hidden><h2 id="voice-card-title"></h2>
      <div class="frow frow-field"><div class="flabel"><span id="label-voice-words"></span><small id="desc-voice-words" class="fsum"></small></div></div>
      <p id="voice-differed" class="notice vw-differed" role="status" hidden><span id="voice-differed-text"></span><button id="voice-dismiss" class="linkbtn" type="button"></button></p>
      <div id="voice-chips" class="vw-chips basic-only" role="group"></div>
      <div id="voice-list" class="vw-list adv" role="group"></div>
      <div class="frow frow-action vw-stack vw-add adv" id="voice-add-row"><div class="flabel"><span><span class="flabel-tail"><label for="voice-add" id="label-voice-add"></label><span class="adv-mark" role="img" id="voice-add-mark"></span></span></span><small class="fsum"><span id="desc-voice-add"></span> <a id="voice-train" class="linkbtn" href="https://panel-assistant.io/go/custom-wake-words" target="_blank" rel="noopener"></a></small></div><div class="fctl"><select id="voice-add"></select><button class="pbtn" type="button" id="voice-add-button"></button><input id="voice-file" type="file" accept=".json,.tflite" multiple></div></div>
      <div class="frow frow-compact adv" id="voice-stop-row"><div class="flabel"><span><span class="flabel-tail"><label for="voice-stop" id="label-voice-stop"></label><span class="adv-mark" role="img" id="voice-stop-mark"></span></span></span><small id="desc-voice-stop" class="fsum"></small></div><label class="fctl"><input id="voice-stop" type="checkbox"><span class="toggle"></span></label></div>
      <p id="voice-status" class="vw-status" role="status" aria-live="polite"></p>
      <div id="row-voice-result" class="frow" hidden><p id="voice-result" class="flabel muted" role="status" aria-live="polite"></p></div>
      <button class="cfg-more" id="voice-more" type="button" aria-expanded="false"></button>
    </section>
    <section class="card" id="gesture-card" hidden><h2 id="gesture-card-title"></h2>
      <div id="gesture-rows"></div>
      <div id="row-gesture-result" class="frow" hidden><p id="gesture-result" class="flabel muted" role="status" aria-live="polite"></p></div>
    </section>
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
    <div class="cfg-help" id="gesture-help" role="dialog" aria-labelledby="gesture-help-title"><div class="cfg-help-head"><b id="gesture-help-title"></b><button class="cfg-help-close" id="gesture-help-close" type="button"></button></div><div class="cfg-help-body"><div id="gesture-help-drawing"></div><p id="gesture-help-text"></p><p id="gesture-help-ha"></p></div></div>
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
  'search-card-title': 'searchCard', 'label-search': 'searchLabel', 'desc-search': 'descSearch',
  'label-all-desc': 'descriptions', 'gesture-card-title': 'gesturesCard', 'gesture-help-ha': 'gestureHelpHa',
  'voice-card-title': 'voiceCard', 'label-voice-words': 'voiceWords', 'desc-voice-words': 'voiceWordsDesc',
  'label-voice-add': 'voiceAdd', 'desc-voice-add': 'voiceAddDesc', 'voice-train': 'voiceTrainLink',
  'voice-add-button': 'voiceAddButton', 'label-voice-stop': 'voiceStopWord', 'desc-voice-stop': 'voiceStopWordDesc',
  'voice-dismiss': 'voiceDismiss',
  'renderer-card-title': 'rendererCard', 'label-renderer-theme': 'rendererTheme', 'desc-renderer-theme': 'rendererThemeDesc',
  'label-renderer-idle': 'rendererIdle', 'desc-renderer-idle': 'rendererIdleDesc',
  'desc-renderer-bars': 'rendererBarsDesc', 'desc-renderer-nav': 'rendererNavDesc',
};

function option(value, text) {
  const element = document.createElement('option');
  element.value = value;
  element.textContent = text;
  return element;
}

function fill(select, options) {
  const value = select.value;
  select.replaceChildren();
  for (const [optionValue, text] of options) select.append(option(optionValue, text));
  select.value = value;
}

// The catalogue key of a trigger's, group's or action's text: gestureTriggerTwoDown, gestureActionAreaLightsOff.
// The ids themselves, and which actions exist, come from Panel Assistant (gestures.py).
export function gestureKey(kind, id) {
  const camel = String(id).replace(/[_:]([a-z])/g, (_, letter) => letter.toUpperCase());
  return `gesture${kind}${camel.charAt(0).toUpperCase()}${camel.slice(1)}`;
}

function element(tag, attributes = {}, text = null) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  if (text !== null) node.textContent = text;
  return node;
}

function validVoice(view) {
  return typeof view?.seeded === 'boolean' && Array.isArray(view.wake_words) && Array.isArray(view.words) &&
    Array.isArray(view.community) && Array.isArray(view.assist_pipelines) && Boolean(view.pipelines) && typeof view.pipelines === 'object' &&
    Boolean(view.status) && typeof view.status === 'object' && Array.isArray(view.differed);
}

// A file the browser read, as base64 for the WebSocket.
async function base64(file) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let text = '';
  for (let at = 0; at < bytes.length; at += 0x8000) text += String.fromCharCode(...bytes.subarray(at, at + 0x8000));
  return btoa(text);
}

function validRenderer(view) {
  return Boolean(view?.values) && typeof view.values === 'object' && RENDERER_KEYS.every(key => Object.hasOwn(view.values, key))
    && Boolean(view.differs) && typeof view.differs === 'object' && Array.isArray(view.ambient_off) && Array.isArray(view.older)
    && Array.isArray(view.pending) && Number.isInteger(view.read) && Number.isInteger(view.following) && Number.isInteger(view.bars) && Number.isInteger(view.panels);
}

function validGestures(view) {
  return Array.isArray(view?.triggers) && Boolean(view.bindings) && typeof view.bindings === 'object'
    && Array.isArray(view.menu) && Boolean(view.differs) && typeof view.differs === 'object';
}

// A card's help opens in the shared help popover beside its button, as a Settings row's help does on the
// panel; on a phone the shared rule docks it at the bottom instead.
function showHelp(help, button, open) {
  setAttr(help, 'class', open ? 'cfg-help open' : 'cfg-help');
  button?.setAttribute('aria-expanded', String(open));
  if (!open || !button || (globalThis.innerWidth ?? 0) <= 600 || typeof button.getBoundingClientRect !== 'function') return;
  const at = button.getBoundingClientRect();
  help.style.left = `${Math.max(16, Math.min(at.left, (globalThis.innerWidth ?? 0) - help.offsetWidth - 16))}px`;
  help.style.top = `${at.bottom + 6}px`;
}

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
  // The background search for panels other integrations know: its own switch and status row.
  #search = null; #searchSaving = false; #searchResult = null;
  // The Gestures card: the map Panel Assistant sent; rows added but not yet given an action; choices on
  // their way, by trigger; requests waiting their turn, one per row or reset; the open help; where focus
  // returns after a row is rebuilt; and the panel list that last asked which panels differ.
  #gestures = null; #gestureAsked = 0; #gestureShown = 0; #gestureDrafts = new Set(); #gestureChosen = new Map(); #gestureQueue = new Map();
  #gestureSaving = false; #gestureResult = null; #gestureHelp = null; #gestureFocus = null; #gestureRoster = null;
  // The Voice card: what Panel Assistant sent, the request order, its own reveal and its status line.
  #voice = null; #voiceAsked = 0; #voiceShown = 0; #voiceRevealed = false; #voiceSaving = false; #voiceResult = null; #voiceQueue = [];
  // What Home Assistant last sent, and each tick whose save has not been answered yet. A tick is a change to one
  // word: its save is built when it is sent, from the words Home Assistant then keeps, so a tick never undoes an
  // Add, Remove or another tick that was answered in between; the card shows the kept words with these ticks applied.
  #voiceKept = null; #voiceTicks = [];
  // The gesture chosen under Add, shown with its drawing and an Add button until added.
  #gestureAdding = null;
  // The Built-in renderer card: the view Panel Assistant sent, values on their way by key, requests
  // waiting their turn (one per setting or reset), and whether its own reveal is open.
  #renderer = null; #rendererAsked = 0; #rendererShown = 0; #rendererChosen = new Map(); #rendererQueue = new Map();
  #rendererSaving = false; #rendererResult = null; #rendererRevealed = false;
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
    // Every card wall in the view (Settings, Backups) keeps its columns on one top edge as its cards change.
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
    this.#$('gesture-help-close').addEventListener('click', () => this.#gestureHelpFor(null));
    this.#$('gesture-help').addEventListener('keydown', event => { if (event?.key === 'Escape') this.#gestureHelpFor(null); });
    // A renderer setting applies when it is committed: a menu or switch on change, the minutes on change.
    this.#$('renderer-theme').addEventListener('change', event => this.#chooseRenderer('dashboard_theme', event?.target?.value ?? this.#$('renderer-theme').value));
    this.#$('renderer-idle').addEventListener('change', () => this.#chooseIdle());
    for (const key of RENDERER_ADVANCED) {
      const box = this.#$(RENDERER_CONTROLS[key]);
      box.addEventListener('change', () => this.#chooseRenderer(key, box.checked === true));
    }
    this.#$('renderer-more').addEventListener('click', () => { this.#rendererRevealed = !this.#rendererRevealed; this.render(); });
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
    this.#$('search-on').addEventListener('change', () => this.#saveSearch());
    this.#$('voice-more').addEventListener('click', () => { this.#voiceRevealed = !this.#voiceRevealed; this.render(); });
    this.#$('voice-dismiss').addEventListener('click', () => this.#queueVoice({ type: 'panel_assistant/voice/dismiss' }));
    this.#$('voice-stop').addEventListener('change', () => this.#queueVoice({ type: 'panel_assistant/voice/set', stop_word: this.#$('voice-stop').checked === true }));
    // The picker opens from the button's own click, which every browser counts as the user's gesture.
    this.#$('voice-add-button').addEventListener('click', () => {
      const chosen = this.#$('voice-add').value;
      if (chosen === 'import') this.#$('voice-file').click();
      else if (chosen) this.#queueVoice({ type: 'panel_assistant/voice/add', wake_word: chosen }, 'voiceAdding');
    });
    this.#$('voice-file').addEventListener('change', event => this.#importVoice(event?.target?.files ?? this.#$('voice-file').files));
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
      this.#loadGestures();
      this.#loadVoice();
      this.#loadRenderer();
      await this.#loadSearch();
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
    const moved = this.#gestureRoster !== null && connected !== this.#gestureRoster;
    this.#gestureRoster = connected;
    if (!this.#active) return;
    // A panel added, renamed or removed changes the Backups list (a removed panel's backups stay, marked removed).
    const roster = JSON.stringify((Array.isArray(rows) ? rows : []).map(row => [row?.entry_id, row?.title]));
    // The first list only seeds the comparison: opening the tab has just read the backups.
    if (roster !== this.#roster) { const first = this.#roster === null; this.#roster = roster; if (!first && this.#tab === 'backups') this.#backups.load(); }
    if (this.#tab === 'settings' || this.#tab === 'logs') this.#loadPolicy();
    if (this.#tab === 'settings' && moved) { this.#loadGestures(); this.#loadVoice(); this.#loadRenderer(); }
  }

  // Home Assistant says what one tab shows has changed: `logs` (the fleet log policy), `search`
  // (the known-panel search switch), `gestures` (the fleet gesture map) or `profiles` (the profile library).
  changed(topic) {
    if (!this.#active) return;
    if (topic === 'logs' && (this.#tab === 'settings' || this.#tab === 'logs')) this.#loadPolicy();
    else if (topic === 'search' && this.#tab === 'settings') this.#loadSearch();
    else if (topic === 'gestures' && this.#tab === 'settings') this.#loadGestures();
    else if (topic === 'voice' && this.#tab === 'settings') this.#loadVoice();
    else if (topic === 'renderer' && this.#tab === 'settings') this.#loadRenderer();
    else if (topic === 'profiles' && this.#tab === 'profiles') this.#profiles.changed();
    else if (topic === 'backups' && this.#tab === 'backups') this.#backups.load();
  }

  async #loadSearch() {
    try {
      const search = await this.#host.hass().callWS({ type: 'panel_assistant/known_panel_search' });
      if (this.#active && typeof search?.enabled === 'boolean') {
        this.#search = search;
        if (!this.#searchSaving) this.#$('search-on').checked = search.enabled;
      }
    } catch { /* An older Panel Assistant has no such setting; the card stays hidden. */ }
    this.render();
  }

  async #loadGestures() {
    try {
      const asked = ++this.#gestureAsked;
      const view = await this.#host.hass().callWS({ type: 'panel_assistant/gestures' });
      if (this.#active) this.#showGestures(asked, view);
    } catch { /* An older Panel Assistant keeps no gesture map; the card stays hidden. */ }
    this.render();
  }

  async #loadVoice() {
    try {
      const asked = ++this.#voiceAsked;
      const view = await this.#host.hass().callWS({ type: 'panel_assistant/voice' });
      if (this.#active) this.#showVoice(asked, view);
    } catch { /* An older Panel Assistant keeps no central voice settings; the card stays hidden. */ }
    this.render();
  }

  #showVoice(asked, view) {
    if (asked < this.#voiceShown || !validVoice(view)) return;
    this.#voiceShown = asked;
    this.#voiceKept = view;
    this.#voice = { ...view, wake_words: this.#ticked(view.wake_words, this.#voiceTicks) };
  }

  // The kept words with ticks applied in order, in the order the words are listed.
  #ticked(words, ticks) {
    const chosen = new Set(words);
    for (const { word, on } of ticks) on ? chosen.add(word) : chosen.delete(word);
    const order = (this.#voiceKept?.words ?? []).map(item => item.id);
    const place = id => (order.includes(id) ? order.indexOf(id) : order.length);
    return [...chosen].sort((a, b) => place(a) - place(b));
  }

  #queueVoice(message, busy = 'saving') {
    this.#voiceQueue.push([message, busy]);
    this.#sendVoice();
  }

  // One request at a time, in the order chosen.
  async #sendVoice() {
    const hass = this.#host.hass();
    if (this.#voiceSaving || !hass?.callWS) return;
    this.#voiceSaving = true;
    while (this.#voiceQueue.length) {
      const [queued, busy] = this.#voiceQueue.shift();
      const tick = typeof queued === 'function' ? queued : null;
      const message = tick ? tick() : queued;
      this.#voiceResult = { kind: 'busy', key: busy };
      this.render();
      try {
        const asked = ++this.#voiceAsked;
        const reply = await hass.callWS(message);
        if (tick) this.#voiceTicks = this.#voiceTicks.filter(item => item.send !== tick);
        this.#showVoice(asked, reply);
        this.#voiceResult = message.type.endsWith('/dismiss') ? null : { kind: 'ok', key: 'voiceSaved' };
      } catch (error) {
        this.#voiceResult = { kind: 'error', key: VOICE_ERRORS[error?.code] ?? 'errorFailed', reason: String(error?.message ?? '') };
        // A refused change leaves the boxes as Home Assistant kept them.
        const result = this.#voiceResult;
        if (tick) this.#voiceTicks = this.#voiceTicks.filter(item => item.send !== tick);
        await this.#loadVoice();
        this.#voiceResult = result;
      }
    }
    this.#voiceSaving = false;
    this.render();
  }

  // A trained wake word is its .json manifest and its .tflite model, chosen together.
  async #importVoice(files) {
    const list = Array.from(files ?? []);
    const manifest = list.find(file => /\.json$/i.test(file.name));
    const model = list.find(file => /\.tflite$/i.test(file.name));
    this.#$('voice-file').value = '';
    if (!manifest || !model || list.length !== 2) {
      this.#voiceResult = { kind: 'error', key: 'voiceImportFiles' };
      this.render();
      return;
    }
    try {
      this.#queueVoice({ type: 'panel_assistant/voice/import', name: manifest.name, manifest: await manifest.text(), model: await base64(model) }, 'voiceAdding');
    } catch {
      this.#voiceResult = { kind: 'error', key: 'errorFailed' };
      this.render();
    }
  }

  #chooseVoiceWords(word, on) {
    const item = { word, on };
    // Sent in turn, so every earlier tick has been answered and is part of the kept words by then.
    item.send = () => ({ type: 'panel_assistant/voice/set', wake_words: this.#ticked(this.#voiceKept.wake_words, [item]) });
    this.#voiceTicks.push(item);
    this.#voice = { ...this.#voice, wake_words: this.#ticked(this.#voiceKept.wake_words, this.#voiceTicks) };
    this.#queueVoice(item.send);
  }

  // The card follows the Configure page's remembered view, plus its own reveal, as the app's cards do.
  #renderVoice(messages) {
    const view = this.#voice;
    const card = this.#$('voice-card');
    setHidden(card, !view?.visible);
    if (!view) return;
    const advanced = this.#host.advanced?.() === true;
    const open = advanced || this.#voiceRevealed;
    setAttr(card, 'class', open ? 'card vcard show-adv' : 'card vcard');
    const more = this.#$('voice-more');
    setHidden(more, advanced);
    setAttr(more, 'aria-expanded', String(open));
    setText(more, open ? messages.voiceHideAdvanced : formatFrontendMessage(messages.voiceShowAdvanced, { count: VOICE_ADVANCED }));
    for (const id of ['voice-add-mark', 'voice-stop-mark']) { setAttr(this.#$(id), 'aria-label', messages.voiceAdvancedMark); setText(this.#$(id), '◆'); }
    setAttr(this.#$('voice-chips'), 'aria-label', messages.voiceWords);
    setAttr(this.#$('voice-list'), 'aria-label', messages.voiceListLabel);
    const chosen = new Set(view.wake_words);
    const words = view.words.filter(word => typeof word?.id === 'string' && typeof word.phrase === 'string');
    const language = this.#host.hass()?.language;
    keyedRows(this.#$('voice-chips'), words, word => word.id, word => JSON.stringify([word, chosen.has(word.id)]), word => {
      const box = element('input', { type: 'checkbox', id: `voice-chip-${word.id}` });
      box.checked = chosen.has(word.id);
      box.addEventListener('change', () => this.#chooseVoiceWords(word.id, box.checked === true));
      const chip = element('label', { class: 'vw-chip' });
      chip.append(box, element('span', {}, word.phrase));
      return chip;
    });
    const pipelines = view.assist_pipelines.filter(row => typeof row?.id === 'string' && typeof row.name === 'string');
    const rows = [{ head: true }, ...words];
    keyedRows(this.#$('voice-list'), rows, row => row.head ? 'head' : row.id,
      row => JSON.stringify([row, chosen.has(row.id), view.pipelines[row.id] ?? '', pipelines, language]), row => {
        if (row.head) {
          const head = element('div', { class: 'vw-hrow', 'aria-hidden': 'true' });
          head.append(element('span', { class: 'vw-name' }, messages.voiceWordHeader), element('span', {}, messages.voiceStarts));
          return head;
        }
        const line = element('div', { class: 'vw-row', id: `voice-row-${row.id}` });
        const box = element('input', { type: 'checkbox', id: `voice-word-${row.id}`, 'aria-label': formatFrontendMessage(messages.voiceListenFor, { word: row.phrase }) });
        box.checked = chosen.has(row.id);
        box.addEventListener('change', () => this.#chooseVoiceWords(row.id, box.checked === true));
        const name = element('div', { class: 'vw-name' });
        name.append(element('b', {}, row.phrase));
        if (row.source === 'community' || row.source === 'own') {
          const small = element('small', {}, `${row.source === 'community' ? messages.voiceCommunity : messages.voiceOwn} · `);
          const remove = element('button', { class: 'linkbtn', type: 'button', id: `voice-remove-${row.id}`,
            'aria-label': formatFrontendMessage(messages.voiceRemoveLabel, { word: row.phrase }) }, messages.voiceRemove);
          remove.addEventListener('click', () => this.#queueVoice({ type: 'panel_assistant/voice/remove', wake_word: row.id }));
          small.append(remove);
          name.append(small);
        }
        const current = view.pipelines[row.id] ?? '';
        const select = element('select', { id: `voice-pipeline-${row.id}`, 'aria-label': formatFrontendMessage(messages.voicePipelineFor, { word: row.phrase }) });
        select.append(option('', messages.voicePreferred), ...pipelines.map(pipeline => option(pipeline.id, pipeline.name)));
        // A pipeline Home Assistant no longer has stays shown under its id.
        if (current && !pipelines.some(pipeline => pipeline.id === current)) select.append(option(current, current));
        select.value = current;
        select.disabled = !chosen.has(row.id);
        select.addEventListener('change', () => this.#queueVoice({ type: 'panel_assistant/voice/set', wake_word: row.id, pipeline: select.value }));
        const control = element('div', { class: 'vw-ctl' });
        control.append(select);
        line.append(box, name, control);
        return line;
      });
    const add = this.#$('voice-add');
    const community = view.community.filter(row => typeof row?.id === 'string' && typeof row.phrase === 'string');
    const signature = JSON.stringify([community, language]);
    if (add.dataset?.signature !== signature) {
      const value = add.value;
      add.replaceChildren();
      if (community.length) {
        const group = element('optgroup', { label: messages.voiceCommunity });
        group.append(...community.map(row => option(row.id, row.phrase)));
        add.append(group);
      }
      const own = element('optgroup', { label: messages.voiceOwn });
      own.append(option('import', messages.voiceImport));
      add.append(own);
      add.value = value;
      if (!add.value) add.value = community[0]?.id ?? 'import';
      if (add.dataset) add.dataset.signature = signature;
    }
    if (!this.#voiceSaving) this.#$('voice-stop').checked = view.stop_word === true;
    // Shown once, until the owner dismisses it.
    const differed = view.differed.filter(row => typeof row?.panel === 'string');
    setHidden(this.#$('voice-differed'), differed.length === 0);
    const differs = differed.map(row => {
      const parts = [];
      if (row.gains?.length) parts.push(formatFrontendMessage(messages.voiceDifferedAdds, { words: row.gains.join(', ') }));
      if (row.loses?.length) parts.push(formatFrontendMessage(messages.voiceDifferedDrops, { words: row.loses.join(', ') }));
      return `${row.panel} (${parts.join('; ')})`;
    });
    setText(this.#$('voice-differed-text'), differed.length ? `${messages.voiceDiffered} ${differs.join(', ')}.` : '');
    const status = view.status;
    const lines = [];
    if (!view.seeded) lines.push(['', messages.voiceUnseeded]);
    else if (Array.isArray(status.following) && status.following.length) {
      lines.push(['ok', status.following.length === 1 ? messages.voiceFollowingOne : formatFrontendMessage(messages.voiceFollowing, { count: status.following.length })]);
    }
    for (const row of Array.isArray(status.installing) ? status.installing : []) {
      if (typeof row?.panel === 'string' && Array.isArray(row.words)) lines.push(['warn', formatFrontendMessage(messages.voiceInstalling, { words: row.words.join(', '), panel: row.panel })]);
    }
    for (const panel of Array.isArray(status.cannot_follow) ? status.cannot_follow : []) {
      if (typeof panel === 'string') lines.push(['warn', formatFrontendMessage(messages.voiceCannotFollow, { panel })]);
    }
    keyedRows(this.#$('voice-status'), lines, line => line.join('\n'), () => '', ([kind, text]) => element('span', kind ? { class: kind } : {}, text));
    setHidden(this.#$('voice-status'), lines.length === 0);
    const result = this.#$('voice-result');
    const resultText = this.#voiceResult ? formatFrontendMessage(messages[this.#voiceResult.key] ?? '', { reason: this.#voiceResult.reason ?? '' }) : '';
    setText(result, resultText);
    setHidden(this.#$('row-voice-result'), !this.#voiceResult);
    setAttr(result, 'data-kind', this.#voiceResult ? this.#voiceResult.kind : null);
  }

  // A view answers the request that fetched it; one asked earlier than the view on show is stale (a slow
  // load overtaken by a save) and is dropped.
  async #loadRenderer() {
    try {
      const asked = ++this.#rendererAsked;
      const view = await this.#host.hass().callWS({ type: 'panel_assistant/renderer' });
      if (this.#active) this.#showRenderer(asked, view);
    } catch { /* An older Panel Assistant keeps no renderer settings; the card stays hidden. */ }
    this.render();
  }

  // An answer older than the one shown is dropped.
  #showRenderer(asked, view) {
    if (asked < this.#rendererShown || !validRenderer(view)) return;
    this.#rendererShown = asked;
    this.#renderer = view;
  }

  #chooseIdle() {
    const input = this.#$('renderer-idle');
    const text = String(input.value ?? '').trim();
    const minutes = /^\d+$/.test(text) ? Number(text) : NaN;
    if (!Number.isInteger(minutes) || minutes > RENDERER_MAX_IDLE) {
      this.#rendererResult = { kind: 'error', key: 'rendererIdleInvalid' };
      input.value = String(this.#rendererValue('dashboard_idle_return_min'));
      this.render();
      return;
    }
    this.#chooseRenderer('dashboard_idle_return_min', minutes);
  }

  #chooseRenderer(key, value) {
    if (value === this.#rendererValue(key)) return;
    this.#rendererChosen.set(key, value);
    this.#queueRenderer(`set:${key}`, { type: 'panel_assistant/renderer/set', key, value });
  }

  #rendererValue(key) {
    return this.#rendererChosen.has(key) ? this.#rendererChosen.get(key) : this.#renderer?.values?.[key];
  }

  #queueRenderer(key, message) {
    this.#rendererQueue.delete(key);
    this.#rendererQueue.set(key, message);
    this.render();
    this.#sendRenderer();
  }

  // One request at a time, in the order chosen; a later choice for the same setting replaces a waiting one.
  async #sendRenderer() {
    const hass = this.#host.hass();
    if (this.#rendererSaving || !hass?.callWS) return;
    this.#rendererSaving = true;
    while (this.#rendererQueue.size) {
      const [key, message] = this.#rendererQueue.entries().next().value;
      this.#rendererQueue.delete(key);
      this.#rendererResult = { kind: 'busy', key: 'saving' };
      this.render();
      try {
        const asked = ++this.#rendererAsked;
        this.#showRenderer(asked, await hass.callWS(message));
        this.#rendererResult = { kind: 'ok', key: message.entry_id ? 'rendererResetDone' : 'rendererSaved' };
      } catch (error) {
        this.#rendererResult = { kind: 'error', key: RENDERER_ERRORS[error?.code] ?? 'errorFailed' };
      }
      if (message.value !== undefined && !this.#rendererQueue.has(key)) this.#rendererChosen.delete(message.key);
      this.render();
    }
    this.#rendererSaving = false;
  }

  #rendererText(key, value, messages) {
    if (key === 'dashboard_theme') return messages[RENDERER_THEMES[value]] ?? String(value);
    if (typeof value === 'boolean') return value ? messages.rendererOn : messages.rendererOff;
    return String(value);
  }

  // The card follows the Configure page's remembered view, plus its own reveal, as the app's cards do.
  // Panel names reach the page only as text.
  #renderRenderer(messages) {
    const view = this.#renderer;
    const card = this.#$('renderer-card');
    setHidden(card, !view || view.panels === 0);
    const result = this.#$('renderer-result');
    setText(result, this.#rendererResult ? messages[this.#rendererResult.key] : '');
    setHidden(this.#$('row-renderer-result'), !this.#rendererResult);
    setAttr(result, 'data-kind', this.#rendererResult ? this.#rendererResult.kind : null);
    if (!view) return;
    const advanced = this.#host.advanced?.() === true;
    const open = advanced || this.#rendererRevealed;
    setAttr(card, 'class', open ? 'card vcard rc show-adv' : 'card vcard rc');
    const more = this.#$('renderer-more');
    setHidden(more, advanced);
    setAttr(more, 'aria-expanded', String(open));
    setText(more, open ? messages.rendererHideAdvanced : formatFrontendMessage(messages.rendererShowAdvanced, { count: RENDERER_ADVANCED.length }));
    // An advanced setting's label keeps its last word and the advanced mark together.
    for (const key of RENDERER_ADVANCED) {
      const id = RENDERER_CONTROLS[key];
      const words = String(messages[RENDERER_LABELS[key]] ?? '').split(' ');
      const last = words.pop();
      setText(this.#$(`label-${id}`), words.length ? `${words.join(' ')} ` : '');
      setText(this.#$(`tail-${id}`), last);
      setAttr(this.#$(`mark-${id}`), 'aria-label', messages.rendererAdvancedMark);
      setText(this.#$(`mark-${id}`), '◆');
    }
    const theme = this.#$('renderer-theme');
    const themes = JSON.stringify([Object.keys(RENDERER_THEMES), this.#host.hass()?.language]);
    if (theme.rendererThemes !== themes) {
      theme.replaceChildren(...Object.entries(RENDERER_THEMES).map(([value, key]) => option(value, messages[key])));
      theme.rendererThemes = themes;
    }
    theme.value = this.#rendererValue('dashboard_theme');
    const idle = this.#$('renderer-idle');
    // The minutes being typed are left alone until they are committed.
    if (this.#root.activeElement !== idle) idle.value = String(this.#rendererValue('dashboard_idle_return_min'));
    for (const key of RENDERER_ADVANCED) this.#$(RENDERER_CONTROLS[key]).checked = this.#rendererValue(key) === true;
    const names = list => list.filter(name => typeof name === 'string').join(', ');
    const ambientOff = view.ambient_off.filter(name => typeof name === 'string');
    const ambient = this.#$('renderer-ambient-note');
    setHidden(ambient, this.#rendererValue('dashboard_theme') !== 'Ambient' || ambientOff.length === 0);
    setText(ambient, formatFrontendMessage(ambientOff.length === 1 ? messages.rendererAmbientNoteOne : messages.rendererAmbientNoteMany, { panels: names(ambientOff) }));
    // Only worth saying when some panel that answered has no Android bars to hide.
    const bars = this.#$('renderer-bars-note');
    setHidden(bars, view.bars >= view.read);
    setText(bars, formatFrontendMessage(view.bars === 1 ? messages.rendererBarsNoteOne : messages.rendererBarsNoteMany, { count: view.bars }));
    for (const key of RENDERER_KEYS) {
      const label = messages[RENDERER_LABELS[key]] ?? key;
      const differs = (Array.isArray(view.differs[key]) ? view.differs[key] : [])
        .filter(row => typeof row?.entry_id === 'string' && typeof row.panel === 'string' && row.value !== undefined);
      keyedRows(this.#$(`renderer-differs-${key}`), differs, row => row.entry_id, row => JSON.stringify([row, this.#host.hass()?.language]), row => {
        const line = element('small', { class: 'cfg-row-message' });
        const reset = element('button', {
          class: 'linkbtn', type: 'button', id: `renderer-reset-${key}-${row.entry_id}`,
          'aria-label': formatFrontendMessage(messages.rendererResetLabel, { setting: label, panel: row.panel }),
        }, messages.gestureReset);
        reset.addEventListener('click', () => this.#queueRenderer(`reset:${row.entry_id}:${key}`,
          { type: 'panel_assistant/renderer/reset', entry_id: row.entry_id, key }));
        line.append(element('span', { class: 'pill dot' }, messages.gestureDiffers),
          element('span', {}, `${formatFrontendMessage(messages.rendererDiffersLine, { panel: row.panel, value: this.#rendererText(key, row.value, messages) })} `),
          reset);
        return line;
      });
    }
    const older = view.older.filter(name => typeof name === 'string');
    setText(this.#$('renderer-following'), view.following
      ? formatFrontendMessage(view.following === 1 ? messages.rendererFollowingOne : messages.rendererFollowingMany, { count: view.following }) : '');
    setHidden(this.#$('renderer-following'), !view.following);
    setText(this.#$('renderer-older'), older.length
      ? formatFrontendMessage(older.length === 1 ? messages.rendererOlderOne : messages.rendererOlderMany, { panels: names(older) }) : '');
    setHidden(this.#$('renderer-older'), older.length === 0);
    // Panels that follow these settings but have not reported applying these values are never counted as using them.
    const pending = view.pending.filter(name => typeof name === 'string');
    setText(this.#$('renderer-pending'), pending.length
      ? formatFrontendMessage(pending.length === 1 ? messages.rendererPendingOne : messages.rendererPendingMany, { panels: names(pending) }) : '');
    setHidden(this.#$('renderer-pending'), pending.length === 0);
    setHidden(this.#$('renderer-status'), !view.following && pending.length === 0 && older.length === 0);
  }

  #showGestures(asked, view) {
    if (asked < this.#gestureShown || !validGestures(view)) return;
    this.#gestureShown = asked;
    this.#gestures = view;
  }

  // A row's menu choice binds its trigger for every panel.
  #chooseGesture(trigger, action) {
    if (action === 'none') this.#gestureDrafts.delete(trigger);
    this.#gestureChosen.set(trigger, action);
    this.#gestureFocus = action === 'none' ? 'add' : trigger;
    this.#queueGesture(`set:${trigger}`, { type: 'panel_assistant/gestures/set', trigger, action });
  }

  #removeGesture(trigger) {
    this.#gestureDrafts.delete(trigger);
    this.#gestureChosen.set(trigger, 'none');
    this.#gestureFocus = 'add';
    this.#queueGesture(`set:${trigger}`, { type: 'panel_assistant/gestures/set', trigger, action: 'none', removed: true });
  }

  #queueGesture(key, message) {
    this.#gestureQueue.delete(key);
    this.#gestureQueue.set(key, message);
    // The row shows the choice at once, whether or not a request is already on its way.
    this.render();
    this.#sendGestures();
  }

  // One request at a time, in the order chosen, so two quick changes cannot reach Panel Assistant out of
  // order; a second choice on one row replaces the first while it waits.
  async #sendGestures() {
    const hass = this.#host.hass();
    if (this.#gestureSaving || !hass?.callWS) return;
    this.#gestureSaving = true;
    while (this.#gestureQueue.size) {
      const [key, message] = this.#gestureQueue.entries().next().value;
      this.#gestureQueue.delete(key);
      this.#gestureResult = { kind: 'busy', key: 'saving' };
      this.render();
      try {
        const asked = ++this.#gestureAsked;
        const { removed, ...request } = message;
        this.#showGestures(asked, await hass.callWS(request));
        this.#gestureResult = { kind: 'ok', key: message.entry_id ? 'gestureResetDone' : removed ? 'gestureRemoved' : 'gestureSaved' };
      } catch (error) {
        this.#gestureResult = { kind: 'error', key: GESTURE_ERRORS[error?.code] ?? 'errorFailed' };
      }
      // Once no later choice for the row waits, it shows what Panel Assistant holds.
      if (message.action !== undefined && !this.#gestureQueue.has(key)) {
        this.#gestureChosen.delete(message.trigger);
        if (this.#gestures?.bindings?.[message.trigger] === message.action) this.#gestureDrafts.delete(message.trigger);
      }
    }
    this.#gestureSaving = false;
    this.render();
  }

  #gestureHelpFor(trigger, button = null) {
    this.#gestureHelp = trigger;
    const messages = this.#messages;
    if (trigger !== null) {
      setText(this.#$('gesture-help-title'), messages[gestureKey('Trigger', trigger)] ?? trigger);
      setText(this.#$('gesture-help-text'), messages[gestureKey('Desc', trigger)] ?? '');
      // How the gesture is done, drawn by the app's own gesture-animation.js (synced by sync-tokens.mjs).
      const drawing = PaneldGestureAnimation.svg(document, trigger, messages[gestureKey('Trigger', trigger)] ?? trigger);
      this.#$('gesture-help-drawing').replaceChildren(...(drawing ? [drawing] : []));
    }
    showHelp(this.#$('gesture-help'), button, trigger !== null);
    this.render();
  }

  // The card lists the gestures that do something, any a panel differs on, and rows just added; the
  // last row adds one of the rest. A row is rebuilt only when what it shows changed.
  #renderGestures(messages) {
    const view = this.#gestures;
    setHidden(this.#$('gesture-card'), !view);
    const result = this.#$('gesture-result');
    setText(result, this.#gestureResult ? messages[this.#gestureResult.key] : '');
    setHidden(this.#$('row-gesture-result'), !this.#gestureResult);
    setAttr(result, 'data-kind', this.#gestureResult ? this.#gestureResult.kind : null);
    setAttr(this.#$('gesture-help-close'), 'aria-label', messages.close);
    setText(this.#$('gesture-help-close'), '×');
    if (!view) return;
    // Off: left to the dashboard (a panel that differs may say so). Nothing: caught and ignored.
    const texts = new Map([['none', messages.gestureOff], ['ignore', messages.gestureNothing]]);
    const ha = new Set();
    const groups = [];
    for (const { group, options } of view.menu) {
      const entries = (Array.isArray(options) ? options : []).filter(choice => typeof choice?.action === 'string').map(choice => {
        const text = typeof choice.name === 'string'
          ? formatFrontendMessage(messages[gestureKey('Target', group)] ?? '{name}', { name: choice.name })
          : messages[gestureKey('Action', choice.action)] ?? choice.action;
        texts.set(choice.action, text);
        if (choice.ha === true) ha.add(choice.action);
        return [choice.action, text];
      });
      if (entries.length) groups.push([messages[gestureKey('Group', group)] ?? String(group), entries]);
    }
    const value = trigger => this.#gestureChosen.get(trigger) ?? view.bindings[trigger] ?? 'none';
    const differs = trigger => (Array.isArray(view.differs[trigger]) ? view.differs[trigger] : [])
      .filter(row => typeof row?.entry_id === 'string' && typeof row.panel === 'string' && typeof row.action === 'string');
    const shown = view.triggers.filter(trigger => value(trigger) !== 'none' || differs(trigger).length || this.#gestureDrafts.has(trigger));
    const free = view.triggers.filter(trigger => !shown.includes(trigger));
    const menu = JSON.stringify([groups, this.#host.hass()?.language]);
    const selects = new Map();
    if (!free.includes(this.#gestureAdding)) this.#gestureAdding = null;
    const items = [...shown.map(trigger => ({ trigger, current: value(trigger), differs: differs(trigger) })),
      { trigger: null, free, adding: this.#gestureAdding }];
    const rows = keyedRows(this.#$('gesture-rows'), items, item => item.trigger ?? 'add',
      item => JSON.stringify([item, menu, item.trigger !== null && this.#gestureHelp === item.trigger]),
      item => item.trigger === null ? this.#gestureAddRow(item, messages) : this.#gestureRow(item, messages, groups, texts, ha));
    for (const row of rows) selects.set(row.rowKey, row.gestureSelect);
    // A rebuilt row's menu is a new element: focus goes back to it, or to Add once a row is removed.
    if (this.#gestureFocus !== null) {
      selects.get(this.#gestureFocus)?.focus?.();
      this.#gestureFocus = null;
    }
  }

  #gestureRow({ trigger, current, differs }, messages, groups, texts, ha) {
    const name = messages[gestureKey('Trigger', trigger)] ?? trigger;
    const words = name.split(' ');
    const last = words.pop();
    const head = element('span');
    if (words.length) head.append(element('span', {}, `${words.join(' ')} `));
    // The label's last word and its help button never wrap apart.
    const tail = element('span', { class: 'flabel-tail' }, last);
    const info = element('button', {
      class: 'info-btn', type: 'button', id: `gesture-info-${trigger}`, 'aria-controls': 'gesture-help',
      'aria-expanded': String(this.#gestureHelp === trigger), 'aria-label': formatFrontendMessage(messages.gestureAbout, { gesture: name }),
    });
    info.addEventListener('click', () => this.#gestureHelpFor(this.#gestureHelp === trigger ? null : trigger, info));
    tail.append(info);
    head.append(tail);
    const label = element('div', { class: 'flabel' });
    label.append(head, element('small', { class: 'fsum' }, messages[gestureKey('Desc', trigger)] ?? ''));
    const chosen = texts.get(current) ?? current;
    // Shown whatever the Descriptions switch says: it is the setting itself, not narrative.
    if (chosen.length > FULL_NAME_AFTER) label.append(element('small', { class: 'gesture-full' }, chosen));
    if (ha.has(current)) label.append(element('small', { class: 'fsum' }, messages.gestureRunsInHa));
    if (current === 'ignore') label.append(element('small', { class: 'fsum' }, messages.gestureIgnoreNote));
    // Remove hands the gesture back to the dashboard on every panel: All panels stops catching it. A link in
    // the row's status line, as the panel's own Gestures card resets a choice, so the menu keeps its line.
    const remove = element('button', {
      class: 'linkbtn', type: 'button', id: `gesture-remove-${trigger}`,
      'aria-label': formatFrontendMessage(messages.gestureRemoveLabel, { gesture: name }),
    }, messages.gestureRemove);
    remove.addEventListener('click', () => this.#removeGesture(trigger));
    const removeLine = element('small', { class: 'cfg-row-message gesture-remove' });
    removeLine.append(remove);
    // A row shown only because a panel differs has nothing of All panels' own to remove.
    if (current !== 'none' || this.#gestureDrafts.has(trigger)) label.append(removeLine);
    const exceptions = element('ul', { class: 'gesture-exceptions' });
    for (const differ of differs) {
      const line = element('li', { class: 'cfg-row-message' });
      const reset = element('button', {
        class: 'linkbtn', type: 'button', id: `gesture-reset-${trigger}-${differ.entry_id}`,
        'aria-label': formatFrontendMessage(messages.gestureResetLabel, { gesture: name, panel: differ.panel }),
      }, messages.gestureReset);
      reset.addEventListener('click', () => this.#queueGesture(`reset:${differ.entry_id}:${trigger}`,
        { type: 'panel_assistant/gestures/reset', entry_id: differ.entry_id, trigger }));
      line.append(element('span', { class: 'pill dot' }, messages.gestureDiffers),
        element('span', {}, `${formatFrontendMessage(messages.gestureDiffersLine, { panel: differ.panel, action: texts.get(differ.action) ?? differ.action })} `),
        reset);
      exceptions.append(line);
    }
    const select = element('select', { class: 'pkgsel', id: `gesture-select-${trigger}`, 'aria-label': name });
    // A row with no action yet (just added, or shown for a panel that differs) asks for one; Remove, not the
    // menu, hands a gesture back to the dashboard.
    if (current === 'none') {
      const ask = option('none', messages.gestureChoose);
      ask.disabled = true;
      select.append(ask);
    }
    // A wave takes no touch from the dashboard, so catching it to ignore it would be the same as leaving it.
    if (trigger !== 'wave' || current === 'ignore') select.append(option('ignore', messages.gestureNothing));
    for (const [groupLabel, entries] of groups) {
      const group = element('optgroup', { label: groupLabel });
      group.append(...entries.map(([action, text]) => option(action, text)));
      select.append(group);
    }
    select.value = current;
    select.addEventListener('change', event => {
      const action = event?.target?.value ?? select.value;
      if (action !== current) this.#chooseGesture(trigger, action);
    });
    const control = element('div', { class: 'fctl' });
    control.append(select);
    const row = element('div', { class: 'frow', id: `gesture-${trigger}` });
    row.append(label, control);
    if (differs.length) row.append(exceptions);
    row.gestureSelect = select;
    return row;
  }

  // Choosing a gesture to add shows how it is done and an Add button; Add shows its row asking for an action,
  // and nothing is saved until one is chosen there.
  #gestureAddRow({ free, adding }, messages) {
    const select = element('select', { id: 'gesture-add-select', 'aria-label': messages.gestureAdd });
    select.append(option('', messages.gestureChoose), ...free.map(trigger => option(trigger, messages[gestureKey('Trigger', trigger)] ?? trigger)));
    select.value = adding ?? '';
    select.addEventListener('change', event => {
      const trigger = event?.target?.value ?? select.value;
      this.#gestureAdding = free.includes(trigger) ? trigger : null;
      this.#gestureFocus = 'add';
      this.render();
    });
    const label = element('div', { class: 'flabel' });
    label.append(element('span', {}, messages.gestureAdd), element('small', { class: 'fsum' }, messages.gestureAddDesc));
    const control = element('div', { class: 'fctl' });
    control.append(select);
    const row = element('div', { class: 'frow', id: 'gesture-add' });
    row.append(label, control);
    if (adding) {
      const name = messages[gestureKey('Trigger', adding)] ?? adding;
      const go = element('button', { class: 'pbtn primary', type: 'button', id: 'gesture-add-go' }, messages.gestureAddButton);
      go.addEventListener('click', () => {
        this.#gestureAdding = null;
        this.#gestureDrafts.add(adding);
        this.#gestureFocus = adding;
        this.render();
      });
      const text = element('div');
      text.append(element('p', {}, messages[gestureKey('Desc', adding)] ?? ''), go);
      const preview = element('div', { class: 'gesture-preview', id: 'gesture-add-preview' });
      const drawing = PaneldGestureAnimation.svg(document, adding, name);
      if (drawing) preview.append(drawing);
      preview.append(text);
      row.append(preview);
    }
    row.hidden = free.length === 0;
    row.gestureSelect = select;
    return row;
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

  async #saveSearch() {
    const hass = this.#host.hass();
    if (!hass?.callWS || this.#searchSaving) return;
    this.#searchSaving = true;
    this.#searchResult = { kind: 'busy', key: 'saving' };
    this.render();
    try {
      this.#search = await hass.callWS({ type: 'panel_assistant/known_panel_search/set', enabled: this.#$('search-on').checked === true });
      this.#searchResult = { kind: 'ok', key: 'searchSaved' };
    } catch {
      this.#searchResult = { kind: 'error', key: 'errorFailed' };
    } finally {
      this.#searchSaving = false;
    }
    if (this.#search) this.#$('search-on').checked = this.#search.enabled === true;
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
    setHidden(this.#$('search-card'), !this.#search);
    setAttr(this.#$('all-settings-cards'), 'class', this.#$('all-desc').checked === false ? 'cards cfg-nosum' : 'cards');
    this.#renderGestures(messages);
    this.#renderVoice(messages);
    this.#renderRenderer(messages);
    const searchResult = this.#$('search-result');
    setText(searchResult, this.#searchResult ? messages[this.#searchResult.key] : '');
    setHidden(this.#$('row-search-result'), !this.#searchResult);
    setAttr(searchResult, 'data-kind', this.#searchResult ? this.#searchResult.kind : null);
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
