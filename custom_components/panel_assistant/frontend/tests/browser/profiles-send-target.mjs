// The Profiles tab's Check target and Send, in both browser engines, against the built sidebar: what is read for
// one Check panel never stands for another, and Use for every sends the open profile's own hardware type.
//   node tests/browser/profiles-send-target.mjs   (PLAYWRIGHT_MODULE may name an installed playwright-core; CHROME the Chromium binary)
// Page callbacks use these globals from the HTML fixture below.
/* global state, requests */
import assert from 'node:assert/strict';
import http from 'node:http';
import { createRequire } from 'node:module';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const { chromium, webkit } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || 'playwright-core');
const root = fileURLToPath(new URL('../../../', import.meta.url));
const bundle = path.join(root, 'static/ha-panel.js');
const pageHtml = `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>html,body{margin:0;height:100%}panel-assistant-sidebar{display:block;height:100vh}</style><script type="module">
import '/ha-panel.js';
const ref=(id,c)=>({id,revision:c.repeat(64)});
const alpha={key:'stock:alpha',ref:ref('alpha','a'),display_name:'Alpha hardware',content_version:'1',source:'stock',yaml:'schema: 2\\nid: alpha\\n'};
const beta={key:'stock:beta',ref:ref('beta','b'),display_name:'Beta hardware',content_version:'1',source:'stock',yaml:'schema: 2\\nid: beta\\n'};
const mine={key:'custom:mine',profile_id:'mine',is_head:true,ref:ref('mine-own','c'),display_name:'Mine',content_version:'1',source:'custom',yaml:'schema: 2\\nid: mine-own\\n'};
const hardware={one:alpha,two:beta,three:beta};
window.state={generation:3,profiles:[alpha,beta,mine],assignments:[],writable:true,storage_status:'ready',discovery:{state:'active',errors:[]},
  panels:[{entry_id:'one',title:'Alpha panel',online:true},{entry_id:'two',title:'Beta panel',online:true},{entry_id:'three',title:'Gamma panel',online:false}]};
window.requests=[];const pushes=[];let revision=0;
window.push=()=>{revision++;for(const cb of pushes){cb({kind:'panels',panels:state.panels.map(p=>({entry_id:p.entry_id,title:p.title,state:p.online?'reachable':'unreachable',device_id:null,catalog:revision}))});cb({kind:'changed',topic:'profiles'});}};
const catalog=entry=>({catalog_revision:revision,selection:{mode:'auto'},profiles:[{ref:hardware[entry].ref,display_name:hardware[entry].display_name,origin:'bundled',compatible:true,matches_this_device:true,active:true}],active:{ref:hardware[entry].ref,display_name:hardware[entry].display_name,origin:'bundled'},activation:{state:'active'}});
const later=(ms,value)=>new Promise(resolve=>setTimeout(()=>resolve(value),ms));
window.hass={user:{id:'u',is_admin:true},language:'en',themes:{darkMode:false},connection:{addEventListener(){},removeEventListener(){},subscribeMessage:async(cb,m)=>{if(m.type==='panel_assistant/sidebar_updates'){pushes.push(cb);setTimeout(()=>cb({kind:'panels',panels:state.panels.map(p=>({entry_id:p.entry_id,title:p.title,state:p.online?'reachable':'unreachable',device_id:null,catalog:0}))}),0);}return ()=>{};}},callWS:async m=>{
requests.push(m);
if(m.type!=='panel_assistant/profiles')throw Error('Unexpected command '+m.type);
if(m.action==='list')return structuredClone(state);
if(m.action==='get')return {generation:state.generation,profile:state.profiles.find(p=>p.key===m.key)};
if(m.action==='schema')return {fields:[]};
// Beta answers slowly, so a reply still owed for one panel is visible while another is chosen.
if(m.action==='report')return later(m.entry_id==='two'?600:0,{facts:{model:m.entry_id+'-model',device:m.entry_id,product_version:'1'}});
if(m.action==='panel')return {catalog:catalog(m.entry_id)};
if(m.action==='desired')return later(m.entry_id==='two'?600:0,{generation:state.generation,state:'assigned',profile:hardware[m.entry_id],assignment:{scope:'type',target:hardware[m.entry_id].ref.id,key:hardware[m.entry_id].key},catalog:catalog(m.entry_id)});
if(m.action==='assign'){state.generation++;state.assignments=state.assignments.filter(a=>a.scope!==m.scope||a.target!==m.target);if(m.key!==null)state.assignments.push({scope:m.scope,target:m.target,key:m.key});return structuredClone(state);}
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
const has = (page, selector, text) => page.waitForFunction(([selector, text]) => document.querySelector('panel-assistant-sidebar').shadowRoot.querySelector(selector)?.textContent.includes(text), [selector, text]);
const assigns = page => page.evaluate(() => requests.filter(m => m.action === 'assign').map(m => [m.scope, m.target, m.key]));
// Press a Send button and prove the write matches what its label said at that moment.
const TYPES = { 'Alpha hardware': 'alpha', 'Beta hardware': 'beta' }, PANELS = { 'Alpha panel': 'one', 'Beta panel': 'two', 'Gamma panel': 'three' };
const press = async (page, id) => {
  const label = await page.locator(`#pr-${id}`).textContent(), key = await page.evaluate(() => document.querySelector('panel-assistant-sidebar').shadowRoot.querySelector('#pr-library').value);
  const before = (await assigns(page)).length;
  await page.locator(`#pr-${id}`).click();
  await page.waitForFunction(n => requests.filter(m => m.action === 'assign').length > n, before);
  const sent = (await assigns(page))[before];
  const want = id === 'assign-type' ? ['type', TYPES[label.replace(/^(Use for every|Stop using for every) /, '')], label.startsWith('Stop') ? null : key] : ['panel', PANELS[label.replace(/^Try on /, '')], key];
  assert.deepEqual(sent, want, `"${label}" wrote ${JSON.stringify(sent)}`);
};
const openProfile = async (page, key) => {
  await page.locator('#pr-library').selectOption(key);
  await page.waitForFunction(key => document.querySelector('panel-assistant-sidebar').shadowRoot.querySelector('#pr-yaml').value.includes(key.split(':')[1] === 'mine' ? 'mine-own' : key.split(':')[1]), key);
};
let passed = 0;
try {
  for (const [engine, type] of [['chromium', chromium], ['webkit', webkit]]) {
    const browser = await type.launch(engine === 'chromium' ? { executablePath: process.env.CHROME || '/usr/bin/chromium', args: ['--no-sandbox'] } : {});
    try {
      for (const width of [393, 1280]) {
        const page = await browser.newPage({ viewport: { width, height: 900 } }); const errors = [];
        page.on('pageerror', error => errors.push(String(error)));
        await page.goto(`http://127.0.0.1:${server.address().port}/`);
        await has(page, '#pr-facts', 'one-model');
        // Choosing Beta drops Alpha's facts at once; Beta's arrive when Beta answers.
        await page.locator('#pr-target').selectOption('two');
        assert.equal(await page.locator('#pr-facts').isVisible(), false, 'Alpha\'s hardware is not shown while Beta is read');
        await has(page, '#pr-facts', 'two-model');
        // With Check on Beta, a supplied Alpha profile is still for Alpha hardware.
        await openProfile(page, 'stock:alpha');
        assert.equal(await page.locator('#pr-assign-type').textContent(), 'Use for every Alpha hardware');
        await press(page, 'assign-type');
        assert.deepEqual(await assigns(page), [['type', 'alpha', 'stock:alpha']]);
        await has(page, '#pr-assign-type', 'Stop using for every Alpha hardware');
        // A profile whose id names no supplied profile asks for its hardware, also with Check on an offline panel.
        await page.locator('#pr-target').selectOption('three');
        await openProfile(page, 'custom:mine');
        assert.equal(await page.locator('#pr-type').isVisible(), true, 'the owner can pick the hardware with Check on an offline panel');
        assert.equal(await page.locator('#pr-assign-type').isDisabled(), true);
        await page.locator('#pr-type').selectOption('beta');
        await press(page, 'assign-type');
        assert.deepEqual((await assigns(page))[1], ['type', 'beta', 'custom:mine']);
        // Mine can be the default for a second type without giving up the first.
        await has(page, '#pr-assign-type', 'Stop using for every Beta hardware');
        assert.equal(await page.locator('#pr-type').isVisible(), true);
        await page.locator('#pr-type').selectOption('alpha');
        await press(page, 'assign-type');
        assert.deepEqual(await page.evaluate(() => state.assignments.filter(a => a.key === 'custom:mine').map(a => a.target).sort()), ['alpha', 'beta']);
        // Home Assistant drops the Check panel from its list: Check moves to the first panel, and Send acts on what it now names.
        await page.locator('#pr-target').selectOption('two');
        await openProfile(page, 'stock:beta');
        await page.evaluate(() => { state.panels = state.panels.filter(p => p.entry_id !== 'two'); window.push(); });
        await has(page, '#pr-assign-panel', 'Try on Alpha panel');
        await has(page, '#pr-facts', 'one-model');
        await press(page, 'assign-panel');
        await press(page, 'assign-type');
        // A list read before the panel went offline says when it was seen.
        await page.locator('#pr-target').selectOption('one');
        await has(page, '#pr-installed', 'Running');
        await page.evaluate(() => { state.panels[0].online = false; window.push(); });
        await has(page, '#pr-installed', 'Last seen running');
        assert.deepEqual(errors, []);
        passed++; await page.close();
      }
    } finally { await browser.close(); }
  }
} finally { server.close(); }
console.log(`${passed}/4 browser scenarios passed (Check target change by menu and by push, Send labels equal their writes, Use for every from the open profile, picked hardware with an offline Check panel, last-seen installed list)`);
