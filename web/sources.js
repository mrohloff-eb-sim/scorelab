import {renderMarkReview} from './scan-marks.js';
import {
  boundaries, covers, describeRange, mappedVoices, matchScan, nextVoiceRange, orderedRanges, overlappingVoiceChoices,
  planScanTargets, sourceBarIndex, sourceVoiceName, wholeBar, wholeScanTargets
} from './region-ranges.js';

/* The inspector keeps scan-space coordinates independent of the displayed image size. */
const SVG = 'http://www.w3.org/2000/svg';
const xmlFile = name => /\.(xml|musicxml|mxl)$/i.test(name);
const el = (tag, text, classes = '') => {
  const node = document.createElement(tag);
  node.className = classes;
  if (text !== undefined) node.textContent = text;
  return node;
};

export class SourcePanel {
  constructor(root, actions) {
    this.root = root;
    this.actions = actions;
    this.tab = 'source';
    this.pageId = null;
    this.markRows = [];
    this.markScan = null;
    this.region = null;
    this.drawing = false;
    this.generation = 0;
    this.ranges = [];
    this.mappingId = null;
    this.dirty = false;
    this.consent = false;
    this.activeScore = null;
    this.detail = null;
  }

  update(detail) {
    const previousPage = this.detail?.pages.find(p => p.id === this.pageId);
    const switched = this.activeScore !== detail.id;
    this.detail = detail;
    this.activeScore = detail.id;
    const page = detail.pages.find(p => p.id === this.pageId) || detail.pages[0];
    if (switched || !page || previousPage?.id !== page.id || previousPage?.url !== page.url) {
      this.pageId = page?.id;
      this.clearRegion();
      this.followSelection();
    } else if (this.mappingId) {
      const saved = this.mappings().find(mapping => mapping.id === this.mappingId);
      if (!saved) this.clearRegion();
      else if (!this.dirty) this.loadMapping(saved);
      else if (saved.stale && saved.version===this.mappingVersion+1 && this.savedGeometry===this.geometry(saved)) {
        // Saving an edit to these notes invalidates this exact mapping on the server.
        this.mappingVersion=saved.version;
        this.consent=false;
      }
    } else if (this.autoRange) {
      this.ranges = [wholeBar(this.currentBar())];
    }
    this.render();
  }

  mappings() { return this.detail.mappings || []; }
  currentBar() { return this.detail.score.measures.find(bar => bar.id === this.actions.measureId()) || this.detail.score.measures[0]; }

  clearRegion() {
    this.markRows = [];
    this.markScan = null;
    this.region = null;
    this.preview = null;
    this.mappingId = null;
    this.consent = false;
    this.drawing = false;
    this.dirty = false;
    this.autoRange = true;
    this.ranges = [wholeBar(this.currentBar())];
  }

  geometry(mapping) { return JSON.stringify([mapping.page_id,mapping.box,mapping.ranges]); }

  loadMapping(mapping, focus = false) {
    this.mappingId = mapping.id;
    this.mappingVersion = mapping.version;
    this.savedGeometry = this.geometry(mapping);
    this.pageId = mapping.page_id;
    this.region = [...mapping.box];
    this.markScan = null;
    this.markRows = (mapping.mark_labels || []).map(mark=>({...mark,checked:true,x:(mark.box[0]+mark.box[2])/2}));
    this.ranges = mapping.ranges.map(r => ({...r}));
    this.autoRange = false;
    this.dirty = false;
    this.drawing = false;
    this.consent = Boolean(mapping.consent);
    this.preview = null;
    if (focus && this.ranges.length) this.actions.focusRange(this.ranges[0]);
  }

  matchingMappings() {
    return this.mappings().filter(mapping => mapping.ranges.some(r => covers(r, this.currentBar(), this.actions.noteIndex())));
  }

  followSelection() {
    // Keep an unsaved crop available while the user chooses its target in the score.
    if (this.dirty) return;
    const hits = this.matchingMappings();
    const match = hits.find(m => m.id === this.mappingId) || hits.find(m => m.page_id === this.pageId) || hits[0];
    if (match) this.loadMapping(match);
    else this.clearRegion();
  }

