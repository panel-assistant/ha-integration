// The All panels Settings card for voice (voice_settings.py): the wake words every panel listens for, the Assist
// pipeline each one starts, adding or importing a word, the stop word, and what the panels are doing about it. The
// Assist sounds sit in it too: a central group of their own (central-card.mjs), which panels may differ on.
import { element, option } from './dom-build.mjs';
import { keyedRows, setAttr, setHidden, setText } from './dom-update.mjs';
import { formatFrontendMessage, formatFrontendPlural } from './frontend-localization.mjs';

const ERRORS = {
  last_wake_word: 'voiceErrorLastWord', wake_word_refused: 'voiceErrorRefused', wake_word_unavailable: 'voiceErrorUnavailable',
  wake_word_download_failed: 'voiceErrorDownload', wake_word_name: 'voiceErrorName',
};
// The card's advanced parts: the word and pipeline list, adding a word, the stop word.
const ADVANCED_PARTS = 3;

export const VOICE_CSS = `/* Voice assistant (the signed-off draft 2c): Basic shows the word chips; Advanced, or the card's own reveal, shows
     one line per word with its pipeline menu, adding a word and the stop word. */
  .all .vw-chips{display:flex;flex-wrap:wrap;gap:8px;padding:2px 0 10px}
  .all .vw-chip{display:inline-flex;align-items:center;gap:7px;padding:5px 11px 5px 9px;border:1px solid var(--border2);border-radius:999px;font-size:14px;color:var(--text);background:var(--input-bg2);cursor:pointer}
  .all .vw-chip:has(input:checked){border-color:var(--accent);background:var(--info-bg)}
  .all .vw-chip input{margin:0;width:15px;height:15px;accent-color:var(--primary)}
  .all .vw-list{padding:2px 0 6px}
  .all .vw-hrow,.all .vw-row{display:flex;align-items:center;gap:10px;border-bottom:1px solid var(--config-divider)}
  .all .vw-hrow{font-size:12.5px;color:var(--dim);padding:4px 0 6px}
  .all .vw-hrow .vw-name{padding-left:26px}
  .all .vw-row{padding:7px 0}
  .all .vw-row:last-child{border-bottom:0}
  .all .vw-row input[type=checkbox]{margin:0;width:16px;height:16px;flex:none;accent-color:var(--primary)}
  .all .vw-name{flex:1 1 auto;min-width:0}
  .all .vw-name b{font-weight:500;color:var(--text);overflow-wrap:anywhere}
  .all .vw-name small{display:block;color:var(--dim);font-size:12.5px;margin-top:1px;overflow-wrap:anywhere}
  .all .vw-ctl{flex:none;min-width:0}
  .all .vw-ctl select{font:inherit;font-size:14px;height:32px;padding:0 6px;max-width:13em;background:var(--input-bg2);color:var(--text);border:1px solid var(--border2);border-radius:6px;text-overflow:ellipsis}
  .all .vw-ctl select:disabled{color:var(--disabled-fg);background:var(--disabled-bg)}
  .all .vw-stack>.flabel{flex:1 1 100%}
  .all .vw-stack>.fctl{flex:1 1 100%;max-width:100%;justify-content:flex-start;margin-left:0}
  .all .vw-add .fctl{gap:8px;flex-wrap:wrap}
  .all .vw-add select{min-width:0;max-width:100%}
  .all .vw-differed{margin:0 0 10px;font-size:13.5px}
  .all .vw-differed .linkbtn{margin-left:6px}
  .all #voice-file{display:none}`;

