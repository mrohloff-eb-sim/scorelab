import test from 'node:test';
import assert from 'node:assert/strict';
import {visibleScores} from '../web/library.js';

test('title or artist search stays within the selected folder and includes older scores', () => {
  const scores = [
    {title:'Overture',artist:'Duo Été',folder_id:'quartet'},
    {title:'Matin',artist:'Duo Été',folder_id:null},
    {title:'Study'}
  ];
  assert.deepEqual(visibleScores(scores,'quartet','  DUO E\u0301TE\u0301 '),[scores[0]]);
  assert.deepEqual(visibleScores(scores,'unfiled','étÉ'),[scores[1]]);
  assert.deepEqual(visibleScores(scores,'unfiled',''),scores.slice(1));
  assert.deepEqual(visibleScores(scores,'','stu'),[scores[2]]);
});
