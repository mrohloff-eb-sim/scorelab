import {voiceGroups} from './voices.js';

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

const tickLengths = {w:16, h:8, q:4, e:2, s:1};

function positionGroup(positions, group, order, start) {
  // All voices share the onset. The longest written voice determines their next entrance.
  let end = start;
  for (const bar of group.bars) {
    let time = start;
    const starts = bar.tokens.map(token => {
      const onset = time;
      time += tickLengths[token.split(':')[1]];
      return onset;
    });
    positions.set(bar.id, {tokens:bar.tokens, starts, order, voice:bar.voice ?? 1});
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
  return {order:bar.order, voice:bar.voice, pos:bar.starts[point.index], ticks:tickLengths[duration], pitch};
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
    if (start.pitch !== end.pitch) return 'A tie needs two notes of the same written pitch.';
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
      const ticks = tickLengths[duration];
      if (tiedEnds.get(measureId)?.has(i)) latest.get(bar.voice).ticks += ticks;
      else {
        const event = {pitch, ticks, start:bar.starts[i], voice:bar.voice};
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

export function buildPerformance(score) {
  const beat = 16 / (score.beat_type ?? 4);
  const capacity = (score.beats ?? 4) * beat;
  const groups = voiceGroups(score);
  const positions = new Map(), pending = new Map(), changes = new Map();
  let duration = 0, barStart = 0;
  for (const [order, group] of groups.entries()) {
    const start = duration;
    duration = positionGroup(positions, group, order, start);
    let groupLastMark = -1;
    for (const bar of group.bars) {
      groupLastMark = Math.max(groupLastMark, addChordMarks(pending, bar, start));
    }

    // A visual cut inside a bar has no musical duration. An open end between
    // separately stored fragments also preserves the elapsed beats in the bar.
    const open = group.primary.openEnd;
    if (open && order < groups.length - 1) {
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
  return {melody:melodyEvents(positions, score.spans || []), harmony, duration};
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
