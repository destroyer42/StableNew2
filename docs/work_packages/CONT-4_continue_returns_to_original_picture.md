# CONT-4: keeping the person over several Continues

Status: open

**2026-12-12: the owner rejected approach 1 (section 3) and its GPU check is off. CONT-5 (section 8) and CONT-6 (section 10)
are run and rated. The choice between a prompt-driven and a motion-driven take is built in
[STORY-MIX](STORY-MIX_prompt_and_motion_takes.md).**

Follows [CONT-1](CONT-1_continue_keeps_identity.md) (prompt carry) and [CONT-3](CONT-3_svi_identity_reference_screen.md)
(SVI reference), which did not fix the complaint: after one or more Continues, the person stops looking like themselves.
Labels: **F** fact (code, file header or run record), **I** inference, **U** unknown.

## 1. The problem

A prompt-driven Continue sees one picture only: a frame near the end of the last clip. If the face has already changed a
little, or was turned away, the next clip guesses. In CONT-3 that lost the person in 8 of 8 after two Continues.

## 2. What was built

Nothing from approach 1 reached the product: only its harness, `tools/qualification/cont4_anchor/`, which was never run.
CONT-5 and CONT-6 are harnesses too. STORY-MIX built the product part, and took two ideas from this design: the original
picture belongs to the **root** of the Storyboard, so a continue of a continue, a branch and a replay all get the same one;
and a take that asks for it and cannot have it is refused with the reason, never queued without it.

## 3. Approaches compared

| | Carries the identity | Join | Status |
|---|---|---|---|
| **1. Finish on the original** (`wan22_i2v_a14b_flf_v1`) | original as end image | exact start frame | **rejected by the owner** |
| **2. Redraw the start frame** | an edited hand-off frame, original as reference | a small pop is likely (I) | screened: `redraw` in CONT-5 and CONT-6 |
| **3. Driven re-anchor** (Animate-2) | original as `reference_image` | one carried frame | screened: `motion`; built in STORY-MIX |
| **4. Start again from the original** | original as first frame | **a cut** | Make Video does it; right for a new shot |
| **5. Reference padding without SVI** | original in the empty frames | continuous | not proposed (same padding as the ghosting recipe) |

**Why approach 1 was dropped.** The owner, 2026-12-12: "I don't want to end on the same pose that began, that defeats the
purpose of having a scene that can change, which is what I want." Every such clip ends in the original pose, framing and
background, so several in a row look like a person who keeps coming back to the same spot. They asked instead for something
that keeps reinforcing the source picture, such as our own custom node, or a mix of prompt-driven and motion-driven clips.
Nothing that forces the ending pose is to be proposed or built.

Ruled out on this PC: SVI (no new evidence); CLIP-vision identity on A14B (the installed experts have no `img_emb` weights,
**F**); Wan 2.2 Fun Control 5B (no start image in the stock node, **F**); VACE (only the 1.3B model is installed); TI2V-5B
(start image only, **F**); a character LoRA (Character Training is on hold).

## 7. The GPU check (off, never run)

Kept only because `tools/qualification/cont4_anchor/` and its test read this plan block; no GPU run is approved.
Plan digest: `035bd2b6103b52250970b5ca0c5e68deb599b9daec52edc60c1c8d0421efdc4c`.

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

## 8. CONT-5: three ways to continue a clip, on 12 clips

Owner approval (2026-12-12): our own custom node, in the test only, and 12 clips while the queue is empty or paused.
No product code. Harness, plan and run record: `tools/qualification/cont5_identity/`.

The Bernini-R trial (rated 2026-12-12) shaped it: new clips made from the original picture kept the person in 4 of 4;
repairing a drifted clip changed nothing in the face. So Bernini-R keeps the face of the video it is given, and only the face
drifts. It has no mode that starts from a given frame, so the join is the open question.

