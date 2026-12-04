import {expressionBoundaries} from './expression.js';
import {durationTicks as lengths, eventPattern} from './durations.js';
import {dropSpansForMeasures, spliceTokens} from './music-edits.js';
import {addVoice, freshId, insertSlot, voiceGroups} from './voices.js';
import {barClefs} from './clefs.js';
import {staffForVoice} from './staff-groups.js';

// Positions on the server's timeline count sixteenths from the start of the logical bar.
export function boundaries(bar) {
  return expressionBoundaries(bar);
}

export function wholeBar(bar) {
  return {measure_id:bar.id, start:0, end:boundaries(bar).at(-1)};
}

// A scan walks musical starts, not the flat list of primary and secondary bars.
// Only explicitly selected bars authorize replacement of written or source-linked material.
export function planScanTargets(score, measureId, result, targets=[measureId], protectedIds=new Set()) {
  if (!result.bars?.length) throw Error('The scanner returned no notes.');
  const groups = voiceGroups(score);
  const first = groups.findIndex(g => g.bars.some(bar => bar.id === measureId));
  if (first < 0 || targets[0] !== measureId) throw Error('A mapped bar was removed. Select the passage again.');
  const voice = groups[first].bars.find(bar => bar.id === measureId).voice ?? 1;
  const laneAt = group => group?.bars.find(bar => (bar.voice ?? 1) === voice);
  if (!targets.every((id,i) => laneAt(groups[first+i])?.id === id)) {
    throw Error('Select consecutive whole bars in one voice to replace a passage.');
  }
  const clefs = barClefs(score), startingClef = clefs.get(measureId);
  const staff = staffForVoice(score,voice);
  const tiedAcrossBars = new Set((score.spans || []).filter(span =>
    span.kind === 'tie' && span.start.measureId !== span.end.measureId).map(span=>span.start.measureId));
  const slots = result.bars.map((batch,i) => {
    const group = groups[first+i], bar = laneAt(group), number = first+i+1;
    const meter = (group || groups.at(-1)).meter;
    const fitted = result.meters?.[Math.min(i, result.meters.length-1)];
    if (fitted ? meter.beats !== fitted.beats || meter.beat_type !== fitted.beat_type
               : meter.beats * 16 / meter.beat_type !== result.bar_ticks) {
      throw Error('The score meter changed. Scan this region again.');
    }
    const sibling = group?.bars.find(other => staffForVoice(score,other.voice ?? 1) === staff);
    if (sibling && clefs.get(sibling.id) !== startingClef) {
      throw Error('Voice '+voice+' changes clef at bar '+number+'. Scan each clef separately.');
    }
    if (bar && i >= targets.length) {
      const written = ['tokens','chords','fermatas','tempos','tuplets','noteheads','lyrics'].some(key=>bar[key]?.length);
      if (written || protectedIds.has(bar.id)) {
        throw Error('Bar '+number+' in voice '+voice+' already has music or a source mapping. Map the bars you want to replace, or choose another starting bar.');
      }
    }
    // A continuation is shared with the other voices. A newly placed note must
    // respect its boundary so editor cleanup never removes another staff's line break.
    const sameNotes = bar && bar.tokens.join(' ') === batch.tokens.join(' ');
    const ticks = boundaries(sameNotes ? bar : batch), end = ticks.at(-1);
    if (group?.primary.systemBreaks?.some(cut => cut < end && !ticks.includes(cut))) {
      throw Error('A scanned note crosses the existing line break in bar '+number+'. Adjust the passage before applying it.');
    }
    // Extending the common clock can open a gap in a different voice's existing tie.
    if (group?.bars.some(other => other !== bar && tiedAcrossBars.has(other.id) && end > boundaries(other).at(-1))) {
      throw Error('This scan would break a tie in another voice after bar '+number+'. Check the scanned bar durations.');
    }
    if (result.bars[i+1]?.tie_in?.includes(0) && group?.bars.some(other => other !== bar && boundaries(other).at(-1) > end)) {
      throw Error('The scanned tie would cross a silent gap after bar '+number+'. Check the pickup and destination bars.');
    }
    return {number, group, bar};
  });
  return {voice, firstNumber:first+1, lastNumber:first+slots.length, slots,
    appended:slots.filter(s=>!s.group).length, addedLanes:slots.filter(s=>s.group && !s.bar).length,
    reused:slots.filter(s=>s.bar).length};
}

