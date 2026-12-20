// No All panels setting row stacks its control under its label when the two fit side by side: every tab, on a
// phone with normal and with enlarged text and on a 1280 px laptop, in both browser engines. Run against the built sidebar:
//   node tests/browser/setting-rows.mjs        (PLAYWRIGHT_MODULE may name an installed playwright-core;
//                                              BUNDLE may name another ha-panel.js, CHROME the Chromium binary)
// The assertion is the app's own (unnecessary-splits.mjs, copied by sync-tokens.mjs), so a row here is held to the
// same rule as a Configure row in the app. Enlarged text is every font size times 20/14, as locale-layout.mjs does.
import assert from 'node:assert/strict';
import http from 'node:http';
import { createRequire } from 'node:module';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { unnecessarySplits } from './unnecessary-splits.mjs';

const { chromium, webkit } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || 'playwright-core');
const root = fileURLToPath(new URL('../../../', import.meta.url));
const bundle = process.env.BUNDLE || path.join(root, 'static/ha-panel.js');

// One fake Home Assistant that answers every tab: three panels, a log policy, an entity filter document with a
// finding, a profile library, and backups with snapshots.
const pageHtml = `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>html{font-size:14px}html,body{margin:0;height:100%}panel-assistant-sidebar{display:block;height:100vh}</style><script type="module">
import '/ha-panel.js';
const q=new URLSearchParams(location.search);
const hex=(c,n=64)=>c.repeat(n);
const panels=[['one','Panel by the window'],['two','Second panel'],['three','Third panel']].map(([entry_id,title],i)=>({entry_id,title,state:i===1?'unreachable':'reachable',device_id:'d'+i,catalog:0}));
const policy={policy:{destination:'udp',host:'collector.lan',port:5514,app_level:4,system_level:5,also_home_assistant:true},saved:[],panels:panels.map(p=>({entry_id:p.entry_id,title:p.title,logs:'sending'}))};
const ids=['light.kitchen_ceiling','light.landing','sensor.office_temperature','switch.hall_lamp','binary_sensor.front_door','climate.landing'];
const states=Object.fromEntries(ids.map(id=>[id,{entity_id:id,state:'on',attributes:{friendly_name:id.split('.')[1].replaceAll('_',' ')}}]));
const meta=d=>({dashboard:d,title:'Home',registration_status:'registered',incarnation:hex('1',32),revision:3,edit_revision:1,audit_generation:1,analysis_available:true,unavailable:null,analyzed_at:'2026-11-12T09:30:00Z',report_day:20405,coverage:{status:'unqualified'},last_change:{at:'2026-11-12T09:30:00Z',added:1,removed:0,reasons:['config_change']},counts:{static:4,candidates:2,pins:1,exclusions:0,observed:1,inactive_exclusions:0}});
const page=(items,offset=0,limit=100)=>({items:items.slice(offset,offset+limit),total:items.length,next_offset:null});
const entities=ids.map((entity_id,i)=>({entity_id,static:i<4,candidate:i>=4,pinned:i===3,excluded:false,observed:i===0,manual:i===3?{mode:'pinned',actor:'owner',at:'2026-11-10T08:00:00Z'}:null,exclusion_confirmation:i<4?hex(String(i)):undefined}));
const findings=[{id:hex('1'),type:'unknown_card',reason:'custom:button-card is not understood; its entities may be missing.',view:'Overview',source:'views[0].cards[1]',size:null,limit:null,present:true,acknowledged:false,accepted:false,acceptance_stale:false}];
const EF='panel_assistant/entity_filter/document/';
const ef=m=>{const t=m.type.slice(EF.length);
if(t==='list')return {read_only:true,serving:false,unavailable:null,documents:page([meta('lovelace')])};
if(t==='get')return {read_only:true,serving:false,snapshot:hex('a'),document:meta(m.dashboard),entities:page(entities),findings:page(findings),clear_observed_confirmation:{snapshot:hex('b'),count:1}};
if(t==='retired/list')return {read_only:true,serving:false,snapshot:hex('d'),retired:page([])};
throw Object.assign(Error('not in this fixture'),{code:'invalid_edit'});};
const yaml=(id,name)=>'schema: 2\\nid: '+id+'\\nversion: 2.1.3\\ndisplay_name: '+name+'\\n';
const prof=(key,source,id,name,c)=>({key,ref:{id,revision:hex(c)},display_name:name,content_version:'2.1.3',source,yaml:yaml(id,name),is_head:true});
const stock=prof('stock:wall','stock','shelly-wall-display','Shelly Wall Display','a');
const custom=prof('custom:wall','custom','shelly-wall-display','Kitchen wall display (custom)','b');
const libPanels=panels.map(p=>({entry_id:p.entry_id,title:p.title,online:p.state==='reachable',convergence:{state:'applied',source:'type',desired_ref:custom.ref,applied_ref:custom.ref}}));
const catalog={catalog_revision:7,profiles:[{...custom,origin:'imported',active:true,selected:true},{...stock,origin:'bundled',compatible:true,matches_this_device:true}],active:{...custom,origin:'imported'},activation:{state:'active'}};
const profiles=m=>{
if(m.action==='list')return {generation:4,profiles:[stock,custom],panels:libPanels,writable:true,storage_status:'ready',assignments:[{scope:'type',target:'shelly-wall-display',key:custom.key}],recovery:[{ref:{id:'shelly-wall-display',revision:hex('9')},reason:'superseded'}],discovery:{state:'active',errors:[]}};
if(m.action==='get')return {generation:4,profile:[stock,custom].find(p=>p.key===m.key)};
if(m.action==='schema')return {fields:[]};
if(m.action==='report')return {facts:{model:'SAWD-0A1XX10EU1',device:'wall-display',product_version:'2.4.4'}};
if(m.action==='panel')return {catalog};
if(m.action==='desired')return {generation:4,state:'assigned',profile:custom,assignment:{scope:'type',target:'shelly-wall-display',key:custom.key},convergence:libPanels[0].convergence,catalog};
throw Error('Unexpected profile action '+m.action);};
const snapshot=(id,day,trigger)=>({id,taken_at:'2026-11-'+day+'T03:30:00Z',trigger,archive_size:48213,version_code:2894});
const backups={panels:panels.map((p,i)=>({entry_id:p.entry_id,name:p.title,stored_bytes:96426,profile:'shelly-wall-display',snapshots:i===1?[]:[snapshot(p.entry_id+'-a','28','scheduled'),snapshot(p.entry_id+'-b','29','change')],log:[{event:'stored',at:'2026-11-29T03:30:00Z'}]}))};
const records=panels.slice(0,2).flatMap((p,j)=>[4,5,6].map((priority,i)=>({entry_id:p.entry_id,panel:p.title,timestamp:new Date(Date.UTC(2026,10,11,12,j,i)).toISOString(),source:'app',priority,tag:'Dashboard',pid:1200,message:'Line '+i+' from '+p.title,sequence:j*3+i+1})));
const opts=a=>a.map(action=>({action}));
const gestures={triggers:['edge_top','edge_left','edge_right','two_left','two_right','two_up','two_down','two_double_tap','hold_top_left','hold_top_right','hold_bottom_left','hold_bottom_right','wave'],
bindings:{edge_top:'reload',two_left:'next_view',two_right:'previous_view',two_double_tap:'area:lights_off'},
menu:[{group:'navigation',options:opts(['back','next_view','previous_view','default_dashboard','reload','search'])},{group:'dashboards',options:[{action:'dashboard:lovelace',name:'Overview'}]},
{group:'screen',options:opts(['wake','screen_off','screensaver','brightness_up','brightness_down'])},{group:'panel',options:opts(['navbar','settings','launcher','lock','guide'])},
{group:'area',options:[{action:'area:lights_off',ha:true},{action:'area:lights_on',ha:true}]}],
differs:{two_left:[{entry_id:panels[1].entry_id,panel:panels[1].title,action:'back'}]}};
const voice={revision:1,seeded:true,wake_words:['okay_nabu','hey_home_assistant','hey_pantry_cupboard_light'],pipelines:{hey_home_assistant:'p2',hey_pantry_cupboard_light:'p3'},stop_word:true,
words:[['okay_nabu','Okay Nabu','bundled'],['hey_jarvis','Hey Jarvis','bundled'],['hey_mycroft','Hey Mycroft','bundled'],['alexa','Alexa','bundled'],['hey_home_assistant','Hey Home Assistant','community'],['hey_pantry_cupboard_light','Hey Pantry Cupboard Light Switch','own']].map(([id,phrase,source])=>({id,phrase,source})),
community:[{id:'nocturna',phrase:'Nocturna'},{id:'choo_choo_homie',phrase:'Choo Choo Homie'}],
assist_pipelines:[{id:'p1',name:'Home Assistant'},{id:'p2',name:'Local voice with a long pipeline name'},{id:'p3',name:'Kitchen helper'}],
status:{microphones:5,following:['a','b','c','d'],waiting:[],installing:[{panel:panels[2].title,words:['Hey Pantry Cupboard Light Switch']}],cannot_follow:[panels[1].title]},
differed:[{entry_id:'one',panel:panels[0].title,gains:['Hey Home Assistant'],loses:['Alexa']}],visible:true};
// The Built-in renderer card with Ambient chosen, a panel that differs, one that has not applied the values and one that cannot follow yet; the
// Configure page's remembered view (Advanced, or Basic with ?view=basic) decides whether its advanced rows show.
const renderer={seeded:true,keys:['dashboard_theme','dashboard_idle_return_min','dashboard_fullscreen','dashboard_native_kiosk'],
values:{dashboard_theme:'Ambient',dashboard_idle_return_min:10,dashboard_fullscreen:true,dashboard_native_kiosk:false},
defaults:{dashboard_theme:'Follow Home Assistant',dashboard_idle_return_min:0,dashboard_fullscreen:true,dashboard_native_kiosk:false},
differs:{dashboard_theme:[{entry_id:panels[0].entry_id,panel:panels[0].title,value:'Dark'}],dashboard_native_kiosk:[{entry_id:panels[1].entry_id,panel:panels[1].title,value:true}]},
following:1,pending:[panels[1].title],read:2,ambient_off:[panels[1].title],bars:1,older:[panels[2].title],panels:3};
// The System card with a panel that differs on Keep ADB off since Network ADB went on, and the languages the panels report.
const system={seeded:true,keys:['ui_language','notifications_enabled','dashboard_network_warning','adb_keep_off'],
values:{ui_language:'auto',notifications_enabled:true,dashboard_network_warning:true,adb_keep_off:true},
defaults:{ui_language:'auto',notifications_enabled:false,dashboard_network_warning:true,adb_keep_off:false},
differs:{notifications_enabled:[{entry_id:panels[0].entry_id,panel:panels[0].title,value:false}],adb_keep_off:[{entry_id:panels[1].entry_id,panel:panels[1].title,value:false,network_adb:true}]},
following:2,pending:[],read:2,older:[panels[2].title],panels:3,adb_capable:2,
options:{ui_language:['auto','en','de','fr','it','es','zh-Hans','nl','pl','uk','cs','pt-BR']}};
localStorage.setItem('ha-paneld.configure.view.v1',JSON.stringify({advanced:q.get('view')!=='basic',descriptions:true,revealed:[],filter:''}));
window.hass={user:{id:'u',is_admin:true},language:'en',themes:{darkMode:false},states,
callWS:async m=>{
if(m.type==='panel_assistant/embed_panels')return {panels};
if(m.type==='panel_assistant/known_panel_search')return {enabled:true};
if(m.type==='panel_assistant/fleet_log_policy')return policy;
if(m.type.startsWith(EF))return ef(m);
if(m.type==='panel_assistant/profiles')return profiles(m);
if(m.type==='panel_assistant/panel_backups')return backups;
if(m.type==='panel_assistant/gestures')return gestures;
if(m.type==='panel_assistant/voice')return voice;
if(m.type==='panel_assistant/renderer')return renderer;
if(m.type==='panel_assistant/system')return system;
throw Object.assign(Error('Unexpected command '+m.type),{code:'unknown_command'});},
connection:{addEventListener(){},removeEventListener(){},subscribeMessage:async(cb,m)=>{
if(m.type==='panel_assistant/sidebar_updates')setTimeout(()=>cb({kind:'panels',panels}),0);
if(m.type==='panel_assistant/fleet_logs')setTimeout(()=>cb({kind:'backlog',epoch:'test',records}),10);
if(m.type==='panel_assistant/overview')setTimeout(()=>cb({panels:[]}),0);
if(m.type==='persistent_notification/subscribe')setTimeout(()=>cb({type:'current',notifications:{}}),0);
return ()=>{};}}};
const el=document.createElement('panel-assistant-sidebar');el.hass=hass;el.narrow=innerWidth<870;el.route={path:'/all/'+q.get('tab')};document.body.append(el);
</script>`;
const server = http.createServer(async (req, res) => {
  try {
    if (req.url === '/ha-panel.js') { res.writeHead(200, { 'Content-Type': 'text/javascript' }); res.end(await readFile(bundle)); }
    else if (req.url.includes('codemirror')) { res.writeHead(404); res.end(); }
    else { res.writeHead(200, { 'Content-Type': 'text/html' }); res.end(pageHtml); }
  } catch (error) { console.error(error); res.writeHead(500); res.end(); }
});
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));