  refreshSelection() {
    if (!this.detail) return;
    if (this.dirty && this.autoRange) this.ranges = [wholeBar(this.currentBar())];
    else this.followSelection();
    this.preview = null;
    this.render();
  }

  newCrop(box) {
    this.clearRegion();
    this.region = [...box];
    this.dirty = true;
  }

  async scanRegion(pageId) {
    const score=this.detail.score, ranges=orderedRanges(score,this.ranges);
    const targets=[...new Set(ranges.map(range=>range.measure_id))];
    const auto=this.autoRange, empty=targets.length===1 && score.measures.find(bar=>bar.id===targets[0])?.tokens.length===0;
    const follows=auto || wholeScanTargets(score,ranges).length>0;
    const destination=JSON.stringify([this.detail.id,pageId,this.region,this.ranges,this.mappingId]);
    // The melody reader emits one sequence. For a layered crop request just the symbol detector.
    const marksOnly=mappedVoices(score,ranges).size>1;
    const result=await (marksOnly
      ? this.actions.recognize(pageId,this.region,targets.slice(0,1),false,true)
      : this.actions.recognize(pageId,this.region,targets,follows));
    if(destination!==JSON.stringify([this.detail.id,this.pageId,this.region,this.ranges,this.mappingId]))return;
    this.markScan=result;
    this.preview=marksOnly?null:result;
    const saved=this.markRows.filter(row=>row.checked);
    // Keep confirmed symbols and their corrected boxes when the user scans a crop again.
    this.markRows=[...saved,...(result.marks || []).filter(mark=>!saved.some(row=>row.kind===mark.kind &&
      row.box.every((v,i)=>Math.abs(v-mark.box[i])<0.01))).map(mark=>({...mark,checked:false}))];
    if(!marksOnly && !this.mappingId && result.tokens?.length){
      this.preview.matches=matchScan(this.detail.score,result);
      this.preview.destination={ranges:ranges.map(range=>({...range})),auto};
      // An empty voice or explicit mapping is a writing destination, even when another voice
      // already plays the same melody. Exact matches remain available for intentional linking.
      if(empty || !auto)this.preview.matchIndex='manual';
      else if(this.preview.matches.count===1)this.useMatch(0);
    }
    this.render();
  }

  restoreDestination() {
    const destination=this.preview.destination;
    this.preview.matchIndex='manual';
    this.ranges=destination.ranges.map(range=>({...range}));
    this.autoRange=destination.auto;
    this.actions.focusRange(this.ranges[0]);
  }

  renderBarApplication(panel,targets,label) {
    const score=this.detail.score, start=targets[0];
    const protectedIds=new Set([...Object.keys(this.detail.anchors || {}),
      ...this.mappings().flatMap(mapping=>mapping.ranges.map(range=>range.measure_id))]);
    try {
      // Preview and commit use the same timeline planner, including holes in a voice.
      const plan=planScanTargets(score,start,this.preview,targets,protectedIds);
      const bars=plan.firstNumber===plan.lastNumber?'bar '+plan.firstNumber:'bars '+plan.firstNumber+'–'+plan.lastNumber;
      const append=plan.appended ? ' Adds '+plan.appended+' new '+(plan.appended===1?'bar':'bars')+' at the end of the score.' : '';
      panel.append(el('p','Destination: voice '+plan.voice+', '+bars+'.'+append,'hint'));
    } catch(error) {
      panel.append(el('p',error.message,'hint'));
      return;
    }
    panel.append(this.button(label,()=>{
      this.dirty=true;
      const updated=this.actions.apply(this.preview,start,targets);
      if(updated){this.ranges=updated;this.autoRange=false;this.preview=null;this.render();}
    }));
  }

  button(label, fn, className = 'btn small') {
    const button = el('button', label, className);
    button.type = 'button';
    button.addEventListener('click', () => this.run(fn));
    return button;
  }

  async run(fn) {
    try { await fn(); } catch (err) { this.actions.notice(err.message || String(err)); }
  }

  async files(files) {
    const items = [...files];
    if (!items.length) return;
    const scores = items.filter(file => xmlFile(file.name));
    if (scores.length > 1) throw Error('Import one MusicXML score at a time.');
    if (scores.length) await this.actions.importXML(scores[0]);
    const pages = items.filter(file => !xmlFile(file.name));
    if (pages.length) await this.actions.upload(pages);
  }

