// The All panels Settings card for gestures (gesture_actions.py): one row per gesture that does something, with
// its action's menu, the panels that keep their own action with a Reset each, and a last row to add another.
import PaneldGestureAnimation from './gesture-animation.mjs';
import { element, option, showHelp } from './dom-build.mjs';
import { keyedRows, setAttr, setHidden, setText } from './dom-update.mjs';
import { formatFrontendMessage, formatFrontendPlural, frontendMessages } from './frontend-localization.mjs';

const ERRORS = { panel_unavailable: 'gestureErrorPanel', gesture_reset_refused: 'gestureErrorRefused', gesture_unavailable: 'gestureErrorOldApp' };
// A chosen action whose text is longer than this is also shown in full under the label, since the menu
// cuts it short (the approved Gestures card design, version 6).
const FULL_NAME_AFTER = 20;

export const GESTURES_CSS = `/* Gestures: one menu per row, cut short with an ellipsis like the app's .pkgsel; a long choice is shown
     in full under the label; a panel that differs says so in a status line with the shared pill. */
  .all .frow select.pkgsel{min-width:0;max-width:100%;text-overflow:ellipsis}
  .all #gesture-rows select.pkgsel{width:170px;flex:0 1 auto}
  .all #gesture-rows>.frow:first-child{border-top:0}
  .all .gesture-full{color:var(--text-soft)}
  /* The panels that differ run under the row at the card's full width, each with its Reset. */
  .all .gesture-exceptions{flex:1 0 100%;margin:-4px 0 0;padding:0;list-style:none;font-size:.8em;color:var(--text-soft)}
  .all .gesture-exceptions>li{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 6px;padding:3px 0}
  .all .gesture-exceptions>li>span:nth-child(2){flex:1 1 auto}`;

export const GESTURES_MARKUP = `<section class="card" id="gesture-card" hidden><h2 id="gesture-card-title"></h2>
      <p id="gesture-older" class="vw-status" role="status" hidden></p>
      <div id="gesture-rows"></div>
      <div id="row-gesture-result" class="frow" hidden><p id="gesture-result" class="flabel muted" role="status" aria-live="polite"></p></div>
    </section>`;

export const GESTURE_HELP_MARKUP = `<div class="cfg-help" id="gesture-help" role="dialog" aria-labelledby="gesture-help-title"><div class="cfg-help-head"><b id="gesture-help-title"></b><button class="cfg-help-close" id="gesture-help-close" type="button"></button></div><div class="cfg-help-body"><div id="gesture-help-drawing"></div><p id="gesture-help-text"></p><p id="gesture-help-ha"></p></div></div>`;

// The card's fixed texts, by element id.
export const GESTURES_TEXT = { 'gesture-card-title': 'gesturesCard', 'gesture-help-ha': 'gestureHelpHa' };

// The catalogue key of a trigger's, group's or action's text: gestureTriggerTwoDown, gestureActionAreaLightsOff.
// The ids themselves, and which actions exist, come from Panel Assistant (gestures.py).
export function gestureKey(kind, id) {
  const camel = String(id).replace(/[_:]([a-z])/g, (_, letter) => letter.toUpperCase());
  return `gesture${kind}${camel.charAt(0).toUpperCase()}${camel.slice(1)}`;
}

function validGestures(view) {
  return Array.isArray(view?.triggers) && Boolean(view.bindings) && typeof view.bindings === 'object'
    && Array.isArray(view.menu) && Boolean(view.differs) && typeof view.differs === 'object';
}

export class GesturesCard {
  #root; #host;
  // The map Panel Assistant sent; rows added but not yet given an action; choices on their way, by trigger;
  // requests waiting their turn, one per row or reset; the open help; and where focus returns after a row is rebuilt.
  #view = null; #asked = 0; #shown = 0; #drafts = new Set(); #chosen = new Map(); #queue = new Map();
  #saving = false; #result = null; #help = null; #focus = null;
  // The gesture chosen under Add, shown with its drawing and an Add button until added.
  #adding = null;
  #$ = id => this.#root.querySelector(`#${id}`);

  // host: hass(), active() and render() (the whole page), as the central cards take them.
  constructor(root, host) {
    this.#root = root;
    this.#host = host;
    this.#$('gesture-help-close').addEventListener('click', () => this.#helpFor(null));
    this.#$('gesture-help').addEventListener('keydown', event => { if (event?.key === 'Escape') this.#helpFor(null); });
  }