Cases: `kaladin_full`, `jasnah_portrait`, `adolin_half`, `staff_bearer` with their CONT-3 parent clips. Every prompt ends in
a new pose and place.

| Method | What runs |
|---|---|
| `bernini_hold` | Bernini-R with the original as reference; our node holds the last 5 hand-off frames through both sampling halves |
| `motion` | the Animate-2 continuation with the original as reference, the hand-off frame and a driving clip |
| `redraw` | Qwen-Edit redraws the hand-off's face from the original, only the head is pasted back, then today's Continue |

The node patches the model so that each prediction keeps the held latent frames clean. CPU tests with ComfyUI 0.38.0's
sampler maths show the held frames end unchanged, at the right noise level at every step. It is loaded only by the harness's
own ComfyUI through a private paths file; the managed install and the live paths file are never written.

Holding frames this way leaves them as noise at the first step, so `bernini_hold` has a second setting fixed beforehand:
**B** is the node plus the same 5 pictures as Bernini-R's source video, read clean at every step. Its first two clips run
without it (A). If A passes the join check, so do the other two; if not, they run with B. Never more than 4 clips.

**Pass marks, fixed before the run:** "95% or more" the same person on at least 3 of 4 clips, none under 85%, and a smooth
join ("Yes") on at least 3 of 4. Four clips are a screen, not a qualification. If B was used the method cannot pass, and
B is only "worth a follow-up test": both clips 85% or more, one of them "95% or more", both joins "Yes".
**Join check:** after the first two `bernini_hold` clips: the held frame against the hand-off, and the largest of the first
4 steps after it. A measured jump or a visible one fails setting A.

**Run (2026-12-12):** 12 of 12 clips made, each on its first attempt, and rated blind the same day (sitting
`cont5-identity-2026-12-12`; `... cont5_identity read` prints the verdict).
Frozen plan digest: `b82f78bcd09eb95b5873fb22cd49a00cbdec167436fb351e78775e056ed3d15e`.
- The join check failed setting A, so `bernini_hold` clips 3 and 4 ran with B; that method cannot pass now. The held
  frames matched the hand-off; the jump came after them. Numbers and reason are in the run's `results.json`.
- For `staff_bearer` the redrawn head did not line up, so its `redraw` clip continues the unchanged hand-off frame.
- Four clips end with the person turned away (`kaladin_full` and `staff_bearer`, `bernini_hold` and `redraw`). After the
  clips were made and before rating, the owner was told to judge the last moment the face is clear, in all 12.

**Result:**

| Method | "95% or more" | Join Yes / Partly / No | Verdict by the fixed marks |
|---|---|---|---|
| `motion` | 4 of 4 | 4 / 0 / 0 | passes the screen |
| `redraw` | 4 of 4 | 3 / 1 / 0 | passes the screen |
| `bernini_hold` A | 2 of 2 | 0 / 1 / 1 | does not pass |
| `bernini_hold` B | 2 of 2 | 2 / 0 / 0 | worth a follow-up test |

- **Identity did not separate the methods:** all 12 clips got the top answer, also `staff_bearer` `redraw`, which is today's
  Continue with nothing corrected. CONT-3 rated today's Continue "No" 8 of 8, but after two Continues; these clips have one.
- **Not shown:** that `redraw` or `bernini_hold` B keeps the person better than today's Continue (it was not an arm), or that
  any method holds over several Continues in a row.
- **`redraw` leans on that clip:** the three clips that did use the corrected head have join Yes 2, Partly 1. Owner's notes: a
  darker beard, a small change of skin tone, one eyebrow out of place.
- **`motion`** keeps the place as well as the person: none of its four clips moved somewhere new. It takes about 585 s a clip
  (`redraw` about 140 s with its edit, B about 170 s). Owner's notes: one clip smooth, one with a shaky camera.

## 9. After CONT-5

1. **Mixing clip types in one Storyboard**, the owner picks per clip: [STORY-MIX](STORY-MIX_prompt_and_motion_takes.md).
2. **Several Continues in a row, blind:** CONT-6 (section 10).

