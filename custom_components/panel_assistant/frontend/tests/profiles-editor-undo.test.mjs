// Undo in the profile editor stays inside the profile that is open. These tests press keys in the real served
// codemirror.js, because the page's undo steps are the bundle's own; only the browser around it is faked.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import { mount, fakeHass, tick } from './fixtures/sidebar-harness.mjs';

// Just enough of a page for CodeMirror to mount and take key presses. Nothing is laid out: every box is empty.
const BOX={left:0,right:0,top:0,bottom:0,width:0,height:0};
class Node {
  constructor(nodeType,nodeName,ownerDocument) { Object.assign(this,{nodeType,nodeName,ownerDocument,parentNode:null,childNodes:[]}); }
  get firstChild() { return this.childNodes[0]??null; }
  get lastChild() { return this.childNodes.at(-1)??null; }
  #beside(step) { const all=this.parentNode?.childNodes;return all?.[all.indexOf(this)+step]??null; }
  get nextSibling() { return this.#beside(1); }
  get previousSibling() { return this.parentNode?.childNodes[0]===this?null:this.#beside(-1); }
  insertBefore(node,before) {
    node.remove();node.parentNode=this;
    this.childNodes.splice(before?this.childNodes.indexOf(before):this.childNodes.length,0,node);
    return node;
  }
  appendChild(node) { return this.insertBefore(node,null); }
  append(...nodes) { for(const node of nodes)this.appendChild(typeof node==='string'?this.ownerDocument.createTextNode(node):node); }
  removeChild(node) { node.remove();return node; }
  replaceChild(node,old) { this.insertBefore(node,old);old.remove();return old; }
  remove() { const all=this.parentNode?.childNodes;if(all)all.splice(all.indexOf(this),1);this.parentNode=null; }
  contains(node) { for(;node;node=node.parentNode)if(node===this)return true;return false; }
  getRootNode() { return this.ownerDocument; }
  get textContent() { return this.nodeValue??this.childNodes.map(node=>node.textContent).join(''); }
  set textContent(text) { for(const node of [...this.childNodes])node.remove();if(text)this.append(String(text)); }
}
class Element extends Node {
  attributes=[];listeners={};style={setProperty(){}};scrollTop=0;scrollLeft=0;
  classList={add(){},remove(){},toggle(){},contains:()=>false};
  get className() { return this.getAttribute('class')??''; }
  set className(value) { this.setAttribute('class',value); }
  setAttribute(name,value) { this.removeAttribute(name);this.attributes.push({name,value:String(value)}); }
  getAttribute(name) { return this.attributes.find(a=>a.name===name)?.value??null; }
  removeAttribute(name) { this.attributes=this.attributes.filter(a=>a.name!==name); }
  addEventListener(name,fn) { (this.listeners[name]??=[]).push(fn); }
  removeEventListener() {}
  getBoundingClientRect() { return BOX; }
  getClientRects() { return []; }
  querySelector() { return null; }
  querySelectorAll() { return []; }
  focus() {}
}
// The served bundle in its own page, on a clock the test moves: undo groups edits that are close in time.
function colouredEditor() {
  const clock={now:1_000_000};let content;
  const document=new Element(9,'#document',null);
  Object.assign(document,{
    createElement:name=>new Element(1,name.toUpperCase(),document),
    createTextNode:text=>Object.assign(new Node(3,'#text',document),{nodeValue:text}),
    hasFocus:()=>false,getSelection:()=>({rangeCount:0,anchorNode:null,focusNode:null}),
    createRange:()=>({setStart(){},setEnd(){},getClientRects:()=>[],getBoundingClientRect:()=>BOX}),
  });
  document.documentElement=document.appendChild(document.createElement('html'));
  document.head=document.documentElement.appendChild(document.createElement('head'));
  document.body=document.documentElement.appendChild(document.createElement('body'));
  class Observer { observe(){} disconnect(){} takeRecords(){return [];} }
  const window=vm.createContext({
    document,navigator:{userAgent:'',vendor:'',platform:'Linux'},MutationObserver:Observer,
    addEventListener(){},removeEventListener(){},requestAnimationFrame:()=>1,cancelAnimationFrame(){},
    setTimeout:()=>1,clearTimeout(){},getComputedStyle:()=>({}),clock,
  });
  window.window=window;document.defaultView=window;
  vm.runInContext('Date.now=()=>clock.now',window);
  vm.runInContext(readFileSync(new URL('../../static/profile-editor/codemirror.js',import.meta.url),'utf8'),window);
  const find=(node,name)=>node.className?.split(' ').includes(name)?node:node.childNodes.map(n=>find(n,name)).find(Boolean);
  return {
    create(_host,options) {
      const editor=window.ProfileCodeEditor.create(document.body,options);
      content=find(document.body.lastChild,'cm-content');
      return editor;
    },
    // What the owner sees in the field, line by line.
    get shown() { return content.childNodes.map(line=>line.textContent).join('\n'); },
    wait() { clock.now+=5000; },
    press(key,keyCode,ctrlKey=false) {
      const event={type:'keydown',key,keyCode,ctrlKey,altKey:false,metaKey:false,shiftKey:false,target:content,defaultPrevented:false,preventDefault(){this.defaultPrevented=true;},stopPropagation(){}};
      for(const fn of content.listeners.keydown)fn(event);
    },
    undo() { this.press('z',90,true); },
  };
}

const profile=(key,source,id,c)=>({key,source,ref:{id,revision:c.repeat(64)},display_name:id,content_version:'1',yaml:`schema: 2\nid: ${id}`,...(source==='custom'?{profile_id:key,is_head:true}:{})});
const supplied=profile('stock:hall','stock','hall','a'),mine=profile('custom:kitchen','custom','kitchen','b');
const settle=async()=>{for(let n=0;n<5;n++)await tick();};

// The Profiles page with the coloured editor loaded; `visits` are the profiles the owner picks in the menu, in turn.
async function open(visits,profiles) {
  const hass=fakeHass(),saved=[];
  hass.handlers['panel_assistant/profiles']=async m=>{
    if(m.action==='list')return {generation:5,writable:true,storage_status:'ready',profiles,assignments:[],recovery:[],panels:[]};
    if(m.action==='get')return {generation:5,profile:profiles.find(p=>p.key===m.key)};
    if(m.action==='save'){saved.push({edit_key:m.edit_key,yaml:m.yaml});return {generation:6,profile:{...mine,yaml:m.yaml}};}
    throw Error('Unexpected '+m.action);
  };
  const editor=globalThis.ProfileCodeEditor=colouredEditor();
  const {$}=await mount(hass,false,'/all/profiles');await settle();
  for(const key of visits){editor.wait();$('#pr-library').value=key;$('#pr-library').fire('change');await settle();}
  editor.wait();
  return {$,editor,saved};
}

test('control: Undo takes back the owner\'s own edit and leaves the open profile\'s text',async()=>{
  try{
    const {editor}=await open([supplied.key,mine.key],[supplied,mine]);
    assert.equal(editor.shown,mine.yaml);
    editor.press('Enter',13);
    assert.notEqual(editor.shown,mine.yaml,'the edit is made');
    editor.undo();
    assert.equal(editor.shown,mine.yaml);
  }finally{delete globalThis.ProfileCodeEditor;}
});

test('Undo past the owner\'s own edits never brings back the profile opened before, nor lets Save store it under this one',async()=>{
  try{
    const {$,editor,saved}=await open([supplied.key,mine.key],[supplied,mine]);
    editor.press('Enter',13);editor.wait();
    editor.undo();editor.undo();
    const shown=editor.shown;
    $('#pr-save').fire('click');await settle();
    assert.deepEqual({shown,savedOverKitchen:saved.filter(s=>s.edit_key===mine.key&&s.yaml!==mine.yaml)},
      {shown:mine.yaml,savedOverKitchen:[]});
  }finally{delete globalThis.ProfileCodeEditor;}
});

test('Undo stays in the open profile when the one opened before was left with the very same text, and still works after a Save',async()=>{
  try{
    const same={...supplied,yaml:'\n'+mine.yaml};
    const {$,editor}=await open([mine.key],[same,mine]);
    editor.press('Enter',13);editor.wait();
    $('#pr-save').fire('click');await settle();
    assert.equal(editor.shown,same.yaml,'saved as the supplied profile has it');
    editor.undo();
    assert.equal(editor.shown,mine.yaml,'a Save keeps the owner\'s own undo steps');
    editor.wait();editor.press('Enter',13);editor.wait();$('#pr-save').fire('click');await settle();
    $('#pr-library').value=same.key;$('#pr-library').fire('change');await settle();
    $('#pr-fork').fire('click');editor.undo();
    assert.equal(editor.shown,same.yaml,'the custom profile\'s earlier text is not brought back');
  }finally{delete globalThis.ProfileCodeEditor;}
});

test('Undo in a copy stops at the text the copy began with, whatever was edited and saved before it',async()=>{
  try{
    const {$,editor,saved}=await open([mine.key],[supplied,mine]);
    editor.press('Enter',13);editor.wait();
    $('#pr-save').fire('click');await settle();
    const copied=editor.shown;
    assert.notEqual(copied,mine.yaml,'the original was edited before it was copied');
    $('#pr-fork').fire('click');
    editor.press('Enter',13);editor.wait();
    assert.notEqual(editor.shown,copied,'the copy can be edited');
    editor.undo();editor.undo();
    assert.equal(editor.shown,copied);
    $('#pr-save').fire('click');await settle();
    assert.deepEqual(saved.at(-1),{edit_key:undefined,yaml:copied});
  }finally{delete globalThis.ProfileCodeEditor;}
});

test('when a new coloured editor cannot be made, the plain field takes the profile, with nothing of the one before',async()=>{
  try{
    const {$,editor,saved}=await open([supplied.key],[supplied,mine]);
    editor.create=()=>{throw Error('no editor');};
    $('#pr-library').value=mine.key;$('#pr-library').fire('change');await settle();
    const field=$('#pr-yaml');
    assert.deepEqual([field.hidden,field.value,field.readOnly,$('#pr-editor').hidden],[false,mine.yaml,false,true]);
    editor.undo();
    field.value=mine.yaml+'\n# mine';field.fire('input');
    $('#pr-save').fire('click');await settle();
    assert.deepEqual(saved,[{edit_key:mine.key,yaml:mine.yaml+'\n# mine'}]);
  }finally{delete globalThis.ProfileCodeEditor;}
});
