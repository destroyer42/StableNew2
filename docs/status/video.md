# Status: video

Part of `STATUS.md`; the rules in its "Keeping this file true" cover this file.

**Video** (`docs/Subsystems/Video/VIDEO_PIPELINE.md`)

- Make Video default: A14B full picture with Comfy Kitchen attention (`wan22_i2v_a14b_4step_full_picture_v1` 1.3.0); `wan22_i2v_a14b_4step_full_picture_standard_v1` is the fallback. Neither is ledger-qualified.
- Driving video: Wan-Animate-2 1.6.0 (owner-approved 2026-12-19), 121 frames, by owner pin (PR #741). TI2V-5B is 1.7.0; the two-shot driven shot stays 81 frames. Follow a whole driver (PR #742) is opt-in, not GPU-verified. ComfyUI 0.48.2 is live (2026-12-16) and its run copies are the picker versions (2026-12-17); 0.38.0 versions stay selectable as the rollback.
- GPU-BATCH-1208 (not rated): TI2V-5B 1.5.0 at 121 frames (152 s), Animate-2 at 121 frames (553 s), A14B 4-step at 832x832 (267 s) and 720x1280 (398 s) through batch-only candidate
  workflows; all completed, peak VRAM 11.7 GB or less.
- Fun Control Canny and Pose are experimental; in blind rating pose beat Canny and Animate-2 beat both. Wan-Move (PR 896): drawn paths compile to point tracks; a hidden experimental workflow; GPU pilots have run, and the first (15 Dec) did not pass.
- LTX-2.5 (silent) is an option, never the default; non-explicit clips only (licence accepted once; explicit words are refused at Queue). HunyuanVideo 1.5 is retired. SVI stays experimental (ranked last).
- Multi-shot sequences, Storyboard takes and two-shot clips: `docs/Subsystems/Video/STORYBOARDS.md`. Motion-driven takes: PC and phone controls built, not run on the GPU; four mixed clips made through the Storyboard code on 2026-12-13 were all kept, joins "partly" in 3 ([STORY-MIX](../work_packages/STORY-MIX_prompt_and_motion_takes.md)).
- Smoothing (RIFE) is on by default for every job; an explicit off wins. Trim, loop and SeedVR2 upscale are off by default.
- Limits warn (LIMITS-VIDEO): TI2V-5B, A14B, SVI and LTX-2.5 take up to 241 frames, Animate-2 121, and a batch over 25 sources queues. Copied versions warn too (PR 895): TI2V 1.8.0, Animate-2 prompt 1.5.0, Fun canny 1.3.0, A14B 1.9.0; not run on a GPU.
- Up to two helper LoRAs on A14B single clips, sequences, storyboards and two-shot clips ([LIM-SEQ](../work_packages/LIM-SEQ_helper_loras_in_sequences.md): a sequence run passed 2026-12-05).
- The phone's Continue can change or clear helpers (none means none), and a phone pack run can set the global prompts for that run only. Motion Library, Harvest Motion and conditioning preview. A phone run can add per-row prompt variations, by hand or AI, for that run only (GW 21).
- Align Motion is on by default where supported; "Queue without lining up" turns it off, and a failed line-up warns and queues unaligned. Its effect on motion is unverified: `docs/runbooks/motion_alignment.md`.
- Video jobs show the ComfyUI phase, sampling step and ETA on the desktop and phone (UX-315); fake-socket tested, not yet seen on a live ComfyUI.
- The eval kit (`docs/runbooks/video_eval_kit.md`, headless: `tools/acceptance/eval_suite_acceptance.py`) gives review evidence, never a promotion.

## Next

- ANIM-LONG join sitting is invalid ([result](../work_packages/ANIM-LONG_follow_whole_driver.md)); CONT-3 not shown; [CONT-4](../work_packages/CONT-4_continue_returns_to_original_picture.md) rejected; CONT-5: driven clips pass; CONT-6 (section 10): none passed.
