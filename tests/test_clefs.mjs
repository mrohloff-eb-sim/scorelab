import test from 'node:test';
import assert from 'node:assert/strict';
import {bottomStep,barClefs,setStaffClef} from '../web/clefs.js';
import {buildPerformance} from '../web/music-edits.js';
import {validateExpression} from '../web/expression.js';
const fixture=()=>({beats:4,beat_type:4,sharedStaff:true,measures:[
  {id:'upper',tokens:['R:e','F4:e','A4:h.']},
  {id:'lower',startWith:'upper',voice:2,tokens:['C4:w']}
]});
test('the photographed rhythm occupies four beats in two simultaneous voices',()=>{
  const score=fixture(), result=buildPerformance(score);
  assert.equal(result.duration,16);
  assert.deepEqual(result.melody.filter(event=>event.pitch!=='R').map(event=>[event.pitch,event.start,event.ticks]),[['C4',0,16],['F4',2,2],['A4',4,12]]);
});
test('bass and treble state follows each voice and preserves sounding pitches',()=>{
  const score=fixture(), before=buildPerformance(score);
  setStaffClef(score,'upper','bass');
  assert([...barClefs(score).values()].every(clef=>clef==='bass'));
  assert.deepEqual(buildPerformance(score),before);
  assert.equal(bottomStep('bass'),18);
  assert.equal(bottomStep('treble'),30);
  delete score.sharedStaff;
  setStaffClef(score,'lower','treble');
  assert.equal(barClefs(score).get('upper'),'bass');
  assert.equal(barClefs(score).get('lower'),'treble');
  score.sharedStaff=true;
  assert.throws(()=>validateExpression(score),/same clef/);
});
test('changing the opening primary clef retains independent staff clefs',()=>{
  const score=fixture();
  delete score.sharedStaff;
  setStaffClef(score,'upper','bass');
  assert.equal(barClefs(score).get('upper'),'bass');
  assert.equal(barClefs(score).get('lower'),'treble');
  setStaffClef(score,'lower','bass');
  setStaffClef(score,'upper','treble');
  assert.equal(barClefs(score).get('lower'),'bass');
});
