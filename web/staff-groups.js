// Logical voices retain their own bar IDs. These helpers resolve only the printed staff.
export function staffForVoice(score, voice) {
  if (score.staffGroups?.length) {
    return score.staffGroups.find(group => group.includes(voice))?.[0] ?? voice;
  }
  return score.sharedStaff ? 1 : voice;
}

export function physicalStaves(score, voices) {
  const remaining = new Set([...voices].sort((a, b) => a - b));
  if (!score.staffGroups?.length && score.sharedStaff) return [[...remaining]];
  const staves = [];
  for (const group of score.staffGroups || []) {
    const present = group.filter(voice => remaining.delete(voice));
    if (present.length) staves.push(present);
  }
  for (const voice of remaining) staves.push([voice]);
  return staves;
}

export function voiceLabel(score, voice) {
  return score.voiceNames?.[voice] || 'Voice ' + voice;
}
