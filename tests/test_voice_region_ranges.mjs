import test from 'node:test';
import assert from 'node:assert/strict';
import {applySnippet, describeRange, matchPassages, sourceBarIndex} from '../web/region-ranges.js';

const makeScore = () => ({measures:[
  {id:'p1',tokens:['C4:q']}, {id:'v1',voice:2,startWith:'p1',tokens:['F4:q']},
  {id:'p2',tokens:['D4:q']}, {id:'v2',voice:2,startWith:'p2',tokens:['G4:q']}
]});
const whole = measure_id => ({measure_id,start:0,end:4});

test('closing-barline defaults follow the shared group ending, including an empty continuation', () => {
  const score=makeScore(), primary=score.measures[0];
  primary.tokens=['C4:h'];
  // Both voices finish at the same barline although the secondary voice ends its notes early.
  assert.equal(sourceBarIndex(score).get('v1').closingTick,8);
  primary.openEnd=true;
  assert.equal(sourceBarIndex(score).get('p1').closingTick,null);
  delete primary.openEnd;
  primary.systemBreaks=[8];
  assert.equal(sourceBarIndex(score).get('v1').closingTick,null);
});

test('both voices use the same bar number and scan suggestions follow their separate melodies',()=>{
  const score = makeScore();
  assert.equal(describeRange(score,whole('v2')),'Bar 2 · Voice 2');
  const match=matchPassages(score,['F4:q','|','G4:q']);
  assert.deepEqual(match.passages[0].map(r=>r.measure_id),['v1','v2']);
  assert.equal(matchPassages(score,['F4:q','|','D4:q']).count,0);
  assert.equal(matchPassages(score,['C4:q','|','D4:q']).count,1);
  // A repeated phrase at the same musical instant in different voices is genuinely ambiguous.
  score.measures[0].tokens=['F4:q'];
  assert.equal(matchPassages(score,['F4:q']).count,2);
});

test('implicit silence divides phrases and a scan cannot edit other voices by accident',()=>{
  const score=makeScore(), ranges=[whole('v1'),whole('v2')], fill=['B4:q','|','C4:q'];
  assert.throws(()=>applySnippet(score,[whole('p1'),whole('v1')],fill),/one voice/);
  score.measures[0].tokens=['C4:h'];
  assert.equal(matchPassages(score,['F4:q','|','G4:q']).count,0);
  assert.throws(()=>applySnippet(score,ranges,fill),/continuous/);
  assert.deepEqual(score.measures[1].tokens,['F4:q']);
  score.measures[0].tokens=['C4:q'];
  applySnippet(score,ranges,fill);
  assert.deepEqual(score.measures.map(bar=>bar.tokens),[['C4:q'],['B4:q'],['D4:q'],['C4:q']]);
  score.measures.splice(2,0,{id:'middle',tokens:['A4:q']});
  assert.equal(matchPassages(score,fill).count,0);
});
