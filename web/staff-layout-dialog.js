import {applyStaffLayout, nextLayoutVoice, removalReason, staffLayoutDraft} from './layout-plan.js';

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

function button(text, label, action, disabled = false) {
  const control = element('button', 'btn small', text);
  control.type = 'button';
  control.setAttribute('aria-label', label);
  control.title = label;
  control.disabled = disabled;
  control.onclick = action;
  return control;
}

function swap(items, from, to) {
  [items[from], items[to]] = [items[to], items[from]];
}

export function staffLayoutChoice(score) {
  const groups = score.staffGroups;
  if (!groups) return score.sharedStaff ? 'together' : 'separate';
  // A reordered set of single-voice staves is a custom layout as well.
  const voices = groups.flat();
  if (voices.some((voice, i) => i && voice < voices[i - 1])) return 'custom';
  if (groups.every(group => group.length === 1)) return 'separate';
  if (groups.length === 1) return 'together';
  if (JSON.stringify(groups.slice(0, 3)) === '[[1],[2],[3,4]]' &&
      groups.slice(3).every(group => group.length === 1)) return 'four';
  return 'custom';
}

// The modal owns a draft. Moving a voice changes its staff position, never its musical identity.
export async function openStaffLayout(modal, score, protectedIds) {
  const draft = staffLayoutDraft(score);
  const originalVoices = draft.groups.flat();
  const reasons = new Map(originalVoices.map(voice => [voice, removalReason(score, voice, protectedIds)]));
  const body = '<p class="layout-help">Choose the same staff for voices that share a line. Staves appear from top to bottom.</p>' +
    '<div id="layout-staves"></div><button type="button" class="btn small" id="layout-add-staff">Add staff with new voice</button>' +
    '<p class="danger-text" id="layout-error" role="alert"></p>';
  const result = await modal('Custom staff layout', body, 'Apply layout', 'Cancel', {
    prepare(content) {
      const list = content.querySelector('#layout-staves');
      const addStaff = content.querySelector('#layout-add-staff');
      const error = content.querySelector('#layout-error');

      function addVoice(group) {
        // A part removed in this draft should not donate its existing bar IDs to a new one.
        const voice = nextLayoutVoice({groups: [...draft.groups, originalVoices]});
        if (group) group.push(voice);
        else draft.groups.push([voice]);
        render('layout-name-' + voice);
      }

      function render(focusId) {
        list.replaceChildren(...draft.groups.map(staffCard));
        error.textContent = '';
        // Rebuilding cards after a move must keep keyboard focus with the moved part.
        if (focusId) document.getElementById(focusId)?.focus();
      }

      function staffCard(group, index) {
        const number = index + 1, title = 'Staff ' + number;
        const card = element('section', 'layout-card');
        card.dataset.layoutStaff = number;
        const heading = element('h3', '', title);
        heading.id = 'layout-heading-' + number;
        heading.tabIndex = -1;
        card.setAttribute('aria-labelledby', heading.id);
        const header = element('div', 'layout-card-head');
        const actions = element('div', 'layout-buttons');
        for (const [direction, offset, icon] of [['up', -1, '↑'], ['down', 1, '↓']]) {
          const destination = index + offset;
          const move = button(icon, 'Move staff ' + number + ' ' + direction, () => {
            swap(draft.groups, index, destination);
            render('layout-heading-' + (destination + 1));
          }, destination < 0 || destination >= draft.groups.length);
          actions.append(move);
        }
        header.append(heading, actions);
        card.append(header, ...group.map((voice, position) => voiceRow(group, index, voice, position)));
        card.append(button('+ Add voice', 'Add voice to staff ' + number, () => addVoice(group)));
        return card;
      }

      function voiceRow(group, staffIndex, voice, position) {
        const row = element('div', 'layout-voice-row'), voiceLabel = 'Voice ' + voice;
        const name = element('input');
        name.type = 'text';
        name.id = 'layout-name-' + voice;
        name.maxLength = 128;
        name.value = draft.names[voice] || '';
        name.placeholder = 'Part name';
        name.setAttribute('aria-label', 'Name for voice ' + voice);
        name.oninput = () => { draft.names[voice] = name.value; };
        const nameLabel = element('label', '', voiceLabel);
        nameLabel.htmlFor = name.id;
        nameLabel.append(name);

        const destination = element('select');
        destination.id = 'layout-place-' + voice;
        destination.setAttribute('aria-label', 'Staff for voice ' + voice);
        for (const [index, voices] of draft.groups.entries()) {
          const number = index + 1;
          destination.add(new Option('Staff ' + number + ' · ' + voices.map(n => 'V' + n).join(', '), number));
        }
        destination.add(new Option('New staff', 'new'));
        destination.value = String(staffIndex + 1);
        destination.onchange = () => {
          // Capture the destination before removing a singleton staff shifts the indexes.
          const target = draft.groups[Number(destination.value) - 1];
          group.splice(position, 1);
          if (target) target.push(voice);
          else draft.groups.push([voice]);
          draft.groups = draft.groups.filter(staff => staff.length);
          render(destination.id);
        };
        const staffLabel = element('label', '', 'Staff');
        staffLabel.htmlFor = destination.id;
        staffLabel.append(destination);

        const actions = element('div', 'layout-buttons');
        if (group.length > 1) {
          for (const [direction, offset, icon] of [['up', -1, '↑'], ['down', 1, '↓']]) {
            const to = position + offset;
            actions.append(button(icon, 'Move voice ' + voice + ' ' + direction + ' on its staff', () => {
              swap(group, position, to);
              render(name.id);
            }, to < 0 || to >= group.length));
          }
        }
        const reason = reasons.get(voice);
        const remove = button('Remove', 'Remove voice ' + voice, () => {
          group.splice(position, 1);
          draft.groups = draft.groups.filter(staff => staff.length);
          delete draft.names[voice];
          const near = group[position] || group[position - 1] || draft.groups[Math.min(staffIndex, draft.groups.length - 1)][0];
          render('layout-name-' + near);
        }, Boolean(reason));
        if (reason) {
          remove.title = reason;
          remove.setAttribute('aria-description', reason);
        }
        actions.append(remove);
        row.append(nameLabel, staffLabel, actions);
        return row;
      }

      addStaff.onclick = () => addVoice();
      render();
    },
    validate() {
      // Keep clef and mapping errors inside the dialog so the user can adjust the same draft.
      applyStaffLayout(structuredClone(score), draft, protectedIds);
    }
  });
  return result ? draft : null;
}