  async load() {
    try {
      const asked = ++this.#asked;
      const view = await this.#host.hass().callWS({ type: 'panel_assistant/gestures' });
      if (this.#host.active()) this.#show(asked, view);
    } catch { /* An older Panel Assistant keeps no gesture map; the card stays hidden. */ }
    this.#host.render();
  }

  // A view answers the request that fetched it; one asked earlier than the view on show is stale (a slow
  // load overtaken by a save) and is dropped.
  #show(asked, view) {
    if (asked < this.#shown || !validGestures(view)) return;
    this.#shown = asked;
    this.#view = view;
  }

  // A row's menu choice binds its trigger for every panel.
  #choose(trigger, action) {
    if (action === 'none') this.#drafts.delete(trigger);
    this.#chosen.set(trigger, action);
    this.#focus = action === 'none' ? 'add' : trigger;
    this.#enqueue(`set:${trigger}`, { type: 'panel_assistant/gestures/set', trigger, action });
  }

  #remove(trigger) {
    this.#drafts.delete(trigger);
    this.#chosen.set(trigger, 'none');
    this.#focus = 'add';
    this.#enqueue(`set:${trigger}`, { type: 'panel_assistant/gestures/set', trigger, action: 'none', removed: true });
  }

  #enqueue(key, message) {
    this.#queue.delete(key);
    this.#queue.set(key, message);
    // The row shows the choice at once, whether or not a request is already on its way.
    this.#host.render();
    this.#send();
  }

  // One request at a time, in the order chosen, so two quick changes cannot reach Panel Assistant out of
  // order; a second choice on one row replaces the first while it waits.
  async #send() {
    const hass = this.#host.hass();
    if (this.#saving || !hass?.callWS) return;
    this.#saving = true;
    while (this.#queue.size) {
      const [key, message] = this.#queue.entries().next().value;
      this.#queue.delete(key);
      this.#result = { kind: 'busy', key: 'saving' };
      this.#host.render();
      try {
        const asked = ++this.#asked;
        const { removed, ...request } = message;
        this.#show(asked, await hass.callWS(request));
        this.#result = { kind: 'ok', key: message.entry_id ? 'gestureResetDone' : removed ? 'gestureRemoved' : 'gestureSaved' };
      } catch (error) {
        this.#result = { kind: 'error', key: ERRORS[error?.code] ?? 'errorFailed' };
      }
      // Once no later choice for the row waits, it shows what Panel Assistant holds.
      if (message.action !== undefined && !this.#queue.has(key)) {
        this.#chosen.delete(message.trigger);
        if (this.#view?.bindings?.[message.trigger] === message.action) this.#drafts.delete(message.trigger);
      }
    }
    this.#saving = false;
    this.#host.render();
  }

  #helpFor(trigger, button = null) {
    this.#help = trigger;
    const messages = frontendMessages('allPanels', this.#host.hass()?.language);
    if (trigger !== null) {
      setText(this.#$('gesture-help-title'), messages[gestureKey('Trigger', trigger)] ?? trigger);
      setText(this.#$('gesture-help-text'), messages[gestureKey('Desc', trigger)] ?? '');
      // How the gesture is done, drawn by the app's own gesture-animation.js (synced by sync-widgets.mjs).
      const drawing = PaneldGestureAnimation.svg(document, trigger, messages[gestureKey('Trigger', trigger)] ?? trigger);
      this.#$('gesture-help-drawing').replaceChildren(...(drawing ? [drawing] : []));
    }
    showHelp(this.#$('gesture-help'), button, trigger !== null);
    this.#host.render();
  }

  // The owner left Settings.
  left() { if (!this.#saving) this.#result = null; }

  // The card lists the gestures that do something, any a panel differs on, and rows just added; the
  // last row adds one of the rest. A row is rebuilt only when what it shows changed.
  render(messages) {
    const view = this.#view;
    setHidden(this.#$('gesture-card'), !view);
    const result = this.#$('gesture-result');
    setText(result, this.#result ? messages[this.#result.key] : '');
    setHidden(this.#$('row-gesture-result'), !this.#result);
    setAttr(result, 'data-kind', this.#result ? this.#result.kind : null);
    setAttr(this.#$('gesture-help-close'), 'aria-label', messages.close);
    setText(this.#$('gesture-help-close'), '×');
    if (!view) return;
    const older = view.older ?? [];
    setText(this.#$('gesture-older'), older.length
      ? formatFrontendPlural(messages, 'rendererOlder', 'rendererOlderMany', older.length, { panels: older.join(', ') }) : '');
    setHidden(this.#$('gesture-older'), older.length === 0);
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
    const value = trigger => this.#chosen.get(trigger) ?? view.bindings[trigger] ?? 'none';
    const differs = trigger => (Array.isArray(view.differs[trigger]) ? view.differs[trigger] : [])
      .filter(row => typeof row?.entry_id === 'string' && typeof row.panel === 'string' && typeof row.action === 'string');
    const shown = view.triggers.filter(trigger => value(trigger) !== 'none' || differs(trigger).length || this.#drafts.has(trigger));
    const free = view.triggers.filter(trigger => !shown.includes(trigger));
    const menu = JSON.stringify([groups, this.#host.hass()?.language]);
    const selects = new Map();
    if (!free.includes(this.#adding)) this.#adding = null;
    const items = [...shown.map(trigger => ({ trigger, current: value(trigger), differs: differs(trigger) })),
      { trigger: null, free, adding: this.#adding }];
    const rows = keyedRows(this.#$('gesture-rows'), items, item => item.trigger ?? 'add',
      item => JSON.stringify([item, menu, item.trigger !== null && this.#help === item.trigger]),
      item => item.trigger === null ? this.#addRow(item, messages) : this.#row(item, messages, groups, texts, ha));
    for (const row of rows) selects.set(row.rowKey, row.gestureSelect);
    // A rebuilt row's menu is a new element: focus goes back to it, or to Add once a row is removed.
    if (this.#focus !== null) {
      selects.get(this.#focus)?.focus?.();
      this.#focus = null;
    }
  }

  #row({ trigger, current, differs }, messages, groups, texts, ha) {
    const name = messages[gestureKey('Trigger', trigger)] ?? trigger;
    const words = name.split(' ');
    const last = words.pop();
    const head = element('span');
    if (words.length) head.append(element('span', {}, `${words.join(' ')} `));
    // The label's last word and its help button never wrap apart.
    const tail = element('span', { class: 'flabel-tail' }, last);
    const info = element('button', {
      class: 'info-btn', type: 'button', id: `gesture-info-${trigger}`, 'aria-controls': 'gesture-help',
      'aria-expanded': String(this.#help === trigger), 'aria-label': formatFrontendMessage(messages.gestureAbout, { gesture: name }),
    });
    info.addEventListener('click', () => this.#helpFor(this.#help === trigger ? null : trigger, info));
    tail.append(info);
    head.append(tail);
    const label = element('div', { class: 'flabel' });
    label.append(head, element('small', { class: 'fsum' }, messages[gestureKey('Desc', trigger)] ?? ''));
    const title = action => texts.get(action) ?? messages[gestureKey('Action', action)] ?? action.slice(action.indexOf(':') + 1);
    const chosen = title(current);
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
    remove.addEventListener('click', () => this.#remove(trigger));
    const removeLine = element('small', { class: 'cfg-row-message gesture-remove' });
    removeLine.append(remove);
    // A row shown only because a panel differs has nothing of All panels' own to remove.
    if (current !== 'none' || this.#drafts.has(trigger)) label.append(removeLine);
    const exceptions = element('ul', { class: 'gesture-exceptions' });
    for (const differ of differs) {
      const line = element('li', { class: 'cfg-row-message' });
      const reset = element('button', {
        class: 'linkbtn', type: 'button', id: `gesture-reset-${trigger}-${differ.entry_id}`,
        'aria-label': formatFrontendMessage(messages.gestureResetLabel, { gesture: name, panel: differ.panel }),
      }, messages.gestureReset);
      reset.addEventListener('click', () => this.#enqueue(`reset:${differ.entry_id}:${trigger}`,
        { type: 'panel_assistant/gestures/reset', entry_id: differ.entry_id, trigger }));
      line.append(element('span', { class: 'pill dot' }, messages.gestureDiffers),
        element('span', {}, `${formatFrontendMessage(messages.gestureDiffersLine, { panel: differ.panel, action: title(differ.action) })} `),
        reset);
      exceptions.append(line);
    }
    const select = element('select', { class: 'pkgsel', id: `gesture-select-${trigger}`, 'aria-label': name });
    // A row with no action yet (just added, or shown for a panel that differs) asks for one; Remove, not the
    // menu, hands a gesture back to the dashboard.
    // Preserve an earlier binding absent from this fleet's menu without offering it again.
    if (current === 'none' || !texts.has(current)) {
      const ask = option(current, current === 'none' ? messages.gestureChoose : chosen);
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
      if (action !== current) this.#choose(trigger, action);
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
  #addRow({ free, adding }, messages) {
    const select = element('select', { id: 'gesture-add-select', 'aria-label': messages.gestureAdd });
    select.append(option('', messages.gestureChoose), ...free.map(trigger => option(trigger, messages[gestureKey('Trigger', trigger)] ?? trigger)));
    select.value = adding ?? '';
    select.addEventListener('change', event => {
      const trigger = event?.target?.value ?? select.value;
      this.#adding = free.includes(trigger) ? trigger : null;
      this.#focus = 'add';
      this.#host.render();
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
        this.#adding = null;
        this.#drafts.add(adding);
        this.#focus = adding;
        this.#host.render();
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
}
