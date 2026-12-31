// The All panels Profiles tab keeps every label and control in reach in a long locale and with enlarged text,
// in both browser engines. Run against the built sidebar:
//   node tests/browser/locale-layout.mjs        (PLAYWRIGHT_MODULE may name an installed playwright-core;
//                                               BUNDLE may name another ha-panel.js, CHROME the Chromium binary)
// Enlarged text is what Android's font scale does to a WebView: every font size times 20/14, the ratio of a
// 20 px root to Home Assistant's own 14 px root. The page's root is 14 px, as Home Assistant's is.
import assert from 'node:assert/strict';
import http from 'node:http';
import { createRequire } from 'node:module';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const { chromium, webkit } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || 'playwright-core');
const root = fileURLToPath(new URL('../../../', import.meta.url));
const bundle = process.env.BUNDLE || path.join(root, 'static/ha-panel.js');
const pageHtml = `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>html{font-size:14px}html,body{margin:0;height:100%}panel-assistant-sidebar{display:block;height:100vh}</style><script type="module">
import '/ha-panel.js';
const q=new URLSearchParams(location.search);
const ref=(id,c)=>({id,revision:c.repeat(64)});
const yaml='schema: 2\\nid: shelly-wall-display\\nversion: 2.1.3\\ndisplay_name: Shelly Wall Display\\n';
const stock={key:'stock:wall',ref:ref('shelly-wall-display','a'),display_name:'Shelly Wall Display',content_version:'2.1.3',source:'stock',yaml};
const custom={key:'custom:wall',profile_id:'kitchen',is_head:true,ref:ref('shelly-wall-display','b'),display_name:'Kitchen wall display (custom)',content_version:'2.1.3-kitchen',source:'custom',yaml};
const panels=[['one','Panel by the window'],['two','Second panel'],['three','Third panel']].map(([entry_id,title])=>({entry_id,title,online:true,convergence:{state:'applied',source:'type',desired_ref:custom.ref,applied_ref:custom.ref}}));
window.hass={user:{id:'u',is_admin:true},language:q.get('lang')||'en',themes:{darkMode:false},connection:{addEventListener(){},removeEventListener(){},subscribeMessage:async(cb,m)=>{if(m.type==='panel_assistant/sidebar_updates')setTimeout(()=>cb({kind:'panels',panels:panels.map(p=>({entry_id:p.entry_id,title:p.title,state:'reachable',device_id:null,catalog:0}))}),0);return ()=>{};}},callWS:async m=>{
if(m.type!=='panel_assistant/profiles')throw Error('Unexpected command '+m.type);
if(m.action==='list')return {generation:4,profiles:[stock,custom],panels,writable:true,storage_status:'ready',assignments:[{scope:'type',target:'shelly-wall-display',key:custom.key}],recovery:[{ref:ref('shelly-wall-display','9'),reason:'superseded'}],discovery:{state:'active',errors:[]}};
if(m.action==='get')return {generation:4,profile:[stock,custom].find(p=>p.key===m.key)};
if(m.action==='schema')return {fields:[]};
if(m.action==='report')return {facts:{model:'SAWD-0A1XX10EU1',device:'wall-display',product_version:'2.4.4'}};
if(m.action==='panel')return {catalog:{catalog_revision:7,profiles:[{ref:custom.ref,display_name:custom.display_name,origin:'imported',active:true,selected:true},{ref:stock.ref,display_name:stock.display_name,origin:'bundled',compatible:true,matches_this_device:true}],active:{...custom,origin:'imported'},activation:{state:'active'}}};
if(m.action==='desired')return {generation:4,state:'assigned',profile:custom,assignment:{scope:'type',target:'shelly-wall-display',key:custom.key},convergence:panels[0].convergence};
throw Error('Unexpected profile action '+m.action);
}};
const el=document.createElement('panel-assistant-sidebar');el.hass=hass;el.narrow=innerWidth<870;el.route={path:'/all/profiles'};document.body.append(el);
</script>`;
const server = http.createServer(async (req, res) => {
  try {
    if (req.url === '/ha-panel.js') { res.writeHead(200, { 'Content-Type': 'text/javascript' }); res.end(await readFile(bundle)); }
    else if (req.url.includes('codemirror')) { res.writeHead(404); res.end(); }
    else { res.writeHead(200, { 'Content-Type': 'text/html' }); res.end(pageHtml); }
  } catch (error) { console.error(error); res.writeHead(500); res.end(); }
});
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));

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

