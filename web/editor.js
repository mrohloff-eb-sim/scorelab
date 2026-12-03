import { StaffEditor } from './notation.js';
import { SourcePanel } from './sources.js';
import { applySnippet, boundaries } from './region-ranges.js';
import { dropSpansForMeasures, moveToken, playbackEvents, pruneSpans, spanProblem, spliceTokens } from './music-edits.js';

/* A score revision is the unit of save, undo and optimistic concurrency. */
const $ = id => document.getElementById(id);
const lengths = {w:16,h:8,q:4,e:2,s:1};
const keys = ['C♭','G♭','D♭','A♭','E♭','B♭','F','C','G','D','A','E','B','F♯','C♯'];
const letters = 'CDEFGAB';
const clone = value => structuredClone(value);
const scorePath = (suffix = '') => '/api/scores/'+detail.id+suffix;
const freshId = () => 'm-'+(globalThis.crypto?.randomUUID?.() || Date.now().toString(36)+'-'+Math.random().toString(36).slice(2));
let detail=null, library=[], selected={measureId:null,index:-1}, undoStack=[], redoStack=[];
let dirty=false, timer=null, inFlight=null, conflicted=false, lock=false, modelReady=false;
let changeId=0, zoom=100, toastTimer, nextDuration='q', audio=null, stopTimer=null;
let mode='select', spanStart=null, modalGeneration=0;
const staff = new StaffEditor($('staff'), {
  select: (measureId,index)=>onStaffSelect(measureId,index),
  repitch: (measureId,index,pitch)=>{if(mode==='select'){select(measureId,index);replacePitch(pitch);}},
  insert: (measureId,insertIndex,pitch,hitIndex)=>placeToken(measureId,insertIndex,pitch,hitIndex),
  move: (fromMeasureId,index,toMeasureId,boundary)=>{if(mode==='select')moveEvent({measureId:fromMeasureId,index},toMeasureId,boundary);},
  editChord: (measureId,at)=>guard(()=>editChord(measureId,at))
});

function notice(message) {
  const toast=$('toast');
  toast.textContent=message;toast.hidden=false;
  clearTimeout(toastTimer);
  toastTimer=setTimeout(()=>{toast.hidden=true;},5700);
}

async function request(path,method='GET',body) {
  const options={method,headers:{}};
  if(body instanceof FormData) options.body=body;
  else if(body!==undefined) {options.headers['Content-Type']='application/json';options.body=JSON.stringify(body);}
  const response=await fetch(path,options);
  if(!response.ok) {
    const error=await response.json().catch(()=>({}));
    const message=typeof error.detail==='string'?error.detail:(error.detail||[]).map?.(e=>e.msg).join(' · ');
    const err=Error(message || 'Request failed ('+response.status+').');err.status=response.status;throw err;
  }
  return response.headers.get('content-type')?.includes('json')?response.json():response.text();
}

function barIndex() { return Math.max(0,detail?.score.measures.findIndex(m=>m.id===selected.measureId)??0); }
function currentBar() { return detail.score.measures[barIndex()]; }
function isValidMusic(score) {
  // Reject overfilled bars locally so a failed save never strands valid prior work.
  const limit=score.beats*16/score.beat_type;
  return score.measures.findIndex(bar=>bar.tokens.reduce((sum,t)=>sum+(lengths[t.split(':')[1]]??Infinity),0)>limit);
}
function setStatus(text) {$('save-status').textContent=text;}

const modeButtons = {select:'select-tool',note:'entry-notes',rest:'entry-rests',chord:'chord-tool',tie:'tie-tool',slur:'slur-tool'};
function setMode(next) {
  mode=next;
  spanStart=null;
  // A selected pitched note supplies the first endpoint for either connection tool.
  if((mode==='slur'||mode==='tie') && selected.index>=0 && currentBar().tokens[selected.index]?.[0]!=='R') {
    spanStart={...selected};
  }
  staff.setMode(mode==='slur'||mode==='tie'?'select':mode);
  paint();
}
function refreshMode() {
  for(const [name,id] of Object.entries(modeButtons))$(id).setAttribute('aria-pressed',String(name===mode));
  $('chord-at-selection').hidden=mode!=='chord';
  const hints={
    select:'Drag a note up or down for pitch, or sideways to move it.',
    note:'Click a staff line or space to place a note. Click a rest to fill its time.',
    rest:'Click a position on the staff to place a rest.',
    chord:'Click above a beat to enter its chord, or click an existing chord to edit it.',
    tie:spanStart?'Select the neighboring note with the same pitch. Repeat a tie to remove it.':'Select the first of two consecutive notes with the same pitch.',
    slur:spanStart?'Select the other end of the phrase. Repeat a slur to remove it.':'Select the first note of the phrase.'
  };
  $('entry-hint').textContent=hints[mode];
  staff.setEntryDuration(nextDuration);
}

