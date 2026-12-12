# CONT-4: a Continue that returns to the original picture

Status: open

Design only, written 2026-12-11. Nothing here is built, run or downloaded. The owner approved writing it, not the build or
a GPU run. Follows [CONT-1](CONT-1_continue_keeps_identity.md) (prompt carry) and
[CONT-3](CONT-3_svi_identity_reference_screen.md) (SVI reference), which did not fix the complaint: after one or more
Continues, the person stops looking like themselves.

Execution class of the build: Architectural (the sequence plan gains a field, and a Storyboard take may use a second engine).
Labels: **F** fact (code, file header or run record), **I** inference, **U** unknown.

## 1. Summary for the owner

**The problem.** Today a Continue sees one picture only: a frame near the end of the last clip. If the face has already
changed a little, or was turned away, the next clip guesses. In the CONT-3 test today's Continue lost the person in 8 of 8.

**The proposal.** Add one choice to the Continue sheet: **"Finish on the original picture"**. The new clip still starts
from the frame you continue from, so there is no cut, and it is also given the picture the very first clip was made from,
as the place to arrive. The person is held at both ends, and the next Continue starts again from something very close to
the original, so errors should not pile up from clip to clip.

**What you would notice.** The clip ends in the pose and framing of the original picture. That suits "turns around and
looks back"; it does not suit "walks out of the door and stays out". So it is a choice per Continue, **off** at first.

**Time.** About the same as now: 102 to 104 seconds for a 5-second clip once the engine is loaded, 146 seconds for the
first one (measured 2026-12-04). Switching between the normal engine and this one costs a reload each way.

**Not known.** Whether you will judge the person the same in the middle of the clip, whether the return looks natural or
pulled, and whether the last frame really lands on the picture. Those clips ran but you have not rated them for this.
A check of about an hour and a half of GPU time and 80 short phone answers decides it before anything is built (section 7).

**Later.** A second method, redrawing the face in the start frame from the original picture, would leave the ending free.
It needs an editing model that is being screened now (IDENT-SCREEN), so it comes second.

## 2. What exists today

- A Continue is one Storyboard take: `StoryboardSubmissionService.submit(ContinueRequest)` builds a frozen sequence plan
  and admits one NJR through `JobService.submit_njrs`. **F**
- Its only picture is the hand-off frame (default: sharpest of the last 8). The plan demands that segment 0's source is
  exactly that frame, by path and SHA-256 (`src/video/sequence_plan.py`, `_validate_storyboard`). **F**
- Every take runs the root clip's engine. There is no engine choice per take. **F**
- The start-and-end workflow `wan22_i2v_a14b_flf_v1` 1.1.0 is in the catalog: the same A14B model files as the normal
  engine, the stock `WanFirstLastFrameToVideo` node, experimental, per-job opt-in. Single clips only: sequences and
  Storyboards refuse an end image (limit V23 in `src/video/limit_records.json`, `storyboard_readiness.unsupported_controls`).
  V23 rests on no measurement: its record calls it a policy limit. **F**
- A clip that follows a driving video cannot be continued as a Storyboard take (`storyboard_root._load_clip_job`). **F**

## 3. Approaches compared

| | Carries the identity | Join | Prompt-driven / driven | Cost | Missing |
|---|---|---|---|---|---|
| **1. Finish on the original** (recommended) | original as end image, every clip | continuous: starts on the hand-off frame | A14B yes; TI2V-5B no; LTX-2.5 has its own version; driven no | measured: 102-104 s warm, 146 s cold; peak 9.4-10.0 GB VRAM; 14.7 GB RAM free | no file |
| **2. Redraw the start frame** | an edited hand-off frame, with the original as reference | near-continuous: a small pop is likely (I) | all prompt-driven engines; driven no | clip as today plus an edit: 60-120 s warm (estimate), minutes cold; RAM U | no file; no product editor |
| **3. Driven re-anchor** (Animate-2) | original as `reference_image` in every segment | continuous by one carried frame; looks not rated | driven only | measured: 554-585 s per 121 frames; 11.3-11.9 GB VRAM | no file |
| **4. Start again from the original** | original, or a fresh still from it, as first frame | **a cut** | all | as any clip | no file |
| **5. Reference padding without SVI** | original in the empty frames (`ref_pad_image`) | continuous | A14B only | no extra time expected (I) | no file; new catalog entry |

