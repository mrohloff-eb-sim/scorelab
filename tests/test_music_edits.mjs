import test from 'node:test';
import assert from 'node:assert/strict';
import {
  dropSpansForMeasures, moveToken, playbackEvents, pruneSpans,
  spanProblem, spliceTokens,
} from '../web/music-edits.js';

// Equal pitches in the fixture exercise identity remapping independent of note value.
const point = (measureId, index) => ({measureId, index});
const arc = (kind, start, end) => ({kind, start, end});
function melody() {
  return {measures: [
    {id: 'a', tokens: ['C4:q', 'C4:e', 'D4:e'], chords: [{at: 4, symbol: 'Am'}]},
    {id: 'b', tokens: ['D4:h', 'E4:e']},
  ]};
}

test('insertion reindexes equal pitches and deletion releases only affected endpoints', () => {
  const score = melody();
  score.spans = [
    arc('tie', point('a', 0), point('a', 1)),
    arc('slur', point('a', 1), point('b', 1)),
  ];
  spliceTokens(score, 'a', 0, 0, 'C4:e');
  assert.deepEqual(score.spans[0], arc('tie', point('a', 1), point('a', 2)));
  assert.deepEqual(score.spans[1], arc('slur', point('a', 2), point('b', 1)));
  spliceTokens(score, 'a', 1, 1);
  assert.deepEqual(score.spans, [arc('slur', point('a', 1), point('b', 1))]);
  assert.deepEqual(score.measures[0].chords, [{at: 4, symbol: 'Am'}]);
});

test('moving an endpoint follows its note across and within measures', () => {
  const score = melody();
  score.spans = [arc('slur', point('a', 1), point('b', 1))];
  assert.deepEqual(moveToken(score, point('a', 1), 'b', 0), point('b', 0));
  assert.deepEqual(score.spans[0], arc('slur', point('b', 0), point('b', 2)));
  assert.deepEqual(score.measures[1].tokens, ['C4:e', 'D4:h', 'E4:e']);
  assert.deepEqual(moveToken(score, point('b', 0), 'b', 2), point('b', 1));
  assert.deepEqual(score.spans[0], arc('slur', point('b', 1), point('b', 2)));
  moveToken(score, point('b', 2), 'b', 1);
  assert.equal(pruneSpans(score), 1); // The former ending note precedes the starting note.
  assert.equal(score.spans, undefined);
  assert.deepEqual(score.measures[0].chords, [{at: 4, symbol: 'Am'}]);
});

test('ties require adjacent matching spelled pitches, including consecutive bars', () => {
  const score = melody();
  const bridge = arc('tie', point('a', 2), point('b', 0));
  const phrase = {...bridge, kind: 'slur'};
  assert.equal(spanProblem(score, bridge), null);
  score.spans = [bridge];
  assert.match(spanProblem(score, {...bridge}), /already/);
  assert.equal(spanProblem(score, phrase), null);
  score.spans.push(phrase);
  score.measures.splice(1, 0, {id: 'gap', tokens: []});
  assert.equal(pruneSpans(score), 1);
  assert.deepEqual(score.spans, [phrase]);
  score.measures[0].tokens[2] = 'R:e';
  assert.equal(pruneSpans(score), 1);
  const chromatic = {measures: [{id: 'a', tokens: ['C#4:q', 'Db4:q']}]};
  assert.match(spanProblem(chromatic, arc('tie', point('a', 0), point('a', 1))), /same written pitch/);
});

test('inserting between tied notes and replacing source bars do not retarget markings', () => {
  const score = melody();
  score.spans = [
    arc('tie', point('a', 0), point('a', 1)),
    arc('slur', point('a', 0), point('a', 2)),
    arc('tie', point('a', 2), point('b', 0)),
  ];
  spliceTokens(score, 'a', 1, 0, 'C4:s');
  assert.equal(pruneSpans(score), 1);
  dropSpansForMeasures(score, ['b']);
  assert.deepEqual(score.spans, [arc('slur', point('a', 0), point('a', 3))]);
  const snapshot = structuredClone(score);
  assert.throws(() => moveToken(score, point('a', 0), 'b', 22), /outside/);
  assert.deepEqual(score, snapshot);
});

test('playback sustains tie chains across bars and rearticulates slurred notes', () => {
  const score = {measures: [
    {id: 'a', tokens: ['G4:q', 'G4:e']}, {id: 'b', tokens: ['G4:h', 'G4:s', 'R:e']},
  ], spans: [
    arc('tie', point('a', 0), point('a', 1)), arc('tie', point('a', 1), point('b', 0)),
    arc('slur', point('b', 0), point('b', 1)),
  ]};
  assert.deepEqual(playbackEvents(score), [
    {pitch: 'G4', ticks: 14}, {pitch: 'G4', ticks: 1}, {pitch: 'R', ticks: 2},
  ]);
});

test('sixteen overlapping slurs can end on notes where new slurs begin', () => {
  const score = {measures: [{id: 'a', tokens: Array(36).fill('C4:s')}], spans: []};
  for (let i = 1; i <= 16; i++) score.spans.push(arc('slur', point('a', 0), point('a', 17 + i)));
  assert.match(spanProblem(score, arc('slur', point('a', 1), point('a', 3))), /sixteen/);
  assert.equal(spanProblem(score, arc('slur', point('a', 18), point('a', 35))), null);
});
