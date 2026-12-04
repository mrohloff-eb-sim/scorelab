import test from 'node:test';
import assert from 'node:assert/strict';
import {eventPattern, paddingRests} from '../web/durations.js';
import {expressionBoundaries} from '../web/expression.js';
import {restsUntilFragment} from '../web/line-ends.js';
import {buildPerformance} from '../web/music-edits.js';
import {schedulePerformance} from '../web/playback-audio.js';

test('sub-sixteenth values and silence keep their exact positions', () => {
  const tokens = ['C4:u', 'D4:v', 'R:v', 'E4:v'];
  assert.ok(tokens.every(token => eventPattern.test(token)));
  assert.deepEqual(expressionBoundaries({tokens}), [0, .25, .375, .5, .625]);
  assert.deepEqual(paddingRests(.875), ['R:t', 'R:u', 'R:v']);
  assert.deepEqual(restsUntilFragment({systemBreaks:[.125, .375]}, 0, .375), ['R:v', 'R:u']);
});

// High tempos make 128ths shorter than the original fixed attack envelope.
test('fast 128th notes keep their written playback length and release', () => {
  const score = {beats:4, beat_type:4, measures:[
    {id:'a', tokens:['C4:v', 'D4:v', 'R:u', 'E4:v'], tempos:[{index:0,bpm:400}]},
  ]};
  const started = [], stopped = [], gains = [];
  const context = {
    currentTime:0, destination:{},
    createOscillator:() => ({
      frequency:{}, connect(){}, start(at){started.push(at);}, stop(at){stopped.push(at);},
    }),
    createGain:() => {
      const times = [];
      gains.push(times);
      return {gain:{setValueAtTime:(_value,time) => times.push(time),
        exponentialRampToValueAtTime:(_value,time) => times.push(time)}, connect(){}};
    },
  };
  const performance = buildPerformance(score);
  schedulePerformance(context, performance, new Map(), {});
  const sixteenthSeconds = 60 / 400 / 4;
  assert.deepEqual(performance.melody.filter(event=>event.pitch!=='R').map(event=>event.start), [0, .125, .5]);
  assert.equal(started.length, 3);
  assert.ok(gains.every(([start,attack,release],i) =>
    start < attack && attack < release && release <= stopped[i]));
  assert.ok(stopped.every((stop,i) => Math.abs(stop-started[i]-.125*sixteenthSeconds) < 1e-10));
});
