// The Support dialog of an unreachable panel, as in Repairs: Automatic sends the report Panel Assistant prepared, Manual
// shows the text to copy. Nothing is sent before the owner selects Submit. Manual is one step, so it can be deleted.
import { formatFrontendMessage } from './frontend-localization.mjs';

const GUIDE_URL = 'https://panel-assistant.io/go/support-report';
const NEW_ISSUE_URL = 'https://panel-assistant.io/go/report-issue';
const FILLED_ISSUE = 'https://github.com/panel-assistant/ha-integration/issues/new?';

export const REPORT_CSS = `#report-dialog{box-sizing:border-box;width:min(560px,calc(100% - 32px));max-height:calc(100% - 32px);overflow:auto;border:1px solid var(--divider-color);border-radius:12px;padding:20px;background:var(--card-background-color);color:var(--primary-text-color)}
      #report-dialog::backdrop{background:#0008}
      #report-dialog h2{margin:0;outline:none}
      #report-dialog a{color:inherit;text-decoration:underline}
      #report-dialog fieldset{border:0;margin:0;padding:0}
      #report-dialog legend{padding:0;font-weight:500}
      #report-dialog label{display:flex;gap:12px;align-items:flex-start;padding:10px 0;cursor:pointer}
      #report-dialog input{flex:none;width:20px;height:20px;margin:0;accent-color:var(--primary-color)}
      #report-dialog textarea{box-sizing:border-box;width:100%;margin:8px 0;font:inherit;color:inherit;background:var(--primary-background-color);resize:vertical}
      #report-dialog .pbtn{min-height:44px}
      #report-dialog [hidden]{display:none}
      #report-error{border:1px solid var(--error-color,#db4437);border-radius:6px;padding:10px 12px}
      .report-actions{display:flex;flex-wrap:wrap;justify-content:flex-end;gap:8px;margin-top:12px}
      .report-button{font:inherit;padding:8px 12px;border:1px solid var(--divider-color);border-radius:6px;color:inherit;background:var(--primary-background-color)}
      .report-button:not(:disabled){cursor:pointer}
      .report-button:disabled{opacity:.6}`;

export const REPORT_MARKUP = `<dialog id="report-dialog" aria-labelledby="report-title">
        <h2 id="report-title" tabindex="-1"></h2>
        <div id="report-support">
          <p data-message="reportDisclosure"></p>
          <p><a href="${GUIDE_URL}" target="_blank" rel="noopener" data-message="reportGuide"></a></p>
          <p id="report-error" role="alert" hidden></p>
          <fieldset id="report-how">
            <legend data-message="reportHow"></legend>
            <label><input id="report-automatic" type="radio" name="report-how" checked autofocus><span data-message="reportAutomatic"></span></label>
            <label><input id="report-manual" type="radio" name="report-how"><span data-message="reportManual"></span></label>
          </fieldset>
        </div>
        <div id="report-copy" hidden>
          <p data-message="reportManualIntro"></p>
          <ol><li data-message="reportReview"></li><li><a href="${NEW_ISSUE_URL}" target="_blank" rel="noopener" data-message="reportNewIssue"></a></li></ol>
          <textarea id="report-text" readonly rows="8" aria-labelledby="report-title"></textarea>
        </div>
        <div id="report-result" hidden>
          <p id="report-receipt"></p>
          <p><a id="report-issue" target="_blank" rel="noopener noreferrer" data-message="reportIssue"></a></p>
          <p id="report-quote"></p>
        </div>
        <p id="report-status" role="status"></p>
        <div class="report-actions">
          <button id="close-report" type="button" class="pbtn"></button>
          <button id="copy-report" type="button" class="pbtn primary" data-message="reportCopy" hidden></button>
          <button id="copy-reference" type="button" class="pbtn primary" data-message="reportCopyReference" hidden></button>
          <button id="send-report" type="button" class="pbtn primary" data-message="reportSubmit" disabled></button>
        </div>
      </dialog>`;

const TITLES = { support: 'reportOpen', manual: 'reportCopyTitle', sent: 'reportSentTitle' };

export class ReportDialog {
  // The open report (entryId, step, status, error, token, text, reference, issue), or null while the dialog is closed.
  #root; #host; #report = null;

