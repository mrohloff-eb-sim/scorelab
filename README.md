# ScoreLab

ScoreLab is a local music-notation editor and an independent optical music recognition research project. Upload a scan or photo, select a staff, inspect the model's transcription, edit the music, and save a transposed edition. The project includes a pretrained PyTorch reader, labeled synthetic crops, training code and a sample staff you can scan immediately.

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

Open **http://127.0.0.1:8000** in a modern browser. For a smaller CPU-only PyTorch installation on Linux or Windows, install `torch==2.8.0` from the official CPU wheel index before installing the requirements. The editor, MusicXML interchange and feedback collection can also run with only `requirements.txt`. The melody reader and its trainer require PyTorch. The staff-mark reader and its trainer run with the base installation. The frontend is served locally, with no npm build or cloud account.

## Open scores from an earlier installation

Version 0.8 and earlier normally stored your library in `data/scorelab.sqlite` inside the installation folder. Extracting a new copy into another directory could start a second library. In the editor, choose **All scores** and clear the search box. Click **Find older scores** to see the database currently open and its unfiltered score count.

To reconnect an existing library, stop ScoreLab. From the updated project directory, with your Python environment active, run:

```bash
# Show nearby ScoreLab libraries and how many scores each contains.
python -m app.workspace list

# Replace the quoted path with your old data folder or its scorelab.sqlite file.
python -m app.workspace use "/path/to/old/scorelab/data"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

If the list misses your installation, use `python -m app.workspace list --root "/path/to/your/releases"` or give `use` the exact database path. The selection is remembered across releases and opens the folder in place. If you plan to remove the old installation, copy its whole data directory to a permanent folder while the server is stopped and select that copy. Opening the old library leaves scores written in another library in that other directory. To switch back, run `use` with its path and restart. Keep both directories if you have edited scores in both. If the startup command sets `SCORELAB_DATA`, that setting takes precedence. Point it to the intended folder or remove it to use the remembered choice.

Back up the **whole data directory** with the server stopped. It includes the score database, source pages, feedback and locally trained models. Fresh installations use a per-user data location. Run `python -m app.workspace show` to see which workspace the current launch settings select. Examples below that use `data/` refer to that workspace.

## Set the staff layout for a score

In **Library**, choose **+**, then **Four linked voices · three staves (1 / 2 / 3+4)**. To use the arrangement in an existing score, select it under **Staff layout**. Choose **Artist & voice names** to enter credits and part names. Select the lower staff’s voice in **Editing voice** before writing there. Use **Lyric** on a selected note to place a syllable underneath it.

For a custom arrangement, click **Edit layout…** above the score. Each row represents a voice and its **Staff** selector chooses where it is printed. For example, to keep voices 1 and 2 separate and put 3 and 4 together, leave 1 and 2 on their own staves and select voice 3’s staff for voice 4. Click **Apply layout**. The parts retain their names, notes and independent rhythms. Select the one you want under **Editing voice** before entering notes or scanning into a shared staff.

The same dialog lets you add a voice, give it a name, move it onto a new staff, or reorder the staves. You can group more than two voices and put any staff first. Each score saves its own arrangement. To set one up for a new score, choose **Custom staff layout…** as the starting point. **Cancel** discards the layout draft. If two existing voices have different clefs in the same bar, the editor identifies that bar and those voices. Select the affected staff and bar on the score and use **Clef** to set a common clef before grouping them.

To hear the finished arrangement, import `examples/four-voices.musicxml` into a new score and press **Play**. It contains four named parts, lyrics, chord changes and a final fermata.

Use **New folder** to create a folder, then **Move** beside a score to file it. The folder selector includes all scores and unfiled scores. Search by score title or artist within the selected folder. New scores use the current folder and transposed editions inherit their source folder.

## Try one staff

1. Open a new score with the **+** in the library. Drop `examples/staff.png` into **Original scan**. The uploaded file and its normalized preview are stored locally.
2. Select the outlined staff in the preview, or choose **Draw region** and drag around the staff with some white space above and below. For this whole-staff example, include the last barline. Click **Scan selected region** to see the suggested notes.
3. Choose **Apply to selected bars**. Select a note on the paper and drag vertically to correct its pitch. The toolbar also supports rests, accidental changes, note durations, adding bars, and undo/redo. **Shortcuts** lets you change the placement and duration keys for this browser. **Play** previews the notation.
4. The **Raw MusicXML** tab displays the current saved score. **Export MusicXML** downloads it. **Transpose** saves a separate edition with interval-aware pitch spelling and a new key signature.
5. In **Original scan**, choose the bar and its first and last events. Use **Add bar range** if the crop continues into another bar. **Verify against original** confirms the link. To use it for training, check **Contribute this verified region to scanner training** before verifying.

`examples/staff.musicxml` contains the reference for the sample. Drop it into a new score to compare the expected notation with your transcription.

## Map overlapping voices to one region

In **Original scan**, draw one box around the shared staff. Select the bar and the first and last visible events in one voice. Use **Add bar range** if the crop continues into the next bar. Under **Overlapping voice**, choose the other part and click **Add overlapping voice**. ScoreLab adds its notes and rests that overlap the selected beats. Adjust each range and click **Verify against original**. The rectangle stays linked to both voices, and selecting a mapped note in either voice takes you back to that scan.

For example, voice 3 can sing two quarter notes while voice 4 holds a half note beneath them. Map the two quarters in voice 3 and the one half note in voice 4 to the same box. If the held note crosses the edge of the selected passage, ScoreLab initially includes that whole written event. You can also draw overlapping boxes to capture a slur extending onto the next line.

**Scan symbols** can suggest clefs, meters, chord symbols and fermatas in a mixed passage. Review the symbol and select its intended position when several are possible. The shipped melody model reads one voice at a time. Enter the simultaneous notes in their respective voices or import them from MusicXML.

To use the crop for research, check **Include this verified region in the multi-voice dataset** before verifying. Under **Admin settings**, choose **Export multi-voice regions**. The ZIP contains PNG crops and a JSONL manifest. Each labelled event has a voice, a bar offset and start/end ticks within that bar. Notes in different voices can begin on the same tick. Only the listed ranges supply labels. Unlisted voices and unwritten measures can still contain music in the image. The existing melody trainer uses its own single-voice examples.

## Mapping a bar that continues on another line

Keep the music in one editor bar. Draw a separate rectangle around each printed line. In a 4/4 bar with four quarter notes, the two halves could look like this:

| Image region | Editor selection | Stored interval | Melody target |
|---|---|---|---|
| End of the upper staff | Bar 12, events 1–2 | Bar 12, ticks 0–8 | `C4:q D4:q` |
| Beginning of the lower staff | Bar 12, events 3–4 | Bar 12, ticks 8–16 | `E4:q F4:q \|` if the closing barline is visible |

Intervals include the start and exclude the end. One tick is a sixteenth note. If the second rectangle continues into bar 13, add bar 13 and select its last visible event. Clear **Closing barline visible** when a crop cuts off the final barline. The page rectangles can overlap to keep long slurs or stems in frame. If an extra notehead is clearly visible in both crops, include that note in both mappings so each crop has an accurate label.

When you scan into an empty voice bar, that bar anchors the import. A matching melody elsewhere in the score is available as an alternative. For a previously transcribed passage, you can review a match or choose the bar and endpoints by hand.

The melody preview uses the target bar’s current clef and time signature. If the printed header differs, confirm the header, then scan again so pitches and bar durations use the corrected settings. ScoreLab reads a wide crop in overlapping image windows and fits the decoded notes to the meter. The crop can start with a pickup or finish mid-bar. Interior bars use their full duration. If a sustained note crosses a fitted boundary, its fragments are tied. The mapping records closing strokes recognized in the image. To import the next staff into voice 2, click its first empty bar, select the staff in the original, scan, and apply the suggestion. The import fills consecutive bar positions in that voice. Empty bars retain their IDs, and a missing voice gets a bar at the existing shared start. New bar positions are appended only when the scan runs past the end of the score. If an occupied bar blocks the passage, choose the intended ranges before replacing it. A fixed partial range keeps its written duration.

Select a saved region to highlight its notes, or select a note to find its source regions. **Save as draft** keeps unfinished work. Editing the mapped notes or their intersecting markings flags the region for review and withdraws its contribution. You can redraw the box, change the ranges, or remove just that mapping. On upgrade, earlier whole-bar links are imported. When the old data has no explicit crop identity, consecutive bars with identical page coordinates are grouped.

**Delete** beside a library entry asks you to confirm the score title. It removes the score, revisions and source pages, and withdraws the score’s examples from future dataset snapshots. Other editions keep their notation. Existing training snapshots, cached crop files and fitted models are retained.

## Move bars left or right

Click the first bar you want to move and choose a scope in **Move**. With **All linked voices**, **Move bar left** or **Move bar right** exchanges the selected bar with its neighbor across the whole ensemble. Notes, printed fragments of the same bar and voice links travel together. The new order is used for playback and export. If an older score shows a split bar as two separately numbered bars, use **Combine consecutive bars…** to make its fragments move together.

For a scan that is offset in only one part, select it under **Editing voice** and choose **Selected voice only**. Set **Bars to move** to the length of the passage. For example, if voice 3’s bars 5–8 belong in bars 4–7, select voice 3 in bar 5, enter **4**, and click **Move bar left**. Its old bar 4 ends up in bar 8. This preserves any music there and keeps the other voices in their original bars. Click again to shift another position. Each click can be undone.

Individual source ranges follow their written bars. A region whose mapped music changes order or no longer forms a trainable sequence can require review. The editor flags moves that would break a tie or slur, cross a saved mid-bar line break, or exceed the destination meter.

## Entering and moving notation

- Choose **Treble**, **Bass**, **Alto**, or **Tenor** under **Clef**. The change applies from the selected bar to the next written clef change. Voices sharing a staff use the same clef and keep their sounding pitches. In alto clef, click the middle staff line to place middle C. In tenor clef, use the fourth line from the bottom. A change at the beginning of a printed line appears in its header.
- For a quartet, choose **Four linked voices · three staves** when creating the score, or choose **Four voices · 1 / 2 / 3+4** under **Staff layout** on an existing score. Voices 1 and 2 have separate staves. Voices 3 and 4 share the lower staff and keep independent rhythms. **Editing voice** selects the part that receives new notes on a shared staff. Creating a new bar continues the ensemble.
- Use **Artist & voice names** to enter a credit and name each part. Select a pitched note and choose **Lyric** to put a syllable or line of text beneath it. The text follows the note when it moves. Clear the lyric field to remove it.
- To make two bars **start together**, select the bar that sets the start, then choose **Align bar starts…**. Click the bar you want to move or pick it under **Move bar**. Choose its destination voice, read the preview and click **Align starts**. You can use an empty lane created by the quartet preset. **Separate this bar** gives a linked voice its own starting line. **Undo** restores the previous arrangement.
- To **combine consecutive partial bars**, select the earlier bar and choose **Combine consecutive bars…**. The preview shows the written duration against the bar's meter. Select **Keep a line break** to preserve a printed split, then choose **Combine and save**. The new bar retains its notes, lyrics and markings across voices. Source ranges from the second bar are shifted to their new beats. This saved operation starts a new undo history.
- Each linked bar has its own notes, rests, chords and source regions. Playback starts all voices in a group together. If one finishes early, it stays silent until the longest voice finishes and the next group starts. A tie can continue into the next bar of the same voice when the two notes meet in time.
- With the staff focused, **Space** adds a bar. In Select, Place notes or Place rests, **Enter** starts a new line. You can also use **+ Bar** and **+ Line**. For a closed bar, the next bar moves to the new line, or a new bar is created at the end of the score. **Join previous line** joins the selected staff line to the preceding line, including automatically wrapped lines. **Move bar up** moves the selected bar and preceding bars on its line to the previous line. **Move bar down** moves it and the following bars to the next line. Linked voices move together. These controls preserve reading order and playback, support Undo/Redo, and persist through saving and MusicXML round trips. Dense joined lines may extend horizontally and can be scrolled.
- To continue an unfinished bar on the next line, toggle **Open line end**, select the last note or rest for this line and press **Enter**. The continuation keeps the same bar number and beat. For linked voices, choose a point between notes in every voice. **Continue bar on next line** also lets you split a fully written bar. During playback a line break adds no pause and a held chord or tied note continues across it.
- The default placement keys are **N** for notes, **R** for rests, and **C** for chord symbols. Press the same key again to return to Select. **+** and **−** (the minus key) step the duration between thirty-second and whole. In Place notes or Place rests they set the next note or rest. In Select they change the selected note or rest. **Shift+C** still enters pitch C and **Shift+R** converts the selected note to a rest. Choose **Shortcuts** to reassign these keys or restore the defaults.
- Select a pitched note and choose **Chord notes** to enter simultaneous pitches, for example **C4 E4 G4**. They share its written duration and stem. Keep one pitch to return to a single note. Use **Add voice** for independent notes and rests with their own durations.
- Eighth, sixteenth and thirty-second notes receive one, two or three beams automatically. Groups follow the meter, compound beats and tuplet groups. Rests, barlines and staff-line breaks separate beam groups. The default groups for 5/8 and 7/8 are 3+2 and 2+2+3.
- Select a note or rest and press **.**, or click **Dotted** beside its duration. A dotted quarter lasts a beat and a half in 4/4. Press **.** again to remove the dot. In a full bar the dot can take time from a following rest. In placement mode, **Dotted** sets the value for upcoming notes or rests. Pressing **.** on the staff can also dot the note you just placed.
- Select a bar and open **Bar settings** to change its time signature. Clear **Use preceding time signature**, then choose the number of beats and the beat unit. The signature applies to all voices from that bar until the next written change.
- Select a note or rest and choose **Fermata** to add the hold symbol above it. Playback defaults to twice its written duration. Set the multiplier in the dialog or choose **Remove** to clear it. All voices share the hold.
- Choose **Tempo** on a selected note to place a quarter-note metronome marking below the staff. It applies from that note until the next tempo change. Playback starts at 120 BPM when no opening tempo is given.
- Choose **Tuplet** on the first note of a consecutive group in a bar. Set the group length and ratio, such as **3 to 2** for triplets or **2 to 3** for duplets. The bracket appears above the group, and its ratio changes written timing and playback. Select a member of an existing group to edit or remove it. Groups can include rests and continue across staff lines within the same bar. Overlapping and nested groups are unsupported.
- In **Bar settings**, choose **Start repeat** on the first bar of a passage and **End repeat** on the last. Playback plays it twice. Both signs can share a single bar. An end sign with no matching start repeats from the beginning of the piece or the bar after the preceding repeat.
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
| Editor | Independent voices with separate or shared staves, mixed staff layouts, per-staff treble, bass, alto and tenor clefs, note lyrics, artist and voice names, stacks of simultaneous pitches, chord symbols, ties, slurs, fermatas, tempo, tuplets, bar-level time signatures and repeats. Notes and rests range from whole to thirty-second with dots through sixteenth. Changes autosave with revision checks. |
| Score interchange | Plain and compressed MusicXML import and plain MusicXML export. Shared-staff voices use standard voice numbers and backup elements. Independent staves export as parts. The quartet preset exports three parts, with voices 3 and 4 in the third part. Artist credit, voice names, one text lyric per note, pitches, clefs, rhythm, barline markings and manual line breaks survive a ScoreLab round trip. Multiple lyric verses, nested or cross-bar tuplets and mid-score key changes remain outside the editor's notation model. |
| Scanner | A CTC melody reader proposes a single line of pitches, rests, eighth/quarter/half durations and barlines. An independent staff-mark reader proposes clefs, time signatures, chord symbols and fermatas with image boxes. Both readers ship with weights and local training code. |
| Research | Reproducible synthetic datasets, opt-in verified real crops, grouped splits, versioned candidate models and controlled comparisons. Admin reports synthetic and reviewed test errors separately. The packaged benchmark includes a small sample of photographed music. |

For a melody scan, select one physical staff per crop and assign the intended voice. A multi-voice mapping can retain the complete shared-staff crop. Two simultaneous melodies sharing a staff, stacked noteheads, lyrics and performer names still need manual transcription. Treble, bass, alto and tenor clefs can be reviewed. The melody model learned treble positions; for the other clefs, ScoreLab converts those positions to sounding pitches. Its trained durations are eighth, quarter and half notes. Whole, dotted and shorter values, tuplets, ties and slurs need review or manual entry.

To try the mark reader, upload `examples/reading-marks.png`: it contains a tenor clef, common time, a C6 chord symbol and two fermatas. In **Original scan**, leave enough space around the staff to include its chord symbols and fermatas. The numbered mark boxes correspond to editable suggestions. Correct the symbol and attachment, then apply the checked marks. Use **Mark a missed symbol** to draw a training box around a missed marking. A **verified** source mapping with the training contribution option selected can contribute checked boxes to the staff-mark reader independently of the melody label. See the [recognition architecture and evaluation guide](models/SCANNER.md).

## Train your own scanner

Open **Admin settings** in the editor or visit `/admin`. **Retrain model** starts from the scanner’s current weights. **Create model** starts from random weights when a checkpoint is unavailable. Select the number of epochs and start the run. Installations with the earlier fixed corpus can reuse `data/pretraining/fixed-crops.jsonl`. A run seed controls the order of crops and the filters applied during fitting. Reusing the seed with the same data, parent checkpoint and runtime replays the run. Workspaces without a fixed corpus generate 256 melodies per job. Melody families keep their split assignments across seeds. Extra visits give opted-in, reviewed training crops more weight during fitting. **Activate** makes the selected checkpoint available for subsequent scans.

The loader samples a fresh view each time it visits a training crop. It varies horizontal stretch by up to 2% and applies at most 0.75 pixels of shear across each axis at the model’s 64-pixel staff height. It can add a few faint one-pixel ink specks on uniform paper. About one visit in five uses the original view. Every view keeps the same ordered tokens, bar ranges and meter. Validation and test always read the original crops. On the command line, `--augmentation subtle` is the default, `--augmentation none` uses clean training images and `--augmentation legacy` replays the previous filters.

Admin runs store `train-val.jsonl`, `held-out.jsonl`, `training.log` and the candidate checkpoint under `data/candidates/admin/<run>/`. Validation is measured each epoch. After training, the worker reloads the selected checkpoint and scores the separate test manifest once. Both error rates include edit counts, reference-token counts and crop counts. Historical runs display their recorded validation and show when test evaluation was never run. When `SCORELAB_MODEL` pins an external checkpoint, clear the override and restart to activate a candidate in the workspace.

**Contributed region reviews** counts verified, opted-in region labels. A region covering three bars contributes one cropped image with one ordered sequence of labels. **Distinct mapped bars** counts the bars covered by those reviews once per score and voice, including partially covered bars. The run summary reports the unique reviewed images used for fitting, validation and testing. It also accounts for duplicate reviews, conflicting labels on identical pixels, and older examples too narrow for their labels. All regions of one score stay in the same split.

The scanner is independent of Audiveris. For a reproducible experiment from the command line:

```bash
# Generate a small example corpus with whole melodies assigned to one split each.
python -m scanner.generate --out runs/synthetic --pieces 512 --variants 2 --seed 7 --snippets

# Train a new recognizer. The checkpoint is selected by validation error.
python -m scanner.train --manifest runs/synthetic/manifest.jsonl --output runs/mine.pt --epochs 35 --seed 17 --batch-size 12 --threads 2 --lr 0.002

# Evaluate once on withheld melodies after model selection.
python -m scanner.train --manifest runs/synthetic/manifest.jsonl --output runs/mine.pt --evaluate-only --split test
```

Generate the melody pretraining images and labels with the command above. In Python, `scanner.infer.scan_with_model(image, model, bar_ticks)` returns the fitted bars, including ties and observed barline flags. `read_symbols(image, model)` returns the visible CTC transcription used to measure symbol error. One tick is a sixteenth note.

Set `SCORELAB_MODEL` to an absolute checkpoint path when starting the API, or copy your selected checkpoint to `data/models/active.pt`. The app uses that checkpoint before the bundled one. Training recipes, checkpoint hashes and measured error rates are in the [scanner evaluation report](models/README.md).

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

Run `python -m unittest discover -s tests -v` from the project root. With Node.js available, `node --test tests/*.mjs` checks score editing, playback and region selection. `SCORELAB_DATA` selects another storage location. See **Open scores from an earlier installation** above for library selection and backups.
