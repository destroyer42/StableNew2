# LIM-IDEO: Ideogram 4 aspect sizes at about 1 MP (limit I1)

Status: open

Status: **code done 2026-12-05; GPU part 1 run 2026-12-05 (6 of 6, VRAM rule passes), the owner's rating of the six pictures is pending; part 2 (1536 and 2048) not run** (section "Result (2026-12-05)" at the end). Origin: `docs/assessments/2026-11-30_LIMITS-AUDIT_self_imposed_limits.md`
section 4.4 (I1) and section 6 item 8. Not in scope: sizes above 1 MP (1536, 2048: a GPU trial only, below), counts, steps,
negative prompt, LoRA, img2img (I2 to I8), and any change to the residency or memory logic.

## Before

Ideogram 4 NF4 (`diffusers_ideogram4_profile.py`, profile `ideogram4_nf4_diffusers` v1) admitted five sizes, none above
1024 on a side: 1024x1024, 768x1024, 1024x768, 768x768, 512x512. They are the sizes PR-IMG-110R measured and PR-IMG-120
enabled. The vendor card allows any multiple of 16 from 256 to 2048, so the limit was a measurement boundary, not a model
limit. A phone or GUI size such as 1344x768 or 1216x832 was refused at compile time with "outside the tested sizes".

## Design

**A new profile version, not an edit.** `IDEOGRAM4_PROFILE_V2 = replace(IDEOGRAM4_PROFILE_V1, version=2, geometries=...)`,
following how LIM-IMAGE added Z-Image FP8 v5. v1's field values are unchanged (a test pins its five sizes), so every stored
job that froze `{"id": "ideogram4_nf4_diffusers", "version": 1}` validates and replays exactly as before.

| Version | Sizes | Frozen by |
|---|---|---|
| v1 | 1024x1024, 768x1024, 1024x768, 768x768, 512x512 | stored work only |
| v2 | the v1 sizes, plus 1216x832, 832x1216, 1344x768, 768x1344 | fresh work |

All four new sizes are multiples of 16 (the latent grid is `side // 16`, `diffusers_residency.py`) and none has more pixels
than 1024x1024 (1,011,712 and 1,032,192 against 1,048,576), so the latent token count and the activation size are not
larger than the measured class. That is the claim the GPU run below checks; nothing here assumes it.

**Judging.** A configuration, NJR or request is judged by the published version its backend options already name, and by
the latest when it names none (fresh work).

- `model_profile_for_model` (what normalisation stamps on new work) and `resolve_model_policy` (the GUI/phone
  policy, so the size list the pickers offer) now return v2.
- `resolve_model_profile` resolves `{"id", "version"}` for 1 and 2 exactly; any other version, or a non-integer, still
  raises `Ideogram4ProfileError`.
- `validate_ideogram4_config`, `validate_ideogram4_njr`, `apply_ideogram4_compile_policy`, `validate_profile_intent` and
  `resolve_plan` take the judging profile. A v1-frozen job asking for 1344x768 is refused with
  "size 1344x768 is outside the tested sizes of profile v1 (v2 admits it; queue new work instead of replaying this job)".
- Anything outside the v2 list (1536x1536, 2048x2048, 1280x768, 1344x1024, ...) is refused exactly as before.

**Executor path.** `Ideogram4Plan` now carries the profile that judged the job. `DiffusersImageBackend` takes the model
identity, residency and recorded `model_profile` reference from `plan.profile`, so a v2 job's manifests and PNG metadata
say v2 and a v1 job's still say v1. The request document written for the contained child carries the plan's width and
height unchanged. The child (`diffusers_ideogram4_worker.py`) re-checks the size against the latest version's list; the
parent has already judged it by the job's own version, and the child still refuses anything no version publishes.
Residency, allocator cap, floors and swap logic are untouched.

No second path: the compiler, NJR, `JobService`, queue and `PipelineRunner.run_njr` are as before; only the profile
resolution they already call changed.

## Tests (offline, CPU only)

`tests/image_backends/test_diffusers_ideogram4_sizes_lim_ideo.py`:

- each new size compiles on the latest version and freezes the v2 reference, with the stage size following;
- the builder (`JobBuilderV2`) freezes v2 and the size for each new size;
- a configuration or NJR that names v1 refuses each new size; the five v1 sizes still compile on v1, v2 and unversioned work;
- the v1 size list and every non-size field are pinned equal between the versions;
- sizes outside the list (1536, 2048, 1280x768, 1344x1024, ...) still refuse on both versions;
- executor path: the backend runs the real parent/child file protocol with the fake child at each new size; the captured
  `request.json` has the right `width` and `height` (1344x768 included), the artifact has that size, the manifest records
  v2; a v1-frozen request at 1344x768 is refused before the runtime lease or any launch; a v1 job still records v1; the
  child refuses a size no version publishes.

`tests/image_backends/test_diffusers_ideogram4_profile_120.py` and `tests/gui_v2/test_ideogram4_gui_120.py` follow the
latest version where they assert what fresh work freezes or offers.

## GPU plan (not run)

Needs the owner's go-ahead for this exact plan, StableNew closed, and the PCIe link confirmed at x16 Gen4
(`docs/Subsystems/Runtime/DIAG-GPU-160_PCIe_Gen4_Resolution.md`). Record peak VRAM, lowest free host RAM and wall time
for every run; stop only on a real failure. Use the same seed, the same prompt (one plain-text caption and one JSON
caption), and **V4_QUALITY_48** (the 11.8 GiB peak preset, the worst case), one image per run, through the normal queue.

### Part 1: the four sizes (acceptance)

| Run | Size | Preset |
|---|---|---|
| 0 (baseline) | 1024x1024 | 48 steps |
| 1 | 1216x832 | 48 steps |
| 2 | 832x1216 | 48 steps |
| 3 | 1344x768 | 48 steps |
| 4 | 768x1344 | 48 steps |

- **Peak VRAM:** the manifest's `ideogram4.memory` block (peak allocated and reserved, from the child) and `nvidia-smi`
  peak used, per run. **Pass:** each new size's peak reserved is within 5% of run 0's. Because the new sizes have fewer
  pixels, a lower figure also passes; a higher one above 5% fails that size and it is withdrawn in a v3 (the version
  list makes that a new version, never an edit).
- **Also record:** swap count and `max_resident_transformers` (must stay 1), per-step time, host RAM low, teardown
  evidence (`active_after_teardown` 0), and that the picture is the requested size, composed for the shape (no obvious
  tiling, stretching or cropped subject), which the owner judges by eye on the five images.
- **Order:** 0, then 1 to 4, one process per job as the backend already does; a failure of any run ends the part and the
  result says which size and how (out-of-memory message, timeout, or a visual defect).

### Part 2: the large-size trial (separate; the code does not admit these sizes)

1536x1536 and 2048x2048 stay refused by the profile. The trial is run outside the product path, with the 110R harness
(`tools/qualification/img110r/run_diffusers.py`), at 1536x1536 and 2048x2048, the same seed and prompt, preset
V4_DEFAULT_20 first and V4_QUALITY_48 only if the default completes.

- **Result, written either way** (appended to this file under "Run record"): for each size, completed or failed; peak
  allocated and reserved; wall time; and for a failure the exact error and the step it occurred on. If either completes
  inside the cap with the existing swap residency, say so with the figures and propose a v3 size list; if not, record
  that 1536 and 2048 are beyond this 12 GB card and keep them refused.
- Not part of this code change; it changes nothing in the repository except this record.

## Run record

Not run.


## Result (2026-12-05)

**Part 1 run: 6 of 6 completed** (the plain caption at five sizes plus one JSON-caption run at 1024), V4_QUALITY_48, seed 4242, 349 to 367 s each, lowest free host RAM 11.4 GB. Evidence: `C:\Users\rob\qual\gpu-batch\limideo_run` (manifests); the sitting key is in `C:\Users\rob\qual\gpu-batch\_key_images`.

| Size | Peak VRAM (MiB) |
|---|---|
| 1024x1024 (run 0) | 11,221 |
| 1216x832 | 10,621 |
| 832x1216 | 10,452 |
| 1344x768 | 10,649 |
| 768x1344 | 10,649 |
| 1024x1024, JSON caption | 10,785 |

All new sizes are below run 0, so the 5 percent rule passes. Not extracted from the manifests: swap count, `max_resident_transformers` and teardown evidence. The owner's rating of the six pictures (sitting `lim-ideo-sizes`, scores, 6 items) is **pending**, so the by-eye check (composed for the shape, no tiling or stretching) is not recorded yet. **Part 2 (1536 and 2048 with `run_diffusers`) was not run:** it is outside the product path and needs the img110r harness. The "Run record" above stays open for part 2; 1536 and 2048 stay refused.