export function applyScan(score, measureId, result, targets=[measureId], protectedIds=new Set()) {
  // Resolve every destination first, so a conflict late in the scan has no side effects.
  const plan = planScanTargets(score, measureId, result, targets, protectedIds);
  const replaced = plan.slots.filter(({bar}, i) => bar && bar.tokens.length &&
    bar.tokens.join(' ') !== result.bars[i].tokens.join(' ')).map(slot=>slot.bar.id);
  if (replaced.length) dropSpansForMeasures(score, replaced);
  let previousBar, previousNote;
  return result.bars.map((batch, i) => {
    const slot = plan.slots[i];
    let bar = slot.bar;
    if (!bar) {
      bar = slot.group ? addVoice(score, slot.group.primary.id, {id:freshId(), tokens:[]}, plan.voice)
                       : insertSlot(score, previousBar);
    }
    bar.tokens = batch.tokens.slice();
    const ties = new Set(batch.tie_in);
    bar.tokens.forEach((token, index) => {
      const end = {measureId:bar.id, index};
      if (ties.has(index) && previousNote && !score.spans?.some(span => span.kind==='tie' &&
          span.start.measureId===previousNote.measureId && span.start.index===previousNote.index &&
          span.end.measureId===bar.id && span.end.index===index)) {
        (score.spans ??= []).push({kind:'tie', start:previousNote, end});
      }
      previousNote = end;
    });
    previousBar = bar;
    return {...wholeBar(bar), barline:batch.barline};
  });
}

// Printed bar numbers count shared starts; the voice disambiguates each editable staff.
export function sourceBarIndex(score) {
  const groups = voiceGroups(score);
  const polyphonic = groups.some(group => group.bars.length > 1);
  const index = new Map();
  let tickOffset = 0;
  groups.forEach((group, i) => {
    // The source reviewer can override the editor's visible ending. A shorter voice,
    // an open line, or a pending continuation does not imply a barline after its last note.
    const end = Math.max(...group.bars.map(bar => boundaries(bar).at(-1)));
    const continues = group.primary.systemBreaks?.some(tick => tick >= end);
    const closingTick = !end || group.primary.openEnd || continues ? null : end;
    for (const bar of group.bars) {
      const voice=bar.voice ?? 1;
      const label='Bar '+(i+1)+(polyphonic ? ' · '+sourceVoiceName(score,voice) : '');
      index.set(bar.id, {bar,label,closingTick,group,tickOffset});
    }
    // Parallel voice bars share one onset, including pickups and an empty bar.
    tickOffset += end || group.capacity;
  });
  return index;
}

// Keep numeric voice IDs visible even when two parts have the same display name.
export function sourceVoiceName(score, voice) {
  const name=score.voiceNames?.[voice], number='Voice '+voice;
  return name && name!==number ? number+' · '+name : number;
}

export function mappedVoices(score, ranges) {
  const ids=new Set(ranges.map(range=>range.measure_id));
  return new Set(score.measures.filter(bar=>ids.has(bar.id)).map(bar=>bar.voice ?? 1));
}

// Project a crop's selected beats onto other voices at the same musical starts.
// Notes intersecting an edge are included whole because supervision uses written events.
export function overlappingVoiceChoices(score, ranges, index=sourceBarIndex(score)) {
  const windowsByGroup=new Map(), voices=new Set(), choices=new Map();
  for (const range of ranges) {
    const item=index.get(range.measure_id);
    if (!item) continue;
    const {bar,group,closingTick}=item;
    voices.add(bar.voice ?? 1);
    if (!windowsByGroup.has(group)) windowsByGroup.set(group,[]);
    windowsByGroup.get(group).push({range,bar,closingTick});
  }
  for (const [{bars},windows] of windowsByGroup) {
    const fullBlank=windows.every(({bar})=>!bar.tokens.length);
    const whole=windows.some(({range,bar})=>range.start===0 && range.end===wholeBar(bar).end);
    const printedEnd=windows.some(({range,closingTick})=>range.barline ?? (range.end===closingTick));
    for (const bar of bars) {
      const voice=bar.voice ?? 1;
      if (voices.has(voice)) continue;
      const sameStaff=windows.some(w=>staffForVoice(score,w.bar.voice ?? 1)===staffForVoice(score,voice));
      const ticks=boundaries(bar), additions=[];
      if (!bar.tokens.length && whole) {
        // An unwritten lane is a possible annotation for a whole bar; never invent rests.
        additions.push(wholeBar(bar));
      }
      for (let i=0;i<bar.tokens.length;i++) {
        const start=ticks[i], end=ticks[i+1];
        if (!fullBlank && !windows.some(({range})=>start<range.end && range.start<end)) continue;
        // A held note may intersect two disjoint windows; emit it once.
        if (additions.at(-1)?.end===start) additions.at(-1).end=end;
        else additions.push({measure_id:bar.id,start,end,barline:false});
      }
      if (!additions.length) continue;
      const final=additions.at(-1);
      if (bar.tokens.length && final.end===ticks.at(-1)) final.barline=printedEnd;
      if (!choices.has(voice)) choices.set(voice,{voice,sameStaff:false,ranges:[]});
      const choice=choices.get(voice);
      choice.sameStaff ||= sameStaff;
      choice.ranges.push(...additions);
    }
  }
  return [...choices.values()].sort((a,b)=>Number(b.sameStaff)-Number(a.sameStaff) || a.voice-b.voice);
}