### 3.1 Finish on the original picture (recommended)

Both pictures are pinned into the image conditioning, frame 1 and frame 81 (**F**, `nodes_wan.py:188-257` of the managed
ComfyUI 0.38.0). ComfyUI's own Wan 2.2 page lists first-last-frame among its 14B examples (**F**,
`docs.comfy.org/tutorials/video/wan/wan2_2`); the stock node and the installed I2V experts are what this catalog entry uses.

For:
- the only approach that needs no new file, no new graph and no new model work, with time and memory measured on this PC
  (LIM-VIDEO, 6 of 6 jobs, 2026-12-04);
- one job, one take, an exact start frame, so the join is as good as today's;
- it resets drift. The next hand-off frame comes from the last 8 frames, next to the original (**I**). A clip that has
  already drifted can be brought back by continuing it once with the choice on.

Against:
- every such clip ends in the original pose, framing and background. Several in a row look like a person who keeps coming
  back to the same spot. A prompt that asks for another ending fights it;
- an end picture far from the start can give a morph or a late snap instead of movement (**I**; the 2026-10-20 roadmap
  names this risk);
- identity in the middle is held only by the two ends (**U** how well). If the hand-off frame has already drifted, the
  face must change on the way: a correction the viewer may see;
- the engine runs with baseline attention, not the faster CK path of the normal engine, so switching means a reload.

### 3.2 Redraw the start frame (second)

An edit model redraws the hand-off frame with the original picture beside it; the normal engine continues from the result.
This leaves the ending free and works for TI2V-5B too. It is not first because:
- Qwen-Image-Edit-2511 is installed but is **not a product workflow**; only the harness graph
  `tools/qualification/qwen_edit_graph.py` exists (**F**). Klein's product path takes one picture, not two (**F**). Which
  editor keeps a face is what IDENT-SCREEN stage I is testing; it is not rated yet;
- the start frame would no longer be the hand-off frame, so the plan rule in section 2 needs a new kind of lead-in;
- it is two steps: the still must exist before the take can be admitted (**I**; no image-then-video job exists today);
- a hand-off frame that shows the back of the head has no face to repair, so it needs an earlier frame and loses the tail;
- drift inside a clip is repaired only at the next Continue.

### 3.3 Driven clips (Animate-2)

Already solved inside one job: the native extension gives every segment the original picture
([ANIM-LONG](ANIM-LONG_follow_whole_driver.md)). Whether identity and joins hold is **not shown**: the sitting was invalid
and can be rebuilt from existing outputs without the GPU. Do that first; CONT-4 adds nothing for driven clips.

### 3.4 Start again from the original

The strongest identity and the cheapest, but a cut. Make Video does it today. IDENT-SCREEN stage V-A tests the variant with
a fresh still per shot. It is the right tool for a new shot, not for a Continue.

### 3.5 Reference padding, and what is ruled out

- **Reference padding** (`WanImageToVideo.ref_pad_image`) fills the empty frames with the original instead of gray. The node
  text names SVI-style models as its users (**F**). On the stock experts without SVI's LoRAs the effect is unknown, and the
  same padding was part of the recipe the owner rejected for ghosting. Not proposed (OD-6).
- **SVI**: no new evidence. Not proposed.
- **CLIP-vision identity on A14B**: the installed experts have no `img_emb` weights, so the input does nothing (**F**, headers).
- **Wan 2.2 Fun Control 5B**: installed, with a reference slot, but the stock node offers no start image (**F**).
- **VACE**: only the 1.3B model is installed, untested here. The 14B would be a download.
- **TI2V-5B**: its node takes a start image only (**F**), so approach 1 is not available for it.
- **A character LoRA**: Character Training is on hold.

**Recommendation: approach 1, screened first (section 7), then approach 2 for free endings once IDENT-SCREEN has picked an
editor.** Approach 1 can be proved or dropped this week with what exists; approach 2 cannot. They share the same parts:
finding the original, the record and the sheet. A later extension needs no new engine work: a fresh still of the person in
another pose could be the end picture, which removes the "always the same pose" limit.

## 4. Finding and recording the original picture

**One rule: the original belongs to the root of the Storyboard, not to the clip being continued.** A continue of a
continue, a take, a branch and a replay all have the same root, so they get the same answer, and no list of ancestors is kept.

