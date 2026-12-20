import { execFileSync } from 'node:child_process';
import test from 'node:test';

test('the shipped widgets match the pinned Android sync', () => {
  execFileSync(process.execPath, [new URL('../sync-widgets.mjs', import.meta.url).pathname, '--check'], { stdio: 'inherit' });
});
