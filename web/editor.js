import { StaffEditor } from './notation.js';
import { SourcePanel } from './sources.js';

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
const staff = new StaffEditor($('staff'), {
  select: (measureId,index)=>select(measureId,index),
  repitch: (measureId,index,pitch)=>{select(measureId,index);replacePitch(pitch);}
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

function paint() {
  if(!detail)return;
  const score=detail.score;
  if(!score.measures.some(bar=>bar.id===selected.measureId))selected={measureId:score.measures[0].id,index:-1};
  const bar=currentBar();
  selected.index=Math.min(selected.index,bar.tokens.length-1);
  $('score-title').value=score.title;$('paper-title').textContent=score.title;
  const duration=bar.tokens[selected.index]?.split(':')[1]||nextDuration;
  $('duration').value=duration;
  $('score-summary').textContent=score.measures.length+' '+(score.measures.length===1?'bar':'bars')+' · '+score.beats+'/'+score.beat_type+' · '+keys[score.fifths+7]+' major key signature';
  $('selection-label').textContent='Bar '+(barIndex()+1)+(selected.index>=0?' · '+bar.tokens[selected.index]:' selected');
  $('undo').disabled=!undoStack.length;$('redo').disabled=!redoStack.length;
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
    button.onclick=()=>guard(()=>openScore(entry.id));list.append(button);
  }
}

function select(measureId,index) {
  if(!detail || lock)return;
  const moved=selected.measureId!==measureId || selected.index!==index;
  selected={measureId,index};paint();
  if(moved)inspector.refreshSelection();
}

function applyDetail(next,{newSession=false}={}) {
  const switchScore=detail?.id!==next.id;
  detail=next;
  if(newSession||switchScore) {
    stopPlayback();undoStack=[];redoStack=[];dirty=false;conflicted=false;
    selected={measureId:next.score.measures[0].id,index:-1};
    localStorage.setItem('scorelab.selected',next.id);
  }
  const i=library.findIndex(s=>s.id===next.id);
  const item={id:next.id,title:next.score.title};
  if(i>=0)library[i]=item;else library.unshift(item);
  drawLibrary();paint();inspector.update(detail);
  setStatus('Saved · r'+detail.revision);
}

function edit(operation) {
  if(!detail||lock||conflicted)return;
  const snapshot={score:clone(detail.score),selection:{...selected}};
  try {
    operation(detail.score);
    const invalid=isValidMusic(detail.score);
    if(invalid>=0)throw Error('Bar '+(invalid+1)+' exceeds its meter. Shorten a note or add a new bar.');
  } catch(err) {
    detail.score=snapshot.score;selected=snapshot.selection;paint();notice(err.message);return;
  }
  if(JSON.stringify(snapshot.score)===JSON.stringify(detail.score)){paint();return;}
  undoStack.push(snapshot);if(undoStack.length>80)undoStack.shift();
  redoStack=[];scheduleSave();paint();inspector.refreshSelection();
}

function history(backwards) {
  if(!detail||lock||conflicted)return;
  const source=backwards?undoStack:redoStack,destination=backwards?redoStack:undoStack;
  if(!source.length)return;
  destination.push({score:clone(detail.score),selection:{...selected}});
  const old=source.pop();detail.score=old.score;selected=old.selection;
  scheduleSave();paint();inspector.refreshSelection();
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
          const item=library.find(s=>s.id===detail.id);
          if(item)item.title=detail.score.title;
          drawLibrary();setStatus('Saved · r'+detail.revision);
        }
      } catch(err) {
        setStatus(err.status===409?'Revision conflict':'Save failed · edit or retry');
        if(err.status===409) {conflicted=true;setTimeout(resolveConflict,0);}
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

function modal(title,body,ok='Apply',cancel='Cancel') {
  // Markup here is fixed by the app. User-generated titles are assigned via input.value.
  const d=$('dialog'),content=$('dialog-content'),actions=$('dialog-actions');
  if(d.open)d.close();
  content.innerHTML='<h2></h2>'+body;content.firstChild.textContent=title;
  actions.replaceChildren();
  const back=document.createElement('button');back.type='button';back.className='btn';back.textContent=cancel;
  const yes=document.createElement('button');yes.type='submit';yes.className='btn primary';yes.textContent=ok;
  actions.append(back,yes);d.showModal();
  return new Promise(resolve=>{
    let result=null;
    back.onclick=()=>d.close();
    $('dialog-form').onsubmit=e=>{e.preventDefault();result=new FormData($('dialog-form'));d.close();};
    d.addEventListener('close',()=>resolve(result),{once:true});
  });
}
async function resolveConflict() {
  if(!conflicted)return;
  const choice=await modal('Another tab saved this score','<p>Keep this tab’s notation as a new score, or reload the latest version from the workspace.</p>','Save a copy','Reload latest');
  await guard(async()=>{
    if(choice) {
      const copy=clone(detail.score);copy.title=copy.title+' (local copy)';
      const created=await request('/api/scores','POST',{title:copy.title});
      applyDetail(await request('/api/scores/'+created.id,'PUT',{revision:created.revision,score:copy}),{newSession:true});
    } else applyDetail(await request(scorePath()),{newSession:true});
  });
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
    } else bar.tokens.splice(index,0,pitch+':'+nextDuration);
    selected={measureId:bar.id,index};
  });
}
function addBar() {
  edit(score=>{
    const bar={id:freshId(),tokens:[]};
    score.measures.splice(barIndex()+1,0,bar);selected={measureId:bar.id,index:-1};
  });
}
function removeEvent() {
  edit(score=>{
    const bar=currentBar();
    if(selected.index>=0){bar.tokens.splice(selected.index,1);selected.index=Math.min(selected.index,bar.tokens.length-1);}
    else if(score.measures.length===1){bar.tokens=[];}
    else {const target=barIndex();score.measures.splice(target,1);selected={measureId:score.measures[Math.min(target,score.measures.length-1)].id,index:-1};}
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
  ready:()=>modelReady,notice,measureId:()=>selected.measureId,barNumber:()=>barIndex()+1,availableBars:()=>detail.score.measures.length-barIndex(),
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
  verify:(pageId,box,count,consent)=>locked(async()=>{
    const ids=detail.score.measures.slice(barIndex(),barIndex()+count).map(bar=>bar.id);
    const result=await request(scorePath('/verify'),'POST',{page_id:pageId,box,revision:detail.revision,measure_ids:ids,consent});
    if(result.anchors){detail.anchors=result.anchors;inspector.refreshSelection(true);}
    return result;
  }),
  apply:(tokens,count)=>edit(score=>{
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
    const start=barIndex();
    const bars=pieces.map((values,i)=>({id:i<count&&score.measures[start+i]?score.measures[start+i].id:freshId(),tokens:values}));
    score.measures.splice(start,count,...bars);selected={measureId:bars[0].id,index:-1};
  })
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
  const events=detail.score.measures.flatMap(bar=>bar.tokens);
  if(!events.length){notice('Add notes to play this score.');return;}
  const Audio=window.AudioContext||window.webkitAudioContext;
  if(!Audio)throw Error('This browser does not support audio playback.');
  const context=new Audio();audio=context;await context.resume();
  if(audio!==context)return;
  const pitchOffsets={C:0,D:2,E:4,F:5,G:7,A:9,B:11};
  let when=context.currentTime+.04;
  for(const event of events) {
    const [pitch,duration]=event.split(':');
    const seconds=lengths[duration]*.125;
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
$('undo').onclick=()=>history(true);$('redo').onclick=()=>history(false);
$('play').onclick=()=>guard(togglePlayback);$('transpose').onclick=()=>guard(transpose);
$('score-settings').onclick=()=>guard(scoreSettings);$('download').onclick=()=>guard(download);
$('score-title').onchange=()=>{
  const title=$('score-title').value.trim();
  if(!title){paint();notice('A score needs a title.');return;}
  edit(s=>{s.title=title;});
};
$('duration').onchange=()=>{
  nextDuration=$('duration').value;
  if(selected.index>=0)edit(()=>{
    const bar=currentBar();bar.tokens[selected.index]=bar.tokens[selected.index].split(':')[0]+':'+nextDuration;
  });
};
$('rest').onclick=()=>replacePitch('R');
$('add-note').onclick=()=>insertToken(inKey('C',4));$('add-bar').onclick=addBar;$('remove').onclick=removeEvent;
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
$('shortcuts').onclick=()=>modal('Keyboard shortcuts','<p>Focus the staff. Use ← and → to select notes, and ↑ and ↓ to move a pitch by one staff position.</p><p>A–G sets the pitch. R enters a rest. With a bar selected, these keys insert a note or rest. Delete removes the selection.</p><p>Use Ctrl/Cmd+Z to undo and Ctrl/Cmd+Shift+Z to redo. Drag <b>+ Note</b> or <b>Rest</b> onto the staff to place a symbol.</p>','Done','Close');
document.addEventListener('keydown',e=>{
  if(!detail||lock||$('dialog').open||e.target.closest?.('input,textarea,select,[contenteditable=true]'))return;
  if(e.ctrlKey||e.metaKey) {
    if(e.key.toLowerCase()==='z'){e.preventDefault();history(!e.shiftKey);}
    if(e.key.toLowerCase()==='s'){e.preventDefault();guard(flush);}
    return;
  }
  if(!$('staff').contains(e.target))return;
  if(e.key==='ArrowRight'||e.key==='ArrowLeft'){e.preventDefault();selectNeighbor(e.key==='ArrowRight'?1:-1);}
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
  const first=id?await request('/api/scores/'+id):await request('/api/scores','POST',{title:'Morning study',example:true});
  applyDetail(first,{newSession:true});
});
