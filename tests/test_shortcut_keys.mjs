import test from 'node:test';
import assert from 'node:assert/strict';
import { DEFAULT_SHORTCUTS, STORAGE_KEY, eventShortcutKey, readShortcuts, validateShortcuts, writeShortcuts } from '../web/shortcut-keys.js';

test('defaults, printable layout keys, keypad aliases and native key combinations', () => {
  assert.deepEqual(DEFAULT_SHORTCUTS, {note:'n', rest:'r', chord:'c', longer:'+', shorter:'-', dot:'.'});
  for (const [key, code, shiftKey, expected] of [
    ['N', 'KeyN', true, 'n'], ['Ä', 'Quote', true, 'ä'], ['+', 'Equal', true, '+'],
    ['+', 'BracketRight', false, '+'], ['=', 'Equal', false, '='], ['-', 'NumpadSubtract', false, '-'],
    ['Add', 'NumpadAdd', false, '+'], ['Unidentified', 'NumpadSubtract', false, '-'],
  ]) assert.equal(eventShortcutKey({key, code, shiftKey}), expected);
  // Preserve undo, compose input and platform accelerators even on a remapped letter.
  for (const extra of [{ctrlKey:true}, {metaKey:true}, {altKey:true}, {isComposing:true},
    {keyCode:229}, {getModifierState: key => key === 'AltGraph'}]) {
    assert.equal(eventShortcutKey({key:'n', ...extra}), null);
  }
  for (const key of [' ', '', '\n', 'Dead', 'ArrowUp', 'Escape', 'Control', 'Ctrl+N', 'F3']) {
    assert.equal(eventShortcutKey({key}), null);
  }
});

test('validate and round-trip six distinct keys, including international letters', () => {
  const values = new Map();
  const storage = {getItem: key => values.get(key) ?? null, setItem: (key, value) => values.set(key, value)};
  const desired = {...DEFAULT_SHORTCUTS, note:'Ä', rest:'1', chord:'!', shorter:'<'};
  const normalized = {...desired, note:'ä'};
  assert.deepEqual(readShortcuts(storage), DEFAULT_SHORTCUTS);
  assert.deepEqual(writeShortcuts(storage, desired), normalized);
  assert.deepEqual(readShortcuts(storage), normalized);
  assert.deepEqual(JSON.parse(values.get(STORAGE_KEY)), normalized);
  // Uppercase and lowercase bindings cannot claim the same command key.
  assert.throws(() => writeShortcuts(storage, {...desired, longer:'ä'}), /assigned to both/);
  assert.deepEqual(readShortcuts(storage), normalized);
  for (const invalid of ['', '\t', 'ab', '⌘Z', 'Backspace', 3, null]) {
    assert.throws(() => validateShortcuts({...desired, rest:invalid}), /one printable key/);
  }
});

test('older preferences keep their mappings when the period key was already assigned', () => {
  const saved={note:'.', rest:'r', chord:'c', longer:'+', shorter:'-'};
  const prefs=readShortcuts({getItem:()=>JSON.stringify(saved)});
  assert.deepEqual(prefs, {...saved, dot:','});
});

test('recover from missing, damaged or blocked storage and report failed writes', () => {
  for (const raw of [null, 'bad-json', 'null', '[]', '{"note":"n"}', JSON.stringify({...DEFAULT_SHORTCUTS, note:'C'})]) {
    assert.deepEqual(readShortcuts({getItem:() => raw}), DEFAULT_SHORTCUTS);
  }
  const blocked = () => {throw Error('Storage disabled');};
  const storage = {getItem:blocked, setItem:blocked};
  const fresh = readShortcuts(storage);
  fresh.note = 'x';
  assert.equal(readShortcuts(storage).note, 'n');
  assert.throws(() => writeShortcuts(storage, DEFAULT_SHORTCUTS), /Could not save/);
  assert.deepEqual(readShortcuts(null), DEFAULT_SHORTCUTS);
});
