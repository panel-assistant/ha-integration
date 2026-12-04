import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import * as synced from '../src/tokens.mjs';
import { WIZARD_CSS } from '../src/wizard-look.mjs';

const { TOKENS_CSS, COMPONENTS_CSS, TOKENS_SOURCE } = synced;

// Source-text reason: provenance hashes are the sync artifact's integrity contract.
test('every synced copy is the app file it names, unedited', () => {
  assert.match(TOKENS_SOURCE.commit, /^[0-9a-f]{40}$/);
  assert.deepEqual(Object.keys(TOKENS_SOURCE.sha256).sort(), ['COMPONENTS_CSS', 'ICON_SVG', 'NAME_SVG', 'TOKENS_CSS']);
  for (const [name, sha256] of Object.entries(TOKENS_SOURCE.sha256)) {
    assert.equal(createHash('sha256').update(synced[name], 'utf8').digest('hex'), sha256,
      `${name} in src/tokens.mjs differs from the app commit it names; run sync-tokens.mjs instead of editing it`);
  }
});

// Source-text reason: the shared stylesheet's token-only palette is the branding contract.
test('the wizard look is the synced tokens and components, and adds no colour of its own', () => {
  assert.ok(WIZARD_CSS.startsWith(TOKENS_CSS + COMPONENTS_CSS));
  const defined = new Set([...TOKENS_CSS.matchAll(/--([\w-]+):/g)].map(match => match[1]));
  for (const css of [COMPONENTS_CSS, WIZARD_CSS.slice(TOKENS_CSS.length)]) {
    assert.doesNotMatch(css.replace(/\/\*[^]*?\*\//g, ''), /#[0-9a-fA-F]{3,8}\b|rgba?\(/, 'a colour literal outside the tokens');
    for (const [, name] of css.matchAll(/var\(--([\w-]+)\)/g)) assert.ok(defined.has(name), `--${name} is not a token`);
  }
});

// Source-text reason: the browser layout test's split assertion is the app's own, copied unedited.
test('the setting-row split assertion is the app file it names, unedited', async () => {
  const [header, ...body] = (await readFile(new URL('./browser/unnecessary-splits.mjs', import.meta.url), 'utf8')).split('\n');
  const named = header.match(/^\/\/ Synced by sync-tokens\.mjs from panel-assistant\/android at ([0-9a-f]{40}): \S+ sha256 ([0-9a-f]{64}); do not edit\.$/);
  assert.ok(named, 'tests/browser/unnecessary-splits.mjs has no sync header; run sync-tokens.mjs instead of editing it');
  assert.equal(named[1], TOKENS_SOURCE.commit, 'the split assertion and the tokens come from one app commit');
  assert.equal(createHash('sha256').update(body.join('\n'), 'utf8').digest('hex'), named[2],
    'tests/browser/unnecessary-splits.mjs differs from the app file it names; run sync-tokens.mjs instead of editing it');
});

// Source-text reason: the gesture drawings are the app's own script, copied unedited.
test('the gesture drawings are the app file they name, unedited, with one export added', async () => {
  const [header, ...rest] = (await readFile(new URL('../src/gesture-animation.mjs', import.meta.url), 'utf8')).split('\n');
  const named = header.match(/^\/\/ Synced by sync-tokens\.mjs from panel-assistant\/android at ([0-9a-f]{40}): \S+ sha256 ([0-9a-f]{64}); do not edit\.$/);
  assert.ok(named, 'src/gesture-animation.mjs has no sync header; run sync-tokens.mjs instead of editing it');
  assert.equal(named[1], TOKENS_SOURCE.commit, 'the drawings and the tokens come from one app commit');
  const body = rest.join('\n');
  const exported = 'export default PaneldGestureAnimation;\n';
  assert.ok(body.endsWith(exported), 'the drawings end with their one export');
  assert.equal(createHash('sha256').update(body.slice(0, -exported.length), 'utf8').digest('hex'), named[2],
    'src/gesture-animation.mjs differs from the app file it names; run sync-tokens.mjs instead of editing it');
});
