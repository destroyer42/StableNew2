# VUX-9d spike: `continue_motion` for Animate-2 and the other engines

Status: closed

Status: **read-only spike** (2026-11-28). No source, schema or test changes. ComfyUI was not started, nothing ran on
the GPU, nothing was downloaded. Parent design: `VIDEO-UX_video_workflow_redesign.md` section 7.1 (VUX-9d).

## 0. Evidence and short answer

- Repository: `destroyer42/StableNew2`, from `origin/main` `ca869aa8`.
- Runtime read: the StableNew-managed ComfyUI **v0.38.0**, revision `6b747c0428c343e1417219641db93a4fb7cb69ae`
  (`config/managed_comfy_runtime.json`), under `%LOCALAPPDATA%/StableNew/ManagedComfy/v0.38.0-py313/source/`. Node
  paths below are relative to that folder; line numbers are from that revision. Other revisions were not read.
- StableNew claims marked **checked** were confirmed by a small CPU-only script against the real registry and
  functions. The ComfyUI claims are from reading the source only; no node was executed.

**Verdict: yes.** The stock `WanAnimate2ToVideo` node can take the original picture as the identity reference **and**
pin the carried frame as the first generated frame, at the same time. It needs **no custom node, no new weights and no
download**. Driver-frame consumption does not change. The graph change is one new node and one rebound input, as a new
workflow **id** (not 1.4.0). Whether the join looks right is a GPU question (section 5).

Separately, the spike found that a sequence mixing launch profiles would probably fail at the segment switch. That
affects VUX-9b, whatever happens to 9d (section 4).

## 1. What continuation inputs actually do

### 1.1 Animate-2: `WanAnimate2ToVideo` (`comfy_extras/nodes_wan.py:1257-1383`)

| Input | What it does |
|---|---|
| `reference_image` (optional) | First frame only. Resized `area`/centre to `width`x`height`, VAE-encoded into its **own latent slot** in front of the clip. Never an output frame (trimmed). |
| `clip_vision_output` (optional) | CLIP vision of the reference. |
| `continue_motion` (optional IMAGE) | Keeps **only the last 1 frame** (`CONTINUE_MOTION_FRAMES = 1`, line 1259). Resized `area`/centre, placed as pixel frame 0 of the conditioning video; the rest is mid-grey. |
| `pose_video` (optional) | `pose_video[offset:][:length]`; a shorter clip holds its last frame. |
| `video_frame_offset` | With `continue_motion` connected, becomes `max(0, offset - 1)` (line 1318). |
| `width`, `height` | min 16, step 16. |
| `length` | min 1, step 4, default 81. No frame-count ceiling beyond Comfy's own, and **no fps input**. |

**Pinned or reference only?** `continue_motion` **pins** the first frame; `reference_image` does not.

- Lines 1325-1329: the concat latent is `[reference latent, encoded conditioning video]`, and the mask is 0 ("known")
  over the reference slot **and** the first video latent when `continue_motion` is connected. With the Wan VAE the
  first video latent is exactly one pixel frame.
- That is the same mechanism A14B uses for its start image (concat latent plus mask). It is a strong conditioning
  pin, **not** a byte copy: the frame is still generated, so expect a near match, not an identical one.
- Without `continue_motion`, only the reference slot is known, so nothing fixes the first generated frame. This
  confirms the design's "not pinned" finding.

**Outputs.** `trim_latent` stays 1 (the reference slot), so the existing `TrimVideoLatent` wiring is unchanged.
`trim_image` is `max(0, 1*4 - 3)` = **1**: the first output frame repeats the carried frame. StableNew's sequence
`overlap_frames` 1 already drops it, so the graph needs no image trim. The third value, `video_frame_offset`, is the
input offset after the subtraction plus `length`.

**Driver consumption does not change.** StableNew freezes `video_frame_offset: 0`, and `max(0, 0 - 1)` is 0. Generated
frame *i* still takes driver frame *i*. Frame 0 (the carried frame) uses driver frame 0 and is then dropped at the
join. This matches 9a's windows: window *k* starts at driver frame 80·*k*. For prompt-then-driven, the driver's very
first frame is spent on the dropped frame (1/24 s).

**Model side.** `comfy/ldm/wan/model_animate2.py`: video latent *j* attends pose latent *j - 1*; the reference slot
has none (`forward_gen`). `reference_image_strength` scales only the reference slot's values, so it stays an identity
control that does not loosen the pinned frame.

