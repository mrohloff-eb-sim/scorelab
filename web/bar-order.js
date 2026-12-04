import {barClefs, writeBarClefs} from './clef-state.js';
import {expressionBoundaries, validateExpression} from './expression.js';
import {pruneContinuations} from './line-ends.js';
import {pruneSpans} from './music-edits.js';
import {staffForVoice} from './staff-groups.js';
import {freshId, voiceGroups} from './voices.js';

const sameMeter = (first, second) => first.beats === second.beats && first.beat_type === second.beat_type;

function locate(groups, measureId, direction) {
  if (direction !== -1 && direction !== 1) throw Error('Move the bar one place left or right.');
  const from = groups.findIndex(group => group.bars.some(bar => bar.id === measureId));
  if (from < 0) throw Error('This bar is no longer in the score.');
  return from;
}

function checkSpans(score) {
  // The general editor cleanup removes a reversed slur or a newly separated tie.
  // Run that check on a temporary score so a refused move leaves the marking intact.
  const checked = {...score};
  if (!pruneSpans(checked)) return;
  const retained = new Set(checked.spans);
  const lost = score.spans.find(span => !retained.has(span));
  throw Error(`Moving this bar would break a ${lost.kind}. Remove that marking before moving the bar.`);
}

export function moveBar(score, measureId, direction) {
  const groups = voiceGroups(score);
  const from = locate(groups, measureId, direction);
  const to = from + direction;
  if (to < 0 || to >= groups.length) return false;

  // Swap entire start lines, including any voices that only appear in one of them.
  const ordered = groups.slice();
  [ordered[from], ordered[to]] = [ordered[to], ordered[from]];
  const measures = ordered.flatMap(group => group.bars);
  checkSpans({...score, measures});

  const clefs = barClefs(score);
  // Changes of line belong to positions on the page. A cut inside a bar, an open
  // ending, and repeat signs belong to that particular bar and travel with it.
  const positions = groups.map(({primary}) => ({newSystem:primary.newSystem, joinPrevious:primary.joinPrevious}));
  // A repeated, explicitly written time signature can be intentional (including in
  // older scores with open endings). Preserve these in addition to meter changes.
  const restated = new Set(groups.filter(({primary, meter}, i) =>
    i > 0 && primary.meter && sameMeter(meter, groups[i - 1].meter)).map(group => group.primary.id));

  score.measures = measures;
  Object.assign(score, ordered[0].meter);
  for (const [i, {primary, meter}] of ordered.entries()) {
    for (const key of ['newSystem', 'joinPrevious']) {
      if (positions[i][key]) primary[key] = true;
      else delete primary[key];
    }
    // Store the opening signature at score level and re-establish inherited meters
    // on either side of the swap, even when the next bar used to have no sign.
    if (i && (restated.has(primary.id) || !sameMeter(meter, ordered[i - 1].meter))) primary.meter = meter;
    else delete primary.meter;
  }
  writeBarClefs(score, clefs);
  return measureId;
}

// These fields describe the shared timeline. When only voice 1 moves its notes,
// they stay at the original start line and the secondary voices get its new anchor ID.
const timelineFields = ['meter', 'repeatStart', 'repeatEnd', 'newSystem', 'joinPrevious', 'openEnd', 'systemBreaks'];

export function moveVoiceBar(score, measureId, direction, count = 1) {
  if (!Number.isSafeInteger(count) || count < 1) throw Error('Choose a whole number of bars to move.');
  const groups = voiceGroups(score);
  const from = locate(groups, measureId, direction);
  const first = direction < 0 ? from - 1 : from;
  const last = direction < 0 ? from + count - 1 : from + count;
  if (first < 0 || last >= groups.length) return false;
  const selected = groups[from].bars.find(bar => bar.id === measureId);
  const voice = selected.voice || 1;
  const staff = staffForVoice(score, voice);
  const clefs = barClefs(score);
  const desired = new Map(clefs);
  const affected = groups.slice(first, last + 1);
  const slots = affected.map(({bars}) => bars.find(bar => (bar.voice || 1) === voice));
  // Older scores can omit an entire voice at one start line. The empty slot that
  // takes its place after rotation remains selectable for the next scan or edit.
  const rotated = slots.map(bar => bar || {id:freshId(), voice, tokens:[]});
  if (direction > 0) rotated.unshift(rotated.pop());
  else rotated.push(rotated.shift());

  let inherited;
  const measures = groups.flatMap(({bars, primary, capacity}, index) => {
    const relative = index - first;
    const old = bars.find(bar => (bar.voice || 1) === voice);
    // A physical staff can disappear for several systems and return in another
    // voice. Remember the last clef seen in any member, including before the move.
    const sameStaff = bars.find(bar => staffForVoice(score, bar.voice || 1) === staff);
    if (sameStaff) inherited = clefs.get(sameStaff.id);
    if (index < first || index > last) return bars.map(bar => ({...bar}));
    const moved = {...rotated[relative]};
    // At a staff's first entrance there is no preceding clef. If the entrance is
    // brought forward into an empty slot, keep the clef of the incoming music.
    desired.set(moved.id, inherited ?? clefs.get(moved.id) ?? score.clef ?? 'treble');
    if (expressionBoundaries(moved).at(-1) > capacity + 1e-9 || moved.chords?.some(chord => chord.at >= capacity)) {
      throw Error(`Voice ${voice} has music outside the time signature of bar ${index + 1}.`);
    }

    if (voice === 1) {
      for (const field of timelineFields) {
        if (field in primary) moved[field] = primary[field];
        else delete moved[field];
      }
      return [moved, ...bars.slice(1).map(bar => ({...bar, startWith:moved.id}))];
    }
    moved.startWith = primary.id;
    const others = bars.filter(bar => bar !== old).map(bar => ({...bar}));
    return [...others, moved].sort((a, b) => (a.voice || 1) - (b.voice || 1));
  });

  // Preflight every affected relationship before committing one undoable edit.
  const candidate = {...score, measures};
  writeBarClefs(candidate, desired);
  validateExpression(candidate);
  checkSpans(candidate);
  if (pruneContinuations(candidate)) {
    throw Error('A note would cross a saved line break inside a bar. Adjust the break before moving this voice.');
  }
  score.measures = measures;
  if (candidate.clef) score.clef = candidate.clef;
  else delete score.clef;
  return measureId;
}
