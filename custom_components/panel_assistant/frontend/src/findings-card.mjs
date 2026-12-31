// The Entity filter page's Findings card: what the analyzer could not settle, in sets an owner can open, dismiss or
// decide. The page reads and stores; the card keeps which sets are open and the page of cards each shows.
import { frontendMessages, formatFrontendMessage } from './frontend-localization.mjs';
import { keyedRows, setDisabled, setHidden, setText } from './dom-update.mjs';
import { factLine, node } from './dom-build.mjs';
import { canAccept, findingIdentity, findingSetsOf, integer } from './entity-filter-checks.mjs';

// The cards an open finding set shows at once; the server's CARDS_PAGE.
const FINDING_CARDS = 50;

export const FINDINGS_CSS = `/* Findings: a set's explanation reads like the card's own notes, not the dimmer disclosure text. */
  .all .finding-set>p.note{color:var(--ok-dim);font-size:.82rem;line-height:normal}`;

export const FINDINGS_MARKUP = `<details class="card" id="ef-findings-card"><summary><span id="ef-findings-title" role="heading" aria-level="2"></span><span class="pill" id="ef-findings-count"></span></summary>
    <p id="ef-findings-help" class="note note-measure"></p>
    <p id="ef-findings-learned" class="note note-measure"></p>
    <div id="ef-findings" class="finding-sets"></div>
    <p id="ef-no-findings" class="note note-measure"></p>
    <div id="ef-findings-dismissed" class="row-grid"></div>
  </details>`;

// The card's fixed texts, by element id.
export const FINDINGS_TEXT = {
  'ef-findings-title': 'findings', 'ef-findings-help': 'findingsHelp', 'ef-no-findings': 'noFindings',
};

// Set keys from entity_filter_finding_sets.py and their title message; each has a "...Help" sentence.
const SET_TEXT = { dashboard: 'findingSetDashboard', area_rule: 'findingSetAreaRule', broad: 'findingSetBroad',
  expression: 'findingSetExpression', template: 'findingSetTemplate', other: 'findingSetOther' };
// Analyzer reasons with a plain wording; any other reason shows as the analyzer wrote it.
const REASON = {
  'area has no static id': 'findingReasonArea', 'exclusion cannot be proven exact': 'findingReasonExclusion',
  'no structural bound': 'findingReasonNoBound', 'dynamic target': 'findingReasonTarget',
  'missing include': 'findingReasonNoInclude', 'invalid entity-list template': 'findingReasonInvalidList',
  'runtime expression': 'findingReasonExpression', 'entity-list template exceeded render budget': 'findingReasonTimeout',
  'template reads all states': 'findingReasonAllStates', 'entity-list template could not render': 'findingReasonTemplateError',
};
const cardsOf = set => set.cards?.items ?? [];

export class FindingsCard {
  #root; #host;
  // Open sets and the offset of the page of cards each shows.
  #pages = new Map();
  #$ = id => this.#root.querySelector(`#${id}`);
  #text(key, values = {}) { return formatFrontendMessage(frontendMessages('entityFilter', this.#host.hass()?.language)[key], values); }

  // host: hass(), editable() (the reply shown while an edit may start, else null), reread() (the page shown, again)
  // and store(command, values).
  constructor(root, host) {
    this.#root = root;
    this.#host = host;
  }