function paint() {
  if(!detail)return;
  const score=detail.score;
  if(!score.measures.some(bar=>bar.id===selected.measureId))selected={measureId:score.measures[0].id,index:-1};
  const bar=currentBar();
  selected.index=Math.min(selected.index,bar.tokens.length-1);
  $('join-line').hidden=!bar.newSystem || barIndex()===0;
  $('score-title').value=score.title;$('paper-title').textContent=score.title;
  const duration=(mode==='note'||mode==='rest')?nextDuration:(bar.tokens[selected.index]?.split(':')[1]||nextDuration);
  $('duration').value=duration;
  $('score-summary').textContent=score.measures.length+' '+(score.measures.length===1?'bar':'bars')+' · '+score.beats+'/'+score.beat_type+' · '+keys[score.fifths+7]+' major key signature';
  $('selection-label').textContent='Bar '+(barIndex()+1)+(selected.index>=0?' · '+bar.tokens[selected.index]:' selected');
  $('undo').disabled=!undoStack.length;$('redo').disabled=!redoStack.length;
  refreshMode();
  staff.render(score,selected);
}
function drawLibrary() {
  const list=$('score-list');list.replaceChildren();
  for(const entry of library) {
    const button=document.createElement('button');button.className='score-item'+(entry.id===detail?.id?' active':'');
    if(entry.id===detail?.id)button.setAttribute('aria-current','page');
    const glyph=document.createElement('span');glyph.className='score-glyph';glyph.textContent='♪';glyph.setAttribute('aria-hidden','true');
    const title=document.createElement('span');title.textContent=entry.title;
    button.title=entry.title;button.append(glyph,title);
    button.onclick=()=>guard(()=>openScore(entry.id));
    // Keep deletion a separate focusable action so opening a score is always safe.
    const remove=document.createElement('button');
    remove.type='button';remove.className='score-delete';remove.textContent='Delete';
    remove.setAttribute('aria-label','Delete '+entry.title);
    remove.onclick=()=>guard(()=>deleteScore(entry.id));
    const row=document.createElement('div');row.className='score-row';
    row.append(button,remove);list.append(row);
  }
}

function select(measureId,index) {
  if(!detail || lock)return;
  const moved=selected.measureId!==measureId || selected.index!==index;
  selected={measureId,index};paint();
  if(moved)inspector.refreshSelection();
}

function samePoint(a,b) { return a.measureId===b.measureId && a.index===b.index; }
function onStaffSelect(measureId,index) {
  if(mode!=='tie' && mode!=='slur'){select(measureId,index);return;}
  // An endpoint click belongs to the connection tool for the entire pointer gesture.
  staff.cancelDrag();
  const bars=detail.score.measures;
  const bar=bars.find(candidate=>candidate.id===measureId);
  if(index<0 || !bar || bar.tokens[index]?.[0]==='R'){notice('Select a pitched note.');return;}
  const clicked={measureId,index};
  if(!spanStart) {
    spanStart=clicked;select(measureId,index);return;
  }
  if(samePoint(spanStart,clicked)){notice('Select a second note to connect.');return;}
  // Store endpoints chronologically even if a musician selects the right endpoint first.
  const a=bars.findIndex(b=>b.id===spanStart.measureId), b=bars.indexOf(bar);
  const backwards=a>b || (a===b && spanStart.index>index);
  const span={kind:mode,start:backwards?clicked:spanStart,end:backwards?spanStart:clicked};
  const spans=detail.score.spans||[];
  const existing=spans.find(other=>other.kind===span.kind && samePoint(other.start,span.start) && samePoint(other.end,span.end));
  const error=existing?null:spanProblem(detail.score,span);
  if(error){notice(error);return;}
  edit(score=>{
    if(existing) {
      score.spans=spans.filter(other=>other!==existing);
      if(!score.spans.length)delete score.spans;
    } else score.spans=[...spans,span];
    selected=clicked;
  },{explicitSpanEdit:true});
  setMode('select');
}

function applyDetail(next,{newSession=false}={}) {
  const switchScore=detail?.id!==next.id;
  $('empty-library').hidden=true;$('score-editor').hidden=false;$('source-panel').hidden=false;
  detail=next;
  if(newSession||switchScore) {
    stopPlayback();undoStack=[];redoStack=[];dirty=false;conflicted=false;
    mode='select';spanStart=null;staff.setMode('select');
    selected={measureId:next.score.measures[0].id,index:-1};
    localStorage.setItem('scorelab.selected',next.id);
  }
  const i=library.findIndex(s=>s.id===next.id);
  const item={id:next.id,title:next.score.title};
  if(i>=0)library[i]=item;else library.unshift(item);
  drawLibrary();paint();inspector.update(detail);
  setStatus('Saved · r'+detail.revision);
}

function edit(operation,{explicitSpanEdit=false}={}) {
  if(!detail||lock||conflicted)return;
  const snapshot={score:clone(detail.score),selection:{...selected}};
  try {
    operation(detail.score);
    const invalid=isValidMusic(detail.score);
    if(invalid>=0)throw Error('Bar '+(invalid+1)+' is full. Click a rest to fill its time, shorten a note, or use + Bar.');
    const capacity=detail.score.beats*16/detail.score.beat_type;
    const outside=detail.score.measures.findIndex(bar=>bar.chords?.some(chord=>chord.at>=capacity));
    if(outside>=0)throw Error('A chord in bar '+(outside+1)+' falls outside this meter. Move or remove the chord first.');
    pruneSpans(detail.score);
  } catch(err) {
    detail.score=snapshot.score;selected=snapshot.selection;paint();notice(err.message);return;
  }
  if(JSON.stringify(snapshot.score)===JSON.stringify(detail.score)){paint();return;}
  undoStack.push(snapshot);if(undoStack.length>80)undoStack.shift();
  const removed=(snapshot.score.spans?.length||0)-(detail.score.spans?.length||0);
  if(removed>0 && !explicitSpanEdit)notice(removed===1?'A tie or slur lost its endpoint and was removed.':'Removed '+removed+' ties or slurs affected by this edit.');
  if(!explicitSpanEdit && (mode==='slur'||mode==='tie')) {
    mode='select';spanStart=null;staff.setMode('select');
  }
  redoStack=[];scheduleSave();paint();inspector.refreshSelection();
}

