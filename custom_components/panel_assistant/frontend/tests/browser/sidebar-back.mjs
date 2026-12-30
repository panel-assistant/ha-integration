// Browser Back across the built sidebar, in both browser engines: every move a person makes (an All panels
// tab, the picker, a link inside the panel's own page, the device icon) adds exactly one history entry, and
// one Back after each returns to the page shown before it. The frame's pages are the embed view's own
// documents (embed.py: base rewrite, ready and move scripts, sandbox header) around a stand-in panel page;
// Home Assistant's router is stood in for: the panel's route follows the address on each navigation and on
// Back, and leaving the panel's pages unmounts it, so a return mounts a fresh sidebar and frame.
// It also checks that a press on the panel's page closes the update card that lies over it, and that a jump to
// a card on the page already shown leaves that page open, while a page that fails after one is still noticed.
// PYTHON names a Python that imports Home Assistant (the integration's test environment);
// PLAYWRIGHT_MODULE may name an externally installed playwright-core module; HA_PANEL_BUNDLE another bundle;
// ENGINE one of the two engines, so that both can run at the same time.
import assert from 'node:assert/strict';
import http from 'node:http';
import { createRequire } from 'node:module';
import { execFileSync } from 'node:child_process';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const { chromium, webkit } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || 'playwright-core');
const root = fileURLToPath(new URL('../../../', import.meta.url));
const repo = fileURLToPath(new URL('../../../../../', import.meta.url));
const bundle = process.env.HA_PANEL_BUNDLE || path.join(root, 'static/ha-panel.js');
const PLACEHOLDER = '/api/panel_assistant/embed/' + 'P'.repeat(43);
const docs = JSON.parse(execFileSync(process.env.PYTHON || 'python3', ['-c', `
import json, sys
sys.path.insert(0, ${JSON.stringify(repo)})
from custom_components.panel_assistant import embed
nav = '<div class="nav">' + ''.join(f'<a href="{p}">{p or "Dashboard"}</a>' for p in embed.PAGES) + '</div>'
# The app's own two: configure-auto-sleep.js cancels the link and sets the hash, install.js reloads right after.
jumps = '<a id="jump" href="#cfg-card">jump</a><a id="reload" href="#cfg-card">reload</a><script>' + ''.join(
    f'document.getElementById("{i}").addEventListener("click",function(e){{e.preventDefault();location.hash="cfg-card";{then}}});'
    for i, then in (("jump", ""), ("reload", "location.reload()"))) + '</script>'
def body(p):
    page = f'<!doctype html><html><head><base href="/"><meta charset="utf-8"></head><body>{nav}<h1>{p or "dashboard"}</h1><a id="card" href="configure#cfg-card">card</a>{jumps}<h2 id="cfg-card">Card</h2></body></html>'.encode()
    return embed._page_body(page, embed._read_shell(page), {}, ${JSON.stringify(PLACEHOLDER)}, p).decode()
pages = {p: body(p) for p in embed.PAGES}
print(json.dumps({"pages": pages, "headers": embed.SECURITY_HEADERS}))
`], { encoding: 'utf8' }));

const host = `<!doctype html><meta charset="utf-8"><style>html,body{margin:0;height:100%}panel-assistant-sidebar{display:block;height:100vh}</style><script type="module">
import '/ha-panel.js';
const panels = ['one', 'two'].map(id => ({ entry_id: id, title: id, state: 'reachable', device_id: id + '-device', catalog: 0 }));
let opens = 0;
window.opens = () => opens;
const hass = { user: { id: 'user', is_admin: true }, language: 'en', themes: { darkMode: false },
  connection: { addEventListener() {}, removeEventListener() {}, subscribeMessage: async (cb, m) => {
    if (m.type === 'panel_assistant/sidebar_updates') { window.pushUpdate = cb; setTimeout(() => cb({ kind: 'panels', panels }), 0); }
    if (m.type === 'panel_assistant/embed_session') {
      const token = ('T' + ++opens).padEnd(43, 'x');
      setTimeout(() => cb({ kind: 'opened', url: '/api/panel_assistant/embed/' + token + '/' }), 0);
    }
    return () => Promise.resolve(); } },
  callWS: async () => ({}), fetchWithAuth: async () => new Response('{}') };
let sidebar = null;
const sync = () => {
  const inside = location.pathname === '/panel-assistant' || location.pathname.startsWith('/panel-assistant/');
  if (inside && !sidebar) { sidebar = document.createElement('panel-assistant-sidebar'); sidebar.hass = hass; sidebar.narrow = false; document.body.append(sidebar); }
  if (!inside && sidebar) { sidebar.remove(); sidebar = null; }
  if (sidebar) sidebar.route = { prefix: '/panel-assistant', path: location.pathname.slice('/panel-assistant'.length) };
};
addEventListener('location-changed', sync);
addEventListener('popstate', sync);
sync();
</script>`;

