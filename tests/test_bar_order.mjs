import test from 'node:test';
import assert from 'node:assert/strict';
import {moveBar, moveVoiceBar} from '../web/bar-order.js';
import {barClefs} from '../web/clefs.js';
import {buildPerformance} from '../web/music-edits.js';
import {voiceGroups} from '../web/voices.js';

const bar = (id, tokens = ['C4:q'], markings = {}) => ({id, tokens, ...markings});
const lane = (id, voice, anchor, tokens = ['D4:q'], markings = {}) => bar(id, tokens, {voice, startWith:anchor, ...markings});
const scoreOf = (...measures) => ({title:'Quartet', fifths:0, beats:4, beat_type:4, measures});
const groupIds = score => voiceGroups(score).map(group => group.bars.map(bar => bar.id));
const span = (kind, first, last) => ({kind, start:{measureId:first,index:0}, end:{measureId:last,index:0}});

test('moving an entire bar from a linked staff preserves its sources, music and fragment IDs', () => {
  const first = bar('a', ['C4:q', 'C4:q'], {openEnd:true, systemBreaks:[4], repeatStart:true});
  // Both voices have an event boundary at the continuation after the first beat.
  const lower = lane('a2', 2, 'a', ['A3:q','R:q'], {lyrics:[{index:0,text:'night'}], chords:[{at:0,symbol:'Am'}]});
  const score = scoreOf(first, lower, bar('b', ['G4:q'], {newSystem:true, repeatEnd:true}), bar('c', [], {joinPrevious:true}));
  score.spans = [{kind:'tie', start:{measureId:'a',index:0}, end:{measureId:'a',index:1}}];
  const original = structuredClone(score);
  assert.equal(moveBar(score, 'a2', 1), 'a2');
  assert.deepEqual(groupIds(score), [['b'], ['a','a2'], ['c']]);
  assert.equal(score.measures[0].newSystem, undefined);
  assert.equal(first.newSystem, true);
  assert.equal(first.openEnd, true);
  assert.deepEqual(first.systemBreaks, [4]);
  assert.equal(first.repeatStart, true);
  assert.equal(score.measures[0].repeatEnd, true);
  assert.equal(score.measures.at(-1).joinPrevious, true);
  assert.deepEqual(lower, original.measures[1]);
  assert.deepEqual(score.spans, original.spans);
  assert.equal(moveBar(score, 'a2', -1), 'a2');
  assert.deepEqual(score, original);
});

test('opening and downstream meters and clefs retain their effective values for every lane', () => {
  const meter = {beats:3,beat_type:8};
  const score = scoreOf(bar('a', ['R:w']), lane('a2',2,'a',[],{clef:'bass'}),
    bar('b',['G4:q'],{meter,clef:'tenor'}), lane('b2',2,'b',[],{clef:'alto'}),
    bar('c'), lane('c2',2,'c'), bar('d',['F4:q'],{meter}), lane('d3',3,'d'));
  const clefs = barClefs(score);
  const first = structuredClone(voiceGroups(score).map(group => group.meter));
  moveBar(score,'b',-1);
  assert.deepEqual([score.beats,score.beat_type], [3,8]);
  assert.equal(score.clef, 'tenor');
  assert.deepEqual(voiceGroups(score).map(group => group.meter), [first[1],first[0],...first.slice(2)]);
  assert.deepEqual(barClefs(score), clefs);
  assert.deepEqual(score.measures.find(bar => bar.id === 'd').meter, meter);
  const plan = buildPerformance(score);
  assert.equal(plan.melody.find(event => event.pitch === 'G4').start, 0);
});

test('entire-bar moves refuse boundary, invalid selections, reversed slurs and separated ties atomically', () => {
  for (const [kind, selected] of [['slur','a'], ['tie','c']]) {
    const score = scoreOf(bar('a'),bar('b'),bar('c'));
    score.spans = [span(kind,'a','b')];
    const snapshot = structuredClone(score);
    assert.throws(() => moveBar(score, selected, selected === 'a' ? 1 : -1), new RegExp(kind));
    assert.equal(moveBar(score,'a',-1), false);
    assert.equal(moveBar(score,'c',1), false);
    assert.throws(() => moveBar(score,'missing',1), /no longer/);
    assert.throws(() => moveBar(score,'a',0), /left or right/);
    assert.deepEqual(score,snapshot);
  }
});

test('a range of four bars shifts one voice one position and back without overwriting its neighbor', () => {
  const pitches = ['F3:q','G3:q','A3:q','B3:q','C4:q'];
  const score = scoreOf(...['a','b','c','d','e'].flatMap((anchor, i) => [
    bar(anchor), lane(anchor+'2',2,anchor), lane(anchor+'3',3,anchor,[pitches[i]]),
    lane(anchor+'4',4,anchor)
  ]));
  score.staffGroups = [[1],[2],[3,4]];
  score.measures.find(bar => bar.id === 'a3').lyrics = [{index:0,text:'Sing'}];
  score.spans = [span('slur','a3','d3')];
  const original = structuredClone(score);
  assert.equal(moveVoiceBar(score,'a3',1,4),'a3');
  assert.deepEqual(groupIds(score).map(bars => bars[2]), ['e3','a3','b3','c3','d3']);
  const moved = score.measures.find(bar => bar.id === 'a3');
  assert.equal(moved.startWith,'b');
  assert.deepEqual(moved.lyrics,[{index:0,text:'Sing'}]);
  assert.deepEqual(score.measures.filter(bar => bar.voice !== 3),original.measures.filter(bar => bar.voice !== 3));
  assert.deepEqual(score.spans,original.spans);
  assert.equal(moveVoiceBar(score,'a3',-1,4),'a3');
  assert.deepEqual(score,original);
});

