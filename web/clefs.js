export const bottomStep = clef => clef==='bass' ? 18 : 30;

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
  if (!['treble','bass'].includes(clef)) throw Error('Choose a treble or bass clef.');
  const bar=score.measures.find(bar=>bar.id===barId);
  const primary=score.measures.find(item=>item.id===(bar.startWith || bar.id));
  const targets=score.sharedStaff ? score.measures.filter(item=>item===primary || item.startWith===primary.id) : [bar];
  const before=barClefs(score);
  for (const target of targets) {
    if (target===score.measures[0]) {
      if (clef==='bass') score.clef='bass';else delete score.clef;
      delete target.clef;
    } else target.clef=clef;
  }
  if (!score.sharedStaff && bar===score.measures[0]) {
    const retained=new Set();
    for (const other of score.measures) {
      const voice=other.voice || 1;
      if (voice===1 || retained.has(voice)) continue;
      retained.add(voice);
      other.clef=before.get(other.id);
    }
  }
  const current=new Map();
  for (const item of score.measures) {
    const voice=item.voice || 1;
    const previous=current.get(voice) || score.clef || 'treble';
    const chosen=item.clef || previous;
    if (chosen===previous) delete item.clef;
    current.set(voice,chosen);
  }
}
