import { StaffEditor } from './notation.js';
import { eventShortcutKey, readShortcuts, STORAGE_KEY, writeShortcuts } from './shortcut-keys.js';
import { openShortcutSettings } from './shortcut-dialog.js';
import { SourcePanel } from './sources.js';
import { applySnippet, boundaries, sourceBarIndex } from './region-ranges.js';
import { addVoice, groupForBar, linkVoice, nextVoice, removeVoiceBar, unlinkVoice, voiceGroups } from './voices.js';
import { continuationControl, pruneContinuations, restsUntilFragment, toggleContinuation } from './line-ends.js';
import { buildPerformance, dropSpansForMeasures, moveToken, pruneSpans, spanProblem, spliceTokens } from './music-edits.js';
import { schedulePerformance } from './playback-audio.js';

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
let changeId=0, zoom=100, toastTimer, nextDuration='q', playback=null;
let mode='select', spanStart=null, linkAnchor=null, modalGeneration=0;
const staff = new StaffEditor($('staff'), {
  select: (measureId,index,event,fragmentStart)=>onStaffSelect(measureId,index,fragmentStart),
  repitch: (measureId,index,pitch)=>{if(mode==='select'){select(measureId,index);replacePitch(pitch);}},
  insert: (measureId,insertIndex,pitch,hitIndex,fragmentStart)=>placeToken(measureId,insertIndex,pitch,hitIndex,fragmentStart),
  move: (fromMeasureId,index,toMeasureId,boundary,fragmentStart)=>{if(mode==='select')moveEvent({measureId:fromMeasureId,index},toMeasureId,boundary,fragmentStart);},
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

const modeButtons = {select:'select-tool',note:'entry-notes',rest:'entry-rests',chord:'chord-tool',tie:'tie-tool',slur:'slur-tool',link:'link-bars'};
let shortcutBindings;
function applyShortcutBindings(bindings) {
  shortcutBindings=bindings;
  for(const name of ['note','rest','chord']) {
    const button=$(modeButtons[name]), key=bindings[name];
    button.dataset.toolTitle ??= button.title;
    button.title=button.dataset.toolTitle+' ('+key+')';
    button.setAttribute('aria-keyshortcuts',key==='+'?'Plus':key);
  }
  $('duration').title='Note duration ('+bindings.longer+' longer, '+bindings.shorter+' shorter)';
}
applyShortcutBindings(readShortcuts());
// A settings change in a second editor tab applies to the next keystroke here.
window.addEventListener('storage',event=>{
  if(event.key===STORAGE_KEY || event.key===null)applyShortcutBindings(readShortcuts());
});
function setMode(next) {
  mode=next;
  spanStart=null;
  // Keep the first bar fixed while the user moves to a second bar with the keyboard.
  linkAnchor=next==='link' ? groupForBar(detail.score,selected.measureId).primary.id : null;
  if(linkAnchor){$('link-voice').replaceChildren();$('link-target-bar').replaceChildren();}
  // A selected pitched note supplies the first endpoint for either connection tool.
  if((mode==='slur'||mode==='tie') && selected.index>=0 && currentBar().tokens[selected.index]?.[0]!=='R') {
    spanStart={...selected};
  }
  staff.setMode(['slur','tie','link'].includes(mode)?'select':mode);
  paint();
}
function refreshMode(groups) {
  for(const [name,id] of Object.entries(modeButtons))$(id).setAttribute('aria-pressed',String(name===mode));
  $('chord-at-selection').hidden=mode!=='chord';
  const hints={
    select:'Drag a note up or down for pitch, or sideways to move it.',
    note:'Click a staff line or space to place a note. Click a rest to fill its time.',
    rest:'Click a position on the staff to place a rest.',
    chord:'Click above a beat to enter its chord, or click an existing chord to edit it.',
    tie:spanStart?'Select the neighboring note with the same pitch. Repeat a tie to remove it.':'Select the first of two consecutive notes with the same pitch.',
    slur:spanStart?'Select the other end of the phrase. Repeat a slur to remove it.':'Select the first note of the phrase.',
    link:'Click another bar to play it with bar '+(groups.findIndex(group=>group.primary.id===linkAnchor)+1)+', or choose it below.'
  };
  $('entry-hint').textContent=hints[mode];
  staff.setEntryDuration(nextDuration);
  $('link-options').hidden=mode!=='link';
  if(mode==='link')fillLinkOptions(groups);
}

function fillLinkOptions(groups) {
  const anchor=groups.find(group=>group.primary.id===linkAnchor);
  if(!anchor)return;
  // Offer existing lane numbers and the first unused lane without enumerating sparse IDs.
  const used=new Set(anchor.bars.map(bar=>bar.voice||1));
  const lanes=new Set([nextVoice(anchor)]);
  const candidates=[];
  let highest=1;
  groups.forEach((group,i)=>{
    for(const bar of group.bars){
      const lane=bar.voice||1;
      highest=Math.max(highest,lane);
      if(!used.has(lane))lanes.add(lane);
      if(group===anchor || (bar===group.primary && group.bars.length>1))continue;
      const label='Bar '+(i+1)+(group.bars.length>1?' · Voice '+lane:'');
      candidates.push(new Option(label,bar.id));
    }
  });
  if(Number.isSafeInteger(highest+1))lanes.add(highest+1);
  const lanePicker=$('link-voice'), previousLane=Number(lanePicker.value);
  lanePicker.replaceChildren(...Array.from(lanes).sort((a,b)=>a-b).map(n=>new Option(String(n),String(n))));
  lanePicker.value=String(lanes.has(previousLane)?previousLane:nextVoice(anchor));
  const target=$('link-target-bar'), previousBar=target.value;
  target.replaceChildren(new Option('Choose a bar…',''),...candidates);
  if(candidates.some(option=>option.value===previousBar))target.value=previousBar;
  $('apply-bar-link').disabled=!target.value;
}

function finishBarLink(movingId) {
  if(!linkAnchor || !movingId)return;
  const anchor=linkAnchor, lane=Number($('link-voice').value);
  // Cancel the note drag started by pointer-down before rebuilding the staves.
  staff.cancelDrag();
  if(groupForBar(detail.score,movingId).primary.id===anchor){notice('Choose a bar from a different start line.');return;}
  const linked=edit(score=>{
    const bar=linkVoice(score,movingId,anchor,lane);
    selected={measureId:bar.id,index:-1};
  });
  if(linked)revealSelectedMeasure();
}

function createVoice() {
  const target=linkAnchor || selected.measureId;
  const lane=linkAnchor ? Number($('link-voice').value) : nextVoice(groupForBar(detail.score,target));
  edit(score=>{
    const bar=addVoice(score,target,{id:freshId(),tokens:[]},lane);
    selected={measureId:bar.id,index:-1};
  });
  setMode('select');$('staff').focus({preventScroll:true});revealSelectedMeasure();
}

function paint() {
  if(!detail)return;
  const score=detail.score;
  $('chord-playback-option').hidden=!score.measures.some(bar=>bar.chords?.length);
  if(!score.measures.some(bar=>bar.id===selected.measureId))selected={measureId:score.measures[0].id,index:-1};
  const bar=currentBar();
  selected.index=Math.min(selected.index,bar.tokens.length-1);
  const groups=voiceGroups(score), groupIndex=groups.findIndex(g=>g.primary.id===(bar.startWith||bar.id));
  const multi=groups.some(group=>group.bars.length>1);
  const group=groups[groupIndex], previous=groups[groupIndex-1];
  if(selected.fragmentStart && !group.primary.systemBreaks?.includes(selected.fragmentStart))delete selected.fragmentStart;
  $('join-line').hidden=!previous || !(group.primary.newSystem || previous.primary.openEnd);
  $('open-line-end').setAttribute('aria-pressed',String(Boolean(group.primary.openEnd)));
  const continuation=continuationControl(group,bar,selected,score.beats*16/score.beat_type);
  $('continue-bar').textContent=continuation.remove?'Remove continuation':'Continue bar on next line';
  $('continue-bar').title=continuation.hint;
  $('continue-bar').disabled=continuation.tick===undefined;
  $('unlink-bar').hidden=!bar.startWith;
  const removeTitle=selected.index<0 && selected.fragmentStart ? 'Remove continuation' : selected.index<0 && !bar.startWith && groups[groupIndex].bars.length>1
    ? 'Clear primary voice' : 'Delete selected note or measure';
  $('remove').title=removeTitle;$('remove').setAttribute('aria-label',removeTitle);
  $('score-title').value=score.title;$('paper-title').textContent=score.title;
  const duration=(mode==='note'||mode==='rest')?nextDuration:(bar.tokens[selected.index]?.split(':')[1]||nextDuration);
  $('duration').value=duration;
  $('score-summary').textContent=groups.length+' '+(groups.length===1?'bar':'bars')+' · '+score.beats+'/'+score.beat_type+' · '+keys[score.fifths+7]+' major key signature';
  $('selection-label').textContent='Bar '+(groupIndex+1)+(multi?' · Voice '+(bar.voice||1):'')+(selected.index>=0?' · '+bar.tokens[selected.index]:' selected');
  $('undo').disabled=!undoStack.length;$('redo').disabled=!redoStack.length;
  refreshMode(groups);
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

function select(measureId,index,fragmentStart) {
  if(!detail || lock)return;
  const moved=selected.measureId!==measureId || selected.index!==index;
  selected={measureId,index};
  // Only an empty area needs an explicit fragment address. Notes already have unique indices.
  if(index<0 && Number.isInteger(fragmentStart))selected.fragmentStart=fragmentStart;
  paint();
  if(moved)inspector.refreshSelection();
}

function samePoint(a,b) { return a.measureId===b.measureId && a.index===b.index; }
function onStaffSelect(measureId,index,fragmentStart) {
  if(mode==='link'){finishBarLink(measureId);return;}
  if(mode!=='tie' && mode!=='slur'){select(measureId,index,fragmentStart);return;}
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
    mode='select';spanStart=null;linkAnchor=null;staff.setMode('select');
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
  let removedBreaks=0;
  try {
    operation(detail.score);
    const invalid=isValidMusic(detail.score);
    if(invalid>=0){
      const target=sourceBarIndex(detail.score).get(detail.score.measures[invalid].id);
      throw Error(target.label+' is full. Click a rest to fill its time, shorten a note, or use + Bar.');
    }
    const capacity=detail.score.beats*16/detail.score.beat_type;
    const outside=detail.score.measures.findIndex(bar=>bar.chords?.some(chord=>chord.at>=capacity));
    if(outside>=0){
      const target=sourceBarIndex(detail.score).get(detail.score.measures[outside].id);
      throw Error(target.label+' has a chord outside this meter. Move or remove the chord first.');
    }
    pruneSpans(detail.score);
    removedBreaks=pruneContinuations(detail.score);
  } catch(err) {
    detail.score=snapshot.score;selected=snapshot.selection;paint();notice(err.message);return;
  }
  if(JSON.stringify(snapshot.score)===JSON.stringify(detail.score)){paint();return;}
  undoStack.push(snapshot);if(undoStack.length>80)undoStack.shift();
  const removed=(snapshot.score.spans?.length||0)-(detail.score.spans?.length||0);
  const changes=[];
  if(removed>0 && !explicitSpanEdit)changes.push(removed===1?'A tie or slur lost its endpoint and was removed.':'Removed '+removed+' ties or slurs affected by this edit.');
  if(removedBreaks)changes.push('Removed '+removedBreaks+' line '+(removedBreaks===1?'break':'breaks')+' affected by this edit.');
  if(changes.length)notice(changes.join(' '));
  if(!explicitSpanEdit && ['slur','tie','link'].includes(mode)) {
    mode='select';spanStart=null;linkAnchor=null;staff.setMode('select');
  }
  redoStack=[];scheduleSave();paint();inspector.refreshSelection();
  return true;
}

function history(backwards) {
  if(!detail||lock||conflicted)return;
  const source=backwards?undoStack:redoStack,destination=backwards?redoStack:undoStack;
  if(!source.length)return;
  destination.push({score:clone(detail.score),selection:{...selected}});
  const previousSelection=selected;
  const old=source.pop();detail.score=old.score;selected=old.selection;
  if(spanStart || linkAnchor){mode='select';spanStart=null;linkAnchor=null;staff.setMode('select');}
  scheduleSave();paint();inspector.refreshSelection();
  if(previousSelection.measureId!==selected.measureId || previousSelection.index!==selected.index ||
      previousSelection.fragmentStart!==selected.fragmentStart)revealSelectedMeasure();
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
  content.innerHTML='<h2 id="dialog-title"></h2>'+body;content.firstChild.textContent=title;
  d.setAttribute('aria-labelledby','dialog-title');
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
          if(d.open && generation===modalGeneration){
            const error=content.querySelector('[role="alert"]');
            if(error)error.textContent=err.message;
            yes.disabled=false;
          }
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
  const body='<label for="chord-symbol">Chord symbol</label><input id="chord-symbol" name="symbol" maxlength="40" placeholder="Am, F♯m7, G7/B" autocomplete="off" autofocus><p>H is accepted as B natural. Use B♭ for B flat.</p><label for="chord-tick">Position in '+sourceBarIndex(score).get(bar.id).label+'</label><select class="chord-timing" name="tick" id="chord-tick">'+options+'</select><p class="danger-text" id="chord-error" role="alert"></p>';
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
function padForEntry(score,bar,index,fragmentStart,movedTicks=0) {
  if(!fragmentStart || index!==bar.tokens.length)return index;
  const written=boundaries(bar).at(-1)-movedTicks;
  const {primary}=groupForBar(score,bar.id);
  const padding=restsUntilFragment(primary,written,fragmentStart);
  if(padding.length)spliceTokens(score,bar.id,index,0,...padding);
  return index+padding.length;
}
function insertToken(pitch,hit=null) {
  edit(()=>{
    const bars=detail.score.measures;
    const bar=hit?bars.find(b=>b.id===hit.measureId):currentBar();
    let index=hit?hit.insertIndex:(selected.index<0?bar.tokens.length:selected.index+1);
    // A rest dropped on a pitched note follows it. Shift+R is the explicit conversion action.
    const hitNote=hit && hit.index>=0;
    if(hitNote && (pitch!=='R' || bar.tokens[hit.index].startsWith('R:'))) {
      index=hit.index;bar.tokens[index]=pitch+':'+bar.tokens[index].split(':')[1];
    } else {
      if(hitNote)index=hit.index+1;
      const start=hit?hit.fragmentStart:selected.fragmentStart;
      if(!hit && selected.index<0 && start!==undefined) {
        const stop=groupForBar(detail.score,bar.id).primary.systemBreaks?.find(cut=>cut>start);
        const cutIndex=boundaries(bar).indexOf(stop);
        if(cutIndex>=0)index=cutIndex;
      }
      index=padForEntry(detail.score,bar,index,start);
      spliceTokens(detail.score,bar.id,index,0,pitch+':'+nextDuration);
    }
    selected={measureId:bar.id,index};
  });
}
function placeToken(measureId,insertIndex,pitch,hitIndex=-1,fragmentStart) {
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
    } else if(occupied && pitch==='R') {
      // Placing a rest over a notehead adds time after that note.
      spliceTokens(score,measureId,hitIndex+1,0,'R:'+nextDuration);
      selected={measureId,index:hitIndex+1};
    } else if(occupied && occupied.split(':')[1]===nextDuration) {
      bar.tokens[hitIndex]=pitch+':'+nextDuration;
      selected={measureId,index:hitIndex};
    } else {
      insertIndex=padForEntry(score,bar,insertIndex,fragmentStart);
      spliceTokens(score,measureId,insertIndex,0,pitch+':'+nextDuration);
      selected={measureId,index:insertIndex};
    }
  });
}
function moveEvent(from,toMeasureId,boundary,fragmentStart) {
  edit(score=>{
    if(fragmentStart){
      const target=score.measures.find(bar=>bar.id===toMeasureId);
      const removedTicks=from.measureId===toMeasureId ? lengths[target.tokens[from.index].split(':')[1]] : 0;
      boundary=padForEntry(score,target,boundary,fragmentStart,removedTicks);
    }
    selected=moveToken(score,from,toMeasureId,boundary);
  });
}
function moveAdjacent(direction) {
  if(selected.index<0){notice('Select a note or rest to move.');return;}
  const bar=currentBar(), groups=voiceGroups(detail.score);
  if(direction<0 && selected.index>0){moveEvent(selected,bar.id,selected.index-1);return;}
  if(direction>0 && selected.index<bar.tokens.length-1){moveEvent(selected,bar.id,selected.index+2);return;}
  const slot=groups.findIndex(group=>group.primary.id===(bar.startWith||bar.id));
  const next=groups[slot+direction];
  if(!next){notice(direction>0?'Use + Bar to create a destination after this measure.':'This is the start of the score.');return;}
  const neighbor=next.bars.find(candidate=>candidate.voice===bar.voice);
  if(!neighbor){notice('Add this voice to the neighboring bar before moving a note into it.');return;}
  moveEvent(selected,neighbor.id,direction>0?0:neighbor.tokens.length);
}

function insertSlot(score,after,tokens=[]) {
  // Insert after every simultaneous voice. A continuation of a secondary voice
  // keeps its lane and gets an empty primary staff at the same musical instant.
  const group=groupForBar(score,after.id);
  const position=score.measures.indexOf(group.bars.at(-1))+1;
  const primary={id:freshId(),tokens:after.voice ? [] : tokens};
  score.measures.splice(position,0,primary);
  if(!after.voice)return primary;
  return addVoice(score,primary.id,{id:freshId(),tokens},after.voice);
}
function addBar() {
  edit(score=>{
    const bar=insertSlot(score,currentBar());selected={measureId:bar.id,index:-1};
  });
  revealSelectedMeasure();
}
function revealSelectedMeasure() {
  const {measureId,index,fragmentStart}=selected;
  // Target the selected fragment even when the logical bar occupies several systems.
  requestAnimationFrame(()=>{
    if(selected.measureId!==measureId || selected.index!==index || selected.fragmentStart!==fragmentStart)return;
    const groups=Array.from($('staff').querySelectorAll('[data-system] > g[data-measure-id]')).filter(node=>node.dataset.measureId===measureId);
    const target=index>=0 ? groups.find(node=>node.querySelector('[data-note-index="'+index+'"]')) :
      groups.find(node=>Number(node.dataset.fragmentStart)===fragmentStart) || groups[0];
    target?.firstElementChild?.scrollIntoView({block:'nearest',inline:'nearest'});
  });
}
function toggleOpenEnd() {
  edit(score=>{
    const {primary}=groupForBar(score,selected.measureId);
    if(primary.openEnd)delete primary.openEnd;
    else primary.openEnd=true;
  });
  $('staff').focus({preventScroll:true});revealSelectedMeasure();
}
function changeContinuation() {
  edit(score=>{
    const bar=currentBar(), group=groupForBar(score,bar.id);
    const action=continuationControl(group,bar,selected,score.beats*16/score.beat_type);
    if(action.tick===undefined)throw Error(action.hint);
    toggleContinuation(group.primary,action.tick);
    if(!action.remove) {
      const next=boundaries(bar).indexOf(action.tick);
      selected=next>=0 && next<bar.tokens.length ? {measureId:bar.id,index:next} : {measureId:bar.id,index:-1,fragmentStart:action.tick};
    } else if(selected.index<0){
      const preceding=boundaries(bar).filter(tick=>tick<action.tick).length-1;
      selected={measureId:bar.id,index:Math.min(bar.tokens.length-1,preceding)};
    }
  });
  $('staff').focus({preventScroll:true});revealSelectedMeasure();
}
function continueOpenLine(bar,group,written,capacity) {
  const ticks=boundaries(bar);
  // An empty continuation is already the new input line. Reuse its cut on another Enter.
  const emptyFragment=selected.fragmentStart && ticks.at(-1)<=selected.fragmentStart;
  const tick=selected.index>=0 ? ticks[selected.index+1] : emptyFragment ? selected.fragmentStart : written;
  const action=continuationControl(group,bar,{index:-1,fragmentStart:tick},capacity);
  if(action.tick===undefined){notice(action.hint);return;}
  const next=ticks.indexOf(tick);
  const index=next>=0 && next<bar.tokens.length ? next : -1;
  if(action.remove)select(bar.id,index,tick);
  else edit(()=>{
    // Keep source links, voice and playback by addressing the next fragment of the same bar.
    toggleContinuation(group.primary,tick);
    selected=index>=0 ? {measureId:bar.id,index} : {measureId:bar.id,index,fragmentStart:tick};
  });
}
function addLine() {
  if(!detail || lock || conflicted)return;
  const bar=currentBar(), groups=voiceGroups(detail.score);
  const slot=groups.findIndex(group=>group.primary.id===(bar.startWith||bar.id));
  const group=groups[slot], capacity=detail.score.beats*16/detail.score.beat_type;
  const written=Math.max(...group.bars.map(lane=>boundaries(lane).at(-1)));
  const next=groups[slot+1];
  // A line break moves all voices together; retain the selected lane when present.
  const nextBar=next?.bars.find(candidate=>candidate.voice===bar.voice) || next?.primary;
  if(group.primary.openEnd && written<capacity) {
    continueOpenLine(bar,group,written,capacity);
  } else if(next && (next.primary.newSystem || group.primary.openEnd)) {
    // Reusing a line that is already present is a navigation action, not an edit.
    if(['tie','slur','link'].includes(mode))setMode('select');
    select(nextBar.id,-1);
  } else {
    edit(score=>{
      const destination=nextBar || insertSlot(score,bar);
      if(!groups[slot].primary.openEnd)groupForBar(score,destination.id).primary.newSystem=true;
      selected={measureId:destination.id,index:-1};
    });
  }
  $('staff').focus({preventScroll:true});
  revealSelectedMeasure();
}
function joinLine() {
  if(!detail)return;
  const groups=voiceGroups(detail.score), id=currentBar().startWith || currentBar().id;
  const i=groups.findIndex(group=>group.primary.id===id);
  if(i<1)return;
  // Both a manual start and the preceding bar's open end can force this system break.
  edit(()=>{delete groups[i].primary.newSystem;delete groups[i-1].primary.openEnd;});
  $('staff').focus({preventScroll:true});
  revealSelectedMeasure();
}
function removeEvent() {
  if(selected.index<0 && selected.fragmentStart){changeContinuation();return;}
  edit(score=>{
    const bar=currentBar();
    if(selected.index>=0){spliceTokens(score,bar.id,selected.index,1);selected.index=Math.min(selected.index,bar.tokens.length-1);}
    else {
      const next=removeVoiceBar(score,bar.id);
      selected={measureId:next.id,index:-1};
    }
  });
}
function selectNeighbor(direction) {
  const bar=currentBar();
  let i=selected.index+direction;
  if(selected.index<0 && selected.fragmentStart){
    const next=boundaries(bar).findIndex(tick=>tick>=selected.fragmentStart);
    const after=next<0?bar.tokens.length:next;
    i=direction<0?after-1:after;
  }
  if(i>=0 && i<bar.tokens.length){select(bar.id,i);return;}
  // Arrow through a part in score time. Link mode can also reach bars in other voices.
  const bars=detail.score.measures.filter(candidate=>mode==='link' || candidate.voice===bar.voice);
  const neighbor=bars[bars.indexOf(bar)+direction];
  if(neighbor)select(neighbor.id, direction<0 ? neighbor.tokens.length-1 : neighbor.tokens.length?0:-1);
  else select(bar.id,direction<0 ? -1 : bar.tokens.length-1);
}

function selectVoice(direction) {
  const bar=currentBar(), group=groupForBar(detail.score,bar.id);
  const destination=group.bars[group.bars.indexOf(bar)+direction];
  if(!destination)return;
  // Keep the musical position when moving vertically between differently subdivided voices.
  const at=boundaries(bar)[selected.index], ticks=boundaries(destination);
  const index=selected.index<0 ? -1 : ticks.findIndex((tick,i)=>tick<=at && at<ticks[i+1]);
  const start=selected.fragmentStart ?? group.primary.systemBreaks?.filter(tick=>tick<=at).at(-1);
  select(destination.id,index,start);revealSelectedMeasure();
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
  apply:(tokens,measureId)=>{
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
      const target=score.measures.find(bar=>bar.id===measureId);
      if(!target)throw Error('The target bar was removed. Select another bar.');
      // Rewrite one staff only. Additional predicted bars continue in its own voice
      // and leave all existing parallel and following music intact.
      if(target.tokens.join(' ')!==pieces[0].join(' ')){
        dropSpansForMeasures(score,[target.id]);
        target.tokens=pieces[0];
      }
      const bars=[target];
      for(const values of pieces.slice(1))bars.push(insertSlot(score,bars.at(-1),values));
      selected={measureId:target.id,index:-1};
      // Keep all newly transcribed bars linked to the crop without inventing a final barline.
      nextRanges=bars.map((bar,i)=>({measure_id:bar.id,start:0,end:boundaries(bar).at(-1),barline:i<bars.length-1 || tokens.at(-1)==='|'}));
    });
    return changeId===before ? null : nextRanges;
  }
});

