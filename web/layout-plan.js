import {barClefs, writeBarClefs} from './clef-state.js';
import {physicalStaves} from './staff-groups.js';
import {freshId, voiceGroups} from './voices.js';

// Include reserved and named parts when opening older scores with sparse bar lines.
export function staffLayoutDraft(score) {
  const voices = new Set([1, ...(score.staffGroups?.flat() || [])]);
  for (const bar of score.measures) voices.add(bar.voice || 1);
  for (const key of Object.keys(score.voiceNames || {})) voices.add(Number(key));
  return {groups: physicalStaves(score, voices), names: {...score.voiceNames}};
}

// A part keeps its number when moved. Ordinary additions follow the highest used number.
export function nextLayoutVoice(draft) {
  const used = new Set(draft.groups.flat());
  let highest = 0;
  for (const voice of used) highest = Math.max(voice, highest);
  if (highest < Number.MAX_SAFE_INTEGER) return highest + 1;
  let available = 1;
  while (used.has(available)) available++;
  return available;
}

// Meter and system markings live on the timeline's primary bar, independent of staff clef.
const barStructure = new Set(['id', 'tokens', 'startWith', 'voice', 'clef', 'meter',
  'newSystem', 'joinPrevious', 'openEnd', 'systemBreaks', 'repeatStart', 'repeatEnd']);
function containsMusic(bar) {
  return bar.tokens.length > 0 || Object.keys(bar).some(key => !barStructure.has(key));
}

function referencedBars(score, mappedIds) {
  const ids = new Set(mappedIds);
  for (const span of score.spans || []) {
    ids.add(span.start.measureId);
    ids.add(span.end.measureId);
  }
  return ids;
}

// A scan may point at an empty bar or a fraction of one. Its ID is still in use.
export function removalReason(score, voice, protectedIds = new Set()) {
  if (voice === 1) return 'Voice 1 anchors the shared barlines and must stay in the score.';
  const ids = referencedBars(score, protectedIds);
  for (const bar of score.measures) {
    if (bar.voice !== voice) continue;
    if (ids.has(bar.id)) return `Voice ${voice} contains a bar referenced by a source mapping or a span.`;
    if (containsMusic(bar)) return `Voice ${voice} contains music or markings. Clear them before removing the voice.`;
  }
  return null;
}

function validateDraft(score, draft, protectedIds) {
  if (!Array.isArray(draft.groups) || !draft.groups.length) throw Error('Add at least one staff.');
  const voices = new Set(), names = {};
  for (const staff of draft.groups) {
    if (!Array.isArray(staff) || !staff.length) throw Error('Assign at least one voice to each staff.');
    for (const voice of staff) {
      if (!Number.isSafeInteger(voice) || voice < 1 || voices.has(voice)) {
        throw Error('Assign each voice to exactly one staff using a unique positive voice number.');
      }
      voices.add(voice);
      // Match the server's Unicode character bound and MusicXML-safe text rules.
      const name = draft.names?.[voice] ?? '';
      if (typeof name !== 'string' || [...name].length > 128 || /[^\u{9}\u{a}\u{d}\u{20}-\u{d7ff}\u{e000}-\u{fffd}\u{10000}-\u{10ffff}]/u.test(name)) {
        throw Error(`Use up to 128 printable characters for the name of voice ${voice}.`);
      }
      if (name.trim()) names[voice] = name.trim();
    }
  }
  for (const voice of staffLayoutDraft(score).groups.flat()) {
    if (!voices.has(voice)) {
      const reason = removalReason(score, voice, protectedIds);
      if (reason) throw Error(reason);
    }
  }
  return {voices: [...voices].sort((a, b) => a - b), names};
}

// Resolve a physical staff's clef at one instant. Existing music and explicit changes
// determine its clef. Empty/unwritten lanes can follow that staff across clef changes.
function chooseClef(staff, lanes, oldClefs, protectedIds, previous, opening, barNumber) {
  const members = staff.map(voice => lanes.get(voice)).filter(Boolean);
  const written = members.filter(bar => containsMusic(bar) || bar.clef || protectedIds.has(bar.id));
  if (new Set(written.map(bar => oldClefs.get(bar.id))).size > 1) {
    const labels = written.map(bar => `${bar.voice || 1} (${oldClefs.get(bar.id)})`).join(', ');
    throw Error(`Bar ${barNumber} has different clefs in voices ${labels}. Keep the voices on separate staves, or cancel and use the Clef control at that bar to give them the same clef.`);
  }
  if (written.length) return oldClefs.get(written[0].id);
  return previous || (members.length && oldClefs.get(members[0].id)) || opening;
}

export function applyStaffLayout(score, draft, protectedIds = new Set()) {
  const {voices, names} = validateDraft(score, draft, protectedIds);
  const ids = referencedBars(score, protectedIds), oldClefs = barClefs(score);
  const groups = voiceGroups(score), measures = [], desiredClefs = new Map(), previousStaff = new Map();
  for (const [index, group] of groups.entries()) {
    const lanes = new Map(group.bars.map(bar => [bar.voice || 1, bar]));
    for (const staff of draft.groups) {
      const chosen = chooseClef(staff, lanes, oldClefs, ids, previousStaff.get(staff), score.clef || 'treble', index + 1);
      previousStaff.set(staff, chosen);
      for (const voice of staff) {
        // Missing parts enter at the existing barline; all existing bar and event IDs survive.
        if (!lanes.has(voice)) lanes.set(voice, {id: freshId(), startWith: group.primary.id, voice, tokens: []});
        desiredClefs.set(lanes.get(voice).id, chosen);
      }
    }
    // The storage and scanner model expects logical voice order even if the display is reordered.
    for (const voice of voices) measures.push(lanes.get(voice));
  }
  // Commit only after every bar has passed validation. A conflict at the end must leave
  // the original score and scan mappings intact. Encode changes relative to the new opening.
  score.measures = measures;
  writeBarClefs(score, desiredClefs);
  score.staffGroups = draft.groups.map(staff => [...staff]);
  if (Object.keys(names).length) score.voiceNames = names;
  else delete score.voiceNames;
  delete score.sharedStaff;
}
