import test from 'node:test';
import assert from 'node:assert/strict';
import {buildPerformance, spliceTokens, moveToken} from '../web/music-edits.js';
import {performanceClock} from '../web/expression.js';
import {boundaries} from '../web/region-ranges.js';

const fixture = () => ({beats:4,beat_type:4,measures:[
  {id:'a',tokens:['C4:e','D4:e','E4:e','F4:q'],tuplets:[{start:0,end:2,actual:3,normal:2}],
   fermatas:[{index:2,hold:2}],tempos:[{index:0,bpm:60},{index:3,bpm:120}]},
  {id:'b',tokens:['C3:h'],voice:2,startWith:'a'}
]});
const near = (a,b) => assert(Math.abs(a-b)<1e-9, `${a} differs from ${b}`);

test('triplets share one clock with the other voice, tempo changes and fermata', () => {
  const score = fixture(), plan = buildPerformance(score);
  near(plan.duration,8);
  const notes = plan.melody.filter(event=>event.voice===1);
  near(notes[3].start,4);
  near(notes[0].ticks,4/3);
  const clock = performanceClock(plan);
  near(clock(4),4/3);
  near(clock(8),11/6);
  near(clock(plan.melody.find(event=>event.voice===2).ticks),11/6);
  assert.deepEqual(boundaries(score.measures[0]),[0,1.333333333333,2.666666666667,4,8]);
});

test('repeat playback restores tempo and repeats its holds', () => {
  const score = fixture();
  Object.assign(score.measures[0],{repeatStart:true,repeatEnd:true});
  const plan=buildPerformance(score), clock=performanceClock(plan);
  near(plan.duration,16);
  assert.equal(plan.holds.length,2);
  near(clock(16),11/3);
  assert(plan.tempos.some(mark=>Math.abs(mark.start-8)<1e-9 && mark.bpm===60));
});

test('insertion, note movement and deletion preserve or remove attached marks', () => {
  const score=fixture();
  spliceTokens(score,'a',0,0,'R:e');
  assert.equal(score.measures[0].fermatas[0].index,3);
  assert.deepEqual(score.measures[0].tuplets,[{start:1,end:3,actual:3,normal:2}]);
  moveToken(score,{measureId:'a',index:3},'b',1);
  assert.equal(score.measures[1].fermatas[0].index,1);
  assert.equal(score.measures[0].tuplets,undefined);
  spliceTokens(score,'b',1,1);
  assert.equal(score.measures[1].fermatas,undefined);
});