**StableNew's limits** (`src/video/workflow_catalog_wan_animate2.py:122-129`): 17-81 frames (4n+1), default 41,
24 fps (`CreateVideo`), 480x832 or 832x480. 81 is the longest length accepted on the target workstation, not a node
limit. Today's graph binds `source_image` to `reference_image` and CLIP vision, pins `video_frame_offset` 0, and does
not connect `continue_motion`.

### 1.2 The other engines

| Engine (node) | Start frame | Identity reference apart from the start | Frames and fps in StableNew | Notes |
|---|---|---|---|---|
| **A14B** 4-step and full picture (`WanImageToVideo`, `nodes_wan.py:18-67`) | **Pinned** (concat + mask). The node accepts several frames (`start_image[:length]`) and pins all of them. | `ref_pad_image` fills the other conditioning frames without pinning them. Only the SVI arm binds it (`workflow_catalog_wan_a14b_svi.py`). | 17-121 (4n+1), default 81, **16 fps** | A multi-frame motion tail is possible; StableNew passes one still. |
| **A14B start and end** (`WanFirstLastFrameToVideo`, `:188`) | **Start and end both pinned** | none bound | as A14B | Experimental. |
| **TI2V-5B** (`Wan22ImageToVideoLatent`, `:1418-1460`) | **Pinned in latent space** (encoded latent written in, `noise_mask` 0). Accepts several frames. | none | 17-81 (4n+1), **24 fps** (1.0.0 is fixed at 49) | Width and height step 32. |
| **LTX-2.5** (`LTXVImgToVideoInplace`, `comfy_extras/nodes_lt.py:133`) | Written into the first latent with `noise_mask = 1 - strength`: stage 1 0.7 (soft), stage 2 1.0 | none | 25-121 (8n+1), 24 fps | Licence-gated option. `LTXVAddGuide` (`nodes_lt.py:251`) can place guides at other frames; StableNew does not use it. |
| **Fun Control 5B** (`Wan22FunControlToVideo`, `:123`) | The node has a pinned `start_image`; StableNew does not bind it, and the consumption check refuses it. | `ref_image` | 24 fps, exact prepared driver | Natively has identity + pinned start + control video, but guidance is Canny edges, not pose. Not proposed here. |
| **Animate-2 prompt mode** | **Not pinned** (reference only) | the same picture | as Animate-2 | Could use `continue_motion` the same way. |

No other engine has an input named `continue_motion` in StableNew's graphs. ComfyUI also has `WanAnimateToVideo`
(Wan2.2-Animate, `continue_motion_max_frames` default 5, `:1117`); no catalog workflow uses it, and it is out of scope.

## 2. Original identity plus pinned first frame: possible, with stock parts

| Need | Node or input | Installed? |
|---|---|---|
| (a) original source as identity | `LoadImage` → `WanAnimate2ToVideo.reference_image` and `CLIPVisionEncode` → `clip_vision_output` | already in the graph |
| (b) carried frame pinned first | second `LoadImage` → `WanAnimate2ToVideo.continue_motion` | stock ComfyUI node |
| model files | the same four pinned files (diffusion model, text encoder, VAE, CLIP vision) | file names present in the pinned model library (hashes not re-checked) |

**Nothing needs installing, so nothing needs the owner's OK for a download or licence.** The managed runtime's
custom-node policy stays "none". GPU runs still need the owner's OK.

**Where the two pictures come from.** Both already exist in a sequence:

- the carried frame is the segment's input image (`_input_for`, `src/pipeline/video_sequence_executor.py`), already
  hash-checked;
- the original is `stage_config.source_preparation.prepared_image_path`, segment 0's prepared source, which the SVI
  workflow already binds as its reference pad and `_sequence_ref_pad_hash` verifies
  (`src/video/comfy_workflow_backend.py`).

## 3. Smallest graph change (draft, not code)

### 3.1 A new workflow id, not 1.4.0

Propose `wan_animate2_drive_continue_i2v_v1` @ `1.0.0`, experimental. Reasons against `wan_animate2_drive_i2v_v1`
@ 1.4.0:

- `latest_spec_per_workflow` would make 1.4.0 the picker's engine for **every** driven clip;
- every plain driven clip would then pin the source picture as its first frame, an untested behaviour change;
- `WorkflowCompiler` has no way to drop a node when an input is absent, so one graph cannot be both.

