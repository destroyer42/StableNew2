# CONT-3 screen: does the original picture as SVI's reference keep the person across a continuation?

Status: open

Status: **run and rated; result in [section 8](#8-result-2026-12-06) (2026-12-06): neither arm is shippable.** Written
2026-12-03 as a run plan; harness built 2026-12-05 (section 3.1). The owner approved planning ("Yes, plan it" / "Go ahead and
plan", relayed). Sections 1 to 7a are the plan as written before the run.
Execution class: Standard (a qualification-only harness). Model recommendation: Claude Code Sonnet 5.5 High; Codex GPT-6.1
Sol High.

Follows [CONT-1](CONT-1_continue_keeps_identity.md) (its *Check* showed no difference from keeping the scene prompt) and
[SVI-TEST](SVI-TEST_long_clip_head_to_head.md).

## 1. Question

Does feeding SVI the **original picture** as a frozen identity reference keep the same person across a continuation better
than today's Continue, which is plain Wan2.2 A14B from the hand-off frame?

## 2. Arms

Every arm starts from the same hand-off frame, with the same prompts, seeds, size (480x832) and length (two hops of 81
frames at 16 fps), no smoothing.

| Arm | Workflow | Reference pad | Segments in one job |
|---|---|---|---|
| **A** (today) | `wan22_i2v_a14b_4step_full_picture_v1` 1.1.0 (approved; CK attention, CFG 1) | none | hop 1 from the hand-off frame; hop 2 carries the last frame |
| **B** (candidate) | `wan22_i2v_a14b_svi` 1.0.0 (experimental; SVI 2.0 LoRAs, CFG 1.5) | **original picture** | throwaway 17 frames from the original; hop 1 from the hand-off frame (`provided` anchor); hop 2 carries |
| **C** (control) | same as B | the hand-off frame (SVI as it is today) | hop 1 from the hand-off frame; hop 2 carries |

- **Two hops**, so drift can show and so B's reference is tested where the carried frame has already moved.
- **C is included but rated only if B passes.** A against B mixes two changes: the SVI recipe (LoRAs, CFG 1.5, high-noise
  lightx2v 0.5, standard attention) and the reference. Without C a pass could not say whether the new reference input is
  worth building. Making C's clips in the same app-closed window costs about an hour of GPU; its pairs cost the owner
  nothing unless B passes. The owner may drop C at approval (the digest in section 7 then changes).
- The product Continue runs each hop as its own take over the parent's cut up to the hand-off frame; here each arm's two
  hops are one sequence job. In every arm the first generated frame of hop 1, which re-renders the hand-off frame, is
  left out of the rating clip.
- All arms are 480x832 because the SVI ids still offer only 480x832 and 832x480 (LIMITS-AUDIT V7, item 1). The screen
  does not wait for that item.

**Shown by offline compile on `8aaa2af7` (no queue, no backend):** arm B needs no product code. In the compiled B record
the prepared source and the plan source are the original picture, segment 1 is a `provided` anchor on the other still,
and `_sequence_ref_pad_hash` returns the original picture. `source_preparation` is not in the executor's
`ALLOWED_OVERRIDES` (`src/pipeline/video_sequence_executor.py:112`), so every segment keeps segment 0's reference.
**Not shown:** the graph dispatched for segments 1 and 2, and any physical result.

## 3. Code

### 3.1 For the screen: a harness on the existing headless runner, plus an additive suite field (built 2026-12-05)

The harness does not queue, run or compile anything itself. Each stage is one eval suite, written by the harness and run
by the existing headless runner `tools/acceptance/eval_suite_acceptance.py` (the code behind Video Workflow > Evaluate >
Queue...): production builders (`build_sequence_job` -> `build_sequence_njr`), one `JobService.submit_njrs` per stage, a
private SQLite queue and output root, `PipelineRunner.run_njr`, the runner's preflight (it refuses to start while the app or
any ComfyUI/Forge is up), telemetry table, device-loss and resource stops. There is no second queue, runner or compiler.

| Piece | Does |
|---|---|
| `tools/qualification/cont3_svi_ref/plan.json`, `plan.py` | the plan block of section 7 (a test keeps it equal to the block below), its digest, the digest without arm C, the estimate, sources resolved by SHA-256 and cropped, refusal of any crop that is not the byte-identical file the plan names |
| `stages.py` | the four stage suites built from the plan's segment table, the hand-off choice (`src.video.handoff_frame.choose(..., "sharpest")`), stage records, the stage runner call |
| `__main__.py` | `--dry-run`, `--run`, `--build-sittings`, `--verdict` (section 7a) |
| `sittings.py` | rating clips from each arm job's sequence ledger (hash-checked frames, 176 per clip, `asm-332` encode), the blind pairs sitting and the single-clip sitting in the review gateway's formats, registration |
| `verdict.py` | P1 and G1 to G5, the inconclusive rule and the B-against-C rule of section 5, applied to the owner's answer files |
| `run_screen.ps1` | the one command of section 7: refuses while the app is open, runs `--run`, optionally relaunches the app afterwards; never closes or kills anything |

Two small changes outside the harness folder, both additive:

- **Eval suite schema v3** (`stablenew.video-eval-suite.v3`, `src/video/video_eval_suite.py`, `video_eval_run.py`,
  `video_eval_authoring.py`, `src/controller/video_eval_controller.py`; about 130 lines). A case may set its own `seed`; a
  sequence segment its own `seed` and a pinned `anchor_image` + `anchor_sha256` (a `provided` anchor). The suite format had
  neither, and the plan needs hop seeds that are not "suite seed + index" and arm B's hand-off anchor. v1 and v2 files load
  unchanged and refuse these fields; the editor validates v3 but never writes it. The product (queue, NJR, executor) is not
  changed: `provided` anchors and per-segment seeds were already in the sequence plan.
- The headless runner gained `--consecutive-failure-limit` (default 2, unchanged; the screen passes 0 so "a failed job is
  recorded and the next one runs"), and `vid_cand382.pairwise.build_pairing` takes the sheet's question names.

The offline tests (`tests/tools/test_cont3_svi_ref.py`, `tests/video/test_eval_suite_v3_seeds_anchors.py`) cover the plan and
digest, the sources, every stage's suite, the dry run, the run driver, the pass rule and the sittings from a fake run folder,
and, with the fake Comfy backend the sequence tests use, **arm B's dispatched segments**: segment 0 loads the original
picture, segment 1 the hand-off frame as its start image, segment 2 the carried frame, and every segment pads
(`ref_pad_image`) with the original picture. They pass before the approval question is asked. Not shown offline: the physical
result, and the SVI graph on a real ComfyUI.

### 3.2 Product change, only if B passes (and C shows the reference matters)

The throwaway-segment trick is a screen device: it costs a wasted segment and would put 17 foreign frames in a take's
cut. A product Continue needs the reference as its own frozen input.

| Place | Change | About |
|---|---|---|
| `src/video/storyboard_requests.py:26` `ContinueRequest` | an identity reference (path and SHA-256) | 10 |
| `src/controller/continue_clip.py:208`, `:291` | find the original picture (Storyboard root image, or the root clip's prepared source) and pass it | 60 |
| `src/controller/storyboard_submission_service.py:334`, `:380` | carry it into the take's form; let a take use the SVI engine (a take inherits the root's settings today) | 60 |
| `src/video/video_workflow_njr_builder.py:553`, `:750`; `src/video/sequence_job_build.py:91` | prepare it to the target size and freeze it in the stage config | 60 |
| `src/video/workflow_catalog_wan_a14b_svi.py:291` `_REF_PAD_BINDING` | a new SVI version bound to the frozen reference, so stored jobs replay unchanged | 40 |
| `src/video/comfy_workflow_backend.py:587`, `:1820` | verify the reference's hash before upload | 20 |
| `src/app/site_phone_continue.py:230`, desktop Continue form | the choice, the experimental opt-in and what the summary says | 80 to 150 |

About **330 to 400 lines of source and 250 of tests** (estimate from reading, not from a design). The open product
decision is the engine switch inside a Storyboard; if it needs a per-take engine in the take schema, the package is
Architectural. Non-480x832 clips also need LIMITS-AUDIT item 1.

## 4. Sources

Eight non-explicit pictures: two stock test subjects and six the owner labelled `sfw`
(`%USERPROFILE%\qual\source_labels\source_labels.json`). Each was center-cropped to 480x832 and **the crops were opened
on 2026-12-03**: all clothed, one person each. The harness resolves each by SHA-256, refuses a changed file, and its
operator opens the eight crops again before asking for approval. Hashes are in the plan block.

Rejected after opening: two labelled pictures with two people or no face, and one whose fitted top showed more body detail
than a screen needs.

Per case: one **parent clip** from the original picture on arm A's workflow (81 frames), then one hand-off frame from it
by the product's default rule (sharpest of the last 8), shared by all arms. The prompts turn the person away and back, so
the face leaves and returns. No case is dropped for how its parent looks.

## 5. Blind sittings and pass rule (fixed now)

Rating clip per arm: the parent's 16 frames ending at the hand-off frame, then hop 1 without its first frame (80) and hop 2 without its repeated
carry frame (80): 176 frames, 11 s at 16 fps, no smoothing. The reference picture is the **original**. Sides are
randomised per pair; keys stay on the PC.

1. `cont3-svi-ref-pairs`, 8 pairs, A against B. Each question is A / B / Same:
   - **Which is still the same person as the picture?** (primary)
   - Better anatomy
   - More natural motion
   - **Fewer ghosts or artifacts** (see-through copies, doubling, flicker)
   - The one I would keep
2. `cont3-same-person`, 16 single clips (A and B shuffled), rated after the pairs: "By the end, is this still the person
   in the picture?" Yes / Partly / No. The pairs alone cannot say whether either arm is acceptable.

For a question, `w(X)` is the number of pairs in which X was chosen. "Same" counts for neither.

**B passes** only if every line holds:

| # | Condition |
|---|---|
| P1 | Same person: `w(B) >= 5` **and** `w(B) - w(A) >= 4` |
| G1 | Ghosts/artifacts: `w(A) - w(B) <= 1` |
| G2 | Anatomy: `w(A) - w(B) <= 2` |
| G3 | Motion: `w(A) - w(B) <= 2` |
| G4 | Keep: `w(B) >= w(A)` |
| G5 | Absolute: B has no more "No" answers than A, and at least 4 of 8 "Yes" |

- **Inconclusive:** any of: fewer than 7 complete pairs (whatever the counts); `w(B) - w(A) = 3` on same person with
  every guard holding; P1's net margin met with `w(B) < 5` and every guard holding; P1 holding and exactly one guard
  missing by exactly one answer. Nothing is re-run or extended without a new approval.
- **Not shown:** anything else. CONT-3 is then not built on this evidence.
- So one answer moving between a side and "Same", on any question, can turn a pass into "inconclusive" but never
  into "not shown".
- This is a screen on eight pictures with one seed each, not a significance test (with all eight pairs decided at random,
  P1 passes about 14% of the time) and not a qualification.

**Only if B passes:** a second pairs sitting, B against C, same questions. The separate reference is shown to matter if
same person has `w(B) - w(C) >= 3` and ghosts/artifacts has `w(C) - w(B) <= 1`. Otherwise the product question becomes
"Continue with SVI as it is", judged on A against C in a third sitting, and the reference input is not built.

## 6. Run cost

| Step | Jobs | Segments | Estimated time |
|---|---|---|---|
| Parents (A workflow) | 8 | 8 x 81 f | 20 to 28 min |
| A | 8 | 16 x 81 f | 32 to 42 min |
| B | 8 | 8 x 17 f + 16 x 81 f | 67 to 75 min |
| C | 8 | 16 x 81 f | 60 to 63 min |
| **Total** | **32** | **56** | **about 3 to 3.5 h** (about 2 to 2.5 h without C) |

Estimates scale SVI-TEST's 480x832 segment times (A14B warm 92 to 108 s, SVI warm 201 to 213 s; first segments with the
model load 145 to 258 s). The 17-frame throwaway is not measured.

Expected peaks (SVI-TEST and CONT-CHECK, same card): whole-GPU VRAM about 9,500 to 11,100 MiB of 12,282; lowest free
host RAM 5.7 GiB or more. **Peaks are recorded, never a stop.** A job fails only on a real failure: an error or out-of-memory, a crash, a
hang past 75 minutes, or output that is not the requested clip. A failed job is recorded and the next one runs; device
loss halts the run. Nothing else probes the ComfyUI while a job runs. StableNew is closed for the whole run (phone requests wait for it).

As built: the four stages are four runs of the headless runner, so ComfyUI is started and stopped four times (an
estimated 3 to 8 minutes more than the table, not measured). The runner records every failed job and dispatches the next
(`--consecutive-failure-limit 0`). The screen stops, and later stages do not run, on device loss (exit 2), a resource
refusal or a job that ran past 75 minutes (exit 5), a preflight refusal (3) or a suite that does not compile (4). A case
whose parent failed has no hand-off frame and is left out of A, B and C, which only lowers the number of pairs.

**Known risk:** in SVI-TEST all three SVI clips showed a see-through copy of the subject near the source pose, and SVI
ranked last overall, although first on "same person" twice (once, the owner noted, because it did not do the motion).
SVI-TEST's untested hypothesis is that the reference pad bleeds through when the subject moves far from its pose. B's
reference is further from the hand-off pose than SVI's usual one, so more ghosting is a live risk (an inference). G1,
G3 and G5 are there so a clip that keeps the person by ghosting or by not moving does not pass.

## 7. Approval

Before asking, the running session: has the harness at a pushed commit with its offline tests passing, checks the SVI adapter
files and hashes through readiness (no probe of a running ComfyUI), runs `--dry-run` (it resolves and crops the eight
sources and compiles all stages offline), opens the eight crops under `<workdir>\sources`, and checks that the printed
digest is the one below. Then it asks the owner **in that session**, in one question that states: the harness commit SHA,
the plan digest below, the source list, "StableNew will be closed for about 3 to 3.5 hours", and this command (run from a
checkout of that commit):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\qualification\cont3_svi_ref\run_screen.ps1 -PlanDigest 161f873a798cb4d919f9ee32bc387f0f773dfc57e41788a40a027518539de719
```

An approval relayed from another session does not count. A changed source, prompt, seed, workflow, rule or digest needs a
new approval. **Dropping arm C** is the owner's choice at approval: add `-WithoutC` and use the digest
`91119e21197e3189b96439c9acb2986994d57b29d9f7bfcfde99952b938035d6` (the plan below with arm C and the B-against-C rule
removed; about 2.0 to 2.4 h, 24 jobs).

**Plan digest:** `161f873a798cb4d919f9ee32bc387f0f773dfc57e41788a40a027518539de719`
(SHA-256 of the block below as canonical JSON: sorted keys, `,` and `:` separators, ASCII).

<!-- cont3-plan:begin -->
```json
{
 "schema": "stablenew.cont3-screen-plan.v1",
 "size": [
  480,
  832
 ],
 "fps": 16,
 "smoothing": false,
 "crop": "scale to cover 480x832 (Lanczos), center crop, PNG",
 "negative_prompt": "the workflow default (the A14B default negative)",
 "prompt_rule": "scene + space + motion",
 "motions": {
  "parent": "The person slowly turns their head to one side and then looks back at the camera.",
  "throwaway": "The person stands still.",
  "hop1": "The person turns away, takes two slow steps and shows their back.",
  "hop2": "The person turns around to face the camera again and steps closer."
 },
 "handoff": "sharpest of the parent's last 8 frames (src.video.handoff_frame), shared by every arm",
 "arms": {
  "parent": {
   "workflow": "wan22_i2v_a14b_4step_full_picture_v1@1.1.0",
   "segments": [
    [
     "parent",
     81,
     "source=crop"
    ]
   ]
  },
  "A": {
   "workflow": "wan22_i2v_a14b_4step_full_picture_v1@1.1.0",
   "segments": [
    [
     "hop1",
     81,
     "source=handoff"
    ],
    [
     "hop2",
     81,
     "carry_last_frame"
    ]
   ]
  },
  "B": {
   "workflow": "wan22_i2v_a14b_svi@1.0.0",
   "segments": [
    [
     "throwaway",
     17,
     "source=crop"
    ],
    [
     "hop1",
     81,
     "provided=handoff"
    ],
    [
     "hop2",
     81,
     "carry_last_frame"
    ]
   ]
  },
  "C": {
   "workflow": "wan22_i2v_a14b_svi@1.0.0",
   "segments": [
    [
     "hop1",
     81,
     "source=handoff"
    ],
    [
     "hop2",
     81,
     "carry_last_frame"
    ]
   ]
  }
 },
 "rating_clip": "the parent's 16 frames ending at the hand-off frame, hop1 frames 2-81, hop2 frames 2-81; 176 frames at 16 fps",
 "pass_rule": {
  "primary": "same_person: w(B) >= 5 and w(B) - w(A) >= 4",
  "guards": [
   "artifacts: w(A) - w(B) <= 1",
   "anatomy: w(A) - w(B) <= 2",
   "motion: w(A) - w(B) <= 2",
   "keep: w(B) >= w(A)",
   "absolute: no(B) <= no(A) and yes(B) >= 4"
  ],
  "inconclusive": "fewer than 7 complete pairs; or same_person net 3 with all guards; or net >= 4 with w(B) < 5 and all guards; or the primary holds and exactly one guard misses by exactly one answer",
  "b_against_c": "same_person: w(B) - w(C) >= 3 and artifacts: w(C) - w(B) <= 1"
 },
 "cases": [
  {
   "case": "subject_a",
   "basis": "stock test subject",
   "sitting": "",
   "original_sha256": "924e8e5d1d2d418f53607bc7ab2acf91825d2eef3e23feea3b4329fb3e14b8de",
   "crop_480x832_sha256": "b6143a61fdf96d6699f10d536867a9c8b4bb9c75c29cb6b5adf661b21328f98e",
   "scene": "A person with long brown hair in polished silver plate armor over a dark dress stands in a sunlit stone archway.",
   "seeds": {
    "throwaway": 3001,
    "parent": 3101,
    "hop1": 3201,
    "hop2": 3301
   }
  },
  {
   "case": "subject_b",
   "basis": "stock test subject",
   "sitting": "",
   "original_sha256": "becece1e73982e94421d5b386bb9a2bd4843e6894a2e0bc725d518527d8193b6",
   "crop_480x832_sha256": "40fee2c9ea5bb58279f8ea024ce60d4a833bf01cfaf524527ce2a50ca1dbfc59",
   "scene": "A person with long wavy light brown hair in a silver breastplate over a blue tunic stands before tall bright windows.",
   "seeds": {
    "throwaway": 3002,
    "parent": 3102,
    "hop1": 3202,
    "hop2": 3302
   }
  },
  {
   "case": "kaladin_full",
   "basis": "owner-labelled sfw",
   "sitting": "eval-sources-stormlight-2",
   "original_sha256": "7254405beeac6ce011198a3db4359aa6f17e571b27f05f60503e5611f8e8f72f",
   "crop_480x832_sha256": "c8c8da118034ec57f65fef9b56bf4413babc834016fa8d567758d1cb1a1877ba",
   "scene": "A person with long dark hair in silver armor and a blue cape holds a sword on rocks beside a cold mountain stream.",
   "seeds": {
    "throwaway": 3003,
    "parent": 3103,
    "hop1": 3203,
    "hop2": 3303
   }
  },
  {
   "case": "kaladin_half",
   "basis": "owner-labelled sfw",
   "sitting": "eval-sources-stormlight-2",
   "original_sha256": "bd13e91f1efc34d4b85fe1350de5d1cf0494282e86138f7f31947fd00a2b9be6",
   "crop_480x832_sha256": "bc2be365001a908df39b1d8e77cea7a5cb173b4d2c76ccd8a56d053d272907a6",
   "scene": "A person with wavy dark hair in a navy uniform coat with brass buttons holds a small glowing blue sphere against a dark blue backdrop.",
   "seeds": {
    "throwaway": 3004,
    "parent": 3104,
    "hop1": 3204,
    "hop2": 3304
   }
  },
  {
   "case": "jasnah_portrait",
   "basis": "owner-labelled sfw",
   "sitting": "eval-sources-stormlight-2",
   "original_sha256": "324dac29be4e5c3aa84297c07e2b26e93ade0eebdcb4d853a91579e0cf187a9e",
   "crop_480x832_sha256": "078896aa2b935775784666e7473b18aef9929737a6ab605ca7b8eac204a0757c",
   "scene": "A person with a long black braid in a purple ribbed top stands by a curtain and a rain streaked window.",
   "seeds": {
    "throwaway": 3005,
    "parent": 3105,
    "hop1": 3205,
    "hop2": 3305
   }
  },
  {
   "case": "adolin_half",
   "basis": "owner-labelled sfw",
   "sitting": "eval-sources-stormlight-2",
   "original_sha256": "0b6b89fa21426b17d76116d71b5d9dc8818fe739de34e4658196a7a87011c57d",
   "crop_480x832_sha256": "0251252b4ba1e30c168ef3f3d95e24def4e9a41b191270f79d43208a4e9d3546",
   "scene": "A person with swept blond hair in a blue uniform with gold trim stands in a warm doorway.",
   "seeds": {
    "throwaway": 3006,
    "parent": 3106,
    "hop1": 3206,
    "hop2": 3306
   }
  },
  {
   "case": "dalinar_portrait",
   "basis": "owner-labelled sfw",
   "sitting": "eval-sources-stormlight-2",
   "original_sha256": "cc1fb3ec44d259f49116fb0fd677a7a07eb39b4ca6b8ea4cea7224c6db5343b6",
   "crop_480x832_sha256": "cd8f433c3827e62abb4e9b77384bf80bf932aa7731eb183e0714ed99e304b69f",
   "scene": "A person with short grey hair and a grey beard in dark armor stands in sunlight against a stone wall.",
   "seeds": {
    "throwaway": 3007,
    "parent": 3107,
    "hop1": 3207,
    "hop2": 3307
   }
  },
  {
   "case": "staff_bearer",
   "basis": "owner-labelled sfw",
   "sitting": "eval-sources-stormlight-2",
   "original_sha256": "ff535efb01ff31c8115ac98f424b0173b04fe5ddd6006b91ae9860829fae7e05",
   "crop_480x832_sha256": "d6dc0759c62bd4c4c3de4dc5f06683c01cc961b1c5c12ee21a3f85604b51862a",
   "scene": "A person with long black hair in blue and silver armor holds a tall glowing staff under a stormy sky.",
   "seeds": {
    "throwaway": 3008,
    "parent": 3108,
    "hop1": 3208,
    "hop2": 3308
   }
  }
 ]
}
```
<!-- cont3-plan:end -->

## 7a. Running it, and what is not built

All commands are `python -m tools.qualification.cont3_svi_ref <flag>` from the checkout, with the StableNew venv's Python.

| Step | Command | Touches |
|---|---|---|
| Print the plan and compile it | `--dry-run [--plan-digest D] [--without-c]` | reads the sources (`%USERPROFILE%\qual\source_labels\source_labels.json` and `qual\overnight-20261129\inputs`, or `--label-file` / `--source-dir`; each found by SHA-256), writes crops, suites and the offline preview under `qual\cont3\dry`. No GPU, no ComfyUI, no queue. Prints the digests, the estimated GPU time and every stage's compiled jobs |
| Run | `--run --plan-digest D [--without-c] [--workdir DIR]` (or `run_screen.ps1`) | refuses any digest but the plan's own, a work folder that is not empty, and (the runner's preflight) a running app or ComfyUI. Runs stages `parent`, `A`, `B`, `C` as separate headless runs under `<workdir>\stages\<stage>`, choosing hand-off frames after the parents (`<workdir>\handoff`) |
| Build the first sittings | `--build-sittings --workdir DIR` | reads the finished run; writes rating clips (`clips`) and `sittings\first\pairs` (`cont3-svi-ref-pairs`, A against B) and `sittings\first\same_person` (`cont3-same-person`, A and B shuffled). Prints the register command; `--register` registers them (a file in the phone rating folder, `--rating-folder` to name another). Register the same-person sitting after the pairs are rated |
| Rate | the owner, on the phone | the answers go into `pairwise.csv` and `answers\cont3-same-person.json` in the sitting folders |
| Verdict | `--verdict --workdir DIR` | reads the two answered sittings and prints P1, G1 to G5 and PASS / INCONCLUSIVE / NOT SHOWN under section 5 |
| Only if B passes | `--build-sittings --workdir DIR --which bc` (else `--which ac`) | B against C, same questions (`cont3-svi-ref-b-vs-c`), or A against C (`cont3-svi-ref-a-vs-c`) |

The rating clips are encoded from the jobs' own frames, not from the assembled movie, so every arm gets the same 16-frame
lead-in and the same trims. The picture shown beside each clip is the 480x832 crop (the file the models received).
Arm ids and case ids appear only in `pairwise_key.json` and `same_person_key.json`, which stay on this PC; clip files have
neutral names. The sides of each pair are randomised from a recorded seed.

**Not built, and why:**

- **Closing and restarting the live app.** `run_screen.ps1` refuses while the app is open and can relaunch it afterwards
  (`-RestartAppFrom <checkout>`), but it does not close it: no close hook was found that this harness could call safely, and
  closing it is the owner's call (a close while a job runs re-queues the job). The runner's own preflight is the backstop.
- **A GPU run of anything.** Needs the owner's approval of section 7 in the running session. Untested on a GPU: the real
  stage runs, `collect_stage` against a real job repository (`recorded_clip_frames`, and the decode fallback when an engine
  keeps only its video), the ledger lookup in a real eval output tree, and `asm-332` encoding of 176 frames. Each is built
  on the product's own functions and tested with fakes.
- **The reference-pad claim is offline only.** The test shows what each segment's request carries, not that the SVI graph
  behaves on a real ComfyUI (the doc's "Not shown" stands).
- **Owner decisions at approval:** whether to run C (digests above), and the window (about 3 to 3.5 h, app closed).
- **The estimate** is the table of section 6 (3.0 to 3.5 h with C); ComfyUI starts four times; the 17-frame throwaway is not
  measured.
- **Crop bytes.** Each crop must equal the plan's SHA-256 byte for byte; these eight reproduce on this PC's Pillow. A Pillow
  with a different PNG encoder would refuse the run with the crop's hash, not change a source.

## 8. Result (2026-12-06)

Arms: **a** is Continue as it is today (last frame only), **b** is SVI with the original picture as its reference, **c** is SVI
as it is. Unblinded from the phone sittings.

| Sitting | Same person | Anatomy | Motion | Fewer artifacts | Keep |
|---|---|---|---|---|---|
| `cont3-svi-ref-pairs`, a vs b, 8 pairs | b 7, a 0, same 1 | a 5 | a 8 | a 8 | a 8 |
| `cont3-svi-ref-a-vs-c`, a vs c, 8 pairs | c 8, a 0 | a 6, same 2 | a 8 | a 8 | a 8 |

`cont3-same-person` (16 single clips): arm a "No" 8 of 8; arm b "Yes" 6, "Partly" 2.

- **Verdict under section 5: B against A is NOT SHOWN** (P1 and G5 hold; G1 to G4 fail). C against A shows the same pattern.
  The a-vs-c sitting was tallied by hand: `--verdict` ignores `--which ac`.
- **Means:** today's Continue lost the person in every case. SVI kept the person in every case, but the owner's notes say its
  ghosting, flicker and motion make it unusable.
- **Follows:** SVI's reference input is not built. Next candidates for identity across joins: driven clips re-anchored on the
  picture in every segment (Animate-2 native extension), and another way to anchor identity for prompt-driven Continue.
- **Shown:** this result on eight pictures, one seed each. **Not shown:** that b and c differ (they were not compared head to
  head), significance, or that SVI's problems cannot be fixed. Nothing is QUALIFIED.