// The panel pages asked for, and what the next ones get instead of an immediate page: a delay in ms, or a bare 502.
const asked = [], answers = [];
const server = http.createServer(async (req, res) => {
  try {
    const embedded = req.url.match(/^\/api\/panel_assistant\/embed\/([A-Za-z0-9]{43})\/([a-z]*)$/);
    if (req.url === '/ha-panel.js') { res.writeHead(200, { 'Content-Type': 'text/javascript' }); res.end(await readFile(bundle)); }
    else if (embedded && embedded[2] in docs.pages) {
      asked.push(embedded[2]);
      const answer = answers.shift();
      if (answer === 502) { res.writeHead(502, docs.headers); res.end(); return; }
      if (answer) await new Promise(resolve => setTimeout(resolve, answer));
      res.writeHead(200, { ...docs.headers, 'Content-Type': 'text/html' });
      res.end(docs.pages[embedded[2]].replaceAll(PLACEHOLDER, `/api/panel_assistant/embed/${encodeURIComponent(embedded[1])}`));
    } else if (req.url.startsWith('/api/') || req.url.includes('codemirror')) { res.writeHead(404); res.end(); }
    else { res.writeHead(200, { 'Content-Type': 'text/html' }); res.end(host); }
  } catch (error) { console.error(error); res.writeHead(500); res.end(); }
});
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const origin = `http://127.0.0.1:${server.address().port}`;

// What the person sees: the address, and All panels at a tab or the frame at a page (or no sidebar).
async function shown(page) {
  const view = await page.evaluate(() => {
    const el = document.querySelector('panel-assistant-sidebar');
    if (!el) return { url: location.pathname, view: 'outside' };
    const r = el.shadowRoot;
    const tab = [...r.querySelectorAll('#all-tabs a')].find(a => a.getAttribute('aria-current') === 'page')?.id.slice(4);
    return { url: location.pathname, view: !r.querySelector('#all').hidden ? `all:${tab}` : !r.querySelector('#frame').hidden ? 'frame' : 'waiting' };
  });
  if (view.view === 'frame') view.view += ':' + page.frames().find(f => f.url().includes('/embed/'))?.url().split('/').at(-1);
  return view;
}
async function settled(page, want) {
  let last;
  for (let i = 0; i < 40; i++) {
    last = await shown(page);
    if (!want ? last.view !== 'waiting' : last.url === want.url && last.view === want.view) return last;
    await page.waitForTimeout(100);
  }
  return last;
}
const sidebar = page => page.locator('panel-assistant-sidebar');
const frame = page => page.frameLocator('panel-assistant-sidebar iframe#frame');
// The picker as a person changes it, by keyboard: a neighbour by arrow, All panels by Home.
async function pick(page, value) {
  const select = sidebar(page).locator('#panels');
  await select.focus();
  if (value === 'all') return page.keyboard.press('Home');
  const order = await select.evaluate(s => [...s.options].map(o => o.value));
  await page.keyboard.press(order.indexOf(value) > order.indexOf(await select.inputValue()) ? 'ArrowDown' : 'ArrowUp');
}
const MOVES = [
  ['All panels tab Settings', page => sidebar(page).locator('#tab-settings').click()],
  ['picker: panel one', page => pick(page, 'one')],
  ['the page\'s own link to a card on Configure', page => frame(page).locator('#card').click()],
  ['the page\'s own link to Entities', page => frame(page).locator('.nav a[href="entities"]').click()],
  ['the page\'s own link to Configure', page => frame(page).locator('.nav a[href="configure"]').click()],
  ['picker: panel two', page => pick(page, 'two')],
  ['picker: All panels', page => pick(page, 'all')],
  ['picker: panel one again', page => pick(page, 'one')],
  ['device icon', page => sidebar(page).locator('#device').click()],
];

