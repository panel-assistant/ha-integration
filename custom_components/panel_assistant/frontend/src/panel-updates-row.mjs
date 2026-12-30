// The System card's "Update panels automatically" row (panel_updates.py): one switch Panel Assistant keeps
// itself, never sent to the panels, so unlike the card's other settings no panel keeps its own value.
import { setHidden, setText } from './dom-update.mjs';
import { formatFrontendMessage } from './frontend-localization.mjs';

export class PanelUpdatesRow {
  #root; #host; #view = null; #saving = false; #failed = false;
  #$ = id => this.#root.querySelector(`#${id}`);

  // host: hass(), active() and render() (the whole page), as the central cards take them.
  constructor(root, host) {
    this.#root = root;
    this.#host = host;
    this.#$('system-updates').addEventListener('change', () => this.#save());
  }

  async load() {
    try {
      const view = await this.#host.hass().callWS({ type: 'panel_assistant/panel_updates' });
      if (this.#host.active() && typeof view?.enabled === 'boolean') this.#view = view;
    } catch { /* An older Panel Assistant has no such setting; the row stays hidden. */ }
    this.#host.render();
  }

  // A switch applies on change; a refused save puts it back and says so.
  async #save() {
    const hass = this.#host.hass();
    if (!hass?.callWS || this.#saving) return;
    this.#saving = true;
    this.#failed = false;
    try {
      this.#view = await hass.callWS({ type: 'panel_assistant/panel_updates/set', enabled: this.#$('system-updates').checked === true });
    } catch {
      this.#failed = true;
    } finally {
      this.#saving = false;
    }
    this.#host.render();
  }

  // The owner left Settings.
  left() { this.#failed = false; }

  render(messages) {
    setHidden(this.#$('system-row-auto_update'), !this.#view);
    if (this.#view && !this.#saving) this.#$('system-updates').checked = this.#view.enabled === true;
    // A panel that was sent the new app and has not come back on it stops the rest: say which.
    const stoppedBy = this.#view?.enabled === true && Array.isArray(this.#view.stopped_by) ? this.#view.stopped_by : [];
    const note = this.#failed ? messages.errorFailed
      : stoppedBy.length ? formatFrontendMessage(messages.systemUpdatesStopped, { panel: stoppedBy.join(', ') }) : '';
    setText(this.#$('system-updates-result'), note);
    setHidden(this.#$('system-updates-result'), !note);
  }
}
