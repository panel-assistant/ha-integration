// The All panels Settings card for the background search for panels other integrations know: one switch Panel
// Assistant keeps itself.
import { setAttr, setHidden, setText } from './dom-update.mjs';

export const SEARCH_MARKUP = `<section class="card" id="search-card"><h2 id="search-card-title"></h2>
      <div class="frow frow-compact"><div class="flabel"><span><label for="search-on" id="label-search"></label></span><small id="desc-search" class="fsum"></small></div><label class="fctl"><input id="search-on" type="checkbox"><span class="toggle"></span></label></div>
      <div id="row-search-result" class="frow" hidden><p id="search-result" class="flabel muted" role="status" aria-live="polite"></p></div>
    </section>`;

// The card's fixed texts, by element id.
export const SEARCH_TEXT = {
  'search-card-title': 'searchCard', 'label-search': 'searchLabel', 'desc-search': 'descSearch',
};

export class SearchCard {
  #root; #host; #view = null; #saving = false; #result = null;
  #$ = id => this.#root.querySelector(`#${id}`);

  // host: hass(), active() and render() (the whole page), as the central cards take them.
  constructor(root, host) {
    this.#root = root;
    this.#host = host;
    this.#$('search-on').addEventListener('change', () => this.#save());
  }

  async load() {
    try {
      const search = await this.#host.hass().callWS({ type: 'panel_assistant/known_panel_search' });
      if (this.#host.active() && typeof search?.enabled === 'boolean') {
        this.#view = search;
        if (!this.#saving) this.#$('search-on').checked = search.enabled;
      }
    } catch { /* An older Panel Assistant has no such setting; the card stays hidden. */ }
    this.#host.render();
  }

  async #save() {
    const hass = this.#host.hass();
    if (!hass?.callWS || this.#saving) return;
    this.#saving = true;
    this.#result = { kind: 'busy', key: 'saving' };
    this.#host.render();
    try {
      this.#view = await hass.callWS({ type: 'panel_assistant/known_panel_search/set', enabled: this.#$('search-on').checked === true });
      this.#result = { kind: 'ok', key: 'searchSaved' };
    } catch {
      this.#result = { kind: 'error', key: 'errorFailed' };
    } finally {
      this.#saving = false;
    }
    if (this.#view) this.#$('search-on').checked = this.#view.enabled === true;
    this.#host.render();
  }

  // The owner left Settings.
  left() { if (!this.#saving) this.#result = null; }

  render(messages) {
    setHidden(this.#$('search-card'), !this.#view);
    const result = this.#$('search-result');
    setText(result, this.#result ? messages[this.#result.key] : '');
    setHidden(this.#$('row-search-result'), !this.#result);
    setAttr(result, 'data-kind', this.#result ? this.#result.kind : null);
  }
}
