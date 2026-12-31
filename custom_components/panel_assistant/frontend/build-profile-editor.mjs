// Builds the Profiles page's YAML editor: src/profile-editor and CodeMirror 6 as one classic script, with the
// licence files of the packages in it. `npm run build` runs this first; every file it writes is committed.
import { createHash } from 'node:crypto';
import { readFile, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';

const root = fileURLToPath(new URL('.', import.meta.url));
const served = new URL('../static/profile-editor/', import.meta.url);

const { outputFiles: [bundle], metafile } = await build({
  absWorkingDir: root,
  entryPoints: ['src/profile-editor/index.mjs'],
  bundle: true,
  format: 'iife',
  globalName: 'ProfileCodeEditor',
  minify: true,
  legalComments: 'eof',
  banner: { js: '/*! @license CodeMirror 6 and bundled dependencies: MIT; see adjacent LICENSE.txt and NOTICE.txt */' },
  target: ['chrome83'],
  metafile: true,
  preserveSymlinks: true, // a linked node_modules keeps the paths read below
  write: false,
});

const directories = [...new Set(Object.keys(metafile.inputs)
  .flatMap(path => path.match(/^.*node_modules\/(?:@[^/]+\/)?[^/]+(?=\/)/)?.[0] ?? []))].sort();
const packages = [];
const copyrights = new Set();
let terms;
for (const directory of directories) {
  const file = path => readFile(new URL(`./${directory}/${path}`, import.meta.url), 'utf8');
  const { name, version, license } = JSON.parse(await file('package.json'));
  const text = await file('LICENSE');
  const lines = text.split('\n').filter(line => line.startsWith('Copyright '));
  if (license !== 'MIT' || !lines.length) throw Error(`${name} is not under the MIT licence with a copyright line`);
  packages.push(`${name} ${version}`);
  lines.forEach(line => copyrights.add(line));
  terms ??= text.slice(text.indexOf('Permission is hereby granted')).trim()
    .split(/\n{2,}/).map(paragraph => paragraph.replace(/\s*\n\s*/g, ' ')).join('\n\n');
}

await writeFile(new URL('codemirror.js', served), bundle.contents);
await writeFile(new URL('LICENSE.txt', served), `MIT License\n\n${[...copyrights].join('\n')}\n\n${terms}\n`);
await writeFile(new URL('NOTICE.txt', served), `This script contains the following MIT-licensed packages:

${packages.join('\n')}

Their collected copyright notices and the MIT permission and warranty text are in the adjacent LICENSE.txt.

The script is built by custom_components/panel_assistant/frontend/build-profile-editor.mjs from src/profile-editor and the package versions pinned in package-lock.json.
`);
// The content hash names the copy, so a browser never keeps an older editor after an update.
await writeFile(new URL('./src/profile-editor-version.mjs', import.meta.url),
  `// Written by build-profile-editor.mjs; do not edit.
export const PROFILE_EDITOR_VERSION = '${createHash('sha256').update(bundle.contents).digest('hex').slice(0, 16)}';\n`);