let failures = 0;
try {
  for (const [engine, type] of [['chromium', chromium], ['webkit', webkit]].filter(([name]) => !process.env.ENGINE || name === process.env.ENGINE)) {
    const browser = await type.launch(engine === 'chromium' ? { executablePath: process.env.CHROME || '/usr/bin/chromium', args: ['--no-sandbox'] } : {});
    try {
      const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
      await page.goto(`${origin}/elsewhere`);
      // The sidebar's own menu entry names no tab.
      await page.evaluate(() => { history.pushState(null, '', '/panel-assistant'); dispatchEvent(new CustomEvent('location-changed')); });
      const trail = [await settled(page)];
      const length = () => page.evaluate(() => history.length);
      const start = await length();
      for (const [label, move] of MOVES) {
        await move(page).catch(error => { throw new Error(`${label}: ${error.message.split('\n')[0]}`); });
        await page.waitForTimeout(300);
        trail.push(await settled(page));
        assert.equal(await length(), start + trail.length - 1, `${engine}: ${label} adds exactly one entry`);
      }
      const opens = await page.evaluate(() => window.opens?.() ?? null);
      for (let i = MOVES.length - 1; i >= 0; i--) {
        await page.evaluate(() => history.back());
        const now = await settled(page, trail[i]);
        try {
          assert.deepEqual(now, trail[i], `${engine}: one Back after "${MOVES[i][0]}" shows ${JSON.stringify(trail[i])}`);
          console.log(`ok - ${engine}: one Back after "${MOVES[i][0]}" returns to ${trail[i].url} (${trail[i].view})`);
        } catch (error) { failures++; console.log(`not ok - ${error.message.split('\n')[0]} but shows ${JSON.stringify(now)}`); }
      }
      assert.equal(await length(), start + MOVES.length, `${engine}: Back adds no entry`);
      console.log(`# ${engine}: ${opens} panel sessions for the moves`);
      for (const [label, steps, want] of [
        // A card linked from another page, then a Home Assistant page: Back opens a new session at the card.
        ['card, device icon, Back', [page => frame(page).locator('#card').click(), page => sidebar(page).locator('#device').click()],
          { url: '/panel-assistant/one/configure/cfg-card', view: 'frame:configure#cfg-card' }],
        // Back right after a link, before its page has said it is one: the earlier frame's deadline fails nothing.
        ['Configure, Back after 75 ms', [async page => { await frame(page).locator('.nav a[href="configure"]').click(); await page.waitForTimeout(75); }],
          { url: '/panel-assistant/one', view: 'frame:' }],
      ]) {
        try {
          const fresh = await browser.newPage({ viewport: { width: 1280, height: 900 } });
          await fresh.goto(`${origin}/elsewhere`);
          await fresh.evaluate(() => { history.pushState(null, '', '/panel-assistant/one'); dispatchEvent(new CustomEvent('location-changed')); });
          await settled(fresh, { url: '/panel-assistant/one', view: 'frame:' });
          for (const step of steps) { await step(fresh); if (steps.length > 1) await settled(fresh); }
          await fresh.evaluate(() => history.back());
          await settled(fresh, want);
          await fresh.waitForTimeout(3000);
          assert.deepEqual(await shown(fresh), want, `${engine}: ${label} still shows ${JSON.stringify(want)} after 3 s`);
          console.log(`ok - ${engine}: ${label} returns to ${want.url} (${want.view})`);
          await fresh.close();
        } catch (error) { failures++; console.log(`not ok - ${error.message.split('\n')[0]}`); }
      }
      // A jump to a card on the page already shown: WebKit fires the frame's load for it, Chromium does not.
      const onConfigure = async run => {
        const fresh = await browser.newPage({ viewport: { width: 1280, height: 900 } });
        try {
          asked.length = answers.length = 0;
          await fresh.goto(`${origin}/panel-assistant/one/configure`);
          await settled(fresh, { url: '/panel-assistant/one/configure', view: 'frame:configure' });
          await fresh.waitForTimeout(300);
          await run(fresh, async () => ({ ...await shown(fresh), failure: await sidebar(fresh).locator('#failure').isVisible(), asked: [...asked], opens: await fresh.evaluate(() => window.opens()) }));
        } catch (error) { failures++; console.log(`not ok - ${error.message.split('\n')[0]}`); }
        finally { await fresh.close(); }
      };
      for (const [label, link, delay, pages] of [
        ['a cancelled link that sets the hash', '#jump', 0, 1],
        ['a plain link to a card on the page', '#card', 0, 1],
        ['a jump and a reload at once', '#reload', 0, 2],
        ['a jump and a reload at once, answered after 3 s', '#reload', 3000, 2],
      ]) await onConfigure(async (fresh, state) => {
        if (delay) answers.push(delay);
        await frame(fresh).locator(link).click();
        await fresh.waitForTimeout(delay + 3000);
        const now = await state();
        assert.deepEqual(now, { url: '/panel-assistant/one/configure', view: 'frame:configure#cfg-card', failure: false, asked: Array(pages).fill('configure'), opens: 1 },
          `${engine}: ${label} keeps Configure open, but shows ${JSON.stringify(now)}`);
        console.log(`ok - ${engine}: ${label} keeps Configure open`);
      });
      for (const pause of [0, 500]) await onConfigure(async (fresh, state) => {
        const label = `${engine}: a page that fails ${pause} ms after a jump`;
        await frame(fresh).locator('#jump').click();
        await fresh.waitForTimeout(pause);
        answers.push(502);
        await frame(fresh).locator('.nav a[href="entities"]').click();
        await fresh.waitForTimeout(3000);
        const failed = await state();
        assert.deepEqual([failed.failure, failed.asked, failed.opens], [true, ['configure', 'entities'], 1], `${label} shows the failure card, but shows ${JSON.stringify(failed)}`);
        await settled(fresh, { url: '/panel-assistant/one', view: 'frame:' });
        await fresh.waitForTimeout(2000);
        const retried = await settled(fresh, { url: '/panel-assistant/one', view: 'frame:' });
        assert.deepEqual([retried.view, (await state()).failure, (await state()).opens], ['frame:', false, 2], `${label} is retried, but shows ${JSON.stringify(retried)}`);
        console.log(`ok - ${label} shows the failure card and is retried`);
      });
      // The update card lies over the panel's page: a press on that page closes it, and the page then works as before.
      for (const width of [1280, 390]) {
        const label = `${engine} at ${width}: a press on the panel's page closes the update card`;
        const fresh = await browser.newPage({ viewport: { width, height: 900 } });
        try {
          await fresh.goto(`${origin}/elsewhere`);
          await fresh.evaluate(() => { history.pushState(null, '', '/panel-assistant/one'); dispatchEvent(new CustomEvent('location-changed')); });
          await settled(fresh, { url: '/panel-assistant/one', view: 'frame:' });
          await fresh.evaluate(narrow => {
            document.querySelector('panel-assistant-sidebar').narrow = narrow;
            window.pushUpdate({ kind: 'integration', pending: null, store_prerelease: { state: 'off', store: 'hacs', url: '/config/devices/device/x' } });
          }, width < 870);
          const card = sidebar(fresh).locator('#update-pop');
          await sidebar(fresh).locator('#update-button').click();
          await fresh.mouse.move(width / 2, 750);
          assert.equal(await card.isVisible(), true, `${label}: a clicked card stays open when the pointer leaves it`);
          // Chromium routes a press by the last drawn frame, so one within milliseconds of opening still goes to the page.
          await fresh.waitForTimeout(400);
          await fresh.mouse.click(width / 2, 750);
          await fresh.waitForTimeout(100);
          assert.equal(await card.isVisible(), false, label);
          await frame(fresh).locator('.nav a[href="entities"]').click();
          const want = { url: '/panel-assistant/one/entities', view: 'frame:entities' };
          assert.deepEqual(await settled(fresh, want), want, `${label}, and the page's links work`);
          console.log(`ok - ${label}`);
        } catch (error) { failures++; console.log(`not ok - ${error.message.split('\n')[0]}`); }
        finally { await fresh.close(); }
      }
    } catch (error) { failures++; console.log(`not ok - ${engine}: ${error.message.split('\n')[0]}`); }
    finally { await browser.close(); }
  }
} finally { server.close(); }
process.exitCode = failures ? 1 : 0;
