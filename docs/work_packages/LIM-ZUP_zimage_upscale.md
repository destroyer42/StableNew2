# LIM-ZUP: Z-Image upscaler-model upscale (FP8 v6, full precision v4)

Status: closed

Status: **code done 2026-12-05; GPU run done 2026-12-05 (6 of 6) and all six pictures rated good; two flags from the run (1896x1896 instead of 2048x2048, host RAM 0.01 GB on one bf16 job): the size is fixed by #724, the RAM observation is documented and open** (section "Result (2026-12-05)" at the end). Limits audit item 3 remainder, limit Z3 "upscale"
(`docs/assessments/2026-11-30_LIMITS-AUDIT_self_imposed_limits.md`). Profile text: `docs/Subsystems/Image/MODEL_PROFILES.md`
section 2.2h. The GPU plan below needs the owner's go-ahead for this exact plan (`tools/qualification/README.md`),
StableNew closed, and the PCIe link confirmed at x16 Gen4 first (`docs/Subsystems/Runtime/DIAG-GPU-160_PCIe_Gen4_Resolution.md`).

## What changed

Z-Image Turbo pictures could not be enlarged: every upscale request was refused with `stage_unsupported`. The refusal was
wider than it needed to be. Forge's extras upscale (`/sdapi/v1/extra-single-image`, the stage's `single` mode) runs an
upscaler model over the picture's pixels. It does not load the Z-Image checkpoint, does not sample and does not read the
prompt, so none of the reasons the profile refuses diffusion paths apply to it.

Admitted from `z_image_turbo_fp8_scaled` v6 and `z_image_turbo_bf16` v4:

| Chain | Source pictures | Notes |
|---|---|---|
| `["upscale"]` | exactly 1 existing picture | Review re-work, phone |
| `["txt2img", "upscale"]` | none | a fresh job |
| `["txt2img", "adetailer", "upscale"]` | none | fresh job, ADetailer as before |
| `["img2img", "upscale"]` | exactly 1 | re-work, then enlarge |
| `["img2img", "adetailer", "upscale"]` | exactly 1 | |
| `["adetailer", "upscale"]` | exactly 1 | |

Rule: one trailing `upscale` is stripped and the remainder is judged by the version's existing chain rules
(`zimage_modes_admit_chain`). An empty remainder is the upscale-alone case.

Still refused, each with a reason in the operator's words:

