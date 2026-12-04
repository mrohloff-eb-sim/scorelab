import {voiceGroups} from './voices.js';
import {staffForVoice} from './staff-groups.js';

// Pitch positions count diatonic steps from C0. Middle C is step 28 on every staff.
const bottomSteps={treble:30,bass:18,alto:24,tenor:22};
export const SUPPORTED_CLEFS=Object.freeze(Object.keys(bottomSteps));
export const bottomStep=clef=>bottomSteps[clef] ?? bottomSteps.treble;

export function barClefs(score) {
  const current=new Map(), result=new Map();
  for (const bar of score.measures) {
    const voice=bar.voice || 1;
    const clef=bar.clef || current.get(voice) || score.clef || 'treble';
    current.set(voice,clef);result.set(bar.id,clef);
  }
  return result;
}

export function setStaffClef(score,barId,clef) {
  if (!SUPPORTED_CLEFS.includes(clef)) throw Error('Choose a treble, bass, alto or tenor clef.');
  const bar=score.measures.find(bar=>bar.id===barId);
  const primaryId=bar.startWith || bar.id, staff=staffForVoice(score,bar.voice || 1);
  const desired=barClefs(score), previousClef=desired.get(barId);
  let changing=false;
  // Follow the physical staff to its next written change, including voices entering late.
  for (const group of voiceGroups(score)) {
    const members=group.bars.filter(item=>staffForVoice(score,item.voice || 1)===staff);
    if (group.primary.id===primaryId) changing=true;
    else if (changing && members.some(item=>desired.get(item.id)!==previousClef)) break;
    if (changing) for (const item of members) desired.set(item.id,clef);
  }
  // Serialize only changes. Preserve independent staves when the opening clef changes.
  const opening=desired.get(score.measures[0].id);
  if (opening==='treble') delete score.clef;else score.clef=opening;
  const current=new Map();
  for (const item of score.measures) {
    const voice=item.voice || 1, chosen=desired.get(item.id);
    if (chosen===(current.get(voice) ?? opening)) delete item.clef;else item.clef=chosen;
    current.set(voice,chosen);
  }
}