// Extend the chosen part at its next unlabelled event. Wrap to an earlier gap
// when this part is already mapped through its last bar.
export function nextVoiceRange(score, ranges, voice) {
  const bars=score.measures.filter(bar=>(bar.voice ?? 1)===voice);
  const selected=new Map();
  for (const range of ranges) {
    if (!selected.has(range.measure_id)) selected.set(range.measure_id,[]);
    selected.get(range.measure_id).push(range);
  }
  const last=bars.findLastIndex(bar=>selected.has(bar.id));
  const lastEnd=last<0?0:Math.max(...selected.get(bars[last].id).map(range=>range.end));
  const available=[];
  for (const [i,bar] of bars.entries()) {
    const used=selected.get(bar.id) || [], ticks=boundaries(bar);
    if (!bar.tokens.length && !used.length) available.push({i,range:wholeBar(bar)});
    for (let n=0;n<bar.tokens.length;n++) {
      const start=ticks[n],end=ticks[n+1];
      if (used.some(range=>start<range.end && range.start<end)) continue;
      const previous=available.at(-1);
      if (previous?.i===i && previous.range.end===start) previous.range.end=end;
      else available.push({i,range:{measure_id:bar.id,start,end}});
    }
  }
  return (available.find(({i,range})=>i>last || (i===last && range.start>=lastEnd)) || available[0])?.range;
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
  // A shorter or silent voice still owns a whole editable bar at this shared start.
  const groups = voiceGroups(score);
  const first = groups.findIndex(g => g.bars.some(bar=>bar.id === ranges[0].measure_id));
  if (first < 0) return [];
  const voice = groups[first].bars.find(bar=>bar.id === ranges[0].measure_id).voice ?? 1;
  const whole = ranges.every((r,i) => {
    const bar = groups[first+i]?.bars.find(bar=>(bar.voice ?? 1) === voice);
    return bar?.id === r.measure_id && r.start === 0 && r.end === wholeBar(bar).end;
  });
  return whole ? ranges.map(r => r.measure_id) : [];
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
  // Each measure ID identifies one voice. Other voices can cover the same beats.
  const bars=new Map(score.measures.map((bar,index)=>[bar.id,{bar,index}]));
  if (!ranges.length) throw Error('Add a bar range to this region.');
  for (const range of ranges) {
    const item=bars.get(range.measure_id);
    if (!item) throw Error('A mapped bar was removed. Choose its replacement or remove the range.');
    const ticks=boundaries(item.bar);
    if (!ticks.includes(range.start) || !ticks.includes(range.end) ||
        (item.bar.tokens.length ? range.start>=range.end : range.start!==0 || range.end!==0)) {
      throw Error('Choose the first and last written event for each range.');
    }
  }
  const result=[...ranges].sort((a,b)=>bars.get(a.measure_id).index-bars.get(b.measure_id).index || a.start-b.start);
  for (const [i,range] of result.entries()) {
    const before=result[i-1];
    if (before?.measure_id===range.measure_id && (before.end>range.start || before.start===range.start)) {
      throw Error('Two ranges overlap in the same voice and bar. Adjust an endpoint or remove the duplicate range.');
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
