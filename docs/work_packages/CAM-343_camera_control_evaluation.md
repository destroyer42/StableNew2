# CAM-343: camera control evaluation plan

Status: open

Plan only (2026-12-10). Step 1 of PR-VID-CAM-343 (roadmap `docs/audits/2026-10-20_video_experience_roadmap.md`).
No GPU run, no download and no camera feature is part of this step. Longer background and the exact
download list are in `docs/research/EDIT-CAM-RESEARCH_qwen_edit_and_wan_camera.md` section 3 and 5.2; this
file is the short, decision-ready version.

## 1. Step 1 (done in this PR): the dormant field is hidden

`camera_preset` and `camera_strength` have no effect because no catalog workflow declares `camera_intent`.
The Advanced Conditioning section still showed both rows for any workflow that declares depth conditioning.

- The rows are now shown only when a workflow's `form_visibility` declares `camera_intent`
  (`_camera_rows` in `video_workflow_sections_v2.py`, `_apply_workflow_capabilities` in
  `video_workflow_tab_frame_v2.py`). The header status no longer reports a hidden camera value as active.
- The stored key is unchanged: the variables, `get_video_workflow_state`, `_normalize_camera_intent` and the
  batch inbox schema still accept `camera_preset`, `camera_strength` and `camera_intent`, so old jobs and replays load.
- Not touched: `src/app/phone_control/clips.py:205` writes `"camera_intent": {"preset": "none", ...}` into
  phone-submitted clip forms. It is harmless (preset `none`) and is a phone file, so it is left alone.
- Test: `tests/gui_v2/test_pr_vid_cam_343_hidden_camera_field.py`.

## 2. Candidates

| Candidate | Weights (from cards) | Licence | Nodes | Notes |
|---|---|---|---|---|
| **A. Stock Comfy Wan2.2 Fun-Camera A14B** (Comfy-Org repackage) | high and low noise, fp8_scaled (15,301,408,048 bytes each, from the research doc; the card text lists no sizes) | Apache-2.0 | core `WanCameraEmbedding`, `WanCameraImageToVideo`; no custom node | Base Wan2.2-I2V-A14B. 81 frames, speed 1.0 default. Comfy template: RTX 4090D 24 GB, 640x640, 81 frames, 4-step LoRA, about 71 s warm and 89% VRAM |
| B. Fun-Camera GGUF (QuantStack) | Q4_K_M 10.7 GB, Q5_K_M 11.8 GB, Q8_0 16.4 GB per expert | Apache-2.0 | needs the ComfyUI-GGUF custom node | Memory fallback only; custom node means a separate approval |
| C. Original alibaba-pai Fun-Camera A14B | 64.0 GB whole entry (diffusers layout) | Apache-2.0 | not Comfy-ready | Not used. The card says it ran on a 12 GB RTX 3060 with CPU offload |
| D. ostris orbit LoRA on the installed I2V pair | 153,453,568 bytes each (research doc) | Apache-2.0 | core LoRA loader | Only route to an orbit; deferred to a second stage |

"Stock Comfy Wan camera nodes" and "a Fun-Camera model" are one path in practice: the core nodes only work with
a Fun-Camera checkpoint, which is a different model from the plain I2V A14B. Recommendation: evaluate A. Hold B
as the fallback if A runs out of memory on the 12 GB card. Camera download is 33.4 GB (items 3 to 8 in the
research doc section 6, including the lightx2v v1 LoRA pair and the orbit LoRAs); this screen needs only items
3 to 6 (32.1 GB).

## 3. Eval-kit shape to reuse

Reuse `docs/runbooks/examples/video_eval_a14b_speed_arms.suite.json` (`stablenew.video-eval-suite.v1`: `cases`
with image and prompt, `arms` with a `form` block, one `baseline_arm`). The baseline arm is the installed plain
I2V A14B workflow with the move written into the prompt; the candidate arm is a new experimental Fun-Camera arm.

