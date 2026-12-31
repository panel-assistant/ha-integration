// The All panels Settings card for logging: where every panel sends its logs and how much, one policy Panel Assistant
// keeps itself. The Logs tab reads the same answer (`view`).
import { fill, showHelp } from './dom-build.mjs';
import { setAttr, setHidden, setText } from './dom-update.mjs';
import { formatFrontendMessage, frontendMessages } from './frontend-localization.mjs';
import { levelOptions } from './logs-view.mjs';

const ENDPOINTS = new Set(['udp', 'tcp', 'http']);
// Home Assistant answers invalid_format for a value outside the command's limits, here a port or a host.
const ERRORS = {
  log_host_required: 'errorHost', log_sink_unavailable: 'errorSaved', log_destination_invalid: 'errorInvalid', invalid_format: 'errorInvalid',
};

export const LOGGING_MARKUP = `<section class="card" id="log-card"><h2 id="log-card-title"></h2>
      <div class="frow"><div class="flabel"><span><span class="flabel-tail"><span id="label-destination"></span><button class="info-btn" id="log-help-button" type="button" aria-expanded="false" aria-controls="log-help"></button></span></span><small id="desc-destination" class="fsum"></small></div><div class="fctl"><select id="log-destination" aria-labelledby="label-destination"></select></div></div>
      <div class="frow" id="row-host"><div class="flabel"><span><label for="log-host" id="label-host"></label></span><small id="desc-host" class="fsum"></small></div><div class="fctl"><input id="log-host" type="text" size="1" autocomplete="off" spellcheck="false"></div></div>
      <div class="frow" id="row-port"><div class="flabel"><span><label for="log-port" id="label-port"></label></span><small id="desc-port" class="fsum"></small></div><div class="fctl"><input id="log-port" type="number" min="1" max="65535"></div></div>
      <div class="frow frow-compact" id="row-also"><div class="flabel"><span><label for="log-also" id="label-also"></label></span><small id="desc-also" class="fsum"></small></div><label class="fctl" id="also-switch"><input id="log-also" type="checkbox"><span class="toggle"></span></label></div>
      <div class="frow"><div class="flabel"><span><label for="log-app-level" id="label-app"></label></span><small id="desc-app" class="fsum"></small></div><div class="fctl"><select id="log-app-level"></select></div></div>
      <div class="frow"><div class="flabel"><span><label for="log-system-level" id="label-system"></label></span><small id="desc-system" class="fsum"></small></div><div class="fctl"><select id="log-system-level"></select></div></div>
      <div id="row-result" class="frow" hidden><p id="log-result" class="flabel muted" role="status" aria-live="polite"></p></div>
    </section>`;
export const LOGGING_HELP_MARKUP = `<div class="cfg-help" id="log-help" role="dialog" aria-labelledby="log-help-title"><div class="cfg-help-head"><b id="log-help-title"></b><button class="cfg-help-close" id="log-help-close" type="button"></button></div><div class="cfg-help-body"><p id="log-card-help"></p></div></div>`;

// The card's fixed texts, by element id.
export const LOGGING_TEXT = {
  'log-card-title': 'logsCard', 'log-card-help': 'logsCardHelp',
  'label-destination': 'destination', 'label-host': 'host', 'label-port': 'port', 'label-also': 'alsoHomeAssistant',
  'label-app': 'appLevel', 'label-system': 'systemLevel', 'log-help-title': 'logsCard',
  'desc-destination': 'descDestination', 'desc-host': 'descHost', 'desc-port': 'descPort', 'desc-also': 'descAlso',
  'desc-app': 'descAppLevel', 'desc-system': 'descSystemLevel',
};

export class LoggingCard {
  // The last answer: policy, saved destinations and the panels that can send.
  view = null;
  #root; #host; #dirty = false; #saving = false; #queued = false; #result = null; #edits = 0; #optionsSignature = '';
  #$ = id => this.#root.querySelector(`#${id}`);

