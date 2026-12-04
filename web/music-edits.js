import {notePitches} from './polyphony.js';
import {eventTicks, expressionBoundaries, mapExpression, performanceExpression} from './expression.js';
import {durationTicks as tickLengths, paddingRests} from './durations.js';
import {groupForBar, voiceGroups} from './voices.js';

// The stored format identifies a note by its measure and index. These helpers translate
// those positions as the note sequence changes, even when adjacent tokens are identical.
function measureFor(score, id) {
  const measure = score.measures.find(bar => bar.id === id);
  if (!measure) throw Error('This measure is no longer in the score.');
  return measure;
}

function assertIndex(index, inclusiveMax) {
  if (!Number.isInteger(index) || index < 0 || index > inclusiveMax) {
    throw Error('This note position is outside the measure.');
  }
}

function setSpans(score, spans) {
  // Preserve the smaller, backwards-compatible score format when it has no arcs.
  if (spans.length) score.spans = spans;
  else delete score.spans;
}

function mapSpans(score, mapPoint) {
  mapExpression(score, mapPoint);
  if (!score.spans?.length) return;
  const retained = [];
  for (const span of score.spans) {
    const start = mapPoint(span.start);
    const end = mapPoint(span.end);
    if (start && end) retained.push({...span, start, end});
  }
  setSpans(score, retained);
}

export function spliceTokens(score, measureId, start, deleteCount, ...newTokens) {
  const bar = measureFor(score, measureId);
  assertIndex(start, bar.tokens.length);
  assertIndex(deleteCount, bar.tokens.length - start);
  const end = start + deleteCount;
  bar.tokens.splice(start, deleteCount, ...newTokens);
  mapSpans(score, point => {
    if (point.measureId !== measureId || point.index < start) return point;
    if (point.index < end) return null;
    return {measureId, index: point.index + newTokens.length - deleteCount};
  });
}

export function toggleEventDot(score, measureId, index) {
  const bar = measureFor(score, measureId);
  assertIndex(index, bar.tokens.length - 1);
  const [pitch, old] = bar.tokens[index].split(':');
  if (!tickLengths[old[0] + '.']) return;
  const value = old.endsWith('.') ? old[0] : old + '.';
  const extra = tickLengths[value] - tickLengths[old];
  if (bar.tuplets?.length) throw Error('Remove the tuplet before changing augmentation dots in this bar.');
  const written = bar.tokens.reduce((sum, token) => sum + tickLengths[token.split(':')[1]], 0);
  const capacity = groupForBar(score, measureId).capacity;
  if (written + extra > capacity) {
    // An adjacent rest may give the dot room without changing another attack.
    let stop = index + 1, silence = 0;
    const needed = written + extra - capacity;
    while (silence < needed && bar.tokens[stop]?.startsWith('R:')) {
      silence += tickLengths[bar.tokens[stop++].split(':')[1]];
    }
    if (silence < needed) throw Error('The dotted value exceeds this bar. Shorten a note or leave a rest after it.');
    spliceTokens(score, measureId, index + 1, stop-index-1, ...paddingRests(silence-needed));
  } else if (extra < 0 && written === capacity) {
    // Keep a full measure in time when removing its dot.
    const next = bar.tokens[index+1], rest = next?.startsWith('R:');
    const silence = (rest ? tickLengths[next.split(':')[1]] : 0) - extra;
    spliceTokens(score, measureId, index+1, rest ? 1 : 0, ...paddingRests(silence));
  }
  bar.tokens[index] = pitch + ':' + value;
}

export function moveToken(score, from, toMeasureId, insertIndex) {
  const source = measureFor(score, from.measureId);
  const target = measureFor(score, toMeasureId);
  assertIndex(from.index, source.tokens.length - 1);
  assertIndex(insertIndex, target.tokens.length);
  // The drop boundary refers to the score *before* removal. When moving right
  // within the same bar that boundary shifts one position left on removal.
  const index = source === target && from.index < insertIndex ? insertIndex - 1 : insertIndex;
  const moved = {measureId: toMeasureId, index};
  if (source === target && from.index === index) return moved;
  const [token] = source.tokens.splice(from.index, 1);
  target.tokens.splice(index, 0, token);
  mapSpans(score, point => {
    // Keep saved anchors independent of the mutable selection returned to the editor.
    if (point.measureId === from.measureId && point.index === from.index) return {...moved};
    let updated = point.index;
    if (point.measureId === source.id && updated > from.index) updated--;
    if (point.measureId === target.id && updated >= index) updated++;
    return {measureId: point.measureId, index: updated};
  });
  return moved;
}