| Root | Where the original is read |
|---|---|
| Image root | the tree's `image_path` and `image_sha256` |
| Clip made from one picture | the root job's record, `extra_metadata.video_workflow.source_identity`: original path and hash, prepared copy and hash |
| Root clip is itself a sequence | its frozen plan's source (segment 0) and the stage's `source_preparation`; sequences do not write `source_identity` |
| Root was made from a kept Continue frame (`continue_frames/<job_id>`, the phone's fallback) | that job id leads to the earlier clip; resolve again from there, at most 12 steps and never the same job twice |
| Text-to-video, imported clip, record gone | none |

The resolver is one read-only function over the tree and the job repository. It returns a picture with a status, or a reason
in plain words. It never searches folders and never guesses from a file name.

**Checks, by SHA-256, at preview and again at admission:**
1. The original exists and matches: use it.
2. It is missing or changed, but the prepared copy still matches its recorded hash: use the copy and say so. It is the same
   picture, already cut to the clip's size.
3. Neither matches: the choice is not available, with the reason ("The original picture was changed or removed."). A changed
   file is never used silently.
4. No original (text-to-video): not available, "This clip was not made from a picture." See OD-4.

A request that asks for the choice and cannot have it is **refused with that reason**, not queued without it. The owner
asked for a particular result, and an ordinary Continue is one tap away. This is an input that does not exist, not a
resource limit, so it does not break "warn, don't block".

**Batch Continue** stays one request per clip: each clip resolves its own original, a clip without one is named with its
reason, and the rest go on. There is no shared picture for the batch.

**The record.** The take's NJR metadata gains one block, added the way `handoff_frame.with_handoff` adds its own:

```json
{"continue_anchor": {"schema": "stablenew.continue_anchor.v1", "role": "end_image",
 "root": {"kind": "clip", "job_id": "..."}, "original_path": "...", "original_sha256": "...",
 "used": "original | prepared_copy", "prepared_path": "...", "prepared_sha256": "..."}}
```

It is provenance only. What runs is frozen in the plan (section 5). It is **not** written into the Storyboard tree file:
that file refuses unknown keys, so an older build could no longer open the whole Storyboard. Absent block: an ordinary Continue.

## 5. Fit with existing ownership

No new builder, queue, runner or lineage store. The path stays
`ContinueRequest -> StoryboardSubmissionService -> build_sequence_njr -> JobService.submit_njrs -> run_njr`.

| Owner | Change |
|---|---|
| `storyboard_requests.ContinueRequest` | one optional field, `anchor` (`None` or `original_end`); `None` is today |
| resolver (new small module under `src/video/`) | section 4 |
| `StoryboardSubmissionService._form` / `_admit` | with the choice on, takes use the **end-image twin** of the root's engine; tree and root settings are unchanged, so the next ordinary Continue is back on the root's engine |
| workflow catalog | the twin is declared, not guessed: each normal A14B 4-step id names `wan22_i2v_a14b_flf_v1` 1.1.0; an engine without a twin does not offer the choice |
| `sequence_plan.SegmentSpec` | optional `end_anchor` = {path, sha256} of the **prepared** picture; left out when absent, so existing plans keep their digests |
| `sequence_admission` | an end anchor is allowed only for a workflow that requires one, and then it is required; prepared to the take's size with the builder's `_prepare_end_frame` rule |
| `video_sequence_executor.ALLOWED_OVERRIDES` | `end_anchor_path` and `end_anchor_sha256`, set for each segment from the plan |
| `comfy_workflow_backend`, replay verification | the backend already checks `end_anchor_sha256` for single clips; replay and resume verify the plan's anchor too |

Rules that follow:
- The source rule is untouched: segment 0 still starts exactly on the hand-off frame and drops one overlapping frame.
- In a chain of several shots in one Continue, only the **last** segment ends on the original by default. Pinning every
  segment would stop the movement every five seconds.
- Frame rate, size and legal lengths must be equal between engine and twin; admission checks it and refuses otherwise.
  Today's twin is 16 fps and has the same seven sizes. Only 480x832 and 832x480 count as run in the catalog, so other
  sizes carry the existing `video_size_not_run` warning.
- Helper LoRAs are kept: the twin takes the same pinned helpers (**F**, `HELPER_WORKFLOWS`).
- If the original's shape differs from the take's, it is cut by the existing rule and the existing
  `video_end_frame_cropped` warning shows.
- V23 is lifted for this one case. Authored Storyboards and free end images in sequences stay refused.
- Older builds refuse a plan with `end_anchor` (unknown key). Rolling back leaves finished clips playable and their jobs
  readable, but a queued or replayed anchored take will not run there. The release note must say so.

## 6. Desktop, phone and older versions

**Desktop Continue sheet:** a checkbox, "Finish on the original picture", with a small picture of the original so the owner
sees what will be used. Below it: "The clip ends in this pose. Experimental." When unavailable it is greyed with the reason.

**Phone:** one more choice in the published Continue set, key `finish_on`, values `free` (default) and `original`. The confirm
summary names it, and shows the experimental and reload lines. Batch Continue has the same choice once for the sheet.

**Default: off**, for three reasons: it changes how every clip ends; the engine is experimental and needs a recorded opt-in;
and the gain is not yet shown. Choosing it is that job's opt-in, shown on the confirm summary like other experimental
engines. The choice is not remembered. After about 20 real uses, look at the default again (OD-3).

| Combination | Result |
|---|---|
| Older phone page or gateway, new PC | the new entry is not shown or sent; Continue works as today |
| New phone page, older PC | the PC does not publish the entry, so the page has nothing to show |
| A request with the key reaches an older PC | refused as `setting_unknown`; nothing is queued |
| PC away | a Continue never waits for an away PC; unchanged |
| Clip on an engine without a twin | the entry is left out for that clip |

Set version 1 allows added keys, so `REVIEW_GATEWAY.md` needs no change (**F**). Slice 4 must prove rows 1 to 3 with tests.

## 7. The GPU check

**Question:** over two Continues, does finishing each clip on the original keep the person better than today's Continue,
without spoiling the movement?

- **Arm A, today:** normal engine, from the hand-off frame. **Arm B:** the twin, same start, the original as end picture.
- **Pictures:** the 8 from CONT-3, with their finished first clips and hand-off frames (checked 2026-12-11: all present, hashes
  match). No first clip is made again. Arm A is new, with new prompts and seeds, because the owner has seen the old clips.
- **Movements:** both hops turn the face away and back, which is how the choice would be used. A third movement ("shows their
  back" at the end) is run on 4 pictures as **reach** clips. They show what happens when the prompt wants another ending; they
  are described, never counted.
- **Jobs:** 32 + 8 = 40 clips of 81 frames. About 70 to 90 minutes with reloads (**I**, from the measured times).
- **Both hops are single clips**, not a sequence, because sequences refuse end images today. The start frame and the
  hand-off rule are the product's, so the pictures are what the product would make; the Storyboard path is tested in slice 2.

**Harness:** a small `tools/qualification/cont4_anchor/` that imports the CONT-3 parts (plan loading and digest, hand-off
choice, frame reading, rating clips, pair and single sittings). New code: the plan, two phases, one more single-clip question,
the verdict. The inbox route fits: the `video_workflow` intent already takes `end_anchor_path`, and the planner sets the
opt-in and raises the experimental warning. Phase 1 writes hop 1 and reach; after `--collect`, phase 2 writes hop 2 from each
arm's own hand-off frames. No product code is needed.

**Rating, on the phone:** 8 pairs with 5 questions, 16 single clips with 2 questions, 4 reach pairs with 2 questions (motion,
keep): 80 answers. Sides and order are shuffled, names are neutral, and the key stays closed until every answer is in.
**Limit of the blinding:** arm B's clips end on the original pose, so a careful viewer can guess the arm. G6 asks about that
weakness directly, and the same-person question is about the whole clip, not its end.

**Reading it:**
- **PASS:** build slices 1 to 5.
- **NOT SHOWN:** do not build. If P1 and G5 hold and only movement fails (G3, G4 or G6), the person is kept but the return looks
  wrong; go to approach 2 rather than tuning this one.
- **INCONCLUSIVE:** the owner decides. A second run needs new seeds, a new plan and a new approval.

With no real difference, P1 alone passes by luck about 3.5% of the time when every answer is A or B, less with "same" answers.
Arm B also uses another attention setting than arm A; that is part of what the product would run, not corrected for.

**Plan digest** (SHA-256 of the block as canonical JSON: sorted keys, `,` and `:`, ASCII): `035bd2b6103b52250970b5ca0c5e68deb599b9daec52edc60c1c8d0421efdc4c`.
The run needs the owner's approval in the running session, naming the harness commit, this digest and the time. Any changed
picture, prompt, seed, workflow or rule needs a new digest and a new approval. No download.

<!-- cont4-plan:begin -->
```json
{
"schema": "stablenew.cont4-screen-plan.v1",
"size": [480, 832], "fps": 16, "frames": 81, "smoothing": false,
"base_plan": "CONT-3, digest 161f873a798cb4d919f9ee32bc387f0f773dfc57e41788a40a027518539de719",
"reused": "its crops, parent clips and hand-off frames, by SHA-256; a missing or changed file refuses the run",
"negative_prompt": "the workflow default",
"prompt_rule": "the case's CONT-3 scene + space + motion",
"motions": {
"hop1": "The person slowly turns all the way around, their back to the camera for a moment, and faces the camera again.",
"hop2": "The person takes a step to one side, looks away over their shoulder, then turns back to the camera.",
"reach": "The person turns away, takes two slow steps and shows their back."},
"arms": {
"A": {"workflow": "wan22_i2v_a14b_4step_full_picture_v1@1.1.0", "end": null},
"B": {"workflow": "wan22_i2v_a14b_flf_v1@1.1.0", "end": "the case's crop"}},
"stages": {
"hop1": "start = the CONT-3 hand-off frame, both arms",
"hop2": "start = the arm's own hop1 hand-off: sharpest of its last 8 frames (src.video.handoff_frame)",
"reach": "start = the CONT-3 hand-off frame; the first four cases"},
"rating_clip": "16 CONT-3 lead frames, hop1 frame 2 to its hand-off, hop2 frames 2-81, at 16 fps",
"pair_questions": ["same_person", "anatomy", "motion", "artifacts", "keep"],
"single_questions": {
"same_person": "Is it the same person as in the picture, all the way through? Yes / Partly / No",
"natural": "Does the movement look natural, with no snap, morph or pull into a pose? Yes / Partly / No"},
"pass_rule": {
"P1": "same_person: w(B) >= 6 and w(A) <= 1",
"G1": "artifacts: w(A) - w(B) <= 1",
"G2": "anatomy: w(A) - w(B) <= 2",
"G3": "motion: w(A) - w(B) <= 2",
"G4": "keep: w(B) >= w(A)",
"G5": "single same_person, arm B: yes >= 5 and no <= 1",
"G6": "single natural, arm B: no <= 2"},
"inconclusive": [
"fewer than 7 complete pairs",
"all guards hold and P1 misses by one answer: w(B) = 5 with w(A) <= 1, or w(B) >= 6 with w(A) = 2",
"P1 holds and exactly one guard misses by exactly one answer"],
"otherwise": "P1 and all guards hold: PASS; anything else: NOT SHOWN",
"reach_is": "described only, never part of the verdict",
"job_failure": "error or out of memory, crash, over 75 minutes, or wrong size or length; peaks are recorded, never a stop",
"cases": [
["subject_a", 4201, 4301, 4401, "b6143a61fdf9", "ffc8e503ffaa", "f386f7953e50"],
["subject_b", 4202, 4302, 4402, "40fee2c9ea5b", "366e3288cf64", "0696d61637d7"],
["kaladin_full", 4203, 4303, 4403, "c8c8da118034", "ba112f286a24", "7c8973026fd8"],
["kaladin_half", 4204, 4304, 4404, "bc2be365001a", "8d1fc051d71e", "2cf4ee57c369"],
["jasnah_portrait", 4205, 4305, null, "078896aa2b93", "622e03db1522", "40aaa47c6280"],
["adolin_half", 4206, 4306, null, "0251252b4ba1", "45bb10951c10", "7d7e4fba5167"],
["dalinar_portrait", 4207, 4307, null, "cd8f433c3827", "9457594024cf", "a138cb1627dd"],
["staff_bearer", 4208, 4308, null, "d6dc0759c62b", "879bd754a323", "1a356c9528cd"]],
"case_columns": ["case", "seed hop1", "seed hop2", "seed reach", "crop sha256", "hand-off sha256", "lead sha256"],
"lead_sha256": "SHA-256 of the 16 lead frames' hex SHA-256 values joined in order",
"sha_note": "first 12 hex digits; full crop values are in the CONT-3 plan, full hand-off values in its run record"
}
```
<!-- cont4-plan:end -->

**Approach 2 gets its own plan later.** It reuses this harness with one change: each hop starts from the redrawn hand-off
frame and has no end picture. It cannot be frozen now, because the editor is not chosen.

## 8. Build slices

| Slice | Outcome | Accepted when | Tests | Model / effort |
|---|---|---|---|---|
| **0a** Harness (done) | section 7 can be dry-run | dry run prints the digest, 40 jobs and refuses a changed file; both batches validate | plan block equals `plan.json`, stages, verdict at every boundary; gate | Sonnet 5.5 High |
| **0b** Run and rate | a recorded verdict | 40 jobs accounted for, sittings on the phone, verdict in this document | none (evidence only) | Sonnet 5.5 Medium |
| **1** Find the original | resolver and record | every row of section 4, with the four checks | unit tests per root kind, loop and depth guard, changed and missing files | Sonnet 5.5 High |
| **2** Plan and take | an anchored take compiles, runs, replays and resumes | old plan digests unchanged; V23 lifted for this case only; the next ordinary Continue uses the root engine | plan, admission, executor, replay and Storyboard suites; fake Comfy end to end | Opus 5.5 High |
| **3** Desktop | the checkbox and picture | off by default; off gives the same NJR as today; reasons shown | view contract and service tests; display test | Sonnet 5.5 High |
| **4** Phone and batch | the `finish_on` choice | section 6's table holds; batch names refused clips | continue-set, gateway round trip, old-PC and old-page cases | Sonnet 5.5 High |
| **5** Physical check | one real desktop and one real phone Continue, each continued once more | clip starts on the hand-off frame, the record names the original, peaks and times recorded | none new | Sonnet 5.5 Medium |

Slice 0a is done (`tools/qualification/cont4_anchor/`). Dry run, no GPU:
`python -m tools.qualification.cont4_anchor --dry-run --plan-digest 035bd2b6103b52250970b5ca0c5e68deb599b9daec52edc60c1c8d0421efdc4c`.

0a and 0b come first; nothing else starts without a PASS. Slices 1 to 5 are serial and each is one PR: 2 needs 1, and 3 and 4
share the request field. Slice 2 carries the architecture record (an ADR, or the repository's current form of one) for the new
plan field and the per-take twin. Estimate for 1 to 4: 500 to 700 source lines, about as many test lines (**I**).

**Rollback:** remove the choice from both surfaces; stored anchored jobs stay readable and replayable on that build.

## 9. Owner decisions

| | Decision | Recommended |
|---|---|---|
| **OD-1** | Which approach first? | **Finish on the original picture.** Redrawing the start frame second, after IDENT-SCREEN |
| **OD-2** | Build the small harness and run the check (about 1.5 hours of GPU, 80 phone answers)? | **Yes**, before any product code; the run still needs its own go |
| **OD-3** | Default of the new choice? | **Off**, asked per Continue, looked at again after about 20 real uses |
| **OD-4** | A clip made from text has no original. Let the owner pick a frame of its first clip as the original? | **Not in the first version.** Say why it is unavailable; add it if it is missed |
| **OD-5** | The original is missing or changed and no good copy exists: refuse the choice, or continue without it? | **Refuse the choice with the reason**; the ordinary Continue stays one tap away |
| **OD-6** | Add reference padding without SVI as a third arm? | **No.** It is close to what was rejected and adds 16 clips |
| **OD-7** | Allow a take to run the end-image twin of its root's engine, and lift V23 for this case only? | **Yes**, if the check passes |

## 10. Risks and open points

- **The return may look mechanical.** The main risk, measured by G3, G4 and G6. The reach clips show the worst case.
- **Arrival is not proven.** One of the six earlier clips was seen to land on its end picture; none was rated for it. The harness
  records the difference between the last frame and the original as a number, for information only.
- **Colours and detail** can shift over several clips. Each clip ending on the original should limit that (**I**), untested.
- **Longer clips.** 81 frames is what was measured. The longer-clip revisions with an end picture are not measured.
- **LTX-2.5** has its own start-and-end workflow, but needs a licence confirmation per job and has no rating here. No twin for
  it in the first version.
- **Background return.** If the first clip moved the camera, the original background comes back too. The sheet's text says
  the clip ends on the picture, not only on the person.
