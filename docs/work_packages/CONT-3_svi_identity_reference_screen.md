# CONT-3 screen: does the original picture as SVI's reference keep the person across a continuation?

Status: **run plan, written 2026-12-03. Nothing run; no harness written.** The owner approved planning ("Yes, plan it" /
"Go ahead and plan", relayed). Running it needs the owner's own approval in the running session (section 7).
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

### 3.1 For the screen: harness only, no `src/` change

`tools/qualification/cont3_svi_ref/`, committed on its own branch so the approval can name a SHA. It reuses the shapes of
the CONT-CHECK and VID-190 harnesses: production builders, `build_sequence_njr`, `JobService.submit_njrs`, a private
SQLite queue and output root under `%USERPROFILE%\qual\cont3\`, `PipelineRunner.run_njr`, the operator's Comfy settings
read only.

| Piece | Does | About |
|---|---|---|
| `plan.py` | the frozen plan block (section 7), its digest, source crops, refusal on any digest mismatch | 120 lines |
| `run.py` | parents, hand-off choice with `src.video.handoff_frame.choose(..., "sharpest")`, the three arms, resource peaks | 220 lines |
| `sittings.py` | rating clips from segment frames, randomised keys, registration | 150 lines |
| `run_with_app_closed.ps1` | graceful close with an empty queue, run, restart; never kills | 70 lines |
| offline test | with a fake ComfyUI: B's dispatched segments 1 and 2 load the original picture as `ref_pad_image` and the hand-off frame as the start image | 80 lines |

About **550 to 650 lines**, none in `src/`. The offline test must pass before the approval question is asked.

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

**Known risk:** in SVI-TEST all three SVI clips showed a see-through copy of the subject near the source pose, and SVI
ranked last overall, although first on "same person" twice (once, the owner noted, because it did not do the motion).
SVI-TEST's untested hypothesis is that the reference pad bleeds through when the subject moves far from its pose. B's
reference is further from the hand-off pose than SVI's usual one, so more ghosting is a live risk (an inference). G1,
G3 and G5 are there so a clip that keeps the person by ghosting or by not moving does not pass.

## 7. Approval

Before asking, the running session: writes the harness, passes its offline test, checks the SVI adapter files and hashes
through readiness (no probe of a running ComfyUI), crops and opens the eight sources, and compiles the eight parent jobs
without queueing them. Then it asks the owner **in that session**, in one question that states: the harness commit SHA,
the plan digest below, the source list, "StableNew will be closed for about 3 to 3.5 hours", and this command:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File $env:USERPROFILE\qual\cont3\run_with_app_closed.ps1 -PlanDigest 161f873a798cb4d919f9ee32bc387f0f773dfc57e41788a40a027518539de719
```

The script is copied there unchanged from the harness commit. An approval relayed from another session does not count. A changed source, prompt, seed, workflow, rule or digest needs a
new approval.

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
