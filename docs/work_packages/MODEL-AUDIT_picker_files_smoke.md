# MODEL-AUDIT: model picker, linked files and an every-model image smoke (2026-12-05)

Status: open

Status: **offline work done; GPU smoke run made 2026-12-05 (results in "Result (2026-12-05)" at the end).** Klein 9B, juggernautZ fp8 and the FLUX.1 gguf recipes were fixed in code by #723 and need a GPU re-run; `flux3Klein` int8 stays unsupported.
Owner's request: check that the new image engines (Ideogram 4, Qwen-Image) are in the checkpoint picker and run the right
profile; validate that every model has its VAEs and encoders linked; validate that every model produces images, and if
not, investigate why and propose a fix. Authority: `AGENTS.md`; no second queue, runner or compiler was added.

Machine facts used (read-only): WebUI folder `C:\Users\rob\stable-diffusion-webui` (its `models` is a junction to
`D:\StableNew-Assets\a1111-models`), managed Comfy at `%LOCALAPPDATA%\StableNew\ManagedComfy\v0.38.0-py313` with the runtime
file `%LOCALAPPDATA%\StableNew\ComfyRuntime\extra_model_paths.yaml`, Hugging Face hub cache `C:\Users\rob\.cache\huggingface\hub`,
interpreter `StableNew-main\.venv` (the live app's). Raw reports: `C:\Users\rob\qual\modelaudit\` (`model_file_audit.md/.json`,
`hash\model_file_audit.md/.json`, `smoke_dry_run.txt`, `smoke_dry_run_blocked.txt`).

## 1. Picker and profile (tasks 1)

Sources: `src/image_backends/model_backend_routing.py` (`offered_backend_models`), `BaseGenerationPanelV2._build_model_values`
and `_with_backend_models`, `resolve_model_policy` -> `project_model_controls`, `JobBuilderV2`, the two backends. Tests:
`tests/gui_v2/test_model_audit_picker_profile.py` (new; chain picker -> options -> frozen profile -> runner request) on top of
LIM-IDEO's and LIM-QWEN's own tests (all pass).

| Engine (profile) | In the desktop picker | Options shown on selection | Job freezes | What the runner sends | On this machine today |
|---|---|---|---|---|---|
| Ideogram 4 NF4 (`ideogram4_nf4_diffusers` v2) | Yes, one entry "Ideogram 4 NF4 (Diffusers)", **only when** `diffusers_readiness.check_installation()` is ready | sizes 1024x1024, 768x1024, 1024x768, 768x768, 512x512, 1216x832, 832x1216, 1344x768, 768x1344; steps are the presets 12 / 20 / 48; negative prompt unsupported; sampler, cfg fixed | `{"id": "ideogram4_nf4_diffusers", "version": 2}`, backend `diffusers` (tested at the default and the four new sizes) | the child's `request.json` carries the picked width, height and steps; result and manifest record v2 | **Not offered**: the live interpreter has no `bitsandbytes` (the optional extra). The weights are complete in the cache (snapshot `1874bc70`). |
| Qwen-Image 20B FP8 (`qwen_image_20b_fp8` v2) | Two routes. (a) A 20B file in the WebUI checkpoint folder is listed by name; (b) the pinned-name entry "Qwen-Image 20B FP8 (Comfy)" appears only if `qwen_image_fp8_e4m3fn.safetensors` is in Comfy's diffusion folders | sizes 1328x1328 (default), 1664x928, 928x1664, 1584x1056, 1056x1584, then the seven 1 MP sizes; steps configurable 10-50 (a count outside it is reset to 20 at compile); negative prompt supported; cfg 4, Euler/Simple fixed | `{"id": "qwen_image_20b_fp8", "version": 2}`, backend `comfyui`; the card's 4:3 sizes (1472x1140, 1140x1472) are refused | graph `qwen_image_20b_fp8_t2i` 1.1.0 with the chosen size, steps and negative (existing `comfy100` runner tests; re-run here from the picked name) | **Listed but blocked** (route a): `qwenImage_qwenImageFp8E4m3fn` shows as unsupported, see finding F2. |
| Qwen-Image 2.1 int8 and Turbo (v1) | Yes, only when all three pinned files are in Comfy's folders | fixed size set of 7 at 1 MP, fixed steps | v1 | covered by `comfy100` | Not offered: none of their three files is installed (by design). |

