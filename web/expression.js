import {barClefs} from './clefs.js';
import {staffForVoice} from './staff-groups.js';
import {notePitches} from './polyphony.js';
import {durationTicks} from './durations.js';

export function tupletAt(bar, index) {
  return bar.tuplets?.find(mark => mark.start <= index && index <= mark.end);
}

export function eventTicks(bar, index) {
  const mark = tupletAt(bar, index);
  return durationTicks[bar.tokens[index].split(':')[1]] * (mark ? mark.normal / mark.actual : 1);
}

export function expressionBoundaries(bar) {
  const ticks = [0];
  // Repeated rational values share canonical boundaries across layout and playback.
  let tick = 0;
  for (let i = 0; i < bar.tokens.length; i++) {
    tick += eventTicks(bar, i);
    ticks.push(Number(tick.toFixed(12)));
  }
  return ticks;
}

export function mapExpression(score, mapPoint) {
  const pending = [];
  for (const bar of score.measures) {
    for (const key of ['fermatas', 'tempos', 'tuplets', 'noteheads', 'lyrics']) {
      for (const mark of bar[key] || []) {
        const first = mapPoint({measureId:bar.id, index:mark.start ?? mark.index});
        const last = key === 'tuplets' ? mapPoint({measureId:bar.id,index:mark.end}) : first;
        if (first && last && first.measureId === last.measureId && (key !== 'tuplets' || first.index < last.index)) {
          pending.push({id:first.measureId, key, mark:key === 'tuplets' ? {...mark,start:first.index,end:last.index} : {...mark,index:first.index}});
        }
      }
      delete bar[key];
    }
  }
  for (const {id,key,mark} of pending) {
    const bar = score.measures.find(bar => bar.id === id);
    if (bar) (bar[key] ??= []).push(mark);
  }
}

export function performanceExpression(score, positions) {
  const tempos = [], holds = new Map();
  for (const bar of score.measures) {
    const timing = positions.get(bar.id);
    for (const mark of bar.tempos || []) tempos.push({start:timing.starts[mark.index],bpm:mark.bpm});
    for (const mark of bar.fermatas || []) {
      const start = timing.starts[mark.index], ticks = eventTicks(bar, mark.index);
      const end = start + ticks;
      holds.set(end, Math.max(holds.get(end) || 0, ticks * (mark.hold - 1)));
    }
  }
  return {tempos:tempos.sort((a,b)=>a.start-b.start), holds:[...holds].map(([start,ticks])=>({start,ticks})).sort((a,b)=>a.start-b.start)};
}

export function performanceClock(performance) {
  const tempos = performance.tempos || [];
  function secondsAt(tick) {
    let previous = 0, seconds = 0, bpm = 120;
    for (const mark of tempos) {
      if (mark.start > tick) break;
      seconds += (mark.start - previous) * 15 / bpm;
      previous = mark.start;
      bpm = mark.bpm;
    }
    return seconds + (tick - previous) * 15 / bpm;
  }
  return tick => secondsAt(tick) + (performance.holds || []).reduce((seconds, mark) => {
    if (mark.start > tick + 1e-9) return seconds;
    const bpm = tempos.filter(tempo => tempo.start < mark.start - 1e-9).at(-1)?.bpm ?? 120;
    return seconds + mark.ticks * 15 / bpm;
  }, 0);
}

export function validateExpression(score) {
  let tempos = new Map(), staffClefs = new Map();
  const clefs=barClefs(score);
  for (const bar of score.measures) {
    if (bar.joinPrevious && (bar.newSystem || bar.startWith)) throw Error("A joined bar must stay on the preceding line of its primary voice.");
    if (!bar.startWith) {tempos = new Map();staffClefs = new Map();}
    const staff = staffForVoice(score,bar.voice || 1), clef = clefs.get(bar.id);
    // Compare the voices on this physical staff only.
    if (staffClefs.has(staff) && staffClefs.get(staff)!==clef) throw Error('Voices sharing one staff need the same clef.');
    staffClefs.set(staff,clef);
    const boundaries = expressionBoundaries(bar);
    const occupied = new Set();
    const headIndexes = new Set();
    for (const mark of bar.noteheads || []) {
      if (!Number.isInteger(mark.index) || mark.index<0 || mark.index>=bar.tokens.length || headIndexes.has(mark.index) || !Array.isArray(mark.pitches) || !mark.pitches.length) throw Error('Invalid additional noteheads.');
      const pitches=notePitches(bar,mark.index);
      if (pitches.some(pitch=>!/^([A-G])(bb|##|b|#)?[0-9]$/.test(pitch)) || new Set(pitches).size!==pitches.length) throw Error('Each chord needs distinct valid pitches.');
      headIndexes.add(mark.index);
    }
    for (const mark of bar.tuplets || []) {
      if (!Number.isInteger(mark.start) || !Number.isInteger(mark.end) || mark.start<0 || mark.end>=bar.tokens.length || mark.start>=mark.end ||
          ![mark.actual,mark.normal].every(n=>Number.isInteger(n) && n>=1 && n<=16) || mark.actual===mark.normal) throw Error('Invalid tuplet group.');
      for (let i=mark.start;i<=mark.end;i++) {
        if (occupied.has(i)) throw Error('Tuplet groups must not overlap.');
        occupied.add(i);
      }
    }
    for (const mark of bar.tempos || []) {
      const at = boundaries[mark.index];
      if (tempos.has(at) && tempos.get(at)!==mark.bpm) throw Error('Linked voices need the same tempo at a shared instant.');
      tempos.set(at,mark.bpm);
    }
  }
}
