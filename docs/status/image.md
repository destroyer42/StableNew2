# Status: image

Part of `STATUS.md`; the rules in its "Keeping this file true" cover this file.

**Image** (`docs/Subsystems/Image/IMAGE_PIPELINE.md`, `docs/Subsystems/Image/MODEL_PROFILES.md`)

- Forge is the default backend; the managed ComfyUI can be the default instead (SDXL and Qwen-Image txt2img only; new SDXL jobs there get Forge's global prompts and prompt optimizer in every stage, older ones replay as written); A1111 is the rollback path.
- Profiles: SDXL, FLUX.2 Klein 4B, Z-Image-Turbo (FP8 and bf16, locked recipe, up to two pinned LoRAs), Qwen-Image, FLUX.1 dev/schnell, Ideogram 4. Physical qualification is mostly absent.
- Z-Image defaults: img2img denoise 0.6; re-work face and hand 0.5; the owner's packs run face 0.2 with the hand pass off.
- GPU-BATCH-1208 (2026-12-08, not rated; local `qual\gpu-batch-1208\RESULTS.md`): completed Klein 9B (still `NO_GO_RESOURCE_RISK` with a warning), FLUX.1 dev Q4_K_S at
  30 steps, Z-Image + face ADetailer (free RAM fell to 1.2 GB), Qwen-Image 1328, Ideogram 4 at 1024. Ideogram 4 at 1536 ran out of VRAM (1.85 GiB short). Z-Image refuses a weighted prompt.
- Not re-run on the GPU since MODEL-FIX: juggernautZ fp8. flux3Klein int8 is an unsupported layout.
- Approved image limits warn instead of refusing: Z-Image masked edits and outpaint, other FLUX.1, Ideogram 4 and Qwen-Image sizes, other FLUX.1 steps and guidance, Diffusers low VRAM. Only FLUX.1
  30 steps (passed) and Ideogram 4 1536 (out of VRAM) have run on the GPU.
- Default upscaler `4xUltrasharp_4xUltrasharpV10`; the host-RAM unsafe band starts at 4.3 MP.
- SDXL ControlNet (OpenPose, Canny, Depth; real-model output unqualified). New ADetailer jobs change only detected regions and need the Forge companion extension (`-SyncOwnedExtensions`).

## Next

- IMG-BAKEOFF analysed ([stage B results](../work_packages/IMG-BAKEOFF_stage_B_results.md)); its extra screens await the owner.
- CL-1 character record on InstantID; InstantID colour check; IDENT-SCREEN (stage I rated: Qwen-Edit Q1; A14B clips rated 2026-12-13: Q1 and A3 tie, 6 of 6 each); helper screen D rating; LIM-VIDEO contact sheets.
- GPU checks: Klein two-reference edit (needs a package first); Z9 BF16 LoRA host-RAM margin (passed 2026-12-07, free RAM 0.01 GB once).
- Not run: LIM-IDEO part 2.