  // host: hass(), active() and render() (the whole page), as the central cards take them.
  constructor(root, host) {
    this.#root = root;
    this.#host = host;
    // Close, Escape or a second press shuts a card's help.
    const help = this.#$('log-help');
    const helpButton = this.#$('log-help-button');
    helpButton.addEventListener('click', () => showHelp(help, helpButton, helpButton.getAttribute('aria-expanded') !== 'true'));
    this.#$('log-help-close').addEventListener('click', () => showHelp(help, helpButton, false));
    help.addEventListener('keydown', event => { if (event?.key === 'Escape') showHelp(help, helpButton, false); });
    // Each row applies when it is committed, as the panel's own Settings rows do: a menu or switch on
    // change, host and port on change (leaving the field or Enter), never on every keystroke. Typing
    // only marks the form edited, so a refresh leaves it alone.
    for (const id of ['log-destination', 'log-host', 'log-port', 'log-also', 'log-app-level', 'log-system-level']) {
      const control = this.#$(id);
      control.addEventListener('input', () => { this.#dirty = true; this.#edits++; });
      control.addEventListener('change', () => { this.#dirty = true; this.#edits++; this.#save(); });
    }
  }

  // Reads the policy, its saved destinations and which panels send logs. `answered` runs once `view` holds the answer.
  async load(answered) {
    try {
      const view = await this.#host.hass().callWS({ type: 'panel_assistant/fleet_log_policy' });
      if (!this.#host.active() || !view?.policy || !Array.isArray(view.panels)) return;
      this.view = view;
      answered();
      if (!this.#dirty && !this.#saving) this.#fillForm(view.policy);
    } catch { /* Keep what is shown; the next change asks again. */ }
    this.#host.render();
  }

  #fillForm(policy) {
    this.#fillOptions(frontendMessages('allPanels', this.#host.hass()?.language));
    this.#$('log-destination').value = policy.destination;
    this.#$('log-host').value = policy.host ?? '';
    this.#$('log-port').value = String(policy.port ?? 514);
    this.#$('log-also').checked = policy.also_home_assistant === true;
    this.#$('log-app-level').value = String(policy.app_level);
    this.#$('log-system-level').value = String(policy.system_level);
  }

  // Options are rebuilt only when they change, so an open menu survives incoming lines.
  #fillOptions(messages) {
    const signature = JSON.stringify([messages, this.view?.saved ?? []]);
    if (signature === this.#optionsSignature) return;
    this.#optionsSignature = signature;
    const levels = levelOptions(messages);
    fill(this.#$('log-destination'), [
      ['none', messages.destinationOff], ['home_assistant', messages.destinationHomeAssistant],
      ['udp', messages.destinationUdp], ['tcp', messages.destinationTcp], ['http', messages.destinationHttp],
      ...(this.view?.saved ?? []).map(sink => [`saved:${sink.did}`, formatFrontendMessage(messages.destinationSaved,
        { endpoint: `${sink.host}:${sink.port}`, protocol: sink.protocol, panel: sink.panel })]),
    ]);
    fill(this.#$('log-app-level'), levels);
    fill(this.#$('log-system-level'), [['0', messages.levelOff], ...levels]);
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
      this.#host.render();
      return;
    }
    this.#saving = true;
    const edits = this.#edits;
    this.#result = { kind: 'busy', key: 'saving' };
    this.#host.render();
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
      this.view = view;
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
    this.#host.render();
  }

  // Named even while the page is hidden, as its other fixed texts are.
  labels(messages) {
    setAttr(this.#$('log-help-button'), 'aria-label', messages.logsHelp);
    setAttr(this.#$('log-help-close'), 'aria-label', messages.close);
    setText(this.#$('log-help-close'), '×');
  }

  // The owner left Settings. An unsaved form keeps its reason.
  left() { if (!this.#dirty) this.#result = null; }

  render(messages) {
    // Until the policy is read the form holds no real values, and saving it would replace the policy with them.
    setHidden(this.#$('log-card'), !this.view);
    // Rebuilding options keeps each select's value (fill), and follows the user's language.
    this.#fillOptions(messages);
    const destination = this.#$('log-destination').value;
    setHidden(this.#$('row-host'), !ENDPOINTS.has(destination));
    setHidden(this.#$('row-port'), !ENDPOINTS.has(destination));
    setHidden(this.#$('row-also'), !ENDPOINTS.has(destination) && !destination.startsWith('saved:'));
    const result = this.#$('log-result');
    setText(result, this.#result ? messages[this.#result.key] : '');
    // The status row shows only while it has something to say, so an idle card ends on its last setting.
    setHidden(this.#$('row-result'), !this.#result);
    setAttr(result, 'data-kind', this.#result ? this.#result.kind : null);
  }
}
