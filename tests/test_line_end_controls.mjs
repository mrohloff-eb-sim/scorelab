import test from 'node:test';
import assert from 'node:assert/strict';
import {continuationControl, pruneContinuations, restsUntilFragment, toggleContinuation} from '../web/line-ends.js';
import {linkVoice,voiceGroups} from '../web/voices.js';

// A melody and a shorter countervoice share a common onset, but can divide time differently.
const bar=(id,tokens,extra={})=>({id,tokens,...extra});
function fixture(...measures){return {measures,beats:4,beat_type:4};}

test('cut after the selected event and remove it from either printed fragment',()=>{
  const top=bar('a',['C4:q','D4:q','E4:q']);const group={primary:top,bars:[top]};
  const action=continuationControl(group,top,{index:1},16);
  assert.equal(action.tick,8);assert.equal(action.remove,false);
  toggleContinuation(top,action.tick);
  assert.equal(continuationControl(group,top,{index:-1,fragmentStart:8},16).remove,true);
  assert.equal(continuationControl(group,top,{index:1},16).remove,true);
  toggleContinuation(top,4);assert.deepEqual(top.systemBreaks,[4,8]);
  toggleContinuation(top,4);toggleContinuation(top,8);assert.ok(!('systemBreaks' in top));
});

test('shared voices, meter, and subsequent note edits keep only compatible cuts',()=>{
  const lead=bar('lead',['C4:q','D4:q'],{systemBreaks:[4,8,12]});
  const second=bar('other',['G4:h'],{voice:2,startWith:'lead'});
  const score=fixture(lead,second),group=voiceGroups(score)[0];
  assert.equal(pruneContinuations(score),1);assert.deepEqual(lead.systemBreaks,[8,12]);
  assert.equal(continuationControl(group,lead,{index:0},16).tick,undefined);
  score.beats=3;assert.equal(pruneContinuations(score),1);assert.deepEqual(lead.systemBreaks,[8]);
  toggleContinuation(lead,8);
  assert.equal(continuationControl(group,lead,{index:1},12).tick,8); // Start a blank continuation.
  assert.equal(continuationControl(group,lead,{index:1},8).tick,undefined);
});

test('the second voice contributes layout to its shared group, valid cuts stay put',()=>{
  const a=bar('a',['C4:h'],{systemBreaks:[8]});
  const b=bar('b',['E4:q','F4:q','G4:q'],{systemBreaks:[4,8,12],openEnd:true});
  const score=fixture(a,b);linkVoice(score,'b','a');
  assert.equal(a.openEnd,true);assert.ok(!('systemBreaks' in b));assert.ok(!('openEnd' in b));
  assert.equal(pruneContinuations(score),1);assert.deepEqual(a.systemBreaks,[8,12]);
});

test('silence for a late entrance reaches the continuation without covering another cut',()=>{
  const primary=bar('a',[],{systemBreaks:[4,12]});
  assert.deepEqual(restsUntilFragment(primary,2,12),['R:e','R:h']);
  assert.deepEqual(restsUntilFragment(primary,12,12),[]);
});