Verdict: the code lists and profiles both new engines correctly **when they are installed and visible**. Today neither is
usable from the picker on this PC, for two environment reasons (F1, F2), and the phone could not list either (F3, fixed).

## 2. Linked VAEs, encoders, LoRAs (task 2)

Tool: `python -m tools.diagnostics.model_file_audit [--hash] [--out-dir DIR]` (new, read-only: reads settings and
`extra_model_paths.yaml`, never starts or contacts a backend, never writes beside a model). It lists per model each file
(diffusion or checkpoint file, VAE, text encoder(s), CLIP vision, pinned LoRAs, native SVD snapshots) as present, missing,
size-mismatch or (with `--hash`) hash-mismatch / hash-ok, with the search roots. The existing `model_file_health` is
presence-only, has no CLI and does not name a model's roles; it is untouched and reused for its loader-to-folder table.

Search roots used: WebUI `C:\Users\rob\stable-diffusion-webui\models\{Stable-diffusion,VAE,text_encoder,Lora}`; Comfy
`models/<kind>` of the managed install, then `E:\Users\rober\ComfyUI\models\*`, `C:\Users\rob\stable-diffusion-webui\models\{VAE,Lora,LyCORIS,Stable-diffusion}`
(through the `a111` block of the runtime yaml), `D:\StableNew-Assets\comfy-models\wan-animate-2\*`; Hugging Face hub cache. Full list per
kind is at the top of `model_file_audit.md`.

Result of the full run (`--hash`: every file that carries a pinned SHA-256 was streamed once):

| Group | Result |
|---|---|
| 53 SDXL and 3 SD 1.5 checkpoints in `Stable-diffusion` | Self-contained bundles (the picker classifies each `bundled_checkpoint`); VAE optional ("Automatic"). Nothing external is linked, nothing missing. |
| Z-Image Turbo FP8 v6 and full precision v4 | Complete: transformer, `qwen3_4b_2964436` encoder, `flux1AE_v10` VAE, the two pinned LoRAs (FP8). **All 8 hash-ok.** |
| Ideogram 4 NF4 snapshot | All 13 listed components present in the cache. (Runtime package missing, F1.) |
| Qwen-Image 20B (file `qwenImage_qwenImageFp8E4m3fn`) | Encoder `qwen_2.5_vl_7b_fp8_scaled` in `E:\...\text_encoders` (hash-ok). VAE: `qwenImage_qwenImageVAE.safetensors` has the pinned size and is accepted as a renamed copy. Diffusion file **not visible to Comfy** (F2). |
| FLUX.2 Klein 4B FP8 (the qualified Klein profile) | **Missing**: `flux-2-klein-4b-fp8.safetensors` and `qwen_3_4b.safetensors`. `flux2-vae.safetensors` present (hash-ok). The folder holds only Klein 9B variants and an unrecognised `flux3Klein` int8. |
| FLUX.1 dev / schnell family profiles | Modules `clip_l.safetensors` and `t5xxl_fp8_e4m3fn.safetensors` **missing** (VAE present); no FLUX.1 transformer is installed. Family not set up on this PC. |
| Qwen-Image 2.1 int8 and Turbo | All three files each **missing** (not installed). |
| 17 ComfyUI video workflows (newest version of each) | All required model files present (diffusion model, text encoders, VAE, CLIP vision, LoRAs); 8 files carry a size pin and match; the 8 hash-pinned ones are hash-ok. The remaining workflows have no size or hash pin in the catalog, so they are presence-only. |
| 3 native SVD models | Complete snapshots in the cache. |

