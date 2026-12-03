import test from 'node:test';
import assert from 'node:assert/strict';
import {applySnippet, boundaries, covers, describeRange, matchPassages, orderedRanges, wholeBar} from '../web/region-ranges.js';

// Two photographed lines can point into one unequal-duration logical bar.
function fixture() {
  return {measures:[{id:'one',tokens:['D4:q','E4:e','F4:e','G4:h']}, {id:'two',tokens:['A4:q','B4:q']}]};
}
const range = (measure_id, start, end) => ({measure_id,start,end});

test('range labels and note selection follow event boundaries, including a split bar', () => {
  const score=fixture(), bar=score.measures[0], left=range('one',0,6), right=range('one',6,16);
  assert.deepEqual(boundaries(bar),[0,4,6,8,16]);
  assert.deepEqual(wholeBar(bar),range('one',0,16));
  assert.equal(describeRange(score,left),'Bar 1 · events 1–2');
  assert.equal(covers(left,bar,2),false);assert.equal(covers(right,bar,2),true);
  assert.equal(covers(left,bar,-1),true);assert.equal(covers(right,bar,-1),true);
});

test('scan suggestion replaces only the mapped passage, including a cross-bar passage', () => {
  const score=fixture();
  applySnippet(score,[range('one',8,16),range('two',0,4)],['C4:q','D4:q','|','G4:e','A4:e']);
  assert.deepEqual(score.measures[0].tokens,['D4:q','E4:e','F4:e','C4:q','D4:q']);
  assert.deepEqual(score.measures[1].tokens,['G4:e','A4:e','B4:q']);
});

test('a duration mismatch rejects the entire suggestion before any bar is changed', () => {
  const score=fixture(), before=structuredClone(score);
  assert.throws(()=>applySnippet(score,[range('one',8,16),range('two',0,4)],['D4:h','E4:h']),/does not fit/);
  assert.deepEqual(score,before);
});

test('sort separate ranges into reading order and reject duplicate targets inside a crop', () => {
  const score=fixture(), a=range('one',0,4), b=range('one',6,8), c=range('two',0,4);
  assert.deepEqual(orderedRanges(score,[c,b,a]),[a,b,c]);
  assert.throws(()=>orderedRanges(score,[a,range('one',0,6)]),/overlap/);
});

test('CTC suffix and prefix matches assign split bars without inferred closing barlines', () => {
  const score=fixture();
  assert.deepEqual(matchPassages(score,['D4:q','E4:e']).passages,[[{...range('one',0,6),barline:false}]]);
  assert.deepEqual(matchPassages(score,['G4:h']).passages,[[{...range('one',8,16),barline:false}]]);
  assert.deepEqual(matchPassages(score,['G4:h','|']).passages,[[{...range('one',8,16),barline:true}]]);
  assert.equal(matchPassages(score,['D4:q','|']).count,0);
});

test('cross-bar recognition respects reported internal boundaries and excludes empty bars', () => {
  const score=fixture();
  assert.deepEqual(matchPassages(score,['F4:e','G4:h','|','A4:q']).passages,[
    [{...range('one',6,16),barline:true},{...range('two',0,4),barline:false}]
  ]);
  assert.equal(matchPassages(score,['G4:h','A4:q']).count,0);
  score.measures.splice(1,0,{id:'empty',tokens:[]});
  assert.equal(matchPassages(score,['G4:h','|','A4:q']).count,0);
});

test('repeated overlapping motifs report every occurrence but bound the presented options', () => {
  const score={measures:[{id:'one',tokens:Array(6).fill('D4:e')}]};
  const result=matchPassages(score,['D4:e','D4:e'],2);
  assert.equal(result.count,5);
  assert.deepEqual(result.passages,[[{...range('one',0,4),barline:false}],[{...range('one',2,6),barline:false}]]);
  for(const tokens of [['|'],['D4:e','|','|'],['R:w'],['B#5:q']])assert.equal(matchPassages(score,tokens).count,0);
});
