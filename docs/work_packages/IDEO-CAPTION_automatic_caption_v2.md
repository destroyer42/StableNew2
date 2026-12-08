# IDEO-CAPTION: a fuller automatic caption for plain-text Ideogram 4 prompts

Status: open

Status: **code done 2026-12-07; GPU check not run** (it needs the owner's go). Execution class: Standard.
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

Offline tests only. **Nothing shows yet that mapping 2 stops the blocked card.** The keyword rules are a first cut: they
read English words and can pick the wrong style (for example a photograph is chosen for an art style they do not list).
An authored JSON caption remains the quality path.

## GPU check plan (not run)

Run only with the owner's go for this exact plan, the StableNew app closed, and the PCIe link confirmed at x16 Gen4
(`docs/Subsystems/Runtime/DIAG-GPU-160_PCIe_Gen4_Resolution.md`).

- **Matrix:** the five LIM-IDEO part 1 sizes (1024x1024, 1216x832, 832x1216, 1344x768, 768x1344), V4_QUALITY_48,
  seed 4242, one image per run, through the canonical queue path (headless) on profile v3, with the same safe plain-text prompt LIM-IDEO
  used (take it from that run's manifests under `C:\Users\rob\qual\gpu-batch\limideo_run`). About 6 minutes a run,
  about 30 minutes in all.
- **Control:** the same five sizes on mapping 1 are already measured (all five painted the card). Do not re-run them.
- **Record per run:** from the manifest, `caption_mode` (`automatic`), `caption_mapping_version` (2), `caption_sha256`
  and the model profile (v3); and by eye, one of: **blocked card**, **card text bled into a picture**, **normal**.
- **Result:** the count of blocked cards out of 5 against 5 of 5 for mapping 1, appended here. 0 of 5 with a normal
  picture means mapping 2 clears this prompt, not that it is qualified; any card means the warning stands and a mapping
  3 is a new work package.
