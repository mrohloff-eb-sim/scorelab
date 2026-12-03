# ScoreLab

ScoreLab is a local music-notation editor and an independent optical music recognition research project. Upload a scan or photo, select a staff, inspect the model's transcription, edit the music, and save a transposed edition. The repository includes a PyTorch model trained from random initialization, its generator and training code, and a synthetic staff image you can try immediately.

## Run locally

Use Python 3.10, 3.11 or 3.12. The editor runs in your browser and the server stores revisions and source pages in a local SQLite database. Run these commands from the extracted directory containing this README.

```bash
# Create a project environment. On Windows activate it with .venv\Scripts\activate.
python -m venv .venv
source .venv/bin/activate

# Install the app and recognizer, then launch the local workspace.
python -m pip install -r requirements-ml.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000** in a modern browser. For a smaller CPU-only PyTorch installation on Linux or Windows, install `torch==2.8.0` from the official CPU wheel index before installing the requirements. The editor, MusicXML interchange and feedback collection can also run with only `requirements.txt`. Region recognition and training require PyTorch. The frontend is served locally, with no npm build or cloud account.

## Try one staff

1. Open a new score with the **+** in the library. Drop `examples/staff.png` into **Original scan**. The uploaded file and its normalized preview are stored locally.
2. Select the outlined staff in the preview, or choose **Draw region** and drag around the staff with some white space above and below. For this whole-staff example, include the last barline. Click **Scan selected region** to see the suggested notes.
3. Choose **Apply to selected bars**. Select a note on the paper and drag vertically to correct its pitch. The toolbar also supports rests, accidental changes, note durations, adding bars, and undo/redo. **Shortcuts** lets you change the five placement and duration keys for this browser. **Play** previews the notation.
4. The **Raw MusicXML** tab displays the current saved score. **Export MusicXML** downloads it. **Transpose** saves a separate edition with interval-aware pitch spelling and a new key signature.
5. In **Original scan**, choose the bar and its first and last events. Use **Add bar range** if the crop continues into another bar. **Verify against original** confirms the link. To use it for training, check **Contribute this verified region to scanner training** before verifying.

`examples/staff.musicxml` contains the reference for the sample. Drop it into a new score to compare the expected notation with your transcription.

## Mapping a bar that continues on another line

Keep the music in one editor bar. Draw a separate rectangle around each printed line. In a 4/4 bar with four quarter notes, the two halves could look like this:

| Image region | Editor selection | Stored interval | Melody target |
|---|---|---|---|
| End of the upper staff | Bar 12, events 1–2 | Bar 12, ticks 0–8 | `C4:q D4:q` |
| Beginning of the lower staff | Bar 12, events 3–4 | Bar 12, ticks 8–16 | `E4:q F4:q \|` if the closing barline is visible |

Intervals include the start and exclude the end. One tick is a sixteenth note. If the second rectangle continues into bar 13, add bar 13 and select its last visible event. Clear **Closing barline visible** when a crop cuts off the final barline. The page rectangles can overlap to keep long slurs or stems in frame. If an extra notehead is clearly visible in both crops, include that note in both mappings so each crop has an accurate label.

When you scan an unlinked region, ScoreLab compares the recognized melody and barlines with the written score. A unique exact match fills in the ranges for review. For a repeated passage, choose its occurrence under **Matching passages**. You can also set either endpoint by hand.

Select a saved region to highlight its notes, or select a note to find its source regions. **Save as draft** keeps unfinished work. Editing the mapped notes or their intersecting markings flags the region for review and withdraws its contribution. You can redraw the box, change the ranges, or remove just that mapping. On upgrade, earlier whole-bar links are imported. When the old data has no explicit crop identity, consecutive bars with identical page coordinates are grouped.

**Delete** beside a library entry asks you to confirm the score title. It removes the score, revisions and source pages, and withdraws the score’s examples from future dataset snapshots. Other editions keep their notation. Existing training snapshots, cached crop files and fitted models are retained.

## Entering and moving notation

- To play two existing bars together, select the bar that sets the start, choose **Link bars**, then click the other bar. They appear on separate staves with a common vertical barline. **Add voice** creates an empty bar at the selected start for a new melody. **Unlink bar** returns a secondary bar to a separate position in the sequence. **Undo** restores the previous arrangement.
- Each linked bar has its own notes, rests, chords and source regions. Playback starts all voices in a group together. If one finishes early, it stays silent until the longest voice finishes and the next group starts. A tie can continue into the next bar of the same voice when the two notes meet in time.
- With the staff focused, **Space** adds a bar. In Select, Place notes or Place rests, **Enter** starts a new line. You can also use **+ Bar** and **+ Line**. For a closed bar, the next bar moves to the new line, or a new bar is created at the end of the score. **Join previous line** removes a manual line break.
- To continue an unfinished bar on the next line, toggle **Open line end**, select the last note or rest for this line and press **Enter**. The continuation keeps the same bar number and beat. For linked voices, choose a point between notes in every voice. **Continue bar on next line** also lets you split a fully written bar. During playback a line break adds no pause and a held chord or tied note continues across it.
- The default placement keys are **N** for notes, **R** for rests, and **C** for chord symbols. Press the same key again to return to Select. **+** and **−** (the minus key) step the duration between sixteenth and whole. In Place notes or Place rests they set the next note or rest. In Select they change the selected note or rest. **Shift+C** still enters pitch C and **Shift+R** converts the selected note to a rest. Choose **Shortcuts** to reassign the five keys or restore the defaults.
- Switch on **Place notes**, choose a duration, and click the desired staff line or space. Continue clicking to write more notes. **Esc** returns to **Select**.
- Switching to **Place rests** keeps the note you just wrote. Click the staff to place a rest, or click or drop it directly on a notehead to insert it immediately after that note.
- In **Select**, drag a note sideways to change its position in the musical sequence or vertically to change its pitch. Hold **Alt** and press **←** or **→** to move the selected event one position at a time. Moving into another bar requires room in that bar.
- Choose **Chord** and click above the desired beat. Type a chord such as `Am`, `F#m7`, or `G7/B` and press **Enter**. A chord belongs to a position in the bar; moving a melody note leaves the chord on that beat. `H` is accepted for B natural and `Bb` means B flat.
- **Play** sounds each written chord at its beat and holds it until the next chord change or the end of the score. Slash chords use the indicated bass. Toggle **Play chords** during playback to hear the melody alone or bring the accompaniment back.
- Select a note, choose **Tie** or **Slur**, then click the ending note. A tie joins adjacent notes with the same spelled pitch and plays them as one sustained sound. A slur marks a phrase between two pitched notes. Both can cross barlines. Repeat the same connection to remove it, or use **Undo**.
- MusicXML export, import and transposition preserve these markings. Transposition also updates chord roots and slash bass notes.

