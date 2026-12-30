// Ask the developer: an optional message, then Automatic, which sends it with a report on the panel shown, or Manual,
// which shows both as one text to copy. Nothing is read or sent before Submit. Manual is one step, so it can be deleted.
import { formatFrontendMessage } from './frontend-localization.mjs';

const GUIDE_URL = 'https://panel-assistant.io/go/support-report#what-is-in-the-report';
const NEW_ISSUE_URL = 'https://panel-assistant.io/go/report-issue';
const FILLED_ISSUE = 'https://github.com/panel-assistant/ha-integration/issues/new?';

export const REPORT_CSS = `#report-dialog{box-sizing:border-box;width:min(560px,calc(100% - 32px));max-height:calc(100% - 32px);overflow:auto;border:1px solid var(--divider-color);border-radius:12px;padding:20px;background:var(--card-background-color);color:var(--primary-text-color)}
      #report-dialog::backdrop{background:#0008}
      #report-dialog h2{margin:0;outline:none}
      #report-dialog a{color:inherit;text-decoration:underline}
      #report-dialog fieldset{border:0;margin:0;padding:0}
      #report-dialog legend{padding:0;font-weight:500}
      #report-dialog label{display:flex;gap:12px;align-items:flex-start;padding:10px 0;cursor:pointer}
      #report-dialog #report-message-label{padding:12px 0 0;font-weight:500}
      #report-dialog input{flex:none;width:20px;height:20px;margin:0;accent-color:var(--primary-color)}
      #report-dialog textarea{box-sizing:border-box;width:100%;margin:8px 0;padding:8px;font:inherit;color:inherit;background:var(--primary-background-color);resize:vertical}
      #report-dialog .pbtn{min-height:44px}
      #report-dialog [hidden]{display:none}
      #report-hint{margin:2px 0 0;color:var(--secondary-text-color,#727272)}
      #report-error{border:1px solid var(--error-color,#db4437);border-radius:6px;padding:10px 12px}
      .report-actions{display:flex;flex-wrap:wrap;justify-content:flex-end;gap:8px;margin-top:12px}
      .report-button{font:inherit;padding:8px 12px;border:1px solid var(--divider-color);border-radius:6px;color:inherit;background:var(--primary-background-color);cursor:pointer}`;

export const REPORT_MARKUP = `<dialog id="report-dialog" aria-labelledby="report-title">
        <h2 id="report-title" tabindex="-1"></h2>
        <div id="report-support">
          <label id="report-message-label" for="report-message"></label>
          <p id="report-hint" data-message="reportHint"></p>
          <textarea id="report-message" maxlength="4000" rows="4" aria-describedby="report-hint" autofocus></textarea>
          <p id="report-disclosure"></p>
          <p><a href="${GUIDE_URL}" target="_blank" rel="noopener" data-message="reportGuide"></a></p>
          <fieldset id="report-how">
            <legend data-message="reportHow"></legend>
            <label><input id="report-automatic" type="radio" name="report-how" checked><span data-message="reportAutomatic"></span></label>
            <label><input id="report-manual" type="radio" name="report-how"><span data-message="reportManual"></span></label>
          </fieldset>
        </div>
        <div id="report-copy" hidden>
          <p data-message="reportManualIntro"></p>
          <p id="report-fuller" data-message="reportManualFuller"></p>
          <p><a href="${NEW_ISSUE_URL}" target="_blank" rel="noopener" data-message="reportNewIssue"></a></p>
          <textarea id="report-text" readonly rows="8" aria-labelledby="report-title"></textarea>
        </div>
        <div id="report-result" hidden>
          <p id="report-receipt"></p>
          <p id="report-quote"></p>
          <p><a id="report-issue" target="_blank" rel="noopener noreferrer" data-message="reportIssue"></a></p>
          <p data-message="reportIssueHint"></p>
        </div>
        <p id="report-error" role="alert" hidden></p>
        <p id="report-status" role="status"></p>
        <div class="report-actions">
          <button id="close-report" type="button" class="pbtn"></button>
          <button id="copy-report" type="button" class="pbtn primary" data-message="reportCopy" hidden></button>
          <button id="copy-reference" type="button" class="pbtn primary" data-message="reportCopyReference" hidden></button>
          <button id="send-report" type="button" class="pbtn primary" data-message="reportSubmit" disabled></button>
        </div>
      </dialog>`;

