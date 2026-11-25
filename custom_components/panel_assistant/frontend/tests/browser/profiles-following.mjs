// Exercise the built sidebar with Home Assistant response fixtures in both browser engines.
// Page callbacks use these globals from the HTML fixture below.
/* global readFailure:writable, report, requests, state */
// PLAYWRIGHT_MODULE may name an externally installed playwright-core module.
import assert from 'node:assert/strict';
import http from 'node:http';
import { createHash } from 'node:crypto';
import { createRequire } from 'node:module';
import { readFile, mkdir, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const { chromium, webkit }=createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE||'playwright-core');
const root=fileURLToPath(new URL('../../../',import.meta.url));
const bundle=path.join(root,'static/ha-panel.js');
const output=process.env.PROFILES_BROWSER_OUTPUT;
if(output)await mkdir(output,{recursive:true});
const pageHtml=`<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>html,body{margin:0;height:100%}panel-assistant-sidebar{display:block;height:100vh}</style><script type="module">
import '/ha-panel.js';
const ref=c=>({id:'panel',revision:c.repeat(64)});
const custom={key:'custom:head',profile_id:'shared',is_head:true,follower_count:2,ref:ref('b'),display_name:'Shared hardware profile with a long descriptive name',content_version:'1.0',source:'custom',yaml:'schema: 2\\nid: panel\\n'};
const old={...custom,key:'custom:previous',is_head:false,ref:ref('a'),display_name:'Original panel label'};
window.state={generation:4,profiles:[custom,old],panels:[{entry_id:'one',title:'Kitchen',online:true,convergence:{state:'applying',desired_ref:custom.ref,applied_ref:old.ref}},{entry_id:'two',title:'Hall',online:false,convergence:{state:'offline',desired_ref:custom.ref,applied_ref:old.ref}}],discovery:{state:'active',errors:[]}};
window.report={catalog_revision:4,profiles:[],selection:{mode:'auto'},active:{ref:old.ref,display_name:old.display_name,origin:'imported'},activation:{state:'active'}};
window.readFailure=false;
window.requests=[];window.listeners=new Map();
window.hass={user:{id:'user',is_admin:true},language:'en',themes:{darkMode:false},connection:{addEventListener:(name,fn)=>listeners.set(name,fn),removeEventListener(){},subscribeMessage:async(cb,m)=>{if(m.type==='panel_assistant/sidebar_updates')setTimeout(()=>cb({kind:'panels',panels:state.panels.map(p=>({entry_id:p.entry_id,title:p.title,state:p.online?'reachable':'unreachable',device_id:null,catalog:0}))}),0);return ()=>{};}},callWS:async m=>{
requests.push(m);
if(m.type!=='panel_assistant/profiles')throw Error('Unexpected command '+m.type);
if(m.action==='list')return structuredClone(state);
if(m.action==='get')return {generation:state.generation,profile:state.profiles.find(p=>p.key===m.key)};
if(m.action==='schema')return {fields:[]};
if(m.action==='panel'){if(readFailure)throw Error('Panel read unavailable');return {catalog:structuredClone(report)};}
if(m.action==='desired')return {generation:state.generation,state:'assigned',profile:custom,assignment:{scope:'type',target:'panel',key:custom.key},convergence:state.panels[0].convergence};
if(m.action==='save'){
const existing=state.profiles.find(p=>p.source==='custom'&&p.yaml===m.yaml);
if(!m.edit_key&&existing)return {generation:state.generation,profile:existing};
state.generation++;
if(m.edit_key){custom.yaml=m.yaml;return {generation:state.generation,profile:{...custom}};}
const copy={...custom,key:'custom:copy',profile_id:'independent',follower_count:0,yaml:m.yaml};state.profiles.push(copy);
return {generation:state.generation,profile:copy};}
throw Error('Unexpected profile action '+m.action);
}};
const el=document.createElement('panel-assistant-sidebar');el.hass=hass;el.narrow=innerWidth<870;el.route={path:'/all/profiles'};document.body.append(el);
</script>`;
const server=http.createServer(async(req,res)=>{
  try {
    if(req.url==='/ha-panel.js'){res.writeHead(200,{'Content-Type':'text/javascript'});res.end(await readFile(bundle));}
    else if(req.url.includes('codemirror')){res.writeHead(404);res.end();}
    else{res.writeHead(200,{'Content-Type':'text/html'});res.end(pageHtml);}
  }catch(error){res.writeHead(500);res.end(String(error));}
});
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
const results=[];
const refresh=async(page,expected,selector='#pr-following')=>{
  if(await page.locator('#pr-recovery-section').getAttribute('open')===null)await page.locator('#pr-recovery-section > summary').click();
  await page.locator('#pr-reload').click();
  await page.waitForFunction(({text,selector})=>document.querySelector('panel-assistant-sidebar').shadowRoot.querySelector(selector).textContent.includes(text),{text:expected,selector});
};
try {
  for(const [engine,type] of [['chromium',chromium],['webkit',webkit]]){
    const browser=await type.launch(engine==='chromium'?{executablePath:process.env.CHROME||'/usr/bin/chromium',args:['--no-sandbox']}:{});
    try {
      for(const width of [393,1280]){
        const page=await browser.newPage({viewport:{width,height:900}});const errors=[];
        page.on('pageerror',error=>errors.push(String(error)));
        await page.goto(`http://127.0.0.1:${server.address().port}/`);
        await page.waitForFunction(()=>document.querySelector('panel-assistant-sidebar')?.shadowRoot.querySelector('#pr-save-impact').textContent.includes('2 following panels'));
        assert.match(await page.locator('#pr-following').textContent(),/Kitchen: Applying profile/);
        assert.match(await page.locator('#pr-following').textContent(),/Hall: Waiting for panel to reconnect/);
        assert.notEqual(await page.locator('#pr-delivery-section').getAttribute('open'),null,'Panel tools start open');
        await page.locator('#pr-yaml').fill('shared settings edit');
        await page.locator('#tab-logs').click();
        await page.locator('#all-logs').waitFor({state:'visible'});
        assert.equal(await page.evaluate(()=>requests.some(m=>m.action==='save')),false);
        await page.locator('#tab-profiles').click();
        await page.locator('#pr-yaml').waitFor({state:'visible'});
        assert.equal(await page.locator('#pr-yaml').inputValue(),'shared settings edit');
        assert.match(page.url(),/\/all\/profiles$/);
        await page.locator('#pr-save').focus();await page.keyboard.press('Enter');
        await page.waitForFunction(()=>requests.some(m=>m.action==='save'));
        assert.deepEqual(await page.evaluate(()=>requests.filter(m=>m.action==='save').map(m=>m.edit_key)),['custom:head']);
        assert.equal(await page.evaluate(()=>requests.some(m=>['activate','deliver','reconcile'].includes(m.action))),false);
        await page.locator('#pr-fork').click();
        assert.match(await page.locator('#pr-save-impact').textContent(),/independent copy/);
        await page.locator('#pr-save').click();
        await page.waitForFunction(()=>document.querySelector('panel-assistant-sidebar').shadowRoot.querySelector('#pr-status').textContent.includes('already exists as a custom profile'));
        assert.match(await page.locator('#pr-save-impact').textContent(),/independent copy/);
        assert.equal(await page.locator('#pr-save').isEnabled(),true);
        await page.locator('#pr-yaml').fill('independent copy');await page.locator('#pr-save').click();
        await page.waitForFunction(()=>requests.filter(m=>m.action==='save').length===3);
        assert.equal(await page.evaluate(()=>requests.filter(m=>m.action==='save').slice(1).every(m=>!Object.hasOwn(m,'edit_key'))),true);
        assert.equal(await page.evaluate(()=>state.profiles.find(p=>p.key==='custom:head').yaml),'shared settings edit');
        assert.equal(await page.evaluate(()=>state.profiles.find(p=>p.key==='custom:head').follower_count),2);
        await page.evaluate(()=>{state.panels[0].convergence.state='applied';});await refresh(page,'Kitchen: Waiting for automatic profile update');
        assert.doesNotMatch(await page.locator('#pr-following').textContent(),/Kitchen: Applied/);
        await page.evaluate(()=>{state.panels[0].convergence.applied_ref=state.panels[0].convergence.desired_ref;});await refresh(page,'Kitchen: Waiting for automatic profile update');
        assert.doesNotMatch(await page.locator('#pr-following').textContent(),/Kitchen: Applied/,'a durable receipt cannot replace fresh proof of the running profile');
        assert.match(await page.locator('#pr-updates-summary').textContent(),/0 up to date/);
        await page.evaluate(()=>{report.active={...report.active,ref:state.panels[0].convergence.desired_ref,display_name:state.profiles[0].display_name};});await refresh(page,'1 up to date','#pr-updates-summary');
        assert.doesNotMatch(await page.locator('#pr-following').textContent(),/Kitchen/,'fresh healthy panels are summarized without repeating their details');
        assert.match(await page.locator('#pr-following').textContent(),/Hall: Waiting for panel to reconnect/);
        await page.evaluate(()=>{state.panels[0].online=false;});await refresh(page,'Kitchen: Waiting for panel to reconnect');
        assert.match(await page.locator('#pr-updates-summary').textContent(),/0 up to date/);
        await page.evaluate(()=>{state.panels[0].online=true;readFailure=true;});await refresh(page,'Kitchen: Not confirmed');
        assert.match(await page.locator('#pr-following').textContent(),/Last observed profile/);
        assert.match(await page.locator('#pr-updates-summary').textContent(),/0 up to date/);
        await page.evaluate(()=>{readFailure=false;state.panels[0].convergence.error='Profile transfer refused';});await refresh(page,'Profile transfer refused');
        assert.match(await page.locator('#pr-following').textContent(),/Kitchen: Profile update failed/);
        assert.match(await page.locator('#pr-updates-summary').textContent(),/0 up to date/);
        await page.evaluate(()=>{state.panels[0].convergence.state='rolled_back';state.panels[0].convergence.error='Driver unavailable';state.discovery={state:'error',errors:['Cannot subscribe']};});await refresh(page,'Driver unavailable');
        assert.match(await page.locator('#pr-following').textContent(),/rolled back; last working profile retained/);
        assert.match(await page.locator('#pr-discovery').textContent(),/Cannot subscribe/);
        await page.evaluate(()=>document.querySelector('panel-assistant-sidebar').shadowRoot.querySelector('#pr-recovery-section').open=true);
        await page.locator('#pr-history').selectOption('custom:previous');
        await page.waitForFunction(()=>document.querySelector('panel-assistant-sidebar').shadowRoot.querySelector('#pr-yaml').readOnly);
        assert.equal(await page.locator('#pr-save').isDisabled(),true);
        assert.equal(await page.locator('#pr-assign-panel').isDisabled(),true);
        const geometry=await page.evaluate(()=>{const r=document.querySelector('panel-assistant-sidebar').shadowRoot;const all=r.querySelector('#all');return {document:document.documentElement.scrollWidth-innerWidth,page:all.scrollWidth-all.clientWidth,all:{left:all.getBoundingClientRect().left,right:all.getBoundingClientRect().right,client:all.clientWidth,scroll:all.scrollWidth},overflow:[...all.querySelectorAll('*')].filter(el=>el.scrollWidth>el.clientWidth+1&&el.clientWidth>0).map(el=>({id:el.id,tag:el.tagName,width:el.getBoundingClientRect().width,right:el.getBoundingClientRect().right,scroll:el.scrollWidth,client:el.clientWidth})).slice(0,12)};});
        assert.ok(geometry.document<=1&&geometry.page<=1,JSON.stringify(geometry));
        assert.deepEqual(errors,[]);
        if(output)await page.screenshot({path:path.join(output,`${engine}-${width}.png`),fullPage:true});
        results.push({engine,width,passed:true});await page.close();
      }
    }finally{await browser.close();}
  }
}finally{server.close();if(output)await writeFile(path.join(output,'results.json'),JSON.stringify({bundleSha256:createHash('sha256').update(await readFile(bundle)).digest('hex'),results},null,2));}
console.log(`${results.length}/4 browser scenarios passed (shared keyboard save, no-save navigation, copy, healthy receipt, rollback, discovery, history and phone layout)`);
