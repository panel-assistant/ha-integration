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
const STEPS = ['preparing', 'connect', 'checking', 'allow', 'confirm', 'progress', 'wifi', 'done', 'error'];
const chrome = [process.env.CHROME, '/usr/bin/google-chrome', '/usr/bin/chromium'].find(file => file && existsSync(file));
const browser = await chromium.launch({ executablePath: chrome, args: ['--no-sandbox', '--allow-file-access-from-files'] });

async function openTab(page, [tab, ready, , query = ''], dark) {
  await page.goto(`http://127.0.0.1:${server.address().port}/?tab=${tab}${query}&dark=${dark ? 1 : 0}`);
  await page.waitForFunction(ready, null, { timeout: 15000 });
  await page.evaluate(() => document.querySelector('panel-assistant-sidebar').shadowRoot.querySelectorAll('details').forEach(d => { d.open = true; }));
}
// The installer needs a panel on USB to move on by itself, so each step is shown the way the page shows it.
async function openStep(page, step) {
  await page.evaluate(name => {
    for (const section of document.querySelectorAll('section.step')) section.hidden = section.id !== `step-${name}`;
    if (name === 'wifi') {
      for (const id of ['wifi-form-pane', 'wifi-saved-bar', 'wifi-manual-fields', 'wifi-panel-pane']) {
        const el = document.getElementById(id);
        if (el) el.hidden = false;
      }
    }
    document.querySelectorAll('details').forEach(d => { d.open = true; });
  }, step);
}
/** The page's failures, one line per rule, element and measured value. Names and sizes are the same in both themes. */
async function failures(page, dark) {
  return page.evaluate(async runOnly => {
    const { violations } = await window.axe.run(document, { runOnly, resultTypes: ['violations'] });
    return violations.flatMap(rule => rule.nodes.map(node => {
      const seen = node.any[0]?.data;
      return `${rule.id} ${node.target.flat().join(' ')}${seen?.contrastRatio ? ` ${seen.contrastRatio}:1, ${seen.fgColor} on ${seen.bgColor}` : ''}`;
    }));
  }, dark ? ['color-contrast', 'link-in-text-block'] : RULES);
}
/** Run `use` on a page in one theme, with axe-core loaded into every document it opens. */
async function withPage(dark, use) {
  // Reduced motion stops a transition from being measured half way through its colours.
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 }, colorScheme: dark ? 'dark' : 'light', reducedMotion: 'reduce' });
  try { await page.addInitScript(AXE); return await use(page); } finally { await page.close(); }
}

const found = [];
let views = 0;
const measure = async (page, name, dark) => { views++; found.push(...(await failures(page, dark)).map(line => `${name}: ${line}`)); };
const jobs = [
  // The check must be able to fail inside the sidebar's shadow root, where every tab is drawn.
  () => withPage(false, async page => {
    await openTab(page, TABS[0], false);
    await page.evaluate(() => { document.querySelector('panel-assistant-sidebar').shadowRoot.querySelector('#all').insertAdjacentHTML('beforeend',
      '<p id="t-faint" style="color:#999;background:#fff">Faint text</p><select id="t-unnamed"><option>One</option></select>'); });
    const seeded = await failures(page, false);
    for (const expected of [/^color-contrast .*#t-faint/, /^select-name .*#t-unnamed/]) assert.ok(seeded.some(line => expected.test(line)), `${expected} is reported: ${seeded.join('; ')}`);
  }),
  ...[false, true].flatMap(dark => [
    ...TABS.map(tab => () => withPage(dark, async page => { await openTab(page, tab, dark); await measure(page, `${tab[0]}${tab[3] || ''} ${dark ? 'dark' : 'light'}`, dark); })),
    () => withPage(dark, async page => {
      await page.goto(installer);
      for (const step of STEPS) { await openStep(page, step); await measure(page, `installer ${step} ${dark ? 'dark' : 'light'}`, dark); }
    }),
  ]),
];
try {
  const queue = jobs.values();
  await Promise.all(Array.from({ length: 4 }, async () => { for (const job of queue) await job(); }));
} finally { await browser.close(); server.close(); }
for (const line of found.sort()) console.log(`FAIL ${line}`);
assert.equal(found.length, 0, `${found.length} accessibility failures in ${views} views`);
console.log(`${views} views meet WCAG 2.2 AA in light and dark`);
