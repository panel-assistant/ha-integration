import { formatFrontendMessage, frontendMessages } from './frontend-localization.mjs';
import { createProfileEditor, loadProfileEditor } from './profile-editor-loader.mjs';

// The editor's height when nobody has dragged it: about 34 lines of the shared editor's type.
const EDITOR_LINES = 34;

// Where an issue sits in the YAML. The panel reports a dotted path such as display.width_px, and
// sometimes an offset; without one, each key of the path is looked for below the previous one.
function issueRange(yaml, issue) {
  if (issue.offset != null) {
    const from = Number(issue.offset) || 0;
    return { from, to: Number(issue.end_offset) || from };
  }
  const keys = String(issue.path ?? '').split(/[.[\]]+/).filter(key => key && !/^\d+$/.test(key));
  if (!keys.length) return null;
  const lines = String(yaml).split('\n');
  let line = 0;
  let found = -1;
  for (const key of keys) {
    const pattern = new RegExp(`^\\s*(?:-\\s+)?["']?${key.replace(/[^\w-]/g, '\\$&')}["']?\\s*:`);
    const at = lines.findIndex((text, index) => index >= line && pattern.test(text));
    if (at < 0) break;
    found = at;
    line = at + 1;
  }
  if (found < 0) return null;
  const from = lines.slice(0, found).reduce((sum, text) => sum + text.length + 1, 0);
  return { from: from + lines[found].search(/\S|$/), to: from + lines[found].length };
}

// The YAML field of the Profiles page: its text, the panel's hints and marks, the lists of issues and changes under
// Check, its height and its full window. It knows nothing of which profile the text belongs to.
export class ProfilesEditor {
  #root; #host; #changedByHand; #moved;
  #editor; #editable=false; #quiet=false; #started=false; #theme=''; #language;
  #schema=null; #issues=null; #diff=null;
  #$ = id => this.#root.querySelector(`#pr-${id}`);
  get #m() { return frontendMessages('profiles',this.#host.hass()?.language); }
  // The editor follows Home Assistant's light or dark choice, as the page does, not the browser's.
  get #wantedTheme() { const dark=this.#host.hass()?.themes?.darkMode; return typeof dark==='boolean'?(dark?'dark':'light'):null; }

