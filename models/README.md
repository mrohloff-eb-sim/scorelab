# Scanner weights and measured error

The bundled checkpoint, `synthetic-baseline.pt`, was pretrained on 640 generated melodies in 2/4, 3/4, 4/4, 3/8 and 6/8. Each melody has a printed and a simulated-photo rendering. Each rendering supplies a full staff and two overlapping excerpts. The dataset includes explicit accidentals and natural cancellations, repeated notes, rests, beamed and flagged eighths, variable spacing, camera skew, shading and text near the staff. The reader aligns detectable staff lines before inference. Existing checkpoints retain their original image normalization.

The new staff-mark weights and their evaluation are documented in the [recognition guide](SCANNER.md). The following melody results identify the actual checkpoint used in each earlier experiment. The packaged baseline and source generator are included. Historical workspace data, parent checkpoints and candidate run directories mentioned below are available only in the installation where those experiments ran.

## Earlier active scanner with on-load augmentation

The earlier installation stored its active checkpoint at `data/models/active.pt`. The training loader samples a new view each time it visits a crop. It stretches the width by up to 2% and shears each axis by at most 0.75 pixels from edge to edge at the model’s 64-pixel staff height. It may add faint, isolated one-pixel specks on quiet paper. About 20% of visits use the clean crop. Every view shares the crop’s original tokens, meter, ranges and split.

Two runs started from the same previous active checkpoint and used the same six epochs, shuffled crop order, run seed (418207), batch size (8), learning rate (0.00015) and review weighting (up to 16 visits per training crop). Both used the same 4,296 fixed synthetic training crops and five opted-in training crops from three real works. The former filters stretched width by up to 10% and varied vertical position and ink intensity. Clean validation selected epoch 3 for those filters and epoch 6 for the new filters. The new checkpoint was activated on its validation score.

Each cell shows symbol edits and, in parentheses, the fraction of reference tokens requiring an edit.

| Evaluation set | Crops | Reference tokens | Starting checkpoint | Previous filters · six epochs | New filters · six epochs |
|---|---:|---:|---:|---:|---:|
| Validation · original synthetic crops | 540 | 3,224 | 94 (2.92%) | 69 (2.14%) | 62 (1.92%) |
| Test · original synthetic crops | 540 | 3,496 | 106 (3.03%) | 92 (2.63%) | 90 (2.57%) |
| Test · original photographed crops | 3 | 51 | 24 (47.06%) | 22 (43.14%) | 19 (37.25%) |
| Test · all original crops | 543 | 3,547 | 130 (3.67%) | 114 (3.21%) | 109 (3.07%) |
| Distortion check · same test crops | 543 | 3,547 | 127 (3.58%) | 107 (3.02%) | 96 (2.71%) |

The new model transcribed 469 of 540 original synthetic test crops exactly. All three photographed crops needed corrections. They come from one work and contain 51 reference tokens. The distortion check uses one seeded copy of each original test crop, with stretch, shear and specks applied at the photo’s native resolution before staff detection. It measures the same 91 held-out works under small visual changes. The test and its distorted copies played no role in selecting the weights.

The fixed corpus combines the existing generator seeds 321091 and 779241. Its manifest points to the 5,376 original PNGs. The paired checkpoints, clean split manifests and epoch logs are in this run’s directory. To repeat the measurements from the project root, run the following commands.

```bash
RUN=data/candidates/admin/344fc8712a264ababd5fa6c8b24a2ea3
python -m scanner.train --manifest "$RUN/held-out.jsonl" --output "$RUN/candidate.pt" --evaluate-only --split test
python -m research.augmentation_probe --manifest "$RUN/held-out.jsonl" --checkpoints "$RUN/parent.pt" "$RUN/legacy-control.pt" "$RUN/candidate.pt" --seed 81723
```

To repeat training, set `--augmentation` to `subtle` or `legacy` with the same parent and run seed.

```bash
python -m scanner.train --manifest "$RUN/train-val.jsonl" --init-checkpoint "$RUN/parent.pt" --output runs/subtle.pt --augmentation subtle --epochs 6 --seed 418207 --batch-size 8 --threads 2 --lr 0.00015 --review-repeats 16
```

## Synthetic pretraining

Melody families were assigned by hash to training, validation and test. Their images and snippets stay together across runs. The 424 families used in the original bundled and admin datasets are excluded from new generation. The corrected corpus contains 3,072 training crops from 512 melodies, 384 validation crops from 64 melodies and 384 test crops from 64 melodies.

Warm-starting from the original synthetic checkpoint, 26 epochs of CPU training selected epoch 25 by validation symbol error. The held-out test compares the original weights and the selected weights on the same images.

