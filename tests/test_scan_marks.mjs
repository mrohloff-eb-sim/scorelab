import assert from 'node:assert/strict';
import test from 'node:test';
import {markTargets, proposeMarkTarget, applyStaffMarks} from '../web/scan-marks.js';

test('map proposals to the visible event across a partial-bar region, then apply at that event',()=>{
  const score={beats:4,beat_type:4,measures:[{id:'a',tokens:['D4:q','E4:q']},{id:'b',tokens:['G4:q','A4:q']}]};
  const ranges=[{measure_id:'a',start:4,end:8},{measure_id:'b',start:0,end:8}];
  const points=markTargets(score,ranges,'fermata');
  const i=proposeMarkTarget({x:.68},{event_centers:[.25,.65,.90],observed_tokens:['E4:q','|','G4:q','A4:q']},points,ranges);
  assert.deepEqual([points[i].id,points[i].index],['b',0]);
  applyStaffMarks(score,[{kind:'fermata',value:'fermata',target:points[i]},
    {kind:'chord',value:'G7/B',target:points[i]},{kind:'meter',value:'3/4',target:points[i]},
    {kind:'clef',value:'bass',target:points[i]}]);
  assert.deepEqual(score.measures[1].fermatas,[{index:0,hold:2}]);
  assert.deepEqual(score.measures[1].chords,[{at:0,symbol:'G7/B'}]);
  assert.equal(score.measures[1].clef,'bass');assert.deepEqual(score.measures[1].meter,{beats:3,beat_type:4});
});

test('place chord on a beat without a melody and keep it through a subsequent review',()=>{
  const score={beats:4,beat_type:4,measures:[{id:'bar',tokens:[]}]}, range=[{measure_id:'bar',start:0,end:0}];
  assert.deepEqual(markTargets(score,range,'fermata'),[]);
  const points=markTargets(score,range,'chord');assert.deepEqual(points.map(p=>p.at),[0,4,8,12]);
  applyStaffMarks(score,[{kind:'chord',value:'Am',target:points[2]}]);
  assert.deepEqual(score.measures[0].chords,[{at:8,symbol:'Am'}]);
});
