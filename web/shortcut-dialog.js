import { DEFAULT_SHORTCUTS, validateShortcuts } from './shortcut-keys.js';

const shortcutLabels = {
  note: 'Toggle note placement',
  rest: 'Toggle rest placement',
  chord: 'Toggle chord placement',
  longer: 'Longer duration',
  shorter: 'Shorter duration',
  dot: 'Toggle dotted duration'
};

// Only fixed labels enter this markup. Saved characters, including quotes and angle
// brackets, are written into the inputs through their value property when opening.
const rows = Object.entries(shortcutLabels).map(([action, label]) => `
  <div class="shortcut-row">
    <label for="shortcut-${action}">${label}</label>
    <input id="shortcut-${action}" name="${action}" type="text" autocomplete="off"
      autocapitalize="off" spellcheck="false" aria-describedby="shortcut-hint shortcut-error">
  </div>`).join('');

const settings = `
  <p id="shortcut-hint">Choose a different letter, number or symbol for each action. These keys apply to all scores in this browser.</p>
  <div class="shortcut-fields">${rows}</div>
  <button type="button" class="btn small" id="reset-shortcuts">Reset to defaults</button>
  <p id="shortcut-error" class="danger-text" role="alert"></p>
  <details class="shortcut-help">
    <summary>Staff keyboard controls</summary>
    <p>Click the staff to use these controls. Press <kbd>Esc</kbd> to return to Select.</p>
    <dl>
      <dt>Duration</dt><dd>In Place notes or Place rests, the duration keys change what you enter next. In Select, they change the selected note or rest by one step. The dot key adds or removes half the selected note’s value. The Dotted button sets the value for upcoming notes in placement mode.</dd>
      <dt>Pitch and rests</dt><dd><kbd>Shift</kbd> + <kbd>A–G</kbd> sets the pitch. Place rests arms the tool for your next click. <kbd>Shift</kbd> + <kbd>R</kbd> converts the selected note to a rest. Unassigned letters A–G also set the pitch.</dd>
      <dt>Bars and lines</dt><dd><kbd>Space</kbd> inserts a new bar. <kbd>Enter</kbd> starts a new staff line. In an unfinished open bar it continues the same bar on that line.</dd>
      <dt>Navigation</dt><dd>← and → select a note. ↑ and ↓ change its pitch. Hold <kbd>Alt</kbd> with ← or → to move a note, or with ↑ or ↓ to switch voices at the same barline.</dd>
      <dt>Editing</dt><dd><kbd>Delete</kbd> removes the selection. <kbd>Ctrl</kbd>/<kbd>Cmd</kbd> + <kbd>Z</kbd> undoes an edit. Add <kbd>Shift</kbd> to redo.</dd>
      <dt>Chords and links</dt><dd>In Chord mode, <kbd>Enter</kbd> edits the selected beat. In Tie, Slur or Link bars mode, select the second endpoint and press <kbd>Enter</kbd>.</dd>
    </dl>
  </details>`;

export async function openShortcutSettings(modal, current, save) {
  return modal('Keyboard shortcuts', settings, 'Save shortcuts', 'Cancel', {
    prepare(content) {
      const inputs = content.querySelectorAll('.shortcut-fields input');
      const error = content.querySelector('#shortcut-error');
      for (const input of inputs) {
        input.value = current[input.name];
        // Select the old binding so typing once replaces it. Normal text inputs
        // also work with touch keyboards, composition and paste.
        input.addEventListener('focus', () => input.select());
        input.addEventListener('input', () => { error.textContent = ''; });
      }
      content.querySelector('#reset-shortcuts').onclick = () => {
        // Defaults are a draft until Save; Cancel and Esc leave the saved keys intact.
        for (const input of inputs) input.value = DEFAULT_SHORTCUTS[input.name];
        error.textContent = '';
      };
    },
    async validate(form) {
      // Validate the completed set so users can swap two shortcuts in one edit.
      const bindings = validateShortcuts(Object.fromEntries(form));
      await save(bindings);
    }
  });
}
