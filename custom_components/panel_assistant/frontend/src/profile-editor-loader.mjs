// The profile editor: the Android app's CodeMirror build, served beside ha-panel.js and loaded only
// when it is first needed, so the sidebar module stays small. Without it, a plain textarea takes its
// place with the same methods, as the app's own page did.
import { PROFILE_EDITOR_SOURCE } from './profile-editor-source.mjs';

// The content hash names the copy, so a browser never keeps an older editor after a sync.
export const PROFILE_EDITOR_URL = '/panel_assistant/usb/profile-editor/codemirror.js'
  + `?v=${PROFILE_EDITOR_SOURCE.sha256['codemirror.js'].slice(0, 16)}`;

let loading = null;

// Resolves to the ProfileCodeEditor global, or null when the script cannot load. A failure is not
// remembered, so a later call tries again.
export function loadProfileEditor(url = PROFILE_EDITOR_URL) {
  if (globalThis.ProfileCodeEditor?.create) return Promise.resolve(globalThis.ProfileCodeEditor);
  loading ??= new Promise(resolve => {
    try {
      const script = document.createElement('script');
      script.src = url;
      script.async = true;
      script.addEventListener('load', () => resolve(globalThis.ProfileCodeEditor?.create ? globalThis.ProfileCodeEditor : null));
      script.addEventListener('error', () => resolve(null));
      document.head.append(script);
    } catch {
      resolve(null);
    }
  }).then(editor => {
    if (!editor) loading = null;
    return editor;
  });
  return loading;
}

// The editor on host, which must already be attached (CodeMirror finds its shadow root from it).
// options: { value, readOnly, theme, phrases, invalidDiagnostic, onChange, codeEditor, textarea, label };
// codeEditor is what loadProfileEditor resolved to, and textarea is the page's own field to fall back
// to (one is made inside host when it is not given). Returns getValue, setValue, setReadOnly,
// setSchema, setTheme, setDiagnostics and focus either way.
export function createProfileEditor(host, options = {}) {
  const { codeEditor, textarea, label, ...editorOptions } = options;
  if (codeEditor?.create) {
    try {
      return codeEditor.create(host, editorOptions);
    } catch {}
  }
  const fallback = textarea ?? document.createElement('textarea');
  if (!textarea) {
    fallback.id = 'pr-yaml';
    if (label) fallback.setAttribute('aria-label', label);
    host.append(fallback);
  }
  fallback.spellcheck = false;
  fallback.readOnly = editorOptions.readOnly !== false;
  fallback.value = String(editorOptions.value ?? '');
  fallback.addEventListener('input', () => editorOptions.onChange?.(fallback.value));
  return {
    getValue: () => fallback.value,
    setValue: value => { fallback.value = String(value ?? ''); },
    setReadOnly: value => { fallback.readOnly = !!value; },
    setSchema() {},
    setTheme() {},
    setDiagnostics() {},
    focus: () => fallback.focus(),
  };
}
