import { formatFrontendMessage } from './frontend-localization.mjs';
import { versionText } from './wizard-look.mjs';

const fields = [['model', 'feedbackModel'], ['app', 'feedbackApp'], ['pa', 'feedbackIntegration']];

export const feedbackMarkup = `
  <section id="feedback-form" aria-labelledby="feedback-heading" hidden>
    <h2 id="feedback-heading" data-message="feedback"></h2>
    <label for="feedback-text" data-message="feedbackPrompt"></label>
    <textarea id="feedback-text" maxlength="4000" rows="5" aria-describedby="feedback-note"></textarea>
    <p id="feedback-note" data-message="feedbackNote"></p>
    <p id="feedback-picker" data-message="feedbackPicker" hidden></p>
    ${fields.map(([id, key]) => `<label id="feedback-${id}-row">
      <input type="checkbox" id="feedback-${id}"><span data-message="${key}"></span><strong id="feedback-${id}-value"></strong>
    </label>`).join('')}
    <p id="feedback-status" role="status"></p>
    <div class="report-actions">
      <button id="feedback-close" class="report-button" type="button" data-message="reportClose"></button>
      <button id="feedback-send" class="report-button" type="button" data-message="reportSend"></button>
    </div>
  </section>`;

export const feedbackCss = `
  #feedback-form{box-sizing:border-box;flex:1;overflow:auto;background:var(--bg);color:var(--text);padding:16px max(16px,calc(50% - 264px));overflow-wrap:anywhere}
  #feedback-heading{margin:0 0 12px;font-size:1.3rem}
  #feedback-text{box-sizing:border-box;width:100%;margin-top:8px;padding:8px;font:inherit;color:inherit;background:var(--card-background-color);border:1px solid var(--divider-color);border-radius:6px;resize:vertical}
  #feedback-form label{min-height:36px;flex-wrap:wrap}
  #feedback-form input{accent-color:var(--primary-color)}
  #feedback-form p{line-height:1.5}
  #feedback-send{background:var(--primary);color:var(--primary-text)}
  #feedback-form:not([hidden])~*{display:none!important}`;

export function setupFeedback(root, host, messages) {
  const get = id => root.querySelector(`#feedback-${id}`);
  const form = get('form'), text = get('text'), send = get('send'), close = get('close'), status = get('status');
  const trigger = root.querySelector('#feedback');
  let draft, panel, multiple;
  function reset() {
    draft = null;
    form.hidden = true;
    trigger.setAttribute('aria-expanded', 'false');
    text.value = status.textContent = '';
    setBusy(false);
  }
  function setBusy(busy) {
    close.disabled = busy;
    text.disabled = busy || Boolean(draft?.sent);
    for (const [id] of fields) get(id).disabled = text.disabled;
  }
  function update(selected, hasChoice) {
    panel = selected;
    multiple = hasChoice;
    showDetails();
  }
  function showDetails() {
    if (!draft || draft.sending || draft.sent) return;
    const device = panel?.device_id && host.hass.devices?.[panel.device_id];
    const values = { model: device?.model, app: device?.sw_version, pa: versionText(host.panel?.config, host.hass.language) };
    get('picker').hidden = Boolean(panel) || !multiple;
    for (const [id] of fields) {
      const value = values[id];
      get(id + '-row').hidden = !value;
      get(id + '-value').textContent = value ?? '';
    }
  }
  function open() {
    if (draft) { text.focus(); return; }
    draft = {};
    trigger.setAttribute('aria-expanded', 'true');
    form.hidden = false;
    for (const [id] of fields) get(id).checked = true;
    showDetails();
    send.disabled = true;
    send.hidden = false;
    text.focus();
  }
  close.addEventListener('click', () => {
    reset();
    (root.querySelector('#overflow').hidden ? trigger : root.querySelector('#overflow')).focus();
  });
  text.addEventListener('input', () => { send.disabled = !text.value.trim(); });
  send.addEventListener('click', async () => {
    const current = draft;
    const message = text.value.trim();
    if (!current || current.sending || current.sent || !message) return;
    const selected = id => get(id).checked && get(id + '-value').textContent;
    const request = { type: 'panel_assistant/feedback', message, include_integration: Boolean(selected('pa')) };
    if (selected('model')) request.model = selected('model');
    if (selected('app')) request.app_version = selected('app');
    current.sending = true;
    send.disabled = true;
    setBusy(true);
    status.textContent = messages().reportSending;
    try {
      const reply = await host.hass.callWS(request);
      if (draft !== current) return;
      if (!/^PA-[1-9][0-9]{5}$/.test(reply?.reference)) throw Error('Invalid report reference');
      status.textContent = formatFrontendMessage(messages().feedbackSent, { reference: reply.reference });
      current.sent = send.hidden = true;
      close.disabled = false;
      close.focus();
    } catch {
      if (draft !== current) return;
      status.textContent = messages().reportSendFailed;
      send.disabled = false;
    } finally {
      if (draft === current) {
        current.sending = false;
        setBusy(false);
        showDetails();
      }
    }
  });
  reset();
  return { open, update, showDetails, reset };
}
