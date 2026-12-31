// The Configure page's remembered view (Basic or Advanced, descriptions, revealed groups, filter), which All panels
// follows. The browser stores it; a sidebar without storage keeps its own.
const CONFIG_VIEW_KEY = 'ha-paneld.configure.view.v1';

export function parseConfigView(value) {
  if (!value || typeof value.advanced !== 'boolean' || typeof value.descriptions !== 'boolean' ||
    !Array.isArray(value.revealed) || value.revealed.length > 100 ||
    !value.revealed.every(group => typeof group === 'string' && group.length <= 128) ||
    (value.filter !== undefined && (typeof value.filter !== 'string' || value.filter.length > 512))) return null;
  return { advanced: value.advanced, descriptions: value.descriptions, revealed: value.revealed, filter: value.filter ?? '' };
}

export class ConfigView {
  #kept = null;

  read() {
    try { return parseConfigView(JSON.parse(localStorage.getItem(CONFIG_VIEW_KEY))) ?? this.#kept; } catch { return this.#kept; }
  }

  // What a page asked for: also what this sidebar falls back on from now.
  take() { return this.#kept = this.read(); }

  keep(value) {
    this.#kept = value;
    try { localStorage.setItem(CONFIG_VIEW_KEY, JSON.stringify(value)); } catch { /* kept for this sidebar */ }
  }
}
