// No All panels setting row stacks its control under its label when the two fit side by side: every tab, on a
// phone with normal and with enlarged text and on a 1280 px laptop, in both browser engines. Run against the built sidebar:
//   node tests/browser/setting-rows.mjs        (PLAYWRIGHT_MODULE may name an installed playwright-core;
//                                              BUNDLE may name another ha-panel.js, CHROME the Chromium binary)
// The assertion is the app's own (unnecessary-splits.mjs, copied by sync-tokens.mjs), so a row here is held to the
// same rule as a Configure row in the app. Enlarged text is every font size times 20/14, as locale-layout.mjs does.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { TABS, server } from './sidebar-fixture.mjs';
import { unnecessarySplits } from './unnecessary-splits.mjs';

const { chromium, webkit } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || 'playwright-core');

// Every font size (and a pixel line height) times f, read before any change so nothing compounds.
function enlargeText(f) {
  const roots = [document];
  for (let i = 0; i < roots.length; i++) for (const e of roots[i].querySelectorAll('*')) if (e.shadowRoot) roots.push(e.shadowRoot);
  const els = [document.documentElement, ...roots.flatMap(r => [...r.querySelectorAll('*')])].filter(e => !(e instanceof SVGElement) && !['STYLE', 'SCRIPT'].includes(e.tagName));
  for (const [e, size, lh] of els.map(e => { const s = getComputedStyle(e); return [e, parseFloat(s.fontSize), s.lineHeight]; })) {
    e.style.setProperty('font-size', `${size * f}px`, 'important');
    if (/px$/.test(lh)) e.style.setProperty('line-height', `${parseFloat(lh) * f}px`, 'important');
  }
}

const failures = [];
let cells = 0, rows = 0;
try {
  for (const [engine, type] of [['chromium', chromium], ['webkit', webkit]]) {
    const browser = await type.launch(engine === 'chromium' ? { executablePath: process.env.CHROME || '/usr/bin/chromium', args: ['--no-sandbox'] } : {});
    try {
      for (const [tab, ready, hasRows, query = ''] of TABS) for (const [view, width, scale] of [['phone', 393, 1], ['phone, enlarged text', 393, 20 / 14], ['laptop', 1280, 1]]) {
        const page = await browser.newPage({ viewport: { width, height: 900 } });
        const errors = []; page.on('pageerror', error => errors.push(String(error)));
        await page.goto(`http://127.0.0.1:${server.address().port}/?tab=${tab}${query}`);
        await page.waitForFunction(ready, null, { timeout: 15000 });
        await page.evaluate(() => document.querySelector('panel-assistant-sidebar').shadowRoot.querySelectorAll('details').forEach(d => { d.open = true; }));
        // The Voice card's advanced rows are shown through its own reveal, so they are measured too.
        if (tab === 'settings') await page.evaluate(() => document.querySelector('panel-assistant-sidebar').shadowRoot.getElementById('voice-more').click());
        if (scale !== 1) await page.evaluate(enlargeText, scale);
        await page.waitForTimeout(100);
        const result = await page.evaluate(unnecessarySplits);
        const cell = `${engine} ${tab}${query} ${view} ${width}`;
        if (hasRows && !result.rows) failures.push(`${cell}: no setting rows found to check`);
        // Voice: each word's pipeline menu sits on its word's line, inside the card, and the card shows.
        if (tab === 'settings') {
          const voice = await page.evaluate(() => {
            const root = document.querySelector('panel-assistant-sidebar').shadowRoot;
            const card = root.getElementById('voice-card').getBoundingClientRect();
            const lines = [...root.querySelectorAll('#voice-list .vw-row')].map(row => {
              const name = row.querySelector('.vw-name b').getBoundingClientRect(), menu = row.querySelector('select').getBoundingClientRect();
              return { id: row.id, sameLine: menu.top < name.bottom && name.top < menu.bottom, inside: menu.right <= card.right + 0.5 && menu.left >= card.left - 0.5 };
            });
            const add = root.getElementById('voice-add').getBoundingClientRect();
            return { shown: card.width > 0 && card.height > 0, lines, addInside: add.right <= card.right + 0.5 };
          });
          if (!voice.shown) failures.push(`${cell}: the voice card is not shown`);
          if (voice.lines.length !== 6) failures.push(`${cell}: ${voice.lines.length} voice word rows`);
          for (const line of voice.lines) {
            if (!line.sameLine) failures.push(`${cell}: #${line.id}: the pipeline menu is not on its word's line`);
            if (!line.inside) failures.push(`${cell}: #${line.id}: the pipeline menu overflows the card`);
          }
          if (!voice.addInside) failures.push(`${cell}: the Add a wake word menu overflows the card`);
        }
        for (const split of result.splits) failures.push(`${cell}: ${split.key}: ${split.text}`);
        // Only after checking the real layout, give the negative controls a full column.
        // At 1280 px a card may be too narrow for a label and a menu at its natural width.
        if (tab === 'settings' && !query && view === 'laptop') {
          const ids = ['gesture-edge_top', 'gesture-add', 'renderer-row-dashboard_theme', 'renderer-row-dashboard_fullscreen', 'voice-stop-row', 'system-row-ui_language', 'system-row-adb_keep_off', 'behaviour-row-touch_sound', 'behaviour-row-kiosk_lock'];
          await page.evaluate(rowIds => {
            const root = document.querySelector('panel-assistant-sidebar').shadowRoot;
            root.getElementById('all-settings-cards').style.columnCount = '1';
            for (const id of rowIds) root.getElementById(id).style.flexDirection = 'column';
          }, ids);
          const stacked = await page.evaluate(unnecessarySplits);
          for (const id of ids) {
            if (!stacked.splits.some(split => split.key === `#${id}`)) failures.push(`${cell}: stacking #${id} was not reported as an unnecessary split`);
          }
        }
        assert.deepEqual(errors, [], cell);
        cells++; rows += result.rows; await page.close();
      }
    } finally { await browser.close(); }
  }
} finally { server.close(); }
for (const failure of failures) console.log(`FAIL ${failure}`);
assert.equal(failures.length, 0, `${failures.length} layout check failures in ${cells} cells`);
console.log(`${cells} cells, ${rows} setting rows: no unnecessary split on any All panels tab, phone with normal and enlarged text and laptop, Chromium and WebKit`);