## 10. CONT-6: three Continues in a row, 14 clips (rated 2026-12-12)

Owner approval (2026-12-12): "Set up the 14 clip test using our custom node, tell me and I'll pause the queue." It covers
this test only: no product code, no downloads, no extra clips. Harness and frozen plan:
[`tools/qualification/cont6_three_in_a_row/`](../../tools/qualification/cont6_three_in_a_row/README.md).

**Question:** over three Continues with new actions and places, which method keeps the person, and can a motion-driven
clip follow a clip that changed place?

- **Part A, 12 rated clips:** the four CONT-5 pictures and parents x `today` (the control), `redraw`, `bernini_hold` B.
  The three share each hop's prompt and seed; every hop ends facing the camera. A hop continues its own method's last.
- **Part B, 2 rated clips:** `motion` after a CONT-5 clip that ended in a new place (`adolin_half` from its
  `bernini_hold` clip, `jasnah_portrait` from its `redraw` clip), original as reference. If the old place comes back, the
  second clip repeats the first parent with the face-corrected hand-off frame as the reference.
- **Redraw, changed from CONT-5 before the run:** the head is found by a detector, a failed edit is retried once, and the
  paste also searches scale and matches tone. Beard and eyebrows are what the edit draws; no paste changes them.

**Sittings:** blind; part A as 4 items with clips A to C, part B on its own. Identity (CONT-5's four answers), joins and
movement (part B: whether the place stays). "Which clip kept the person best?" is left out: the format has no such answer.

**Verdict rule, fixed before the run:** a method passes with "95% or more" on 3 of 4 clips, nothing under 85%, joins
"Yes" on 3 of 4 and movement "No" on none. It is better than today's only if higher on 3 of 4 pictures and lower on none.
A `redraw` clip counts only if at least 2 of its 3 hops were corrected. Part B has no pass mark. Nothing is QUALIFIED.

**Result.** 57 jobs, none failed or rerun; GPU 14:20:50 to 16:38:16. Part B look: `stays`. `read`, as printed:

| Method | Top identity | Under 85% | Joins "Yes" | Movement "No" | Result | Higher / lower than today |
|---|---|---|---|---|---|---|
| `today` | 3 of 4 | 0 | 2 of 4 | 0 | does not pass | control |
| `redraw` | 2 of 2 | 0 | 1 of 2 | 0 | not tested: the correction was used on too few clips | 1 / 0 of 2, not better |
| `bernini_hold` | 2 of 4 | 1 | 0 of 4 | 0 | does not pass | 1 / 2 of 4, not better |

**Nothing is QUALIFIED.** Corrected `redraw` hops: `adolin_half` 3, `jasnah_portrait` 2, `kaladin_full` 1, `staff_bearer` 0.
With none applied, `staff_bearer`'s `redraw` and `today` clips are the same file (sha256 `f2e00aa35ddd`); both got
identical answers.

**Part B:** both clips "95% or more", joins "Yes", new place kept "Yes". The owner noted the camera: in one clip it was
moving and stopped dead at the join, identity fairly consistent; in the other it moved briefly at the start, then held
still while the person moved. There was no comparison arm, so this does not show motion-driven beats today's Continue.

**Seen in frames, not rated:** `today` and `redraw` tended to close in on the face; `bernini_hold` mostly kept the waist
in view, and its `staff_bearer` clip has garbled burned-in text in hops 2 and 3.

**Read with these:** the ComfyUI CK-attention flag was on for `today`, the `redraw` clips and motion, not for
`bernini_hold` or the face edits; each method picked its own hand-off frame (same sharpness rule); `bernini_hold` adds 76
frames a hop against 80; faces are small in `kaladin_full` and `staff_bearer`; part B's parents come from different
methods (`adolin_half` `bernini_hold`, `jasnah_portrait` `redraw`). Four pictures, one seed each.
