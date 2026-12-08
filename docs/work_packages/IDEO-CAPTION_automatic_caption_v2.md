# IDEO-CAPTION: a fuller automatic caption for plain-text Ideogram 4 prompts

Status: open

Status: **code done 2026-12-07; GPU check run 2026-12-08: mapping 2 does not clear the blocked card (5 of 5).**
Execution class: Standard.
Model recommendation: Claude Code Sonnet 5.5, High (Codex: the same matrix row, `docs/AI_MODEL_SELECTION.md`).
Controller Surface Assessment: no controller or coordinator code is touched.

## Problem

A plain-text prompt was wrapped into `{"high_level_description": text, "compositional_deconstruction": {"background":
"", "elements": []}}`. On the GPU (LIM-IDEO, 2026-12-05/06, and IMG-BAKEOFF stage A4) Ideogram 4 painted its grey
"blocked by safety filter" card for most such captions (all five plain-text sizes of LIM-IDEO), while full authored
JSON captions rendered pictures. IMG-BAKEOFF section 5 records card text bleeding onto LIM-IDEO's one authored picture.

## Design

- **Caption mapping 2** (`src/image_backends/ideogram4_caption.py`): the whole prompt as `high_level_description`; a
  `style_description` (an art style the text names, else a photograph, with lens and lighting from keywords); a
  background (a named colour backdrop, else a setting from keywords, else a neutral sentence); one `obj` element made of
  the prompt's leading clauses (tag boilerplate such as "best quality" skipped; at least three words, at most 240
  characters). Fixed word tables, pure and deterministic.
- **Version without a new NJR field:** profile `ideogram4_nf4_diffusers` v3 is v2 with `caption_mapping_version = 2`.
  Fresh work freezes v3. A job that names v1 or v2 keeps mapping 1, byte for byte. This includes anything that carries
  its parent's frozen profile (replay, reseed).
- **Warning** (never a block): `compile_njr` attaches the pending `image_automatic_caption` warning to a plain-text
  Ideogram record, so the existing N1 paths show it (Preview line, batch builder, phone summary) and record it on Queue.
  The Base Generation model note says the same.
- **Not changed:** authored captions, the verifier's rules, the child's checks, the envelope (sizes, steps, counts).

The IMG-BAKEOFF plan digest covers each checkpoint's profile reference, so the Ideogram change from v2 to v3 gives that
harness a new digest. Its jobs use authored captions, so what the model receives does not change.

## Limits of the evidence

**Mapping 2 did not stop the blocked card on the one prompt checked** (below). The keyword rules are a first cut: they
read English words and can pick the wrong style (for example a photograph is chosen for an art style they do not list).
An authored JSON caption remains the quality path.

## GPU check plan (run 2026-12-08: 5 of 5 blocked cards)

**Blocked cards: 5 of 5, the same as mapping 1.** The warning stands; a mapping 3 is a new work package. All five sizes
(1024x1024, 1216x832, 832x1216, 1344x768, 768x1344) painted the card: none was a normal picture or a picture with card
text bled into it. A job still reports `completed`, because the model paints the card as its picture.

LIM-IDEO part 1's safe plain-text prompt, V4_QUALITY_48, seed 4242, one image per size, headless through the canonical
queue on `9eb80b09`, app closed, PCIe x16 Gen4; about 354 s a run, VRAM peak 10.9-11.1 GB. Every manifest records
profile v3, `caption_mode` `automatic`, `caption_mapping_version` 2 and `caption_sha256` `a4ec7643...df965`. One prompt
and one seed: this says nothing about other prompts. Evidence:
`C:\Users\rob\qual\gpu-batch-1209\caption_v2\run_20261208_171418`.