  // changed: the person edited the text. moved: the editor went into the full window or came back.
  constructor(root,host,{changed,moved}) {
    this.#root=root; this.#host=host; this.#changedByHand=changed; this.#moved=moved;
    // The page's textarea is the editor until the app's coloured editor loads, and stays if it never
    // does. Everything reads and writes the text through this object.
    this.#editor = createProfileEditor(this.#$('editor'), {
      textarea: this.#$('yaml'),
      codeEditor: null,
      readOnly: true,
      onChange: () => this.#changed(),
    });
    this.#$('expand').addEventListener('click',()=>this.#full(true));
    this.#$('full-close').addEventListener('click',()=>this.#full(false));
    // Escape closes the full window wherever focus is on the tab.
    this.#root.querySelector('#all-profiles').addEventListener('keydown',event=>{if(event.key==='Escape'&&!this.#$('full').hidden){event.preventDefault();this.#full(false);}});
    // Tab and Shift+Tab cycle inside the full window, as a dialog's do.
    this.#$('full').addEventListener('keydown',event=>{
      if(event.key!=='Tab')return;
      // A read-only editor takes no focus, so it is a stop only while it can be edited.
      const editor=this.#root.querySelector('#pr-full-home .cm-content')??this.#$('yaml');
      const stops=[editor?.isContentEditable||editor?.tagName==='TEXTAREA'&&!editor.hidden&&!editor.readOnly?editor:null,...['full-check','full-save','full-close'].map(id=>this.#$(id))].filter(el=>el&&!el.disabled&&!el.hidden);
      const at=stops.indexOf(this.#root.activeElement);
      const next=event.shiftKey?(at<=0?stops.length-1:at-1):(at<0||at===stops.length-1?0:at+1);
      event.preventDefault();stops[next]?.focus();
    });
    this.#grip();
  }

  get text() { return this.#editor.getValue(); }

  // Text the page puts in, which is not an edit; old issues and changes do not describe it.
  setText(value,editable) {
    this.#editable=editable;this.#issues=null;this.#diff=null;
    this.#quiet=true;
    try{this.#editor.setValue(value);this.#editor.setReadOnly(!editable);}finally{this.#quiet=false;}
    this.#render();
  }
  unlock() { this.#editable=true;this.#editor.setReadOnly(false); }
  setSchema(fields) { this.#schema=fields;this.#editor.setSchema(fields??[]); }
  // What a Check found (null before one; an issue without words of its own names a page text by `key`), and the panel's comparison with its active profile when it sent one.
  report(issues,diff=null) { this.#issues=issues;this.#diff=diff;this.#render(); }
  // Keeps up with Home Assistant's language and theme.
  follow() {
    if(this.#host.hass()?.language!==this.#language)this.#render();
    const theme=this.#wantedTheme??'';
    if(theme!==this.#theme){this.#theme=theme;this.#editor.setTheme?.(theme||null);}
  }
  #changed() { if(!this.#quiet)this.#changedByHand(); }

  // Focus is a convenience; a host without it (the test page) must not stop the edit.
  focus() {
    try {
      this.#editor.focus();
    } catch {}
  }

  // A focused button that becomes disabled drops focus to the page body, out of the dialog's keys; the
  // dialog itself takes it, so Escape and Tab still work while an action is pending.
  keepFocus() {
    const full=this.#$('full');
    if(!full.hidden){const active=this.#root.activeElement;if(!active||active.disabled||!full.contains(active))full.focus?.();}
  }

  // The editor over the whole window: the same editor moves there and back, so nothing is copied or lost.
  #full(open) {
    const frame=this.#$('editor-frame');
    this.#$('full').hidden=!open;
    (open?this.#$('full-home'):this.#$('editor-home')).append(frame);
    frame.classList?.toggle('pr-editor-full',open);
    this.#moved();
    // Focus after the move has been laid out; a moved editor does not take focus in the same task.
    setTimeout(()=>{
      try{
        if(!open){this.#$('expand').focus();return;}
        this.focus();
        // A dialog keeps focus inside it: the editor when it takes focus, else the close button.
        if(!this.#$('full').contains(this.#root.activeElement))this.#$('full-close').focus();
      }catch{/* a host without focus */}
    },0);
  }
  // Dragging the bar under the editor, or its arrow keys, sets the editor's height.
  #grip() {
    const grip=this.#$('grip'),frame=this.#$('editor-frame');
    if(frame.style)frame.style.height=`calc(${EDITOR_LINES} * 1.45 * 13px + 8px)`;
    const set=height=>{frame.style.height=`${Math.max(160,Math.round(height))}px`;};
    let start=0,from=0;
    grip.addEventListener('pointerdown',event=>{start=event.clientY;from=frame.getBoundingClientRect().height;grip.setPointerCapture?.(event.pointerId);});
    grip.addEventListener('pointermove',event=>{if(grip.hasPointerCapture?.(event.pointerId))set(from+event.clientY-start);});
    grip.addEventListener('keydown',event=>{
      const step=event.key==='ArrowDown'?40:event.key==='ArrowUp'?-40:0;
      if(step){event.preventDefault();set(frame.getBoundingClientRect().height+step);}
    });
  }

  // Swaps the textarea for the app's coloured editor once its script loads. The sidebar is attached by
  // the time a tab is shown, which CodeMirror needs to find the shadow root it styles.
  async start() {
    if (this.#started) return;
    this.#started = true;
    const codeEditor = await loadProfileEditor();
    if (!codeEditor) {
      this.#started = false;
      return;
    }
    const host = this.#$('editor');
    let editor;
    this.#quiet = true;
    try {
      host.hidden = false;
      editor = codeEditor.create(host, {
        value: this.text,
        readOnly: !this.#editable,
        theme: this.#wantedTheme ?? undefined,
        invalidDiagnostic: this.#m.invalidProfile,
        onChange: () => this.#changed(),
      });
    } catch {
      host.hidden = true;
      return;
    } finally {
      this.#quiet = false;
    }
    this.#$('yaml').hidden = true;
    this.#editor = editor;
    this.#theme = this.#wantedTheme ?? '';
    if (this.#schema) editor.setSchema(this.#schema);
    this.#render();
  }

  // One row per issue, by severity, and the same issues marked in the editor where they can be placed.
  #render() {
    this.#language = this.#host.hass()?.language;
    const m = this.#m;
    const root = this.#$('issues');
    root.replaceChildren();
    const yaml = this.text;
    const diagnostics = [];
    if (!this.#issues?.length) {
      const empty = document.createElement('p');
      empty.className = 'profile-empty';
      empty.textContent = this.#issues ? m.noIssues : m.notValidated;
      root.append(empty);
    }
    for (const issue of this.#issues ?? []) {
      const raw = String(issue.severity ?? 'error').toLowerCase();
      const severity = ['info', 'warning', 'error'].includes(raw) ? raw : 'error';
      const row = document.createElement('div');
      row.className = `profile-issue ${severity}`;
      const at = [];
      if (issue.path) at.push(String(issue.path));
      if (issue.line) at.push(issue.column ? formatFrontendMessage(m.lineColumn, { line: issue.line, column: issue.column }) : `line ${issue.line}`);
      const loc = document.createElement('span');
      loc.className = 'profile-issue-loc';
      loc.textContent = at.join(' · ') || severity;
      const message = document.createElement('span');
      message.textContent = String(issue.message || issue.code || m[issue.key] || m.invalidProfile);
      row.append(loc, message);
      root.append(row);
      const range = issue.path || issue.offset != null ? issueRange(yaml, issue) : null;
      if (range) diagnostics.push({ ...range, severity, message: message.textContent });
    }
    this.#editor.setDiagnostics(diagnostics);
    this.#renderDiff();
  }

  // The panel's comparison of the validated text with its active profile: one row per changed path,
  // before → after, as the Android page showed it. Nothing until a validation; cleared by the next edit.
  #renderDiff() {
    const m = this.#m;
    const root = this.#$('diff');
    root.replaceChildren();
    if (!this.#diff) return;
    if (!this.#diff.length) {
      const empty = document.createElement('p');
      empty.className = 'profile-empty';
      empty.textContent = this.#diff ? m.compareNoChanges : m.comparePending;
      root.append(empty);
      return;
    }
    const shown = value => (value == null ? m.compareUnset : String(value));
    for (const change of this.#diff) {
      const row = document.createElement('div');
      row.className = 'profile-diff-row';
      const path = document.createElement('div');
      path.className = 'profile-diff-path';
      path.textContent = String(change.path ?? '');
      const value = document.createElement('div');
      value.className = 'profile-diff-value';
      value.textContent = `${shown(change.before)} → ${shown(change.after)}`;
      row.append(path, value);
      root.append(row);
    }
  }
}
