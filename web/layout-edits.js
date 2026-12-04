import {voiceGroups} from './voices.js';

export function systemsFromLayout(layout) {
  const systems=new Map();
  for (const fragment of layout) {
    if (!systems.has(fragment.rowIndex)) systems.set(fragment.rowIndex,new Map());
    const columns=systems.get(fragment.rowIndex);
    const key=fragment.ordinal+'@'+fragment.start;
    if (!columns.has(key)) columns.set(key,{id:fragment.columnId,start:fragment.start,end:fragment.end,x:fragment.x});
  }
  return [...systems.entries()].sort((a,b)=>a[0]-b[0]).map(([,columns])=>[...columns.values()].sort((a,b)=>a.x-b.x));
}

export function layoutSelection(layout,selection) {
  const fragment=layout.find(fragment=>fragment.id===selection.measureId && (selection.index>=0
    ? fragment.entries.some(entry=>entry.index===selection.index)
    : fragment.start===(selection.fragmentStart || 0)));
  if (!fragment) return null;
  const rows=systemsFromLayout(layout);
  const row=rows.findIndex(columns=>columns.some(column=>column.id===fragment.columnId && column.start===fragment.start));
  const column=rows[row].findIndex(column=>column.id===fragment.columnId && column.start===fragment.start);
  return {rows,row,column};
}

function compactColumns(columns) {
  const compact=[];
  for (const column of columns) {
    const previous=compact.at(-1);
    if (previous?.id===column.id && previous.end===column.start) previous.end=column.end;
    else compact.push({...column});
  }
  return compact;
}

function applyRows(score,rows) {
  const groups=new Map(voiceGroups(score).map(group=>[group.primary.id,group.primary]));
  for (const primary of groups.values()) {
    delete primary.newSystem;
    delete primary.joinPrevious;
    delete primary.systemBreaks;
  }
  for (const [rowIndex,columns] of rows.entries()) {
    for (const [columnIndex,column] of compactColumns(columns).entries()) {
      const primary=groups.get(column.id);
      if (columnIndex===0 && column.start>0) (primary.systemBreaks ??= []).push(column.start);
      else if (columnIndex===0 && rowIndex>0) primary.newSystem=true;
      else if (columnIndex>0 && column.start===0) primary.joinPrevious=true;
    }
  }
}

export function changeStaffLines(score,layout,selection,action) {
  const location=layoutSelection(layout,selection);
  if (!location) return false;
  const {rows,row,column}=location;
  if ((action==='join' || action==='up') && row===0) return false;
  if (action==='join') {
    rows[row-1].push(...rows[row]);rows.splice(row,1);
  } else if (action==='up') {
    rows[row-1].push(...rows[row].splice(0,column+1));
    if (!rows[row].length) rows.splice(row,1);
  } else if (action==='down') {
    if (column===0 && row===rows.length-1) return false;
    const moved=rows[row].splice(column);
    if (rows[row+1]) rows[row+1].unshift(...moved);
    else rows.push(moved);
    if (!rows[row].length) rows.splice(row,1);
  } else throw Error('Choose a staff line action.');
  applyRows(score,rows);
  return true;
}

export function packSystems(columns,availableWidth,headerWidth) {
  // Joined bars remain together, expanding the paper when the requested line is dense.
  let block=0, widest=0;
  for (const column of columns) {
    block=column.joinPrevious ? block+column.width : column.width;
    widest=Math.max(widest,block);
  }
  const naturalWidth=Math.max(availableWidth,widest+24+headerWidth(true));
  const systems=[];
  let current=[], used=0;
  for (const column of columns) {
    const needsWrap=used+column.width+headerWidth(systems.length===0)>naturalWidth-24;
    if (current.length && !column.joinPrevious && (current.at(-1).openEnd || column.newSystem || needsWrap)) {
      systems.push(current);current=[];used=0;
    }
    current.push(column);used+=column.width;
  }
  if (current.length) systems.push(current);
  return {systems,naturalWidth};
}
