import test from 'node:test';
import assert from 'node:assert/strict';
import {StaffEditor} from '../web/notation.js';
import {changeStaffLines,systemsFromLayout,layoutSelection} from '../web/layout-edits.js';
import {buildPerformance} from '../web/music-edits.js';

// Exercise the real engraving and pagination entry point with a minimal SVG DOM.
class Node {
  constructor(tag) {this.tag=tag;this.children=[];this.attrs={};this.style={};this.dataset={};}
  setAttribute(name,value) {this.attrs[name]=String(value);}
  appendChild(node) {node.parentElement=this;this.children.push(node);return node;}
  replaceChildren() {this.children=[];}
  addEventListener() {}
}
function editorFor(t,width=700) {
  const previous={document:globalThis.document,ResizeObserver:globalThis.ResizeObserver,getComputedStyle:globalThis.getComputedStyle};
  globalThis.document={createElementNS:(_,tag)=>new Node(tag)};
  globalThis.ResizeObserver=class {observe(){}};
  globalThis.getComputedStyle=()=>({paddingLeft:'0',paddingRight:'0'});
  t.after(()=>Object.assign(globalThis,previous));
  const host=new Node('div');host.clientWidth=width;
  const svg=host.appendChild(new Node('svg'));
  return {editor:new StaffEditor(svg,{}),svg};
}
function nodes(node,key,value) {
  return [node,...node.children.flatMap(child=>nodes(child,key,value))].filter(node=>key in node.attrs && (value===undefined || node.attrs[key]===value));
}
const bar=(id,extra={})=>({id,tokens:['C4:q','D4:q','E4:q','F4:q'],...extra});
const piece=(...measures)=>({beats:4,beat_type:4,fifths:0,measures});
const ids=editor=>systemsFromLayout(editor.layout).map(row=>row.map(column=>column.id));

test('a bass clef change is inline and affects note positions and entry pitches',t=>{
  const {editor,svg}=editorFor(t);
  const score=piece(bar('a'),bar('b',{clef:'bass',tokens:['G2:w']}));
  editor.render(score);
  assert.deepEqual(ids(editor),[['a','b']]);
  assert.equal(nodes(svg,'data-clef-change','bass').length,1);
  const bass=editor.layout.find(fragment=>fragment.id==='b');
  assert.equal(bass.entries[0].y,bass.baseline);
  assert.equal(editor.pitchAt(bass.baseline,bass,0),'G2');
  assert.equal(editor.pitchAt(bass.baseline-15,bass,0),'C3');
});

test('clefs at a new staff line show the current clef without an extra inline sign',t=>{
  const {editor,svg}=editorFor(t);
  const score=piece(bar('a'),bar('b',{clef:'bass',newSystem:true}));
  editor.render(score);
  assert.deepEqual(ids(editor),[['a'],['b']]);
  assert.equal(nodes(svg,'data-clef','bass').length,1);
  assert.equal(nodes(svg,'data-clef-change').length,0);
});

test('bar up and down operate on automatic wraps, keeping every bar in order',t=>{
  const {editor}=editorFor(t,400);
  const score=piece(...Array.from({length:6},(_,i)=>bar('b'+i)));
  editor.render(score);
  const original=ids(editor), timeline=buildPerformance(score);
  assert(original.length>=3);
  const selected={measureId:original[1][0],index:0};
  assert(changeStaffLines(score,editor.layout,selected,'up'));
  editor.render(score,selected);
  const afterUp=ids(editor);
  assert.deepEqual(afterUp[0],[...original[0],original[1][0]]);
  assert.deepEqual(afterUp.flat(),original.flat());
  assert.deepEqual(buildPerformance(score),timeline);
  assert(changeStaffLines(score,editor.layout,selected,'down'));
  editor.render(score,selected);
  assert.deepEqual(ids(editor),original);
  assert.deepEqual(buildPerformance(score),timeline);
});

test('joining a whole line persists past automatic wrapping and preserves open-bar timing',t=>{
  const {editor}=editorFor(t,400);
  const score=piece(bar('a',{openEnd:true,tokens:['C4:q'],chords:[{at:0,symbol:'C'}]}),bar('b'),bar('c'));
  editor.render(score);
  const before=ids(editor), timeline=buildPerformance(score);
  const selection={measureId:before[1][0],index:0};
  assert(changeStaffLines(score,editor.layout,selection,'join'));
  editor.render(score,selection);
  assert.deepEqual(ids(editor)[0],[...before[0],...before[1]]);
  assert.equal(score.measures[0].openEnd,true);
  assert.deepEqual(buildPerformance(score),timeline);
  const clone=structuredClone(score);
  editor.render(clone,selection);
  assert.deepEqual(ids(editor)[0],[...before[0],...before[1]]);
});

test('joining bar continuations removes their visual cut for every linked voice',t=>{
  const {editor}=editorFor(t,700);
  const score=piece(bar('a',{systemBreaks:[8]}),bar('lower',{startWith:'a',voice:2}));
  editor.render(score);
  const before=buildPerformance(score);
  const selection={measureId:'lower',index:2};
  assert.equal(layoutSelection(editor.layout,selection).row,1);
  assert(changeStaffLines(score,editor.layout,selection,'join'));
  editor.render(score,selection);
  assert.deepEqual(ids(editor),[['a']]);
  assert.equal(score.measures[0].systemBreaks,undefined);
  assert.equal(new Set(editor.layout.map(fragment=>fragment.rowIndex)).size,1);
  assert.deepEqual(buildPerformance(score),before);
});

test('moving down at a selected middle bar shifts its suffix and supports undo snapshots',t=>{
  const {editor}=editorFor(t,1100);
  const score=piece(bar('a'),bar('b'),bar('c'));
  editor.render(score);
  const original=structuredClone(score);
  assert(changeStaffLines(score,editor.layout,{measureId:'b',index:0},'down'));
  editor.render(score);
  assert.deepEqual(ids(editor),[['a'],['b','c']]);
  assert.equal(score.measures[1].newSystem,true);
  assert.equal(score.measures[2].joinPrevious,true);
  editor.render(original);
  assert.deepEqual(ids(editor),[['a','b','c']]);
});
