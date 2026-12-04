import test from 'node:test';
import assert from 'node:assert/strict';
import {arrangeFourVoices, alignVoiceBar, separateVoiceBar} from '../web/ensemble-edits.js';
import {groupForBar, insertSlot, removeVoiceBar, voiceGroups} from '../web/voices.js';
import {barClefs} from '../web/clefs.js';
import {moveToken, spliceTokens} from '../web/music-edits.js';
import {validateExpression} from '../web/expression.js';

const bar=(id,...tokens)=>({id,tokens});
const fixture=()=>({beats:4,beat_type:4,measures:[bar('a','C4:q'),bar('b','D4:q')]});

test('applying the preset preserves written bars and grows all four voices from any lane',()=>{
  const score=fixture();
  score.measures.splice(1,0,{...bar('lower','F3:q'),voice:4,startWith:'a',clef:'bass'});
  arrangeFourVoices(score);
  assert.deepEqual(score.staffGroups,[[1],[2],[3,4]]);
  const snapshot=structuredClone(score);
  arrangeFourVoices(score);
  assert.deepEqual(score,snapshot);
  const a=groupForBar(score,'lower');
  assert.deepEqual(a.bars.map(b=>b.voice || 1),[1,2,3,4]);
  assert.equal(barClefs(score).get(a.bars[2].id),'bass');
  assert.equal(score.measures.find(b=>b.id==='lower').tokens[0],'F3:q');
  const added=insertSlot(score,a.bars[3],['G3:q']);
  assert.equal(added.voice,4);
  assert.deepEqual(groupForBar(score,added.id).bars.map(b=>b.tokens),[[],[],[],['G3:q']]);
  assert.doesNotThrow(()=>validateExpression(score));
});

test('aligning written music in preset bars replaces only unused, unmapped lanes',()=>{
  const score=fixture();
  arrangeFourVoices(score);
  const a=groupForBar(score,'a'), b=groupForBar(score,'b');
  const before=structuredClone(score);
  assert.throws(()=>alignVoiceBar(score,'b','a',3,new Set([a.bars[2].id])),/source mapping/);
  assert.deepEqual(score,before);
  assert.throws(()=>alignVoiceBar(score,'b','a',3,new Set([b.bars[1].id])),/other written voices/);
  assert.deepEqual(score,before);
  b.primary.lyrics=[{index:0,text:'night'}];
  alignVoiceBar(score,'b','a',3);
  assert.equal(voiceGroups(score).length,1);
  assert.deepEqual(groupForBar(score,'b').bars.map(b=>b.voice || 1),[1,2,3,4]);
  assert.deepEqual(score.measures.find(b=>b.id==='b').lyrics,[{index:0,text:'night'}]);
});

test('lyrics track note insertion and movement and clear with their note or voice',()=>{
  const score=fixture();
  arrangeFourVoices(score);
  const first=score.measures[0];
  first.lyrics=[{index:0,text:'still'}];
  spliceTokens(score,first.id,0,0,'R:e');
  assert.equal(first.lyrics[0].index,1);
  moveToken(score,{measureId:first.id,index:1},'b',1);
  assert.equal(first.lyrics,undefined);
  assert.deepEqual(groupForBar(score,'b').primary.lyrics,[{index:1,text:'still'}]);
  const b=groupForBar(score,'b').primary;
  removeVoiceBar(score,'b');
  assert.deepEqual(b.tokens,[]);
  assert.equal(b.lyrics,undefined);
});

test('align and separate a named secondary part without losing editable ensemble lanes',()=>{
  const score=fixture();
  score.voiceNames={'4':'Bass'};
  arrangeFourVoices(score);
  const moving=groupForBar(score,'b').bars[3];
  moving.tokens=['F3:h'];
  moving.lyrics=[{index:0,text:'oh'}];
  alignVoiceBar(score,moving.id,'a',4);
  assert(voiceGroups(score).every(group=>group.bars.length===4));
  assert.equal(groupForBar(score,'b').bars[3].tokens.length,0);
  separateVoiceBar(score,moving.id);
  const groups=voiceGroups(score);
  assert.equal(groups.length,3);
  assert(groups.every(group=>group.bars.length===4));
  assert.equal(groups[1].bars[3],moving);
  assert.equal(groups[0].bars[3].tokens.length,0);
  assert.equal(moving.voice,4);
  assert.deepEqual(moving.lyrics,[{index:0,text:'oh'}]);
  assert.doesNotThrow(()=>validateExpression(score));
});