## What this edition supports

| Area | Implemented scope |
|---|---|
| Input and source review | Multipage PDF and single-frame PNG, JPEG, TIFF, BMP and WebP. Page replacement, reordering, automatic five-line staff location and hand-drawn crops. Images retain their original upload plus a normalized preview. |
| Editor | Synchronized treble-clef staves with one melodic line per voice, notes and rests, chord symbols, ties and slurs, whole to sixteenth durations, one key and time signature, autosave with revision conflicts, and simultaneous playback. |
| Score interchange | Plain and compressed MusicXML import, plain MusicXML export. Linked voices export as synchronized parts with grouped barlines. ScoreLab preserves their bar links, notes, chord symbols, ties, slurs, key, meter and manual system breaks through export and reimport. Stacked chord notes, lyrics, tuplets and mid-score key changes remain outside the editor's notation model. |
| Scanner | Staff-level convolutional encoder, bidirectional LSTM, CTC decoding and rule-based page layout. The bundled weights learned natural pitches C4–A5, rests, eighth/quarter/half durations and barlines from generated examples. Sharps/flats exist in the training vocabulary for future labeled data. |
| Research | Reproducible synthetic datasets, opt-in verified real crops, grouped splits, versioned candidate models and controlled comparisons. Real-photo and handwriting accuracy still needs measurement. |

To scan a multi-voice page, draw a region around one staff, map it to its voice, then repeat for the other staff. The bundled scanner reads one melodic line per crop. Enter chord symbols, ties and slurs in the editor. Reviewed snippets retain those markings as structured annotations alongside the melody tokens. This release serves one local user.

## Train your own scanner

Open **Admin settings** in the editor or visit `/admin`. **Create model** starts from random weights when no checkpoint is available. The release includes a synthetic baseline, so a standard installation initially shows **Retrain model**. Retraining starts from the weights used by the scanner. Select the number of epochs and start the run. The job combines generated staves and excerpts with eligible, opted-in reviews, then reports its sample counts and validation results. **Activate** makes the candidate available for subsequent scans.

Admin runs store `train-val.jsonl`, `held-out.jsonl`, `training.log` and the candidate checkpoint under `data/candidates/admin/<run>/`. The held-out manifest is reserved for a separate evaluation. When `SCORELAB_MODEL` pins an external checkpoint, clear the override and restart to activate a candidate in the workspace.