export const VOICE_MARKUP = `<section class="card vcard" id="voice-card" hidden><h2 id="voice-card-title"></h2>
      <div class="frow frow-field"><div class="flabel"><span id="label-voice-words"></span><small id="desc-voice-words" class="fsum"></small></div></div>
      <p id="voice-differed" class="notice vw-differed" role="status" hidden><span id="voice-differed-text"></span><button id="voice-dismiss" class="linkbtn" type="button"></button></p>
      <div id="voice-chips" class="vw-chips basic-only" role="group"></div>
      <div id="voice-list" class="vw-list adv" role="group"></div>
      <div class="frow frow-action vw-stack vw-add adv" id="voice-add-row"><div class="flabel"><span><span class="flabel-tail"><label for="voice-add" id="label-voice-add"></label><span class="adv-mark" role="img" id="voice-add-mark"></span></span></span><small class="fsum"><span id="desc-voice-add"></span> <a id="voice-train" class="linkbtn" href="https://panel-assistant.io/go/custom-wake-words" target="_blank" rel="noopener"></a></small></div><div class="fctl"><select id="voice-add"></select><button class="pbtn" type="button" id="voice-add-button"></button><input id="voice-file" type="file" accept=".json,.tflite" multiple></div></div>
      <div class="frow frow-compact adv" id="voice-stop-row"><div class="flabel"><span><span class="flabel-tail"><label for="voice-stop" id="label-voice-stop"></label><span class="adv-mark" role="img" id="voice-stop-mark"></span></span></span><small id="desc-voice-stop" class="fsum"></small></div><label class="fctl"><input id="voice-stop" type="checkbox"><span class="toggle"></span></label></div>
      <div id="assist-card" hidden>
        <div class="frow frow-compact" id="assist-row-voice_thinking_sound"><div class="flabel"><span><label for="assist-thinking" id="label-assist-thinking"></label></span><small id="desc-assist-thinking" class="fsum"></small><div id="assist-differs-voice_thinking_sound" class="rc-differs"></div></div><label class="fctl"><input id="assist-thinking" type="checkbox"><span class="toggle"></span></label></div>
        <div id="row-assist-result" class="frow" hidden><p id="assist-result" class="flabel muted" role="status" aria-live="polite"></p></div>
        <p id="assist-status" class="vw-status" role="status" aria-live="polite" hidden><span id="assist-pending"></span><span id="assist-older"></span></p>
      </div>
      <p id="voice-status" class="vw-status" role="status" aria-live="polite"></p>
      <div id="row-voice-result" class="frow" hidden><p id="voice-result" class="flabel muted" role="status" aria-live="polite"></p></div>
      <button class="cfg-more" id="voice-more" type="button" aria-expanded="false"></button>
    </section>`;

// The card's fixed texts, by element id.
export const VOICE_TEXT = {
  'voice-card-title': 'voiceCard', 'label-voice-words': 'voiceWords', 'desc-voice-words': 'voiceWordsDesc',
  'label-voice-add': 'voiceAdd', 'desc-voice-add': 'voiceAddDesc', 'voice-train': 'voiceTrainLink',
  'voice-add-button': 'voiceAddButton', 'label-voice-stop': 'voiceStopWord', 'desc-voice-stop': 'voiceStopWordDesc',
  'label-assist-thinking': 'assistThinking', 'desc-assist-thinking': 'assistThinkingDesc',
  'voice-dismiss': 'voiceDismiss',
};

function validVoice(view) {
  return Number.isInteger(view?.revision) && typeof view.seeded === 'boolean' && Array.isArray(view.wake_words) && Array.isArray(view.words) &&
    Array.isArray(view.community) && Array.isArray(view.assist_pipelines) && Boolean(view.pipelines) && typeof view.pipelines === 'object' &&
    Boolean(view.status) && typeof view.status === 'object' && Array.isArray(view.differed);
}

// A file the browser read, as base64 for the WebSocket.
async function base64(file) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let text = '';
  for (let at = 0; at < bytes.length; at += 0x8000) text += String.fromCharCode(...bytes.subarray(at, at + 0x8000));
  return btoa(text);
}

export class VoiceCard {
  #root; #host;
  // What Panel Assistant sent, the newest revision shown, the card's own reveal, its status line and the requests
  // waiting their turn.
  #view = null; #revision = -1; #revealed = false; #saving = false; #result = null; #queue = [];
  // What Home Assistant last sent, and each tick whose save has not been answered yet. A tick is sent as one word
  // chosen or dropped, which Home Assistant applies to the words it keeps then, so no save carries a stale list; the
  // card shows the kept words with these ticks applied.
  #kept = null; #ticks = [];
  #$ = id => this.#root.querySelector(`#${id}`);