| Model and split | Crops | Token edits / reference tokens | Symbol error | Exact crops |
|---|---:|---:|---:|---:|
| Pretrained · validation | 384 | 45 / 2192 | 2.05% | 349 / 384 |
| Previous bundled · test | 384 | 1351 / 2468 | 54.74% | 65 / 384 |
| Pretrained · test | 384 | 68 / 2468 | 2.76% | 330 / 384 |

One token represents a spelled pitch and duration, a rest and duration, or a visible barline. The numerator counts insertions, deletions and substitutions in the actual image transcription. An empty prediction incurs one deletion per reference token. Meter fitting runs after recognition. Its checks preserve event durations and require full interior bars.

Run these commands from the extracted project directory. The supplied corpus is already in `data/pretraining/`. The fitting command uses the original checkpoint retained in the supplied candidate history.

```bash
python -m scanner.generate --out runs/release --pieces 640 --variants 2 --seed 321091 --snippets
python -m scanner.train --manifest runs/release/manifest.jsonl --init-checkpoint data/candidates/admin/0d73f5d4b7a34f2c80b247ec1165ca1d/parent.pt --output runs/release.pt --epochs 26 --batch-size 16 --threads 4 --seed 51287 --lr 0.0007 --augmentation legacy
python -m scanner.train --manifest runs/release/manifest.jsonl --output runs/release.pt --evaluate-only --split test
```

The training run used Python 3.12.16, CPU PyTorch 2.8.0, Pillow 13.0.0 and NumPy 2.3.5. Fixed seeds replay the data and training order. Numerical results can vary across platforms. The epoch history is in `data/pretraining/training.log`.

## Earlier workspace checkpoint

The earlier workspace candidate was fine-tuned from the bundled weights for 12 epochs with run seed 779241. It used 1,224 new synthetic training crops and five distinct opted-in training crops from three real works. Reviewed training examples received up to 16 augmented visits per epoch. Validation selected epoch 1 on 156 synthetic crops. The worker then reloaded that checkpoint and measured the separate test set. Real works keep their original group assignments through retraining.

| Model and split | Crops | Token edits / reference tokens | Symbol error | Exact crops |
|---|---:|---:|---:|---:|
| Earlier workspace · validation | 156 | 43 / 1032 | 4.17% | 120 / 156 |
| Earlier workspace · synthetic test | 156 | 37 / 1028 | 3.60% | 128 / 156 |
| Predecessor · reviewed test | 3 | 37 / 51 | 72.55% | 0 / 3 |
| Earlier workspace · reviewed test | 3 | 24 / 51 | 47.06% | 0 / 3 |

The reviewed test consists of 3 crops from 1 work with 51 reference tokens. Its error describes that photographed work. Broader performance on print styles, handwriting and new works remains unmeasured. Both tests measured transcription on selected staff crops. Automatic page layout has its own integration tests.

This checkpoint remains available in the Admin candidate history. To repeat its original test, run the following command.

```bash
python -m scanner.train --manifest data/candidates/admin/96288978f121444386da376990efb402/held-out.jsonl --output data/candidates/admin/96288978f121444386da376990efb402/candidate.pt --evaluate-only --split test
```

[Evaluation counts, seeds and SHA-256 hashes](evaluation.json)

## Melody reading on staves with accessory symbols

`marked-staff-melody.pt` is a warm-start of `synthetic-baseline.pt`. The adaptation mixed 128 replay melodies with 128 generated staves containing chord symbols, fermatas, time signatures and four possible clefs. It ran for three CPU epochs with a separate 64-work validation set. Validation selected epoch two. Each generated work appears in only one split. The model still outputs the parent's alphabet of pitched notes, rests in eighth, quarter and half durations, and barlines. The dedicated staff-mark reader supplies clef, meter, chord and fermata suggestions.

The integrated scan test used a further 128 generated works. With the R2 staff-mark weights, the bundled routing rule reduced token edits on 64 marked staves from 63 to 8 across 256 tokens and raised exact crops from 20 to 58. On 64 replay staves, the parent made 14 edits across 552 tokens (53 exact crops) and the routed reader made 15 edits (52 exact crops). Both read the bundled staff example exactly. These results measure synthetic crop recognition before rhythm fitting. No handwritten page was used to fit this adaptation.

From the checkout, reproduce training, raw CTC comparisons and the integrated test with the following command. The output directory holds both the generated manifest and the fitted candidate.

```bash
python -m research.adapt_melody --out data/adapt-melody
```

[Work counts, checkpoint hashes, validation history and integration scores](melody-adaptation.json)
