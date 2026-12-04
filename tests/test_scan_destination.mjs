import assert from 'node:assert/strict';
import test from 'node:test';
import { SourcePanel } from '../web/sources.js';

const score = {beats:4, beat_type:4, fifths:0, measures:[
  {id:'top', tokens:['G4:q']}, {id:'lower',voice:2,startWith:'top',tokens:[]},
  {id:'next', tokens:['C4:q']}
]};
const prediction = () => ({tokens:['G4:q'], observed_tokens:['G4:q'], bars:[{tokens:['G4:q'],tie_in:[],barline:false}],marks:[]});

function makePanel(start, recognize) {
  const panel=new SourcePanel(null,{measureId:()=>start, noteIndex:()=>-1, focusRange:r=>{start=r.measure_id;}, recognize});
  // Exercise the state behind the inspector controls without constructing an SVG document.
  panel.detail={id:'score',score};panel.render=()=>{};panel.pageId='page';panel.newCrop([0,0,180,60]);
  return panel;
}

test('an exact melody in another voice leaves a clicked empty destination ready to fill', async()=>{
  const requests=[];
  const panel=makePanel('lower',async(...args)=>{requests.push(args);return prediction();});
  await panel.scanRegion('page');
  assert.deepEqual(requests,[['page',[0,0,180,60],['lower'],true]]);
  assert.equal(panel.preview.matches.count,1);
  assert.equal(panel.preview.matchIndex,'manual');
  assert.equal(panel.ranges[0].measure_id,'lower');
  panel.useMatch(0);
  assert.equal(panel.ranges[0].measure_id,'top');
  panel.restoreDestination();
  assert.equal(panel.ranges[0].measure_id,'lower');
  assert.equal(panel.currentBar().id,'lower');
});

test('a late scan result cannot reassign a newly selected empty voice',async()=>{
  let finish;
  const panel=makePanel('top',()=>new Promise(resolve=>{finish=resolve;}));
  const pending=panel.scanRegion('page');
  panel.ranges=[{measure_id:'lower',start:0,end:0}];
  finish(prediction());await pending;
  assert.equal(panel.preview,null);
  assert.equal(panel.ranges[0].measure_id,'lower');
});
