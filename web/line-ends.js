import {boundaries} from './region-ranges.js';
import {voiceGroups} from './voices.js';

// A line may pass through silence, but every sounding note or rest stays on one staff.
function allowedBreak(lanes, tick, capacity) {
  return Number.isInteger(tick) && tick > 0 && tick < capacity &&
    lanes.every(ticks => tick >= ticks.at(-1) || ticks.includes(tick));
}

export function continuationControl(group, bar, selection, capacity) {
  const tick = selection.index < 0 ? selection.fragmentStart : boundaries(bar)[selection.index+1];
  if (tick && group.primary.systemBreaks?.includes(tick)) {
    return {tick, remove:true, hint:'Join the two fragments of this bar.'};
  }
  if (!tick) return {hint:'Select the note or rest that should end the line.'};
  if (tick >= capacity) return {hint:'This event ends the bar. Use Open line end to hide its closing barline.'};
  if (!allowedBreak(group.bars.map(boundaries),tick,capacity)) {
    return {hint:'Choose a boundary shared by all sounding voices.'};
  }
  return {tick, remove:false, hint:'Continue this musical bar on another staff line after the selected event.'};
}

export function toggleContinuation(primary, tick) {
  const cuts=primary.systemBreaks || [];
  const next=cuts.includes(tick) ? cuts.filter(t=>t!==tick) : [...cuts,tick].sort((a,b)=>a-b);
  if (next.length) primary.systemBreaks=next;
  else delete primary.systemBreaks;
}

export function pruneContinuations(score) {
  // After duration, meter or voice edits, keep all breaks still possible at their saved ticks.
  const capacity=score.beats*16/score.beat_type;
  let removed=0;
  for (const {primary,bars} of voiceGroups(score)) {
    if (!primary.systemBreaks?.length) continue;
    const lanes=bars.map(boundaries);
    const next=primary.systemBreaks.filter(tick=>allowedBreak(lanes,tick,capacity));
    removed+=primary.systemBreaks.length-next.length;
    if (next.length) primary.systemBreaks=next;
    else delete primary.systemBreaks;
  }
  return removed;
}

export function restsUntilFragment(primary, written, fragmentStart) {
  // A shorter voice may need explicit silence before a note placed on a later line.
  // Split padding at intervening line breaks as one long rest there would straddle a cut.
  if (!fragmentStart || written>=fragmentStart) return [];
  const rests=[];
  for (const stop of primary.systemBreaks || []) {
    if (stop>written && stop<=fragmentStart) {
      for (const [ticks,duration] of [[16,'w'],[8,'h'],[4,'q'],[2,'e'],[1,'s']]) {
        while (written+ticks<=stop) { rests.push('R:'+duration); written+=ticks; }
      }
    }
  }
  return rests;
}