- **Hires fix** (`enable_hr`): it re-samples the picture with the checkpoint.
- **Diffusion upscale** (the upscale stage's `img2img` mode): it re-samples at the larger size. **Follow-up, not
  admitted here**; see the end.
- A **Latent** upscaler name in the single mode: it needs the checkpoint (hires-fix family).
- An upscale that is not the last stage (`["upscale", "adetailer"]`, `["txt2img", "img2img", "upscale"]`).
- Any stored v1 to v5 / bf16 v1 to v3 record: the new mode is a new version (`replace(...)`, `modes + ("upscale",)`); old
  versions are untouched and keep refusing. Fresh work freezes the new version (`latest_zimage_profile`).

### Design decisions

1. **No sampling lock on the upscale stage.** The lock (`ZIMAGE_TURBO_LOCK`) records a sampler recipe. A pixel operation
   has none, so the lock is judged only on the chain's sampling stages (`zimage_chain_samples`). An upscale-only job
   carries generic NJR sampler defaults (Euler a, 20 steps) that are never sent; judging them would refuse every
   upscale-only job for values nothing reads. `validate_zimage_njr` and `validate_profile_intent` skip the sampler and
   prompt checks when the chain has no sampling stage.
2. **A new version, not a widened one.** Frozen jobs record `{"id","version"}`; widening v5 would change what a stored v5
   job means. v6 and bf16 v4 add exactly one mode.
3. **The shared preflight stays model-independent.** `operation_compatibility` reads the policy's `modes`; it learns the
   trailing-upscale rule (`final_upscale`) and names no model or family.
4. **Backend remains final authority.** `ForgeWebUIImageBackend._validate_zimage_upscale_request` re-validates the stage
   against the job's chain, the version's modes and the upscale settings, independently of the compile.
5. **No checkpoint work for an upscale-only job.** `_before_dispatch` returns early for a Z-Image upscale stage (no
   checkpoint or module selection, no `/options` readback). Evidence records `checkpoint_run=False` and the three
   parameters actually sent (`upscaler`, `upscaling_resize`, `upscale_mode`), so no recipe is claimed for a pixel operation.
6. **GUI**: `zimage_optional_control_projection` leaves the upscale card enabled for a Z-Image checkpoint (the card is
   still greyed on versions without the mode).

## Upscale path inventory

| Path | Where | Z-Image result now |
|---|---|---|
| Extras upscale, `upscale_mode="single"` | `Pipeline.run_upscale_stage` to `client.upscale_image` to `/sdapi/v1/extra-single-image` | **admitted** (v6, bf16 v4) |
| Diffusion upscale, `upscale_mode="img2img"` | the same stage, img2img branch | refused; follow-up |
| Hires fix, `enable_hr` | txt2img config | refused with reason |
| Latent upscalers in the single mode | upscaler name | refused with reason |
| Review re-work `["upscale"]` and chains ending in it | `ReprocessJobBuilder` to `compile_njr` | admitted, freezes the new version |
| Phone prompt tweak and other re-works | `reprocess_admission` | unchanged except the above |
| Planned packs, Learning, Base Generation | `stages` list of the policy | upscale offered after txt2img via `FeaturePolicy(upscale, stages=(txt2img,))` |
| Other models (SDXL, Klein, Qwen, Ideogram) | not touched | unchanged (tests assert it) |

Admission layers, outermost first: `assess_operation`/`assess_njr` (shared preflight), `validate_zimage_njr`,
`validate_profile_intent`, `ForgeWebUIImageBackend.validate_njr_intent` and `_validate_request`, `_before_dispatch` and
`execute` evidence, `require_image_admission`.

## Tests (offline, CPU only)

`tests/pipeline/test_zimage_upscale.py` drives the executor path (NJR, backend `execute` against a mocked Forge client, the
real `Pipeline.run_upscale_stage`):

- (a) upscale alone on an existing picture: request is the extras upscale with the upscaler and resize, no
  denoise/sampler/steps, no checkpoint selection, no `/options` read, no txt2img or img2img call, evidence
  `checkpoint_run=False`; exactly one source picture required; no prompt needed.
- (b) txt2img then upscale, and txt2img + ADetailer then upscale: the txt2img stage is locked as before, then the extras
  upscale; every earlier stage is judged exactly as before.
- (c) img2img then upscale: the img2img stage is locked (shift on the request), then the extras upscale.
- Old-version refusal at every gate (stored v5 and bf16 v3 keep refusing; a stored older job replays unchanged).
- Hires refusal (alone and with the upscale), diffusion-upscale refusal at compile and at every later gate, Latent
  upscaler refusal, upscale-not-last refusal.
- Other models' upscale requests do not change.

Updated for the new "latest" versions: profile, policy, preflight, Review reprocess, GUI projection and golden NJR tests.

## GPU plan (not run)

Goal: confirm the admitted chains run end to end on managed Forge for both files, and measure what an upscale costs on
this machine. The profile stays `not_gpu_qualified`; the run is evidence, not qualification.

Source pictures (owner picks; copied into the study folder, never modified): **A** a Z-Image picture at 1024x1024.
Upscaler: the owner's usual (default `4xUltrasharp_4xUltrasharpV10` since UPSCALE-OD; it was `R-ESRGAN 4x+`, not installed then), resize 2.0 (so 2048x2048 from A).

**One run per chain, per file** (FP8 v6 first, then BF16 v4, so the model loads twice):

| # | Chain | Per file |
|---|---|---|
| 1 | `["upscale"]` on picture A (Review re-work) | 1 |
| 2 | `["txt2img", "upscale"]` (fresh job, fixed seed and prompt) | 1 |
| 3 | `["img2img", "upscale"]` on picture A (denoise as the owner chooses, one value) | 1 |
| | **Total** | **6** (3 FP8, 3 BF16) |

(`["txt2img", "adetailer", "upscale"]` is not in the plan: ADetailer's own qualification is separate and the extras stage
is independent of it; the code tests cover the chain. Add it only if the owner asks.)

Recorded per run (`tools/qualification/README.md`; recorded, never stops):

- **peak VRAM** (nvidia-smi sampling during the run),
- **lowest free host RAM**,
- **wall time** (queued to completed, and the upscale stage alone),
- **output size** (pixels and bytes of the final file),
- the frozen profile reference, the request the executor sent (from the evidence block) and that no checkpoint was
  selected for run 1.

Expected from the design: run 1 does not load the Z-Image checkpoint at all (VRAM is the upscaler model's), so it should be
the cheapest. Runs 2 and 3 include the sampling stage plus the extras upscale on a freshly loaded checkpoint; the question
is whether Forge unloads or contends between the two (peak VRAM and time of stage two answer it). These are expectations,
not measurements.

Time estimate: managed Forge start and stop twice (about 2 x 2 to 3 min), model load once per file, three short jobs per
file; about 12 to 18 min of GPU, plus the owner's look at six pictures.

Accept: all six jobs complete; the output is the expected size; the evidence names v6 or bf16 v4; run 1 shows
`checkpoint_run=False`. Reject and report: any fault, any host-RAM or VRAM exhaustion, a visibly broken picture.

## Follow-up: diffusion upscale (not admitted)

The upscale stage's `img2img` mode (a re-sample at the larger size, tiled or not) is a different operation from the
extras upscale: it runs the checkpoint, so it falls under the sampling lock and an img2img denoise that no qualified range
exists for (`MODEL_PROFILES.md` 2.2g). It needs its own work package: tile and denoise evidence from a GPU run, a decision
on the lock's shift for a larger canvas, and the VRAM ceiling at 2x. Until then it is refused with a clear reason, at the
compile and at the backend.


## Result (2026-12-05)

**Run:** 6 of 6 completed (harness `zup_run.py`, managed Forge started twice: FP8 v6, then bf16 v4). `R-ESRGAN 4x+` is not an upscaler on this Forge (its list: Lanczos, Nearest, 4xUltrasharp_4xUltrasharpV10, ESRGAN_4x), so the first attempt got an HTTP 500 AssertionError in 3 s; the run was repeated once with 4xUltrasharp_4xUltrasharpV10 at resize 2.0 on LIM-IMAGE source A (1024x1024). Evidence: `C:\Users\rob\qual\gpu-batch\zup_run`; the sitting key is in `C:\Users\rob\qual\gpu-batch\_key_images`.

| Job | FP8 v6: wall s / peak MiB / low RAM GB | bf16 v4: wall s / peak MiB / low RAM GB |
|---|---|---|
| upscale alone | 11.8 / 11,372 / 26.4 | 11.2 / 11,073 / 26.3 |
| txt2img + upscale | 71.6 / 11,746 / 10.9 | 71.3 / 11,974 / 0.01 |
| img2img + upscale | 48.4 / 11,695 / 2.5 | 45.4 / 11,966 / 5.1 |

**Rating** (sitting `lim-zup-upscale`, six pictures, one enum "Upscaled quality"): all six "good" (sharp and clean), no notes, no difference between FP8 and bf16 or between the three modes, nothing broken. The sitting has no key (an `answer_file` sitting never has one), so it cannot be recorded as an outcome.

**Flags, not answered by the rating:**

1. Every final picture was 1896x1896, not 2048x2048 (resize 2.0 of 1024): the unsafe-band downgrade cut it. **Fixed by #724**, which makes 4xUltrasharp the default upscaler and admits a true 2048 upscale; that has not been re-run on the GPU.
2. Host RAM fell to 0.01 GB on the bf16 txt2img + upscale job, which meets this plan's reject criterion ("host-RAM exhaustion"). #724 documents the host-RAM risk; the observation itself is not resolved and the profile stays `not_gpu_qualified`.

The five other jobs kept more than 2.5 GB free; the plan's "accept" line is therefore met on the six completions and the broken-picture test, and not met on RAM for one job.
