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

function measurePositions(score) {
  const positions = new Map();
  let first = 0;
  score.measures.forEach((bar, order) => {
    positions.set(bar.id, {tokens: bar.tokens, order, first});
    first += bar.tokens.length;
  });
  return positions;
}

function location(positions, point) {
  const bar = positions.get(point?.measureId);
  if (!bar || !Number.isInteger(point.index) || point.index < 0 || point.index >= bar.tokens.length) return null;
  return {order: bar.order, pos: bar.first + point.index, pitch: bar.tokens[point.index].split(':')[0]};
}

function endpointProblem(positions, span) {
  if (!span || !['slur', 'tie'].includes(span.kind)) return 'Choose a slur or a tie.';
  const start = location(positions, span.start);
  const end = location(positions, span.end);
  if (!start || !end || start.pitch === 'R' || end.pitch === 'R') return 'Select two pitched notes.';
  if (start.pos >= end.pos) return 'Choose an ending note after the starting note.';
  if (span.kind === 'tie') {
    if (end.pos !== start.pos + 1 || end.order - start.order > 1) return 'A tie needs two consecutive notes.';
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
    if (start && end) intervals.push({span, start: start.pos, end: end.pos});
  }
  intervals.sort((a, b) => a.start - b.start);
  const excess = new Set();
  let activeEnds = [];
  for (const {span, start, end} of intervals) {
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

export function playbackEvents(score) {
  const lengths = {w: 16, h: 8, q: 4, e: 2, s: 1};
  const positions = measurePositions(score);
  const tiedEnds = new Set();
  for (const span of score.spans || []) {
    if (span.kind === 'tie' && !endpointProblem(positions, span)) {
      tiedEnds.add(location(positions, span.end).pos);
    }
  }
  // A tie extends the current sound, including the middle of a chain. A slur
  // spans separately articulated pitches and does not change note durations.
  const result = [];
  let position = 0;
  for (const measure of score.measures) {
    for (const token of measure.tokens) {
      const [pitch, duration] = token.split(':');
      if (tiedEnds.has(position)) result.at(-1).ticks += lengths[duration];
      else result.push({pitch, ticks: lengths[duration]});
      position++;
    }
  }
  return result;
}
