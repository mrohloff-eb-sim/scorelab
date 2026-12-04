import test from 'node:test';
import assert from 'node:assert/strict';
import {mappedVoices,nextVoiceRange,orderedRanges,overlappingVoiceChoices,sourceVoiceName} from '../web/region-ranges.js';

const part=(slot,voice,tokens)=>voice===1?{id:slot,tokens}:{id:slot+voice,startWith:slot,voice,tokens};
const range=(measure_id,start,end)=>({measure_id,start,end});
const score=()=>({
  beats:4,beat_type:4,staffGroups:[[1],[3,4]],voiceNames:{3:'Tenor',4:'Bass'},
  measures:[
    part('a',1,['G4:w']),part('a',3,['E4:q','F4:q','G4:h']),part('a',4,['A3:h','R:h']),
    part('b',1,['G4:w']),part('b',3,['F4:h','E4:h']),part('b',4,['G3:q','F3:q','E3:h']),
  ]
});

test('one crop includes intersecting complete events in another voice across partial bars',()=>{
  const doc=score(), current=[range('a3',4,8),range('b3',0,8)];
  const choices=overlappingVoiceChoices(doc,current);
  // A note sounding before the left edge still belongs in the bass annotation.
  assert.deepEqual(choices.map(c=>[c.voice,c.sameStaff]),[[4,true],[1,false]]);
  assert.deepEqual(choices[0].ranges,[{...range('a4',0,8),barline:false},{...range('b4',0,8),barline:false}]);
  const merged=orderedRanges(doc,[...current,...choices[0].ranges]);
  assert.deepEqual(merged.map(r=>r.measure_id),['a3','a4','b3','b4']);
  assert.deepEqual([...mappedVoices(doc,merged)],[3,4]);
  assert.deepEqual(overlappingVoiceChoices(doc,merged).map(c=>c.voice),[1]);
  assert.equal(sourceVoiceName(doc,4),'Voice 4 · Bass');
});

test('one held note intersecting separated snippets appears once and a short silent tail adds no range',()=>{
  const doc=score(), current=[range('a3',0,4),range('a3',8,16)];
  doc.measures.find(bar=>bar.id==='a4').tokens=['G3:w'];
  assert.deepEqual(overlappingVoiceChoices(doc,current)[0].ranges,[{...range('a4',0,16),barline:true}]);
  doc.measures.find(bar=>bar.id==='a4').tokens=['G3:q'];
  assert.deepEqual(overlappingVoiceChoices(doc,[range('a3',8,16)]).map(c=>c.voice),[1]);
  const open=doc.measures[0];open.openEnd=true;
  assert.equal(overlappingVoiceChoices(doc,current)[0].ranges[0].barline,false);
});

test('unwritten voices can be mapped to a whole bar without implying an event in a partial interval',()=>{
  const doc=score();doc.measures.find(bar=>bar.id==='a4').tokens=[];
  assert.deepEqual(overlappingVoiceChoices(doc,[range('a3',0,16)])[0].ranges,[range('a4',0,0)]);
  assert.deepEqual(overlappingVoiceChoices(doc,[range('a3',4,8)]).map(c=>c.voice),[1]);
  assert.deepEqual(overlappingVoiceChoices(doc,[range('a4',0,0)]).find(c=>c.voice===3).ranges[0],
    {...range('a3',0,16),barline:false});
});

test('monophonic duplicates, removed bars and stale endpoints can be corrected before saving',()=>{
  const doc=score();
  assert.throws(()=>orderedRanges(doc,[range('a3',0,8),range('a3',4,8)]),/overlap in the same voice/);
  assert.throws(()=>orderedRanges(doc,[range('deleted',0,8)]),/replacement/);
  assert.throws(()=>orderedRanges(doc,[range('a3',2,5)]),/first and last written event/);
  assert.equal(orderedRanges(doc,[range('a3',0,8),range('a4',0,8)]).length,2);
});

test('each voice can extend its own annotation or fill an earlier unlabelled gap',()=>{
  const doc=score(), partial=[range('a3',4,8),range('a4',0,8)];
  assert.deepEqual(nextVoiceRange(doc,partial,3),range('a3',8,16));
  const later=[...partial,range('a3',8,16),range('b3',0,16)];
  assert.deepEqual(nextVoiceRange(doc,later,3),range('a3',0,4));
  assert.deepEqual(nextVoiceRange(doc,later,4),range('a4',8,16));
  assert.equal(nextVoiceRange(doc,[...later,range('a3',0,4)],3),undefined);
});

test('scanning symbols on a layered region never adopts a single-melody match',async()=>{
  const {SourcePanel}=await import('../web/sources.js');
  const doc=score(),sent=[];
  const panel=new SourcePanel(null,{measureId:()=>'a3',recognize:async(...args)=>{
    sent.push(args);
    // Even an older recognizer returning notes must not overwrite a multi-voice mapping.
    return {tokens:['C4:q'],observed_tokens:['C4:q'],marks:[{kind:'fermata',value:'fermata',box:[0,0,.2,.3]}]};
  }});
  panel.detail={id:'score',score:doc};panel.render=()=>{};panel.pageId='page';panel.newCrop([0,5,190,75]);
  const mapped=[range('a3',4,8),range('a4',0,8)];panel.ranges=mapped;
  await panel.scanRegion('page');
  assert.deepEqual(sent,[['page',[0,5,190,75],['a3'],false,true]]);
  assert.equal(panel.preview,null);assert.deepEqual(panel.ranges,mapped);
  assert.equal(panel.markRows.length,1);assert.equal(panel.markRows[0].checked,false);
});
