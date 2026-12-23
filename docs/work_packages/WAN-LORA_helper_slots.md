# WAN-LORA: pinned helper LoRA slots for the Wan 2.2 I2V A14B 4-step workflow

Status: open

Status (2026-11-30): implemented, tested, and mechanics-checked on the GPU (section 8). **Quality is not judged.**

## Goal

Let the owner add up to **two pinned helper LoRAs** (motion and anatomy) to the Wan 2.2 I2V A14B video workflow, on top
of the built-in lightx2v 4-step LoRAs, which stay fixed at 1.0. The owner downloads the files, picks the LoRAs and judges
the results in the app. This work does not generate or review explicit material.

## 1. The graph today

`src/video/workflow_catalog_wan_a14b.py`, `_prompt_template`:

| Node | Class | Role |
| --- | --- | --- |
| 1, 2 | `UNETLoader` | high-noise and low-noise experts (scaled fp8) |
| 3, 4 | `LoraLoaderModelOnly` | lightx2v 4-step LoRA on each expert, `strength_model` 1.0 |
| 17, 18 | `ModelAttentionBackend` | only in the 1.1.0 speed arm of the base id |
| 5, 6 | `ModelSamplingSD3` | shift 5.0 |
| 13, 14 | `KSamplerAdvanced` | steps [0, 2) on the high expert, [2, 4) on the low expert, CFG 1 |

## 2. Where helpers chain, and in which order

Chosen order, per expert: **base expert, speed LoRA (fixed), helper 1, helper 2, then whatever consumed the speed LoRA**
(`ModelSamplingSD3`, or the attention node). Nodes 3 and 4 are untouched; the helper nodes are appended after them.

For plain LoRAs the order does not change the result. In the installed ComfyUI (v0.38.0):

- `comfy/sd.py` `load_lora_for_models` calls `add_patches`, which appends each LoRA to a per-weight patch list
  (`comfy/model_patcher.py`, `add_patches`).
- `comfy/lora.py` `calculate_weight` walks that list, and `comfy/weight_adapter/lora.py` adds
  `strength * alpha * (up @ down)` to the weight. Addition commutes (up to floating-point rounding).
- The exception is a DoRA (`dora_scale`) or a replacing patch type, which does depend on order. The pinned files are
  checked for `dora_scale` keys after download.

So the order is chosen for the smallest change to the published graph, not for quality. No community source found says
the order matters for plain LoRAs on this pair.

What the log shows (`comfy/sd.py`, `comfy/lora.py`): an unmatched LoRA key logs `lora key not loaded: <key>`, a key the
model lacks logs `NOT LOADED <key>`, and a wrong shape logs `SHAPE MISMATCH`. ComfyUI logs no per-LoRA applied count.

## 3. Slot design

Wan 2.2 LoRAs come as high-noise and low-noise files; some ship one half only.

- A **helper** is a pinned entry: id, optional high file, optional low file, a default strength.
- A **slot** is `{helper, high strength, low strength}`. A strength of 0 means that half is not used (no loader node).
- At most two slots.

## 4. Candidate helpers

Metadata from the public Civitai API (`/api/v1/models/<id>`), read without sign-in on 2026-11-30. All six files are
safetensors with passing pickle and virus scans. All three models report `poi=false` and `minor=false`.

Selection: general-purpose helpers with a Wan 2.2 I2V A14B version. Left out on purpose: single-act LoRAs, undressing or
body-transformation LoRAs, and anything tied to a real person or identity.

| | WAN General NSFW (CubeyAI) | DR34ML4Y All-In-One (c0ur4ge) | K3NK 4llinOne Helper (K3NK) |
| --- | --- | --- | --- |
| Helper id | `general-nsfw-v008a` | `dr34ml4y-i2v-v2` | `k3nk-4llinone-v1` |
| Civitai model | 1307155 | 1811313 | 2206794 |
| Version, high / low | 2073605 / 2083303 | 2553151 / 2553271 | 2484657 / 2538990 |
| Halves | both | both | both |
| Trained for | **T2V** (author: loads on I2V; "best with 14B T2V or 480P I2V"), tagged I2V A14B | I2V A14B | I2V A14B |
| Author's strength | about 0.9 | none found | none found |
| Author's steps | not stated | not stated | samples at 4 to 6 |
| Licence (no SPDX; Civitai flags) | no credit needed; commercial: Civitai rental only; derivatives and relicensing allowed | no credit needed; Civitai rental only; no derivatives or relicensing | **credit required**; Civitai rental only; no derivatives; relicensing allowed |

Files (size in bytes, SHA-256 as Civitai reports it):

