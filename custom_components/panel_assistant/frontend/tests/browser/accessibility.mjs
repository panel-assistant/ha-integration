// Every All panels tab and every step of the USB installer, in light and dark, against WCAG 2.2 level A and AA: text
// contrast, names on controls and touch target size, as axe-core measures them. Run after `npm run build`:
//   node tests/browser/accessibility.mjs        (CHROME may name the Chromium binary, BUNDLE another ha-panel.js)
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { chromium } from 'playwright-core';
import { TABS, server } from './sidebar-fixture.mjs';

const AXE = readFileSync(createRequire(import.meta.url).resolve('axe-core/axe.min.js'), 'utf8');
const RULES = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'];
const installer = pathToFileURL(fileURLToPath(new URL('../../dist/index.html', import.meta.url))).href;
const STEPS = ['preparing', 'connect', 'checking', 'allow', 'confirm', 'progress', 'done', 'error'];
const chrome = [process.env.CHROME, '/usr/bin/google-chrome', '/usr/bin/chromium'].find(file => file && existsSync(file));
const browser = await chromium.launch({ executablePath: chrome, args: ['--no-sandbox', '--allow-file-access-from-files'] });

async function openTab(page, [tab, ready, , query = ''], dark) {
  await page.goto(`http://127.0.0.1:${server.address().port}/?tab=${tab}${query}&dark=${dark ? 1 : 0}`);
  await page.waitForFunction(ready, null, { timeout: 15000 });
  await page.evaluate(() => document.querySelector('panel-assistant-sidebar').shadowRoot.querySelectorAll('details').forEach(d => { d.open = true; }));
}
// The installer needs a panel on USB to move on by itself, so each step is shown the way the page shows it.
async function openStep(page, step) {
  await page.goto(installer);
  await page.evaluate(name => {
    for (const section of document.querySelectorAll('section.step')) section.hidden = section.id !== `step-${name}`;
    document.querySelectorAll('details').forEach(d => { d.open = true; });
  }, step);
}
/** The page's failures, one line per rule, element and measured value. */
async function failures(page) {
  await page.evaluate(AXE);
  return page.evaluate(async runOnly => {
    const { violations } = await window.axe.run(document, { runOnly, resultTypes: ['violations'] });
    return violations.flatMap(rule => rule.nodes.map(node => {
      const seen = node.any[0]?.data;
      return `${rule.id} ${node.target.flat().join(' ')}${seen?.contrastRatio ? ` ${seen.contrastRatio}:1, ${seen.fgColor} on ${seen.bgColor}` : ''}`;
    }));
  }, RULES);
}
/** Open one state in one theme and return its failures. */
async function check(open, dark) {
  // Reduced motion stops a transition from being measured half way through its colours.
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 }, colorScheme: dark ? 'dark' : 'light', reducedMotion: 'reduce' });
  try { await open(page); return await failures(page); } finally { await page.close(); }
}

const cells = [false, true].flatMap(dark => [
  ...TABS.map(tab => [`${tab[0]}${tab[3] || ''}`, page => openTab(page, tab, dark)]),
  ...STEPS.map(step => [`installer ${step}`, page => openStep(page, step)]),
].map(([name, open]) => [`${name} ${dark ? 'dark' : 'light'}`, () => check(open, dark)]));
const found = [];
try {
  // The check must be able to fail inside the sidebar's shadow root, where every tab is drawn.
  const seeded = await check(async page => {
    await openTab(page, TABS[0], false);
    await page.evaluate(() => { document.querySelector('panel-assistant-sidebar').shadowRoot.querySelector('#all').insertAdjacentHTML('beforeend',
      '<p id="t-faint" style="color:#999;background:#fff">Faint text</p><select id="t-unnamed"><option>One</option></select>'); });
  }, false);
  for (const expected of [/^color-contrast .*#t-faint/, /^select-name .*#t-unnamed/]) assert.ok(seeded.some(line => expected.test(line)), `${expected} is reported: ${seeded.join('; ')}`);
  const queue = cells.values();
  await Promise.all(Array.from({ length: 3 }, async () => {
    for (const [name, run] of queue) found.push(...(await run()).map(line => `${name}: ${line}`));
  }));
} finally { await browser.close(); server.close(); }
for (const line of found.sort()) console.log(`FAIL ${line}`);
assert.equal(found.length, 0, `${found.length} accessibility failures in ${cells.length} views`);
console.log(`${cells.length} views meet WCAG 2.2 AA in light and dark`);