No size or hash mismatch exists anywhere. Nothing was moved, copied or downloaded.

## 3. The every-model image smoke (task 3)

Search first: there was no headless one-image-per-model run. Existing drivers are per family (`img_116_klein`, `img_156_zimage`,
`img_forge_100`/`120`, `img_comfy_381_compare`) and the Model Evidence compatibility probe is a GUI action over one model.
New: `tools/acceptance/image_model_smoke.py` (same shape as `eval_suite_acceptance`).

- Plan = what the model list offers: every file in the WebUI checkpoint folder classified by the picker's own header evidence
  (`AssetRegistry.inspect_picker_candidate`, no hashing), plus the own-backend models (`offered_backend_models`), plus a
  blocked row, with the reason, for each own-backend model that is not offered. Hidden checkpoints (the recorded list and the
  "Not Working" folder rule) are planned blocked. The `Not Working` sub-folder is not walked.
- Recipe per model: its profile's default (first) size and steps (the profile's compile policy fixes the rest); ordinary
  checkpoints use the frozen Pair-A sampler settings (Euler a, Karras, cfg 5.5, clip skip 2) at 1024x1024 (SD 1.5: 512x512, cfg 7,
  clip skip 1), 20 steps, seed 424242, one fixed prompt. A transformer with no exact profile runs its family's recipe and carries the
  picker's N1 warning.
- Canonical path only: `build_cli_njr` -> `JobService.submit_njrs` -> SQLite queue -> `PipelineRunner.run_njr` -> the backend the
  NJR names. It starts the managed Forge only through `WebUIProcessManager` (the same `DefaultManagedRuntime` as the Forge-default
  acceptance) and only when the first Forge model needs it; ComfyUI and the Diffusers child are started and released by their own
  backends. Order: Diffusers, Comfy, then Forge.
- Refuses to run while the StableNew app runs or a Comfy/Forge it did not launch serves its endpoint (the `eval_suite_acceptance`
  rules, reused). Records per model: wall time, peak VRAM, lowest free host RAM, PCIe width, output path, pass/fail with the
  backend's own error; also treats a completed job whose picture is blank or flat as a failure (a VAE overflow completes and
  writes black). A failed model is a finding, not a stop; device loss, a job past `--job-timeout-minutes` (default 15) and three
  failures in a row on one backend stop (the last only skips that backend).
