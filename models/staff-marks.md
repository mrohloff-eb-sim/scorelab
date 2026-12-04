# Reading notation around a staff

The melody reader transcribes a sequence of note/rest and barline tokens. The separate `staff-marks.npz` reader finds clefs, printed time signatures, chord symbols and fermatas. Keeping both outputs allows a chord or fermata to share a horizontal position with a note, and a reviewer can correct a mark independently of the melody. The image bounds on every detection refer to the original selected crop, including after deskewing.

The mark reader estimates the staff position, removes long staff strokes and groups connected ink by vertical position. It proposes header glyphs, stacked numbers and text on separate rows above a staff, including above guitar diagrams. A supervised classifier learns several prototypes per glyph or complete word with spherical k-means on normalized raster shapes and gradients. A second character classifier and the editor's chord grammar can decode an unfamiliar spelling with visibly separate characters. Scores are shape-similarity measures, not calibrated probabilities.

## Reproduce the bundled run

From the repository root, install the ordinary project dependencies and run the following command. Font differences across installations can change the rendered training material. Training uses available DejaVu, Liberation, Open Sans and Noto Music typefaces, with Pillow's default font and drawn music symbols as fallbacks. Limiting BLAS to one thread can speed up fitting these small matrices on high-core-count machines.

```bash
OPENBLAS_NUM_THREADS=1 python -m scanner.train_marks --seed 10923 --evaluation-seed 71096202 --variants 84 --scenes 240 --output models/staff-marks.npz --report models/staff-marks.json
```

The bundled weights learned from 28,476 synthetic patches. The 3,051 learned prototypes include closed-set words for the 262 chord spellings listed in the JSON report, character classes for additional parseable chord spellings, rejection examples, common/cut time, and numerals for stacked meters. The C-clef's middle-C anchor distinguishes alto from tenor. G and F clefs are recognized as treble and bass. Training used no crops from a user's uploaded collection.

| Exact mark and location | Ordinary staff precision | Ordinary staff recall | Tilted staff with chord diagrams precision | Tilted staff with chord diagrams recall |
|---|---:|---:|---:|---:|
| Clef | 100.0% | 97.6% | 100.0% | 78.9% |
| Time signature | 89.4% | 75.8% | 78.3% | 48.0% |
| Chord | 92.8% | 75.6% | 81.6% | 59.9% |
| Fermata | 100.0% | 98.7% | 100.0% | 95.1% |

The two synthetic tests contain 240 and 120 newly seeded complete staff images. The second includes guitar diagrams, mixed chord typography and camera tilt. Metrics require the correct mark and spelling within 4.5% of the crop width, matched at most once. Training used isolated glyph samples. Both tests share rendering procedures with the generator. Real handwritten styles, crowded voices, low-contrast photos and overlapping glyphs can require manual correction. The chord reader recognizes lettering and does not infer a chord solely from finger positions on a guitar diagram.

## Train from reviewed mark boxes

The trainer accepts labeled regions as JSONL. Each row supplies an image path relative to the manifest or absolute, a source group, a split, a kind, a value and a normalized `[left, top, right, bottom]` box within that image. Set the same group on all crops from a source work. Train rows add reviewed prototypes and can extend the chord dictionary. Validation and test rows never fit the weights. If only some visible marks have been labeled, held-out review metrics report recall of those annotations.

```bash
python -m scanner.train_marks --reviews path/to/reviewed-marks.jsonl --output models/my-marks.npz --report models/my-marks.json
```

Set `SCORELAB_MARK_MODEL` to the new checkpoint when starting the application to use that reader. The included `examples/reading-marks.png` is a synthetic four-quarter note example in tenor clef and common time with C6 and two fermatas. Its illustration seed is 9842180 and it is separate from the reported evaluation sets.
