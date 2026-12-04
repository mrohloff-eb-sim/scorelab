import {expressionBoundaries} from './expression.js';
import {durationTicks as lengths, eventPattern} from './durations.js';
import {dropSpansForMeasures, spliceTokens} from './music-edits.js';
import {insertSlot, voiceGroups} from './voices.js';

// Positions on the server's timeline count sixteenths from the start of the logical bar.
export function boundaries(bar) {
  return expressionBoundaries(bar);
}

export function wholeBar(bar) {
  return {measure_id:bar.id, start:0, end:boundaries(bar).at(-1)};
}

export function applyScan(score, measureId, result, targets=[measureId]) {
  if (!result.bars.length) throw Error('The scanner returned no notes.');
  const existing = targets.map(id => score.measures.find(b => b.id === id));
  if (targets[0] !== measureId || existing.some(b => !b)) {
    throw Error('A mapped bar was removed. Select the passage again.');
  }
  const groups = voiceGroups(score);
  const meters = new Map(groups.flatMap(group => group.bars.map(bar => [bar.id, group.meter])));
  for (let i=0; i<result.bars.length; i++) {
    const target = existing[Math.min(i, existing.length-1)];
    const meter = meters.get(target.id), fitted = result.meters?.[Math.min(i, result.meters.length-1)];
    if (fitted ? meter.beats !== fitted.beats || meter.beat_type !== fitted.beat_type
               : meter.beats * 16 / meter.beat_type !== result.bar_ticks) {
      throw Error('The score meter changed. Scan this region again.');
    }
  }
  let bar = existing[0];
  let previous;
  return result.bars.map((batch, i) => {
    bar = existing[i] || insertSlot(score, bar, batch.tokens.slice());
    if (bar.tokens.join(' ') !== batch.tokens.join(' ')) {
      dropSpansForMeasures(score, [bar.id]);
      bar.tokens = batch.tokens.slice();
    }
    const ties = new Set(batch.tie_in);
    bar.tokens.forEach((token, index) => {
      const end = {measureId:bar.id, index};
      if (ties.has(index)) (score.spans ??= []).push({kind:'tie', start:previous, end});
      previous = end;
    });
    return {...wholeBar(bar), barline:batch.barline};
  });
}

// Printed bar numbers count shared starts; the voice disambiguates each editable staff.
export function sourceBarIndex(score) {
  const groups = voiceGroups(score);
  const polyphonic = groups.some(group => group.bars.length > 1);
  const index = new Map();
  groups.forEach((group, i) => {
    // The source reviewer can override the editor's visible ending. A shorter voice,
    // an open line, or a pending continuation does not imply a barline after its last note.
    const end = Math.max(...group.bars.map(bar => boundaries(bar).at(-1)));
    const continues = group.primary.systemBreaks?.some(tick => tick >= end);
    const closingTick = !end || group.primary.openEnd || continues ? null : end;
    for (const bar of group.bars) {
      const label = 'Bar '+(i+1)+(polyphonic ? ' · Voice '+(bar.voice ?? 1) : '');
      index.set(bar.id, {bar,label,closingTick});
    }
  });
  return index;
}

function voiceRuns(score) {
  // A melody may cross a barline only if its next voice bar begins immediately.
  // Implicit silence from an absent or shorter part separates scanner phrases.
  const last = new Map(), runs = [];
  voiceGroups(score).forEach(({bars}, slot) => {
    const durations = bars.map(bar => boundaries(bar).at(-1));
    const longest = Math.max(...durations);
    bars.forEach((bar, i) => {
      const voice = bar.voice ?? 1, previous = last.get(voice);
      let run = previous?.bars;
      if (!previous || previous.slot + 1 !== slot || previous.short) {
        run = [];
        runs.push(run);
      }
      run.push(bar);
      last.set(voice, {bars:run, slot, short:durations[i] < longest});
    });
  });
  return runs;
}

export function wholeScanTargets(score, ranges) {
  if (!ranges.length) return [];
  for (const run of voiceRuns(score)) {
    const first = run.findIndex(bar => bar.id === ranges[0].measure_id);
    if (first < 0) continue;
    const whole = ranges.every((r,i) => {
      const bar = run[first+i];
      return bar?.id === r.measure_id && r.start === 0 && r.end === wholeBar(bar).end;
    });
    if (whole) return ranges.map(r => r.measure_id);
  }
  return [];
}

export function describeRange(score, range, index = sourceBarIndex(score)) {
  const item = index.get(range.measure_id);
  if (!item) return 'Removed bar';
  const ticks = boundaries(item.bar);
  const first = ticks.indexOf(range.start), last = ticks.indexOf(range.end);
  const label = item.label;
  if (first < 0 || last < 0) return label+' · review positions';
  if (first === 0 && last === ticks.length - 1) return label;
  return `${label} · ${first+1 === last ? 'event '+last : 'events '+(first+1)+'–'+last}`;
}

export function covers(range, bar, index) {
  if (!bar || range.measure_id !== bar.id) return false;
  if (index < 0) return true;
  const at = boundaries(bar)[index];
  return range.start <= at && at < range.end;
}

