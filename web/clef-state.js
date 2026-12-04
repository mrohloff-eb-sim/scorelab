// Each voice inherits its last written clef until the next change.
export function barClefs(score) {
  const current = new Map(), result = new Map();
  for (const bar of score.measures) {
    const voice = bar.voice || 1;
    const clef = bar.clef || current.get(voice) || score.clef || 'treble';
    current.set(voice, clef);
    result.set(bar.id, clef);
  }
  return result;
}

// An independent staff keeps its own clef when an edit changes the opening clef.
export function writeBarClefs(score, desired) {
  const opening = desired.get(score.measures[0].id);
  if (opening === 'treble') delete score.clef;
  else score.clef = opening;
  const current = new Map();
  for (const bar of score.measures) {
    const voice = bar.voice || 1, chosen = desired.get(bar.id);
    if (chosen === (current.get(voice) ?? opening)) delete bar.clef;
    else bar.clef = chosen;
    current.set(voice, chosen);
  }
}
