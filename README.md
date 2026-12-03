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
2. Select the outlined staff in the preview, or choose **Draw region** and drag around the staff with some white space above and below. Include the last barline. Click **Scan selected region**. The app shows the model's tokens before applying them.
3. Choose **Apply to selected bars**. Select a note on the paper and drag vertically to correct its pitch. The toolbar also supports rests, accidental changes, note durations, adding bars, and undo/redo. **?** lists keyboard shortcuts. **Play** previews the notation.
4. The **Raw MusicXML** tab displays the current saved score. **Export MusicXML** downloads it. **Transpose** saves a separate edition with interval-aware pitch spelling and a new key signature.
5. To confirm the source of a passage, select its first bar and set **Target measures** to match the crop. **Verify against original** links this region to the score. Checking the contribution box before verification also makes eligible labels available for research training. Use material you can contribute. A scan prediction by itself never becomes a training label.

`examples/staff.musicxml` contains the reference for the sample. Drop it into a new score to compare the expected notation with your transcription.

## Entering and moving notation

- To start a new staff line, select the last bar you want on the current line and choose **+ Line**. The next bar moves to the start of the new line. At the end of the score, this creates an empty bar for new notes. Select the first bar of a manually started line and choose **Join previous line** to remove the break.
- Switch on **Place notes**, choose a duration, and click the desired staff line or space. Continue clicking to write more notes. **Esc** returns to **Select**.
- In **Select**, drag a note sideways to change its position in the musical sequence or vertically to change its pitch. Hold **Alt** and press **←** or **→** to move the selected event one position at a time. Moving into another bar requires room in that bar.
- Choose **Chord** and click above the desired beat. Type a chord such as `Am`, `F#m7`, or `G7/B` and press **Enter**. A chord belongs to a position in the bar; moving a melody note leaves the chord on that beat. `H` is accepted for B natural and `Bb` means B flat.
- Select a note, choose **Tie** or **Slur**, then click the ending note. A tie joins adjacent notes with the same spelled pitch and plays them as one sustained sound. A slur marks a phrase between two pitched notes. Both can cross barlines. Repeat the same connection to remove it, or use **Undo**.
- MusicXML export, import and transposition preserve these markings. Transposition also updates chord roots and slash bass notes.

## What this edition supports

| Area | Implemented scope |
|---|---|
| Input and source review | Multipage PDF and single-frame PNG, JPEG, TIFF, BMP and WebP. Page replacement, reordering, automatic five-line staff location and hand-drawn crops. Images retain their original upload plus a normalized preview. |
| Editor | Single treble-clef melody, notes and rests, chord symbols, ties, phrase slurs, whole to sixteenth durations, measure editing, one key and one time signature, autosave with revision conflicts, playback, import of plain/compressed MusicXML and plain MusicXML export. |
| Score interchange | Keeps title, spelled events and their durations, chord symbols and their positions, ties, slurs, measures, meter and key. Manual staff-line breaks are preserved. Other spacing and beaming are regenerated. Unsupported musical notation such as polyphonic voices, stacked chord notes, lyrics, tuplets or mid-score key changes is rejected on import. |
| Scanner | Staff-level convolutional encoder, bidirectional LSTM, CTC decoding and rule-based page layout. The bundled weights learned natural pitches C4–A5, rests, eighth/quarter/half durations and barlines from generated examples. Sharps/flats exist in the training vocabulary for future labeled data. |
| Research | Reproducible synthetic datasets, opt-in verified real crops, grouped splits, versioned candidate models and controlled comparisons. Real-photo and handwriting accuracy still needs measurement. |

The bundled scanner reads a single melody. Chord symbols, ties and slurs are entered manually; verified passages containing those annotations are kept out of this model’s training data. Scan suggestions can be incomplete or contain a bar-length error. Use the original for reference and correct the notation. This release serves one local user. Configure authentication, per-user storage and a job queue before any shared deployment.

## Train your own scanner

The baseline is independent of Audiveris. The only scanner inputs are images, aligned labels and a chosen checkpoint. Default training starts with random weights.

```bash
# Generate a small example corpus with whole melodies assigned to one split each.
python -m scanner.generate --out runs/synthetic --pieces 160 --variants 2 --seed 7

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

A JSONL row contains a crop path, ordered tokens, a work/family group, a split and a source. Internally a pipe marks each visible measure-ending barline. One permitted example is:

```json
{"image":"images/staff.png","tokens":["C4:q","D4:q","E4:h","|"],"group":"work-17","split":"train","source":"verified"}
```

Exact duplicate pages/crops are linked during dataset assembly. For the same work scanned differently, or when evaluating unfamiliar handwriting, set up `data/feedback/families.json` before the experiment. Map score IDs to common family identifiers so pieces, writers and derived versions you need held together stay in one partition. Automatic matching cannot identify every copy or writer. If you have photographed handwriting and printed pages, retain that distinction in your research manifests.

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

Run `python -m unittest discover -s tests -v` from the project root. With Node.js available, `node --test tests/test_music_edits.mjs` also checks gesture-related score edits and tie playback. `SCORELAB_DATA` selects another storage location. Its default is the checkout's `data/` directory. Back up this directory to keep original uploads, score revisions, and verified training examples together.