test('voice 1 keeps its music IDs, while repeats, meter, clefs and linked staffs keep their places', () => {
  const score = scoreOf(bar('a',['E4:q'],{openEnd:true, systemBreaks:[4]}),lane('a3',3,'a',['A3:q']),
    bar('b',['F3:q'], {meter:{beats:3,beat_type:4}, repeatEnd:true, newSystem:true, clef:'bass'}),lane('b3',3,'b',[]));
  const original = structuredClone(score);
  assert.equal(moveVoiceBar(score,'b',-1),'b');
  assert.deepEqual(groupIds(score),[['b','a3'],['a','b3']]);
  const [b,a3,a,b3] = score.measures;
  assert.deepEqual(b.tokens,['F3:q']);
  assert.equal(b.openEnd,true);
  assert.deepEqual(b.systemBreaks,[4]);
  assert.equal(b.repeatEnd,undefined);
  assert.deepEqual(a.tokens,['E4:q']);
  assert.deepEqual(a.meter,{beats:3,beat_type:4});
  assert.equal(a.clef,'bass');
  assert.equal(a.newSystem,true);
  assert.equal(a.repeatEnd,true);
  assert.deepEqual(a3,{...original.measures[1],startWith:'b'});
  assert.deepEqual(b3,{...original.measures[3],startWith:'a'});
  assert.equal(moveVoiceBar(score,'b',1),'b');
  assert.deepEqual(score,original);
});

test('a sparse shared staff receives an editable empty lane and safe clefs when a voice moves', () => {
  const score = scoreOf(bar('a'),lane('a3',3,'a',[],{clef:'bass'}),lane('a4',4,'a',['F3:q'],{clef:'bass'}),
    bar('b'),lane('b3',3,'b',[],{clef:'tenor'}),bar('c'),lane('c4',4,'c',['C3:q']));
  score.staffGroups = [[1],[3,4]];
  const original = structuredClone(score);
  moveVoiceBar(score,'a4',1);
  const [first,second] = voiceGroups(score);
  const blank = first.bars.at(-1);
  assert.deepEqual(blank.tokens,[]);
  assert.equal(blank.voice,4);
  assert.equal(blank.startWith,'a');
  assert(!original.measures.some(bar => bar.id === blank.id));
  assert.equal(second.bars.at(-1).id,'a4');
  const clefs = barClefs(score);
  assert.equal(clefs.get('a4'),'tenor');
  assert.equal(clefs.get(blank.id),'bass');
  assert.equal(clefs.get('c4'),'bass');
});

test('a returning voice inherits the last clef of a shared staff missing from the destination', () => {
  const score = scoreOf(bar('a'),lane('a4',4,'a',[],{clef:'bass'}),bar('b'),
    bar('c'),lane('c3',3,'c',['C3:q'],{clef:'bass'}));
  score.staffGroups = [[1],[3,4]];
  moveVoiceBar(score,'c3',-1);
  assert.equal(voiceGroups(score)[1].bars.at(-1).id,'c3');
  assert.equal(barClefs(score).get('c3'),'bass');
});

test('advancing the first entrance of an independent bass voice keeps its written clef', () => {
  const score = scoreOf(bar('a'),bar('b'),lane('bass',4,'b',['G2:q'],{clef:'bass'}));
  moveVoiceBar(score,'bass',-1);
  assert.equal(voiceGroups(score)[0].bars.at(-1).id,'bass');
  assert.equal(barClefs(score).get('bass'),'bass');
});

test('voice moves protect both destination meters, chord positions, splits, ties and simultaneous tempos', () => {
  const fixture = () => scoreOf(bar('a'),lane('a2',2,'a'),bar('b'),lane('b2',2,'b'));
  const cases = [
    [score => {score.measures[2].meter={beats:1,beat_type:4};score.measures[1].tokens=['D4:h'];},/time signature/],
    [score => {score.beats=1;score.measures[2].meter={beats:4,beat_type:4};score.measures[3].chords=[{at:12,symbol:'Am'}];},/time signature/],
    [score => {score.measures[2].systemBreaks=[4];score.measures[1].tokens=['D4:h'];},/line break/],
    [score => {score.spans=[span('tie','a2','b2')];},/tie/],
    [score => {score.measures[2].tempos=[{index:0,bpm:120}];score.measures[1].tempos=[{index:0,bpm:80}];},/same tempo/],
  ];
  for (const [setup, problem] of cases) {
    const score = fixture();
    setup(score);
    const original = structuredClone(score);
    assert.throws(() => moveVoiceBar(score,'a2',1),problem);
    assert.deepEqual(score,original);
  }
  const score = fixture(), original = structuredClone(score);
  assert.equal(moveVoiceBar(score,'b2',1),false);
  assert.equal(moveVoiceBar(score,'a2',-1),false);
  assert.equal(moveVoiceBar(score,'a2',1,2),false);
  assert.throws(() => moveVoiceBar(score,'a2',1,0),/number of bars/);
  assert.throws(() => moveVoiceBar(score,'missing',1),/no longer/);
  assert.deepEqual(score,original);
});
