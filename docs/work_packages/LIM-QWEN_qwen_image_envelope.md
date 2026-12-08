# LIM-QWEN: Qwen-Image 20B at its own envelope

Status: closed

Status: **code done 2026-12-05; GPU run done 2026-12-05 (4 of 4) and the negative-prompt pair rated; acceptance met as far as one pair can show** (section "Result (2026-12-05)" at the end). Origin: `docs/assessments/2026-11-30_LIMITS-AUDIT_self_imposed_limits.md`
section 4.5 (Q2, Q3, Q4) and section 6 item 6. Not in scope: the 2.1 and Turbo profiles (Q1, Q5), LoRA (Q7), floors
(Q8), the variation-seed swap (Q6, done by LIM-IMAGE item 2). Qwen-Image 20B has never had a physical run in StableNew.

## Before

`qwen_image_20b_fp8` v1 reused the 2.1 size list (seven 1-megapixel sizes), so the 20B card's own sizes were refused,
and ran fixed at 20 steps. Its negative prompt: the audit (Q3) read the compile and graph as clearing it; on `main` it
was already sent (SMALL-FIXES, 2026-11-30: cfg 4 profiles keep and send the job's negative, the cfg 1 profiles refuse
one). v1 keeps that behaviour unchanged.

## Design

A new immutable profile version, **`qwen_image_20b_fp8` v2**, with its own frozen graph **`qwen_image_20b_fp8_t2i`
1.1.0**. v1 and graph 1.0.0 are not edited (the 1.0.0 template digest is pinned in a test, so a stored job's recorded
digest still matches).

| | v1 (unchanged) | v2 |
|---|---|---|
| Sizes | 1024x1024, 1200x896, 896x1200, 1264x848, 848x1264, 1376x768, 768x1376 | the card's 1328x1328 (default), 1664x928, 928x1664, 1584x1056, 1056x1584, then v1's seven |
| Steps | fixed 20 | any integer 10 to 50, default 20 |
| Negative prompt | sent (cfg 4) | sent (cfg 4) |
| Sampling | Euler / Simple, cfg 4, shift 3.1 | same, fixed |
| Graph | 1.0.0 | 1.1.0: the same nodes with the `steps` slot |

- **Sizes.** From the card (`https://huggingface.co/Qwen/Qwen-Image`, read 2026-12-05): 1:1 1328x1328, 16:9 1664x928, 9:16
  928x1664, 4:3 1472x1140, 3:4 1140x1472, 3:2 1584x1056, 2:3 1056x1584. The two 4:3 sizes are not multiples of 16
  (1140 = 71.25 x 16): ComfyUI's empty latent floors a side to a multiple of 8 and the pipeline packs 2x2 latent
  patches, so the picture would not come out at the size asked. Those two exact sizes are **not admitted** by any
  version. **v3** (owner decision 2026-12-05, "For QWEN, add the sizes") admits **1472x1136 and 1136x1472** instead, the
  sizes the reference pipeline really produces, listed after the card's five (the default stays 1328x1328). v2 does not
  admit them and a stored v2 job replays as v2.
- **Steps.** The card's example runs 50 steps; the ComfyUI template and v1 use 20 (the default, kept). The range 10 to 50
  is a proposal; no step count was measured on this host. The control is enabled in the model policy (v1: fixed).
  Compile keeps a carried step count that is in range and resets any other to 20 (the same swap v1 does for every value).
  The txt2img stage value is authoritative for a differing flat mirror. The plan carries the steps to the graph and the
  manifest records them.
- **Negative prompt.** The job's negative text goes to a `CLIPTextEncode` node wired to the KSampler's `negative` input
  (node 10); an empty negative is an empty string, as on the card. Global prompt terms stay unsupported.
- **Versioning.** Fresh work on a 20B transformer freezes the latest version (v3 since 2026-12-05; v3 is v2 plus the two
  4:3 sizes, bound to graph 1.2.0, which has the 1.1.0 nodes and template: a graph checks its own profile's sizes, so a
  size-set change is a new profile version and graph version, not an edit of v2). A stored `{"id", "version"}` resolves to
  exactly that version (`qwen_image_profile_for_reference`), and a configuration that already names a published version
  of this profile is judged by it, so replay of a v1 job runs as v1 (its sizes, fixed steps and 1.0.0 graph). Any other
  version number is refused naming the published ones. The pattern is the Z-Image one (`ZIMAGE_PROFILES`).
- **Where.** `src/image_backends/comfy_qwen_image_profile.py` (profile, `steps_range`, versions, validation, plan),
  `comfy_image_graphs.py` (graph 1.1.0), `comfy_image_backend.py` (steps into the plan, graph and manifest),
  `model_policy.py` (steps control, note). Canonical path unchanged: Intent, Compiler, NJR, JobService, Queue,
  `PipelineRunner.run_njr`; no second queue, runner or compiler.

## Tests (offline, CPU)

- `tests/image_backends/test_comfy_qwen_image_20b_v2_lim_qwen.py`: versions side by side and v1 untouched; the card's sizes
  in both orientations admitted on v2 and refused on v1 (profile, compile and graph); fresh compile freezes v2, a stored
  v1 reference compiles as v1; negative text reaches the negative conditioning node on both graph versions; a same-seed
  draft with and without a negative compiles to graphs that differ only in node 10; steps range, graph slot and plan;
  pinned 1.0.0 digest; policy projection.
- `tests/image_backends/test_comfy_image_backend_comfy100.py` (executor path, real `PipelineRunner.run_njr` and
  `ComfyImageBackend` against a fake Comfy): v1 replay sends the 1.0.0 graph (20 steps, negative, 1024 size) and refuses
  1328x1328; v2 at 1328x1328, 928x1664 and 1664x928 sends the 1.1.0 payload with the size, 32 steps and the negative; a
  same-seed pair with and without a negative sends payloads that differ only in the negative text; the manifest records
  the steps and the v2 reference.