  changePage(id) {
    this.pageId = id;
    this.clearRegion();
    this.render();
  }

  render() {
    if (!this.detail) return;
    this.actions.highlight(this.tab === 'source' && this.region ? this.ranges : []);
    const version = ++this.generation;
    const root = this.root;
    root.replaceChildren(el('h2','Inspector'));
    const tabs = el('div', undefined, 'source-tabs');
    tabs.setAttribute('role','tablist');
    for (const [tab, title] of [['source','Original scan'],['xml','Raw MusicXML']]) {
      const button = this.button(title, () => {this.tab = tab; this.render();}, '');
      button.setAttribute('role','tab');
      button.setAttribute('aria-selected', String(this.tab === tab));
      tabs.append(button);
    }
    root.append(tabs);
    if (this.tab === 'xml') {
      const pre = el('pre','Loading MusicXML…');
      root.append(pre);
      this.actions.loadXML().then(xml => {if (version === this.generation) pre.textContent = xml;})
        .catch(err => {if (version === this.generation) pre.textContent = err.message;});
      return;
    }
    const input = el('input');
    input.type='file'; input.multiple=true; input.hidden=true;
    input.accept='.pdf,.png,.jpg,.jpeg,.webp,.tif,.tiff,.bmp,.xml,.musicxml,.mxl';
    input.onchange = () => this.run(() => this.files(input.files));
    const drop = el('div', undefined, 'dropbox');
    const icon = el('span', '⇧', 'upload-icon'); icon.setAttribute('aria-hidden','true');
    drop.append(icon, el('strong','Drop sheet music here'), this.button('Browse files', () => input.click()),el('span','PDF, images or MusicXML'),input);
    drop.ondragover = event => {
      if (!event.dataTransfer.types.includes('Files')) return;
      event.preventDefault();drop.classList.add('drag-over');
    };
    drop.ondragleave = () => drop.classList.remove('drag-over');
    drop.ondrop = event => {
      if (!event.dataTransfer.files.length) return;
      event.preventDefault();drop.classList.remove('drag-over');
      this.run(() => this.files(event.dataTransfer.files));
    };
    root.append(drop);
    if(!this.detail.pages.length)root.append(el('p','MusicXML import supports treble, bass, alto and tenor clefs, voices, chord notes and rests.','hint'));
    if (!this.detail.pages.length) return;
    const pages = this.detail.pages, page = pages.find(p => p.id === this.pageId) || pages[0];
    root.append(el('div', 'Source pages', 'source-label'));
    const list = el('ol', undefined, 'page-list');
    const reorder = (from, to) => {
      if (from === to || to < 0 || to >= pages.length) return;
      const ids = pages.map(p => p.id);
      ids.splice(to,0,ids.splice(from,1)[0]);
      return this.actions.reorder(ids);
    };
    pages.forEach((item, index) => {
      const li = el('li', undefined, item.id === page.id ? 'active' : '');
      const name = this.button((index+1)+'. '+item.name, () => this.changePage(item.id),'page-name');
      name.title = item.name+' · Drop an image or a single-page PDF to replace this page';
      const up = this.button('↑', () => reorder(index,index-1),'tiny');
      up.disabled = index === 0;
      up.setAttribute('aria-label','Move page '+(index+1)+' earlier');
      const down = this.button('↓', () => reorder(index,index+1),'tiny');
      down.disabled = index === pages.length-1;
      down.setAttribute('aria-label','Move page '+(index+1)+' later');
      li.draggable = true;
      li.ondragstart = event => event.dataTransfer.setData('application/x-scorelab-page', item.id);
      li.ondragover = event => {
        if(event.dataTransfer.types.includes('application/x-scorelab-page') || event.dataTransfer.types.includes('Files')){
          event.preventDefault();li.classList.add('drag-over');
        }
      };
      li.ondragleave = () => li.classList.remove('drag-over');
      li.ondrop = event => {
        li.classList.remove('drag-over');
        if(event.dataTransfer.files.length){
          event.preventDefault();
          const files=[...event.dataTransfer.files];
          if(files.length!==1 || xmlFile(files[0].name)){this.actions.notice('Drop one image or a one-page PDF to replace this page.');return;}
          this.run(()=>this.actions.replace(item.id,files[0]));return;
        }
        const id=event.dataTransfer.getData('application/x-scorelab-page');
        const from=pages.findIndex(p=>p.id===id);
        if(from<0)return;
        event.preventDefault();
        this.run(()=>reorder(from,index));
      };
      li.append(name,up,down);list.append(li);
    });
    root.append(list,el('p','Drag pages to reorder. Drop a new image onto a page to replace it.','hint'));
    this.renderMappings(root);
    this.drawPage(root,page);
    const tools = el('div',undefined,'actionset');
    tools.append(this.button(this.drawing ? 'Cancel drawing' : 'Draw region', () => {
      this.drawing = this.drawing ? false : 'new'; this.render();
    }));
    if (this.mappingId && !this.drawing) tools.append(this.button('Redraw selected region', () => {
      this.drawing = 'edit'; this.render();
    }));
    const replacement=el('input');replacement.type='file';replacement.hidden=true;
    replacement.accept='.pdf,.png,.jpg,.jpeg,.webp,.tif,.tiff,.bmp';
    replacement.onchange=()=>{if(replacement.files.length)this.run(()=>this.actions.replace(page.id,replacement.files[0]));};
    tools.append(this.button('Replace page',()=>replacement.click()),replacement);
    root.append(tools);
    if (this.drawing) root.append(el('p','Drag around the music on this line. Regions can overlap to include slurs and other markings.','hint'));
    else if (!this.region) root.append(el('p','Select a detected staff or draw a box around a passage.','hint'));
    if (!this.region) return;
    const issue=this.renderRanges(root);
    const multiple=mappedVoices(this.detail.score,this.ranges).size>1;
    tools.append(this.button(this.drawing==='mark'?'Cancel marking':'Mark a missed symbol',()=>{
      this.drawing=this.drawing==='mark'?false:'mark';this.render();
    }));
    if(this.drawing==='mark')root.append(el('p','Draw a tight box around one symbol inside the selected crop.','hint'));
    const scan=this.button(multiple?'Scan symbols':'Scan selected region',()=>this.scanRegion(page.id));
    scan.disabled=Boolean(issue) || !this.actions.ready(multiple);
    root.append(scan);
    if (multiple) {
      root.append(el('p','Review the notes in each voice on the score. Scan symbols finds clefs, meters, chords and fermatas in this crop.','hint'));
      if (this.markScan && !this.markScan.marks?.length) root.append(el('p','No symbols detected. Use Mark a missed symbol to label one.','hint'));
    }
    if(!this.actions.ready(multiple))root.append(el('p',multiple?'Symbol scanner unavailable. You can mark a missed symbol by hand.':'Scanner model unavailable. Enter the notes manually or import MusicXML.','hint'));
    if(this.preview && !multiple && !issue) {
      const p=el('div',undefined,'result');
      const notes=this.preview.tokens || [];
      p.append(el('strong','Scan suggestion'),el('div',notes.join(' ') || 'No notes detected.'));
      if(notes.join(' ')!==this.preview.observed_tokens.join(' ')) {
        const meters=(this.preview.meters || [this.detail.score]).map(m=>m.beats+'/'+m.beat_type);
        p.append(el('p','Bar divisions follow '+[...new Set(meters)].join(', ')+'.','hint'));
      }
      for(const warning of this.preview.warnings || [])p.append(el('p',warning,'hint'));
      const matches=this.preview.matches;
      if(matches?.count===0)p.append(el('p','No exact match in the score. Set the passage manually or apply the suggestion.','hint'));
      if(matches?.count) {
        const selected=this.preview.matchIndex;
        if(matches.count===1 && selected===0)p.append(el('p','One exact match. The mapped passage is filled in for review.','hint'));
        const label=el('label',undefined,'match-choice');label.append(el('span',`${matches.count} matching ${matches.count===1?'passage':'passages'}`));
        const input=el('select');input.setAttribute('aria-label','Matching passages');
        input.append(new Option('Choose a passage…',''),new Option('Use my selected destination','manual'));
        const index=sourceBarIndex(this.detail.score);
        matches.passages.forEach((ranges,i)=>input.append(new Option(ranges.map(r=>describeRange(this.detail.score,r,index)).join(', '),String(i))));
        input.value=selected===undefined?'':String(selected);
        input.onchange=()=>{
          if(input.value==='manual') this.restoreDestination();
          else if(input.value!=='') this.useMatch(Number(input.value));
          this.render();
        };
        label.append(input);p.append(label);
        if(matches.count>matches.passages.length)p.append(el('p',`Showing the first ${matches.passages.length}. Use the range controls for another occurrence.`,'hint'));
      }
      if(notes.length && (!(matches?.count) || this.preview.matchIndex==='manual')) {
        const first=this.ranges[0], bar=this.detail.score.measures.find(m=>m.id===first.measure_id);
        if(this.autoRange || (this.ranges.length===1 && bar && !bar.tokens.length)) {
          this.renderBarApplication(p,[first.measure_id],'Apply to selected bars');
        } else {
          if(this.ranges.every(range=>range.end>range.start))
            p.append(this.button('Apply to mapped ranges',()=>this.actions.applyRanges(
              orderedRanges(this.detail.score,this.ranges),this.preview.observed_tokens)));
          const ranges=orderedRanges(this.detail.score,this.ranges);
          const targets=wholeScanTargets(this.detail.score,ranges);
          const batches=this.preview.bars;
          if(targets.length && (targets.length!==batches.length ||
                  batches.some((b,i)=>b.tie_in.length || boundaries(b).at(-1)!==ranges[i].end))) {
            const label=batches.length>targets.length ? 'Apply from mapped bars' : 'Replace whole mapped bars';
            this.renderBarApplication(p,targets,label);
          }
        }
      }
      root.append(p);
    }
    renderMarkReview(this,root);
    const opt=el('label',undefined,'opt');
    const check=el('input');check.type='checkbox';check.checked=this.consent;
    check.onchange=()=>{this.consent=check.checked; this.dirty=true;};
    opt.append(check,el('span',multiple?'Include this verified region in the multi-voice dataset.':'Contribute this verified region to scanner training.'));
    const save = async verified => {
      const result = await this.actions.saveMapping(this.mappingId,{
        page_id:this.pageId, box:[...this.region], ranges:orderedRanges(this.detail.score,this.ranges),
        mark_labels:this.markRows.filter(row=>row.checked).map(({kind,value,box})=>({kind,value,box})),
        verified, consent:verified && this.consent, version:this.mappingId ? this.mappingVersion : undefined
      });
      this.loadMapping(result);this.render();
      const status = !verified ? 'Draft mapping saved.' : !this.consent ? 'Source region verified.'
        : multiple ? 'Source region verified and included in the multi-voice dataset.'
        : result.training_eligible ? 'Source region verified and added to training.' : 'Source region verified. '+(result.training_reason || 'This passage cannot be used for training.');
      const count=result.verified && result.consent ? result.mark_labels?.length : 0;
      this.actions.notice(status+(count?' '+count+' checked staff markings contributed.':''));
    };
    const buttons=el('div',undefined,'actionset');
    const draft=this.button('Save as draft',()=>save(false));
    const verify=this.button('Verify against original',()=>save(true),'btn small primary');
    draft.disabled=verify.disabled=Boolean(issue || (this.preview?.matches?.count && this.preview.matchIndex===undefined));
    buttons.append(draft,verify);
    if(this.mappingId) buttons.append(this.button('Remove mapping',async()=>{
      if(await this.actions.deleteMapping(this.mappingId,this.mappingVersion)) {
        this.clearRegion(); this.render(); this.actions.notice('Region mapping removed.');
      }
    },'btn small danger-text'));
    root.append(opt,buttons);
  }