const TITLES = { support: 'reportOpen', manual: 'reportCopyTitle', sent: 'reportSentTitle' };

// Home Assistant can rebuild this page after navigation or a hidden tab.
const drafts = new WeakMap();

export class ReportDialog {
  // The open report (entryId, step, status, error, text, reference, issue), or null while the dialog is closed.
  #root; #host; #report = null;

  // host: hass(), messages(), entry(), the panel shown or null for All panels, and connection(), true while that
  // panel's page does not open: Home Assistant then reports what it knows about the connection.
  constructor(root, host) {
    this.#root = root;
    this.#host = host;
    const get = id => root.querySelector(id);
    get('#close-report').addEventListener('click', () => this.close());
    get('#send-report').addEventListener('click', () => this.#submit());
    get('#copy-report').addEventListener('click', () => this.#copy(this.#report?.text, () => get('#report-text').select()));
    get('#copy-reference').addEventListener('click', () => this.#copy(this.#report?.reference, () => {
      const sentence = get('#report-receipt').firstChild;
      const at = sentence.data.indexOf(this.#report.reference);
      getSelection().setBaseAndExtent(sentence, at, sentence, at + this.#report.reference.length);
    }));
    const message = get('#report-message');
    message.addEventListener('input', () => {
      const report = this.#report;
      if (!report) return;
      report.draft = { user: this.#host.hass().user.id, text: message.value, dialog: this };
      drafts.set(report.connectionKey, report.draft);
      this.render();
    });
    get('#report-dialog').addEventListener('cancel', event => {
      event.preventDefault();
      if (!this.#busy()) this.close();
    });
  }

  open() {
    if (this.#report) return;
    const root = this.#root;
    const { connection, user } = this.#host.hass();
    const saved = drafts.get(connection);
    const draft = saved?.user === user.id ? saved : null;
    this.#report = { entryId: this.#host.entry(), step: 'support', connectionKey: connection, draft };
    if (draft) draft.dialog = this;
    root.querySelector('#report-message').value = draft?.text ?? '';
    root.querySelector('#report-automatic').checked = true;
    root.querySelector('#report-manual').checked = false;
    this.render();
    root.querySelector('#report-dialog').showModal();
  }

  #busy() { return ['reportSending', 'reportLoading'].includes(this.#report?.status); }

  // Without a panel there is only the message to send.
  #ready() { return !this.#busy() && Boolean(this.#report.entryId || this.#root.querySelector('#report-message').value.trim()); }

  async #submit() {
    const report = this.#report;
    if (!report || !this.#ready()) return;
    const get = id => this.#root.querySelector(id);
    const manual = get('#report-manual').checked;
    // As drawn, so that what is sent is what the page says.
    const request = {
      type: `panel_assistant/sidebar_report/${manual ? 'copy' : 'send'}`,
      message: get('#report-message').value.trim(),
      ...(report.entryId ? { entry_id: report.entryId, connection: report.connection } : {}),
    };
    report.error = '';
    report.status = manual ? 'reportLoading' : 'reportSending';
    this.render();
    try {
      const reply = await this.#host.hass().callWS(request);
      if (manual) {
        if (typeof reply?.report !== 'string' || !reply.report) throw new Error('Invalid report');
        report.text = reply.report;
      } else {
        if (!/^PA-[1-9][0-9]{5}$/.test(reply?.reference) || !String(reply.issue_url).startsWith(FILLED_ISSUE)) {
          throw new Error('Invalid report receipt');
        }
        report.reference = reply.reference;
        report.issue = reply.issue_url;
        this.#forget(report);
      }
      if (this.#report !== report) return;
      report.step = manual ? 'manual' : 'sent';
    } catch {
      if (this.#report !== report) return;
      report.error = manual ? 'reportLoadFailed' : 'reportFailed';
    }
    report.status = '';
    this.render();
    // Submit was disabled meanwhile, which drops the keyboard focus.
    const next = get({ support: '#send-report', manual: '#copy-report', sent: '#report-title' }[report.step]);
    next.focus();
    // A quick reply finds Submit still focused, and focusing it again scrolls nothing: on a small panel
    // the error that just appeared would push both out of view.
    next.scrollIntoView({ block: 'nearest' });
  }

  async #copy(text, select) {
    const report = this.#report;
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      this.#forget(report);
      if (this.#report !== report) return;
      report.status = 'reportCopied';
    } catch {
      if (this.#report !== report) return;
      select();
      report.status = 'reportSelected';
    }
    this.render();
  }

  // Also when the page moves on. A message not sent or copied yet stays for the next time.
  close() {
    if (!this.#report) return;
    const { draft } = this.#report;
    if (draft?.dialog === this) draft.dialog = null;
    this.#report = null;
    this.#root.querySelector('#report-dialog').close();
    for (const id of ['#report-receipt', '#report-quote']) this.#root.querySelector(id).textContent = '';
    this.#root.querySelector('#report-text').value = '';
    this.#root.querySelector('#report-message').value = '';
  }

  // A late success still retires the submitted draft, but leaves any newer edit alone.
  #forget(report) {
    const { draft, connectionKey } = report;
    if (!draft || drafts.get(connectionKey) !== draft) return;
    drafts.delete(connectionKey);
    const dialog = draft.dialog;
    if (dialog) {
      dialog.#root.querySelector('#report-message').value = '';
      dialog.render();
    }
  }

  render() {
    const report = this.#report;
    if (!report) return;
    // The page went on to another panel, which this report is not about.
    if (report.entryId !== this.#host.entry()) { this.close(); return; }
    const get = id => this.#root.querySelector(id);
    const messages = this.#host.messages();
    const { step } = report;
    const busy = this.#busy();
    if (step === 'support' && !busy) report.connection = this.#host.connection();
    // Written only when it changes: a redraw must not repeat an announcement or drop a selection.
    const write = (id, text) => { if (get(id).textContent !== text) get(id).textContent = text; };
    const filled = key => report.reference ? formatFrontendMessage(messages[key], { reference: report.reference }) : '';
    write('#report-title', messages[TITLES[step]]);
    write('#report-error', messages[report.error] ?? '');
    write('#report-status', messages[report.status] ?? '');
    write('#report-message-label', messages[report.entryId ? 'reportMessageOptional' : 'reportMessage']);
    write('#report-disclosure', messages[!report.entryId ? 'reportSendsMessage' : report.connection ? 'reportSendsConnection' : 'reportSendsPanel']);
    write('#report-receipt', filled('reportReceipt'));
    write('#report-quote', filled('reportQuote'));
    write('#close-report', messages[step === 'support' ? 'reportCancel' : 'reportClose']);
    if (report.issue) get('#report-issue').setAttribute('href', report.issue);
    const text = step === 'manual' ? report.text : '';
    if (get('#report-text').value !== text) get('#report-text').value = text;
    get('#report-support').hidden = step !== 'support';
    get('#report-copy').hidden = get('#copy-report').hidden = step !== 'manual';
    get('#report-fuller').hidden = !report.entryId || report.connection;
    get('#report-result').hidden = get('#copy-reference').hidden = step !== 'sent';
    get('#report-error').hidden = !report.error;
    get('#report-how').disabled = get('#close-report').disabled = get('#report-message').disabled = busy;
    get('#send-report').hidden = step !== 'support';
    get('#send-report').disabled = !this.#ready();
  }
}
