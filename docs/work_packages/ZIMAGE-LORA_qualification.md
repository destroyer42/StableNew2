# ZIMAGE-LORA: pinned LoRAs for the locked Z-Image Turbo profile

Status: parked

Status (2026-11-29): profile v3 is implemented and tested, both LoRA files are installed and verified, and a GPU run on
clothed subjects shows Forge applies them. **The anatomy comparison was not run** and no sitting is registered (5.2).

## Goal

Let the owner correct a subject Z-Image Turbo renders poorly (male anatomy, adult fictional subjects) with a LoRA,
without loosening the rest of the locked recipe, and compare two candidates, and both together, blind. (The task began
with one LoRA slot; the owner asked on 2026-11-29 for an arm with both.)

## 1. Does Forge Neo apply LoRAs to Z-Image?

Yes, by reading the code of the managed Forge Neo at the pinned revision `d70373ebcf1a96d210b78cd6f77196459e783e2a`
(checked-out HEAD verified). Observed on the GPU (5.1).

The managed Forge source lives under `%LOCALAPPDATA%\StableNew\Forge\neo-d70373eb\source`. The WebUI folder in the
user profile is the A1111 home, not Forge; Forge reads its `models/Lora` through `--forge-ref-a1111-home`
(`modules/launch_utils.py:455`).

| What | Where (relative to the Forge source) |
| --- | --- |
| Z-Image is detected as its own Lumina2 variant | `modules_forge/packages/huggingface_guess/detection.py:45-75`, `model_list.py:434-435` |
| NextDiT is built and `model.config` set | `backend/loader.py:346-358`, `:435`; `backend/diffusion_engine/zimage.py` |
| Generic `diffusion_model.*` LoRA keys | `modules_forge/packages/comfy/lora.py:190-197` |
| Z-Image key mapping (`diffusion_model.`, `transformer.`, `lycoris_`, bare) | `modules_forge/packages/comfy/lora.py:240-249` |
| Diffusers names to NextDiT weights (`to_q/k/v` into `attention.qkv`) | `modules_forge/packages/comfy/utils.py:326-390` |
| Applying, and refusing a mismatch (over 50% unmatched keys) | `extensions-builtin/sd_forge_lora/networks.py:91-137` |
| A missing LoRA is logged and skipped, generation continues | `extensions-builtin/sd_forge_lora/networks.py:146-203` |

The last row is why v3 verifies the served file before dispatch and fails the job when Forge does not report the LoRA
as consumed. The log line that shows it is `[LORA] Loaded <file> for <model>-UNet with N keys at weight
W`; `[LORA] LoRA mismatch` means the file was not applied. Identical consecutive sets are cached and log nothing.

## 2. The two LoRAs

Metadata from the public Civitai API (`/api/v1/models/<id>`, `/api/v1/model-versions/<id>`), read without sign-in.
Both are safetensors with passing pickle and virus scans, trained on ZImageTurbo, and have no trigger words. Neither
declares an SPDX licence.

| | NSFW MASTER, "Z-Image Turbo V2" | ZPenis Realistic Penis Helper "v1.5" |
| --- | --- | --- |
| Role | arm B (female-focused tags) | arm C (male-focused alternative) |
| Civitai model / version | 667086 / 2904324 | 2182401 / 2518730 |
| File | `NSFW_master_ZIT_000017532.safetensors` | `ZPenisv2.safetensors` |
| Size (bytes) | 621,346,936 | 170,128,216 |
| SHA-256 | `36320cddae030103ff72b43c2878cb6659079bb7b742b9e90a94b5f9d6b6d33d` | `1d1b4f7d2e6616a2d333290b8d33a47d91749546bd815656886be16524448b0b` |
| Recommended strength | 0.8 | 0.4 to 1.0, lower for v1.5 |
| Strength used in 5.1 | 0.8 | 0.6 |
| Permission flags | no credit needed; commercial images and rental, no selling; no derivatives or relicensing | no credit needed; all commercial uses, derivatives and relicensing |

The alternative was chosen because it is trained on Z-Image Turbo, its author samples at this recipe (Turbo, Euler, 9
steps, CFG 1), it is small, and it has the strongest public reception among the candidates seen. Rejected: a
CyberRealistic helper (trained on Pony-generated images, different sampler, restrictive flags), a size slider (not a
correction), and two narrower single-viewpoint or single-state LoRAs.

The public Z-Image base model (`Tongyi-MAI/Z-Image`, Apache-2.0) is not installed and not needed.

## 3. Downloads: done

Anonymous downloads answered HTTP 401, "The creator of this asset requires you to be logged in to download it". That was
not worked around: the owner downloaded both files signed in, into an empty staging folder outside the model library.
Both matched the size and SHA-256 above and have complete safetensors structure (header, contiguous tensor data, no
trailing bytes), and were then moved into the A1111 WebUI's `models/Lora` folder. All tensor keys are
`diffusion_model.layers.*` LoRA pairs (540 and 480 tensors), the generic form the pinned Forge maps.