export function dropSpansForMeasures(score, ids) {
  // Rescanning a bar can reuse its measure ID, but the recognized tokens are new.
  const replaced = new Set(ids);
  mapSpans(score, point => replaced.has(point.measureId) ? null : point);
}

function positionGroup(positions, group, order, start) {
  // All voices share the onset. The longest written voice determines their next entrance.
  let end = start;
  for (const bar of group.bars) {
    const boundaries = expressionBoundaries(bar);
    const starts = boundaries.slice(0,-1).map(at => Number((start + at).toFixed(12)));
    const time = Number((start + boundaries.at(-1)).toFixed(12));
    positions.set(bar.id, {tokens:bar.tokens, source:bar, starts, order, voice:bar.voice ?? 1});
    end = Math.max(end, time);
  }
  return end;
}

function measurePositions(score) {
  const positions = new Map();
  let start = 0;
  for (const [order, group] of voiceGroups(score).entries()) {
    start = positionGroup(positions, group, order, start);
  }
  return positions;
}

function location(positions, point) {
  const bar = positions.get(point?.measureId);
  if (!bar || !Number.isInteger(point.index) || point.index < 0 || point.index >= bar.tokens.length) return null;
  const [pitch, duration] = bar.tokens[point.index].split(':');
  return {order:bar.order, voice:bar.voice, pos:bar.starts[point.index], ticks:eventTicks(bar.source, point.index), pitch, pitches:notePitches(bar.source, point.index)};
}

function endpointProblem(positions, span) {
  if (!span || !['slur', 'tie'].includes(span.kind)) return 'Choose a slur or a tie.';
  const start = location(positions, span.start);
  const end = location(positions, span.end);
  if (!start || !end || start.pitch === 'R' || end.pitch === 'R') return 'Select two pitched notes.';
  if (start.voice !== end.voice) return 'Choose two notes in the same voice.';
  if (start.pos >= end.pos) return 'Choose an ending note after the starting note.';
  if (span.kind === 'tie') {
    if (end.pos !== start.pos + start.ticks || end.order - start.order > 1) return 'A tie needs two consecutive notes without a gap.';
    if (JSON.stringify([...start.pitches].sort()) !== JSON.stringify([...end.pitches].sort())) return 'A tie needs two notes of the same written pitch.';
  }
  return null;
}

function spanKey(span) {
  return JSON.stringify([span.kind, span.start.measureId, span.start.index, span.end.measureId, span.end.index]);
}

function excessSlurs(positions, spans) {
  // MusicXML has sixteen simultaneous slur numbers. Slurs ending on a note free
  // their numbers before any new slurs on that note need to be allocated.
  const intervals = [];
  for (const span of spans) {
    if (span.kind !== 'slur') continue;
    const start = location(positions, span.start);
    const end = location(positions, span.end);
    if (start && end) intervals.push({span, voice:start.voice, start:start.pos, end:end.pos});
  }
  intervals.sort((a, b) => a.voice - b.voice || a.start - b.start);
  const excess = new Set();
  let activeVoice = null, activeEnds = [];
  for (const {span, voice, start, end} of intervals) {
    // Each MusicXML part can reuse all sixteen slur numbers independently.
    if (activeVoice !== voice) { activeVoice = voice; activeEnds = []; }
    activeEnds = activeEnds.filter(position => position > start);
    if (activeEnds.length === 16) excess.add(span);
    else activeEnds.push(end);
  }
  return excess;
}

export function spanProblem(score, span) {
  const positions = measurePositions(score);
  const error = endpointProblem(positions, span);
  if (error) return error;
  const existing = score.spans || [];
  const key = spanKey(span);
  if (existing.some(other => spanKey(other) === key)) return 'These notes already have this marking.';
  if (span.kind === 'slur' && excessSlurs(positions, [...existing, span]).size) {
    return 'At most sixteen slurs can overlap at once.';
  }
  return null;
}

