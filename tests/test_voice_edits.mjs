import assert from 'node:assert/strict';
import test from 'node:test';
import {addVoice, groupForBar, linkVoice, nextVoice, removeVoiceBar, unlinkVoice, voiceGroups} from '../web/voices.js';
import {playbackTimeline, pruneSpans, spanProblem} from '../web/music-edits.js';

// Bars keep an independent ID and events even when they share the same onset.
const bar = (id, ...tokens) => ({id, tokens});
const tie = (a, b) => ({kind:'tie', start:{measureId:a, index:0}, end:{measureId:b, index:0}});

test('link and unlink preserve bar IDs and independent headings and notes', () => {
  const first = bar('a','C4:h'), second = bar('b','E4:q'), third = bar('c','G4:q');
  const score = {measures:[first, second, third]};
  second.chords = [{at:0, symbol:'Am'}];
  linkVoice(score, 'c', 'a', 4);
  linkVoice(score, 'b', 'c');
  assert.deepEqual(groupForBar(score,'c').bars,[first,second,third]);
  assert.deepEqual([second.voice,third.voice,nextVoice(groupForBar(score,'b'))],[2,4,3]);
  const before = structuredClone(score);
  assert.throws(() => linkVoice(score,'c','a',2), /already/);
  assert.deepEqual(score,before);
  assert.throws(() => addVoice(score,'a',bar('d'),2), /already/);
  assert.throws(() => linkVoice(score,'a','c'), /different/);
  assert.deepEqual(score,before);
  assert.equal(unlinkVoice(score,'b'), second);
  assert.deepEqual(score.measures,[first,third,second]);
  assert.deepEqual(second,{id:'b', tokens:['E4:q'], chords:[{at:0,symbol:'Am'}]});
  assert.deepEqual(voiceGroups(score).map(group=>group.bars.length),[2,1]);
  assert.throws(() => linkVoice(score,'a','b'), /Unlink/);
});

test('simultaneous voices share start ticks while shorter and missing voices wait', () => {
  const score = {measures:[bar('a','C4:q','D4:q'),bar('b','F4:q'),bar('c','G4:e')]};
  addVoice(score,'a',bar('v2a','G4:h','R:q'));
  addVoice(score,'c',bar('v2c','B4:q'));
  assert.deepEqual(playbackTimeline(score),[
    {pitch:'C4',ticks:4,start:0,voice:1}, {pitch:'G4',ticks:8,start:0,voice:2},
    {pitch:'D4',ticks:4,start:4,voice:1}, {pitch:'R',ticks:4,start:8,voice:2},
    {pitch:'F4',ticks:4,start:12,voice:1}, {pitch:'G4',ticks:2,start:16,voice:1},
    {pitch:'B4',ticks:4,start:16,voice:2},
  ]);
});

test('ties follow their voice and reject both a short lane and a silent intervening slot', () => {
  const score = {measures:[bar('a','G4:h'),bar('b','G4:q')]};
  addVoice(score,'a',bar('a2','G4:q'));
  addVoice(score,'b',bar('b2','G4:q'));
  assert.match(spanProblem(score,tie('a','a2')),/same voice/);
  assert.match(spanProblem(score,tie('a2','b2')),/gap/);
  assert.equal(spanProblem(score,tie('a','b')),null);
  score.spans = [tie('a','b')];
  assert.deepEqual(playbackTimeline(score),[
    {pitch:'G4',ticks:12,start:0,voice:1}, {pitch:'G4',ticks:4,start:0,voice:2}, {pitch:'G4',ticks:4,start:8,voice:2},
  ]);
  score.measures[1].tokens=['G4:h'];
  assert.equal(spanProblem(score,tie('a2','b2')),null);
  score.measures.splice(2,0,bar('empty'));
  assert.match(spanProblem(score,tie('a2','b2')),/consecutive/);
});

test('clearing the primary preserves its printed start and ties throughout the second voice', () => {
  const score = {measures:[bar('pre','R:q'),bar('a','D4:q'),bar('b','D4:q')]};
  score.measures[1].newSystem = true;
  addVoice(score,'a',bar('a2','G4:q'));
  addVoice(score,'b',bar('b2','G4:q'));
  score.spans = [tie('a','b'),tie('a2','b2')];
  removeVoiceBar(score,'a');
  assert.equal(pruneSpans(score),0);
  assert.deepEqual(score.spans,[tie('a2','b2')]);
  assert.deepEqual(groupForBar(score,'a2').primary,{id:'a',tokens:[],newSystem:true});
  assert.deepEqual(playbackTimeline(score).find(event=>event.voice===2),{pitch:'G4',ticks:8,start:4,voice:2});
  removeVoiceBar(score,'a2');
  assert.equal(score.spans,undefined);
  assert.deepEqual(groupForBar(score,'a').bars.length,1);
  removeVoiceBar(score,'a');
  assert.equal(groupForBar(score,'b').primary.newSystem,true);
});
