// All panels → Backups in the built sidebar, in both browser engines: the first card of each masonry
// column sits on one top edge, and stays there when a card hydrates late or a card is added, with no call
// from the view. A stale WebKit fragment origin is stood in for by a transform on a column's first card,
// which moves the box the correction measures exactly as the stale origin does.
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
const panels = ['Kitchen', 'Hall', 'Landing', 'Office'].map((name, i) => ({ entry_id: 'p' + i, name, stored_bytes: 4096,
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
  } catch (error) { res.writeHead(500); res.end(String(error)); }
});
await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));

const wall = () => document.querySelector('panel-assistant-sidebar').shadowRoot.querySelector('#pb-panels');
const columnTops = (page) => page.evaluate((source) => {
  const columns = new Map();
  for (const node of (0, eval)(source)().children) {
    const rect = node.getBoundingClientRect();
    if (!rect.width) continue;
    const key = Math.round(rect.left);
    columns.set(key, Math.min(columns.get(key) ?? Infinity, rect.top));
  }
  return [...columns.entries()].sort((a, b) => a[0] - b[0]).map(([, top]) => top);
}, `(${wall})`);
const inWall = (page, fn) => page.evaluate(([source, body]) => (0, eval)(`(${body})`)((0, eval)(source)()), [`(${wall})`, String(fn)]);
const settle = (page) => page.waitForTimeout(400);
function oneTopEdge(tops, engine, when) {
  assert.ok(tops.length >= 2, `${engine} ${when}: expected two columns, got ${tops.join(', ')}`);
  assert.ok(Math.max(...tops) - Math.min(...tops) <= 1, `${engine} ${when}: column tops ${tops.join(', ')}`);
}

let failures = 0;
try {
  for (const [engine, type] of [['chromium', chromium], ['webkit', webkit]]) {
    const browser = await type.launch(engine === 'chromium' ? { executablePath: process.env.CHROME || '/usr/bin/chromium', args: ['--no-sandbox'] } : {});
    try {
      const page = await browser.newPage({ viewport: { width: 1400, height: 1000 } });
      await page.goto(`http://127.0.0.1:${server.address().port}/`);
      await page.waitForFunction((source) => (0, eval)(source)()?.querySelectorAll('.card').length === 4, `(${wall})`);
      await settle(page);
      for (const [when, change] of [
        // The second column's origin is stale while the first column's first card hydrates late.
        ['after a late hydration', (cards) => {
          const firstOf = new Map();
          for (const card of cards.children) { const left = Math.round(card.getBoundingClientRect().left); if (!firstOf.has(left)) firstOf.set(left, card); }
          [...firstOf.values()][1].style.transform = 'translateY(24px)';
          cards.children[0].style.minHeight = (cards.children[0].getBoundingClientRect().height + 30) + 'px';
        }],
        ['after a card was added', (cards) => {
          const late = cards.children[0].cloneNode(true);
          late.style.transform = ''; late.style.minHeight = '';
          cards.appendChild(late);
        }],
      ]) {
        try {
          await inWall(page, change);
          await settle(page);
          oneTopEdge(await columnTops(page), engine, when);
          console.log(`ok - ${engine}: Backups columns keep one top edge ${when}`);
        } catch (error) { failures++; console.log(`not ok - ${engine}: ${error.message}`); }
      }
    } finally { await browser.close(); }
  }
} finally { server.close(); }
process.exitCode = failures ? 1 : 0;
