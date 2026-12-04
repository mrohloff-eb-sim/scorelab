import test from 'node:test';
import assert from 'node:assert/strict';
import {beamGroups,beamSegments} from '../web/beaming.js';
import {notePitches,setNotePitches} from '../web/polyphony.js';
import {buildPerformance,spliceTokens,moveToken} from '../web/music-edits.js';
import {expressionBoundaries,validateExpression} from '../web/expression.js';
function groups(tokens,meter={beats:4,beat_type:4},marks={}) {
  const bar={id:'a',tokens,...marks}, starts=expressionBoundaries(bar);
  return beamGroups(tokens.map((token,index)=>({index,duration:token.split(':')[1],at:starts[index],step:token.startsWith('R:')?null:30})),meter,bar);
}
test('simple and compound beats, rests, mixed levels and tuplets',()=>{
  assert.deepEqual(groups(['C4:e','D4:e','E4:e','F4:e']).map(g=>g.map(e=>e.index)),[[0,1],[2,3]]);
  assert.deepEqual(groups(Array(6).fill('C4:e'),{beats:6,beat_type:8}).map(g=>g.length),[3,3]);
  assert.equal(groups(['C4:e','R:e','E4:e']).length,0);
  const mixed=groups(['C4:e','D4:s','E4:s'])[0];
  assert.deepEqual(beamSegments(mixed).map(s=>[s.level,s.first.index,s.last.index,s.hook]),[[1,0,2,0],[2,1,2,0]]);
  const hook=groups(['C4:s','D4:e'])[0];
  assert(beamSegments(hook).some(s=>s.level===2 && s.hook===1));
  assert.equal(groups(['C4:e','D4:e','E4:e'],{beats:4,beat_type:4},{tuplets:[{start:0,end:2,actual:3,normal:2}]}).length,1);
  assert.equal(beamSegments(groups(Array(4).fill('C4:t'))[0]).length,3);
  assert.deepEqual(beamSegments(groups(['C4:u','D4:v','E4:v'])[0]).map(b=>b.level),[1,2,3,4,5]);
});
test('simultaneous pitches preserve event timing and move with their note',()=>{
  const bar={id:'a',tokens:['C4:q','R:q']};
  const score={beats:4,beat_type:4,measures:[bar,{id:'b',tokens:['R:q']}]};
  setNotePitches(bar,0,['C4','E4','G4']);
  validateExpression(score);
  const result=buildPerformance(score);
  assert.deepEqual(result.melody[0].pitches,['C4','E4','G4']);
  assert.equal(result.melody[0].ticks,4);
  assert.equal(result.duration,12);
  spliceTokens(score,'a',0,0,'R:e');
  assert.deepEqual(notePitches(bar,1),['C4','E4','G4']);
  moveToken(score,{measureId:'a',index:1},'b',1);
  assert.equal(bar.noteheads,undefined);
  assert.deepEqual(notePitches(score.measures[1],1),['C4','E4','G4']);
  setNotePitches(score.measures[1],1,['D4']);
  assert.equal(score.measures[1].noteheads,undefined);
  assert.throws(()=>setNotePitches(bar,0,['C4','C4']),/distinct/);
});