function history(backwards) {
  if(!detail||lock||conflicted)return;
  const source=backwards?undoStack:redoStack,destination=backwards?redoStack:undoStack;
  if(!source.length)return;
  destination.push({score:clone(detail.score),selection:{...selected}});
  const previousMeasure=selected.measureId;
  const old=source.pop();detail.score=old.score;selected=old.selection;
  if(spanStart){mode='select';spanStart=null;staff.setMode('select');}
  scheduleSave();paint();inspector.refreshSelection();
  if(previousMeasure!==selected.measureId)revealSelectedMeasure();
}

function scheduleSave() {
  dirty=true;changeId++;setStatus('Unsaved changes');clearTimeout(timer);
  timer=setTimeout(()=>flush().catch(err=>{if(!conflicted)notice(err.message);}),550);
}

async function flush() {
  clearTimeout(timer);
  if(inFlight)return inFlight;
  if(!dirty)return;
  if(conflicted)throw Error('Resolve the revision conflict before continuing.');
  inFlight=(async()=>{
    while(dirty) {
      const version=changeId;
      setStatus('Saving…');
      try {
        const saved=await request(scorePath(),'PUT',{revision:detail.revision,score:clone(detail.score)});
        detail.revision=saved.revision;
        if(version===changeId) {
          dirty=false;detail.title=saved.title;
          // A note edit can invalidate previously verified mappings without changing their rectangles.
          detail.mappings=saved.mappings || [];detail.anchors=saved.anchors;
          inspector.update(detail);
          const item=library.find(s=>s.id===detail.id);
          if(item)item.title=detail.score.title;
          drawLibrary();setStatus('Saved · r'+detail.revision);
        }
      } catch(err) {
        if(err.status===409 || err.status===404) {
          // Another tab may save or delete the score while this tab has local edits.
          conflicted=true;setStatus(err.status===404?'Score removed from library':'Revision conflict');
          setTimeout(()=>resolveConflict(err.status===404),0);
        } else setStatus('Save failed · edit or retry');
        throw err;
      }
    }
  })();
  try {await inFlight;} finally {inFlight=null;}
}

async function guard(fn) {
  try {await fn();}catch(err){notice(err.message || String(err));}
}
async function locked(fn) {
  if(lock)throw Error('Another action is in progress.');
  lock=true;$('app').inert=true;
  try {await flush();return await fn();}
  finally {lock=false;$('app').inert=false;}
}
async function openScore(id) {
  if(id===detail?.id)return;
  await locked(async()=>applyDetail(await request('/api/scores/'+id),{newSession:true}));
}

function clearSelection() {
  // Remove the deleted score from the paper, source panel and editing history.
  stopPlayback();clearTimeout(timer);dirty=false;conflicted=false;
  detail=null;undoStack=[];redoStack=[];spanStart=null;selected={measureId:null,index:-1};
  localStorage.removeItem('scorelab.selected');
  $('staff').replaceChildren();$('score-title').value='';$('paper-title').textContent='';
  $('source-panel').replaceChildren();$('source-panel').hidden=true;$('score-editor').hidden=true;
  $('empty-heading').textContent=library.length?'Choose a score from the library':'Your library is empty';
  $('empty-library').hidden=false;drawLibrary();
}

async function deleteScore(id) {
  await locked(async()=>{
    const path='/api/scores/'+id;
    try {
      // Capture the exact revision the user confirms, including any pending local edit.
      const target=detail?.id===id?detail:await request(path);
      const confirmed=await modal('Delete “'+target.title+'”?',
        '<p>This permanently removes the score, its revisions and its scanned pages. Its reviewed examples are withdrawn from future training datasets. Other editions stay in your library.</p>',
        'Delete score','Cancel');
      if(!confirmed)return;
      await request(path+'?revision='+target.revision,'DELETE');
    } catch(err) {
      // Reconcile another tab's deletion like a successful removal from this library.
      if(err.status!==404)throw err;
    }
    await leaveDeletedScore(id);
    notice('Score deleted.');
  });
  if(!detail)$('empty-create').focus();
}

async function leaveDeletedScore(id) {
  library=library.filter(entry=>entry.id!==id);
  if(detail?.id!==id){drawLibrary();return;}
  clearSelection();
  library=await request('/api/scores');drawLibrary();
  // The server selects a surviving score atomically even if a second tab deleted another.
  const next=await request('/api/library/starter','POST');
  if(next)applyDetail(next,{newSession:true});
}

