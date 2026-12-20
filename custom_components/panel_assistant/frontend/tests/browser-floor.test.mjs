import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { transform } from 'esbuild';

test('the shipped sidebar module uses syntax supported by Safari and iOS 15.4', async () => {
  const bundle = await readFile(new URL('../../static/ha-panel.js', import.meta.url), 'utf8');
  const options = { sourcefile: 'ha-panel.js', format: 'esm' };
  const modern = await transform(bundle, { ...options, target: 'esnext' });
  const floor = await transform(bundle, {
    ...options,
    target: ['safari15.4', 'ios15.4'],
    logOverride: { 'unsupported-regexp': 'error' },
  });
  // The same printer isolates changes made for the compatibility target.
  assert.ok(floor.code === modern.code, 'ha-panel.js requires syntax lowering for Safari or iOS 15.4');
});
