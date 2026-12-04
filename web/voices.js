// Each time slot starts with its primary bar. Linked bars follow it in voice order.
// IDs stay attached to their written music, including source crops and note endpoints.
export function voiceGroups(score) {
  const groups = [];
  let meter = {beats:score.beats ?? 4, beat_type:score.beat_type ?? 4};
  for (const bar of score.measures) {
    if (bar.startWith) groups.at(-1).bars.push(bar);
    else {
      meter = bar.meter ?? meter;
      groups.push({primary:bar, bars:[bar], meter, capacity:meter.beats * 16 / meter.beat_type});
    }
  }
  return groups;
}

export function groupForBar(score, barId) {
  const group = voiceGroups(score).find(group => group.bars.some(bar => bar.id === barId));
  if (!group) throw Error('This bar is no longer in the score.');
  return group;
}

export function nextVoice(group) {
  const used = new Set(group.bars.map(bar => bar.voice ?? 1));
  let lane = 2;
  while (used.has(lane)) lane++;
  return lane;
}

function checkLane(group, lane, movingId) {
  if (!Number.isSafeInteger(lane) || lane < 2) throw Error('Use a whole voice number of 2 or higher.');
  if (group.bars.some(bar => bar.voice === lane && bar.id !== movingId)) {
    throw Error('That voice already has a bar at this start line.');
  }
}

function insertLinked(score, primary, bar, lane) {
  // Insert before the first higher lane or before the next timeline slot.
  let i = score.measures.indexOf(primary) + 1;
  while (score.measures[i]?.startWith === primary.id && score.measures[i].voice < lane) i++;
  delete bar.newSystem;
  delete bar.joinPrevious;
  // Linked staves share their layout. The editor checks merged cuts against all voices.
  if(bar.openEnd)primary.openEnd=true;
  if(bar.systemBreaks)primary.systemBreaks=[...new Set([...(primary.systemBreaks || []),...bar.systemBreaks])].sort((a,b)=>a-b);
  if (bar.meter && primary !== score.measures[0]) primary.meter = bar.meter;
  if (bar.repeatStart) primary.repeatStart = true;
  if (bar.repeatEnd) primary.repeatEnd = true;
  if (primary.repeatEnd) delete primary.openEnd;
  delete bar.meter;
  delete bar.repeatStart;
  delete bar.repeatEnd;
  delete bar.openEnd;
  delete bar.systemBreaks;
  bar.startWith = primary.id;
  bar.voice = lane;
  score.measures.splice(i, 0, bar);
  return bar;
}

export function addVoice(score, targetBarId, emptyBar, lane) {
  const group = groupForBar(score, targetBarId);
  if (!emptyBar?.id || score.measures.some(bar => bar.id === emptyBar.id)) throw Error('The new bar needs its own ID.');
  lane ??= nextVoice(group);
  checkLane(group, lane);
  return insertLinked(score, group.primary, emptyBar, lane);
}

export function linkVoice(score, movingBarId, targetBarId, lane) {
  const source = groupForBar(score, movingBarId), target = groupForBar(score, targetBarId);
  const bar = source.bars.find(bar => bar.id === movingBarId);
  if (movingBarId === targetBarId || bar === target.primary) throw Error('Choose a different bar to join this start line.');
  if (bar === source.primary && source.bars.length > 1) throw Error('Unlink the other voices from this bar before moving it.');
  lane ??= target.primary === source.primary ? bar.voice : nextVoice(target);
  checkLane(target, lane, movingBarId);
  if (bar.meter && (bar.meter.beats !== target.meter.beats || bar.meter.beat_type !== target.meter.beat_type)) {
    throw Error('Bars sharing a start line need the same time signature.');
  }
  const index = score.measures.indexOf(bar);
  const next = score.measures[index + 1];
  // The music remaining after a moved line-start keeps its explicit wrap.
  if (bar.newSystem && next && !next.startWith) {next.newSystem = true;delete next.joinPrevious;}
  if (bar.meter && next && !next.startWith && !next.meter) next.meter = bar.meter;
  score.measures.splice(index, 1);
  delete score.measures[0].newSystem;
  delete score.measures[0].joinPrevious;
  return insertLinked(score, target.primary, bar, lane);
}

export function unlinkVoice(score, barId) {
  const group = groupForBar(score, barId);
  const bar = group.bars.find(bar => bar.id === barId);
  if (bar === group.primary) throw Error('Choose a linked voice to move after this group.');
  score.measures.splice(score.measures.indexOf(bar), 1);
  const after = score.measures.indexOf(group.primary) + group.bars.length - 1;
  delete bar.startWith;
  delete bar.voice;
  score.measures.splice(after, 0, bar);
  return bar;
}

export function removeVoiceBar(score, barId) {
  const group = groupForBar(score, barId);
  const bar = group.bars.find(bar => bar.id === barId);
  if (score.spans?.length) {
    score.spans = score.spans.filter(span => span.start.measureId !== barId && span.end.measureId !== barId);
    if (!score.spans.length) delete score.spans;
  }
  if (score.measures.length === 1 || (bar === group.primary && group.bars.length > 1)) {
    // Retain the shared starting line so a lower voice and its ties stay in their original lane.
    bar.tokens = [];
    delete bar.chords;
    delete bar.fermatas;
    delete bar.tempos;
    delete bar.tuplets;
    delete bar.noteheads;
    delete bar.lyrics;
    if (score.measures.length === 1) delete bar.newSystem;
    return bar;
  }
  const i = score.measures.indexOf(bar);
  score.measures.splice(i, 1);
  if (bar !== group.primary) return group.primary;
  const following = score.measures[i];
  if (bar.meter && following && !following.meter) following.meter = bar.meter;
  if (i === 0 && following?.meter) {
    Object.assign(score, following.meter);
    delete following.meter;
  }
  if (bar.newSystem && following && i > 0) {following.newSystem = true;delete following.joinPrevious;}
  delete score.measures[0].newSystem;
  delete score.measures[0].joinPrevious;
  return following ?? score.measures.at(-1);
}

export const freshId = () => 'm-'+(globalThis.crypto?.randomUUID?.() || Date.now().toString(36)+'-'+Math.random().toString(36).slice(2));

export function insertSlot(score,after,tokens=[]) {
  // Insert after every simultaneous voice. A continuation of a secondary voice
  // keeps its lane and gets an empty primary staff at the same musical instant.
  const group=groupForBar(score,after.id);
  const position=score.measures.indexOf(group.bars.at(-1))+1;
  const primary={id:freshId(),tokens:after.voice ? [] : tokens};
  score.measures.splice(position,0,primary);
  // A configured ensemble continues on every new bar, including bars inserted by a scan.
  const configured = new Set(score.staffGroups?.flat() || []);
  if (after.voice) configured.add(after.voice);
  const lanes = [...configured].filter(n=>n>1).sort((a,b)=>a-b);
  const voices = lanes.map(voice=>({id:freshId(), startWith:primary.id, voice, tokens:voice===after.voice ? tokens : []}));
  score.measures.splice(position+1,0,...voices);
  return voices.find(bar=>bar.voice===after.voice) || primary;
}