function modal(title,body,ok='Apply',cancel='Cancel',{prepare,validate,requireChoice=false}={}) {
  // Markup here is fixed by the app. User-generated titles are assigned via input.value.
  const d=$('dialog'),content=$('dialog-content'),actions=$('dialog-actions');
  const generation=++modalGeneration;
  d.oncancel=event=>{if(requireChoice)event.preventDefault();};
  if(d.open)d.close();
  content.innerHTML='<h2></h2>'+body;content.firstChild.textContent=title;
  actions.replaceChildren();
  const back=document.createElement('button');back.type='button';back.className='btn';back.textContent=cancel;
  const yes=document.createElement('button');yes.type='submit';yes.className='btn primary';yes.textContent=ok;
  actions.append(back,yes);prepare?.(content,actions);d.showModal();
  return new Promise(resolve=>{
    let result=null;
    back.onclick=()=>d.close();
    $('dialog-form').onsubmit=async e=>{
      e.preventDefault();
      const values=new FormData($('dialog-form'));
      if(validate) {
        yes.disabled=true;
        try {await validate(values);}
        catch(err) {
          if(d.open && generation===modalGeneration){$('chord-error').textContent=err.message;yes.disabled=false;}
          return;
        }
      }
      if(d.open && generation===modalGeneration){result=values;d.close();}
    };
    d.addEventListener('close',()=>resolve(result),{once:true});
  });
}
function tickLabel(at,beatType) {
  const ticksPerBeat=16/beatType, beat=Math.floor(at/ticksPerBeat)+1, remainder=at%ticksPerBeat;
  if(!remainder)return 'Beat '+beat;
  const divisor=[8,4,2,1].find(n=>remainder%n===0 && ticksPerBeat%n===0);
  return 'Beat '+beat+' + '+(remainder/divisor)+'/'+(ticksPerBeat/divisor);
}
async function editChord(measureId,at) {
  if(!detail || lock || conflicted)return;
  const score=detail.score, bar=score.measures.find(m=>m.id===measureId);
  if(!bar)return;
  const capacity=score.beats*16/score.beat_type;
  // Chord symbols refer to a beat in the measure even after notes move through that beat.
  at=Math.max(0,Math.min(capacity-1,Math.round(at)));
  const existing=bar.chords?.find(item=>item.at===at);
  const options=Array.from({length:capacity},(_,tick)=>'<option value="'+tick+'">'+tickLabel(tick,score.beat_type)+'</option>').join('');
  const body='<label for="chord-symbol">Chord symbol</label><input id="chord-symbol" name="symbol" maxlength="40" placeholder="Am, F♯m7, G7/B" autocomplete="off" autofocus><p>H is accepted as B natural. Use B♭ for B flat.</p><label for="chord-tick">Position in bar '+(score.measures.indexOf(bar)+1)+'</label><select class="chord-timing" name="tick" id="chord-tick">'+options+'</select><p class="danger-text" id="chord-error" role="alert"></p>';
  const values=await modal(existing?'Edit chord symbol':'Add chord symbol',body,'Save chord','Cancel',{
    prepare(_content,actions) {
      $('chord-symbol').value=existing?.symbol||'';
      $('chord-symbol').required=!existing;
      $('chord-tick').value=String(at);
      if(existing){
        const remove=document.createElement('button');remove.type='button';remove.className='btn danger-text';remove.textContent='Remove chord';
        remove.onclick=()=>{$('chord-symbol').value='';$('dialog-form').requestSubmit();};actions.prepend(remove);
      }
    },
    async validate(form) {
      const symbol=String(form.get('symbol')).trim();
      if(!symbol && existing){form.set('symbol','');return;}
      const tick=Number(form.get('tick'));
      if(tick!==at && bar.chords?.some(item=>item.at===tick))throw Error('A chord already occupies that beat.');
      const normalized=await request('/api/chords/normalize','POST',{symbol});
      form.set('symbol',normalized.symbol);
    }
  });
  if(!values)return;
  const symbol=String(values.get('symbol')), tick=Number(values.get('tick'));
  edit(()=>{
    const chords=(bar.chords||[]).filter(item=>item.at!==at && (!symbol || item.at!==tick));
    if(symbol)chords.push({at:tick,symbol});
    if(chords.length)bar.chords=chords.sort((a,b)=>a.at-b.at);else delete bar.chords;
  });
}
async function resolveConflict(deleted=false) {
  if(!conflicted)return;
  const choice=deleted
    ? await modal('This score was deleted','<p>This tab has unsaved notation. Save it as a new score or discard these edits.</p>','Save a copy','Discard edits',{requireChoice:true})
    : await modal('Another tab saved this score','<p>Keep this tab’s notation as a new score, or reload the latest version from the workspace.</p>','Save a copy','Reload latest');
  try {
    if(choice) {
      const copy=clone(detail.score);copy.title=copy.title.slice(0,187)+' (local copy)';
      const created=await request('/api/scores','POST',{title:copy.title});
      if(deleted)library=library.filter(entry=>entry.id!==detail.id);
      applyDetail(await request('/api/scores/'+created.id,'PUT',{revision:created.revision,score:copy}),{newSession:true});
    } else if(deleted)await leaveDeletedScore(detail.id);
    else applyDetail(await request(scorePath()),{newSession:true});
  } catch(err) {
    // Let the next save retry after an interrupted recovery request.
    conflicted=false;notice(err.message);
  }
}
function replacePitch(pitch) {
  if(selected.index<0){insertToken(pitch);return;}
  edit(()=>{const bar=currentBar();bar.tokens[selected.index]=pitch+':'+bar.tokens[selected.index].split(':')[1];});
}
function insertToken(pitch,hit=null) {
  edit(()=>{
    const bars=detail.score.measures;
    const bar=hit?bars.find(b=>b.id===hit.measureId):currentBar();
    let index=hit?hit.insertIndex:(selected.index<0?bar.tokens.length:selected.index+1);
    // Dropping directly on a symbol replaces its pitch and keeps its duration.
    if(hit && hit.index>=0) {
      index=hit.index;bar.tokens[index]=pitch+':'+bar.tokens[index].split(':')[1];
    } else spliceTokens(detail.score,bar.id,index,0,pitch+':'+nextDuration);
    selected={measureId:bar.id,index};
  });
}
function placeToken(measureId,insertIndex,pitch,hitIndex=-1) {
  edit(score=>{
    const bar=score.measures.find(candidate=>candidate.id===measureId);
    const occupied=bar.tokens[hitIndex], chosen=lengths[nextDuration];
    if(occupied?.startsWith('R:')) {
      // Fill the clicked rest's time. A shorter value leaves real rests for the remaining beats.
      let end=hitIndex, available=0;
      while(available<chosen && bar.tokens[end]?.startsWith('R:')) {
        available+=lengths[bar.tokens[end++].split(':')[1]];
      }
      if(available<chosen && end<bar.tokens.length)throw Error('The next note starts before this value would finish. Choose a shorter duration.');
      const replacement=[pitch+':'+nextDuration];
      let remaining=available-chosen;
      for(const [duration,ticks] of Object.entries(lengths)) {
        while(remaining>=ticks){replacement.push('R:'+duration);remaining-=ticks;}
      }
      spliceTokens(score,measureId,hitIndex,end-hitIndex,...replacement);
      selected={measureId,index:hitIndex};
    } else if(occupied && occupied.split(':')[1]===nextDuration) {
      bar.tokens[hitIndex]=pitch+':'+nextDuration;
      selected={measureId,index:hitIndex};
    } else {
      spliceTokens(score,measureId,insertIndex,0,pitch+':'+nextDuration);
      selected={measureId,index:insertIndex};
    }
  });
}
function moveEvent(from,toMeasureId,boundary) {
  edit(score=>{
    selected=moveToken(score,from,toMeasureId,boundary);
  });
}
function moveAdjacent(direction) {
  if(selected.index<0){notice('Select a note or rest to move.');return;}
  const bars=detail.score.measures, bar=currentBar();
  if(direction<0 && selected.index>0){moveEvent(selected,bar.id,selected.index-1);return;}
  if(direction>0 && selected.index<bar.tokens.length-1){moveEvent(selected,bar.id,selected.index+2);return;}
  const neighbor=bars[barIndex()+direction];
  if(!neighbor){notice(direction>0?'Use + Bar to create a destination after this measure.':'This is the start of the score.');return;}
  moveEvent(selected,neighbor.id,direction>0?0:neighbor.tokens.length);
}
function addBar() {
  edit(score=>{
    const bar={id:freshId(),tokens:[]};
    score.measures.splice(barIndex()+1,0,bar);selected={measureId:bar.id,index:-1};
  });
}
function revealSelectedMeasure() {
  const targetId=selected.measureId;
  // Wait for the new SVG layout, then expose the bar within the scrollable paper.
  requestAnimationFrame(()=>{
    if(selected.measureId!==targetId)return;
    const groups=$('staff').querySelectorAll('[data-system] > g[data-measure-id]');
    const target=Array.from(groups).find(group=>group.dataset.measureId===targetId);
    target?.firstElementChild?.scrollIntoView({block:'nearest',inline:'nearest'});
  });
}
function addLine() {
  if(!detail || lock || conflicted)return;
  const next=detail.score.measures[barIndex()+1];
  if(next?.newSystem) {
    // Reusing a line that is already present is a navigation action, not an edit.
    if(mode==='tie'||mode==='slur')setMode('select');
    select(next.id,-1);
  } else {
    edit(score=>{
      let destination=next;
      if(!destination) {
        destination={id:freshId(),tokens:[]};
        score.measures.push(destination);
      }
      destination.newSystem=true;
      selected={measureId:destination.id,index:-1};
    });
  }
  $('staff').focus({preventScroll:true});
  revealSelectedMeasure();
}
function joinLine() {
  if(!detail || !currentBar().newSystem)return;
  edit(()=>{delete currentBar().newSystem;});
  $('staff').focus({preventScroll:true});
  revealSelectedMeasure();
}
function removeEvent() {
  edit(score=>{
    const bar=currentBar();
    if(selected.index>=0){spliceTokens(score,bar.id,selected.index,1);selected.index=Math.min(selected.index,bar.tokens.length-1);}
    else if(score.measures.length===1){bar.tokens=[];delete bar.chords;delete bar.newSystem;}
    else {
      const target=barIndex();
      score.measures.splice(target,1);
      // Keep the following music on its line when its first bar is removed.
      if(target>0 && bar.newSystem && score.measures[target])score.measures[target].newSystem=true;
      delete score.measures[0].newSystem;
      selected={measureId:score.measures[Math.min(target,score.measures.length-1)].id,index:-1};
    }
  });
}
function selectNeighbor(direction) {
  const bars=detail.score.measures;
  let bi=barIndex(), i=selected.index+direction;
  if(i<0){if(bi>0){bi--;i=bars[bi].tokens.length-1;}else i=-1;}
  if(i>=bars[bi].tokens.length){if(bi<bars.length-1){bi++;i=bars[bi].tokens.length?0:-1;}else i=bars[bi].tokens.length-1;}
  select(bars[bi].id,i);
}
function stepPitch(delta) {
  const pitch=currentBar().tokens[selected.index]?.split(':')[0];
  if(!pitch || pitch==='R')return;
  const octave=Number(pitch.at(-1)),step=octave*7+letters.indexOf(pitch[0])+delta;
  if(step<0||step>69)return;
  replacePitch(inKey(letters[step%7],Math.floor(step/7)));
}
function inKey(letter,octave) {
  const fifths=detail.score.fifths;
  const changed=(fifths>=0?'FCGDAEB':'BEADGCF').slice(0,Math.abs(fifths)).includes(letter);
  return letter+(changed?(fifths>0?'#':'b'):'')+octave;
}

