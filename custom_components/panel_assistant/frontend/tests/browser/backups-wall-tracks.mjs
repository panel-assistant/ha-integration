// All panels → Backups in the built sidebar, in both browser engines: the wall is a grid whose track count
// follows its width alone, every track holds a card while there are cards enough, and each row's cards share
// one top edge, on first paint and after a card hydrates late, grows, is added or is replaced. Safari's column
// balancing once poured every card into the first column of a column wall (2026-12-11), so the wall must not be
// a fragmented column layout at all; Linux WebKit never showed that collapse, hence the explicit layout check.
// PLAYWRIGHT_MODULE may name an externally installed playwright-core module; HA_PANEL_BUNDLE another bundle.
import assert from 'node:assert/strict';
import http from 'node:http';
import { createRequire } from 'node:module';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const { chromium, webkit } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || 'playwright-core');
const root = fileURLToPath(new URL('../../../', import.meta.url));
const bundle = process.env.HA_PANEL_BUNDLE || path.join(root, 'static/ha-panel.js');
const pageHtml = `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>html,body{margin:0;height:100%}panel-assistant-sidebar{display:block;height:100vh}</style><script type="module">
import '/ha-panel.js';
const snapshot = (n) => ({ id: 's' + n, taken_at: '2026-11-2' + (n % 7) + 'T10:00:00Z', trigger: 'scheduled', bytes: 2048 });
const panels = ['Kitchen', 'Hall', 'Landing', 'Office', 'Bedroom', 'Portal', 'Shelly'].map((name, i) => ({ entry_id: 'p' + i, name, stored_bytes: 4096,
  snapshots: Array.from({ length: i + 1 }, (_, n) => snapshot(n)), log: [], registered: true, automatic_backups_available: true }));
window.hass = { user: { id: 'user', is_admin: true }, language: 'en', themes: { darkMode: false },
  connection: { addEventListener() {}, removeEventListener() {}, subscribeMessage: async (cb, m) => {
    if (m.type === 'panel_assistant/sidebar_updates') setTimeout(() => cb({ kind: 'panels', panels: panels.map((p) => ({ entry_id: p.entry_id, title: p.name, state: 'reachable', device_id: null, catalog: 0 })) }), 0);
    return () => {}; } },
  callWS: async (m) => m.type === 'panel_assistant/panel_backups' ? { panels } : {},
  fetchWithAuth: async () => new Response('{}') };
const el = document.createElement('panel-assistant-sidebar'); el.hass = hass; el.narrow = false; el.route = { path: '/all/backups' };
document.body.append(el);
</script>`;
const server = http.createServer(async (req, res) => {
  try {
    if (req.url === '/ha-panel.js') { res.writeHead(200, { 'Content-Type': 'text/javascript' }); res.end(await readFile(bundle)); }
    else if (req.url.includes('codemirror')) { res.writeHead(404); res.end(); }
    else { res.writeHead(200, { 'Content-Type': 'text/html' }); res.end(pageHtml); }
  } catch (error) { console.error(error); res.writeHead(500); res.end(); }
});
await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));

const wall = () => document.querySelector('panel-assistant-sidebar').shadowRoot.querySelector('#pb-panels');
const layout = (page) => page.evaluate((source) => {
  const wall = (0, eval)(source)();
  const style = getComputedStyle(wall);
  const cards = [...wall.children].filter((node) => node.classList.contains('card') && node.getBoundingClientRect().width);
  const rows = new Map();
  for (const card of cards) {
    const rect = card.getBoundingClientRect();
    const row = rows.get(Math.round(rect.top)) ?? [];
    row.push(Math.round(rect.left));
    rows.set(Math.round(rect.top), row);
  }
  return { display: style.display, columnWidth: style.columnWidth, columnCount: style.columnCount, width: wall.getBoundingClientRect().width,
    cards: cards.length, lefts: new Set(cards.map((card) => Math.round(card.getBoundingClientRect().left))).size,
    firstRow: [...rows.values()][0]?.length ?? 0 };
}, `(${wall})`);
const inWall = (page, fn) => page.evaluate(([source, body]) => (0, eval)(`(${body})`)((0, eval)(source)()), [`(${wall})`, String(fn)]);
const settle = (page) => page.waitForTimeout(400);
function everyTrack(state, engine, when) {
  assert.equal(state.display, 'grid', `${engine} ${when}: the wall is ${state.display}, not a grid`);
  assert.ok(state.columnWidth === 'auto' && state.columnCount === 'auto', `${engine} ${when}: the wall is fragmented into columns (${state.columnWidth}/${state.columnCount})`);
  // 300 px tracks and 18 px gaps, as the CSS states them.
  const tracks = Math.min(state.cards, Math.max(1, Math.floor((state.width + 18) / 318)));
  assert.equal(state.lefts, tracks, `${engine} ${when}: cards stand in ${state.lefts} of ${tracks} tracks at ${state.width}px`);
  assert.equal(state.firstRow, tracks, `${engine} ${when}: the first row holds ${state.firstRow} cards on one top edge, not ${tracks}`);
}

let failures = 0;
try {
  for (const [engine, type] of [['chromium', chromium], ['webkit', webkit]]) {
    const browser = await type.launch(engine === 'chromium' ? { executablePath: process.env.CHROME || '/usr/bin/chromium', args: ['--no-sandbox'] } : {});
    try {
      for (const width of [1400, 1980]) {
        const page = await browser.newPage({ viewport: { width, height: 1000 } });
        await page.goto(`http://127.0.0.1:${server.address().port}/`);
        await page.waitForFunction((source) => (0, eval)(source)()?.querySelectorAll('.card').length === 7, `(${wall})`);
        for (const [when, change] of [
          ['on first paint', null],
          ['after a card hydrated late and grew', (cards) => { cards.children[0].style.minHeight = (cards.children[0].getBoundingClientRect().height + 240) + 'px'; }],
          ['after a card was replaced', (cards) => { const old = cards.children[2]; old.replaceWith(old.cloneNode(true)); }],
          ['after a card was added', (cards) => { const late = cards.children[1].cloneNode(true); late.style.minHeight = ''; cards.appendChild(late); }],
        ]) {
          try {
            if (change) await inWall(page, change);
            await settle(page);
            everyTrack(await layout(page), engine, `${width}px ${when}`);
            console.log(`ok - ${engine} ${width}px: Backups fills every track ${when}`);
          } catch (error) { failures++; console.log(`not ok - ${engine}: ${error.message}`); }
        }
        await page.close();
      }
    } finally { await browser.close(); }
  }
} finally { server.close(); }
process.exitCode = failures ? 1 : 0;
