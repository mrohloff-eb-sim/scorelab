# Synthetic staff baseline

`synthetic-baseline.pt` is a ScoreLab checkpoint trained from random initialization on generated single-staff melodies. It contains weights and training metadata. It uses no external scanner, model weights, user uploads or third-party score corpus.

## Training run

From the repository root, using the PyTorch environment:

```bash
# Generate 400 melodies with one clean and one simulated-camera rendering each.
python -m scanner.generate --out runs/release --pieces 400 --variants 2 --seed 23

# Fit for 40 epochs, retaining the best checkpoint by validation symbol error.
python -m scanner.train --manifest runs/release/manifest.jsonl --output runs/release.pt --epochs 40 --batch-size 16 --threads 4 --seed 17 --lr 0.001

# Score the selected checkpoint on the untouched test partition.
python -m scanner.train --manifest runs/release/manifest.jsonl --output runs/release.pt --evaluate-only --split test
```

The released run used Python 3.12.16, CPU PyTorch 2.8.0, Pillow 13.0.0 and NumPy 2.3.5. Fixed seeds reproduce sample selection. Numerical results and rendered pixels can vary between dependency versions and platforms.

## Recorded evaluation

| Measurement | Result |
|---|---:|
| Original melodies in train / validation / test | 320 / 40 / 40 |
| Staff images in train / validation / test | 640 / 80 / 80 |
| Selected epoch | 39 |
| Edit operations / reference tokens | 8 / 508 |
| Symbol error rate | 1.57% |
| Entire staff transcribed exactly | 73 / 80 (91.25%) |

The test staff crops originated from held-out melodies rendered by the same generator. The score for each variant includes written pitch and duration as one token, plus barlines. This test measures cropped-staff transcription. Staff location, handwriting, real phone photos, chords and multiple voices need independent evaluation.

[Machine-readable evaluation and hashes](evaluation.json)