// What a person cannot reach or read: the tab scrolling sideways, a label past the window, buttons drawn over each
// other or text past its button, a panel row's name, menu and state drawn over each other or past the row, and on a
// laptop a menu cutting its own choice.
function problems(laptop) {
  const r = document.querySelector('panel-assistant-sidebar').shadowRoot;
  const out = [];
  const all = r.querySelector('#all');
  if (all.scrollWidth > all.clientWidth + 1) out.push(`All panels scrolls sideways: ${all.scrollWidth} > ${all.clientWidth}`);
  for (const id of ['pr-library-label', 'pr-target-label', 'pr-tools-label', 'pr-recovery-label']) {
    const el = r.querySelector(`#${id}`); if (!el?.offsetWidth) continue;
    const box = el.getBoundingClientRect(); if (box.right > all.getBoundingClientRect().right + 1) out.push(`#${id} ends at ${Math.round(box.right)} past ${Math.round(all.getBoundingClientRect().right)}`);
  }
  const buttons = [...r.querySelectorAll('#all-profiles .pbtn')].filter(b => b.offsetWidth);
  for (const button of buttons) {
    const box = button.getBoundingClientRect(); const range = document.createRange(); range.selectNodeContents(button);
    const rects = [...range.getClientRects()];
    if (rects.some(x => x.right > box.right + 1 || x.bottom > box.bottom + 1)) out.push(`#${button.id || button.textContent} text runs past its button`);
  }
  for (let i = 0; i < buttons.length; i++) for (let j = i + 1; j < buttons.length; j++) {
    const a = buttons[i].getBoundingClientRect(), b = buttons[j].getBoundingClientRect();
    if (a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1) out.push(`#${buttons[i].id || buttons[i].textContent} overlaps #${buttons[j].id || buttons[j].textContent}`);
  }
  for (const row of r.querySelectorAll('#pr-panels .pr-prow')) {
    const box = row.getBoundingClientRect();
    const parts = ['.pr-pname', '.pr-pchoice', '.pr-pstate'].map(sel => row.querySelector(sel)).filter(Boolean).map(el => [el.className, el.getBoundingClientRect()]);
    for (const [name, rect] of parts) if (rect.left < box.left - 1 || rect.right > box.right + 1) out.push(`panel row ${name} drawn at ${Math.round(rect.left)}-${Math.round(rect.right)} outside ${Math.round(box.left)}-${Math.round(box.right)}`);
    for (let i = 0; i < parts.length; i++) for (let j = i + 1; j < parts.length; j++) {
      const [an, a] = parts[i], [bn, b] = parts[j];
      if (a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1) out.push(`panel row ${an} overlaps ${bn}`);
    }
  }
  const canvas = document.createElement('canvas').getContext('2d');
  // On a phone a menu already has the card's full width; one that still cannot show its choice is a wording question.
  for (const menu of laptop ? ['#pr-library', '#pr-recovery', '#pr-type', '#pr-target', '#pr-tools-target'].map(sel => r.querySelector(sel)) : []) {
    if (!menu?.offsetWidth || !menu.selectedOptions[0]) continue;
    const s = getComputedStyle(menu);
    canvas.font = `${s.fontWeight} ${s.fontSize} ${s.fontFamily}`;
    const need = canvas.measureText(menu.selectedOptions[0].textContent).width;
    const room = menu.clientWidth - parseFloat(s.paddingLeft) - parseFloat(s.paddingRight) - (s.appearance === 'none' ? 0 : 20);
    if (need > room + 1) out.push(`#${menu.id} cuts "${menu.selectedOptions[0].textContent}": needs ${Math.round(need)} px, has ${Math.round(room)}`);
  }
  return out;
}

const failures = [];
let cells = 0;
try {
  for (const [engine, type] of [['chromium', chromium], ['webkit', webkit]]) {
    const browser = await type.launch(engine === 'chromium' ? { executablePath: process.env.CHROME || '/usr/bin/chromium', args: ['--no-sandbox'] } : {});
    try {
      for (const lang of ['en', 'de', 'cs', 'fr']) for (const [view, width, scale] of [['phone, enlarged text', 393, 20 / 14], ['laptop', 1280, 1], ['laptop', 1440, 1], ['laptop', 1600, 1], ['laptop', 1920, 1]]) {
        const page = await browser.newPage({ viewport: { width, height: 900 } });
        const errors = []; page.on('pageerror', error => errors.push(String(error)));
        await page.goto(`http://127.0.0.1:${server.address().port}/?lang=${lang}`);
        await page.waitForFunction(() => { const r = document.querySelector('panel-assistant-sidebar')?.shadowRoot; return r?.querySelector('#pr-library')?.value && r.querySelectorAll('#pr-panels .pr-prow').length >= 3 && r.querySelectorAll('#pr-recovery option').length >= 2 && r.querySelector('#pr-installed .pr-irow'); });
        await page.evaluate(() => document.querySelector('panel-assistant-sidebar').shadowRoot.querySelectorAll('details').forEach(d => { d.open = true; }));
        if (scale !== 1) await page.evaluate(enlargeText, scale);
        await page.waitForTimeout(100);
        for (const problem of await page.evaluate(problems, scale === 1)) failures.push(`${engine} ${lang} ${view} ${width}: ${problem}`);
        assert.deepEqual(errors, []);
        cells++; await page.close();
      }
    } finally { await browser.close(); }
  }
} finally { server.close(); }
for (const failure of failures) console.log(`FAIL ${failure}`);
assert.equal(failures.length, 0, `${failures.length} layout problems in ${cells} cells`);
console.log(`${cells} cells: Profiles tab in reach in en, de, cs and fr, phone with enlarged text and four laptop widths, Chromium and WebKit`);
