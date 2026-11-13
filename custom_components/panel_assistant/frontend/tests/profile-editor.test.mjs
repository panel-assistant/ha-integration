import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import './fixtures/sidebar-harness.mjs';
import { PROFILE_EDITOR_SOURCE } from '../src/profile-editor-source.mjs';
import { PROFILE_EDITOR_URL, createProfileEditor, loadProfileEditor } from '../src/profile-editor-loader.mjs';

// Source-text reason: provenance hashes are the sync artifact's integrity contract.
test('every served editor file is the app file it names, unedited', () => {
  assert.match(PROFILE_EDITOR_SOURCE.commit, /^[0-9a-f]{40}$/);
  assert.deepEqual(Object.keys(PROFILE_EDITOR_SOURCE.sha256).sort(), ['LICENSE.txt', 'NOTICE.txt', 'codemirror.js']);
  for (const [name, sha256] of Object.entries(PROFILE_EDITOR_SOURCE.sha256)) {
    const bytes = readFileSync(new URL(`../../static/profile-editor/${name}`, import.meta.url));
    assert.equal(createHash('sha256').update(bytes).digest('hex'), sha256,
      `static/profile-editor/${name} differs from the app commit it names; run sync-profile-editor.mjs instead of editing it`);
  }
});

test('a failed load resolves to null and is tried again on the next call', async () => {
  const scripts = [];
  const head = globalThis.document.head;
  globalThis.document.head = { append: script => scripts.push(script) };
  try {
    const first = loadProfileEditor();
    assert.equal(loadProfileEditor(), first, 'one load at a time');
    assert.equal(scripts.length, 1);
    assert.equal(scripts[0].src, PROFILE_EDITOR_URL);
    assert.match(PROFILE_EDITOR_URL, /^\/panel_assistant\/usb\/profile-editor\/codemirror\.js\?v=[0-9a-f]{16}$/);
    scripts[0].fire('error');
    assert.equal(await first, null);
    const second = loadProfileEditor();
    assert.equal(scripts.length, 2);
    globalThis.ProfileCodeEditor = { create: () => 'editor' };
    scripts[1].fire('load');
    assert.equal(await second, globalThis.ProfileCodeEditor);
    assert.equal(await loadProfileEditor(), globalThis.ProfileCodeEditor);
    assert.equal(scripts.length, 2, 'a loaded editor is not fetched again');
  } finally {
    delete globalThis.ProfileCodeEditor;
    globalThis.document.head = head;
  }
});

test('without the bundle the editor is the page textarea with the same methods', () => {
  const host = globalThis.document.createElement('div');
  const textarea = globalThis.document.createElement('textarea');
  const changes = [];
  const editor = createProfileEditor(host, { value: 'id: a\n', readOnly: false, textarea, codeEditor: null, onChange: value => changes.push(value) });
  assert.deepEqual(Object.keys(editor).sort(), ['focus', 'getValue', 'setDiagnostics', 'setReadOnly', 'setSchema', 'setTheme', 'setValue']);
  assert.equal(editor.getValue(), 'id: a\n');
  assert.equal(textarea.readOnly, false);
  textarea.value = 'id: b\n';
  textarea.fire('input');
  assert.deepEqual(changes, ['id: b\n']);
  editor.setValue('id: c\n');
  assert.equal(textarea.value, 'id: c\n');
  editor.setReadOnly(true);
  assert.equal(textarea.readOnly, true);
  editor.setSchema([{ path: 'id' }]);
  editor.setDiagnostics([{ from: 0, to: 1, severity: 'error', message: 'x' }]);
  assert.deepEqual(host.children, [], 'the page textarea is used in place');
});

test('a throwing bundle falls back to a textarea made inside the host', () => {
  const host = globalThis.document.createElement('div');
  const editor = createProfileEditor(host, { value: 'x', label: 'Profile YAML', codeEditor: { create() { throw Error('no'); } } });
  assert.equal(host.children.length, 1);
  assert.equal(host.children[0].id, 'pr-yaml');
  assert.equal(host.children[0].readOnly, true);
  assert.equal(editor.getValue(), 'x');
});

test('the bundle is handed the host and the editor options only', () => {
  const calls = [];
  const codeEditor = { create: (host, options) => { calls.push([host, options]); return 'cm'; } };
  assert.equal(createProfileEditor('host', { value: 'v', codeEditor, textarea: 't', label: 'l' }), 'cm');
  assert.deepEqual(calls, [['host', { value: 'v' }]]);
});