## GPU plan (not run; needs the owner's go-ahead)

No harness exists for Qwen-Image; the four jobs are ordinary queued jobs (Pipeline tab, Image backend: ComfyUI, model the
renamed or original 20B FP8 transformer with the 9.38 GB Qwen2.5-VL-7B FP8 encoder and the pinned VAE installed in the
managed Comfy model folders), so each goes through JobService, the queue and `run_njr`. The owner confirms x16 Gen4 first
(`gpu-pcie-riser-x8-incident`); StableNew starts and stops the managed Comfy itself, one job loads the model again (Comfy is
stopped after each job), so wall time includes the cold load every time.

Fixed settings for all four: the same prompt (a detailed natural-language scene, no text in the picture), seed 12345, 20
steps (default), cfg 4, Euler / Simple.

| # | Size | Negative | Question |
|---|---|---|---|
| 1 | 1328x1328 | none | does the card's square run, and at what cost |
| 2 | 928x1664 | none | the portrait size (the audit's refused 768x1024 class) |
| 3 | 1328x1328 | `blurry, low quality, watermark, text` | the pair: same seed, negative on |
| 4 | 1328x1328 | none (repeat of 1) | the pair's control: same seed, negative off, to see the reproducibility baseline |

Run 3 against run 1 is the "with and without" pair; run 4 repeats run 1 so a difference between 1 and 3 can be told from
nondeterminism (if 1 and 4 are byte-identical the pair is clean). Optional afterwards (not part of acceptance): the same
seed at 40 steps for one size, to see what the selectable steps buy.

Record per run: **peak VRAM** (MiB, with the idle baseline), **lowest free host RAM** (GiB), **wall time** (cold load
included; also seconds of sampling if Comfy reports them), peak GPU temperature, output size as decoded (must equal the
request), and the job's manifest (`graph` reference 1.1.0, `steps`, `final_negative_prompt`). Resource numbers are
recorded, never stops (`tools/qualification/README.md`); the run stops only on out-of-memory, a crash, device loss or the
wall-clock timeout (the profile's history timeout is 900 s). Expected from public facts only, not measured: the profile's
old floors are 11 GiB free VRAM and 28 GiB free RAM, which warn and do not block.

Acceptance (audit section 6 item 6): runs 1 and 2 complete at the exact requested sizes; runs 1 and 3 differ and 3 shows
the negative's effect on the owner's look (a rating or a plain written note, not a score); the manifests show the 1.1.0
graph and the negative text. Results go into this document and `MODEL_PROFILES.md` section 2.2d.

Time estimate: unknown (no earlier run; a 20B model with partial offload on this host, a cold load each job). Plan for
about 30 to 45 minutes of GPU in total including managed Comfy starts, and treat that as an estimate to be replaced by the
measured figures.

## Open decisions (owner)

1. ~~Admit 1472x1136 and 1136x1472 (what the reference pipeline makes from the card's 1472x1140 and 1140x1472)?~~
   **Decided 2026-12-05 (owner): yes**, as `qwen_image_20b_fp8` v3 with graph 1.2.0 (branch `claude/qwen-43-sizes`). Tests:
   `test_comfy_qwen_image_20b_v2_lim_qwen.py` (v3 sizes, v1 and v2 still refuse them, stored v2 replays as v2) and
   `test_comfy_image_backend_comfy100.py` (the runner sends the 1472x1136 and 1136x1472 payloads on graph 1.2.0). Not run on
   a GPU; the GPU plan above is unchanged and may add one 4:3 run.
2. The steps range 10 to 50 and the default 20: keep, or set the default from the GPU run.
3. Whether to build a small harness for this run or use the four ordinary jobs above.

## Result (2026-12-05)

**Run:** 4 of 4 completed through the `image_model_smoke` executor (Qwen 20B FP8 profile v3), seed 12345, 20 steps, cfg 4. Two earlier attempts of a generic harness failed on harness problems (an unclassified model name, then a webui-readiness hold) before anything ran. Evidence: `C:\Users\rob\qual\gpu-batch\qwen_run` and `C:\Users\rob\qual\gpu-batch\limqwen_run`; the sitting key is in `C:\Users\rob\qual\gpu-batch\_key_images`.

| Job | Size | Wall (s) | Peak VRAM (MiB) | Lowest free RAM (GB) |
|---|---|---|---|---|
| 1 | 1328x1328 | 132.6 | 11,124 | 26.3 |
| 2 | 928x1664 | 97.3 | 11,156 | 26.0 |
| 3 (negative on) | 1328x1328 | 107.2 | 11,060 | 26.1 |
| 4 (repeat of 1) | 1328x1328 | 107.2 | 11,124 | 26.0 |

Sizes are exactly as requested. Runs 1 and 4 are pixel-identical (the PNG bytes differ by metadata only), so the pair is clean; run 3 differs from run 1.

**Rating** (sitting `lim-qwen-negative`, one pair, same size and seed, negative on against off): better picture, with the negative; fewer flaws, without it; matches the description, tie.

**Reading against the acceptance line:** met as far as one pair can show. Runs 1 and 2 complete at the exact sizes, 1 and 3 differ, and the owner preferred the look with the negative while judging it to have more flaws, so a single pair does not favour on or off. The manifest check (graph version and negative text) was not extracted into this record. A dry run of `record-outcome` with the real key would record 1 item, arms with_negative and without_negative, "mixed: one arm led 2 of 3 measured point(s), none led all"; the key file needs rewrapping first (it is flat, the tool wants `{"key": {"qwen_negative__p01": ...}}`); nothing was written. Open decisions 2 and 3 above are unchanged.
