import {setStaffClef} from './clefs.js';
import {groupForBar} from './voices.js';
import {staffForVoice} from './staff-groups.js';
import {boundaries, mappedVoices, sourceBarIndex} from './region-ranges.js';
import {durationTicks} from './durations.js';

const kinds = {clef:'Clef', meter:'Time signature', chord:'Chord', fermata:'Fermata'};

// In a shared crop the same beat can have several distinct destination notes.
export function markTargets(score, ranges, kind) {
  const names = sourceBarIndex(score), result = [], headers = new Set();
  const mixed = mappedVoices(score, ranges).size > 1;
  let elapsed = 0;
  for (const range of ranges) {
    const item = names.get(range.measure_id);
    if (!item) continue;
    const {bar,group,label,tickOffset} = item, ticks = boundaries(bar);
    const voice = bar.voice ?? 1;
    const add = (at, index, name) => result.push({
      id:bar.id, at, index, offset:mixed ? tickOffset + at : elapsed + at - range.start, name
    });
    if (kind === 'clef' || kind === 'meter') {
      // A time signature covers every voice. A clef is written once per physical staff.
      const owner = kind === 'meter' ? group.primary.id : JSON.stringify([group.primary.id,staffForVoice(score,voice)]);
      if (!headers.has(owner)) {
        headers.add(owner);
        add(range.start, -1, label);
      }
    } else {
      const meter = group.meter, beat = 16 / meter.beat_type;
      const end = range.end || (kind === 'chord' && !bar.tokens.length ? meter.beats * beat : 0);
      const points = new Set(ticks.filter(at => at >= range.start && at < end));
      if (kind === 'chord') {
        // Lead sheets can have a chord on a beat where no melody note begins.
        for (let at=0; at<end; at+=beat) if (at>=range.start) points.add(at);
      }
      for (const at of [...points].sort((a,b)=>a-b)) {
        const index=ticks.indexOf(at);
        const desc = kind === 'fermata' ? 'event '+(index+1) : 'beat '+Number((1+at/beat).toFixed(3));
        add(at,index,label+' · '+desc);
      }
    }
    // Without written notes the bar still has a metrical width for mark placement.
    elapsed += !bar.tokens.length && range.end===0 ? group.capacity : range.end-range.start;
  }
  // Interleaving the listed voices in a different order must still list beats in time order.
  if (mixed && result.length) {
    result.sort((a,b) => a.offset - b.offset);
    const first = result[0].offset;
    for (const point of result) point.offset -= first;
  }
  return result;
}

export function proposeMarkTarget(mark, scan, targets, ranges, mixedVoices = false) {
  if (targets.length < 2) return 0;
  // A glyph's image position cannot tell which of two overlapping voices owns it.
  if (mixedVoices) return -1;
  const centers = scan?.event_centers ?? [];
  const observed = (scan?.observed_tokens ?? []).filter(token => token !== '|');
  const written=ranges.reduce((sum,r)=>sum+r.end-r.start,0);
  let offset = mark.x * Math.max(written,...targets.map(t=>t.offset));
  if (centers.length && centers.length === observed.length) {
    const i = centers.reduce((best,x,index) => Math.abs(x-mark.x) < Math.abs(centers[best]-mark.x) ? index : best, 0);
    offset = observed.slice(0,i).reduce((sum,token)=>sum+durationTicks[token.split(':')[1]],0);
  }
  return targets.reduce((best,t,i) => Math.abs(t.offset-offset) < Math.abs(targets[best].offset-offset) ? i : best,0);
}

export function applyStaffMarks(score, marks) {
  for (const {kind,value,target} of marks) {
    const group = groupForBar(score,target.id);
    const bar = group.bars.find(bar=>bar.id === target.id);
    if (kind === 'clef') setStaffClef(score,bar.id,value);
    if (kind === 'meter') {
      const [beats,beat_type] = value.split('/').map(Number);
      if (!Number.isInteger(beats) || beats<1 || beats>32 || ![1,2,4,8,16].includes(beat_type)) throw Error('Use a time signature such as 3/4.');
      if (group.primary === score.measures[0]) Object.assign(score,{beats,beat_type});
      else group.primary.meter={beats,beat_type};
    }
    if (kind === 'chord') {
      bar.chords=(bar.chords || []).filter(chord=>chord.at!==target.at);
      bar.chords.push({at:target.at,symbol:value});bar.chords.sort((a,b)=>a.at-b.at);
    }
    if (kind === 'fermata') {
      if (!bar.tokens[target.index]) throw Error('Choose a written note or rest for the fermata.');
      // The image shows a hold, not a duration. Retain an existing performed hold.
      if (!(bar.fermatas || []).some(mark=>mark.index === target.index)) {
        (bar.fermatas ??= []).push({index:target.index,hold:2});
      }
    }
  }
}

