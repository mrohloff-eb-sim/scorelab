import test from 'node:test';
import assert from 'node:assert/strict';
import {StaffEditor} from '../web/notation.js';
import {changeStaffLines,systemsFromLayout,layoutSelection} from '../web/layout-edits.js';
import {buildPerformance} from '../web/music-edits.js';
import {barClefs,setStaffClef} from '../web/clefs.js';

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

// Each pair of lower bars belongs to one printed staff while retaining independent voice IDs.
const fourVoiceScore=()=>({
  ...piece(bar('one'),bar('two',{voice:2,startWith:'one'}),
    bar('three',{voice:3,startWith:'one',clef:'bass',tokens:['D3:q','C3:q','R:h'],
      chords:[{at:0,symbol:'Dm'}],lyrics:[{index:0,text:'Here'},{index:1,text:'comes a longer line of lyrics under the notes'}]}),
    bar('four',{voice:4,startWith:'one',clef:'bass',tokens:['D3:q','C3:q','R:h'],
      chords:[{at:0,symbol:'G7'}],lyrics:[{index:0,text:'Home'}]})),
  staffGroups:[[1],[2],[3,4]],voiceNames:{1:'Solo',2:'Violin',3:'Tenor',4:'Bass'}
});

test('four independent voices engrave on three staves with accessible names and a common start',t=>{
  const {editor,svg}=editorFor(t), score=fourVoiceScore();
  editor.render(score,{measureId:'three',index:0});
  const [one,two,three,four]=editor.layout;
  assert(one.baseline<two.baseline && two.baseline<three.baseline);
  assert.equal(three.baseline,four.baseline);
  assert.equal(nodes(svg,'data-clef','bass').length,1);
  assert.equal(nodes(svg,'data-staff-voices','3 4').length,5);
  assert.equal(nodes(svg,'data-voice-label').length,4);
  assert.match(nodes(svg,'data-voice-label','3')[0].attrs['aria-label'],/Tenor/);
  const start=nodes(svg,'data-shared-start','one')[0];
  assert.equal(Number(start.attrs.y1),one.baseline-40);
  assert.equal(Number(start.attrs.y2),four.baseline);
  assert.equal(three.stemUp,true);assert.equal(four.stemUp,false);
  assert(three.entries[2].y<four.entries[2].y);
  for (const fragment of [two,three,four]) assert.equal(fragment.anchors[0].x,one.anchors[0].x);
});

test('unison noteheads, chord symbols and underlay keep independent shared-staff owners',t=>{
  const {editor,svg}=editorFor(t), score=fourVoiceScore();
  editor.render(score,{measureId:'four',index:-1});
  const [,,three,four]=editor.layout;
  assert.notEqual(three.chordY,four.chordY);
  assert(four.lyricY>three.lyricY+16);
  assert.equal(nodes(svg,'data-lyric-index').length,3);
  assert(three.entries[1].lyric.lines.length>1);
  assert(three.lyricY>three.baseline && four.lyricY<=four.bottom);
  assert(three.entries[0].x<four.entries[0].x);
  editor.point=(x,y)=>({x,y});
  const hit=note=>editor.hitTest(note.x,note.y);
  assert.equal(hit(three.entries[0]).measureId,'three');
  assert.equal(hit(four.entries[0]).measureId,'four');
  editor.setMode('note');
  assert.equal(hit(three.entries[0]).measureId,'four');
  assert.equal(editor.hitTest(three.entries[0].x,three.chordY,'three').measureId,'three');
});

