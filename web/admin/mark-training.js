// The symbol reader has its own checkpoint and can train on the base install.
const root='/api/admin/staff-marks', start=document.querySelector('#mark-start');
const activate=document.querySelector('#mark-activate'), status=document.querySelector('#mark-model-status');
let state, refresh;
async function request(path='',method='GET'){
  const response=await fetch(root+path,{method});const body=await response.json();
  if(!response.ok)throw Error(body.detail || 'Staff-mark request failed.');
  return body;
}
function show(next){
  state=next;start.disabled=next.running;activate.hidden=!next.latest || next.latest.version===next.active;
  activate.disabled=next.running || next.pinned;
  status.textContent=next.running?'Training in progress…':next.reviewed_labels+' confirmed mark labels · Active model '+(next.active || 'none')+(next.pinned?' (configured externally)':'');
  const metrics=document.querySelector('#mark-evaluation');
  const lines=[];
  if(next.latest) {
    const {reviewed_splits:splits,reviewed_holdout:holdout,by_kind:kinds}=next.latest;
    // Older receipts carry their total and synthetic measures without a per-work breakdown.
    lines.push(splits ? 'Reviewed marks · '+splits.train+' train · '+splits.val+' validation · '+splits.test+' test'
      : 'Reviewed marks · '+next.latest.reviewed+' in snapshot');
    for(const [split,name] of [['val','Validation'],['test','Test']]){
      const result=holdout?.[split];
      if(result?.expected)lines.push(name+' · recovered '+result.matched+' of '+result.expected+' confirmed marks');
    }
    for(const [kind,m] of Object.entries(kinds || {})){
      lines.push('Synthetic '+kind+' · precision '+Math.round(100*m.precision)+'% · recall '+Math.round(100*m.recall)+'%');
    }
  }
  metrics.textContent=lines.join('\n');
  clearTimeout(refresh);
  if(next.running)refresh=setTimeout(()=>request().then(show).catch(fail),2500);
}
function fail(error){status.textContent=error.message;start.disabled=false;}
start.onclick=async()=>{start.disabled=activate.disabled=true;status.textContent='Training and evaluating a candidate…';
  try{show(await request('/train','POST'));}catch(error){fail(error);}
};
activate.onclick=async()=>{activate.disabled=true;
  try{show(await request('/activate/'+state.latest.id,'POST'));}catch(error){fail(error);}
};
request().then(show).catch(fail);