  // The open sets and their pages, as a read asks for them.
  pages() { return Object.fromEntries(this.#pages); }

  clear() { this.#pages.clear(); }

  // An open set whose page emptied (a smaller set after a refresh or a decision) shows its last page. True when a
  // set moved, so the reply lacks its cards and must be read again.
  settle(reply) {
    const sets = findingSetsOf(reply);
    let moved = false;
    for (const [key, setOffset] of this.#pages) {
      const set = sets?.sets.find(item => item.set === key);
      if (!set || (set.dismissed && !set.decided)) { this.#pages.delete(key); continue; }
      if (set.cards && setOffset > 0 && setOffset >= set.cards.total) {
        this.#pages.set(key, set.cards.total ? Math.floor((set.cards.total - 1) / FINDING_CARDS) * FINDING_CARDS : 0);
        moved = true;
      }
    }
    return moved;
  }

  // A shown set: the element is still in the list and its set is the one this snapshot sent.
  #shown(reply, set, element) {
    return ['ef-findings', 'ef-findings-dismissed'].some(id => Array.from(this.#$(id).children).includes(element))
      && findingSetsOf(reply)?.sets.includes(set);
  }

  async #decide(finding, action, set, element) {
    const reply = this.#host.editable();
    if (!reply || !finding || !this.#shown(reply, set, element) || !cardsOf(set).some(card => card.findings.includes(finding))
      || !findingIdentity(finding)) return;
    if (action === 'restore' && !(finding.accepted || finding.acceptance_stale)) return;
    if (!['accept', 'restore'].includes(action)) return;
    if (action === 'accept' && (!canAccept(finding, reply.document)
      || !window.confirm(this.#text('findingAcceptConfirm', { size: finding.size, source: finding.source })))) return;
    await this.#host.store('set_finding', {
      finding_id: finding.id, action,
      ...(action === 'accept' ? { acceptance_confirmation: finding.acceptance_confirmation } : {}),
    });
  }

  // Opening a set, or turning its page, reads the document again with that set's cards.
  #turn(key, offset) {
    if (offset === null) { this.#pages.delete(key); return; }
    this.#pages.set(key, offset);
    this.#host.reread();
  }

  async #decideSet(set, action, element) {
    const reply = this.#host.editable();
    if (!reply || !this.#shown(reply, set, element)) return;
    if ((action === 'dismiss_set') === set.dismissed) return;
    // A dismissed set starts closed, so it asks for no cards until it is opened again.
    this.#pages.delete(set.set);
    await this.#host.store('set_finding_set', { finding_set: set.set, action });
  }

  // Findings the panel learns as it runs are one line; every other present finding is listed once, one row
  // per dashboard card, in a set that explains itself and can be dismissed as a whole.
  render(messages, reply, busy) {
    const doc = reply?.document;
    const sets = doc ? findingSetsOf(reply) : null;
    const shown = sets ? sets.sets.filter(set => !set.dismissed) : [];
    const dismissed = sets ? sets.sets.filter(set => set.dismissed) : [];
    const count = shown.reduce((total, set) => total + set.cards_total, 0);
    setText(this.#$('ef-findings-count'), count ? String(count) : '');
    setHidden(this.#$('ef-findings-count'), !count);
    setText(this.#$('ef-findings-learned'), sets?.learned ? this.#text('findingsLearned', { count: sets.learned }) : '');
    setHidden(this.#$('ef-findings-learned'), !sets?.learned);
    setText(this.#$('ef-no-findings'), doc && !sets ? messages.findingsUnavailable : messages.noFindings);
    setHidden(this.#$('ef-no-findings'), !doc || (sets !== null && shown.length !== 0));
    const language = this.#host.hass()?.language;
    const controls = [];
    const title = set => messages[SET_TEXT[set.set] ?? SET_TEXT.other];
    // about: what the button acts on, for a name that tells it from the same button on another row.
    const button = (label, action, about, onClick) => {
      const element = node('button', label, 'pbtn');
      element.setAttribute('type', 'button'); element.setAttribute('data-action', action);
      element.setAttribute('aria-label', `${label}: ${about}`);
      element.addEventListener('click', onClick);
      return element;
    };
    const signature = set => JSON.stringify([set, cardsOf(set).map(card => card.findings.map(finding => canAccept(finding, doc))), language]);
    // A dismissed set that holds an Include all stays a disclosure listing only those rules, so each stays undoable.
    const disclosure = (set, current) => {
        const element = node('details', undefined, 'disclosure finding-set');
        element.setAttribute('data-finding-set', set.set);
        element.open = this.#pages.has(set.set);
        // Building with the stored state fires toggle too; only a change of state reads again.
        element.addEventListener('toggle', () => {
          if (element.open !== this.#pages.has(set.set)) this.#turn(set.set, element.open ? 0 : null);
        });
        element.controls = [];
        if (set.dismissed) element.append(node('summary', this.#text('findingDismissed', { title: title(set), count: set.cards_total })),
          node('p', messages.findingDismissedDecided, 'note note-measure'));
        else element.append(node('summary', `${title(set)} · ${set.cards_total}`),
          node('p', messages[(SET_TEXT[set.set] ?? SET_TEXT.other) + 'Help'], 'note note-measure'));
        const list = node('div', undefined, 'row-grid');
        cardsOf(set).forEach((card, cardIndex) => {
          const where = /^views\[/.test(card.card.replace(/^dashboard\./, ''))
            ? this.#text('findingWhere', { view: card.view, where: this.#place(card.card, messages) }) : messages.findingWholeDashboard;
          // A rule an owner decides on (Include all, Undo) is a row of its own, numbered when its card has several.
          const decided = set.set === 'broad';
          const groups = decided ? card.findings.map(finding => [finding]) : [card.findings];
          groups.forEach((findings, ruleIndex) => {
            const row = node('div', undefined, 'frow frow-action');
            if (typeof findings[0].id === 'string') row.setAttribute('data-finding', findings[0].id);
            const about = node('div', undefined, 'flabel');
            const rule = decided && groups.length > 1 ? `${where} · ${this.#text('findingRule', { n: ruleIndex + 1 })}` : where;
            about.append(node('span', rule));
            const facts = [...new Set(findings.map(finding => decided && integer(finding.size)
              ? this.#text('findingMatches', { size: finding.size }) : messages[REASON[finding.reason]] ?? finding.reason))];
            for (const finding of findings) {
              if (finding.accepted) facts.push(messages.findingAccepted);
              if (finding.present !== true) facts.push(messages.findingAbsent);
              else if (finding.acceptance_stale) facts.push(messages.findingStale);
            }
            about.append(factLine(facts.join(' · ')));
            row.append(about);
            const buttons = node('div', undefined, 'fctl');
            if (decided) {
              const finding = findings[0], findingIndex = ruleIndex;
              for (const action of findingIdentity(finding) ? [canAccept(finding, doc) ? 'accept' : null,
                finding.accepted || finding.acceptance_stale ? 'restore' : null].filter(Boolean) : []) {
                const control = button(messages[{ accept: 'findingAccept', restore: 'findingRestore' }[action]], action, rule,
                  () => this.#decide(cardsOf(current())[cardIndex]?.findings[findingIndex], action, current(), element));
                buttons.append(control);
                element.controls.push(control);
              }
            }
            if (buttons.children.length) row.append(buttons);
            list.append(row);
          });
        });
        element.append(list);
        const footer = node('div', undefined, 'frow frow-action');
        const pager = node('div', undefined, 'fctl');
        if (set.cards && (set.cards.next_offset !== null || this.#pages.get(set.set) > 0)) {
          const offset = this.#pages.get(set.set) ?? 0;
          footer.append(node('p', this.#text('page', { first: offset + 1, last: offset + set.cards.items.length, total: set.cards.total }), 'flabel muted'));
          const previous = button(messages.previous, 'previous', title(set), () => this.#turn(set.set, Math.max(0, offset - FINDING_CARDS)));
          const next = button(messages.next, 'next', title(set), () => { if (set.cards.next_offset !== null) this.#turn(set.set, set.cards.next_offset); });
          previous.atEdge = offset === 0; next.atEdge = set.cards.next_offset === null;
          pager.append(previous, next);
          element.controls.push(previous, next);
        }
        // A set holding only Include all choices whose rules left the dashboard has nothing to dismiss.
        if (set.dismissed) {
          const again = button(messages.findingShowAgain, 'show_set', title(set), () => this.#decideSet(current(), 'show_set', element));
          pager.append(again);
          element.controls.push(again);
        } else if (set.findings > 0) {
          const dismiss = button(messages.findingDismiss, 'dismiss_set', title(set), () => this.#decideSet(current(), 'dismiss_set', element));
          pager.append(dismiss);
          element.controls.push(dismiss);
        }
        if (pager.children.length) { footer.append(pager); element.append(footer); }
        return element;
    };
    const elements = keyedRows(this.#$('ef-findings'), shown, set => set.set, signature, disclosure);
    for (const element of elements) controls.push(...element.controls);
    const lines = keyedRows(this.#$('ef-findings-dismissed'), dismissed, set => set.set,
      set => set.decided ? signature(set) : JSON.stringify([set.set, set.cards_total, language]), (set, current) => {
        if (set.decided) return disclosure(set, current);
        const row = node('div', undefined, 'frow frow-action');
        row.setAttribute('data-finding-set', set.set);
        row.append(node('p', this.#text('findingDismissed', { title: title(set), count: set.cards_total }), 'flabel note'));
        const again = button(messages.findingShowAgain, 'show_set', title(set), () => this.#decideSet(current(), 'show_set', row));
        const buttons = node('div', undefined, 'fctl'); buttons.append(again); row.append(buttons);
        row.controls = [again];
        return row;
      });
    for (const line of lines) controls.push(...line.controls);
    for (const control of controls) setDisabled(control, busy || control.atEdge === true);
  }

  // views[0].sections[6].cards[0].cards[0] -> "section 7 › card 1 › card 1"; a view itself is "Whole view".
  #place(card, messages) {
    const steps = [...String(card).matchAll(/(sections|cards)\[(\d+)\]/g)]
      .map(([, kind, index]) => this.#text(kind === 'cards' ? 'findingCard' : 'findingSection', { n: Number(index) + 1 }));
    if (steps.length) return steps.join(' › ');
    return /views\[\d+\]$/.test(String(card)) ? messages.findingWholeView : messages.findingWholeDashboard;
  }
}
