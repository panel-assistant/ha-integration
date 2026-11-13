// Copy the Android app's profile editor into the files Home Assistant serves, pinned to one app commit.
//
//   node sync-profile-editor.mjs <panel-assistant/android checkout> <commit>
//
// The app builds a CodeMirror editor (tools/profile-editor) into
// app/src/main/assets/vendor/profile-editor; this copies its three files byte for byte into
// static/profile-editor, served beside ha-panel.js, and records the commit and each file's hash in
// src/profile-editor-source.mjs. tests/profile-editor-source.test.mjs fails when a served copy no
// longer matches the hash recorded here, so a hand edit cannot pass as a sync. The editor is kept out
// of ha-panel.js and loaded only when the Profiles tab opens.
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdirSync, writeFileSync } from 'node:fs';

const FILES = ['codemirror.js', 'LICENSE.txt', 'NOTICE.txt'];
const [checkout, ref] = process.argv.slice(2);
if (!checkout || !ref) {
  console.error('usage: node sync-profile-editor.mjs <panel-assistant/android checkout> <commit>');
  process.exit(2);
}
const commit = execFileSync('git', ['-C', checkout, 'rev-parse', '--verify', `${ref}^{commit}`], { encoding: 'utf8' }).trim();
const show = name => execFileSync('git', ['-C', checkout, 'show', `${commit}:app/src/main/assets/vendor/profile-editor/${name}`],
  { maxBuffer: 16 * 1024 * 1024 });
const target = new URL('../static/profile-editor/', import.meta.url);
mkdirSync(target, { recursive: true });
const sha256 = {};
for (const name of FILES) {
  const bytes = show(name);
  writeFileSync(new URL(name, target), bytes);
  sha256[name] = createHash('sha256').update(bytes).digest('hex');
}
const source = { repository: 'panel-assistant/android', commit, sha256 };
writeFileSync(new URL('./src/profile-editor-source.mjs', import.meta.url),
  `// Synced by sync-profile-editor.mjs from ${source.repository} at ${commit}; do not edit.\n`
  + `export const PROFILE_EDITOR_SOURCE = Object.freeze(${JSON.stringify(source)});\n`);
console.log(`profile editor: synced ${FILES.join(', ')} at ${commit}`);