**Contributed region reviews** counts verified, opted-in region labels. A region covering three bars contributes one cropped image with one ordered sequence of labels. **Distinct mapped bars** counts the bars covered by those reviews once per score and voice, including partially covered bars. The run summary reports the unique reviewed images used for fitting, validation and testing. It also accounts for duplicate reviews, conflicting labels on identical pixels, and older examples too narrow for their labels. All regions of one score stay in the same split.

The scanner is independent of Audiveris. For a reproducible experiment from the command line:

```bash
# Generate a small example corpus with whole melodies assigned to one split each.
python -m scanner.generate --out runs/synthetic --pieces 160 --variants 2 --seed 7 --snippets

# Train a new recognizer. The checkpoint is selected by validation error.
python -m scanner.train --manifest runs/synthetic/manifest.jsonl --output runs/mine.pt --epochs 35 --seed 17 --batch-size 12 --threads 2 --lr 0.002

# Evaluate once on withheld melodies after model selection.
python -m scanner.train --manifest runs/synthetic/manifest.jsonl --output runs/mine.pt --evaluate-only --split test
```

Set `SCORELAB_MODEL` to an absolute checkpoint path when starting the API, or copy your selected checkpoint to `data/models/active.pt`. The app uses that checkpoint before the bundled one. See [the baseline report](models/README.md) for the released weights' recipe, hash and measured accuracy.

## Learn from reviewed scans

```bash
# In a second terminal with the same environment, keep checking for new research examples.
python -m research.loop --data-dir data --synthetic runs/synthetic/manifest.jsonl --min-new 20 --epochs 20 --watch
```

Here, 20 is a configurable count of new or revised eligible **training** crops. The worker snapshots reviewed data, fits a candidate, and stores its checkpoint, manifests and logs under `data/candidates/<run>/`. Fitting happens outside the web server. The held-out manifest is separate. You choose which checkpoint the editor uses.

A JSONL row pairs a PNG crop with ordered tokens, a work/family group and a dataset split. A pipe labels a visible measure-ending barline. For example, a two-note excerpt that ends mid-bar has this minimal training row:

```json
{"image":"images/bar12-start.png","tokens":["C4:q","D4:q"],"group":"work-17","split":"train","source":"verified"}
```

For newly reviewed regions, the exported row includes `provenance` with the score revision, page and mapping IDs, pixel rectangle, ordered bar intervals, annotations and consent. The recognizer fits continuous excerpts with enough image columns for their labels. A region can still link disjoint passages or unsupported notation for editing. Identical pixels with conflicting melody labels are held out of the assembled corpus.

Regions from one score stay in one partition, including overlapping crops. Exact duplicate pages/crops also link related groups. For different scans of the same work or writer, use `data/feedback/families.json` to map their score IDs to a common family before the experiment. When retraining an external checkpoint, choose evaluation works independent of its original training data as well.

After collecting independent real training, validation and test groups, run the three-arm comparison. Replace RUN with the candidate directory name.

```bash
# Fit real-only, synthetic-only and mixed training sets, then test on the same real crops.
python -m research.compare --manifest data/candidates/RUN/train-val.jsonl --manifest data/candidates/RUN/held-out.jsonl --out runs/comparison --epochs 20 --seed 17
```

The comparison holds the optimizer budget and real validation set constant, preserving the real test set until evaluation. Each run reports token error and exact-staff accuracy. For a musician-facing benchmark, separately time correction of whole pages and repeat on novel writers. Synthetic metrics alone cannot establish handwriting performance.

## Repository layout

| Directory | Contents |
|---|---|
| `app/` | FastAPI routes, transactional storage, image/PDF decoding, notation and transposition |
| `web/` | Browser editor, interactive SVG notation, playback and source inspector |
| `scanner/` | Dataset generator, staff detector, CTC model, training and inference |
| `research/` | Verified examples, candidate-training worker and experiment comparison |
| `models/`, `examples/` | Released checkpoint, evaluation report and a test staff |
| `tests/` | Regression tests for the API, notation, review data and research tooling |

Run `python -m unittest discover -s tests -v` from the project root. With Node.js available, `node --test tests/*.mjs` checks score editing, playback and region selection. `SCORELAB_DATA` selects another storage location. Its default is the checkout's `data/` directory. To upgrade an existing installation, point the new version at your existing data directory. Back up this directory to keep original uploads, score revisions, and training examples together.
