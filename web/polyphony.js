export function notePitches(bar, index) {
  const first = bar.tokens[index].split(':')[0];
  return [first, ...(bar.noteheads?.find(mark=>mark.index===index)?.pitches || [])];
}

export function setNotePitches(bar, index, pitches) {
  if (!pitches.length || pitches.some(pitch=>!/^([A-G])(bb|##|b|#)?[0-9]$/.test(pitch))) throw Error('Use pitches such as C4 E4 G4.');
  if (new Set(pitches).size!==pitches.length) throw Error('Each pitch in a chord must be distinct.');
  const duration = bar.tokens[index].split(':')[1];
  bar.tokens[index] = pitches[0]+':'+duration;
  const marks = (bar.noteheads || []).filter(mark=>mark.index!==index);
  if (pitches.length>1) marks.push({index,pitches:pitches.slice(1)});
  if (marks.length) bar.noteheads=marks.sort((a,b)=>a.index-b.index);
  else delete bar.noteheads;
}