  useMatch(index) {
    // Suggestions remain local and unverified until explicitly saved or reviewed.
    this.ranges=this.preview.matches.passages[index].map(range=>({...range}));
    this.preview.matchIndex=index;
    this.autoRange=false;
    this.dirty=true;
    this.actions.focusRange(this.ranges[0]);
  }

  renderMappings(root) {
    const mappings = this.mappings();
    if (!mappings.length) return;
    const index=sourceBarIndex(this.detail.score);
    const field = el('label',undefined,'mapping-picker');
    const choose = el('select');
    choose.setAttribute('aria-label','Saved regions');
    choose.append(new Option('Choose a saved region…',''));
    // A selector keeps nested or identical boxes reachable, including links on other pages.
    this.detail.pages.forEach((page,pageIndex) => {
      const group = el('optgroup');group.label='Page '+(pageIndex+1)+' · '+page.name;
      mappings.filter(m=>m.page_id===page.id).forEach((m,i)=>{
        const summary = m.ranges.map(r=>describeRange(this.detail.score,r,index)).join(', ');
        group.append(new Option(`${i+1}. ${summary} · ${m.stale ? 'Needs review' : m.verified ? 'Verified' : 'Draft'}`,m.id));
      });
      if(group.children.length)choose.append(group);
    });
    choose.value=this.mappingId || '';
    choose.onchange=()=>{
      const mapping=mappings.find(m=>m.id===choose.value);
      if(mapping)this.loadMapping(mapping,true); else this.clearRegion();
      this.render();
    };
    field.append(el('span','Saved regions','source-label'),choose);root.append(field);
    const hits = this.matchingMappings();
    if (hits.length>1) {
      const links=el('div',undefined,'mapping-links');
      links.append(el('span','Regions for this selection','hint'));
      for(const m of hits){
        const page=this.detail.pages.findIndex(p=>p.id===m.page_id)+1;
        const ordinal=mappings.filter(r=>r.page_id===m.page_id).findIndex(r=>r.id===m.id)+1;
        const b=this.button(`P${page} · R${ordinal}`,()=>{this.loadMapping(m);this.render();},'btn small');
        b.setAttribute('aria-pressed',String(m.id===this.mappingId));links.append(b);
      }
      root.append(links);
    }
  }