test('clef changes affect only a physical staff and follow it across a wrapped bar',t=>{
  const {editor,svg}=editorFor(t), score=fourVoiceScore();
  score.measures[0].systemBreaks=[8];
  setStaffClef(score,'four','treble');
  let clefs=barClefs(score);
  assert.equal(clefs.get('three'),'treble');assert.equal(clefs.get('four'),'treble');
  setStaffClef(score,'one','bass');clefs=barClefs(score);
  assert.equal(clefs.get('one'),'bass');assert.equal(clefs.get('two'),'treble');
  assert.equal(clefs.get('three'),'treble');assert.equal(clefs.get('four'),'treble');
  editor.render(score);
  assert.equal(editor.layout.filter(m=>m.id==='four').length,2);
  assert.equal(nodes(svg,'data-staff-voices','3 4').length,10);
  assert.equal(nodes(svg,'data-shared-start').length,1);
  assert.equal(nodes(svg,'data-lyric-index').length,3);
});

test('a shared staff prints cross-voice accidental cancellations and uses the same accidentals for entry',t=>{
  const {editor}=editorFor(t),score=fourVoiceScore();
  score.measures[2].tokens=['F#3:q','G3:q','R:h'];
  score.measures[3].tokens=['R:q','F3:q','F3:h'];
  editor.render(score);
  const lower=editor.byId.get('four'),natural=lower.entries[1],repeated=lower.entries[2];
  assert.equal(natural.showAccidental,true);assert.equal(repeated.showAccidental,false);
  assert.equal(editor.pitchAt(natural.y,lower,1),'F#3');
  assert.equal(editor.pitchAt(repeated.y,lower,2),'F3');
});

test('alto and tenor C clefs display and hit middle C on lines three and four',t=>{
  const {editor,svg}=editorFor(t),score=fourVoiceScore();
  score.fifths=3;
  for (const [clef,offset,bottom,signature] of [
    ['alto',20,'F#3',['F4','C4','G4']],['tenor',30,'D3',['F3','C4','G3']]
  ]) {
    setStaffClef(score,'three',clef);
    for (const bar of score.measures.slice(2)) bar.tokens[0]='C4:q';
    const activeClefs=barClefs(score);
    assert.equal(activeClefs.get('three'),clef);assert.equal(activeClefs.get('four'),clef);
    assert.equal(activeClefs.get('two'),'treble');
    editor.render(score);
    const bar=editor.byId.get('three');
    assert.equal(bar.entries[0].y,bar.baseline-offset);
    assert.equal(editor.pitchAt(bar.baseline-offset,bar,0),'C#4');
    assert.equal(editor.pitchAt(bar.baseline,bar,0),bottom);
    assert.equal(nodes(svg,'data-clef',clef).length,1);
    const header=nodes(svg,'data-clef',clef)[0].children[0];
    assert.equal(header.tag,'path');
    const glyphY=Number(header.attrs.transform.match(/translate\([^ ]+ ([^)]+)\)/)[1]);
    assert.equal(glyphY-20,bar.baseline-offset);
    assert.deepEqual(nodes(svg,'data-key-signature-pitch').slice(-3).map(n=>n.attrs['data-key-signature-pitch']),signature);
  }
});

test('an opening C clef and subsequent inline C-clef change preserve sounding pitches',t=>{
  const {editor,svg}=editorFor(t),score=piece(bar('a'),bar('b'));
  const before=buildPerformance(score);
  setStaffClef(score,'a','alto');setStaffClef(score,'b','tenor');
  assert.equal(score.clef,'alto');assert.equal(score.measures[1].clef,'tenor');
  editor.render(score);
  assert.equal(nodes(svg,'data-clef','alto').length,1);
  assert.equal(nodes(svg,'data-clef-change','tenor').length,1);
  assert.deepEqual(buildPerformance(score),before);
});

