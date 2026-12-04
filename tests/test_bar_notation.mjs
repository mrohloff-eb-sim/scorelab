import test from 'node:test';
import assert from 'node:assert/strict';
import {buildPerformance, toggleEventDot} from '../web/music-edits.js';
import {boundaries, applyScan} from '../web/region-ranges.js';
import {restsUntilFragment} from '../web/line-ends.js';
import {voiceGroups} from '../web/voices.js';

const bar = (id, tokens, marks = {}) => ({id, tokens, ...marks});
const score = (...measures) => ({beats:4, beat_type:4, measures});
const tie = (a, b) => ({kind:'tie', start:{measureId:a, index:0}, end:{measureId:b, index:0}});

test('a dot lasts half as long again, consuming available silence in a full bar', () => {
  const music = score(bar('a', ['C4:h', 'R:h']));
  toggleEventDot(music, 'a', 0);
  assert.deepEqual(music.measures[0].tokens, ['C4:h.', 'R:q']);
  assert.equal(buildPerformance(music).melody[0].ticks, 12);
  toggleEventDot(music, 'a', 0);
  assert.deepEqual(music.measures[0].tokens, ['C4:h', 'R:h']);
  music.measures[0].tokens = ['C4:h', 'A4:h'];
  assert.throws(() => toggleEventDot(music, 'a', 0), /exceeds/);
  assert.deepEqual(music.measures[0].tokens, ['C4:h', 'A4:h']);
  music.measures[0].tokens = ['C4:s.', 'F4:e.', 'G4:q.'];
  assert.deepEqual(boundaries(music.measures[0]), [0, 1.5, 4.5, 10.5]);
  assert.deepEqual(restsUntilFragment({systemBreaks:[2]}, 1.5, 2), ['R:t']);
});

test('repeats restore harmony and reattack ties only where the written sequence jumps', () => {
  const music = score(bar('a',['C4:q'],{chords:[{at:0,symbol:'C'}]}),
    bar('b',['C4:q.'],{meter:{beats:3,beat_type:4},repeatStart:true}),
    bar('c',['G4:e'],{chords:[{at:0,symbol:'G'}],repeatEnd:true}), bar('d',['G4:q']));
  music.spans = [tie('a','b'),tie('c','d')];
  const original = structuredClone(music);
  const result = buildPerformance(music);
  assert.deepEqual(result.melody.map(e=>[e.pitch,e.start,e.ticks]), [
    ['C4',0,10], ['G4',10,2], ['C4',12,6], ['G4',18,6]
  ]);
  assert.deepEqual(result.harmony.map(e=>[e.symbols,e.start,e.ticks]), [
    [['C'],0,10], [['G'],10,2], [['C'],12,6], [['G'],18,6]
  ]);
  assert.equal(result.duration,24);
  assert.deepEqual(music,original);
});

test('single-bar, implicit and nested repeats visit all written voices in order', () => {
  const music = score(bar('a',['C4:q'],{repeatEnd:true}),
    bar('b',['D4:q'],{repeatStart:true}),
    bar('c',['E4:q'],{repeatStart:true,repeatEnd:true}),
    bar('v',['B3:h'],{startWith:'c',voice:2}), bar('d',['F4:q'],{repeatEnd:true}));
  const {melody} = buildPerformance(music);
  assert.deepEqual(melody.filter(e=>e.voice===1).map(e=>e.pitch),
    ['C4','C4','D4','E4','E4','F4','D4','E4','E4','F4']);
  assert.deepEqual(melody.filter(e=>e.voice===2).map(e=>e.start), [12,20,36,44]);
});

test('per-bar meter sets the chord playback clock and guards scan application', () => {
  const music = score(bar('a',['C4:q']), bar('b',[],{meter:{beats:3,beat_type:8},chords:[{at:4,symbol:'F'}]}),
    bar('c',[]), bar('v',[],{voice:2,startWith:'c'}));
  assert.deepEqual(voiceGroups(music).map(g=>g.capacity), [16,6,6]);
  assert.equal(buildPerformance(music).duration,10);
  const result={bar_ticks:6,meters:[{beats:3,beat_type:8}],bars:[{tokens:['G4:q','R:e'],tie_in:[],barline:true}]};
  applyScan(music,'c',result);
  assert.deepEqual(music.measures[2].tokens,['G4:q','R:e']);
  assert.throws(()=>applyScan(music,'a',result),/meter changed/);
});