  renderRanges(root) {
    const score=this.detail.score, bars=score.measures;
    const barIndex=sourceBarIndex(score);
    const wrap=el('section',undefined,'mapping-ranges');
    wrap.setAttribute('aria-label','Mapped passage');
    wrap.append(el('h3','Mapped passage'));
    const current=this.mappings().find(m=>m.id===this.mappingId);
    const voices=mappedVoices(score,this.ranges);
    if(current?.verified && current.consent && !current.training_eligible && current.training_reason && voices.size===1) {
      wrap.append(el('p',current.training_reason,'hint'));
    }
    if(current?.stale) wrap.append(el('p','The notation changed. Check the highlighted events and verify this passage again.','hint'));
    wrap.append(el('p','Choose the first and last note or rest visible in the crop. For a bar split over two lines, map each crop to its part of the same bar.','hint'));
    if (voices.size>1) {
      const names=[...voices].map(voice=>sourceVoiceName(score,voice)).join(', ');
      wrap.append(el('p','Voices in this region: '+names+'.','region-voices'));
    }
    const changed = () => {
      // Changing which parts the crop represents requires a fresh choice to contribute it.
      const next=mappedVoices(score,this.ranges);
      if (voices.size!==next.size || [...voices].some(voice=>!next.has(voice))) this.consent=false;
      this.dirty=true;this.autoRange=false;this.markScan=null;this.preview=null;this.render();
    };
    this.ranges.forEach((range,i)=>{
      const section=el('fieldset',undefined,'mapping-range');
      const bar=barIndex.get(range.measure_id)?.bar;
      const voice=bar && sourceVoiceName(score,bar.voice ?? 1);
      section.append(el('legend','Range '+(i+1)+(voices.size>1 && voice?' · '+voice:'')));
      const select = (name,options,value,change) => {
        const field=el('label'), input=el('select');
        field.append(el('span',name),input);
        input.setAttribute('aria-label',`${name} for range ${i+1}`);
        for (const [label,val] of options) input.append(new Option(label,String(val)));
        input.value=String(value);
        if(input.selectedIndex===-1) { const opt=new Option('Choose…','',true,true);opt.disabled=true;input.prepend(opt); }
        input.onchange=()=>{change(input.value);changed();};
        section.append(field);
      };
      select('Bar',bars.map(bar=>[barIndex.get(bar.id).label,bar.id]),range.measure_id,id=>{
        this.ranges[i]=wholeBar(bars.find(bar=>bar.id===id));
      });
      if(bar?.tokens.length) {
        const ticks=boundaries(bar);
        const name = (token,n) => `${n+1} · ${token}`;
        select('First event',bar.tokens.map((token,n)=>[name(token,n),ticks[n]]),range.start,v=>{
          range.start=Number(v);
          if(range.start>=range.end){range.end=ticks[ticks.indexOf(range.start)+1];delete range.barline;}
        });
        select('Last event',bar.tokens.map((token,n)=>[name(token,n),ticks[n+1]]),range.end,v=>{
          range.end=Number(v);
          if(range.end<=range.start)range.start=ticks[ticks.indexOf(range.end)-1];
          delete range.barline;
        });
        if(range.end===ticks.at(-1)) {
          const label=el('label',undefined,'barline-control');
          const input=el('input');input.type='checkbox';
          input.checked=range.barline ?? (range.end===barIndex.get(bar.id).closingTick);
          input.onchange=()=>{range.barline=input.checked;changed();};
          label.append(input,el('span','Closing barline visible'));section.append(label);
        }
      } else if (bar) section.append(el('p','Empty bar · enter notes or scan this region.','hint'));
      if(this.ranges.length>1)section.append(this.button('Remove range',()=>{this.ranges.splice(i,1);changed();},'tiny danger-text'));
      wrap.append(section);
    });
    const additions=el('div',undefined,'actionset');
    for (const voice of voices) {
      const next=nextVoiceRange(score,this.ranges,voice);
      const add=this.button(voices.size===1?'Add bar range':'Add range to voice '+voice,()=>{
        this.ranges.push(next);changed();
      });
      add.disabled=!next;
      if (!next) add.title='All written ranges in this voice are already mapped.';
      additions.append(add);
    }
    // The free bar selector also permits linking sequential passages in different
    // parts, including older scores where the two voices have no common start.
    if ([...additions.children].every(button=>button.disabled)) {
      const other=bars.find(bar=>!voices.has(bar.voice ?? 1));
      if (other) {
        const add=this.button('Add bar range',()=>{this.ranges.push(wholeBar(other));changed();});
        if (voices.size===1) additions.replaceChildren(add);
        else additions.append(add);
      }
    }
    wrap.append(additions);
    let issue='';
    try { orderedRanges(score,this.ranges); } catch (error) { issue=error.message; }
    if (issue) {
      const alert=el('p',issue,'region-range-error');alert.setAttribute('role','alert');wrap.append(alert);
    } else {
      const choices=overlappingVoiceChoices(score,this.ranges,barIndex);
      if (choices.length) {
        const row=el('div',undefined,'overlap-controls');
        const field=el('label'), select=el('select');
        select.setAttribute('aria-label','Overlapping voice');
        for (const {voice,sameStaff} of choices) {
          select.add(new Option(sourceVoiceName(score,voice)+(sameStaff?' (same staff)':''),String(voice)));
        }
        field.append(el('span','Overlapping voice'),select);
        const add=this.button('Add overlapping voice',()=>{
          const choice=choices.find(option=>option.voice===Number(select.value));
          this.ranges.push(...choice.ranges);changed();
        });
        row.append(field,add);
        wrap.append(row,el('p','Adds this voice across the selected bars. Notes crossing a crop boundary are included in full. You can adjust each range.','hint'));
      }
    }
    root.append(wrap);
    return issue;
  }

