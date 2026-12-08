# ADETAILER-STUDY: how strong should a face or hand fix be? (design)

Status: open

Status: design only. No code, no GPU, no app or backend run. The owner accepted the decisions in section 9 on
2026-11-30. That does not authorize a GPU run: each run still needs its exact plan authorized.
Date: 2026-11-30. Base: `main` at `02288af9` (after the re-work settings fix, PR #636).
Execution class of the work it proposes: Architectural (a new Learning study type and a new preset record).
Model recommendation: per package in section 8. This document: Claude Code, Sonnet 5.5.
Controller Surface Assessment: this document changes no code. No package may add to `LearningController` or
`AppController` beyond a thin dispatch; the work lives in `src/learning/`, `src/generation_profiles/` and
`src/app/phone_control/`.
Token-Efficient Validation Plan: documentation checks only here; per package, section 8.

Owner's request (2026-11-30): learn what denoise, steps and CFG each model needs to fix face problems, so that later
there can be evidence-backed **minor** and **major** fixes for faces and hands.

## 0. Summary

- Study **per checkpoint family**, one setting at a time: denoise first, then steps, CFG only if needed.
- The owner judges each fixed picture against its original with two taps: *did it fix it* and *is it still the same
  picture*. "Too weak" and "destructive" are defined from those two answers.
- Sources: the owner's own flawed pictures (already tagged in Review) plus a generated set to fill the gaps.
- Results are controlled Learning evidence in the existing experiment store and records file, under their own record
  kind, so the generic recommendation engine never blends minor with major.
- A rule turns the counts into proposed **minor** and **major** presets. The owner accepts them (with Undo), and the
  phone's Fix sheet then offers *Card / Minor / Major*.
- First package: a face-only pilot on one SDXL checkpoint, about **30 minutes of GPU time** (plan for an hour).
- **Z-Image cannot take part yet:** the code refuses ADetailer on an existing Z-Image picture (section 1.2).

## 1. What is true today

### 1.1 Facts this design relies on (read in the code, not run)

| Fact | Where |
|---|---|
| ADetailer has a face pass and a hand pass, each with its own detector, confidence, padding, denoise, steps, CFG and sampler | `src/pipeline/executor.py` (`run_adetailer`) |
| Newly compiled jobs run `localized_only`: only detected regions are redrawn; a result that differs outside them is refused, so "change outside the mask" is zero by construction | `src/pipeline/adetailer_localized.py` (`verify_and_composite`) |
| The stage manifest records mask count, mask pixels and boxes, changed pixels and the output pixel hash. No detector confidence is exposed | same; `src/pipeline/adetailer_contract.py` |
| Learning already supports an `adetailer` stage experiment: one source picture, one variable (Denoise, Steps, CFG, Sampler, ...) | `src/learning/stage_capabilities.py`, `ordinary_njr.py` |
| An ADetailer job gets a fixed seed only if its record or config carries one. Learning's frozen seed policy writes it into `txt2img.seed`, which the runner reads; a plain re-work runs with a random seed | `src/learning/experiment_freeze.py`, `src/pipeline/pipeline_runner.py` (`_execute_image_backend`) |
| `images_per_value` > 1 repeats the same source and seed, so it is expected to add no information | `ordinary_njr._materialize_reprocess` |
| Phone Fix face / Fix hands compile the Review re-work and accept changed Denoise, CFG, Steps and Confidence per pass | `src/app/review_gateway_settings.py` |
| Learning's phone tests vary txt2img settings only; ADetailer cannot be tested from the phone | `src/learning/phone_experiment.py` |
| The phone rating sitting takes 1 to 60 items, a reference picture per item and several choice criteria | `src/video/video_eval_rating_task.py` |
| The `learning_rating` adapter takes one Overall score per picture and one experiment per sitting | `src/learning/learning_rating.py` |
| A defect vocabulary already exists: category (Face, Hands, Anatomy, ...), severity `minor` / `major`, saved per picture digest as `review_inspection` records that are never engine evidence. The live data holds none yet | `src/review/findings.py`, `review_evidence.py`; `LEARNING.md` section 3.6 |

### 1.2 Z-Image: a constraint, and a correction

`validate_zimage_njr` refuses input images, and `zimage_chain_allowed` admits only txt2img, or txt2img followed by
ADetailer (`src/image_backends/forge_zimage_profile.py`; `MODEL_PROFILES.md`: "Z-Image has no reprocess mode"). So by
the code, a Review or phone fix on an existing Z-Image picture is refused. The LIMITS-AUDIT counts 201 such refusals
(row Z3). The earlier ADetailer findings say re-works on Z-Image take the card's denoise; that was not seen in a run
and the code disagrees. The Z-Image arm therefore waits for LIMITS-AUDIT package 3 (OD-A8).

Z-Image also fixes steps 9, CFG 1, Euler / Beta and no negative prompt (owner rule, 2026-11-29), so **denoise is its
only study variable**. The ADetailer pass runs at Forge's default shift (3.5), not the txt2img 9.0 (row Z5).

### 1.3 Owner usage (read-only counts from the live data, 2026-11-30)

- Most used checkpoints are SDXL realistic or general. A Pony checkpoint is second by job count (about 5,600 completed
  jobs) and an Illustrious one is also used (about 500), so **both families are in scope**.
- ADetailer is on in nearly every pack job, so these values touch almost every picture.
- Images whose latest decision carries a flaw tag (desktop and phone tags together): **183** of 1,806 decided; anatomy
  142, face 29, eyes 17, hands 9. By model: 91 Z-Image (mostly anatomy; face 10, hands 2), 71 other SDXL (anatomy 38,
  face 19, eyes 17, hands 7), 21 with no known model; none matched to Pony or Illustrious by file name. A tag does not
  say minor or major. **Not enough on their own**, especially for hands.
- Median queue run time since 2026-11-20 (p90 in brackets), including overhead:

| Chain | Seconds |
|---|---|
| SDXL ADetailer-only re-work (30 jobs) | 12 (26) |
| SDXL txt2img (about 5,000) | 10.5 (15) |
| Pony or Illustrious txt2img | 8 (12) |
| SDXL txt2img + ADetailer (524) | 23 (32) |
| Z-Image txt2img (271) | 19 (23) |
| Z-Image txt2img + ADetailer (39) | 60 (106) |

The figure of about 9 s per image at 1024 is a best case; budgets below use the queue figures.

### 1.4 Starting values (judgement, not evidence)

| | Face | Hands |
|---|---|---|
| SDXL packs found too weak | 0.32 denoise x 14 steps (about 4 sampling steps) | 0.25 x 12 |
| Recommended on 2026-11-30 for SDXL | 0.4, 28 steps | 0.35 to 0.4, 28 steps |
| Found destructive on Z-Image | 0.4 | 0.6 |
| Recommended on 2026-11-30 for Z-Image | 0.2 | off |
| **Owner decision 2026-12-05 for Z-Image** | **0.5** | **0.5** |

**Decision (owner, 2026-12-05, "Z-image fix at .5").** The Z-Image Turbo re-work default (Review and phone "fix
face / hands / both", the ADetailer pass on an existing picture) is now 0.5 for the face and the hands, up from 0.2
(`ZIMAGE_REWORK_ADETAILER_DENOISE`, `src/image_backends/forge_zimage_profile.py`). The 0.4 the card holds is the SDXL
value; the Z-Image value was 0.2. It is a default only: a strength the source picture recorded or a request names
(the phone's Denoise control) still wins, and a stored job keeps the strength it was compiled with, so no profile
version changed. This is the value chosen by the owner, not a study result: the table above records that 0.4 on the face was
found destructive on Z-Image, and the 0.5 hand-only run that completed 24 of 24 had no verdict recorded. The ADS study is
the place to confirm or lower it.

A Z-Image hand-only run at 0.5 completed 24 of 24 with nothing changed outside the masks. Its sitting
`zimage-hands-ad` shows `done` on the PC, but no result is recorded in the repository. Read it before choosing the
Z-Image grid.

## 2. Questions

For each family (SDXL realistic, Pony, Illustrious, Z-Image Turbo), region (face, hand) and severity (minor, major):

1. What is the weakest setting that fixes the problem?
2. What is the strongest setting that keeps identity, pose and composition?
3. Do more sampling steps help at that denoise, or only cost time?
4. Does CFG matter enough to belong in a preset? (SDXL-class only.)
5. Is there a problem no strength fixes? That is a useful answer: it should be regenerated or mask-edited.

Per picture, from the owner's two answers (section 5):

- **Too weak:** the problem is not fixed or only partly fixed, and the picture is still the same.
- **Good:** fixed, and still the same or only slightly changed.
- **Destructive:** worse, or no longer the same person, pose or picture.

Out of scope for now: prompt wording for the fix, detector choice, mask settings, upscaled sources, two-pass fixes,
video.

## 3. What is wrong with the picture (taxonomy)

| Region | Minor | Major |
|---|---|---|
| Face | eyes (shape, catchlights, mismatch), skin or soft detail, small asymmetry, soft mouth or teeth | malformed or melted face, missing or doubled features, broken geometry |
| Hand | blur or soft detail, finger count off by one | malformed hand: fused, extra or missing parts beyond one finger |

Severity describes the picture; *minor* and *major* presets describe the strength that works. A finger count off by one
may well need the major strength, so the specific problem is recorded as an optional sub-type and reported separately.

**Classifying on the phone.** One sitting of kind `scores`, one picture per item, two required choices and one
optional one:

- Face: *Fine / Minor / Major / Can't tell*
- Hands: *Fine / Minor / Major / Not visible*
- Main problem (optional): *Eyes / Skin or blur / Asymmetry / Malformed face / Finger count / Malformed hand / Other*

It uses the existing `answer_file` adapter and needs no gateway change. Pictures already tagged *face*, *eyes* or
*hands* in Review are pre-filled into the candidate list but still need the severity tap.

**Reuse the existing vocabulary.** Face and Hands are the existing finding categories (eyes count as Face) and minor /
major the existing severity values. From ADS-2, a *Minor* or *Major* answer is also saved as a `review_inspection`
record through the existing writer. Two limits: a picture that already has an inspection is skipped, not replaced;
and *Fine* writes nothing, because "no defect seen" would claim more than two questions asked. The sub-type has no
field there and stays in the study's frozen record.

## 4. Test pictures

| Source | For | Against |
|---|---|---|
| The owner's real flawed pictures | The flaws that matter, on the owner's models and prompts | Few are tagged for face or hands (hands: 9), none yet by severity; the output library is private; many already had ADetailer applied |
| Generated base sets with fixed seeds | Controlled, safe for work, any number, reproducible | Flaw mix may differ from production; costs a classification sitting |

**Decided: both (OD-A2).**

- The owner's pictures are selected by **metadata only** (reason tags, job, model). No agent or session opens or views
  them; the PC copies them into a sitting that only the owner sees. Nothing about their content enters the repository.
  This keeps the rule against browsing the output library for test sources: the reason for the rule is agents viewing
  it.
- Use the picture **before** ADetailer (the txt2img stage output) where the job kept it. Skip upscaled versions.
- The original is never rewritten, moved or decided by the study.
- Generated sets use safe-for-work prompts that produce small faces and visible hands (full and three-quarter body),
  with ADetailer off. How often these yield flaws is not measured; generate in batches of 80, at most 160 per family.
- Each source records its face or hand mask size from the first fix job. Small and large regions may behave
  differently, so the report splits them when there are enough.

## 5. Experiment design

### 5.1 Held fixed

Checkpoint and VAE; sampler and scheduler (the checkpoint's recipe); one seed per source; the ADetailer prompt and
negative (the source picture's own, as a re-work does today); detector `face_yolov8n.pt` or `hand_yolov8n.pt`;
confidence 0.3; dilate 4; mask blur 4; only masked on; padding 32; use inpaint width and height off; one pass only
(face or hands, never both in one job). Hands also use a maximum mask ratio of 0.2 against the oversized false boxes
seen on 2026-11-30 (judgement; recorded with the study).

Because detection depends only on the source and these values, the masks must be identical across a source's arms.
A source with no mask, or differing masks, is reported and left out of the counts.

### 5.2 Grid, in stages (not a full factorial)

Sampling steps actually run are about `int(denoise x steps)` (computed from Forge source in the findings, not
measured; the pilot checks it). So denoise sets how much changes, and steps mostly set how finely it is redrawn.

| Stage | Varies | SDXL-class face | SDXL-class hands | Z-Image |
|---|---|---|---|---|
| A | Denoise, steps 28, recipe CFG | minor: 0.2, 0.3, 0.4, 0.5; major: 0.35, 0.45, 0.55, 0.7 | minor: 0.25, 0.35, 0.45, 0.55; major: 0.4, 0.55, 0.65, 0.75 | 0.15, 0.25, 0.35, 0.5 (1 to 4 sampling steps), at 9 steps |
| B | Steps at the best denoise | 20, 40 (28 from A) | 20, 40 | locked |
| C (only if A and B leave doubt) | CFG | recipe CFG -1.5 and +1.5 | same | locked |
| Confirm | proposed preset against today's card value, on sources not used in A or B | 2 arms | 2 arms | 2 arms |

The pilot uses one wider face list for both severities (0.2, 0.35, 0.5, 0.65; 5 to 18 sampling steps) to find where
the boundaries are before the lists above are fixed.

Two arms of a source with the same output pixel hash are one arm: show it once.

### 5.3 Repeats

Sources are the repeats: one seed each, several sources per cell. The pilot also measures seed luck (4 sources, one
arm, a second seed) and determinism (2 arms run twice). If a second seed changes the verdict on more than one of four,
later runs use two seeds per source.

Minimum per cell (family x region x severity): 6 sources to report, **8 to propose a preset**.

### 5.4 The sitting

One item = one fixed picture, with its original as the reference picture. Two required choices:

1. *Did it fix the problem?* Fixed / Partly / Not fixed / Made it worse
2. *Same person, pose and picture?* Yes / Slightly changed / No

Order is shuffled across sources and strengths; the strength, steps and checkpoint stay on the PC. At most **16
pictures per sitting** (the owner's 2026-11-30 answer on rating), several sittings per run. Blinding is partial: a
strong redraw can be recognised.

This is judged against the original rather than as strength-against-strength pairs: it answers "too weak or
destructive" directly, and needs one look per picture instead of one per pair. Pairs are used only if two strengths tie
in the confirm stage.

### 5.5 Time budget

Pilot (one SDXL checkpoint, faces only):

| Step | Jobs | Median | At p90 |
|---|---|---|---|
| Generated base set (txt2img) | 80 | 14 min | 20 min |
| Stage A: 12 sources (6 minor, 6 major) x 4 denoise | 48 | 10 min | 21 min |
| Seed and determinism checks | 6 | 1 min | 3 min |
| Stage B: 12 sources x 2 step values | 24 | 5 min | 11 min |
| **Total** | **158** | **about 30 to 35 min** | **about 55 min** |

The pilot is two GPU runs with sittings between them: base set, then Stage A with the checks, then Stage B. Owner
time: classify 80 pictures (5 sittings), then judge about 76 fixed pictures (5 sittings). Time per picture is not
measured; the pilot records it.

Full study, per SDXL-class family (face and hands, about 10 sources per cell, 40 sources): base set up to 28 min, Stage A
160 jobs 32 min, Stage B 80 jobs 16 min, confirm 80 jobs 16 min: **about 1.5 h median, 3 h at p90**. Three SDXL-class
families: 4.5 h median, so one or two nights. Z-Image once ADetailer works on existing pictures: not estimated (no
measurement of that chain). Through today's txt2img + ADetailer route it would be about 4 h median, which is why it is
not recommended.

Owner time is the real limit: up to about 320 judged pictures per family (20 sittings). Two things reduce it: Stage B
runs only for cells where Stage A found a good strength, and an arm that is destructive on the first 4 sources of a
minor cell is dropped.

GPU runs need the owner's authorization of the exact plan; they record peak VRAM, lowest free RAM and wall time and
stop only on a real failure.

## 6. Evidence, presets and the phone

### 6.1 A Learning study type, not a second store

`study_type = "fix_strength"`, built like the Two-Axis Grid: frozen cells (source x one setting), the common seed per
source, one Preview, one atomic admission through `JobService.submit_njrs`, jobs compiled by `ReprocessJobBuilder`.
It lives in the Experiment Library; verdicts go to `learning_records.jsonl` through the existing writer, under record
kind `learning_fix_strength_rating`.

Why not the existing one-source `adetailer` experiments: a study would be dozens of experiments, a sitting can serve
only one, and their ratings would be ordinary controlled rows that the recommendation engine pools across minor and
major faults into one "best denoise" it could Apply. The new kind is excluded from the engine, like grid ratings (OD-A4).

Each row holds: study id, family, checkpoint identity, region, severity, sub-type, source digest, the full pass
settings, the one varied value, the two raw answers, mask size, changed pixels, output pixel hash, job id and artifact
digest. No 1 to 5 score is invented from the answers.

A rating sitting adapter `fix_strength` maps items to cells and writes all or nothing, with the same changed-bytes and
already-rated refusals as `learning_rating`.

Before admitting, Preview asserts per record: `localized_only` (`IMAGE_PIPELINE.md` section 6 says frozen Learning
drafts run the legacy whole-image request; the re-work compile used for this stage appears not to, so check it), the
frozen seed in the request, and only the varied value differing between a source's arms.

Observational data (which stage version the owner kept, ADetailer before/after outcome, flaw tags) may suggest what to
test. It never sets a preset.

### 6.2 From counts to a preset

For each family x region x severity with n of at least 8:

1. A strength is **acceptable** if at most 1 in 8 is destructive and at least 5 in 8 are good.
2. The preset is the **weakest acceptable** strength whose good count is within one picture of the best acceptable one.
3. No acceptable strength: **no preset**, shown as "no strength fixed this reliably".
4. Confirm on held-out sources: the proposal must do at least as well as today's card value.

This is a decision rule with its counts always shown, not a statistical claim. If minor and major land on the same
values, one preset is offered.

**Scope (OD-A5).** Evidence belongs to the checkpoint it was measured on. A family preset (for example "SDXL
realistic") needs a short confirm on a second checkpoint of that family (4 cells x 8 sources, about 13 minutes) and
says "measured on X, checked on Y". The owner confirms each checkpoint's family; the app suggests it from the existing
triage hints. Lookup: exact checkpoint, then family, then none.

### 6.3 Where a preset lives and how it is accepted

- A new immutable, versioned **fix preset** record beside image and clip recipes in the generation-profile store
  (`profiles/fix/<family>/<region>-<severity>/rNNNN.json`), written only through a narrow publish method (OD-A6). It
  holds the whole pass block and the evidence digest.
- The Learning digest gains a `fix_preset` card. Accept and Undo follow LEARN-LOOP: one decision row in the records
  file, shown in "What changed", on desktop and phone.
- A preset never edits a PromptPack, the stage card, a stored job or a model's favourite recipe (OD-A10).
- Today's judgement values are not seeded as presets: a preset without evidence would look like one with it.
- After use, the journal shows how often the fixed version was kept over the original (existing stage picks),
  labelled observational.

### 6.4 The phone's Fix face and Fix hands

- The Fix sheet gains one thin chip row, **Card / Minor / Major**, shown only when a preset exists for the picture's
  family and region. Fix both has one row per region (two thin rows, never over the picture).
- A chip fills the existing rework settings; the PC resolves it at prepare. The summary shows
  "Denoise 0.4 → 0.25 (Minor, measured on N pictures)". Job provenance records the preset revision.
- **Card** stays preselected, so nothing changes until the owner taps (OD-A7). A Review flaw tag may highlight a
  suggestion but never picks it.
- No preset for the family: the sheet is exactly as today. Nothing is refused (warn, don't block).
- Z-Image shows no chips until its re-works are supported.
- Desktop Review gets the same choice in a later package.

## 7. Mechanical measures

| Measure | Cost | Verdict |
|---|---|---|
| Change outside the mask | none | **Do not build.** Already enforced and recorded for localized jobs |
| Output pixel hash and changed pixels | none (recorded) | **Use:** drop identical arms, detect a pass that did nothing |
| Mean change inside the redrawn area | small CPU (compare two files) | **Worth it:** shows that strength rises as expected and spots a dud grid. Never decides a verdict |
| Mask size and "no detection" | none (recorded) | **Use:** exclude, and split small from large regions |
| Face still detected after the fix (bundled YuNet, CPU) | small | **Optional:** a lost face is a strong destructive flag. Its confidence is not a quality score |
| Face identity similarity | needs a new model | **Not now (OD-A9).** No face-recognition weights were found in the usual local folders; `insightface` is only a package in the Forge environment. Downloading one needs approval and a licence check. The owner's "same person" answer covers it |
| Detector confidence after the fix | ADetailer exposes none | **No:** a smooth wrong face can score high, and there is no local hand detector outside Forge |

## 8. Packages

Each is one PR in a fresh session. Tests are hermetic (fake backend, temporary stores, fake gateway). GPU steps are
separate, authorized runs. Usage figures are expectations, to be checked against the measured line.

| Package | Scope | Acceptance tests | Claude Code / Codex; expected usage |
|---|---|---|---|
| **ADS-1 Pilot (face, one SDXL checkpoint)** | An operator-only harness under `tools/qualification/`: base-set manifest, classification sitting, Stage A and B jobs through the canonical path (never a direct backend call), verdict sittings through `answer_file`, a counts report. Writes no Learning evidence and no preset | arms of a source differ only in the varied value; same seed and mask settings; every record is `localized_only`; identical outputs are merged; sitting specs validate and carry no strength, model or path; report counts from fixed answers; `learning_records.jsonl` untouched | Sonnet 5.5 High / GPT-6.1 Sol High; about 6M cache-read, 60k output |
| **ADS-2 Fix Strength study** | Study type, frozen cells, record kind, `fix_strength` sitting adapter, severity saved as inspection records, outcome with counts, LEARNING section | Preview refuses a non-fixed seed, a second varied value or a changed source; one admission of all cells; restart does not resubmit; sitting is all or nothing; engine, analytics and profile publication ignore the new kind | Opus 5.5 High, or Sonnet 5.5 XHigh / GPT-6.1 Sol XHigh; about 12M, 120k |
| **ADS-3 Presets and acceptance** | Preset records, the rule of section 6.2, digest card, Accept, Undo, journal | table-driven rule cases (n below 8, none acceptable, tie, minor equals major); observational rows never make a preset; accept then Undo restores the previous revision; failed append changes nothing | Opus 5.5 High / GPT-6.1 Sol XHigh (writes a default authority); about 9M, 90k |
| **ADS-4 Phone Minor / Major** | Chips on Fix sheets, preset resolution, provenance, gateway section; staging before production | no preset leaves the request byte-identical; chip fills the declared settings and the summary shows each change; a waiting (PC away) request resolves at compile; phone layout height check | Sonnet 5.5 High / GPT-6.1 Sol High; about 8M, 80k |
| **ADS-5 SDXL-class study runs** | Realistic, Pony, Illustrious; face then hands; second-checkpoint confirms; results recorded and a dated results note | each run has its authorized plan; counts per cell published as aggregates only | Sonnet 5.5 Medium; mostly owner and GPU time |
| **ADS-6 Z-Image arm** | After LIMITS-AUDIT package 3: denoise sweep; settle the ADetailer shift first or hold it fixed and say so | the lock holds on every arm; only denoise varies | Sonnet 5.5 High; about 4M, 40k |

Order: ADS-1 → (go or no-go) → ADS-2 → ADS-3 → ADS-5 face → ADS-4 → ADS-5 hands → ADS-6. ADS-4 may be built as
soon as ADS-3 is merged; it shows nothing until a preset is accepted.

**Pilot go or no-go.** Go if: Stage A shows both too-weak and destructive pictures (the grid brackets the boundary);
at least one strength is acceptable for minor faces; verdicts survive a second seed in at least 3 of 4; and the owner
finds the sittings tolerable. Otherwise change the grid, the question wording or the size before building ADS-2.

## 9. Decisions

The owner accepted every recommendation below on 2026-11-30, including the new preset record and one-tap accept for
it (OD-A6). A package that finds a reason to change one asks again.

| ID | Decision | Accepted |
|---|---|---|
| OD-A1 | Which checkpoint and region for the pilot? | PerfectDeliberate, faces: it is where the weak value was seen, and hands have few tagged sources |
| OD-A2 | May the study use the owner's flawed pictures? | Yes, selected by metadata only and seen only by the owner, topped up with a generated safe-for-work set |
| OD-A3 | Judge each fix against its original (two taps) or compare strengths in pairs? | Against the original; pairs only to break a tie |
| OD-A4 | Own record kind that never feeds the generic recommendation engine? | Yes |
| OD-A5 | Preset per checkpoint or per family? | Per family, after a confirm on a second checkpoint; an exact-checkpoint preset wins |
| OD-A6 | A new preset record in the generation-profile store, accepted by one tap with Undo? (This extends OD-L2 to a new kind of default) | Yes |
| OD-A7 | What is preselected on the phone's Fix sheet once presets exist? | *Card* (today's behaviour); revisit after a few weeks of use |
| OD-A8 | Z-Image: wait for ADetailer on existing pictures, or sweep through txt2img + ADetailer now? | Wait; it is also the owner-facing fix the logs ask for |
| OD-A9 | Download a face-identity model? | No for now |
| OD-A10 | May presets change pack ADetailer settings (fixes during generation)? | No. Show the minor values as a suggestion; the owner applies them to a pack |
| OD-A11 | How many pictures per sitting, and per week? | At most 16 per sitting; start with the pilot's 10 sittings and decide the rest from how they went |

## 10. Risks and limits

| Risk | Mitigation |
|---|---|
| Small samples: 8 pictures cannot separate close strengths | Counts shown, held-out confirm, "no preset" is allowed |
| Rating load stops the study | Small sittings, staged grid, dropped arms, face before hands |
| The generated flaws differ from production flaws | Mix in the owner's pictures; report the two sources separately |
| Seed luck decides a cell | Pilot measures it; add a second seed if needed |
| Results go stale after a Forge, ADetailer or detector change | Each preset records the runtime pins; a pin change marks it "measured on an older runtime" (warn only) |
| A detector miss looks like a weak fix | No-mask results are excluded and counted separately |
| Prompt wording matters more than strength | Held constant and recorded; a later one-variable study |
| Public repository | Documents and fixtures use aggregates and generic wording; no prompts, pictures or pack names |

Not established by this design: any quality claim about any value; the actual sampling step count per denoise; that a
repeated run is pixel-identical; how often generated pictures are flawed; the owner's time per picture; whether the
Learning ADetailer path compiles `localized_only`.