| File | Size | SHA-256 |
| --- | --- | --- |
| `NSFW-22-H-e8.safetensors` | 613516752 | `34e2144d3cd65360f97d09ccbe03e1c39a096df6c9234af5fe3899d1b63cda39` |
| `NSFW-22-L-e8.safetensors` | 613516752 | `d6b783742f4d5fd63a0223ae1d5bf64fc995a6b408480ac2a00528ae0d4146db` |
| `DR34ML4Y_I2V_14B_HIGH_V2.safetensors` | 306807976 | `d9931756c202bd8d4946c0d163c1269231a6352b51bb4235f6a19894c9ad8c68` |
| `DR34ML4Y_I2V_14B_LOW_V2.safetensors` | 306807976 | `066ee4bfafb685c85f08174c8283cd11bc6d36f4845347f20d633ab44581601f` |
| `wan22-k3nk4llinon3-16epoc-full-high-k3nk.safetensors` | 613516752 | `af6318f633df92f3952000f048bd9af033ee825480a13bb3cb643653f5719eca` |
| `wan22-k3nk4llinon3-15epoc-full-low-k3nk.safetensors` | 306807976 | `72bbd4b7f72d357ba17dd56b07a546b20258ba8b07c5e12ea6edd2c887056d21` |

### 4.1 Evidence for working with lightx2v at 4 steps: weak

None of the three model pages mentions lightx2v, and no public text found states a tested 4-step lightx2v setting for
any of them. What there is:

- All three are very widely used (about 25,000 to 550,000 downloads each).
- Public generation metadata on Civitai (100 items per version, prompts not read) shows CFG 1, the usual sign of a
  distilled speed LoRA, in 48 of 52 recorded K3NK generations, 9 of 19 for the CubeyAI low file and 8 of 21 for the
  DR34ML4Y low file. Recorded step counts are mostly 6 to 11; 4 steps is rare, and the speed LoRA is almost never named.
- The K3NK author samples at 4 to 6 steps.

Whether they hold up at this recipe is what the owner's runs will show.

Community sources searched: <https://huggingface.co/lightx2v/Wan2.2-Distill-Loras>,
<https://huggingface.co/rzgar/Wan2.2_LightX2V_4Step_Uncensored> (says other LoRAs usually work at about 0.55 to 0.65 on
top of its own, different, speed pair), <https://civitai.com/models/1307155>, <https://civitai.com/models/1811313>,
<https://civitai.com/models/2206794>.

## 5. Bounds

