// These per-browser preferences apply to every score in the local workspace.
export const STORAGE_KEY = 'scorelab.shortcuts.v1';
export const DEFAULT_SHORTCUTS = Object.freeze({note:'n', rest:'r', chord:'c', longer:'+', shorter:'-', dot:'.'});
const labels = {note:'Place notes', rest:'Place rests', chord:'Place chords', longer:'Longer duration', shorter:'Shorter duration', dot:'Dotted duration'};

function printableKey(value) {
  if (typeof value !== 'string') return null;
  // Honor the character printed by the user's layout, including accented letters.
  // Combining marks cover letters whose lowercase form uses more than one code point.
  const key = value.normalize('NFC').toLowerCase().normalize('NFC');
  return /^[\p{L}\p{N}\p{P}\p{S}]\p{M}*$/u.test(key) ? key : null;
}

export function eventShortcutKey(event) {
  // Leave browser/system commands, AltGr input and in-progress IME text untouched.
  if (event.ctrlKey || event.metaKey || event.altKey || event.isComposing ||
      event.keyCode === 229 || event.getModifierState?.('AltGraph')) return null;
  if (event.key === 'Add' || (event.code === 'NumpadAdd' && event.key === 'Unidentified')) return '+';
  if (event.key === 'Subtract' || (event.code === 'NumpadSubtract' && event.key === 'Unidentified')) return '-';
  return printableKey(event.key);
}

export function validateShortcuts(bindings) {
  const normalized = {};
  const used = new Map();
  for (const [action, label] of Object.entries(labels)) {
    const key = printableKey(bindings?.[action]);
    if (!key) throw Error(`Choose one printable key for ${label}.`);
    if (used.has(key)) throw Error(`“${key}” is assigned to both ${used.get(key)} and ${label}. Choose different keys.`);
    used.set(key, label);
    normalized[action] = key;
  }
  return normalized;
}

export function readShortcuts(storage) {
  try {
    // Access localStorage inside the guard because browsers can deny even the getter.
    const store = storage === undefined ? globalThis.localStorage : storage;
    const saved = JSON.parse(store.getItem(STORAGE_KEY));
    if (saved && !Object.hasOwn(saved, 'dot')) {
      // Keep older custom bindings, including an action already assigned to period.
      const used = Object.values(saved);
      saved.dot = ['.', ',', ':', ';', '!', '?'].find(key => !used.includes(key));
    }
    return validateShortcuts(saved);
  } catch {
    return {...DEFAULT_SHORTCUTS};
  }
}

export function writeShortcuts(storage, bindings) {
  // Validate the bindings before saving so an invalid edit leaves working preferences intact.
  const normalized = validateShortcuts(bindings);
  try {
    const store = storage === undefined ? globalThis.localStorage : storage;
    store.setItem(STORAGE_KEY, JSON.stringify(normalized));
  } catch {
    throw Error('Could not save keyboard shortcuts in this browser.');
  }
  return normalized;
}
