import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { appRem, APP_REM_PX } from '../src/page-base.mjs';
import { TOKENS_CSS, COMPONENTS_CSS } from '../src/tokens.mjs';
import { ALL_PANELS_CSS } from '../src/all-panels.mjs';
import { WIZARD_CSS } from '../src/wizard-look.mjs';

// Every rem length, as the shared CSS writes them.
const REM = /(?<![\w.#])(\d*\.?\d+)rem\b/g;

test('a rem length becomes the pixels it computes to in the app document', () => {
  assert.equal(APP_REM_PX, 16);
  assert.equal(appRem('.nav a{font-size:.95rem;margin:-0.5rem 1rem 1.25rem}'), '.nav a{font-size:15.2px;margin:-8px 16px 20px}');
  assert.equal(appRem('a{width:calc(100% - 2rem)}@media (max-width:40rem){b{gap:.625rem}}'), 'a{width:calc(100% - 32px)}@media (max-width:640px){b{gap:10px}}');
  assert.equal(appRem('1rem,.5rem'), '16px,8px');
  assert.equal(appRem('.25rem,#25rem,x25rem,.size25rem,1.25remix'), '4px,#25rem,x25rem,.size25rem,1.25remix');
});

test('the derivation is exact for every rem length in the shared CSS', () => {
  const source = TOKENS_CSS + COMPONENTS_CSS + ALL_PANELS_CSS + WIZARD_CSS;
  const lengths = [...source.matchAll(REM)].map(m => m[1]);
  assert.ok(lengths.length > 20, 'the shared CSS sizes text in rem');
  for (const n of lengths) {
    const px = Number(appRem(`x{a:${n}rem}`).match(/a:(.*)px/)[1]);
    assert.ok(Math.abs(px - Number(n) * 16) < 1e-9, `${n}rem became ${px}px`);
  }
  // Nothing else changes: removing every rem length from both leaves the same text.
  assert.equal(appRem(source).replace(/-?\d*\.?\d+px/g, ''), source.replace(/-?\d*\.?\d+(rem|px)/g, ''));
});

test('no rem length reaches a shadow root in Home Assistant\'s document', () => {
  for (const file of ['../src/sidebar-panel.mjs', '../src/ha-install-panel.mjs']) {
    const text = readFileSync(new URL(file, import.meta.url), 'utf8');
    assert.match(text, /<style>\$\{appRem\(/, `${file} injects its shared CSS through appRem`);
  }
  for (const css of [appRem(TOKENS_CSS + COMPONENTS_CSS + ALL_PANELS_CSS), appRem(WIZARD_CSS)]) assert.equal([...css.matchAll(REM)].length, 0);
});