  // host: hass(), advanced() (the Configure page's remembered view), active() and render() (the whole page), as
  // the central cards take them.
  constructor(root, host) {
    this.#root = root;
    this.#host = host;
    this.#$('voice-more').addEventListener('click', () => { this.#revealed = !this.#revealed; this.#host.render(); });
    this.#$('voice-dismiss').addEventListener('click', () => this.#enqueue({ type: 'panel_assistant/voice/dismiss' }));
    this.#$('voice-stop').addEventListener('change', () => this.#enqueue({ type: 'panel_assistant/voice/set', stop_word: this.#$('voice-stop').checked === true }));
    // The picker opens from the button's own click, which every browser counts as the user's gesture.
    this.#$('voice-add-button').addEventListener('click', () => {
      const chosen = this.#$('voice-add').value;
      if (chosen === 'import') this.#$('voice-file').click();
      else if (chosen) this.#enqueue({ type: 'panel_assistant/voice/add', wake_word: chosen }, 'voiceAdding');
    });
    this.#$('voice-file').addEventListener('change', event => this.#import(event?.target?.files ?? this.#$('voice-file').files));
  }

  async load() {
    try {
      const view = await this.#host.hass().callWS({ type: 'panel_assistant/voice' });
      if (this.#host.active()) this.#show(view);
    } catch { /* An older Panel Assistant keeps no central voice settings; the card stays hidden. */ }
    this.#host.render();
  }

  // Home Assistant numbers every change: a reply or a read that left before a later change and arrives after it is
  // older than what the card shows, and is not shown.
  #show(view) {
    if (!validVoice(view) || view.revision < this.#revision) return;
    this.#revision = view.revision;
    this.#kept = view;
    this.#view = { ...view, wake_words: this.#ticked(view.wake_words, this.#ticks) };
  }

  // The kept words with ticks applied in order, in the order the words are listed.
  #ticked(words, ticks) {
    const chosen = new Set(words);
    for (const { word, on } of ticks) on ? chosen.add(word) : chosen.delete(word);
    const order = (this.#kept?.words ?? []).map(item => item.id);
    const place = id => (order.includes(id) ? order.indexOf(id) : order.length);
    return [...chosen].sort((a, b) => place(a) - place(b));
  }

  #enqueue(message, busy = 'saving') {
    this.#queue.push([message, busy]);
    this.#send();
  }

  // One request at a time, in the order chosen.
  async #send() {
    const hass = this.#host.hass();
    if (this.#saving || !hass?.callWS) return;
    this.#saving = true;
    while (this.#queue.length) {
      const [message, busy] = this.#queue.shift();
      this.#result = { kind: 'busy', key: busy };
      this.#host.render();
      try {
        const reply = await hass.callWS(message);
        this.#ticks = this.#ticks.filter(item => item.message !== message);
        this.#show(reply);
        this.#result = message.type.endsWith('/dismiss') ? null : { kind: 'ok', key: 'voiceSaved' };
      } catch (error) {
        // Home Assistant itself refuses an import whose file is empty or too large, as invalid_format.
        const unusable = error?.code === 'invalid_format' && message.type.endsWith('/import');
        this.#result = { kind: 'error', key: unusable ? 'voiceErrorRefused' : ERRORS[error?.code] ?? 'errorFailed' };
        // A refused change leaves the boxes as Home Assistant kept them.
        const result = this.#result;
        this.#ticks = this.#ticks.filter(item => item.message !== message);
        await this.load();
        this.#result = result;
      }
    }
    this.#saving = false;
    this.#host.render();
  }

  // A trained wake word is its .json manifest and its .tflite model, chosen together.
  async #import(files) {
    const list = Array.from(files ?? []);
    const manifest = list.find(file => /\.json$/i.test(file.name));
    const model = list.find(file => /\.tflite$/i.test(file.name));
    this.#$('voice-file').value = '';
    if (!manifest || !model || list.length !== 2) {
      this.#result = { kind: 'error', key: 'voiceImportFiles' };
      this.#host.render();
      return;
    }
    try {
      this.#enqueue({ type: 'panel_assistant/voice/import', name: manifest.name, manifest: await manifest.text(), model: await base64(model) }, 'voiceAdding');
    } catch {
      this.#result = { kind: 'error', key: 'errorFailed' };
      this.#host.render();
    }
  }

  #choose(word, on) {
    const message = { type: 'panel_assistant/voice/set', [on ? 'enable' : 'disable']: word };
    this.#ticks.push({ word, on, message });
    this.#view = { ...this.#view, wake_words: this.#ticked(this.#kept.wake_words, this.#ticks) };
    this.#enqueue(message);
  }

  // The owner left Settings.
  left() { if (!this.#saving) this.#result = null; }

  // The card follows the Configure page's remembered view, plus its own reveal, as the app's cards do.
  render(messages) {
    const view = this.#view;
    const card = this.#$('voice-card');
    setHidden(card, !view?.visible);
    if (!view) return;
    const advanced = this.#host.advanced();
    const open = advanced || this.#revealed;
    setAttr(card, 'class', open ? 'card vcard show-adv' : 'card vcard');
    const more = this.#$('voice-more');
    setHidden(more, advanced);
    setAttr(more, 'aria-expanded', String(open));
    setText(more, open ? messages.voiceHideAdvanced : formatFrontendMessage(messages.voiceShowAdvanced, { count: ADVANCED_PARTS }));
    for (const id of ['voice-add-mark', 'voice-stop-mark']) { setAttr(this.#$(id), 'aria-label', messages.voiceAdvancedMark); setText(this.#$(id), '◆'); }
    setAttr(this.#$('voice-chips'), 'aria-label', messages.voiceWords);
    setAttr(this.#$('voice-list'), 'aria-label', messages.voiceListLabel);
    const chosen = new Set(view.wake_words);
    const words = view.words.filter(word => typeof word?.id === 'string' && typeof word.phrase === 'string');
    const language = this.#host.hass()?.language;
    keyedRows(this.#$('voice-chips'), words, word => word.id, word => JSON.stringify([word, chosen.has(word.id)]), word => {
      const box = element('input', { type: 'checkbox', id: `voice-chip-${word.id}` });
      box.checked = chosen.has(word.id);
      box.addEventListener('change', () => this.#choose(word.id, box.checked === true));
      const chip = element('label', { class: 'vw-chip' });
      chip.append(box, element('span', {}, word.phrase));
      return chip;
    });
    const pipelines = view.assist_pipelines.filter(row => typeof row?.id === 'string' && typeof row.name === 'string');
    const rows = [{ head: true }, ...words];
    const listed = keyedRows(this.#$('voice-list'), rows, row => row.head ? 'head' : row.id,
      row => JSON.stringify([row, chosen.has(row.id), view.pipelines[row.id] ?? '', pipelines, language]), row => {
        if (row.head) {
          const head = element('div', { class: 'vw-hrow', 'aria-hidden': 'true' });
          head.append(element('span', { class: 'vw-name' }, messages.voiceWordHeader), element('span', {}, messages.voiceStarts));
          return head;
        }
        const line = element('div', { class: 'vw-row', id: `voice-row-${row.id}` });
        const box = element('input', { type: 'checkbox', id: `voice-word-${row.id}`, 'aria-label': formatFrontendMessage(messages.voiceListenFor, { word: row.phrase }) });
        box.checked = chosen.has(row.id);
        box.addEventListener('change', () => this.#choose(row.id, box.checked === true));
        const name = element('div', { class: 'vw-name' });
        name.append(element('b', {}, row.phrase));
        if (row.source === 'community' || row.source === 'own') {
          const small = element('small', {}, `${row.source === 'community' ? messages.voiceCommunity : messages.voiceOwn} · `);
          const remove = element('button', { class: 'linkbtn', type: 'button', id: `voice-remove-${row.id}`,
            'aria-label': formatFrontendMessage(messages.voiceRemoveLabel, { word: row.phrase }) }, messages.voiceRemove);
          remove.addEventListener('click', () => this.#enqueue({ type: 'panel_assistant/voice/remove', wake_word: row.id }));
          small.append(remove);
          name.append(small);
        }
        const current = view.pipelines[row.id] ?? '';
        const select = element('select', { id: `voice-pipeline-${row.id}`, 'aria-label': formatFrontendMessage(messages.voicePipelineFor, { word: row.phrase }) });
        select.append(option('', messages.voicePreferred), ...pipelines.map(pipeline => option(pipeline.id, pipeline.name)));
        // A pipeline Home Assistant no longer has stays shown under its id.
        if (current && !pipelines.some(pipeline => pipeline.id === current)) select.append(option(current, current));
        select.value = current;
        select.disabled = !chosen.has(row.id);
        select.addEventListener('change', () => this.#enqueue({ type: 'panel_assistant/voice/set', wake_word: row.id, pipeline: select.value }));
        const control = element('div', { class: 'vw-ctl' });
        control.append(select);
        line.append(box, name, control);
        line.pipeline = select;
        return line;
      });
    // A choice that was not saved goes back to the pipeline Home Assistant keeps.
    if (!this.#saving) for (const { item, pipeline } of listed) {
      const kept = view.pipelines[item.id] ?? '';
      if (pipeline && pipeline.value !== kept) pipeline.value = kept;
    }
    const add = this.#$('voice-add');
    const community = view.community.filter(row => typeof row?.id === 'string' && typeof row.phrase === 'string');
    const signature = JSON.stringify([community, language]);
    if (add.dataset?.signature !== signature) {
      const value = add.value;
      add.replaceChildren();
      if (community.length) {
        const group = element('optgroup', { label: messages.voiceCommunity });
        group.append(...community.map(row => option(row.id, row.phrase)));
        add.append(group);
      }
      const own = element('optgroup', { label: messages.voiceOwn });
      own.append(option('import', messages.voiceImport));
      add.append(own);
      add.value = value;
      if (!add.value) add.value = community[0]?.id ?? 'import';
      if (add.dataset) add.dataset.signature = signature;
    }
    if (!this.#saving) this.#$('voice-stop').checked = view.stop_word === true;
    // Shown once, until the owner dismisses it.
    const differed = view.differed.filter(row => typeof row?.panel === 'string');
    setHidden(this.#$('voice-differed'), differed.length === 0);
    const differs = differed.map(row => {
      const parts = [];
      if (row.gains?.length) parts.push(formatFrontendMessage(messages.voiceDifferedAdds, { words: row.gains.join(', ') }));
      if (row.loses?.length) parts.push(formatFrontendMessage(messages.voiceDifferedDrops, { words: row.loses.join(', ') }));
      return `${row.panel} (${parts.join('; ')})`;
    });
    setText(this.#$('voice-differed-text'), differed.length ? `${messages.voiceDiffered} ${differs.join(', ')}.` : '');
    const status = view.status;
    const lines = [];
    if (!view.seeded) lines.push(['', messages.voiceUnseeded]);
    else if (Array.isArray(status.following) && status.following.length) {
      lines.push(['ok', formatFrontendPlural(messages, 'voiceFollowing', 'voiceFollowing', status.following.length, { count: status.following.length })]);
    }
    const waiting = view.seeded && Array.isArray(status.waiting) ? status.waiting.filter(panel => typeof panel === 'string') : [];
    if (waiting.length) lines.push(['', formatFrontendPlural(messages, 'rendererPending', 'rendererPendingMany', waiting.length, { panels: waiting.join(', ') })]);
    for (const [rows, text] of [[status.installing, messages.voiceInstalling], [status.no_copy, messages.voiceNoCopy]]) {
      for (const row of Array.isArray(rows) ? rows : []) {
        if (typeof row?.panel === 'string' && Array.isArray(row.words)) lines.push(['warn', formatFrontendMessage(text, { words: row.words.join(', '), panel: row.panel })]);
      }
    }
    for (const panel of Array.isArray(status.cannot_follow) ? status.cannot_follow : []) {
      if (typeof panel === 'string') lines.push(['warn', formatFrontendMessage(messages.voiceCannotFollow, { panel })]);
    }
    keyedRows(this.#$('voice-status'), lines, line => line.join('\n'), () => '', ([kind, text]) => element('span', kind ? { class: kind } : {}, text));
    setHidden(this.#$('voice-status'), lines.length === 0);
    const result = this.#$('voice-result');
    setText(result, this.#result ? messages[this.#result.key] ?? '' : '');
    setHidden(this.#$('row-voice-result'), !this.#result);
    setAttr(result, 'data-kind', this.#result ? this.#result.kind : null);
  }
}