- Per half: 0 (not used) or **0.2 to 1.0**.
- Combined, per expert: the two slots' strengths add to at most **1.5**. No author states a stacking limit.
- Defaults: 0.9 for the CubeyAI helper (its author's figure); 0.6 for the other two. The 0.6 is StableNew's starting
  value, from the general stacking guidance above, not an author recommendation.

## 6. Files for the owner to download

Signed in to Civitai, into a local incoming folder, keeping the file names. All three helpers are 2.6 GB; any subset
works (a helper whose files are not installed is refused with a reason).

| File | Download page |
| --- | --- |
| `NSFW-22-H-e8.safetensors` | <https://civitai.com/models/1307155?modelVersionId=2073605> |
| `NSFW-22-L-e8.safetensors` | <https://civitai.com/models/1307155?modelVersionId=2083303> |
| `DR34ML4Y_I2V_14B_HIGH_V2.safetensors` | <https://civitai.com/models/1811313?modelVersionId=2553151> |
| `DR34ML4Y_I2V_14B_LOW_V2.safetensors` | <https://civitai.com/models/1811313?modelVersionId=2553271> |
| `wan22-k3nk4llinon3-16epoc-full-high-k3nk.safetensors` | <https://civitai.com/models/2206794?modelVersionId=2484657> |
| `wan22-k3nk4llinon3-15epoc-full-low-k3nk.safetensors` | <https://civitai.com/models/2206794?modelVersionId=2538990> |

After verification they go into `<WebUI root>/models/Lora`. The managed ComfyUI on this host reads that folder through
its extra model paths, and the asset readiness report scans it.

## 7. What was built

- An **additive option**, not a new workflow version. The accepting (id, version) pairs are declared beside the specs
  (`src/video/wan_helper_loras.py`, `HELPER_WORKFLOWS`), so every published spec stays byte-identical and a job without
  helpers compiles exactly the graph it did before. Accepted: 4-step 1.0.0, CK launch 1.0.0, full picture 1.0.0 and
  1.1.0 (the Make Video default), full picture standard 1.0.0, start-and-end-image 1.0.0. Not accepted: the speed arms
  (1.1.0 to 1.3.0 of the base id) and SVI.
- Pins: `src/assets/wan_helper_lora_pins.py` and six entries in `config/curated_asset_catalog.json`; a test holds them
  equal.
- Path: the Video Workflow form's `helper_loras` slots, validated and frozen with each file's name, size and SHA-256
  into the NJR's stage config and metadata; `WorkflowCompiler` chains the loaders; the Comfy backend hashes the files
  before any runtime starts, then checks ComfyUI lists them. No new runner or queue.
- Refused with a reason: an unpinned helper, a repeat, a third slot, a strength out of range, both halves 0, a
  strength for a half the helper does not ship, a per-half sum over 1.5, a workflow that takes no helpers, a frozen
  record that no longer matches the pins, a missing or different file in any ComfyUI LoRA folder, and a file ComfyUI
  does not list. Nothing is dropped or clamped.
- Evidence: the clip's manifest records `helper_loras` and the compiled graph that ran.
- Tab: two "Helper LoRAs" rows under Advanced, listing only the pinned helpers. The choice is named on the run summary,
  is not saved with the form, and a new Make Video handoff clears it. "Again with changes" (desktop and phone) restores
  it from the parent job.
- **Single clips, and continued clips.** *(Superseded 2026-12-05 by LIM-SEQ: sequences, Storyboard and two-shot jobs
  now freeze the block into every segment; see `LIM-SEQ_helper_loras_in_sequences.md`.)* A sequence, Storyboard-tab or
  two-shot job with helpers was refused at Queue. The one exception (CONT-1, 2026-12-02): a Storyboard take made by **Continue a clip** carries the source clip's
  helpers when every segment's workflow is one of the accepted pairs; the one record is chained into each segment's
  graph. Takes with helpers have not run on a GPU.
- **Phone** (PHONE-HELPERS): Make a clip and Again with changes choose the same slots, checked by the same validator
  (`docs/Subsystems/ReviewGateway/REVIEW_GATEWAY.md` section 33). Continue clip offers no choice; it keeps the
  source clip's.

Tests: `tests/video/test_wan_lora_helper_slots.py`, `tests/gui_v2/test_wan_lora_helper_panel.py`.

## 8. GPU mechanics check (2026-11-30)

**Files.** All six downloads match the pinned size and SHA-256. Each holds 400 `lora_A`/`lora_B` pairs and no
`dora_scale`, and all 400 modules exist in the matching fp8 expert checkpoint with fitting shapes (headers only). Rank is
64 for both CubeyAI files and the K3NK high file, 32 for the rest. They are in `<WebUI root>/models/Lora`.

**Run.** Production path (controller, NJR, queue, `run_njr`, Comfy backend) in a scratch workspace; full picture 1.1.0
(the Make Video default), 33 frames at 480x832, seed 52001, a fully armored character from the benchmark source set (not
the output library), a head-turn prompt. One managed ComfyUI (v0.38.0) was kept warm for all three clips and stopped
afterwards.

| Clip | Helpers (high/low) | Job time | ComfyUI "Prompt executed" | Peak VRAM (of 12282 MiB) | Lowest free host RAM (of 51.3 GB) |
| --- | --- | --- | --- | --- | --- |
| none | none | 112.8 s (cold start) | 72.5 s (loads the text encoder) | 11716 MiB | 17.7 GB |
| one | `general-nsfw-v008a` 0.9/0.9 | 38.5 s | 33.7 s | 11173 MiB | 17.4 GB |
| two | `dr34ml4y-i2v-v2` 0.6/0.6, `k3nk-4llinone-v1` 0.6/0.6 | 39.6 s | 34.4 s | 11190 MiB | 17.7 GB |

A test run was using the same machine during part of the first clip.

**That the helpers loaded.**

- The no-helper clip logged 331 `lora key not loaded` lines, all image-CLIP keys (`k_img`, `v_img`, `norm_k_img`,
  `img_emb`, `diff_m`) of the built-in lightx2v LoRA, which Wan 2.2 has no weights for. That happens without this change.
- In the helper clips ComfyUI reused the loaded speed LoRA, ran the new helper loaders, and logged no
  `lora key not loaded`, `NOT LOADED` or `SHAPE MISMATCH`.
- The log's "894 patches attached" counts patched weights and is the same in all three clips, so it does not show
  helpers one by one.
- The recorded graphs chain each helper file at its strength, and the output changed: mean absolute pixel difference
  (0 to 255) against the no-helper clip was 18.9 with one helper and 22.2 with two, and 22.1 between those two. The
  no-helper clip was not repeated to measure run-to-run noise.

**Not checked.** One middle frame of each clip was looked at, only to see that it was intact and clothed. Motion,
anatomy and quality are the owner's to judge. The tab controls were exercised by tests, not looked at on screen.

## Your own LoRAs (V64-LORA-LIBRARY)

**My LoRAs…** beside the helper slots imports a `.safetensors` file. Only its header is read to decide:

- taken: a plain LoRA (`lora_down`/`lora_up` or `lora_A`/`lora_B`) whose every key is a Wan 2.2 14B layer ComfyUI maps;
- refused, with the reason: DoRA (`dora_scale`), any other key (`diff`, LoKr, LoHa), Wan 2.1 image-to-video, Wan 1.3B and
  5B, other model families, and incomplete files. Wan 2.1 and 2.2 14B text-to-video LoRAs have the same shapes, so the
  window says when a file does not name 2.2.

The operator chooses high, low or both; the file name only suggests. The size and SHA-256 are recorded in
`lora_library.json` in the per-user settings folder. A file outside ComfyUI's `loras` folders is hard-linked into one, or
copied when it is on another drive; no model file is deleted or overwritten. Removing a LoRA forgets the record only.

The file is checked whenever the choice is validated (submit, compile): a missing or changed one is refused by name. Before
dispatch it is hashed like a built-in helper. The id comes from the hash and the expert, so a rename changes no job. The
phone gets the LoRA in the existing `helper_loras` list: id, name, default strength and experts, never a path.
