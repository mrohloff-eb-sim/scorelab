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

test('overlapping voices keep one beat and require a score position for a fermata',()=>{
  const score={beats:4,beat_type:4,staffGroups:[[1,3]],measures:[
    {id:'a',tokens:['D4:q','E4:q']},{id:'low',voice:3,startWith:'a',tokens:['F3:h']},
    {id:'b',tokens:['F4:h']},{id:'lowb',voice:3,startWith:'b',tokens:['D3:h']}
  ]};
  // List the whole upper line first, then the lower line, as a reviewer may enter them.
  const ranges=['a','b','low','lowb'].map(measure_id=>({measure_id,start:0,end:8}));
  const notes=markTargets(score,ranges,'fermata');
  assert.deepEqual(notes.map(p=>[p.id,p.offset]),[['a',0],['low',0],['a',4],['b',8],['lowb',8]]);
  assert.equal(proposeMarkTarget({x:.5},null,notes,ranges,true),-1);
  const target=notes.find(p=>p.id==='lowb');
  applyStaffMarks(score,[{kind:'fermata',value:'fermata',target}]);
  assert.deepEqual(score.measures[3].fermatas,[{index:0,hold:2}]);
  assert.equal(score.measures[2].fermatas,undefined);
  // Both voices print on the same staff and share one meter and clef choice per bar.
  for(const kind of ['meter','clef'])assert.equal(markTargets(score,ranges,kind).length,2);
  score.staffGroups=[[1],[3]];
  assert.equal(markTargets(score,ranges,'clef').length,4);
});
