// Android owns the classic scripts, the pinned Pickles art and the CodeMirror build.
// After changing them, run node sync-widgets.mjs --pin <android checkout> and commit
// the resulting tools/shared-widgets.sha256 with the sources. Then run
//   node sync-widgets.mjs <android checkout> <commit>
//   npm run build
// CI checks each checkout offline. --check <android checkout> <commit> also compares
// the generated files directly with that revision, without writing either checkout.
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

const args = process.argv.slice(2);
const check = args[0] === '--check';
const pin = args[0] === '--pin';
if (check || pin) args.shift();
if (!(pin && args.length === 1 || check && !args.length || !pin && args.length === 2)) {
  throw Error('usage: node sync-widgets.mjs [--check] <android checkout> <commit> | --check | --pin <android checkout>');
}
const [checkout, ref] = args;
const local = path => new URL(path, import.meta.url);
const hash = data => createHash('sha256').update(data).digest('hex');
const assets = 'app/src/main/assets/';
const modules = {
  'card-column-alignment': 'export const { attach: alignCardColumns, normalize: normalizeCardColumns } = CardColumnAlignment;',
  'card-size-memory': 'export const cardSizeMemory = CardSizeMemory.attach;',
  'gesture-animation': 'export default PaneldGestureAnimation;',
};
const editor = ['codemirror.js', 'LICENSE.txt', 'NOTICE.txt'];
const paths = {
  ...Object.fromEntries(Object.keys(modules).map(name => [`src/${name}.mjs`, assets + name + '.js'])),
  '../static/pickles.svg': assets + 'pickles.svg',
  ...Object.fromEntries(editor.map(name => ['../static/profile-editor/' + name, assets + 'vendor/profile-editor/' + name])),
  'pickles/upstream.json': 'tools/pickles/upstream.json',
};
const manifest = 'tools/shared-widgets.sha256';
const sums = read => Object.values(paths).map(path => hash(read(path)) + '  ' + path + '\n').join('');
if (pin) {
  writeFileSync(join(checkout, manifest), sums(path => readFileSync(join(checkout, path))));
  process.exit(0);
}

const lock = local('shared-widgets.json');
const metadata = 'src/profile-editor-source.mjs';
const targets = [...Object.keys(paths), metadata];
const header = commit => `// Synced by sync-widgets.mjs from panel-assistant/android at ${commit}. Do not edit.\n`;
if (!checkout) {
  const { commit, sha256 } = JSON.parse(readFileSync(lock));
  if (!/^[a-f0-9]{40}$/.test(commit)) throw Error('Invalid widget revision');
  for (const path of targets) {
    const bytes = readFileSync(local(path));
    if (hash(bytes) !== sha256[path] || (path.endsWith('.mjs') && !bytes.toString().startsWith(header(commit)))) {
      throw Error(`${path} differs from the sync at ${commit}`);
    }
  }
} else {
  const git = (...args) => execFileSync('git', ['-C', checkout, ...args], { maxBuffer: 16 << 20 });
  const commit = git('rev-parse', '--verify', '--end-of-options', ref + '^{commit}').toString().trim();
  const read = path => git('show', commit + ':' + path);
  if (sums(read) !== read(manifest).toString()) throw Error('Android widget hashes differ. Refresh with --pin before syncing.');
  const files = Object.fromEntries(Object.entries(paths).map(([target, source]) => [target, read(source)]));
  for (const [name, exports] of Object.entries(modules)) {
    const path = `src/${name}.mjs`;
    let body = files[path].toString();
    // Select the shadow-root entry point. Never attach to the host document.
    if (name !== 'gesture-animation') {
      const end = '})(window, true);\n';
      if (!body.endsWith(end)) throw Error(`Unexpected panel bootstrap in ${name}`);
      body = body.slice(0, -end.length) + '})(globalThis, false);\n';
    }
    files[path] = header(commit) + body + exports + '\n';
  }
  const source = { repository: 'panel-assistant/android', commit,
    sha256: Object.fromEntries(editor.map(name => [name, hash(files['../static/profile-editor/' + name])])) };
  files[metadata] = header(commit) + `export const PROFILE_EDITOR_SOURCE = Object.freeze(${JSON.stringify(source)});\n`;
  const sha256 = Object.fromEntries(targets.map(path => [path, hash(files[path])]));
  files['shared-widgets.json'] = JSON.stringify({ commit, sha256 }, null, 2) + '\n';
  for (const [path, data] of Object.entries(files)) {
    if (!check) writeFileSync(local(path), data);
    else if (hash(readFileSync(local(path))) !== hash(data)) throw Error(`${path} differs from Android at ${commit}`);
  }
}