Sources:

- <https://civitai.com/models/667086?modelVersionId=2904324>
- <https://civitai.com/models/2182401?modelVersionId=2518730>

## 4. Profile v3

- `ZIMAGE_PROFILE_V3` is v2 plus `max_loras = 2`, the two pinned files, a strength range of 0.4 to 1.0 for each (both
  authors' recommendations fall inside it) and a combined limit of 1.4. The limit is the strongest pair planned for
  comparison (0.8 + 0.6); neither author states one for stacking. Fresh FP8 work freezes v3; stored v1 and v2 work is
  unchanged; the BF16 profile has no slot.
- Unchanged: CFG 1, 9 steps, Euler, Beta, shift 9, no negative prompt, the pinned encoder and VAE, the optional face
  ADetailer.
- Each LoRA travels in the job prompt as `<lora:NAME:STRENGTH>`, through the existing compile, NJR and runner path.
- Refused with a reason: an unpinned name, a repeated name, a third tag, a strength out of range, two strengths over
  the combined limit, a LoRA on v1, v2 or BF16, and a served file whose name, size or SHA-256 differs. Nothing is
  dropped or clamped.
- The result records one evidence entry per LoRA (`zimage_profile.loras`).
- PromptPack compile keeps its existing rule of omitting another model's unpinned structured LoRA and recording
  `lora_dropped_incompatible`, so SDXL packs retargeted to Z-Image still compile. A pinned LoRA is never trimmed or
  clamped.
- The face ADetailer pass inherits the job prompt, tag included.
- Learning does not offer LoRA strength as a variable for this profile.
- Asset readiness lists both files and now hashes the LoRA folder on Refresh.

Tests: `tests/image_backends/test_zimage_lora_v3.py` (wire projection, refusals, served-bytes check, v1/v2 unchanged)
and the canonical-path cases in `tests/integration/test_pr_img_155_zimage_canonical_path.py`.

## 5. GPU: mechanics observed, anatomy not tested

### 5.1 Mechanics run (2026-11-29, clothed non-sexual subjects)

Twelve txt2img pictures at 1024x1024, three subjects with the same seed across four arms, through JobService and the
canonical runner, on an owned managed Forge (port 7871, the live app closed). Arms: A = v2, no LoRA; B = NSFW MASTER at
0.8; C = ZPenis at 0.6; D = both. Code `b39f4c50`. Record-only resource policy.

| Arm | Completed | Forge log | Median s | Peak VRAM (MiB) | Lowest free host RAM (GiB) | Peak Forge RSS (GiB) |
| --- | --- | --- | --- | --- | --- | --- |
| A | 3/3 | no LoRA | 17.8 (first, cold: 48.9) | 10,440 | 1.19 | 25.0 |
| B | 3/3 | loaded, 180 keys, 0 skipped | 22.6 | 10,465 | 0.02 | 28.3 |
| C | 3/3 | loaded, 240 keys, 0 skipped | 20.9 | 10,636 | 0.84 | 27.5 |
| D | 3/3 | both loaded, 180 and 240 keys, 0 skipped | 18.5 | 10,750 | 1.10 | 25.1 |

- Forge applies both files to Z-Image, alone and together: no mismatch and no unloaded key was logged, and each served
  file's SHA-256 was verified before dispatch.
- Pictures with the same seed differ between every compared pair (A against B, C and D; B and C against D): mean
  absolute pixel difference 24 to 48. By eye all twelve are coherent, clothed and follow their prompts.
- VRAM figures are the whole GPU (about 1,300 MiB was in use before the run). Every job changed the LoRA set, so the
  times include re-patching. Host RAM (47.8 GiB) came close to exhaustion; nothing was stopped for it.
- Evidence (outside the repository): run `20261130T015618Z_k_zimage_lora_mechanics`. The owned Forge was stopped; port
  7871 was closed afterwards.

This shows the LoRAs are applied. It says nothing about whether they correct anatomy, and covers neither ADetailer nor
the app window.

### 5.2 The anatomy comparison was not run

The planned blind comparison used prompts from the owner's pack that are sexually explicit. The assistant doing this
work does not generate or review sexually explicit images, so those arms were not generated and the sittings
`zimage-lora-nsfwmaster`, `zimage-lora-zpenis` and `zimage-lora-both` are **not registered**. v3 therefore stays not
qualified for LoRAs. The owner can try the LoRAs in the app: with the Z-Image Turbo FP8 model selected, add one or both
`<lora:NAME:STRENGTH>` tags (within the limits in section 4).
