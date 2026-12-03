import assert from 'node:assert/strict';
import test from 'node:test';
import {buildPerformance, playbackTimeline, spanProblem} from '../web/music-edits.js';

// Bars share the same sixteenth-note clock as the editor's chord position field.
const bar = (id, tokens, options={}) => ({id, tokens, ...options});
const mark = (at, symbol) => ({at, symbol});
const chord = (start, ticks, ...symbols) => ({start, ticks, symbols});
const score = (...measures) => ({beats:4, beat_type:4, measures});

test('a line cut keeps a tied note and its chord sounding without a new attack', () => {
  const one = score(bar('a', ['G4:q', 'G4:q', 'A4:h'], {chords:[mark(0,'C'),mark(12,'F/A')]}));
  one.spans = [{kind:'tie', start:{measureId:'a',index:0}, end:{measureId:'a',index:1}}];
  const before = buildPerformance(one);
  one.measures[0].systemBreaks = [4,8];
  one.measures[0].openEnd = true;
  assert.deepEqual(buildPerformance(one), before);
  assert.equal(before.duration,16);
  assert.deepEqual(before.melody, [{pitch:'G4',ticks:8,start:0,voice:1}, {pitch:'A4',ticks:8,start:8,voice:1}]);
  assert.deepEqual(before.harmony, [chord(0,12,'C'),chord(12,4,'F/A')]);
});

test('partial groups at an open end continue on the exact next tick for every voice', () => {
  const piece = score(
    bar('a',['C5:q','D5:q'],{openEnd:true,systemBreaks:[4],chords:[mark(0,'Cmaj7')]}),
    bar('lower',['E4:h'],{voice:2,startWith:'a',chords:[mark(0,'Cmaj7')]}),
    bar('b',['D5:q','F5:q'],{newSystem:true,chords:[mark(4,'G7/B')]}),
    bar('next',['R:q'])
  );
  piece.spans = [{kind:'tie',start:{measureId:'a',index:1},end:{measureId:'b',index:0}}];
  const plan = buildPerformance(piece);
  assert.deepEqual(plan.melody.map(e=>[e.pitch,e.start,e.ticks]),[
    ['C5',0,4],['E4',0,8],['D5',4,8],['F5',12,4],['R',16,4],
  ]);
  assert.deepEqual(plan.harmony, [chord(0,12,'Cmaj7'),chord(12,8,'G7/B')]);
  assert.deepEqual(playbackTimeline(piece), plan.melody);
});

test('a chord-only continuation uses the remaining meter and chord-only scores can play', () => {
  const piece = score(bar('open',['F4:h'],{openEnd:true}),bar('end',[],{chords:[mark(0,'F')]}),bar('next',['E4:q']));
  piece.beats = 3;
  const plan = buildPerformance(piece);
  assert.deepEqual(plan.harmony,[chord(8,8,'F')]);
  assert.equal(plan.melody[1].start,12);
  const chart = {beats:6,beat_type:8,measures:[bar('a',[],{chords:[mark(0,'Dm7'),mark(6,'G7')]})]};
  assert.deepEqual(buildPerformance(chart),{
    melody:[], harmony:[chord(0,6,'Dm7'),chord(6,6,'G7')],duration:12,
  });
});

test('a written mark beyond the melody receives time; an unfinished final bar adds at most one beat', () => {
  const last = bar('a',['C4:q'],{chords:[mark(4,'Am')]});
  const piece = score(last);
  assert.deepEqual(buildPerformance(piece).harmony,[chord(4,12,'Am')]);
  last.openEnd = true;
  assert.deepEqual(buildPerformance(piece).harmony,[chord(4,4,'Am')]);
  last.chords = [mark(15,'E7')];
  assert.deepEqual(buildPerformance(piece).harmony,[chord(15,1,'E7')]);
  const blank = score(bar('empty',[],{openEnd:true,systemBreaks:[8]}));
  assert.deepEqual(buildPerformance(blank),{melody:[],harmony:[],duration:0});
});

test('open chord-only fragments sound their changes before continuing in the same meter', () => {
  const chart = score(bar('open',[],{openEnd:true,chords:[mark(0,'C')]}),bar('end',[],{chords:[mark(0,'G')]}));
  assert.deepEqual(buildPerformance(chart),{
    melody:[], harmony:[chord(0,4,'C'),chord(4,12,'G')], duration:16,
  });
  // One sixteenth before the downbeat, the last open chord lasts just that sixteenth.
  chart.measures.unshift(bar('pickup',['R:h','R:q'],{openEnd:true}));
  chart.measures[1].chords = [mark(3,'C')];
  assert.deepEqual(buildPerformance(chart).harmony,[chord(15,1,'C'),chord(16,16,'G')]);
});

test('a new fragment can correct a late harmony mark without replacing parallel staff markings', () => {
  const piece = score(
    bar('upper',['C4:q'],{openEnd:true,chords:[mark(0,'C'),mark(4,'C7'),mark(10,'D7')]}),
    bar('lower',['R:q'],{voice:2,startWith:'upper',chords:[mark(4,'Em')]}),
    bar('continuation',['D4:q'],{chords:[mark(0,'F')]}),
    bar('continuation-lower',['R:q'],{voice:2,startWith:'continuation'})
  );
  const plan = buildPerformance(piece);
  assert.deepEqual(plan.harmony,[chord(0,4,'C'),chord(4,4,'F','Em')]);
  assert.equal(plan.duration,8);
});

test('the same harmony on parallel staves sounds once, and an explicitly repeated symbol reattacks', () => {
  const piece = score(
    bar('lead',['R:h'],{chords:[mark(0,'Dm'),mark(4,'Dm')]}),
    bar('lower',['R:h'],{voice:3,startWith:'lead',chords:[mark(0,'Dm'),mark(4,'F/A')]})
  );
  assert.deepEqual(buildPerformance(piece).harmony,[chord(0,4,'Dm'),chord(4,4,'Dm','F/A')]);
});

test('late marks can insert audible time in playback without modifying saved notes or markings', () => {
  const piece = score(bar('a',['D4:q'],{chords:[mark(8,'A7')]}),bar('b',['D4:q']));
  const tie = {kind:'tie',start:{measureId:'a',index:0},end:{measureId:'b',index:0}};
  assert.equal(spanProblem(piece,tie),null);
  piece.spans = [tie];
  const original = structuredClone(piece);
  const plan = buildPerformance(piece);
  assert.deepEqual(plan.melody.map(e=>[e.start,e.ticks]),[[0,4],[16,4]]);
  assert.deepEqual(plan.harmony,[chord(8,12,'A7')]);
  assert.deepEqual(piece,original);
});
