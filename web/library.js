// Folder IDs belong to the library. Filtering and moving never change the open notation.
const ALL = '', UNFILED = 'unfiled';
const byId = id => document.getElementById(id);
const searchKey = text => String(text || '').normalize('NFC').trim().toLowerCase();

export function visibleScores(entries, folder, query) {
  const term = searchKey(query);
  return entries.filter(score => {
    const inFolder = folder === ALL || (folder === UNFILED ? !score.folder_id : score.folder_id === folder);
    return inFolder && (!term || [score.title,score.artist].some(value => searchKey(value).includes(term)));
  });
}

function actionButton(label, title, css, action) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = css;
  button.textContent = label;
  button.setAttribute('aria-label',title);
  button.title = title;
  button.onclick = action;
  return button;
}

export function createScoreLibrary({request, modal, guard, notice, openScore, deleteScore, didMove}) {
  const filter = byId('library-folder'), search = byId('library-search'), list = byId('score-list');
  let folders = [], entries = [], currentId = null;

  function showFolders(selected = filter.value) {
    filter.replaceChildren(new Option('All scores',ALL), new Option('Unfiled',UNFILED));
    for (const folder of folders) filter.add(new Option(folder.name,folder.id));
    filter.value = selected;
    if (filter.selectedIndex < 0) filter.value = ALL;
    byId('rename-folder').hidden = !folders.some(folder => folder.id === filter.value);
  }

  async function loadFolders() {
    folders = await request('/api/folders');
    showFolders();
    render();
  }

  async function editFolder(existing) {
    const body = '<label for="library-folder-name">Folder name</label>' +
      '<input id="library-folder-name" name="name" required maxlength="80" autocomplete="off" autofocus>' +
      '<p class="danger-text" role="alert"></p>';
    const result = await modal(existing ? 'Rename folder' : 'New folder', body, existing ? 'Rename' : 'Create folder', 'Cancel', {
      prepare: () => { byId('library-folder-name').value = existing?.name || ''; },
      // Report duplicate or invalid names inside the dialog so the user can correct them.
      validate: values => request(existing ? '/api/folders/' + existing.id : '/api/folders',
                                  existing ? 'PATCH' : 'POST', {name:String(values.get('name')).trim()})
    });
    if (!result) return;
    await loadFolders();
    notice(existing ? 'Folder renamed.' : 'Folder created. Choose Move beside a score to file it.');
  }

  async function moveScore(entry) {
    // Load the latest names before showing the chooser; another tab may have added a folder.
    await loadFolders();
    const body = '<label for="score-folder-destination">Destination</label>' +
      '<select id="score-folder-destination" name="folder"></select><p class="danger-text" role="alert"></p>';
    const result = await modal('Move “' + entry.title + '”', body, 'Move score', 'Cancel', {
      prepare: () => {
        const destination = byId('score-folder-destination');
        destination.add(new Option('Unfiled',''));
        for (const folder of folders) destination.add(new Option(folder.name,folder.id));
        destination.value = entry.folder_id || '';
      },
      validate: values => request('/api/scores/' + entry.id + '/folder','PUT',{folder_id:values.get('folder') || null})
    });
    if (!result) return;
    const id = result.get('folder') || null;
    didMove(entry.id,id);
    notice('Moved to ' + (folders.find(folder => folder.id === id)?.name || 'Unfiled') + '.');
  }

  function render() {
    list.replaceChildren();
    byId('rename-folder').hidden = !folders.some(folder => folder.id === filter.value);
    const visible = visibleScores(entries,filter.value,search.value);
    // Let a musician recover the complete list without clearing two independent filters by hand.
    const reset = byId('clear-library-filter');
    reset.hidden = !filter.value && !search.value;
    reset.textContent = 'Show all scores (' + entries.length + ')';
    if (!visible.length && (entries.length || filter.value || search.value)) {
      const empty = document.createElement('p');
      empty.className = 'library-empty';
      empty.textContent = search.value ? 'No matching titles or artists.' : 'No scores in this folder.';
      list.append(empty);
    }
    for (const entry of visible) {
      const row = document.createElement('div'), label = document.createElement('span');
      row.className = 'score-row';
      label.className = 'score-label';
      const button = actionButton('',entry.title,'score-item' + (entry.id === currentId ? ' active' : ''),() => guard(() => openScore(entry.id)));
      if (entry.id === currentId) button.setAttribute('aria-current','page');
      const title = document.createElement('span');
      title.textContent = entry.title;
      label.append(title);
      if (entry.artist) {
        const artist = document.createElement('small');
        artist.textContent = entry.artist;
        label.append(artist);
        button.setAttribute('aria-label',entry.title + ', ' + entry.artist);
      }
      button.append(label);
      const actions = document.createElement('div');
      actions.className = 'score-library-actions';
      if (folders.length) actions.append(actionButton('Move','Move ' + entry.title + ' to a folder','score-move',() => guard(() => moveScore(entry))));
      actions.append(actionButton('Delete','Delete ' + entry.title,'score-delete',() => guard(() => deleteScore(entry.id))));
      row.append(button,actions);
      list.append(row);
    }
  }

  filter.onchange = render;
  search.oninput = render;
  byId('clear-library-filter').onclick = () => {
    filter.value = ALL;
    search.value = '';
    render();
    search.focus();
  };
  byId('new-folder').onclick = () => guard(() => editFolder(null));
  byId('rename-folder').onclick = () => guard(() => editFolder(folders.find(folder => folder.id === filter.value)));
  return {
    loadFolders,
    destination: () => filter.value && filter.value !== UNFILED ? filter.value : null,
    update(scores, selected) { entries = scores; currentId = selected; render(); }
  };
}
