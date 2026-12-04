import {barClefs} from './clefs.js';
import {addVoice, freshId, groupForBar, insertSlot, linkVoice, unlinkVoice, voiceGroups} from './voices.js';

// Keep event identities when arranging an existing score. Missing parts begin as editable empty bars.
export function arrangeFourVoices(score) {
  const groups = voiceGroups(score), clefs = barClefs(score);
  const extra = new Set(), previous = new Map();
  let sharedClef = score.clef || 'treble';
  const measures = [];
  for (const [index, group] of groups.entries()) {
    const lanes = new Map(group.bars.map(bar => [bar.voice || 1, bar]));
    const upper = lanes.get(3), lower = lanes.get(4);
    if (upper && lower && clefs.get(upper.id) !== clefs.get(lower.id)) {
      throw Error('Bar '+(index+1)+' has different clefs in voices 3 and 4. Set them to the same clef before sharing their staff.');
    }
    sharedClef = (upper && clefs.get(upper.id)) || (lower && clefs.get(lower.id)) || sharedClef;
    for (const voice of [2, 3, 4]) {
      if (!lanes.has(voice)) lanes.set(voice, {id:freshId(), startWith:group.primary.id, voice, tokens:[]});
      if (voice >= 3) {
        const bar = lanes.get(voice);
        if (sharedClef !== (previous.get(voice) || score.clef || 'treble')) bar.clef = sharedClef;
        else delete bar.clef;
        previous.set(voice, sharedClef);
      }
    }
    for (const [voice,bar] of [...lanes].sort(([a],[b]) => a-b)) {
      if (voice > 4) extra.add(voice);
      measures.push(bar);
    }
  }
  score.measures = measures;
  score.staffGroups = [[1], [2], [3,4], ...[...extra].sort((a,b)=>a-b).map(n=>[n])];
  delete score.sharedStaff;
}

// Empty bars inserted for the preset can make room for an existing voice. Source-linked
// bars and written markings keep their identities even when there are no notes in them.
export function emptyLane(bar, protectedIds) {
  return !protectedIds.has(bar.id) && !bar.tokens.length &&
    Object.keys(bar).every(key => ['id','startWith','voice','tokens','clef'].includes(key));
}

export function movableLane(group, bar, protectedIds) {
  return bar !== group.primary || group.bars.slice(1).every(other=>emptyLane(other, protectedIds));
}

export function alignVoiceBar(score, movingId, anchorId, lane, protectedIds = new Set()) {
  const source = groupForBar(score, movingId), target = groupForBar(score, anchorId);
  const moving = source.bars.find(bar => bar.id === movingId);
  if (source.primary === target.primary) throw Error('Choose a bar with a different starting line.');
  if (!movableLane(source, moving, protectedIds)) throw Error('Move the other written voices first, or select a single linked voice to align.');
  const occupied = target.bars.find(bar => (bar.voice || 1) === lane);
  if (occupied && !emptyLane(occupied,protectedIds)) throw Error('That voice already has music or a source mapping at this barline.');
  const originalLane = moving.voice;
  const remove = new Set(occupied ? [occupied.id] : []);
  if (moving === source.primary) source.bars.slice(1).forEach(bar => remove.add(bar.id));
  const clefs = barClefs(score);
  const staff = score.sharedStaff ? target.bars : target.bars.filter(bar=>
    score.staffGroups?.some(voices=>voices.includes(lane) && voices.includes(bar.voice || 1)));
  const targetClef = staff.length ? clefs.get(staff[0].id) : clefs.get(movingId);
  // A moved bar uses the destination staff's clef; written pitches and source IDs stay stable.
  score.measures = score.measures.filter(bar=>!remove.has(bar.id));
  const bar = linkVoice(score,movingId,anchorId,lane);
  if (originalLane && score.staffGroups?.flat().includes(originalLane)) {
    // Relocating one part leaves that named voice writable at its former start.
    const empty = addVoice(score,source.primary.id,{id:occupied?.id || freshId(),tokens:[]},originalLane);
    clefs.set(empty.id,clefs.get(movingId));
  }
  const previous = new Map();
  for (const item of score.measures) {
    // Removing a bar with a clef change must not alter an untouched later staff.
    const voice = item.voice || 1, initial = previous.get(voice) || score.clef || 'treble';
    const chosen = item === bar ? targetClef : clefs.get(item.id);
    if (chosen !== initial) item.clef = chosen;
    else delete item.clef;
    previous.set(voice,chosen);
  }
  return bar;
}

export function separateVoiceBar(score, barId) {
  const group = groupForBar(score,barId), bar = group.bars.find(lane=>lane.id===barId);
  if (!bar.voice || !score.staffGroups?.flat().includes(bar.voice)) return unlinkVoice(score,barId);
  // Start this voice at a later barline while preserving its notes, name and mapped ID.
  // Exchange its empty slot with its old position so both ensemble bars stay writable.
  const blank = insertSlot(score,bar);
  const oldPosition = score.measures.indexOf(bar), newPosition = score.measures.indexOf(blank);
  const nextStart = blank.startWith;
  blank.startWith = bar.startWith;
  bar.startWith = nextStart;
  if (bar.clef) blank.clef = bar.clef;
  score.measures[oldPosition] = blank;
  score.measures[newPosition] = bar;
  return bar;
}