  // host: hass(), messages() and entry(), the selected panel's config entry id while the sidebar is on the page.
  constructor(root, host) {
    this.#root = root;
    this.#host = host;
    const get = id => root.querySelector(id);
    get('#open-report').addEventListener('click', () => this.#open());
    get('#close-report').addEventListener('click', () => this.close());
    get('#send-report').addEventListener('click', () => this.#submit());
    get('#copy-report').addEventListener('click', () => this.#copy(this.#report?.text, () => get('#report-text').select()));
    get('#copy-reference').addEventListener('click', () => this.#copy(this.#report?.reference, () => {
      const sentence = get('#report-receipt').firstChild;
      const at = sentence.data.indexOf(this.#report.reference);
      getSelection().setBaseAndExtent(sentence, at, sentence, at + this.#report.reference.length);
    }));
    for (const id of ['#report-automatic', '#report-manual']) get(id).addEventListener('change', () => this.#draw());
    get('#report-dialog').addEventListener('cancel', event => {
      event.preventDefault();
      if (this.#report?.status !== 'reportSending') this.close();
    });
  }

  async #open() {
    const root = this.#root;
    if (this.#report || root.querySelector('#open-report').hidden) return;
    const entryId = this.#host.entry();
    if (!entryId) return;
    const report = { entryId, step: 'support', status: 'reportLoading' };
    this.#report = report;
    root.querySelector('#report-automatic').checked = true;
    root.querySelector('#report-manual').checked = false;
    this.#draw();
    root.querySelector('#report-dialog').showModal();
    try {
      const reply = await this.#host.hass().callWS({ type: 'panel_assistant/sidebar_report', entry_id: report.entryId });
      if (this.#report !== report) return;
      if (typeof reply?.token !== 'string' || !reply.token || typeof reply?.report !== 'string' || !reply.report) {
        throw new Error('Invalid report');
      }
      report.token = reply.token;
      report.text = reply.report;
    } catch (error) {
      if (this.#report !== report) return;
      report.error = ['stale_report', 'not_available'].includes(error?.code) ? 'reportRefresh' : 'reportLoadFailed';
    }
    report.status = '';
    this.#draw();
  }

  // Manual needs the text; Automatic needs the token that names the prepared report.
  #ready() {
    const report = this.#report;
    return report.status !== 'reportSending' && Boolean(this.#root.querySelector('#report-manual').checked ? report.text : report.token);
  }

  async #submit() {
    const report = this.#report;
    if (!report || !this.#ready()) return;
    report.error = '';
    if (this.#root.querySelector('#report-manual').checked) {
      report.step = 'manual';
      this.#draw();
      this.#root.querySelector('#copy-report').focus();
      return;
    }
    report.status = 'reportSending';
    this.#draw();
    try {
      const reply = await this.#host.hass().callWS({
        type: 'panel_assistant/sidebar_report/send', entry_id: report.entryId, token: report.token,
      });
      if (this.#report !== report) return;
      if (!/^PA-[1-9][0-9]{5}$/.test(reply?.reference) || !String(reply.issue_url).startsWith(FILLED_ISSUE)) {
        throw new Error('Invalid report receipt');
      }
      report.reference = reply.reference;
      report.issue = reply.issue_url;
      report.step = 'sent';
    } catch (error) {
      if (this.#report !== report) return;
      report.error = 'reportFailed';
      if (['stale_report', 'not_available'].includes(error?.code)) {
        report.token = null;
        report.error = 'reportRefresh';
      }
    }
    report.status = '';
    this.#draw();
    // Submit was disabled while sending, which drops the keyboard focus.
    this.#root.querySelector(report.step === 'sent' ? '#report-title' : report.token ? '#send-report' : '#close-report').focus();
  }

  async #copy(text, select) {
    const report = this.#report;
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      if (this.#report !== report) return;
      report.status = 'reportCopied';
    } catch {
      if (this.#report !== report) return;
      select();
      report.status = 'reportSelected';
    }
    this.#draw();
  }

  // Also the page's own reasons: another panel, another account, the connection lost, the page left.
  close() {
    if (!this.#report) return;
    this.#report = null;
    const root = this.#root;
    root.querySelector('#report-dialog').close();
    root.querySelector('#report-text').value = '';
    root.querySelector('#report-receipt').textContent = '';
    root.querySelector('#report-quote').textContent = '';
  }

  // The page was drawn for this panel; a report on another one closes.
  render(entryId) {
    if (this.#report && this.#report.entryId !== entryId) this.close();
    this.#draw();
  }

  #draw() {
    const report = this.#report;
    if (!report) return;
    const get = id => this.#root.querySelector(id);
    const messages = this.#host.messages();
    const { step } = report;
    const sending = report.status === 'reportSending';
    // Written only when it changes: a redraw must not repeat an announcement or drop a selection.
    const write = (id, text) => { if (get(id).textContent !== text) get(id).textContent = text; };
    const filled = key => report.reference ? formatFrontendMessage(messages[key], { reference: report.reference }) : '';
    write('#report-title', messages[TITLES[step]]);
    write('#report-error', messages[report.error] ?? '');
    write('#report-status', messages[report.status] ?? '');
    write('#report-receipt', filled('reportReceipt'));
    write('#report-quote', filled('reportQuote'));
    write('#close-report', messages[step === 'support' ? 'reportCancel' : 'reportClose']);
    if (report.issue) get('#report-issue').setAttribute('href', report.issue);
    const text = step === 'manual' ? report.text : '';
    if (get('#report-text').value !== text) get('#report-text').value = text;
    get('#report-support').hidden = step !== 'support';
    get('#report-copy').hidden = get('#copy-report').hidden = step !== 'manual';
    get('#report-result').hidden = get('#copy-reference').hidden = step !== 'sent';
    get('#report-error').hidden = !report.error;
    get('#report-how').disabled = get('#close-report').disabled = sending;
    get('#send-report').hidden = step !== 'support';
    get('#send-report').disabled = !this.#ready();
  }
}