### 3.2 Spec diff against drive 1.3.0

```
 workflow_id   wan_animate2_drive_i2v_v1  ->  wan_animate2_drive_continue_i2v_v1
 version       1.3.0                      ->  1.0.0

 node "7"   LoadImage   image: {{input.source_image}}  ->  {{input.identity_image}}
                        (still feeds reference_image and CLIPVisionEncode "8")
+node "24"  LoadImage   image: {{input.source_image}}
 node "10"  WanAnimate2ToVideo
+             continue_motion: ["24", 0]
              video_frame_offset: 0            (unchanged)

 binding source_image     input_image_path   description: first frame, pinned (the carried frame)
+binding identity_image   stage_config.source_preparation.prepared_image_path   required
```

All other nodes (1-6, 8, 9, 11-23), the controls, model files, launch flags, CK attention, keep-warm, geometry,
frame policy and readiness floors stay as in 1.3.0. Provenance says **not qualified**: the graph is no longer the
PR-VID-184 one. Versions 1.0.0-1.3.0 of the existing id stay byte-identical.

### 3.3 Supporting changes the graph needs

| File | Change | Why |
|---|---|---|
| `workflow_catalog_wan_animate2.py` | build the spec; `animate2_launch_attention` returns `ck` for it; declare it sequence-only | same runtime as 1.3.0 |
| `driving_frame_consumption.py` | accept `continue_motion` **only** when offset is literal 0, the revision is `6b747c04`, it loads `{{input.source_image}}` and `reference_image` loads `{{input.identity_image}}`; extend the rule text | today the draft graph is refused as "The graph seeks into the driving video" (**checked**). The existing 212 mutation test stays refused under this narrow shape. |
| `workflow_tasks.py` / `workflow_picker.py` | never eligible for a task, never listed | **checked** (simplified records): with the spec merely registered, its id sorts first and `choose_workflow("follow_clip")` picks it instead of the 1.3.0 workflow |
| `sequence_admission.py` (9b) | `identity_image` joins `SUPPORTED_REQUIRED_INPUTS`; segment 0 may not use this workflow | only a continuation segment has a carried frame |
| `comfy_workflow_backend.py` | extend the SVI pad hash check to `identity_image`; record it in `control_record` | the original must not change after admission, and `control_record.source_image` would otherwise name only the carried frame |
| `motion_alignment_preparation.verify_aligned_dispatch` (or its caller) | compare an aligned driver's subject with the identity image for this workflow | it compares with `input_image_path`, so an aligned driver would be refused on every continuation segment |

Optional, not part of the smallest change: save frames (`SaveImage`) instead of `SaveVideo`, so a driven → driven
chain carries a native PNG instead of a decoded mp4 frame.

## 4. Findings that change VUX-9b and section 7.1

1. **A workflow switch inside a sequence does not relaunch ComfyUI.** Section 7.1 says it does, because the warm-hold
   claim is keyed on the workflow. The hold is only taken after a standalone job; sequence segments run with
   `hold_runtime=True` and keep the process, and the one release is at the end. A segment whose attention profile
   differs from the running process then raises `ComfyStartupError` (`ComfyProcessManager._check_a14b_running_args`,
   `ComfyWorkflowVideoBackend._verify_required_launch_flags`). This is a code reading; the profile refusal itself is
   **checked**, the two-segment run was not simulated.

   | Workflow | Attention profile |
   |---|---|
   | Animate-2 drive **1.3.0**, A14B CK full picture 1.1.0 | `ck` |
   | Animate-2 drive 1.2.0 and prompt 1.2.0, TI2V-5B 480p 1.3.0 | none |
   | A14B 4-step 1.0.0 | `baseline` |

   So `ck` cannot follow or precede a non-`ck` segment: **TI2V-5B ↔ Animate-2 1.3.0** and
   **Animate-2 prompt mode ↔ 1.3.0** would fail. 9b should release and relaunch at a segment boundary when the
   profile or required flags differ (this is what 7.1 already assumes and budgets, about 60 s). Without that, every
   pairing needs matching profiles: a pinned TI2V-5B → driven shot would need a non-`ck` continue graph, while
   drive 1.3.0 → continue needs `ck`. The continue workflow (`ck`) following drive 1.3.0 needs no relaunch.
2. **Animate-2 prompt mode is not image-to-video.** In "driven, then prompt", the seam is pinned for TI2V-5B and A14B
   only. A prompt-mode second shot is reference-only, so Stage A's prompt-mode arms would test an unpinned seam in
   both orders, unless prompt mode gets its own continue variant (or the arm is dropped).