export function pruneSpans(score) {
  // Run once at the end of each editor transaction, after all notes have moved.
  const previous = score.spans || [];
  if (!previous.length) return 0;
  const positions = measurePositions(score);
  const seen = new Set();
  const valid = previous.filter(span => {
    if (endpointProblem(positions, span)) return false;
    const key = spanKey(span);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
  const excess = excessSlurs(positions, valid);
  const retained = valid.filter(span => !excess.has(span));
  setSpans(score, retained);
  return previous.length - retained.length;
}

function melodyEvents(positions, spans) {
  // Index valid continuations by endpoint, so ties in one lane cannot extend another lane's oscillator.
  const tiedEnds = new Map();
  for (const span of spans) {
    if (span.kind !== 'tie' || endpointProblem(positions, span)) continue;
    const {measureId, index} = span.end;
    if (!tiedEnds.has(measureId)) tiedEnds.set(measureId, new Set());
    tiedEnds.get(measureId).add(index);
  }
  const result = [], latest = new Map();
  for (const [measureId, bar] of positions) {
    for (const [i, token] of bar.tokens.entries()) {
      const [pitch, duration] = token.split(':');
      const ticks = eventTicks(bar.source, i);
      if (tiedEnds.get(measureId)?.has(i)) latest.get(bar.voice).ticks += ticks;
      else {
        const event = {pitch, ticks, start:bar.starts[i], voice:bar.voice};
        const pitches = notePitches(bar.source, i);
        if (pitches.length>1) event.pitches = pitches;
        latest.set(bar.voice, event);
        result.push(event);
      }
    }
  }
  return result.sort((a,b) => a.start - b.start || a.voice - b.voice);
}

function addChordMarks(pending, bar, start) {
  if (!bar.chords?.length) return -1;
  const voice = bar.voice ?? 1;
  if (!pending.has(voice)) pending.set(voice, []);
  const lane = pending.get(voice);
  // A later written fragment can supply a replacement at a tick also reachable
  // from the unfinished earlier fragment. Its first mark supersedes that lane's
  // remaining previewed changes, without discarding marks from parallel staves.
  const first = start + bar.chords[0].at;
  while (lane.length && lane.at(-1).start >= first) lane.pop();
  for (const {at, symbol} of bar.chords) lane.push({start:start + at, symbol});
  return lane.at(-1).start;
}

function finishChordMarks(pending, changes) {
  let lastMark = -1;
  for (const lane of pending.values()) {
    for (const {start, symbol} of lane) {
      if (!changes.has(start)) changes.set(start, new Set());
      changes.get(start).add(symbol);
      lastMark = Math.max(lastMark, start);
    }
  }
  pending.clear();
  return lastMark;
}

function harmonyTailEnd(lastMark, barStart, capacity, beat, open) {
  // Where no note specifies the ending, a closed bar holds through the meter.
  // An unfinished bar gives its final symbol one beat at most.
  const nextDownbeat = barStart + (Math.floor((lastMark - barStart) / capacity) + 1) * capacity;
  return open ? Math.min(lastMark + beat, nextDownbeat) : nextDownbeat;
}

function repeatPasses(groups) {
  const starts = [], rewind = new Map(), secondPass = new Set(), passes = [];
  let implicitStart = 0;
  groups.forEach(({primary}, i) => {
    if (primary.repeatStart) starts.push(i);
    if (primary.repeatEnd) {
      rewind.set(i, starts.pop() ?? implicitStart);
      implicitStart = i + 1;
    }
  });
  let first = 0, visits = 0;
  for (let i = 0; i < groups.length;) {
    // Deeply nested repeats can grow exponentially. Bound the audio schedule.
    if (++visits > Math.max(65536, 4 * groups.length)) throw Error('This nested repeat sequence is too long to play.');
    if (rewind.has(i) && !secondPass.has(i)) {
      passes.push([first, i + 1]);
      secondPass.add(i);
      first = i = rewind.get(i);
    } else {
      secondPass.delete(i);
      i++;
    }
  }
  passes.push([first, groups.length]);
  return passes;
}

function copyPass(events, from, to, offset, output) {
  // A single voice (or the harmony lane) has disjoint events in time order.
  let low = 0, high = events.length;
  while (low < high) {
    const mid = Math.floor((low + high) / 2);
    if (events[mid].start + events[mid].ticks <= from) low = mid + 1;
    else high = mid;
  }
  for (let i = low; i < events.length && events[i].start < to; i++) {
    const event = events[i], start = Math.max(from, event.start);
    const ticks = Math.min(to, event.start + event.ticks) - start;
    if (ticks > 0) output.push({...event, start:offset + start - from, ticks});
  }
}

export function buildPerformance(score) {
  const groups = voiceGroups(score);
  const positions = new Map(), pending = new Map(), changes = new Map();
  const barStarts = [];
  let duration = 0, barStart = 0;
  for (const [order, group] of groups.entries()) {
    const start = duration;
    barStarts.push(start);
    const beat = 16 / group.meter.beat_type, capacity = group.capacity;
    duration = positionGroup(positions, group, order, start);
    let groupLastMark = -1;
    for (const bar of group.bars) {
      groupLastMark = Math.max(groupLastMark, addChordMarks(pending, bar, start));
    }

    // A visual cut inside a bar has no musical duration. An open end between
    // separately stored fragments also preserves the elapsed beats in the bar.
    const open = group.primary.openEnd;
    if (open && order < groups.length - 1 && !groups[order+1].primary.meter && !groups[order+1].primary.repeatStart) {
      if (duration === start && groupLastMark >= start) {
        // A chord-only fragment has no note to advance the clock. Give the
        // last marking time to sound before the next written harmony.
        duration = harmonyTailEnd(groupLastMark, barStart, capacity, beat, true);
      }
      barStart += Math.floor((duration - barStart) / capacity) * capacity;
      continue;
    }

    const lastMark = finishChordMarks(pending, changes);
    if (lastMark >= duration) {
      duration = harmonyTailEnd(lastMark, barStart, capacity, beat, open);
    }
    barStart = duration;
  }

  // Harmony is printed on the ensemble. Simultaneous markings form one attack;
  // each harmony lasts until a new explicit change or the end of the score.
  const starts = [...changes.keys()].sort((a,b) => a-b);
  const harmony = starts.map((start, i) => ({
    start, ticks:(starts[i+1] ?? duration) - start, symbols:[...changes.get(start)],
  }));
  const melody = melodyEvents(positions, score.spans || []);
  const expression = performanceExpression(score, positions);
  const marked = expression.tempos.length || expression.holds.length;
  if (!groups.some(group => group.primary.repeatEnd)) return marked ? {melody, harmony, duration, ...expression} : {melody, harmony, duration};
  barStarts.push(duration);
  const lanes = new Map(), played = {melody:[], harmony:[], duration:0};
  for (const event of melody) {
    if (!lanes.has(event.voice)) lanes.set(event.voice, []);
    lanes.get(event.voice).push(event);
  }
  for (const [first, stop] of repeatPasses(groups)) {
    const from = barStarts[first], to = barStarts[stop];
    if (marked) {
      played.tempos ??= []; played.holds ??= [];
      const previous = expression.tempos.filter(mark => mark.start <= from).at(-1);
      played.tempos.push({start:played.duration,bpm:previous?.bpm ?? 120});
      for (const mark of expression.tempos.filter(mark => mark.start >= from && mark.start < to)) played.tempos.push({...mark,start:played.duration + mark.start - from});
      for (const mark of expression.holds.filter(mark => mark.start > from && mark.start <= to)) played.holds.push({...mark,start:played.duration + mark.start - from});
    }
    for (const lane of lanes.values()) copyPass(lane, from, to, played.duration, played.melody);
    copyPass(harmony, from, to, played.duration, played.harmony);
    played.duration += to - from;
  }
  played.melody.sort((a,b) => a.start-b.start || a.voice-b.voice);
  return played;
}

export function playbackTimeline(score) {
  return buildPerformance(score).melody;
}

export function playbackEvents(score) {
  const events = playbackTimeline(score);
  // Older monophonic callers use a sequential list. Linked scores need the explicit onset ticks.
  if (score.measures.some(bar => bar.startWith)) return events;
  return events.map(({pitch, ticks}) => ({pitch, ticks}));
}
