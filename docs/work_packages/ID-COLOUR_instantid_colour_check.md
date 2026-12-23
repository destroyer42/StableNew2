# ID-COLOUR: the InstantID colour GPU check

Status: open

**Status:** harness, plan, colour report and blind sitting are built and tested, and the check was run and rated on 7 December 2026
([result](#result-7-december-2026)). It belongs to CHAR-LIB ([design](CHAR-LIB_character_library_design.md), section 3.7 and 3.8). No product
default changes: the InstantID weights live only in the screen's `plan.json`, which is untouched.

**Why.** In the CL-S1 screen, arm A3 (InstantID, no OpenPose) won on identity but its pictures are over-saturated and blown out
(paired against the A0 control, same seed: Lab chroma p95 +18.3, near-white share +5.8 points, in 12 of 12), and several are
head-and-shoulders close-ups although the prompts ask for full body. The likely cause is the recipe, not the scene: InstantID's
adapter (weight 0.8) and keypoints ControlNet (weight 0.8, guidance 0 to 1) at the shared CFG 7.5. The check varies one or more of
those on four of the screen's cases and compares colour, likeness and framing against the screen's own pictures.

## Result, 7 December 2026

Added 23 December from the saved answers of sitting `idcolour-check` (four cases, one seed each) and the check's colour
report. V0 is the old recipe; V4 is CFG 4.5, adapter 0.6, keypoints 0.7 ending at 0.6.

| Variant | Natural colour: yes | Would keep | Same person | Chroma p95 within +5 of A0 |
|---|---|---|---|---|
| V0, old recipe | 0 of 4 | 2 of 4 | 4 of 4 | 1 of 4 |
| V1, CFG 4.5 alone | 3 of 4 | 4 of 4 | 4 of 4 | 2 of 4 |
| V2, adapter 0.6 alone | 0 of 4 | 1 of 4 | 4 of 4 | 0 of 4 |
| V3, keypoints end at 0.6 alone | 0 of 4 | 2 of 4 | 4 of 4 | 1 of 4 |
| V4, all three | 4 of 4 | 4 of 4 | 4 of 4 | 2 of 4 |

Framing was full body in all. By eye V4 is the best; by the colour line under [Reading the result](#reading-the-result)
it does not pass (mean change in chroma p95 +8.7). No default was changed by this record.

**Plan digest:** `902364f6c037175693c3270ba6a9bbcea2dbee92e04fb5e62dd5aa63ecbb86e9`

The check is a small plan, `tools/qualification/char_lib_cls1/plan_idcheck.json` (the block below). It names the screen's
`plan.json` as its base by digest and **expands** onto it: the recipe, checkpoint, ADetailer settings, words, seeds, references and
cases come from the screen unchanged, the variants are the screen's A3 units with the weight, guidance start and end of the variant
laid over them, and each variant may name its own `cfg_scale`. The digest is the SHA-256 of the *expanded* plan as canonical JSON
(sorted keys, `,` and `:` separators, ASCII), so it covers everything the check takes from the screen as well as the block. A
screen plan edited after the check was written refuses the check; a test keeps this block equal to the file and the digest equal to
the string above.

<!-- idcheck-plan:begin -->
```json
{
 "schema": "stablenew.char-lib-idcheck-plan.v1",
 "question": "Does a lower CFG, a lower InstantID adapter weight, a keypoints ControlNet that ends early, or the three together bring InstantID's colour back to the control's range and keep the person and the full-body framing?",
 "base": {
  "file": "plan.json",
  "digest": "c26312d17acea4b0fce65ea1a603389dbc783660590bba74f20a2e9250645ccc"
 },
 "baseline": {
  "arm": "A3",
  "control": "A0",
  "label": "V0"
 },
 "arm_order": ["V1", "V2", "V3", "V4"],
 "cells": [["dalinar", "c1"], ["dalinar", "c4"], ["dalinar", "c2"], ["jasnah", "c2"]],
 "variants": {
  "V1": {
   "label": "InstantID, CFG 4.5 alone",
   "cfg_scale": 4.5,
   "units": [
    {"weight": 0.8, "guidance_start": 0.0, "guidance_end": 1.0},
    {"weight": 0.8, "guidance_start": 0.0, "guidance_end": 1.0}
   ]
  },
  "V2": {
   "label": "InstantID, adapter weight 0.6 alone",
   "cfg_scale": 7.5,
   "units": [
    {"weight": 0.6, "guidance_start": 0.0, "guidance_end": 1.0},
    {"weight": 0.8, "guidance_start": 0.0, "guidance_end": 1.0}
   ]
  },
  "V3": {
   "label": "InstantID, keypoints ControlNet ended at 0.6 alone",
   "cfg_scale": 7.5,
   "units": [
    {"weight": 0.8, "guidance_start": 0.0, "guidance_end": 1.0},
    {"weight": 0.8, "guidance_start": 0.0, "guidance_end": 0.6}
   ]
  },
  "V4": {
   "label": "InstantID, CFG 4.5 + adapter 0.6 + keypoints 0.7 ended at 0.6",
   "cfg_scale": 4.5,
   "units": [
    {"weight": 0.6, "guidance_start": 0.0, "guidance_end": 1.0},
    {"weight": 0.7, "guidance_start": 0.0, "guidance_end": 0.6}
   ]
  }
 },
 "check": {
  "accept": {"chroma_p95_delta_max": 5.0},
  "sitting": {"shot": "full body"},
  "estimate": {"arm_minutes": [3, 4], "start_minutes": [3, 5]}
 }
}
```
<!-- idcheck-plan:end -->

| Variant | CFG | adapter weight | keypoints weight | keypoints guidance end | Isolates |
|---|---|---|---|---|---|
| V0 | 7.5 | 0.8 | 0.8 | 1.0 | the screen's own A3 pictures, reused (not regenerated) |
| V1 | 4.5 | 0.8 | 0.8 | 1.0 | CFG alone |
| V2 | 7.5 | 0.6 | 0.8 | 1.0 | adapter weight alone (the upstream first remedy) |
| V3 | 7.5 | 0.8 | 0.8 | 0.6 | keypoints ended early alone |
| V4 | 4.5 | 0.6 | 0.7 | 0.6 | the combined proposal |

**Cases (16 new pictures):** dalinar c1 and c4 (the flagged pair), dalinar c2 (not flagged) and jasnah c2 (the largest chroma jump of
the other characters), each with the screen's own seed for that case, so every variant is paired with V0 and with the A0 control.
V1 to V4 run as four arms of four pictures. They share the backend kind and model, so they run on one managed-Forge start unless
a picture fails (CHAR-LIB section 3.8). The estimate of 24 to 36 minutes was made for four starts; the pictures themselves are
about 12 to 16 minutes.

## Harness changes (no product behaviour)

- **Per-arm CFG.** An arm of a plan may carry its own `cfg_scale`; without one, the recipe's value is used. `compile.py` reads it in
  the pack's preset and in the record check (`plan.cfg_scale_of`). Plans that name no override compile exactly as before: the
  screen's pack documents are byte-identical and its intent digests carry no new keys (a test pins both; a dry run before and after
  gave the same compiled intent digest `3b3307cda06f1e2ed468cba4359ea9b262d64ac989c1446ff2de4622b5350d77`). When an arm names its
  own CFG, or the plan is a check plan, the compiled intent also carries the CFG and each unit's guidance window, so the intent
  digest covers what a variant changes.
- **`--plan FILE`** selects a plan (default: the screen's). A bare name is looked up beside `__main__.py`.
- **`--screen-dir DIR`** is the screen's run folder (default `%USERPROFILE%\qual\char_lib_cls1\run`), read-only: V0 is its A3 pictures
  and the control its A0 pictures (read through the same retry-aware reader the screen uses). It must hold a `screen.json` of the
  screen plan the check was written against, and all eight baseline pictures.
- The check's folder defaults to `%USERPROFILE%\qual\char_lib_cls1\idcheck` (the screen's `run` folder is never written). The run
  refuses a folder that is not empty and refuses to start if the baseline pictures are not all in the screen's folder.

## Commands

From a checkout that has the plan (the harness reads the repo's `plan.json` and `plan_idcheck.json`), with the StableNew venv:

| Step | Command |
|---|---|
| Print and compile (no GPU) | `python -m tools.qualification.char_lib_cls1 --plan plan_idcheck.json --dry-run --plan-digest 902364f6c037175693c3270ba6a9bbcea2dbee92e04fb5e62dd5aa63ecbb86e9 [--workdir DIR] [--screen-dir DIR] [--check-files]` |
| Run (GPU; app closed) | `python -m tools.qualification.char_lib_cls1 --plan plan_idcheck.json --run --plan-digest 902364f6c037175693c3270ba6a9bbcea2dbee92e04fb5e62dd5aa63ecbb86e9 [--intent-digest I] [--workdir DIR] [--screen-dir DIR]` |
| Run again what did not complete | `... --plan plan_idcheck.json --retry-missing --plan-digest D --workdir DIR` (each arm's missing pictures in a new `arms/<arm>/retry-<n>` folder, as for the screen) |
| Colour report | `... --plan plan_idcheck.json --report --workdir DIR [--screen-dir DIR]` |
| Blind sitting | `... --plan plan_idcheck.json --build-sittings --workdir DIR [--screen-dir DIR] [--register [--rating-folder F]]` (or register later: `python -m tools.review_gateway_rating register <rating_set.json>`) |
| Unblind the answers | `... --plan plan_idcheck.json --verdict --workdir DIR` |

`--run` has the screen's safeguards: it refuses any digest but the plan's, refuses while StableNew (port 47631) or anything on the
managed Forge's endpoint is up, compiles every variant first (a job that does not compile to the plan stops the run), and runs the
variants one after another through the same queue and runner, with the same preflight and stop rules (a runtime that will not start,
a lost device or an ambiguous dispatch stops the later variants). Nothing is closed, killed or restarted by the harness.

**Driver (outside the repo):** `C:\Users\rob\qual\char_lib_cls1\run_idcheck.ps1` waits until no other qualification harness is running
and the StableNew queue is empty, closes the app gracefully (never kills it), runs the check with the plan digest above, relaunches
the app and exits with the harness's code. It defaults to the digest above and to a checkout that has the plan (`-WorkTree`; use
the main checkout once this has merged). It does not run until the owner starts it.

## The colour report

`--report` measures every picture with the measures of the 2026-12-07 colour investigation (checked against its figures on the
screen's own pictures) and prints a table per picture with its change against the A0 control of the same character and case:

| Column | Meaning |
|---|---|
| Lab chroma p95 | 95th percentile of CIE Lab chroma (D65, sRGB) over all pixels |
| share >=0.99 | pixels with any channel at or above 0.99 (near-white, blown) |
| share <=0.01 | pixels with any channel at or below 0.01 (a crushed channel) |
| luma std | standard deviation of Rec.709 luma (contrast) |
| mean HSV sat | mean HSV saturation |

It then gives each variant's mean change and how many of its pictures are within the line **change in chroma p95 of at most +5**
(the investigation's acceptance line; the clipped-share change should also be near A0's, for reference A2 was +0.033 and A3 +0.058
in the screen). It writes `colour_report.md` and `colour_report.json` into the check's folder. A half-finished check can be
reported (missing pictures are listed); a missing baseline cannot.

## The blind sitting

One review-gateway task, `idcolour-check`, in the existing `scores` format with an `answer_file` result: **four items, one per
case**, each showing the reference picture and **five pictures** (V0 to V4) under the neutral names "Picture 1" to "Picture 5" in an
order shuffled per case (a digest of the case and the variant, so it is repeatable). Result pictures are re-saved from their pixels,
so no generation metadata reaches the phone, and the phone's text states only the shot asked for (full body) and the setting. Four
questions per picture:

| Question | Answers |
|---|---|
| Same person as the reference | Yes / Partly / No |
| Natural colour | Yes / A bit off / Clearly off |
| Framing matches the shot asked for (full body asked, close-up given) | Yes / No |
| Would keep for the library | Yes / No |

The key (which picture is which variant and its job id) is `sittings/idcolour-check.key.json` beside the served folder, on this PC
only. The sitting is built on demand, needs every picture (V0 and V1 to V4, all four cases) and refuses a folder or key that exists.
`--verdict` unblinds the answers per variant.

## Reading the result

Accept a variant only if its colour returns to about the A0/A2 range (change in chroma p95 under +5, clipped shares near A0), the
face still reads as the same person in the four cases and the framing is full body. If one passes, run the winner on the other
characters' c1 and c4 (4 more pictures) and then set it as the InstantID recipe for CHAR-LIB; that is a new approval and a product
decision, not part of this check. A result that no variant passes keeps InstantID as a close-up tool (a known risk of the design)
and reopens the question of a pose-held arm. This is four cases with one seed each, a look at what moves the colour, not a
significance test.