3. **"The previous segment's tail frames"**: the node uses one frame. Passing a tail adds nothing.
4. **The GPU-memory floor may refuse the second segment after a switch.** The backend skips that check only for the
   same workflow id and version on the warm process (`owned_warm_reuse`), because a resident model is barely counted
   as PyTorch's memory. Drive 1.3.0 → continue is a different id with the **same models** resident, so the check
   (10,000 MiB, `src/video/workflow_readiness.py`) runs and could block. Not verified without a GPU run. 9b or the
   9d build should judge reuse by model files and launch profile, or release first.

## 5. GPU check plan (for the orchestrator to schedule)

**When:** after the continue workflow and 9b's driver block are merged. Driven → driven needs no engine pairing, so it
does not wait for 9c. **Needs the owner's OK at the time.** It is smaller than, and comes before, the continuity arm of
VUX-9e Stage B.

**Inputs:** SFW sources only (`subject_a`, `subject_b` or stock frames, never the output library). Open and look at
every source and driver before queueing. One walk and one gesture driver, each at least 161 frames at 24 fps (6.7 s)
and SFW. Same seeds and prompts across arms, 480x832, 81 + 81 frames.

| Clip | Subject, driver | Second segment |
|---|---|---|
| 1 | A, walk | control: drive 1.3.0, carried frame as reference (9b's default) |
| 2 | A, walk | continue workflow |
| 3 | B, gesture | control |
| 4 | B, gesture | continue workflow |

Run 1 and 2 first; go on to 3 and 4 only if clip 2 passes the pin check. About 13 minutes a clip, about an hour in all.

**Measure (CPU):** SSIM and PSNR of segment 2's frame 0 against the carried PNG; the frame difference across the join
against the median within a segment; identity of the last frame against the original; peak VRAM, minimum free RAM and
wall time.

**Owner rates:** the join (none / slight / jump), same person across the whole clip, motion natural, keep.

**Pass:** in both continue clips the join is "none" or "slight", the person is the same, and neither is worse than its
control.

**Stop rules:** out-of-memory or another error, a crash, any `nvlddmkm` event, a job past its wall-clock timeout; any
node or startup error (no retry); clip 2's first frame visibly unlike the carried frame. Peak VRAM and the host-RAM low
are recorded, not stops (owner rule 2026-11-28, `docs/Subsystems/Testing/TESTING_AND_CI.md` section 11d).

## 6. Risks and effort

| Risk | Note |
|---|---|
| The pin is conditioning, not a copy | VAE round trip and 10 distilled steps; measured in section 5. |
| Pose mismatch at the seam | If the carried pose differs from the driver's pose, expect a fast move in the first few frames instead of a cut. Most likely in prompt → driven. |
| Original and carried frame disagree | Position or framing in the original may pull the shot back ("morphing"). `reference_image_strength` is the only existing knob. |
| Colour and contrast drift | Driven → driven carries a decoded mp4 frame, re-encoded each segment. |
| Runtime profiles and readiness | Section 4, items 1 and 4. Without a fix, TI2V-5B → continue (`ck`) fails, and the GPU check may block drive → continue. |
| Experimental node | `is_experimental=True` upstream. The consumption rule stays tied to the revision that was read. |
| Quality unknown | This repository has never run `continue_motion` on Animate-2; the earlier spikes only noted that it exists. |

**Effort.** The catalog spec, consumption rule, eligibility guard and tests: **1 session**, CPU only. The admission,
hash and aligned-dispatch rows of 3.3 sit in files 9b owns: do them in or after 9b. The two switch fixes in section 4
(items 1 and 4) add about half a session to 9b. Execution class Architectural; Claude Code Opus 5.5 High (as the design
assigns VUX-9d); Codex GPT-6.1 Sol High.

**Build tests:** the new graph equals 1.3.0 except node 7, node 24 and `continue_motion`; older versions
byte-identical; consumption accepted only for that exact shape and revision; Follow a driving video never selects or
lists the new id; launch attention `ck`; a fake-backend sequence shows the identity path is segment 0's prepared
source, hash-checked, and the carried frame is the anchor.

**Stop condition for the build:** if the consumption rule cannot be verified for the exact graph, or the change would
need admission or NJR changes beyond 9b's stated ones, return to the owner.