// Share in-flight and completed chord lookups across replays. A failed lookup can be retried.
const voicingCache=new Map();
async function loadVoicings(harmony) {
  const symbols=[...new Set(harmony.flatMap(change=>change.symbols))];
  const missing=symbols.filter(symbol=>!voicingCache.has(symbol));
  if(missing.length) {
    const batch=request('/api/chords/voicings','POST',{symbols:missing});
    for(const symbol of missing) {
      voicingCache.set(symbol,batch.then(result=>{
        const tones=result.voicings?.[symbol];
        if(!Array.isArray(tones)||!tones.length||!tones.every(Number.isInteger))throw Error('Missing playback pitches for '+symbol+'.');
        return tones;
      }).catch(err=>{voicingCache.delete(symbol);throw err;}));
    }
  }
  const pitches=await Promise.all(symbols.map(symbol=>voicingCache.get(symbol)));
  return new Map(symbols.map((symbol,i)=>[symbol,pitches[i]]));
}

function stopPlayback() {
  if(playback) {
    clearTimeout(playback.timer);
    playback.context.close().catch(()=>{});
    playback=null;
  }
  $('play').classList.remove('playing');$('play').lastElementChild.textContent='Play';
}
async function togglePlayback() {
  if(playback){stopPlayback();return;}
  if(!detail)return;
  const performance=buildPerformance(detail.score);
  if(!performance.duration){notice('Add notes or chord symbols to play this score.');return;}
  const Audio=window.AudioContext||window.webkitAudioContext;
  if(!Audio)throw Error('This browser does not support audio playback.');
  const context=new Audio(), session={context,chordBus:null,timer:null};
  playback=session;
  $('play').classList.add('playing');$('play').lastElementChild.textContent='Stop';
  try {
    // Resume inside the click gesture. Start the common clock only after voicings are ready.
    const [,voicings]=await Promise.all([context.resume(),loadVoicings(performance.harmony)]);
    if(playback!==session)return; // Stop, a score switch, or a later Play superseded this request.
    if(performance.harmony.length) {
      session.chordBus=context.createGain();
      session.chordBus.gain.value=$('play-chords').checked?1:0;
      session.chordBus.connect(context.destination);
    }
    const end=schedulePerformance(context,performance,voicings,session.chordBus);
    session.timer=setTimeout(()=>{if(playback===session)stopPlayback();},(end-context.currentTime+.03)*1000);
  } catch(err) {
    if(playback!==session)return;
    stopPlayback();
    throw err;
  }
}
function setChordAudibility() {
  if(!playback?.chordBus)return;
  const gain=playback.chordBus.gain, now=playback.context.currentTime;
  // Fade this bus only: muting must not restart a held chord or move a melody onset.
  gain.cancelScheduledValues(now);
  gain.setValueAtTime(gain.value,now);
  gain.linearRampToValueAtTime($('play-chords').checked?1:0,now+.012);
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
$('play-chords').onchange=setChordAudibility;
$('score-settings').onclick=()=>guard(scoreSettings);$('download').onclick=()=>guard(download);
for(const [name,id] of Object.entries(modeButtons)) {
  $(id).onclick=()=>toggleTool(name);
}
function toggleTool(name) {
  setMode(mode===name?'select':name);
  $('staff').focus({preventScroll:true});
}
function chordAtSelection() {
  const bar=currentBar();
  const tick=selected.index<0 ? (selected.fragmentStart || 0) : boundaries(bar)[selected.index];
  return editChord(bar.id,tick);
}
$('chord-at-selection').onclick=()=>guard(chordAtSelection);
$('score-title').onchange=()=>{
  const title=$('score-title').value.trim();
  if(!title){paint();notice('A score needs a title.');return;}
  edit(s=>{s.title=title;});
};
function changeDuration(value) {
  // Placement modes choose the next symbol. Selection edits the existing note or rest.
  if(mode!=='note' && mode!=='rest' && selected.index>=0) {
    const bar=currentBar(), token=bar.tokens[selected.index];
    if(token.split(':')[1]!==value && !edit(()=>{
      bar.tokens[selected.index]=token.split(':')[0]+':'+value;
    })) {
      paint();  // A full bar or a revision conflict keeps its previously written duration.
      return;
    }
  }
  nextDuration=value;
  $('duration').value=value;staff.setEntryDuration(value);
}
$('duration').onchange=()=>changeDuration($('duration').value);
function stepDuration(longer) {
  // The dropdown orders the values from whole to sixteenth. Stop at either end.
  const menu=$('duration'), option=menu.options[menu.selectedIndex+(longer?-1:1)];
  if(option)changeDuration(option.value);
}
$('add-note').onclick=()=>insertToken(inKey('C',4));$('add-bar').onclick=addBar;$('remove').onclick=removeEvent;
$('add-line').onclick=addLine;$('join-line').onclick=joinLine;
$('open-line-end').onclick=toggleOpenEnd;$('continue-bar').onclick=changeContinuation;
$('add-voice').onclick=createVoice;
$('unlink-bar').onclick=()=>{
  edit(score=>{unlinkVoice(score,selected.measureId);});
  $('staff').focus({preventScroll:true});revealSelectedMeasure();
};
$('link-target-bar').onchange=()=>{$('apply-bar-link').disabled=!$('link-target-bar').value;};
$('apply-bar-link').onclick=()=>{
  finishBarLink($('link-target-bar').value);$('staff').focus({preventScroll:true});
};
for(const btn of document.querySelectorAll('[data-acc]'))btn.onclick=()=>{
  const pitch=currentBar().tokens[selected.index]?.split(':')[0];
  if(!pitch || pitch==='R'){notice('Select a pitched note.');return;}
  replacePitch(pitch[0]+btn.dataset.acc+pitch.at(-1));
};
// Dragging explicitly targets a staff position. Clicking the rest tool only arms placement.
for(const [id,kind] of [['add-note','note'],['entry-rests','rest']]){
  const button=$(id);button.draggable=true;
  if(kind==='note')button.title+=' · Drag onto the staff';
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
$('shortcuts').onclick=()=>guard(()=>openShortcutSettings(modal,shortcutBindings,bindings=>{
  applyShortcutBindings(writeShortcuts(undefined,bindings));
}));
document.addEventListener('keydown',e=>{
  if(!detail||lock||conflicted||e.defaultPrevented||e.isComposing||e.keyCode===229||$('dialog').open||
     e.target.isContentEditable||e.target.closest?.('input,textarea,select,[role="textbox"]'))return;
  if(e.ctrlKey||e.metaKey) {
    if(e.key.toLowerCase()==='z'){e.preventDefault();history(!e.shiftKey);}
    if(e.key.toLowerCase()==='s'){e.preventDefault();guard(flush);}
    return;
  }
  const onStaff=$('staff').contains(e.target), key=eventShortcutKey(e);
  // Shift with a pitch letter (or R) keeps direct notation entry available even when remapped.
  const directEntry=e.shiftKey && key && /^[a-gr]$/.test(key);
  if(key && !directEntry && (e.target===document.body || $('score-editor').contains(e.target))) {
    const action=Object.keys(shortcutBindings).find(name=>shortcutBindings[name]===key);
    if(action) {
      e.preventDefault();
      if(action==='longer'||action==='shorter')stepDuration(action==='longer');
      else if(!e.repeat)toggleTool(action);
      return;
    }
  }
  if(!onStaff)return;
  if(e.key==='Escape'){e.preventDefault();setMode('select');return;}
  if(e.key==='Enter' || e.key===' ') {
    if(e.altKey || e.shiftKey)return;
    e.preventDefault();
    if(e.repeat)return;
    if(e.key===' ')addBar();
    else if(mode==='link')finishBarLink(selected.measureId);
    else if(mode==='chord')guard(chordAtSelection);
    else if(mode==='slur'||mode==='tie')onStaffSelect(selected.measureId,selected.index);
    else addLine();
    return;
  }
  if(e.key==='ArrowRight'||e.key==='ArrowLeft'){
    e.preventDefault();const delta=e.key==='ArrowRight'?1:-1;
    if(e.altKey)moveAdjacent(delta);else selectNeighbor(delta);
  }
  else if(e.key==='ArrowUp'||e.key==='ArrowDown'){
    e.preventDefault();
    if(e.altKey)selectVoice(e.key==='ArrowUp'?-1:1);
    else stepPitch(e.key==='ArrowUp'?1:-1);
  }
  else if(e.key==='Delete'||e.key==='Backspace'){e.preventDefault();removeEvent();}
  else if(directEntry && key==='r'){e.preventDefault();replacePitch('R');}
  else if(key && /^[a-g]$/.test(key)){
    e.preventDefault();
    const previous=currentBar().tokens[Math.max(0,selected.index)]?.split(':')[0];
    const octave=previous&&previous!=='R'?Number(previous.at(-1)):4;
    replacePitch(inKey(key.toUpperCase(),octave));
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
