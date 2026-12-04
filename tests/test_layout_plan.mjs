import test from 'node:test';
import assert from 'node:assert/strict';
import {applyStaffLayout, nextLayoutVoice, removalReason, staffLayoutDraft} from '../web/layout-plan.js';
import {barClefs} from '../web/clefs.js';
import {addVoice, groupForBar, insertSlot, voiceGroups} from '../web/voices.js';

// A sparse historical score: only the second bar has the named fourth voice.
function oldScore() {
  return {beats:4, beat_type:4, voiceNames:{4:'Bass', 7:'Solo'}, measures:[
    {id:'a', tokens:['G4:q']}, {id:'b', tokens:['F4:q'], newSystem:true},
    {id:'bass', voice:4, startWith:'b', tokens:['E3:h'], clef:'bass', lyrics:[{index:0, text:'Sing'}]}
  ]};
}
const lanes = group => group.bars.map(bar => bar.voice || 1);

test('legacy and partial plans include written, reserved and named voices without editing the score', () => {
  const score = oldScore();
  score.sharedStaff = true;
  assert.deepEqual(staffLayoutDraft(score).groups, [[1,4,7]]);
  score.staffGroups = [[8,4],[1]];
  const draft = staffLayoutDraft(score);
  assert.deepEqual(draft, {groups:[[8,4],[1],[7]], names:{4:'Bass',7:'Solo'}});
  draft.groups[0].reverse(); draft.names[4] = 'Other';
  assert.deepEqual(score.staffGroups, [[8,4],[1]]);
  assert.equal(score.voiceNames[4], 'Bass');
  assert.equal(nextLayoutVoice(draft), 9);
});

test('custom plan keeps bar IDs, links and music when reordered and fills every simultaneous start', () => {
  const score = oldScore();
  score.spans = [{type:'slur', start:{measureId:'a',index:0}, end:{measureId:'b',index:0}}];
  const bass = score.measures.at(-1), before = structuredClone(score);
  const draft = {groups:[[7,4],[5,1],[2,3]], names:{4:' Bass ',7:'Solo',5:'Alto'}};
  applyStaffLayout(score, draft, new Set(['bass']));
  assert.deepEqual(score.staffGroups, [[7,4],[5,1],[2,3]]);
  assert.equal(score.voiceNames[4], 'Bass');
  let groups = voiceGroups(score);
  assert.deepEqual(groups.map(lanes), [[1,2,3,4,5,7],[1,2,3,4,5,7]]);
  assert(groups.every(group => group.bars.slice(1).every(bar => bar.startWith === group.primary.id)));
  assert.equal(groups[1].bars[3], bass);
  assert.deepEqual(bass, before.measures.at(-1));
  assert.deepEqual(score.spans, before.spans);
  assert.equal(groups[1].primary.newSystem, true);
  assert.equal(barClefs(score).get(groups[1].bars.at(-1).id), 'bass');
  const snapshot = structuredClone(score);
  applyStaffLayout(score, staffLayoutDraft(score));
  assert.deepEqual(score, snapshot);
  const next = insertSlot(score, bass, ['G3:q']);
  groups = voiceGroups(score);
  assert.equal(groups.length, 3);
  assert.deepEqual(lanes(groups[2]), [1,2,3,4,5,7]);
  assert.deepEqual(next.tokens, ['G3:q']);
  assert.equal(barClefs(score).get(groups[2].bars.at(-1).id), 'bass');
});

test('removing a voice protects written markings and mapped empty bars and undoes no earlier work on failure', () => {
  const score = oldScore();
  const empty = {id:'empty', startWith:'a', voice:2, tokens:[]};
  score.measures.splice(1,0,empty);
  const draft = {groups:[[1],[4]], names:{4:'Bass'}};
  const original = structuredClone(score);
  assert.match(removalReason(score, 2, new Set(['empty'])), /mapping/);
  assert.throws(() => applyStaffLayout(score, draft, new Set(['empty'])), /mapping/);
  assert.deepEqual(score, original);
  empty.chords = [{tick:0,symbol:'F'}];
  assert.throws(() => applyStaffLayout(score, draft), /music or markings/);
  delete empty.chords;
  assert.throws(() => applyStaffLayout(score, {groups:[[2],[4]]}), /Voice 1/);
  assert.throws(() => applyStaffLayout(score, {groups:[[1,4],[4]]}), /exactly one/);
  assert.throws(() => applyStaffLayout(score, {groups:[[1],[4]],names:{4:'bad\0'}}), /printable/);
  assert.deepEqual(score, original);
  applyStaffLayout(score, draft);
  assert.equal(score.measures.some(bar => bar.id === 'empty'), false);
  assert.deepEqual(score.voiceNames,{4:'Bass'});
});

test('conflicting clefs late in the score identify the bar and leave the layout untouched', () => {
  const score = oldScore(), original = structuredClone(score);
  assert.throws(() => applyStaffLayout(score, {groups:[[1,4],[7]], names:{}}), /Bar 2.*1 \(treble\).*4 \(bass\)/);
  assert.deepEqual(score, original);
});

test('a flexible primary can share a bass clef while independent staves keep their old pitches and clefs', () => {
  const score = {measures:[{id:'one',tokens:[]},
    {id:'two', tokens:['C4:q'], startWith:'one', voice:2},
    {id:'three', tokens:['G2:q'], startWith:'one', voice:3, clef:'bass'}]};
  applyStaffLayout(score, {groups:[[2],[3,1]]});
  assert.equal(score.clef, 'bass');
  assert.deepEqual(Object.fromEntries(barClefs(score)), {one:'bass',two:'treble',three:'bass'});
  assert.deepEqual(score.measures[1].tokens, ['C4:q']);
});

test('new bars follow the printed clef of a sparse shared staff, including when a scan grows a score', () => {
  const score = {staffGroups:[[1],[3,4]], measures:[{id:'one',tokens:[]},
    {id:'three', tokens:['G2:q'], startWith:'one', voice:3, clef:'bass'},
    {id:'two',tokens:[]},{id:'four', tokens:['C4:q'], startWith:'two',voice:4}]};
  const inserted = insertSlot(score, score.measures[1], ['F2:q']);
  const staff = groupForBar(score, inserted.id).bars.slice(1), clefs = barClefs(score);
  assert.deepEqual(staff.map(bar => clefs.get(bar.id)), ['bass','bass']);
  assert.equal(clefs.get('four'), 'treble');
  assert.equal(inserted.voice, 3);
});

// Importing into a reserved lane inside an existing bar must pick up the bass staff
// even when its only written sibling follows the newly created lane in storage order.
test('filling an old sparse staff inherits a later-numbered sibling clef', () => {
  const score = {staffGroups:[[1],[3,4]], measures:[{id:'one',tokens:[]},
    {id:'four', tokens:['G2:q'], startWith:'one', voice:4, clef:'bass'},
    {id:'two',tokens:[]},{id:'three', tokens:['C4:q'], startWith:'two',voice:3}]};
  addVoice(score, 'one', {id:'inserted', tokens:[]}, 3);
  const clefs = barClefs(score);
  assert.equal(clefs.get('inserted'), 'bass');
  assert.equal(clefs.get('three'), 'treble');
});