// A score's printed order has no bearing on the identity or timing of its bar groups.
test('arbitrary ordered rows keep their clefs, labels, shared start lines and musical voices',t=>{
  const {editor,svg}=editorFor(t),score=piece(bar('lead'),...['two','three','four','five'].map((id,i)=>
    bar(id,{voice:i+2,startWith:'lead',tokens:['D4:w']})));
  score.staffGroups=[[4,2],[1],[3,5]];
  score.voiceNames={1:'Lead',2:'Alto',3:'Tenor',4:'First',5:'Bass'};
  const performance=buildPerformance(score);
  setStaffClef(score,'two','alto');
  editor.render(score);
  assert.deepEqual(editor.layout.map(m=>m.voice),[4,2,1,3,5]);
  const [four,two,one,three,five]=editor.layout;
  assert.equal(four.baseline,two.baseline);assert.equal(three.baseline,five.baseline);
  assert(four.baseline<one.baseline && one.baseline<three.baseline);
  const start=nodes(svg,'data-shared-start','lead')[0];
  assert.equal(+start.attrs.y1,four.baseline-40);assert.equal(+start.attrs.y2,five.baseline);
  assert.equal(nodes(svg,'data-clef','alto').length,1);assert.equal(two.clef,'alto');
  assert.equal(nodes(svg,'data-voice-label','4')[0].attrs['aria-label'],'Select First (voice 4)');
  assert.deepEqual(buildPerformance(score),performance);
});

test('three independent unisons, rests and chord underlays keep distinct selectable positions',t=>{
  const {editor,svg}=editorFor(t,580);
  const score=piece(...[1,2,3].map(voice=>bar('v'+voice,{
    ...(voice===1 ? {} : {voice,startWith:'v1'}),
    tokens:['E4:e','E4:e','R:q','D4:h'],
    chords:[{at:0,symbol:'C'}],lyrics:[{index:0,text:'Text '+voice}],
  })));
  score.staffGroups=[[3,1,2]];
  const before=buildPerformance(score);
  editor.render(score,{measureId:'v2',index:-1});
  editor.point=(x,y)=>({x,y});
  for (const index of [0,1,2,3]) {
    const notes=editor.layout.map(voice=>voice.entries[index]);
    assert.equal(new Set(notes.map(note=>note.x+','+note.y)).size,3);
    for (const [layer,note] of notes.entries()) {
      const hit=editor.hitTest(note.x,note.y);
      assert.equal(hit.measureId,editor.layout[layer].id);
      assert.equal(hit.index,index);assert.equal(hit.at,note.at);
    }
  }
  assert(editor.layout[2].entries[0].x+12<editor.layout[0].entries[1].x);
  assert.deepEqual(editor.layout.map(m=>m.stemUp),[true,true,false]);
  assert.equal(new Set(editor.layout.map(m=>m.lyricY)).size,3);
  assert.equal(new Set(editor.layout.map(m=>m.chordY)).size,3);
  assert.equal(nodes(svg,'data-note-index').length,12);
  assert.deepEqual(buildPerformance(score),before);
});

test('sparse systems retain configured rows, clefs and stem directions without creating bars',t=>{
  const {editor,svg}=editorFor(t,950);
  const score=piece(bar('a'),bar('b',{voice:2,startWith:'a',clef:'bass'}),
    bar('c',{newSystem:true}),bar('d',{newSystem:true}),bar('e',{voice:4,startWith:'d'}));
  score.staffGroups=[[4,2],[1],[7]];
  const before=structuredClone(score);
  editor.render(score);
  assert.deepEqual(editor.layout.map(m=>m.id),['b','a','c','e','d']);
  assert.equal(editor.byId.get('b').stemUp,false);assert.equal(editor.byId.get('e').stemUp,true);
  assert.equal(nodes(svg,'data-staff-voices','4 2').length,15);
  assert.equal(nodes(svg,'data-staff-voices','7').length,15);
  assert.equal(nodes(svg,'data-clef','bass').length,2);
  assert.equal(nodes(svg,'data-silent-voice','4').length,1);
  assert.equal(nodes(svg,'data-silent-voice','7').length,3);
  assert(nodes(svg,'data-voice-label','7').every(label=>!label.attrs.role && label.attrs['aria-label'].includes('no bar')));
  assert.deepEqual(score,before);
  delete score.measures[3].newSystem;
  editor.render(score);
  assert.equal(nodes(svg,'data-clef-change','treble').length,1);
});