// Each tab, what it shows once loaded, and whether it draws setting rows (Overview and Logs draw none).
const sr = 'document.querySelector("panel-assistant-sidebar")?.shadowRoot';
const TABS = [
  ['overview', `!!${sr}?.querySelector('#tab-overview[aria-current]')`, false],
  // Settings: the log destination and the gestures card, with an assigned gesture's menu and the Add menu shown.
  // the voice card with its word chips, the renderer card and the System card.
  ['settings', `${sr}?.querySelector('#log-destination')?.value === 'udp' && !!${sr}.querySelector('#gesture-select-edge_top')?.checkVisibility() && !!${sr}.querySelector('#gesture-add-select')?.checkVisibility() && !!${sr}.querySelector('#renderer-nav')?.closest('.frow')?.checkVisibility() && !!${sr}.querySelector('#system-adb')?.closest('.frow')?.checkVisibility() && ${sr}.querySelectorAll('#voice-chips > *').length === 6`, true],
  // Settings in the Basic view: the renderer card's advanced rows hidden behind its reveal.
  ['settings', `${sr}?.querySelector('#log-destination')?.value === 'udp' && !!${sr}.querySelector('#renderer-more')?.checkVisibility() && !${sr}.querySelector('#renderer-nav')?.closest('.frow')?.checkVisibility() && !!${sr}.querySelector('#system-more')?.checkVisibility() && !${sr}.querySelector('#system-adb')?.closest('.frow')?.checkVisibility()`, true, '&view=basic'],
  ['entities', `${sr}?.querySelectorAll('#ef-entities tr').length >= 6`, true],
  ['profiles', `!!${sr}?.querySelector('#pr-library')?.value && ${sr}.querySelectorAll('#pr-panels .pr-prow').length >= 3`, true],
  ['backups', `${sr}?.querySelectorAll('#pb-panels .frow').length >= 2`, true],
  ['logs', `${sr}?.querySelectorAll('#log-list > *').length >= 6`, false],
];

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
        // Negative control on the gestures and renderer cards at laptop width, where both fit on one line (on a phone they need
        // the full row): an assigned row and the Add row, stacked, must each fail.
        if (tab === 'settings' && !query && view === 'laptop') for (const id of ['gesture-edge_top', 'gesture-add', 'renderer-row-dashboard_theme', 'renderer-row-dashboard_fullscreen', 'voice-stop-row', 'system-row-ui_language', 'system-row-adb_keep_off']) {
          const stacked = await page.evaluate(([rowId, check]) => {
            const row = document.querySelector('panel-assistant-sidebar').shadowRoot.getElementById(rowId);
            row.style.flexDirection = 'column';
            const found = (0, eval)(`(${check})`)().splits.some(split => split.key.startsWith(`#${rowId}`));
            row.style.removeProperty('flex-direction');
            return found;
          }, [id, unnecessarySplits.toString()]);
          if (!stacked) failures.push(`${cell}: stacking #${id} was not reported as an unnecessary split`);
        }
        assert.deepEqual(errors, [], cell);
        cells++; rows += result.rows; await page.close();
      }
    } finally { await browser.close(); }
  }
} finally { server.close(); }
for (const failure of failures) console.log(`FAIL ${failure}`);
assert.equal(failures.length, 0, `${failures.length} unnecessary splits in ${cells} cells`);
console.log(`${cells} cells, ${rows} setting rows: no unnecessary split on any All panels tab, phone with normal and enlarged text and laptop, Chromium and WebKit`);
