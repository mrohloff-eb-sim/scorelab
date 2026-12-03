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
    this.region = null;
    this.drawing = false;
    this.generation = 0;
    this.range = 1;
    this.consent = false;
    this.activeScore = null;
    this.detail = null;
  }

  update(detail) {
    const oldPage = this.detail?.pages.find(p => p.id === this.pageId);
    this.detail = detail;
    if (this.activeScore !== detail.id) {
      this.activeScore = detail.id;
      this.consent = false;
      this.pageId = null;
      this.range = 1;
    }
    const page = detail.pages.find(p => p.id === this.pageId) || detail.pages[0];
    if (!page || !oldPage || oldPage.id !== page.id || oldPage.url !== page.url) {
      this.region = null;
      this.preview = null;
      this.drawing = false;
    }
    this.pageId = page?.id;
    this.followAnchor();
    this.render();
  }

  followAnchor(force = false) {
    const measure = this.actions.measureId();
    if (!force && this.anchorMeasure === measure && this.anchorScore === this.detail.id) return;
    this.anchorMeasure = measure;
    this.anchorScore = this.detail.id;
    const anchor = this.detail.anchors?.[measure];
    if (anchor && this.detail.pages.some(page => page.id === anchor.page_id)) {
      this.pageId = anchor.page_id;
      this.region = [...anchor.box];
      this.drawing = false;
    }
  }

  refreshSelection(force = false) {
    // Switching the destination must never silently apply an earlier scan preview.
    this.preview = null;
    this.range = 1;
    if (this.detail) { this.followAnchor(force); this.render(); }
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
    this.region = null;
    this.preview = null;
    this.drawing = false;
    this.render();
  }

  render() {
    if (!this.detail) return;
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
    if(!this.detail.pages.length)root.append(el('p','MusicXML import supports a single treble-clef melody.','hint'));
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
    this.drawPage(root,page);
    const tools = el('div',undefined,'actionset');
    tools.append(this.button(this.drawing?'Cancel drawing':'Draw region',()=>{
      this.drawing=!this.drawing;this.render();
    }));
    const replacement=el('input');replacement.type='file';replacement.hidden=true;
    replacement.accept='.pdf,.png,.jpg,.jpeg,.webp,.tif,.tiff,.bmp';
    replacement.onchange=()=>{if(replacement.files.length)this.run(()=>this.actions.replace(page.id,replacement.files[0]));};
    tools.append(this.button('Replace page',()=>replacement.click()),replacement);
    root.append(tools);
    root.append(el('p',this.drawing?'Drag a box around one staff, including its clef and the final barline.':this.region?'Selected region is outlined.':'Select a detected staff or draw a region around one staff.','hint'));
    const scan=this.button('Scan selected region',async()=>{
      const savedPage=this.pageId, savedBox=this.region?.join(',');
      const result=await this.actions.recognize(page.id,this.region);
      if(this.pageId!==savedPage || this.region?.join(',')!==savedBox)return;
      this.preview=result;this.render();
    });
    scan.disabled=!this.region || !this.actions.ready();
    root.append(scan);
    if(!this.actions.ready())root.append(el('p','Scanner model unavailable. Enter the notes manually or import MusicXML.','hint'));
    const available=this.actions.availableBars();
    const label=el('label',undefined,'inline');
    const count=el('input');count.type='number';count.min=1;count.max=available;
    count.value=Math.min(this.range,available);count.setAttribute('aria-label','Number of target measures');
    count.onchange=()=>{this.range=Math.max(1,Math.min(available,Number(count.value)||1));this.render();};
    label.append(el('span','Target measures'),count,el('span','from bar '+this.actions.barNumber()));
    root.append(el('hr'),label);
    if(this.preview) {
      const p=el('div',undefined,'result');
      const notes=this.preview.tokens || [];
      p.append(el('strong','Scan suggestion'),el('div',notes.join(' ') || 'No notes detected.'));
      if(notes.length)p.append(this.button('Apply to selected bars',()=>{this.actions.apply(notes,this.range);this.preview=null;this.render();}));
      root.append(p);
    }
    const opt=el('label',undefined,'opt');
    const check=el('input');check.type='checkbox';check.checked=this.consent;
    check.onchange=()=>{this.consent=check.checked;};
    opt.append(check,el('span','Contribute this verified region to scanner training.'));
    const verify=this.button('Verify against original',async()=>{
      const result=await this.actions.verify(page.id,this.region,this.range,this.consent);
      // The score can be verified even when its written markings exceed the scanner vocabulary.
      if(this.consent && result.training_eligible===false) {
        this.actions.notice('Source region verified. The current scanner cannot train on these markings.');
      } else {
        this.actions.notice(result.saved?'Source region verified and added to training.':'Source region verified.');
      }
    });
    verify.disabled=!this.region;
    root.append(opt,verify);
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
      const select=()=>{if(!this.drawing){this.region=[...box];this.preview=null;this.render();}};
      r.onclick=select;r.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();select();}};
    });
    if(this.region)rect(this.region,true).setAttribute('pointer-events','none');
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
      if(box && box[2]-box[0]>=5 && box[3]-box[1]>=5) {
        this.region=box;this.preview=null;this.drawing=false;
      }
      this.render();
    };
    svg.onpointercancel=()=>this.render();
  }
}