export function renderMarkReview(panel, root) {
  if (!panel.markRows?.length) return;
  const section=document.createElement('section'), heading=document.createElement('h3');
  heading.textContent='Review staff markings';section.append(heading);section.className='scan-mark-review';
  const hint=document.createElement('p');hint.textContent='Match each numbered box to the scan. Correct its label and position, then check it to confirm.';section.append(hint);
  const score=panel.detail.score;
  const mixed=mappedVoices(score,panel.ranges).size>1;
  for (const [i,row] of panel.markRows.entries()) {
    const block=document.createElement('div'), label=document.createElement('label');
    const check=document.createElement('input');check.type='checkbox';check.checked=!!row.checked;
    check.onchange=()=>{row.checked=check.checked;panel.dirty=true;};
    label.append(check, ' '+(i+1)+'. '+kinds[row.kind]);block.append(label);
    if (row.manual) {
      const type=document.createElement('select');type.setAttribute('aria-label','Type of marking '+(i+1));
      for(const [kind,name] of Object.entries(kinds))type.append(new Option(name,kind));
      type.value=row.kind;
      type.onchange=()=>{delete row.position;row.kind=type.value;row.value=({clef:'treble',meter:'4/4',fermata:'fermata',chord:''})[row.kind];row.checked=false;panel.render();};
      block.append(type);
    }
    const input=document.createElement(row.kind==='clef'?'select':'input');
    input.setAttribute('aria-label','Label for marking '+(i+1));
    if(row.kind==='clef')for(const clef of ['treble','bass','alto','tenor'])input.append(new Option(clef,clef));
    input.value=row.value;input.maxLength=64;
    input.oninput=()=>{row.value=input.value;panel.dirty=true;};
    if(row.kind!=='fermata')block.append(input);
    const targets=markTargets(score,panel.ranges,row.kind);
    const select=document.createElement('select');select.setAttribute('aria-label','Position of marking '+(i+1));
    const key=t=>t.id+'@'+t.at;
    if(mixed && targets.length>1) select.append(new Option('Choose a position in the score…',''));
    for(const t of targets) select.append(new Option(t.name,key(t)));
    if (!targets.length) {select.append(new Option('Enter or apply notes to choose an event.',''));select.disabled=true;}
    const guessed=targets[proposeMarkTarget(row,panel.markScan,targets,panel.ranges,mixed)];
    const resolve=()=>{row.target=targets.find(t=>key(t)===select.value);};
    select.value=targets.some(t=>key(t)===row.position)?row.position:(guessed?key(guessed):'');
    resolve();select.onchange=()=>{row.position=select.value;resolve();};
    block.append(select);section.append(block);
  }
  section.append(panel.button('Apply checked markings',async()=>{
    const scoreId=panel.detail.id, state=panel.detail.score;
    const geometry=JSON.stringify([panel.pageId,panel.region,panel.ranges]);
    const checked=panel.markRows.filter(r=>r.checked);
    if(!checked.length)throw Error('Check a marking to apply it.');
    if(checked.some(r=>!r.target))throw Error('Choose a position for each checked marking. A fermata needs a written note or rest.');
    // Use the same chord grammar as manual entry, before changing any score state.
    for(const row of checked.filter(r=>r.kind==='chord')) {
      const res=await fetch('/api/chords/normalize',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol:row.value})});
      const data=await res.json();if(!res.ok)throw Error(data.detail || 'Unsupported chord.');row.value=data.symbol;
    }
    if(panel.detail.id!==scoreId || panel.detail.score!==state || geometry!==JSON.stringify([panel.pageId,panel.region,panel.ranges])) {
      throw Error('The score or crop changed. Review the markings again.');
    }
    panel.dirty=true;
    if(panel.actions.applyMarks(score=>applyStaffMarks(score,checked))) {
      // A melody was decoded against the prior clef and meter; running both
      // heads again is essential before applying those note names or bar cuts.
      if(checked.some(r=>r.kind==='clef'||r.kind==='meter')) {
        panel.preview=null;panel.markScan=null;
        panel.actions.notice(mixed ? 'Markings applied.' : 'Markings applied. Scan again to read the melody in this clef and meter.');
      } else panel.actions.notice('Markings applied.');
      panel.render();
    }
  }));
  root.append(section);
}
