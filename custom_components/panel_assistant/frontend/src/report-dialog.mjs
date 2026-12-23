// The Report a problem dialog of an unreachable panel: the owner reads the exact report Panel Assistant prepared,
// then sends it or copies it. Nothing is sent before they press Send.
export const REPORT_CSS = `#report-dialog{box-sizing:border-box;width:min(520px,calc(100% - 32px));max-height:calc(100% - 32px);overflow:auto;border:1px solid var(--divider-color);border-radius:12px;padding:20px;background:var(--card-background-color);color:var(--primary-text-color)}
      #report-dialog::backdrop{background:#0008}
      #report-dialog h2{margin:0}
      #report-dialog textarea,#report-dialog input{box-sizing:border-box;width:100%;margin:8px 0;font:inherit;color:inherit;background:var(--primary-background-color)}
      #report-dialog textarea{resize:vertical}
      #report-dialog label{display:block}
      .report-actions{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}
      .report-button{font:inherit;padding:8px 12px;border:1px solid var(--divider-color);border-radius:6px;color:inherit;background:var(--primary-background-color)}
      .report-button:not(:disabled){cursor:pointer}
      .report-button:disabled{opacity:.6}`;

export const REPORT_MARKUP = `<dialog id="report-dialog" aria-labelledby="report-title" aria-describedby="report-disclosure">
        <h2 id="report-title" data-message="reportOpen"></h2>
        <p id="report-disclosure" data-message="reportDisclosure"></p>
        <div id="report-preview" hidden>
          <label for="report-text" data-message="reportPreview"></label>
          <textarea id="report-text" readonly rows="6"></textarea>
          <button id="copy-report" type="button" class="report-button" data-message="reportCopy"></button>
        </div>
        <p id="report-status" role="status"></p>
        <div id="report-result" hidden>
          <label for="report-reference" data-message="reportReference"></label>
          <input id="report-reference" type="text" readonly>
          <button id="copy-reference" type="button" class="report-button" data-message="reportCopyReference"></button>
        </div>
        <p id="report-copy-status" role="status"></p>
        <div class="report-actions">
          <button id="close-report" type="button" class="report-button" data-message="reportClose" autofocus></button>
          <button id="send-report" type="button" class="report-button" data-message="reportSend" disabled></button>
        </div>
      </dialog>`;

export class ReportDialog {
  // The open report (entryId, status, copyStatus, token, text, reference), or null while the dialog is closed.
  #root; #host; #report = null;

  // host: hass(), messages() and entry(), the selected panel's config entry id while the sidebar is on the page.
  constructor(root, host) {
    this.#root = root;
    this.#host = host;
    root.querySelector('#open-report').addEventListener('click', () => this.#open());
    root.querySelector('#close-report').addEventListener('click', () => this.close());
    root.querySelector('#send-report').addEventListener('click', () => this.#send());
    root.querySelector('#copy-report').addEventListener('click', () => this.#copy('#report-text'));
    root.querySelector('#copy-reference').addEventListener('click', () => this.#copy('#report-reference'));
    root.querySelector('#report-dialog').addEventListener('cancel', event => {
      event.preventDefault();
      if (this.#report?.status !== 'reportSending') this.close();
    });
  }

  async #open() {
    const root = this.#root;
    if (this.#report || root.querySelector('#open-report').hidden) return;
    const entryId = this.#host.entry();
    if (!entryId) return;
    const report = { entryId, status: 'reportLoading' };
    this.#report = report;
    this.#draw();
    root.querySelector('#report-dialog').showModal();
    try {
      const reply = await this.#host.hass().callWS({ type: 'panel_assistant/sidebar_report', entry_id: report.entryId });
      if (this.#report !== report) return;
      if (typeof reply?.token !== 'string' || !reply.token || typeof reply?.report !== 'string' || !reply.report) {
        throw new Error('Invalid report preview');
      }
      report.token = reply.token;
      report.text = reply.report;
      report.status = '';
    } catch (error) {
      if (this.#report !== report) return;
      report.status = ['stale_report', 'not_available'].includes(error?.code) ? 'reportRefresh' : 'reportLoadFailed';
    }
    this.#draw();
  }

  async #send() {
    const report = this.#report;
    if (!report?.token || report.status === 'reportSending') return;
    report.status = 'reportSending';
    report.copyStatus = '';
    this.#draw();
    try {
      const reply = await this.#host.hass().callWS({
        type: 'panel_assistant/sidebar_report/send', entry_id: report.entryId, token: report.token,
      });
      if (this.#report !== report) return;
      if (!/^PA-[1-9][0-9]{5}$/.test(reply?.reference)) throw new Error('Invalid report reference');
      report.reference = reply.reference;
      report.token = null;
      report.status = 'reportSent';
    } catch (error) {
      if (this.#report !== report) return;
      if (['stale_report', 'not_available'].includes(error?.code)) {
        report.token = null;
        report.status = 'reportRefresh';
      } else {
        report.status = 'reportSendFailed';
      }
    }
    this.#draw();
    if (report.reference) this.#root.querySelector('#report-reference').focus();
  }

  async #copy(selector) {
    const report = this.#report;
    const field = this.#root.querySelector(selector);
    if (!report || !field.value) return;
    try {
      await navigator.clipboard.writeText(field.value);
      if (this.#report !== report) return;
      report.copyStatus = 'reportCopied';
    } catch {
      if (this.#report !== report) return;
      field.focus();
      field.select();
      report.copyStatus = 'reportSelected';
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
    root.querySelector('#report-reference').value = '';
  }

  // The page was drawn for this panel; a report on another one closes.
  render(entryId) {
    if (this.#report && this.#report.entryId !== entryId) this.close();
    this.#draw();
  }

  #draw() {
    const report = this.#report;
    if (!report) return;
    const root = this.#root;
    const messages = this.#host.messages();
    const sending = report.status === 'reportSending';
    const preview = root.querySelector('#report-text');
    if (preview.value !== (report.text ?? '')) preview.value = report.text ?? '';
    const reference = root.querySelector('#report-reference');
    if (reference.value !== (report.reference ?? '')) reference.value = report.reference ?? '';
    root.querySelector('#report-preview').hidden = !report.text;
    root.querySelector('#report-result').hidden = !report.reference;
    const status = root.querySelector('#report-status');
    const copyStatus = root.querySelector('#report-copy-status');
    const statusText = messages[report.status] ?? '';
    const copyText = messages[report.copyStatus] ?? '';
    if (status.textContent !== statusText) status.textContent = statusText;
    if (copyStatus.textContent !== copyText) copyStatus.textContent = copyText;
    root.querySelector('#close-report').disabled = sending;
    root.querySelector('#send-report').disabled = sending || !report.token;
    root.querySelector('#send-report').hidden = Boolean(report.reference);
  }
}
