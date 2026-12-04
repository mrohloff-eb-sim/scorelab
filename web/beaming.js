import {tupletAt} from './expression.js';

export const beamCount = duration => ({e:1,s:2,t:3,u:4,v:5}[duration[0]] || 0);

export function beamGroups(entries, meter, bar) {
  const unit = 16/meter.beat_type;
  let units = Array(meter.beats).fill(1);
  if ([8,16].includes(meter.beat_type)) {
    if (meter.beats===3 || (meter.beats>=6 && meter.beats%3===0)) units=Array(meter.beats/3).fill(3);
    if (meter.beats===2) units=[2];
    if (meter.beats===4) units=[2,2];
    if (meter.beats===5) units=[3,2];
    if (meter.beats===7) units=[2,2,3];
  }
  const edges=[];
  let end=0;
  for (const beats of units) {end+=beats*unit;edges.push(end);}
  const result=[];
  let group=[], previousKey;
  function flush() {if (group.length>1) result.push(group);group=[];}
  for (const entry of entries) {
    const tuplet=tupletAt(bar,entry.index);
    const key=tuplet ? 'tuplet-'+tuplet.start : 'beat-'+edges.findIndex(edge=>entry.at<edge-1e-9);
    if (!beamCount(entry.duration) || entry.step===null) {flush();previousKey=undefined;continue;}
    if (key!==previousKey) flush();
    group.push(entry);previousKey=key;
  }
  flush();
  return result;
}

export function beamSegments(group) {
  const segments=[];
  for (let level=1;level<=Math.max(...group.map(entry=>beamCount(entry.duration)));level++) {
    let run=[];
    function flush() {
      if (run.length>1) segments.push({level,first:run[0],last:run.at(-1),hook:0});
      else if (run.length===1) {
        const index=group.indexOf(run[0]);
        segments.push({level,first:run[0],last:run[0],hook:index===group.length-1 ? -1 : 1});
      }
      run=[];
    }
    for (const entry of group) {
      if (beamCount(entry.duration)>=level) run.push(entry);
      else flush();
    }
    flush();
  }
  return segments;
}
