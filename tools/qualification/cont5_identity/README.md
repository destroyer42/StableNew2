# CONT-5 run record

A screen, not product work. It asks: which of three ways to continue a CONT-3 parent clip keeps the person? Four cases
(`kaladin_full`, `jasnah_portrait`, `adolin_half`, `staff_bearer`) times three methods is 12 clips. Nothing becomes qualified from
it, and no method here brings a clip back to the original pose.

Owner approval (2026-12-12): our own custom node, in this test only; the 12 clips while the queue is empty or paused.

## The three methods

| Method | What runs | Clip | Dropped before rating |
| --- | --- | --- | --- |
| `bernini_hold` | Bernini-R, original as reference, our node holding the hand-off | 81 at 16 fps | first 5 |
| `motion` | `wan_animate2_drive_continue_i2v_v1@1.0.0`, original as reference, a driving clip | 121 at 24 fps | first 1 |
| `redraw` | Qwen edit of the hand-off's face, pasted back, then `wan22_i2v_a14b_4step_full_picture_v1@1.1.0` | 81 at 16 fps | first 1 |

`plan.json` holds the cases, prompts, seeds, settings, hashes, the per-case look at how far the hand-off face had already
drifted, the join rule and the pass marks. The plan digest covers it and the node file; `run` refuses any other digest.

Known limits of the methods: `motion` carries the original picture's own place in its reference, so the old place can persist.
`redraw` changes only an ellipse over the head; if the edit moved the head too far to line up, the frame is used unchanged and the
record says so.

## Setting B of `bernini_hold`

Holding the frames by overwriting each prediction leaves them as pure noise at step 1, and most of the scene is settled
before the model can read them. So the plan fixes a second setting beforehand: setting A plus the same 5 held pictures as
`BerniniConditioning.source_video`, which the model reads clean at every step on the held frames' own positions (the
original picture then becomes the second stream). Clips 1 and 2 run with A. If A passes the join check, so do 3 and 4;
if it fails, 3 and 4 run with B. It is untrained use too, and Bernini-R trusts a source video's face, so it may carry a
drifted one. The prompt stays the same: the trial's `rv2v` template asks to keep the source video's framing and
background, against prompts that move somewhere new.

## The node

`comfy_nodes/stablenew/stablenew_hold_frames.py` patches a model so that after every prediction the held latent frames are the clean
hand-off latent. With flow sampling the held frames then follow `(1 - sigma) * clean + sigma * noise` through both halves with no
mask. `tests/tools/test_cont5_identity.py` shows this on CPU with ComfyUI 0.38.0's sampler maths. Holding a start frame is not
something Bernini-R was trained for.

The test loaded it only in this harness's own ComfyUI, through a `custom_nodes` entry in a private copy of the model paths
file. Since VIDEO-04 it is a listed StableNew node (`docs/runbooks/managed_comfy_runtime.md`), so any launch through
`ComfyProcessManager`, the app's or this harness's, also copies it into the managed install. No product workflow uses it.

## Running it

```
python -m tools.qualification.cont5_identity plan                  # plan, digest, graphs
python -m tools.qualification.cont5_identity check                 # inputs, models, driving clips, launch; no GPU
python -m tools.qualification.cont5_identity run --plan-digest D   # everything; resumable
python -m tools.qualification.cont5_identity join --keep --reason "..."   # or --switch
python -m tools.qualification.cont5_identity sitting --register    # blind phone sitting
python -m tools.qualification.cont5_identity read                  # the verdict, once every answer is in
```

The run folder is `~/qual/cont5`. ComfyUI is the harness's own, on port 8191. The queue is checked (read only) before every job;
with jobs waiting it stops its ComfyUI and waits. After the first two `bernini_hold` clips it measures the join (the held
frame against the hand-off, and the largest of the first 4 steps after it) and stops with exit code 3 for a look at the
stills, unless the measure already fails setting A. Then run `join`, then `run` again.

## Pass marks, fixed beforehand

A method passes the screen with "95% or more" on at least 3 of its 4 clips, nothing under 85%, and join "Yes" on at least 3 of 4.
Four clips per method are a screen, not a qualification. If setting B was used, `bernini_hold` cannot pass: A and B are
reported apart, and B is "worth a follow-up test" only if both its clips are 85% or more, at least one is "95% or
more", and both joins are "Yes". The key records each clip's setting; the sitting never does.

## Result (rated 2026-12-12)

`motion` and `redraw` pass the screen, setting A does not, setting B is worth a follow-up test. All 12 clips got the top
identity answer, also one that was only today's Continue, so identity did not separate the methods. The table and what is
not shown: section 8 of `docs/work_packages/CONT-4_continue_returns_to_original_picture.md`.