// Partial replacements keep all untargeted events, their durations and their span endpoints.
// A CTC result can only be distributed across ranges when their written durations agree.
export function applySnippet(score, ranges, prediction) {
  const next = new Map();
  for (const run of voiceRuns(score)) {
    run.slice(1).forEach((bar, i) => next.set(run[i].id, bar.id));
  }
  for (let i=1; i<ranges.length; i++) {
    const before = ranges[i-1], after = ranges[i];
    const bar = score.measures.find(member => member.id === before.measure_id);
    const contiguous = before.measure_id === after.measure_id ? before.end === after.start :
      bar && next.get(bar.id) === after.measure_id && before.end === boundaries(bar).at(-1) && after.start === 0;
    if (!contiguous) throw Error('Apply a melody suggestion to a continuous passage in one voice.');
  }
  const tokens = prediction.filter(token => token !== '|');
  const widths = tokens.map(token => {
    if (!eventPattern.test(token)) throw Error('This result contains unsupported notation.');
    return lengths[token.split(':')[1]];
  });
  let cursor = 0;
  const edits = ranges.map(range => {
    const bar = score.measures.find(bar => bar.id === range.measure_id);
    if (!bar) throw Error('This bar was removed. Update the range first.');
    const ticks = boundaries(bar), first = ticks.indexOf(range.start), last = ticks.indexOf(range.end);
    if (first < 0 || last <= first) throw Error('Select a range of written notes or rests.');
    const start = cursor, duration = range.end - range.start;
    let total = 0;
    while (cursor < widths.length && total < duration) total += widths[cursor++];
    if (total !== duration) throw Error('The suggested rhythm does not fit the mapped range. Review the notes in the editor.');
    return {barId:bar.id, first, count:last-first, tokens:tokens.slice(start,cursor)};
  });
  if (cursor !== tokens.length) throw Error('The suggestion contains more music than the mapped ranges.');
  for (const edit of edits.reverse()) {
    // Identical notes keep their original tie and slur endpoints.
    const bar=score.measures.find(bar=>bar.id===edit.barId);
    if(edit.count!==edit.tokens.length || edit.tokens.some((token,i)=>bar.tokens[edit.first+i]!==token)) {
      spliceTokens(score, edit.barId, edit.first, edit.count, ...edit.tokens);
    }
  }
}

export function orderedRanges(score, ranges) {
  // Allow gaps between linked phrases; overlapping supervision belongs in separate image regions.
  const bars = new Map(score.measures.map((bar, i) => [bar.id, i]));
  const result = [...ranges].sort((a,b) => bars.get(a.measure_id)-bars.get(b.measure_id) || a.start-b.start);
  for (const [i, range] of result.entries()) {
    const before = result[i-1];
    if (before?.measure_id === range.measure_id && (before.end > range.start || before.start === range.start)) {
      throw Error('Ranges in one region overlap. Adjust the endpoints or use a second image region.');
    }
  }
  return result;
}

// The recognizer currently emits these spelled pitches in octaves 4 and 5.
const scannerToken = /^(?:(?:C|C#|Db|D|D#|Eb|E|F|F#|Gb|G|G#|Ab|A|A#|Bb|B)[45]|R):[eqh]$/;

export function matchPassages(score, prediction, limit=12) {
  // Match written tokens and internal barlines literally. When the crop ends on the
  // last note, the final barline is visible only if the scanner actually read it.
  const found={count:0, passages:[]};
  if (!prediction.length || prediction[0]==='|') return found;
  if (prediction.some((token,i)=>token==='|' ? prediction[i-1]==='|' : !scannerToken.test(token))) return found;
  const stream=[];
  for(const run of voiceRuns(score)) {
    stream.push({value:null});  // A prediction can never match across voices or silent slots.
    for (const bar of run) {
      const ticks=boundaries(bar);
      bar.tokens.forEach((value,i)=>stream.push({value, id:bar.id, start:ticks[i], end:ticks[i+1]}));
      stream.push({value:'|',id:bar.id});
    }
  }
  // Prefix lengths find repeated motifs in linear time, including self-overlapping matches.
  const prefix=Array(prediction.length).fill(0);
  for(let i=1,j=0;i<prediction.length;i++) {
    while(j && prediction[i]!==prediction[j])j=prefix[j-1];
    if(prediction[i]===prediction[j])j++;
    prefix[i]=j;
  }
  for(let i=0,j=0;i<stream.length;i++) {
    while(j && stream[i].value!==prediction[j])j=prefix[j-1];
    if(stream[i].value===prediction[j])j++;
    if(j!==prediction.length)continue;
    found.count++;
    if(found.passages.length<limit) {
      const ranges=[];
      for(const event of stream.slice(i-j+1,i+1)) {
        if(event.value==='|') { ranges.at(-1).barline=true; continue; }
        if(ranges.at(-1)?.measure_id!==event.id)ranges.push({measure_id:event.id,start:event.start,end:event.end,barline:false});
        else ranges.at(-1).end=event.end;
      }
      found.passages.push(ranges);
    }
    j=prefix[j-1];
  }
  return found;
}

export function matchScan(score, result) {
  const visible = matchPassages(score, result.observed_tokens);
  if (visible.count || result.bars.some(b => b.tie_in.length) ||
      result.tokens.join(' ') === result.observed_tokens.join(' ')) return visible;
  const fitted = matchPassages(score, result.tokens);
  for (const passage of fitted.passages) {
    passage.forEach((range,i) => { range.barline = result.bars[i].barline; });
  }
  return fitted;
}