const inspector=new SourcePanel($('source-panel'), {
  ready:()=>modelReady,notice,measureId:()=>selected.measureId,noteIndex:()=>selected.index,
  highlight:ranges=>staff.markSourceRanges(ranges),
  focusRange:range=>{
    const bar=detail.score.measures.find(bar=>bar.id===range.measure_id);
    if(!bar)return;
    // Focusing from the source inspector keeps this particular crop selected, even if others overlap.
    const i=boundaries(bar).indexOf(range.start);
    selected={measureId:bar.id,index:bar.tokens[i] ? i : -1};paint();revealSelectedMeasure();
  },
  upload:files=>locked(async()=>{
    const form=new FormData();for(const f of files)form.append('files',f);
    applyDetail(await request(scorePath('/pages'),'POST',form));notice('Source pages added.');
  }),
  replace:async(id,file)=>{
    const choice=await modal('Replace source page','<p>Replace this page and its linked scan regions? The score notation will be kept.</p>','Replace page');
    if(!choice)return;
    await locked(async()=>{
      const form=new FormData();form.append('file',file);
      applyDetail(await request(scorePath('/pages/'+id+'/replace'),'POST',form));notice('Source page replaced.');
    });
  },
  reorder:ids=>locked(async()=>applyDetail(await request(scorePath('/pages/order'),'PUT',{ids}))),
  importXML:async file=>{
    const accepted=await modal('Import MusicXML','<p>Replace the current notation with this file? You can undo the import. Use a new score to keep both pieces in your library.</p>','Import notation');
    if(!accepted)throw Error('Import cancelled.');
    await locked(async()=>{
      const previous={score:clone(detail.score),selection:{...selected}};
      const form=new FormData();form.append('file',file);form.append('revision',detail.revision);
      const next=await request(scorePath('/import'),'POST',form);
      undoStack.push(previous);redoStack=[];
      applyDetail(next);notice('MusicXML imported.');
    });
  },
  loadXML:async()=>{await flush();return request(scorePath('/xml'));},
  recognize:(pageId,box)=>locked(()=>request(scorePath('/recognize'),'POST',{page_id:pageId,box})),
  saveMapping:(id,body)=>locked(async()=>{
    const result=await request(scorePath('/mappings'+(id?'/'+encodeURIComponent(id):'')),id?'PUT':'POST',{
      ...body,version:id ? inspector.mappingVersion : undefined,revision_id:detail.revision
    });
    applyDetail(result.detail);return result.mapping;
  }),
  deleteMapping:async(id,version)=>{
    const remove=await modal('Remove region mapping','<p>Remove this link to the score and withdraw the associated training example?</p>','Remove mapping');
    if(!remove)return false;
    return locked(async()=>{
      const query=new URLSearchParams({revision_id:detail.revision});
      if(version!=null)query.set('version',version);
      const result=await request(scorePath('/mappings/'+encodeURIComponent(id)+'?'+query),'DELETE');
      applyDetail(result.detail);return true;
    });
  },
  applyRanges:(ranges,tokens)=>edit(score=>applySnippet(score,ranges,tokens)),
  apply:(tokens,count,measureId)=>{
    const before=changeId;
    let nextRanges;
    edit(score=>{
      const pieces=[[]];
      for(const token of tokens) {
        if(token==='|'){if(pieces.at(-1).length)pieces.push([]);}
        else {
          if(!/^(?:[A-G](?:##|bb|#|b)?[0-9]|R):[whqes]$/.test(token))throw Error('This result contains unsupported notation.');
          pieces.at(-1).push(token);
        }
      }
      if(!pieces.at(-1).length)pieces.pop();
      if(!pieces.length)throw Error('The scanner returned no notes.');
      const start=score.measures.findIndex(bar=>bar.id===measureId);
      if(start<0)throw Error('The target bar was removed. Select another bar.');
      dropSpansForMeasures(score,score.measures.slice(start,start+count).map(bar=>bar.id));
      const bars=pieces.map((values,i)=>{
        const previous=i<count?score.measures[start+i]:null;
        const bar={id:previous?.id||freshId(),tokens:values};
        if(previous?.chords)bar.chords=previous.chords;
        if(previous?.newSystem)bar.newSystem=true;
        return bar;
      });
      const following=score.measures[start+count];
      const removed=score.measures.slice(start+bars.length,start+count);
      if(following && removed.some(bar=>bar.newSystem))following.newSystem=true;
      score.measures.splice(start,count,...bars);selected={measureId:bars[0].id,index:-1};
      // Keep all newly transcribed bars linked to the crop without inventing a final barline.
      nextRanges=bars.map((bar,i)=>({measure_id:bar.id,start:0,end:boundaries(bar).at(-1),barline:i<bars.length-1 || tokens.at(-1)==='|'}));
    });
    return changeId===before ? null : nextRanges;
  }
});

/* Web Audio previews the written pitches at a fixed practice tempo. */
function stopPlayback() {
  clearTimeout(stopTimer);
  if(audio){const old=audio;audio=null;old.close().catch(()=>{});}
  $('play').classList.remove('playing');$('play').lastElementChild.textContent='Play';
}
async function togglePlayback() {
  if(audio){stopPlayback();return;}
  if(!detail)return;
  const events=playbackEvents(detail.score);
  if(!events.length){notice('Add notes to play this score.');return;}
  const Audio=window.AudioContext||window.webkitAudioContext;
  if(!Audio)throw Error('This browser does not support audio playback.');
  const context=new Audio();audio=context;await context.resume();
  if(audio!==context)return;
  const pitchOffsets={C:0,D:2,E:4,F:5,G:7,A:9,B:11};
  let when=context.currentTime+.04;
  for(const {pitch,ticks} of events) {
    const seconds=ticks*.125;
    if(pitch!=='R') {
      const match=/^([A-G])([#b]*)(\d)$/.exec(pitch);
      const alter=[...match[2]].reduce((n,c)=>n+(c==='#'?1:-1),0);
      const midi=12*(Number(match[3])+1)+pitchOffsets[match[1]]+alter;
      const oscillator=context.createOscillator(),gain=context.createGain();
      oscillator.type='triangle';oscillator.frequency.value=440*2**((midi-69)/12);
      gain.gain.setValueAtTime(.0001,when);
      gain.gain.exponentialRampToValueAtTime(.16,when+.012);
      gain.gain.exponentialRampToValueAtTime(.0001,when+seconds*.94);
      oscillator.connect(gain);gain.connect(context.destination);
      oscillator.start(when);oscillator.stop(when+seconds);
    }
    when+=seconds;
  }
  $('play').classList.add('playing');$('play').lastElementChild.textContent='Stop';
  stopTimer=setTimeout(stopPlayback,(when-context.currentTime+.03)*1000);
}
function setZoom(value) {
  zoom=Math.max(60,Math.min(180,value));
  // CSS zoom scales existing engraving while preserving the horizontal scroll position.
  $('paper').style.zoom=zoom/100;
  $('paper').style.width=(100/(zoom/100))+'%';
  $('paper').style.minWidth=zoom>=100?'100%':'0';
  $('zoom-level').textContent=zoom+'%';
  $('zoom-in').disabled=zoom===180;$('zoom-out').disabled=zoom===60;
}
async function createScore() {
  const values=await modal('Create score','<label for="new-title">Title</label><input id="new-title" name="title" value="Untitled score" required maxlength="160" autofocus><label for="template">Starting point</label><select id="template" name="template"><option value="empty">Blank treble staff</option><option value="example">Example melody</option></select>','Create score');
  if(values)await locked(async()=>applyDetail(await request('/api/scores','POST',{title:String(values.get('title')).trim()||'Untitled score',example:values.get('template')==='example'}),{newSession:true}));
}
async function transpose() {
  const intervals=[['Minor second',1,1],['Major second',1,2],['Minor third',2,3],['Major third',2,4],['Perfect fourth',3,5],['Perfect fifth',4,7],['Minor sixth',5,8],['Major sixth',5,9],['Minor seventh',6,10],['Major seventh',6,11],['Octave',7,12]];
  const options=intervals.map(([name],i)=>'<option value="'+i+'"'+(i===1?' selected':'')+'>'+name+'</option>').join('');
  const values=await modal('Transpose score','<p>Save a new edition in a different key.</p><label for="direction">Direction</label><select name="direction" id="direction"><option value="1">Up</option><option value="-1">Down</option></select><label for="interval">Interval</label><select name="interval" id="interval">'+options+'</select>','Create edition');
  if(!values)return;
  const [,steps,semitones]=intervals[Number(values.get('interval'))];const sign=Number(values.get('direction'));
  await locked(async()=>applyDetail(await request(scorePath('/transpose'),'POST',{steps:steps*sign,semitones:semitones*sign,revision:detail.revision}),{newSession:true}));
}
async function scoreSettings() {
  const score=detail.score;
  const options=keys.map((label,i)=>'<option value="'+(i-7)+'"'+(score.fifths===i-7?' selected':'')+'>'+label+' major signature</option>').join('');
  const units=[1,2,4,8,16].map(u=>'<option'+(score.beat_type===u?' selected':'')+'>'+u+'</option>').join('');
  const values=await modal('Key and meter','<p>Set the signature used by all measures. Use Transpose to move the notes as well.</p><label for="fifths">Key signature</label><select name="fifths" id="fifths">'+options+'</select><label for="beats">Beats per measure</label><input type="number" id="beats" name="beats" value="'+score.beats+'" min="1" max="32" required><label for="beat-unit">Beat unit</label><select id="beat-unit" name="unit">'+units+'</select>');
  if(values)edit(s=>{s.fifths=Number(values.get('fifths'));s.beats=Number(values.get('beats'));s.beat_type=Number(values.get('unit'));});
}
async function download() {
  await locked(async()=>{
    const xml=await request(scorePath('/xml'));
    const link=document.createElement('a');
    link.href=URL.createObjectURL(new Blob([xml],{type:'application/vnd.recordare.musicxml+xml'}));
    link.download=(detail.score.title.replace(/[^\p{L}\p{N}\s._-]/gu,'').trim()||'score')+'.musicxml';
    link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
  });
}

$('new-score').onclick=()=>guard(createScore);
$('empty-create').onclick=()=>guard(createScore);
$('undo').onclick=()=>history(true);$('redo').onclick=()=>history(false);
$('play').onclick=()=>guard(togglePlayback);$('transpose').onclick=()=>guard(transpose);
$('score-settings').onclick=()=>guard(scoreSettings);$('download').onclick=()=>guard(download);
for(const [name,id] of Object.entries(modeButtons)) {
  $(id).onclick=()=>{setMode(mode===name?'select':name);$('staff').focus({preventScroll:true});};
}
function chordAtSelection() {
  const bar=currentBar();
  const tick=bar.tokens.slice(0,Math.max(0,selected.index)).reduce((total,token)=>total+lengths[token.split(':')[1]],0);
  return editChord(bar.id,tick);
}
$('chord-at-selection').onclick=()=>guard(chordAtSelection);
$('score-title').onchange=()=>{
  const title=$('score-title').value.trim();
  if(!title){paint();notice('A score needs a title.');return;}
  edit(s=>{s.title=title;});
};
$('duration').onchange=()=>{
  nextDuration=$('duration').value;
  if(mode==='note'||mode==='rest'){staff.setEntryDuration(nextDuration);return;}
  if(selected.index>=0)edit(()=>{
    const bar=currentBar();bar.tokens[selected.index]=bar.tokens[selected.index].split(':')[0]+':'+nextDuration;
  });
};
$('rest').onclick=()=>replacePitch('R');
$('add-note').onclick=()=>insertToken(inKey('C',4));$('add-bar').onclick=addBar;$('remove').onclick=removeEvent;
$('add-line').onclick=addLine;$('join-line').onclick=joinLine;
for(const btn of document.querySelectorAll('[data-acc]'))btn.onclick=()=>{
  const pitch=currentBar().tokens[selected.index]?.split(':')[0];
  if(!pitch || pitch==='R'){notice('Select a pitched note.');return;}
  replacePitch(pitch[0]+btn.dataset.acc+pitch.at(-1));
};
for(const [id,kind] of [['add-note','note'],['rest','rest']]){
  const button=$(id);button.draggable=true;button.title+=' · Drag onto the staff';
  button.ondragstart=event=>{event.dataTransfer.effectAllowed='copy';event.dataTransfer.setData('application/x-scorelab-event',kind);};
}
$('staff').ondragover=event=>{if(event.dataTransfer.types.includes('application/x-scorelab-event'))event.preventDefault();};
$('staff').ondrop=event=>{
  const kind=event.dataTransfer.getData('application/x-scorelab-event');
  if(!['note','rest'].includes(kind))return;
  event.preventDefault();
  const hit=staff.hitTest(event.clientX,event.clientY);
  if(hit)insertToken(kind==='rest'?'R':hit.pitch,hit);
};
$('zoom-in').onclick=()=>setZoom(zoom+20);$('zoom-out').onclick=()=>setZoom(zoom-20);
$('shortcuts').onclick=()=>modal('Keyboard shortcuts','<p>Focus the staff. Use ← and → to select a note. ↑ and ↓ change pitch. Alt+← and Alt+→ move the note earlier or later. These moves can cross into an adjacent bar with room.</p><p>A–G sets the pitch and R enters a rest. Delete removes the selection. Use Ctrl/Cmd+Z to undo or Ctrl/Cmd+Shift+Z to redo.</p><p>In Chord mode, press Enter to edit the chord on the selected beat. In Tie or Slur mode, use the arrows to select the second endpoint and Enter to connect. Esc returns to Select.</p>','Done','Close');
document.addEventListener('keydown',e=>{
  if(!detail||lock||$('dialog').open||e.target.closest?.('input,textarea,select,[contenteditable=true]'))return;
  if(e.ctrlKey||e.metaKey) {
    if(e.key.toLowerCase()==='z'){e.preventDefault();history(!e.shiftKey);}
    if(e.key.toLowerCase()==='s'){e.preventDefault();guard(flush);}
    return;
  }
  if(!$('staff').contains(e.target))return;
  if(e.key==='Escape'){e.preventDefault();setMode('select');return;}
  if(e.key==='Enter' && mode==='chord'){e.preventDefault();guard(chordAtSelection);return;}
  if(e.key==='Enter' && (mode==='slur'||mode==='tie')){e.preventDefault();onStaffSelect(selected.measureId,selected.index);return;}
  if(e.key==='ArrowRight'||e.key==='ArrowLeft'){
    e.preventDefault();const delta=e.key==='ArrowRight'?1:-1;
    if(e.altKey)moveAdjacent(delta);else selectNeighbor(delta);
  }
  else if(e.key==='ArrowUp'||e.key==='ArrowDown'){e.preventDefault();stepPitch(e.key==='ArrowUp'?1:-1);}
  else if(e.key==='Delete'||e.key==='Backspace'){e.preventDefault();removeEvent();}
  else if(e.key.toUpperCase()==='R'){e.preventDefault();replacePitch('R');}
  else if(/^[a-g]$/i.test(e.key)){
    e.preventDefault();
    const previous=currentBar().tokens[Math.max(0,selected.index)]?.split(':')[0];
    const octave=previous&&previous!=='R'?Number(previous.at(-1)):4;
    replacePitch(inKey(e.key.toUpperCase(),octave));
  }
});
window.addEventListener('beforeunload',event=>{
  if(dirty){event.preventDefault();event.returnValue='';}
});

// Restore the last score for this browser. A fresh workspace starts with an editable melody.
guard(async()=>{
  const [scores,status]=await Promise.all([request('/api/scores'),request('/api/status')]);
  library=scores;modelReady=status.model_ready;
  const remembered=localStorage.getItem('scorelab.selected');
  const id=library.find(s=>s.id===remembered)?.id||library[0]?.id;
  const first=id?await request('/api/scores/'+id):await request('/api/library/starter','POST');
  if(first)applyDetail(first,{newSession:true});
  else clearSelection();
});
