# FACE-QUALITY-CHECK: advisory face and eye quality screen

Status: open

Owner ask (19 Dec): detect coloured eye whites, face artifacts, or faces that just look bad. "I do want it."

## Step 1 (this PR): `sclera_colour`, CPU only

- `src/review/face_quality.py`: YuNet (the pinned model in `src/refinement/assets`, no download) finds faces and eye
  centres; the strips of eye white left and right of each iris are tested. A face is flagged `sclera_colour` when at
  least `SCLERA_FLAG_FRACTION` of those pixels are saturated, near the iris hue and away from the skin hue.
  Result per face: box, closed flags, numeric scores. No free text. Faces with an eye distance under 24 px come back
  `assessable=False` (not the same as clean). Red eyes share skin hue and are not caught.
- `tools/face_quality_backtest.py`: read-only; positives are current Deletes naming eyes or face (their files are read
  from the central `_archive/` when moved), negatives are current Keeps; at most 300 pictures; writes a confusion table.
- Advice only: nothing deletes, hides, moves or rates a picture.

### Backtest, 19 Dec (300 pictures; 39 positives and 236 negatives had an assessable face)

| threshold | TP | FN | FP | TN | recall | flag rate on Keeps |
|---|---|---|---|---|---|---|
| 0.15 | 12 | 27 | 18 | 218 | 31% | 7.6% |
| 0.25 | 9 | 30 | 5 | 231 | 23% | 2.1% |
| 0.35 (shipped) | 5 | 34 | 2 | 234 | 13% | 0.8% |
| 0.50 | 4 | 35 | 0 | 236 | 10% | 0.0% |

Reading: a Delete naming eyes or face is wider than coloured eye whites, so low recall is expected and does not measure
the sclera test alone. At 0.35 the screen flags under 1% of Keeps (2 of 236) and 5 of 39 of the eye/face Deletes. The
counts are small and the positives were not individually inspected, so this shows the flag is rare on kept pictures and
somewhat more frequent on eye/face Deletes, nothing more. A dedicated labelled set (owner marks coloured-sclera cases)
would be needed to state recall for that defect.

## Step 2 (not built): "artifact" and "looks bad"

Run the existing AI vision review (SMART-REVIEW-200) on face crops from the YuNet boxes, asking the existing `Face`
and `Rendering artifact` categories. It needs the GPU worker, so it goes through the same ai_look job path and
held-back rule unchanged; no new categories. Crops are cut in memory and never stored.

## Step 3 (not built): showing and hooking

- One finding shape for phone and PC: the flag word as an advice chip beside the existing AI look, same text on both,
  never changing order, visibility or rating.
- `qual/v64-char-lora/screen_clips.py` and REF-PACK-SCREEN call `assess_video_frame` / `assess_path` on the frames they
  already read and report the flag next to the face count; they never fail a clip on it.