  drawPage(root,page) {
    // SVG's screen transformation accounts for independent horizontal/vertical scaling and letterboxing.
    const wrap=el('div',undefined,'preview');
    const svg=document.createElementNS(SVG,'svg');
    svg.setAttribute('viewBox','0 0 '+page.width+' '+page.height);
    svg.setAttribute('aria-label','Original page. Click a suggested region or use Draw region.');
    svg.style.position='relative';svg.style.display='block';svg.style.height='auto';
    svg.style.aspectRatio=page.width+' / '+page.height;
    svg.style.maxHeight='420px';
    const img=document.createElementNS(SVG,'image');
    img.setAttribute('href',page.url);img.setAttribute('width',page.width);img.setAttribute('height',page.height);
    svg.append(img);wrap.append(svg);root.append(wrap);
    const rect=(box,selected)=>{
      const r=document.createElementNS(SVG,'rect');
      r.setAttribute('x',box[0]);r.setAttribute('y',box[1]);
      r.setAttribute('width',Math.max(0,box[2]-box[0]));r.setAttribute('height',Math.max(0,box[3]-box[1]));
      r.setAttribute('fill',selected?'#bf48251b':'#60775a12');
      r.setAttribute('stroke',selected?'#aa3b21':'#698566');
      r.setAttribute('stroke-width',selected?'2':'1');r.setAttribute('vector-effect','non-scaling-stroke');
      svg.append(r);return r;
    };
    (page.regions||[]).forEach((box,i)=>{
      const r=rect(box,false);
      r.setAttribute('role','button');r.setAttribute('tabindex','0');r.setAttribute('aria-label','Select staff region '+(i+1));
      const select=()=>{if(!this.drawing){this.newCrop(box);this.render();}};
      r.onclick=select;r.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();select();}};
    });
    this.mappings().filter(m=>m.page_id===page.id).forEach((m,i)=>{
      const r=rect(m.box,false);r.setAttribute('stroke-dasharray','5 2');
      r.setAttribute('role','button');r.setAttribute('tabindex','0');r.setAttribute('aria-label','Select mapped region '+(i+1));
      const select=()=>{if(!this.drawing){this.loadMapping(m,true);this.render();}};
      r.onclick=select;r.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();select();}};
    });
    if(this.region)rect(this.region,true).setAttribute('pointer-events','none');
    if(this.region && !this.drawing){
      const [x0,y0,x1,y1]=this.region;
      for(const [i,mark] of this.markRows.entries()){
        const [l,t,r,b]=mark.box, x=x0+l*(x1-x0), y=y0+t*(y1-y0);
        const outline=rect([x,y,x0+r*(x1-x0),y0+b*(y1-y0)],false);
        outline.setAttribute('pointer-events','none');outline.setAttribute('stroke','#b54f11');
        const text=document.createElementNS(SVG,'text');text.setAttribute('x',x);
        text.setAttribute('y',Math.max(10,y-2));text.setAttribute('font-size',Math.max(10,(y1-y0)*0.12));
        text.setAttribute('pointer-events','none');text.setAttribute('fill','#963e0d');text.textContent=i+1;svg.append(text);
      }
    }
    if(!this.drawing)return;
    const point=e=>{
      const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(svg.getScreenCTM().inverse());
      return [Math.max(0,Math.min(page.width,Math.round(p.x))),Math.max(0,Math.min(page.height,Math.round(p.y)))];
    };
    let start=null, outline=null, box=null;
    svg.style.cursor='crosshair';
    svg.onpointerdown=e=>{start=point(e);box=null;svg.setPointerCapture(e.pointerId);e.preventDefault();};
    svg.onpointermove=e=>{
      if(!start)return;
      const end=point(e);box=[Math.min(start[0],end[0]),Math.min(start[1],end[1]),Math.max(start[0],end[0]),Math.max(start[1],end[1])];
      outline?.remove();outline=rect(box,true);
    };
    svg.onpointerup=()=>{
      if(box && box[2]-box[0]>=(this.drawing==='mark'?2:5) && box[3]-box[1]>=(this.drawing==='mark'?2:5)) {
        if(this.drawing==='mark'){
          const [l,t,r,b]=this.region;
          if(box[0]<l || box[1]<t || box[2]>r || box[3]>b)this.actions.notice('Draw the symbol inside the selected crop.');
          else {
            const norm=[(box[0]-l)/(r-l),(box[1]-t)/(b-t),(box[2]-l)/(r-l),(box[3]-t)/(b-t)];
            this.markRows.push({kind:'chord',value:'',box:norm,x:norm[0],manual:true,checked:false});
            this.dirty=true;this.drawing=false;
          }
        } else if(this.drawing==='edit'){this.region=box;this.markRows=[];this.markScan=null;this.preview=null;this.dirty=true;this.drawing=false;}
        else this.newCrop(box);
      }
      this.render();
    };
    svg.onpointercancel=()=>this.render();
  }
}