- `--dry-run` (no GPU, no preflight), `--only` / `--skip` (comma-separated substrings of label, file, family, backend),
  `--include-blocked` (dispatch the blocked ones to record the backend's own error), `--reports-dir`.

**Dry run on this PC (`smoke_dry_run.txt`)**: 68 models planned: 53 SDXL, 3 SD 1.5, 4 Z-Image (2 exact profiles, 2 Juggernaut-Z
derivatives), 3 Klein 9B (unqualified, N1 warning), 1 unrecognised `flux3Klein` (no recipe), 3 Qwen-Image (blocked: 20B not visible to Comfy,
2.1 pair not installed), 1 Ideogram (blocked: not installed). **63 would be dispatched, 5 blocked**; with `--include-blocked` 68.
Estimated 1 h 05 min for the 63 (1 h 28 min for 68), plus the Forge start. These are planning figures (SDXL about 60 s, Z-Image
and Klein 90 s, Qwen 300 s, Ideogram 420 s each including load), not measurements; the first real run replaces them.

### GPU plan (not run)

Needs the owner's go-ahead for this plan, the StableNew app closed with its queue empty, no external Comfy or Forge, and the PCIe
link at x16 (`DIAG-GPU-160`; the table records `pcie_width_min` per model).

1. After F1 and F2 are fixed by the owner: `--only ideogram,qwen --include-blocked` first (about 20 min), to see the new engines
   produce a picture; stop there if either fails and read the backend error in `acceptance.json`.
2. Profile families: `--only z-image,klein --include-blocked` (about 10 min).
3. Ordinary checkpoints: `--only sdxl,sd1` in one go (about 1 h), or `--skip` what step 1 and 2 covered.
4. Pass means: status `completed`, a readable non-flat picture at the recipe's size, in `smoke_table.csv`. Evidence under
   `reports/image_model_smoke/<time>/`; keep the failed models' errors for the follow-up.

## 4. Findings, fixes made, fixes proposed

| # | Finding | Evidence | Status |
|---|---|---|---|
| F1 | **Ideogram 4 is not in the owner's picker**: the live venv lacks the optional `bitsandbytes==0.50.2`, so `check_installation()` is not ready and the entry is silently not offered. Weights are present. | `check_installation()` reason; dry-run row 1 | **Proposed (owner)**: `python -m pip install -c constraints/windows-py314-cu130.txt -r requirements-ideogram.txt` into `StableNew-main\.venv` (a download; not done here). Optional code follow-up: show the entry greyed with the reason instead of omitting it. |
| F2 | **Qwen-Image 20B is listed but blocked** ("ComfyUI needs one unambiguous ... in models/diffusion_models"): the runtime yaml's `a111` block maps `checkpoints` only, so Comfy's `diffusion_models` loader cannot see `qwenImage_qwenImageFp8E4m3fn.safetensors` in the WebUI folder. | picker row; audit row | **Proposed (owner)**: in `%LOCALAPPDATA%\StableNew\ComfyRuntime\extra_model_paths.yaml`, add `diffusion_models: models/Stable-diffusion` to the `a111` block (the runbook `managed_comfy_runtime.md` line 37 describes it). Not edited here (a user config file outside the repository). Listing the whole checkpoint folder as a Comfy diffusion folder is what the runbook asks. |
| F3 | **The phone's Create form could not list Ideogram 4 or the Qwen-Image 2.1 entries**: `PhonePreviewHost.gateway_resources()` read only the WebUI list; the desktop picker adds `offered_backend_models()`. | code; new test | **Fixed**: `src/app/site_phone_preview_host.py` appends the offered own-backend models to the `models` resource (and does not duplicate one the backend lists). `gateway_models()` (the another-model rework choices) deliberately stays WebUI-only: those models are txt2img-only and a rework to them would be refused. 5 new tests in `tests/app/test_phone_own_backend_models_model_audit.py`. |
| F4 | The Klein 4B profile (the qualified Klein) is not installed: transformer and `qwen_3_4b.safetensors` missing. The Z-Image encoder `qwen3_4b_2964436.safetensors` is documented as byte-identical to Klein's (`MODEL_PROFILES.md` 2.2 / Z-Image assets) but the Forge module name is pinned, so it is not reused. | audit | Proposed (owner): download the two pinned files if Klein 4B is wanted (the Models list's "Missing files" shows the same). Not done. |
| F5 | FLUX.1 family profiles: CLIP-L and T5-XXL missing and no FLUX.1 transformer. | audit | Proposed (owner): install only if FLUX.1 is wanted. |
| F6 | Qwen-Image 20B pinned-name offer: for the entry "Qwen-Image 20B FP8 (Comfy)" (file named `qwen_image_fp8_e4m3fn.safetensors` in Comfy's folders only), `resolve_model_policy(name)` finds no registry evidence and returns `unverified_generic`, so the picker would show no sizes or steps for it, while compile and dispatch resolve it structurally to v2. By code reading plus a probe without the registry lookup; not seen in the running app (that file is not installed here). | `model_policy._resolve_checkpoint_policy` | Proposed, **not implemented** (small hunk in `model_policy.py`, but a parallel task is editing Qwen policy): resolve the exact pinned name of the 20B profile to `policy_for_profile(LATEST_QWEN_IMAGE_20B_FP8_PROFILE)` like the 2.1 names, since the offer already proved the layout. |
| F7 | Models that will probably not produce an image as they stand (to confirm on the GPU): the three Klein 9B files and the two Juggernaut-Z files run with an N1 warning on a guessed recipe (no profile); `flux3Klein_klein_pruned_int8` has no recipe (unrecognised layout) and is blocked. | picker rows | Open: the smoke run records the backend's answer; then decide per model whether to hide it (the "never worked" list) or write a profile. |
| F8 | Not covered by the smoke plan: the Klein 4B and FLUX.1 profiles (no transformer file, F4/F5), Qwen 2.1 (not installed), the checkpoints in the `Not Working` sub-folder (hidden by rule), and any GUI-only operation (img2img, ADetailer, upscale). Txt2img only, one image each. | plan | By design. |

## 5. Tests and how to run

- New: `tests/gui_v2/test_model_audit_picker_profile.py` (21 tests), `tests/app/test_phone_own_backend_models_model_audit.py` (5),
  `tests/tools/test_model_file_audit.py` (9), `tests/tools/test_image_model_smoke.py` (17). Existing LIM-IDEO, LIM-QWEN,
  Ideogram/Qwen GUI, `model_file_health` and gateway tests still pass.
- `python -m tools.diagnostics.model_file_audit --out-dir <dir>` (add `--hash` for SHA-256 of the pinned files; about 5 minutes).
- `python -m tools.acceptance.image_model_smoke --dry-run` (offline); a real run is the GPU plan above.


## Result (2026-12-05)

The GPU plan was run in several invocations of `image_model_smoke` (no `--include-blocked`) on `origin/main` of the time. Evidence: `C:\Users\rob\qual\gpu-batch\smoke_*` (run folders `smoke_run1_klein_fail`, `smoke_run`, `smoke_qi`, `smoke_klein`).

| Invocation | Result |
|---|---|
| `smoke_run1_klein_fail` | stopped by the three-failures rule on the first three Klein 9B models (AssertionError) |
| `smoke_run` (`--skip klein`, before the F1 and F2 fixes) | 64 listed: 58 completed; 2 failed (juggernautZ v10ByRundiffusion fp8 and v10FastBy fp8, txt2img AssertionError); 4 blocked then (Ideogram, Qwen 2.1 int8, Qwen 2.1 Turbo, Qwen 20B) |
| `smoke_qi` (`--only ideogram,qwen`, after the fixes) | all 4 completed: Ideogram 181.5 s, 10,479 MiB; Qwen 2.1 int8 58.2 s, 11,213 MiB; Qwen 2.1 Turbo int8 27.9 s, 11,230 MiB; Qwen 20B FP8 131.2 s, 11,188 MiB |
| `smoke_klein` (on `fd19b041`, new downloads present) | Klein 4B FP8 completed (28.0 s, 9,265 MiB); the three Klein 9B (fp8, Q6_K, Q8_0) failed AssertionError in 3 to 6 s; `flux3Klein` int8 not dispatched (stop rule) |

Still blocked by the picker (no recipe for the file layout): `flux1-dev-Q4_K_S.gguf` and `flux1-schnell-Q5_K_S.gguf` (`flux_dit`) and `flux3Klein_klein_pruned_int8` (`unrecognized_dit`). The 58 SDXL, Z-Image and other completions in `smoke_run` ran on the earlier commit and were not repeated.

**Fixed in code by #723 after these runs, GPU re-run pending:** the Klein 9B files and the juggernautZ fp8 files (Forge text-encoder and VAE modules chosen from header evidence and written with the job), and the FLUX.1 gguf smoke recipes. **Still unsupported:** `flux3Klein` int8 (unrecognised layout). This answers F7: the Klein 9B and Juggernaut-Z files did not produce a picture as they stood. F1 and F2 were fixed before `smoke_qi`; Ideogram 4 and the three Qwen entries then produced pictures.