The one gap: an arm's `form` must name a workflow, and no catalog workflow exists for Fun-Camera. Slice 2 below
adds an experimental, non-default catalog workflow (a plain workflow JSON plus a spec, no camera UI), so the
suite can run through the normal queue. Case prompts must not mention the camera; the arm form carries
`camera_intent` (preset and strength) while `camera_preset` is declared only on the experimental spec.

## 4. Screen run (idle-GPU batch)

Submitted as one idle-GPU batch (`docs/work_packages/IDLE-GPU-100_idle_batch_inbox.md`) so it runs only when the
owner is not using the GPU, not as a live session. Warnings in a batch follow OD-5 of that document.

| Item | Value |
|---|---|
| Sources | subject_a and subject_b, centre-prepared to 480x832, frozen and hashed |
| Prompts | one motion-only subject prompt per source; no camera words (for example "the person stands still and breathes gently, soft light") |
| Candidate arm | Fun-Camera fp8 + lightx2v v1 pair, 81 frames at 16 fps, 4 steps, speed 1.0: Zoom In, Zoom Out, Pan Left, Pan Right x 2 sources = 8 clips |
| Control arm | installed plain I2V A14B, same sources, move written in the prompt: 8 clips |
| Speed sweep | Zoom In, subject_a, speed 0.5 and 2.0: 2 clips |
| Clips | 18 |
| Expected GPU time | unknown on this card. Inference from the 4090D figure plus expert swaps on 12 GB: 6 to 12 min per clip, so about 2 to 3.5 hours, plus a one-off cold load for each model. Run clip 1 as a canary and re-estimate before queueing the rest |
| Not in the screen | Pan Up / Pan Down (they are pedestal moves, not tilts), roll, orbit |

## 5. Pass criteria

Scored blind, per motion, on both sources, with the review gateway rating sitting (correct move yes/no,
identity kept yes/no, overall 1 to 5; the owner opens it, this plan does not edit gateway files).

- **Pass for a motion:** correct direction on both sources, the candidate is judged the correct move where the
  control is not (or equally correct with better steadiness), and mean overall is no more than 0.5 below the control.
- **Overall pass:** at least two of dolly in, dolly out, truck left and truck right pass, and every clip completes
  at 81 frames without a memory failure or lost GPU.
- **Fail:** fewer than two pass, or the model cannot finish 81 frames. Then delete the dormant camera plumbing
  (UI rows, builder normalisation, help text, tests) in one scoped change, keeping stored records loadable.
- The speed sweep is informational: it sets the curve for `camera_strength` to `speed`.

## 6. Owner decisions

| # | Decision | Recommendation |
|---|---|---|
| D1 | Approve downloading about 32.1 GB (Fun-Camera fp8 pair and lightx2v v1 pair) for the screen | Yes, but only after slice 1 merges, with the exact pinned list from the research doc |
| D2 | Include the orbit LoRA now or later | Later: orbit has no core preset and a prompt-direction contract, so it is its own stage after a pass |
| D3 | Tilt up/down: relabel to pedestal, or drop | Drop from the first spec; offer only moves that pass |
| D4 | Who scores | Owner, blind, one sitting on the phone gateway; 18 clips, shown in a shuffled order |
| D5 | On fail, delete the dormant plumbing | Yes, delete (the roadmap already says the verdict decides) |
| D6 | Run window | Idle-GPU batch overnight, canary clip first |

## 7. Build slices

1. **This PR:** hide the dormant field, keep the stored key readable, add this plan.
2. **CAM-343b: eval workflow:** experimental catalog workflow plus spec for Fun-Camera (no camera UI), a suite
   file `video_eval_camera_screen.suite.json`, and contract tests with fakes. Standard / S. Sonnet 5.5 High.
3. **CAM-343c: screen run:** owner-approved download, canary, then the 18-clip idle-GPU batch, then the
   scoring sitting. No code; evidence goes in the shared evidence folder.
4. **CAM-343d: verdict, one of:**
   - pass: add a declared `camera_preset` spec offering only passed motions, re-show the rows for it, map
     `camera_strength` to `speed`, and one canonical run before the owner's keep;
   - fail: delete the plumbing in one scoped change.
