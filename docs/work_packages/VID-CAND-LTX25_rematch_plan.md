# VID-CAND-LTX25 rematch: should LTX-2.5 replace the Make Video default?

Status: closed

Status: **complete. Run on 2026-11-28 as approved by the owner (2 smoke and 36 clips, no stop rule) and ranked blind
the same day: by the rule below LTX-2.5 stays a selectable option (keep 0.75; stability 0.47, below the 0.50 floor).**
Results: [VID-CAND-LTX25](VID-CAND-LTX25_ltx25_candidate.md) section 7. The text below is the plan as approved.

## The question

On the same pictures and prompts, does the owner prefer LTX-2.5 (silent) enough to start Make Video on it instead of
the current default, `wan22_i2v_a14b_4step_full_picture_v1` 1.1.0 (Wan2.2 A14B, Comfy Kitchen "CK" attention)?

## What the first comparison does not answer

- It ran A14B full picture **1.0.0** (standard attention), the default when the run started. The default became 1.1.0
  (CK) later that morning. CK was about 27% faster once loaded at 480x832, so LTX-2.5's 107 s against 127 s would not
  hold; roughly 93 s is expected for A14B. The two have not been timed side by side.
- CK's quality was close to standard attention (VID-FRAME section e: likeness and stability the same in nine pairs,
  motion the same in seven), so the quality result probably carries over. It was not tested against LTX-2.5.
- Only 9:16 pictures: LTX-2.5 has one tall and one wide size today.
- Likeness and stability were ties on all nine pictures; only motion differed. One seed.
- No question asked whether the clip followed the prompt (the owner's note: an unasked camera zoom), or which clip
  the owner would keep.

## Owner decisions before any work

1. **Could the answer ever be "yes"?** A default switch means every Make Video job starts on a model whose license
   bans sexually explicit content. StableNew would warn and not check (owner, 2026-11-28). If LTX-2.5 should stay
   opt-in whatever the quality, skip this rematch: the selectable option already covers it.
2. **Picture shapes.** The labelled safe-for-work pictures are all tall (9:16 and 3:4). Recommended: run those now.
   Square and wide pictures need a new labelling sitting first; ask for it only if such pictures are made often.
3. **Rating load.** 18 pictures x 5 questions = 90 rankings of two clips. Recommended as the smallest set that can
   show a clear preference.

## Design

| | A (default) | B (challenger) |
|---|---|---|
| Workflow | A14B full picture 1.1.0 (CK) | LTX-2.5 distilled silent 1.1.0 |
| Size for a 9:16 picture | 480x832 | 768x1344 |
| Size for a 3:4 picture | 544x720 | 896x1152 |
| Length | 81 frames at 16 fps | 121 frames at 24 fps |

- **Pictures:** 18 from the owner-labelled safe-for-work set, none used on 2026-11-28 and none marked flawed: 14 at
  3:4 and 4 at 9:16, mixing full body, half body and portrait. All were opened and hash-checked on 2026-11-28; four
  labelled pictures were left out as an extra precaution.
- **Prompts:** one motion each, non-explicit, locked-off camera stated, weighted toward harder motion (walk, turn,
  two-step actions) since motion is where the models differed. Same prompt and picture in both arms.
- **Settings:** one new seed, smoothing and upscaling off, one attempt per clip, 36 clips, arm by arm (CK needs its
  own ComfyUI launch).
- **Host:** idle PC (no test runs or other GPU jobs); StableNew, Forge and ComfyUI closed.

Questions 1 to 5 and the smoke step are unchanged by the build.

**The licence confirmation:** LTX-2.5 jobs need the operator's confirmation that source and prompt are not sexually
explicit. The runner records the owner's, and only once the owner approves the frozen plan.

## Rating

One blind ranking sitting on the phone, clips A and B per picture, ties allowed:

1. Looks like the source
2. Stable (no warping)
3. Better motion
4. Did what the prompt asked, with nothing unasked
5. Which would you keep?

Notes: any identity change or missing action. Blinding is partial (size and frame rate hint at the model). Submit
before browsing the clips in the Review tab. No agent fills the sheet or reports per-arm observations first.

## Decision rule, fixed before the run

Share = LTX-2.5's part of the 18 pictures on one question, ties split.

| Result | Meaning |
|---|---|
| "Keep" share at least 0.72 (13 of 18) **and** likeness, stability and prompt each at least 0.50 | Eligible to be proposed as the default |
| "Keep" share 0.50 up to 0.72, or one of the other three below 0.50 | Stays a selectable option |
| "Keep" share below 0.50 | A14B stays; no change |
| Any out-of-memory, host commit at or above 0.95, or more than one identity break | Not ready, whatever the shares |

13 of 18 is about a 1 in 20 chance for a coin flip, so a smaller lead is not read as a preference. Motion is reported
but does not decide on its own. Results by shape (13 and 5 pictures) are descriptive only.

**Speed and memory** are reported, not gated: first clip and warm median per arm, peak VRAM, host commit and available
RAM. LTX-2.5 output is larger, so the times compare the workflows as shipped.

**If eligible**, switching is still a separate owner decision and package: a default must be an approved workflow
version, and landscape, square and 121-frame cases would need their own evidence. Start-and-end-image and pose or
driving-video work use other workflows and are not changed by a default switch.

## Work needed, in order

1. **LTX-2.5 full-picture sizes (code, no GPU).** A new version of both LTX-2.5 workflow ids that picks the size by
   source shape, each side a multiple of 64 (two-stage latent) and about 1.03 MP: 768x1344, 832x1216, 896x1152,
   1024x1024, 1152x896, 1216x832, 1344x768. Add the crop warning. Published versions stay unchanged. Build it on the
   1.0.1 warning wording and the selectable-option package, not beside them.
2. **Eval tooling (code, no GPU).** The sheet and scoring in `tools/qualification/vid_cand_ltx25/threeway.py` already
   handle two arms, but their three questions are fixed in code: add questions 4 and 5. Rehearse the phone sitting on
   dummy clips.
3. **Run plan.** Frozen suite (hashes, prompts, seed) and a dry preview; the owner approves that exact plan.
4. **GPU smoke.** One cold and one warm LTX-2.5 clip at 896x1152, the size not yet run. Go on only if both complete.
5. **The 36-clip run,** then verification, the sitting, scoring and the record.

**Stop rules:** device loss, out-of-memory or any retry; host commit at or above 0.97, available RAM below 0.25 GiB or
headroom below 1 GiB. No rerun inside the frozen plan.

**Time (estimate, not measured):** about 1 to 1.5 hours of GPU. LTX-2.5 already peaked at 11,925 of 12,282 MiB;
896x1152 has the same pixel count as 768x1344, so similar use is expected.

## Package notes

- **Execution class:** Standard (a new workflow version and eval tooling), then an owner-authorized physical run.
- **Model recommendation:** Claude Code Sonnet 5.5 High; Codex GPT-6.1 Sol High.
- **Files:** `src/video/workflow_catalog_ltx25.py`, `src/video/workflow_warnings.py` wiring for the crop warning,
  `tools/qualification/vid_cand_ltx25`, their tests, VIDEO_PIPELINE and the work-package record.
- **Exclusions:** end frame, pose or driving control, audio, LoRA, upscaling, any default or governance change.
- **Evidence boundary:** a screening preference on the owner's tall pictures. Not a qualification claim.

Related: [VID-CAND-LTX25](VID-CAND-LTX25_ltx25_candidate.md), [VID-FRAME](VID-FRAME_full_picture_clips.md).
