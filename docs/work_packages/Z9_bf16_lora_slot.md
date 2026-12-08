# Z9: the full-precision Z-Image profile gets the FP8 line's LoRA slot

Status: closed

Audit item Z9 (`docs/assessments/2026-11-30_LIMITS-AUDIT_self_imposed_limits.md`). The owner approved the code and the
GPU check on 2026-12-07. Execution class: Standard. Controller Surface Assessment: no controller code is touched.
Validation: focused Z-Image tests, then the PR gate; hosted CI is the full suite.

Status 2026-12-07: code done; **the GPU check passed** (mechanics only; run record at the end).

## What changed

- `z_image_turbo_bf16` v5 is v4 plus the LoRA rules of FP8 v3 on, copied from `ZIMAGE_PROFILE_V3`: `max_loras = 2`, the two
  pinned files (`src/assets/zimage_lora_pins.py`), 0.4 to 1.0 each, 1.4 together, the same refusals. Fresh full-precision
  work freezes v5; v1 to v4 are unchanged for stored work.
- Marked `not_gpu_qualified; lora_not_gpu_qualified`, and the model note says the LoRA slot has not been run. A passing
  check below shows that Forge applies the files; as on FP8 it is not a qualification, so the marking stays.
- The LIM-IMAGE harness now expects bf16 v5. The IMG-BAKEOFF plan reads the live profile reference, so a bake-off digest
  that includes the full-precision file changes with this version and must be printed again before a run.

## The GPU check

`tools/qualification/zimage_bf16_lora/`. Eight txt2img pictures at 1024x1024 through `JobService` and the canonical
runner on **one** managed Forge:

| Arm (run order) | LoRA tags | Pictures |
| --- | --- | --- |
| control | none | 2 |
| first-08 | `NSFW_master_ZIT_000017532` 0.8 | 2 |
| second-08 | `ZPenisv2` 0.8 | 2 |
| both-07 | both at 0.7 | 2 |

Two subjects, both adults fully dressed (a lighthouse keeper in a raincoat, seed 20261207; a baker in jacket and apron,
seed 20261208). The pinned files are anatomy LoRAs: this check has no anatomy or explicit arm, no sitting, and judges
nothing by eye.

**Pass rule:** all eight complete; no out-of-memory or device-loss line (job error or Forge log); every LoRA picture
differs from the control at its own prompt and seed by a mean of at least 5.0 per RGB channel (0 to 255; the FP8
mechanics run measured 24 to 48, `docs/work_packages/ZIMAGE-LORA_qualification.md` section 5.1).

**Recorded per picture:** status, wall time, peak VRAM, lowest free host RAM (telemetry CSV), the difference from its
control, Forge's `[LORA]` log records and the backend's served-file check. Forge may log nothing when the LoRA set did
not change since the previous picture. The first picture's time includes the model load.

**Safety:** the run refuses while StableNew (port 47631) or anything on the managed Forge's port is up, or when the
folder already holds a run. It waits up to 120 s for Forge to list the checkpoint, stops the run on out-of-memory,
device loss or a job timeout, and starts and stops only its own Forge.

### Dry run 2026-12-07

Run offline from the work branch: 8 jobs compiled and admitted on `z_image_turbo_bf16` v5, written to
`C:\Users\rob\qual\z9\study\plan.json`. The managed launch profile resolved (port 7871), and the checkpoint, encoder,
VAE and both LoRA files are on disk at their pinned sizes (hashes are checked by the backend at dispatch).

Plan digest: `d654b49d46f393e4fc2c3936d64a4664744c630f6448723a6009988f1a1657ef`

### Run command

Close StableNew and any Forge or ComfyUI, confirm the GPU link width, then from a checkout that holds this code:

```powershell
C:\Users\rob\projects\StableNew-main\.venv\Scripts\python.exe -m tools.qualification.zimage_bf16_lora --run --plan-digest d654b49d46f393e4fc2c3936d64a4664744c630f6448723a6009988f1a1657ef
```

It writes `results.json`, `report.md`, `report.json`, `telemetry\` and `forge_logs\` into
`C:\Users\rob\qual\z9\study` and exits 0 on a pass, 5 on a failed check, 2 if it stopped early, 3 at the guards and 1 on
a refusal. `--report` rebuilds the report. Retire the harness once its result is recorded here.

## Run record 2026-12-07: PASS

Run by the orchestrator from a detached checkout of origin/main `ad33b127` with the plan digest above, StableNew closed
after an empty queue, GPU link x16 (max x16) Gen 4 after a reboot (the GPU had been lost while idle earlier that day; the
driver refused to run then). Exit 0. Evidence: `C:\Users\rob\qual\z9\study\` (`report.md`, `results.json`,
`telemetry\`, `forge_logs\`).

| picture | status | seconds | peak VRAM MiB | lowest free host RAM GB | mean diff from control |
|---|---|---|---|---|---|
| keeper control | completed | 44.8 (includes the load) | 10,844 | 8.46 | - |
| baker control | completed | 17.2 | 10,830 | 2.93 | - |
| keeper, first LoRA 0.8 | completed | 17.9 | 10,254 | 3.07 | 19.6 |
| baker, first LoRA 0.8 | completed | 16.3 | 10,260 | 3.01 | 33.9 |
| keeper, second LoRA 0.8 | completed | 15.9 | 10,436 | 3.25 | 29.7 |
| baker, second LoRA 0.8 | completed | 21.6 | 10,296 | **0.01** | 45.9 |
| keeper, both 0.7 | completed | 17.9 | 10,212 | 0.84 | 45.5 |
| baker, both 0.7 | completed | 16.4 | 10,212 | 1.06 | 51.0 |

- All eight completed; no out-of-memory error, device loss or retry. Every LoRA picture differs from its control by 19.6
  to 51.0 (pass line 5.0), in the FP8 run's range.
- Forge logged each file loaded into the UNet with every key applied (180 keys for the first file, 240 for the second,
  `skipped 0 keys`, `on_the_fly = False`), at the planned weights.
- **Host RAM:** free host RAM fell to 0.01 GB once and below 1.1 GB three times. Nothing failed, but the margin is gone on
  this machine with the full-precision file and LoRAs patched in (the controls stayed at 2.9 GB or more). The version keeps
  its `not_gpu_qualified; lora_not_gpu_qualified` marking; a soak or a RAM limit record is the next step if this slot is
  to be relied on.
- Not judged: anatomy, image quality. No sitting.
