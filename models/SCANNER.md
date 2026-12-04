# Reading a staff in ScoreLab

A source rectangle identifies a piece of paper. Its mapping identifies one or more musical intervals. A voice has its own sequence of notes, even when two voices share a printed staff. A page break can divide one measure between two rectangles. The scanner uses those distinctions to keep image coordinates, voice identity and musical time separate.

| Component | Input | Result |
|---|---|---|
| Staff location | Page or photo | Candidate five-line staves and editable crop rectangles |
| Mark reader | One staff crop with space above and below it | Suggested clef, meter, chord symbol or fermata, with a bounding box and a similarity score |
| Melody reader | Staff image and target clef | Ordered pitch-duration tokens, rests, observed barlines and estimated horizontal positions |
| Score alignment | Decoded events, meters and selected bar ranges | Suggested pitches in the destination voice, candidate bar boundaries, chord beats and fermata attachments |
| Review | Source pixels and a musician's corrections | Saved score revision and optional learning examples for each reader |

## What the two models learn

The melody reader uses a convolutional encoder, bidirectional LSTM and connectionist temporal classification (CTC) loss. It learns a sequence from a crop without needing a box around every note. The original treble-position generator covers C4 through A5, printed accidentals, eighth, quarter and half notes and corresponding rests. After decoding, the selected clef translates written staff positions to pitches. Change an incorrect clef or meter and rescan the melody. The editor supports additional durations, stacked pitches, tuplets and ornaments that this model cannot reliably transcribe.

A second pretrained melody checkpoint was fitted to synthetic staves with header changes, chord text and fermatas, mixed with previous-style material. At scan time the bundled configuration uses it when the mark reader finds a chord, fermata, non-treble clef or uncommon meter with a similarity score of at least 0.80. Other crops use the original melody checkpoint. A model explicitly selected in Admin takes precedence on every crop. The API returns the hash of the melody checkpoint that actually ran. The experiment records raw CTC and complete pipeline comparisons; the new weights retain the same event vocabulary. [Melody adaptation experiment](melody-adaptation.json)

The mark reader estimates the staff spacing, separates long staff strokes from nearby ink, and proposes symbol boxes. It learns multiple representative shapes per class from labeled glyphs using spherical k-means on normalized silhouettes and gradients. Context constrains the choices. Stacked meter numerals form a fraction, the line at the center of the C clef distinguishes alto and tenor, and chord text can be recognized as a word or assembled from characters. A fermata is an attachment to a note or rest. A chord symbol is anchored to a beat. The similarity score ranks suggestions. It has no calibrated interpretation as a probability.

The original pixels remain available for review. The melody reader can suppress recognized header or mark ink in its own input. Horizontal note positions suggest which event a fermata belongs to. Confirm the target when two voices or two nearby notes could plausibly own the same mark. Key signatures, lyric OCR, voice names and independent melody extraction from a shared staff still require manual decisions.

## What the packaged weights read

The staff-mark model was pretrained on 28,476 generated glyphs using 3,051 learned prototypes. Its chord reader combines a 262-symbol dictionary with character decoding. It was evaluated on 240 generated staves and separately on 120 tilted staves with chord diagrams. The model read the correct chord near its written location on 75.6% and 59.9% of those chord labels respectively. Meter recall was 75.8% and 48.0%. The evaluation JSON gives the false-positive counts and the precision and recall for every mark type. [Training recipe](staff-marks.md) · [Synthetic evaluation](staff-marks.json)

| Printed mark | Earlier seven crops, after revision | Two newly held-out photo crops |
|---|---:|---:|
| Clef | 6 of 9 | 2 of 2 |
| Meter | 4 of 6 | 0 of 1 |
| Chord symbol | 8 of 10, one extra | 10 of 10, no extras |
| Fermata | 2 of 2 | None present |

The first version missed all ten chord labels in the original seven crops. That aggregate result prompted changes to staff cropping and chord-text proposals, which were developed on other pages. The two fresh crops came from separate photographed songs with similar typography and simple chord labels. These samples do not establish performance on handwriting. Reproduce the check from the repository root with `python -m research.mark_spotcheck`. [Initial run](mark-real-r1.json) · [Final evaluation, boxes and checkpoint hashes](mark-real-spotcheck.json)

The adapted melody model was selected using 64 validation works. In the complete two-reader pipeline, exact transcriptions on 64 held-out generated staves with markings rose from 20 to 58. There were 8 token edits in 256 target tokens, down from 63. On 64 earlier-style synthetic staves, exact transcriptions went from 53 to 52, corresponding to 15 edits in 552 tokens, up from 14. These measurements cover the printed staff-position sequence before meter fitting. Crops with more complex rhythms and simultaneous voices require additional data and modeling. [Reproducible adaptation and results](melody-adaptation.json)

## Run an experiment

From the repository root, install the dependencies in the main README. To fit the mark reader from synthetic glyphs and evaluate it on complete independently generated staves:

```bash
# Write the experiment under runs so the shipped checkpoint stays available for comparison.
python -m scanner.train_marks --output runs/marks/staff-marks.npz --report runs/marks/evaluation.json --seed 10923 --variants 84 --evaluation-seed 71096202 --scenes 240
```

The released model's exact recipe, glyph counts, checkpoint hash and measured precision/recall are recorded beside its weights. Detection metrics require the correct type, exact symbol and nearby written position. They include missed marks and extra suggestions. The supplied real-page check uses manually labeled regions from the example sheets. Precision and recall on generated scenes and on real pages answer different questions.

In **Admin settings**, use **Train staff-mark reader** to create a candidate. The job combines generated glyphs with eligible manually checked boxes. **Use this candidate** activates the completed model. The melody model has its own training and activation controls. An operator can also set `SCORELAB_MARK_MODEL` or `SCORELAB_MODEL` to an explicit checkpoint. The editor shows proposals before they change the score.

For a reproducible snapshot of confirmed mark boxes:

```bash
# Each JSONL row names a source crop, a normalized xyxy box, a label, a work group and a split.
python -m app.mark_reviews --data data --output runs/mark-reviews
python -m scanner.train_marks --reviews runs/mark-reviews/reviews.jsonl --output runs/marks/reviewed.npz
```

Training consumes only the training partition. Keep works, editions and duplicate pages grouped across runs. For related scans from different writers or collections, use `data/feedback/families.json` to specify a common family for multiple score IDs. Held-out **partially** annotated crops can measure recovery of confirmed boxes. Measuring false positives requires an exhaustively labeled crop. The score archive, the marks' source boxes and the two training manifests let a researcher distinguish a recognition error from a correct symbol attached to the wrong beat.

## Extending recognition to two voices on one staff

The quartet editor already knows that voices 3 and 4 share paper and have independent clocks. For automatic transcription of both voices, annotate noteheads, stems, beams and their links, then predict the voice and onset from those relationships. The existing per-voice score provides a target for time and ownership; overlapping staff crops alone cannot tell the learner which notehead belongs to which stem. Evaluate pitch, duration, voice assignment and attachment separately and hold out entire works or writers. The MUSCIMA++ annotation scheme provides a published example of symbol and relationship labels for handwritten notation. [MUSCIMA++ paper](https://ufal.mff.cuni.cz/~hajicj/2017/docs/icdar2017_CAMERA.pdf)
