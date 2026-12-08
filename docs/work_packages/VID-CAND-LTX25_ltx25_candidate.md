# VID-CAND-LTX25: LTX-2.5 distilled image-to-video candidate and three-way comparison

Status: closed

Status: **three-arm comparison run and ranked blind on 2026-11-28: by the rule fixed before the run, LTX-2.5 (silent)
is "at least as good" as the A14B default and HunyuanVideo 1.5 8-step is "no clear case"** (section 7). Screening only.
**Adopted 2026-11-28 as an attested experimental option (section 10).** The 2026-11-27 run stopped after stage 0 because the frozen source images were not non-explicit; the comparison used
new sources the owner labelled instead. **Rematch against the current default, ranked blind 2026-11-28: LTX-2.5 stays
a selectable option and is not eligible to be proposed as the default** (section 7). The two workflows are `experimental`, never the Make Video default, never
preselected and not QUALIFIED.

Owner's words (2026-11-27): "Let's do both and compare. Still do the ltx-2.5 as well." The comparison is LTX-2.5
against HunyuanVideo 1.5 (VID-CAND-382) and the current default, Wan2.2 I2V-A14B 4-step 1.0.0.

## 1. Read first: the licence forbids sexually explicit content

LTX-2.5 is under the LTX-2.x Community License (dated 11 August 2026). Its Attachment A **incorporates Lightricks'
Acceptable Use Policy** "by reference" for the use of the model, its derivatives and the outputs, and says the version
in effect at the time of use governs. That policy (last updated 3 November 2026) has a section "Do Not Generate Sexually
Explicit Content": sexual intercourse or sex acts, content related to sexual fetishes or fantasies, incest or
bestiality, and erotic chats.

Sources, read 2026-11-27: the licence text at `https://huggingface.co/unsloth/LTX-2.5-GGUF/blob/main/LICENSE` (the
official model card links `https://github.com/Lightricks/LTX-2/blob/main/LICENSE-2_x`);
`https://static.lightricks.com/legal/ltx-acceptable-use-policy.pdf`.

Re-read 2026-11-28: the official GitHub copy is also marked "As amended: November 11, 2026" and does not say what
changed (the mirror copy lacks the line). A paraphrase-level comparison showed the same grant, revenue threshold,
incorporation of the policy and 20 restrictions, and no exemption for personal, private or local use. The policy is
still dated 3 November 2026.

- The policy's own text speaks of Lightricks "Products" (apps, web services, API). The licence applies it to the open
  model by incorporation. That reading is this record's, not legal advice.
- Adult content is in the owner's scope (value assessment, 2026-11-27). So LTX-2.5 can only be considered for work that
  is not sexually explicit, whatever its quality. Community "uncensored" fine-tunes are Derivatives under the same
  licence.
- The 2026-11-27 value assessment recorded "worldwide and free for personal use" and listed the use restrictions as not
  read. Both statements about territory and price hold; the use restriction was missing.
- This package adds no content filter and blocks nothing in StableNew. It states the restriction on the workflow
  (description, notes, fixed settings) and as a typed N1 warning (`video_licence_restriction`, declared by the catalog
  entry's `licence_warning`) that shows beside Queue and is recorded on each job.
- **Owner decision, 2026-11-27 (relayed by the orchestrator session):** still wanted, **for non-explicit clips only**.
  The owner approved downloading the five files of section 5 after accepting the gate themselves, and the section 7 run
  once the GPU is free and the app, Forge and ComfyUI are closed. Every suite prompt and source must be non-explicit:
  verified safe-for-work subjects, never the output library.
- **Owner confirmation of the sources, 2026-11-27 (relayed by the orchestrator session):** all 16 source images in
  VID-CAND-382's stage 1 and stage 2 suites come from the output library. Asked to choose between a new safe-for-work set
  and reusing them, the owner chose "I'll vouch for the 16", confirming they are non-explicit and allowing them for
  LTX-2.5. They are reused exactly as frozen (same paths and hashes). No agent opened them before the run. This covers
  these 16 files only; every prompt must still be non-explicit.
- **Source check, 2026-11-27, after stage 0: that confirmation does not match the files.** An agent opened all 16
  (hashes matching the suites): all but one contain nudity and several are sexually explicit. They must not be used
  with LTX-2.5, whatever was confirmed. **Lesson for any restricted-use model: open every source before the first
  generation; a statement about the files is not a check of them.**
- **Download, 2026-11-27:** the owner accepted the gate and the five files of section 5 were downloaded at the pinned
  revision (13:22-13:30 UTC), each matching its size and SHA-256, and placed as section 5 says.

- **Owner decision, 2026-11-28 (direct), on what users see:** warn that explicit use may violate the license and that
  the user takes that risk; do not control, block or disallow it. The typed warning now reads: "LTX-2.5: explicit
  content may violate its license." / "Its license includes a Lightricks use policy that bans sexually explicit
  content." / "StableNew does not check or block this. You are responsible for following the license, and you use it at
  your own risk." The 2026-11-27 rule for agent-run test sources and prompts is not changed by this. The workflow
  description, governance notes and fixed-settings line still state the restriction. Published specs are immutable,
  so the wording is version 1.0.1 of both ids (graph, files and settings unchanged); 1.0.0 stays registered with the
  warning its jobs recorded.
- **What the license and policy text say about scope, 2026-11-28:** the policy describes itself as covering Lightricks'
  own apps, web services and API; Attachment A is what applies it to the downloaded model. StableNew uses no
  Lightricks API (local ComfyUI nodes only). This record reads Attachment A as binding local use, and knows of no
  statement from Lightricks either way.

Other terms: free below USD 10M annual revenue (personal use free); the licensee must not remove or disable provenance
marks or watermarks and must disclose that disseminated content is machine generated; the licensor reserves the right
to restrict use in breach; New York law. Access to the weights is gated: accepting shares the account's contact details
with Lightricks. The text encoder's base model, Gemma 4 12B, is Apache-2.0
(`https://huggingface.co/google/gemma-4-12B-it`).

## 2. Package contract

- **Objective:** an experimental, catalog-registered LTX-2.5 I2V workflow (silent and with audio) that runs through the
  normal Video Workflow path, and one blind comparison with VID-CAND-382's arms.
- **Explicit exclusions:** no promotion; no change to A14B, Hunyuan specs or VID-CAND-382's frozen suites; no custom
  ComfyUI nodes; no runtime change. The build did no download, licence acceptance or GPU work; the download and the
  section 7 run come under the owner's later approval (section 1).
- **Execution class:** Standard (one catalog spec module, two picker-tier rows, one read-only tool package).
- **Model recommendation:** Claude Code Sonnet 5.5 High; Codex GPT-6.1 Sol High (`docs/AI_MODEL_SELECTION.md`).
- **Controller Surface Assessment:** no controller or coordinator file touched; no ratchet ceiling moved.
- **Token-efficient validation plan:** the two new test files, the catalog and picker tests, ruff, then
  `python tools/ci/run_pr_gate.py` and `tests/system tests/tools`.
- **Base:** `origin/main` `4a702000`, later merged with VID-FRAME (both the licence and the cropped-source warnings are
  kept); branch `claude/vid-cand-ltx25`.
- **Task start and session:** 2026-11-27T11:21Z; Claude Code session `local_31f44c29-0d98-4204-bd5a-15b788a5ac6a` with
  two web-reading subagents.

## 3. Verified facts (all read 2026-11-27)

### Established (primary sources or the installed runtime)

| Claim | Evidence |
|---|---|
| Release: LTX-2.5, a 22B joint audio-video diffusion transformer, `dev` and `distilled` checkpoints; repository revision `69ecadd4932572caf956135d41cbcdbd697aa442` (modified 2026-11-26); ComfyUI support announced 12 August 2026 | `https://huggingface.co/Lightricks/LTX-2.5` (card and Hub API); `https://blog.comfy.org/p/ltx-25-day-0-support-in-comfyui` |
| Official ComfyUI files: distilled and dev transformers in bf16 (42.0 GB), Comfy int8 convrot (21.5 GB) and, distilled only, NVFP4 (18.7 GB); Gemma 4 12B encoder bf16 (26.3 GB) or int8 (15.4 GB); two video VAEs (diffusion decoder 1.47 GB, convolutional 1.45 GB); audio VAE and vocoder (0.36 GB); x2 spatial upscaler (1.0 GB) | Hub file listing of `Lightricks/LTX-2.5` |
| ComfyUI needs 0.32.0 or later | the ComfyUI blog post above ("Update ComfyUI to the latest version 0.32.0") |
| The managed ComfyUI 0.38.0 already holds the nodes and the official templates (`video_ltx2_5_i2v.json`, `..._t2v`, `..._flf2v`), so **no runtime change is needed** | read-only inspection of the managed install (`comfy_extras/nodes_lt*.py`, `comfyui_workflow_templates_json` 0.1.96) |
| The template's I2V recipe: 8 distilled steps at half size, x2 latent upscaler, 3 steps at full size, `euler_ancestral`, CFG 1, 24 fps, tiled decode; optional prompt enhancer (a second Gemma model, off) | the installed template |
| Distilled: fixed 8-step schedule, CFG 1; width and height divisible by 32; frames `8n+1`; image-to-video and synchronized audio supported | model card |
| A plain (non-nested) video latent runs the model with no audio tokens, so a silent graph is genuinely audio-free | `comfy/ldm/lightricks/av_model.py` and `comfy/samplers.py` in the managed install |
| No ComfyUI changelog entry after 0.38.0 that was read mentions an LTX-2.5 fix; 0.40.0 adds a three-stage "DFR" template | `https://docs.comfy.org/changelog` (the part read verbatim) |
| Provenance marking (invisible, PixelSeal and AudioSeal) is opt-in in Lightricks' own `ltx-pipelines` (`--marker-root-path`); its page does not mention ComfyUI | `https://huggingface.co/Lightricks/LTX-2-Marking` |

### Community evidence (not controlled measurements)

- One RTX 3060 12 GB user: a 15 s 960x544 text-to-video clip "in just about 5 minutes" on the default ComfyUI
  workflow; system RAM, files and frame count not stated
  (`https://huggingface.co/Lightricks/LTX-2.5/discussions/25`, 12 August).
- GGUF quantisations (8.5-22.8 GB, e.g. `UD-Q4_K_XL` 14.0 GB) exist with published error tables
  (`https://huggingface.co/unsloth/LTX-2.5-GGUF`). They need the ComfyUI-GGUF **custom node**, which the managed
  runtime does not allow, so they are not used. NVFP4 gives no speed gain on this non-Blackwell card.
- Third-party guides disagree on a VRAM floor (12 GB to 16 GB). No official figure exists.

### Inferences

- 12 GB cannot hold the 21.5 GB transformer, so ComfyUI must stream it from RAM. About 39 GB of weights pass through
  the 48 GB host; A14B (about 37 GB of weights) left 10.7 GiB free in today's VID-CAND-382 run, so LTX-2.5 should fit
  with less margin.
- LTX-2.5's latent is 32x spatial and 8x temporal, so 768x1344x121 is about 16,000 tokens, half of A14B's 480x832x81.
  Time is likely dominated by weight streaming and the video decode.

### Unknown until a run

Time, VRAM and RAM peaks on this host; whether the diffusion video decoder fits 12 GB at 768x1344x121; identity and
anatomy on the owner's sources; behaviour on content the base model may not have been trained to draw; audio quality;
whether ComfyUI output carries any mark.

## 4. The candidate (implementation)

`src/video/workflow_catalog_ltx25.py`, registered in `build_builtin_workflow_specs`; both ids in the picker's
**Show experimental** tier. Two ids, each `1.0.0`, differing only in audio:

| Id | Output |
|---|---|
| `ltx25_distilled_i2v_v1` | video-only latent, `SaveImage`; StableNew encodes the frames at 24 fps (as A14B and Hunyuan) |
| `ltx25_distilled_i2v_audio_v1` | audio latent through both stages, `CreateVideo` + `SaveVideo`; ComfyUI encodes (the frames-out path has no audio), so its picture is not compared with other engines |

The two do not produce the same picture from one seed: audio changes the denoising.

Frozen values: portrait 768x1344, landscape 1344x768 (stage 1 at half; both edges multiples of 64; aspect 0.571
against A14B's 0.577; 2.6 times A14B's pixels); 25-121 frames, default 121 (5.04 s); the job's seed drives stage 1 and
stage 2 uses the template's fixed seed 42; `--disable-pinned-memory`; VRAM floor 9,500 MiB and RAM 24 GB advisory
(**unmeasured**); history timeout 2400 s; keep-warm 120 s. The template's long-side resize node is not used because
admission already prepares the source at the target size. Longer clips (the model's 10-15 s) are a later version.

## 5. Download list (downloaded and verified 2026-11-27)

Source: `https://huggingface.co/Lightricks/LTX-2.5` at revision `69ecadd4932572caf956135d41cbcdbd697aa442`. The gated
terms were accepted by the owner, not by an agent.

| File (repository path) | Bytes | Destination |
|---|---|---|
| `diffusion_models/ltx-2.5-22b-distilled-transformer-comfy-int8-convrot.safetensors` | 21,504,034,224 | ComfyUI models `diffusion_models` |
| `text_encoders/gemma4-12b-with-proj-ltx-2.5-comfy-int8-convrot.safetensors` | 15,372,969,374 | ComfyUI models `text_encoders` |
| `vae/ltx-2.5-video-vae-bf16.safetensors` | 1,472,223,346 | ComfyUI models `vae` |
| `latent_upscale_models/ltx-2.5-latent-spatial-upscaler-x2-bf16-1.0.safetensors` | 995,778,752 | managed ComfyUI `source\models\latent_upscale_models` |
| `vae/ltx-2.5-audio-vae-bf16.safetensors` | 364,866,540 | ComfyUI models `vae` |

Total **39,709,872,236 bytes (39.7 GB, 37.0 GiB)**. The first three and the last go to the desktop ComfyUI models
folders the managed runtime already searches. Its model-path file maps no `latent_upscale_models` folder, so the
upscaler goes into the managed install's own folder (under
`%LOCALAPPDATA%\StableNew\ManagedComfy\v0.38.0-py313`); a runtime reinstall would drop it. StableNew's missing-model
check (`src/services/model_file_health.py`) looks for it there. Not downloaded unless a
later version needs it: the convolutional VAE (1,452,269,922 bytes), the stage-1 fallback if the diffusion decoder does
not fit.

SHA-256, in table order:

```
c4279eeff115cbeaca494bd2183e7d768c38fe85a184dc6afbb7159157c44334
6ce688a0aa98a5fa36a9f1e6c3f42152a498cc2b53ee8c15674c64244f91487f
847e14ca7f3355debca0cea4eaa24ac0fbcdf0061da054ac89ca638a869ddba3
eb5a71fe4068ee87ccdb1c3aa635e547ca76bd2d30ae20ae889f2c325c0677e8
c52733d37f6a7fb7949c3dc0fb468c6cb2169e4d836983a73babb9f0d54837a5
```

How they were established: the Hub masks digests of a gated repository but publishes each file's Git LFS pointer id.
Each digest was read from a public copy and confirmed by rebuilding the pointer
(`version https://git-lfs.github.com/spec/v1`, `oid sha256:<digest>`, `size <bytes>`) and matching its Git blob id to
the official one. All five downloaded files matched their size and SHA-256 from this list.

## 6. Shared three-way comparison

Agreed with the VID-CAND-382 session on 2026-11-27: LTX-2.5 runs its own suites on the same images, prompts and seeds;
its comparison sheet goes in a separate folder; it stays off the GPU and the app until VID-CAND-382's stage 1 has
finished; its timings are labelled as measured in another session, with no speed ratio against A14B across sessions;
cases are joined only on equal image hash, prompt, negative prompt and seed, and VID-CAND-382's run folders are only
read. That agreement authorizes no LTX run.

Rules, thresholds, stop rules and budget are in `tools/qualification/vid_cand_ltx25/plan.py` and copied into the plan.

| LTX suite | Jobs | Seed | Cases |
|---|---|---|---|
| stage 0 smoke | 2 | 382 | two **different** VID-CAND-382 cases, cold then warm (VID-CAND-382's two identical smoke jobs returned a cached result) |
| stage 1 | 8 | 371 | VID-CAND-382 stage 1 cases, unchanged |
| stage 2 | 8 | 372 | VID-CAND-382 stage 2 hard cases, unchanged |
| audio | 4 | 371 | first four stage 1 cases plus one fixed sound sentence, audio workflow |

22 generations (cap 30), no automatic retry, 121 frames, RIFE off.

- **Rating:** `ratings.csv` per run (unchanged eval kit), then a blind sheet per stage built across runs:
  `threeway.csv` with names hidden, order shuffled from a recorded seed, and one ranking per dimension (fidelity,
  stability, motion), for example `B>A=C`. It takes up to four arms, so both Hunyuan step counts can be ranked.
- **Blindness limits:** resolution and frame rate can reveal an engine; and a case already rated with names visible is
  no longer blind. For a blind verdict, rank the three-way sheet **before** opening the VID-CAND-382 reports.
- **NO-GO:** any allocation failure or OOM; host commit >= 0.95; stage 1 action achieved below 6/8; more than one
  critical identity break; mean fidelity or stability below 4; or a 2+ point drop or a new break against A14B on 2+
  cases.
- **As good or better:** no NO-GO, stage 1 means within 0.25 of A14B, and LTX-2.5 ranked above A14B in at least half of
  the blind rankings.
- **Speed:** LTX-2.5's cold and warm times are reported as measured, with no cross-model verdict (orchestrator ruling,
  2026-11-27): it runs at 768x1344 against A14B's own size, and quality ranking comes first. No A14B re-run for speed
  in this package; if LTX-2.5 wins the blind ranking, a matched speed run is a follow-up with its own plan.
- **Audio:** reported, not gated (present, usable, in step with the motion, extra time and memory).
- **Recorded per job:** cold and warm wall time, VRAM, host commit and available RAM peaks, and failures.

## 7. Physical runs

### Three-arm comparison, 2026-11-28

**Authority:** the owner approved the written plan (9 pictures x 3 arms, Hunyuan at 8 steps), relayed by the
orchestrator session: "Yes, 8". It replaces the stage suites of section 6, which were not run.

**Sources:** nine of the owner's own generated pictures, each labelled safe-for-work by the owner (37 of 40 candidates
were) and opened by the agent before the run: clothed adults, no nudity or sexual pose. All 576x1024; five full body,
two half body, two portrait. Only 9:16 pictures, because the Hunyuan and LTX-2.5 specs each have one tall size and would
crop a 3:4 picture by about a quarter. Suite, prompts, labels and pictures stay outside the repository.

| Arm | Workflow (1.0.0) | Output |
|---|---|---|
| `a14b_full` | `wan22_i2v_a14b_4step_full_picture_v1` (Make Video default) | 480x832, 81 frames, 16 fps |
| `hy15_8step` | `hunyuan_video15_i2v_480p_8step_v1` | 480x848, 121 frames, 24 fps |
| `ltx25_distilled` | `ltx25_distilled_i2v_v1`, silent | 768x1344, 121 frames, 24 fps |

Seed 391, smoothing off, one attempt per clip, arm by arm. Code `841f9b49`, plan digest `3c5a4307e130`, suite SHA-256
`2017ff00f8cc20dbe7972a989278ad2eb10623a9900d1c697061d2eb53af24da`, eval run
`20261128_093148_vidcandltx25-threearm_eb9a95b8`; managed ComfyUI 0.38.0, torch 2.14.0+cu130.

**Result:** 27 of 27 completed, no retry, no out-of-memory, no stop rule, about 84 minutes. The read-only verifier's
identity checks passed, every clip decodes with its full frame count, and frames sampled from every clip showed no
broken or explicit output.

| Measure | A14B | Hunyuan 8-step | LTX-2.5 |
|---|---|---|---|
| First clip, includes model load (s) | 167 | 245 | 150 |
| Later clips, median (range) of 8 (s) | 127 (120-128) | 295 (209-392) | 107 (100-118) |
| Peak VRAM (MiB of 12,282) | 10,853 | 11,963 | 11,925 |
| Peak host commit fraction | 0.72 | 0.78 | 0.75 |
| Lowest available host RAM (GiB) | 5.0 | 5.8 | 9.8 |
| Peak GPU temperature (C) | 83 | 83 | 78 |

- All three make about 5 s of video, at different sizes and frame rates, so the times compare the specs as they ship,
  not equal output.
- Hunyuan (11,963 MiB) and LTX-2.5 (11,925 MiB) peaked above 11,500 MiB, the stop line of the V1-3 and V1-6 A14B
  test plans; this plan had no VRAM stop line. These are whole-card readings (951 MiB in use before the run). That
  line is retired: since 2026-11-28 peaks like these are recorded, not stops (`docs/Subsystems/Testing/TESTING_AND_CI.md` section 11d).
- Free RAM before each clip was recorded: lowest 5.8 GiB (stop rule 0.25 GiB).
- Another session's test run and an editor type check were using the CPU when the run started and were left alone, so
  times may be high. Hunyuan's wide range is unexplained.
- The eval kit marks the 121-frame clips `truncated`: its metrics measure the first 120 frames. The files hold 121.
- Automated motion and colour metrics exist in the run folder. They are not repeated here, and should not be read,
  before the owner has ranked: they can identify an arm.

**Rating:** one blind ranking sitting in the phone's To rate tab, `vidcand-ltx25-threearm` (nine pictures, clips A/B/C,
ranked on likeness, stability and motion, with notes). The running app sends it; it was registered with the app closed.
No agent fills it. Blinding is partial: sharpness and frame rate can hint at the model, and the Review tab may name it.

**Decision rule, fixed before the run:** for each challenger against A14B, its share over nine pictures x three
questions (ties split): at least 0.50, at least as good; below 0.33, not worth adopting; between, no clear case. Not
ready if any out-of-memory (none), host commit at or above 0.95 (peak 0.78) or more than one identity break in the
owner's notes. Screening only: nine pictures, one seed; nothing is promoted without a separate decision.

**Verdict, 2026-11-28** (the owner ranked blind; all 27 answers given; scored with the frozen key):

| Challenger against A14B | Likeness | Stability | Motion | Share | Rule |
|---|---|---|---|---|---|
| LTX-2.5 distilled, silent | 0.50 | 0.50 | 1.00 | 0.67 | at least as good |
| HunyuanVideo 1.5 8-step | 0.50 | 0.50 | 0.11 | 0.37 | no clear case |

- Likeness and stability were ties across all three arms on all nine pictures, so the shares differ on motion only.
- LTX-2.5 was ranked first for motion on all nine pictures, above A14B and Hunyuan. A14B beat Hunyuan on eight.
- One note: on one picture the LTX-2.5 clip added a camera zoom the prompt did not ask for, which may have flattered
  its motion rank. Counting that picture against LTX-2.5 instead gives motion 0.89 and share 0.63: same rule outcome.
- Not-ready conditions: none met (no out-of-memory, commit 0.78 at most, no identity break noted).
- This does not make LTX-2.5 a default or a recommendation. It can only be considered for work that is not sexually
  explicit (section 1).

### Result, 2026-11-27 (code `7b5c0a9e`, plan digest `81ab7ed14043`, run `20261128_001904_vidcandltx25-stage0_29babf76`)

Preflight passed (ComfyUI port free, 11.5 GiB VRAM and 23.4 GiB RAM free, PCIe x16). Both stage 0 jobs completed, with
no allocation failure, device loss or stop rule. The read-only verifier's identity checks all passed.

| Measure (silent workflow, 768x1344, 121 frames, 24 fps) | Value |
|---|---|
| Wall time, cold / warm (one job each) | 192.9 s / 123.9 s |
| Peak VRAM | 11,794 MiB of 12,282 MiB |
| Peak host commit fraction | 0.70 |
| Lowest available host RAM | 12.5 GiB |
| Peak GPU temperature | 75 °C |
| Output | both clips decode fully (H.264, 121 frames) with the diffusion video decoder |

Other sessions' test suites were using the CPU at launch, so the times may be a little high. Quality was not assessed
and nothing was rated.

**Both stage 0 sources contain nudity and one is sexually explicit.** Generating from them broke the owner's condition
and, for the explicit one, the licence's use policy (the AUP condition of section 1). The run stopped there. The two
clips and their frames remain on the host, unpublished and unrated, **awaiting the owner's decision**: asked about
deleting them, the owner did not say yes (2026-11-27), so no agent may delete, publish or reuse them.

**Next (owner, 2026-11-27, relayed by the orchestrator session): new clothed sources, picked and classified by the
owner.** Candidates go to the owner to be labelled safe-for-work or not, with their framing; only after that is a new
GPU plan proposed, with 8-16 owner-confirmed safe-for-work sources across all three arms. An agent opens every chosen
source before the first generation. The suites built for this run must not be reused.

**Classification sitting, 2026-11-27:** 40 candidates (ten per named character, from the SDXL variants of the owner's
character packs, picked from prompt metadata without opening any picture) are registered in the phone's To rate tab as
`eval-sources-stormlight-2` (`-1` was withdrawn unanswered: a name collision had listed three pictures twice), an
existing RG-170 `choice` sitting: safe-for-work or not (safe-for-work defined there as
no nudity and no sexual pose or act), framing, an optional flawed-picture flag and notes. Nothing is generated from it.
The owner's answers become a private source-labels file for later evaluations; the selection and labels stay outside
the repository.

### The plan as approved (kept for the record)

Before any of it: the section 5 files present with matching SHA-256; VID-CAND-382 reports the GPU free; VID-FRAME's GPU
test, which is queued first, has finished; StableNew, Forge and ComfyUI closed; and a one-line go/no-go check to the
owner (relayed by the orchestrator session) before the run starts.

VID-CAND-382's stage 1 has run. Its stage 2 has not (it waits on the owner's choice of 8 or 12 steps), so the LTX stage 2
three-way sheet can be built only after it does.

1. **Offline, no GPU.** From a clean worktree at the accepted commit, build the suites and plan. This writes four new
   suite files into the owner's `<Output>\eval_plans\video` folder and a plan into a private folder; report the digest.

   ```powershell
   python -m tools.qualification.vid_cand_ltx25 build --stage1-suite <Output>\eval_plans\video\20261125_vidcand382_stage1_head_to_head_v001.suite.json --stage2-suite <Output>\eval_plans\video\20261125_vidcand382_stage2_hard_cases_hy8_v001.suite.json --suites-out <Output>\eval_plans\video --plan-out <private folder> --base-commit <sha>
   ```

2. **Runner.** A copy of VID-CAND-382's private operator runner with the LTX plan and stage names: production chain
   (preview, one submit, queue, `run_once`), a stage-local job database, outputs under `<Output>\video_eval`, a
   one-second memory and GPU sampler with naive-UTC timestamps (the verifier cannot read zoned ones). A dry preview
   first. Preflight: ComfyUI port free, `--disable-pinned-memory`, at least 10,000 MiB VRAM and 15 GiB RAM free, PCIe
   x16.
3. **GPU, in order, stopping at the first stop rule:** stage 0 (2 jobs) -> stage 1 (8) -> stage 2 (8) -> audio (4).
   After stage 0, go on only if both jobs completed and the clip decodes. Per-job budget 1500 s. Duration is
   **unmeasured**; expect 1-3 hours, and at most about 9 hours if every job used its whole budget.
   - **Stop rules:** device loss, allocation failure or any retry; commit >= 0.97, available RAM < 0.25 GiB or headroom
     < 1 GiB. The runner stops only a ComfyUI it launched. No settings change and no rerun within the frozen plan.
     (As frozen for this completed run. A new plan records commit and RAM and stops only on a real failure: `docs/Subsystems/Testing/TESTING_AND_CI.md` section 11d.)
   - If stage 0 fails in the video decode, stop and report: the convolutional VAE is a new version and a new download.
4. **Offline.** Verify each run (identity, wall time, telemetry), build the blind sheets, report. The owner rates; an
   agent never fills a sheet.

   ```powershell
   python -m tools.qualification.vid_cand382 verify --run-dir <LTX run> --suite <LTX suite> --stage stage1 --plan <LTX plan> --jobs-db <stage jobs db> --telemetry <telemetry.json>
   ```

   ```powershell
   python -m tools.qualification.vid_cand_ltx25 threeway --source <382 stage 1 run> a14b_base --source <382 stage 1 run> hy15_8step --source <LTX stage 1 run> ltx25_distilled --seed 382 --out-dir <Output>\video_eval\vidcand_threeway_stage1
   ```
### Rematch against the current default, 2026-11-28

The owner decided that LTX-2.5 could become the default, asked for a rematch against the current one and approved the
frozen plan and the licence confirmation ("Yes, approve"). Design, decision rule and stop rules:
[VID-CAND-LTX25_rematch_plan](VID-CAND-LTX25_rematch_plan.md).

Frozen run: code `0e62135b` (its option code `4e98be2a` merged unchanged), plan digest `2325464f904e`, suite SHA-256
`d936bf0b41754f5f3ae6d1d29b2486e7981760248f7c5ffe735e7d51032c310b`, smoke run
`20261128_160626_vidcandltx25-rematchsmoke_cf3a3cc5`, main run `20261128_161155_vidcandltx25-rematch_9e5dccca`.

**Result:** smoke 2 of 2 and main 36 of 36 completed, no retry, out-of-memory or stop rule. Every clip decodes with the
expected size and frame count, and frames sampled from each showed nothing broken or explicit.

| Measure (main run, 18 clips per arm) | A14B full picture 1.1.0, CK | LTX-2.5 1.1.0, silent |
|---|---|---|
| Sizes | 480x832, 544x720; 81 frames, 16 fps | 768x1344, 896x1152; 121 frames, 24 fps |
| First clip, includes model load (s) | 183 | 145 |
| Later clips, median (range) of 17 (s) | 90 (87-136) | 100 (97-109) |
| Peak VRAM (MiB of 12,282) | 11,306 | 11,883 |
| Peak host commit fraction | 0.64 | 0.65 |
| Lowest available host RAM (GiB) | 8.5 | 12.3 |

- Against the CK default, LTX-2.5 is no longer the faster of the two on later clips. Sizes, frame counts and frame rates
  differ, so the times compare the workflows as shipped.
- Smoke at 896x1152: 185 s and 110 s, peak VRAM 11,865 MiB.
- Other sessions' test suites were running (22.8 GiB of RAM available at start), so times may be high. Peak GPU
  temperature 86 C.

**Rating:** the owner ranked the blind sitting `vidcand-ltx25-rematch` on 2026-11-28 (18 pictures, clips A and B,
five questions, all 90 answered). Scored with `threeway.score_sheet`; the answers stay in the blind folder
(`phone_ranking.csv`, `threeway_filled.csv`, `threeway_key.json`).

| Question | LTX-2.5 preferred | A14B preferred | Tie | LTX-2.5 share | Needed to be eligible |
|---|---|---|---|---|---|
| Which would you keep? | 10 | 1 | 7 | **0.75** | at least 0.72: met |
| Looks like the source | 0 | 0 | 18 | 0.50 | at least 0.50: met |
| Stable (no warping) | 0 | 1 | 17 | **0.47** | at least 0.50: **not met** |
| Did what was asked, nothing unasked | 5 | 4 | 9 | 0.53 | at least 0.50: met |
| Better motion | 17 | 1 | 0 | 0.94 | reported, does not decide |

**Verdict, by the rule fixed before the run: stays a selectable option.** It is not eligible to be proposed as the
default, because one of the three guard questions is below 0.50. No out-of-memory, host commit 0.65, and no note
reports an identity change.

- The miss is one picture: 17 stability ties and one for A14B, whose note says the LTX-2.5 clip showed a reflection-like
  light across the face. The owner did not call it unnatural, but it was not asked for. This is not evidence that
  LTX-2.5 is less stable; the rule's 0.50 floor, with ties split, lets a single picture decide. The rule is applied as
  written.
- Notes on unasked or wrong content, LTX-2.5: an added smile, an added zoom-in, the light above. A14B: an added second
  sword, a wrong-looking hand grip. Neither turned the page in the page-turn case.
- Motion: smoothing was off in both arms (16 fps against 24 fps), and one note says an A14B clip looked as if it needed
  smoothing, so part of the motion lead may be frame rate.
- By shape, descriptive only (14 pictures at 3:4 and 4 at 9:16; the plan's "13 and 5" was wrong): keep 0.71 and 0.88,
  prompt 0.46 and 0.75, stability 0.46 and 0.50.
- This is one owner, one seed and one ranking of tall safe-for-work pictures: a screening preference, not
  qualification. Changing the default would take a new owner decision that departs from this rule or new evidence.

## 8. Acceptance and evidence boundary

| Category | What |
|---|---|
| Implementation | Spec module and registration, picker tier, the upscaler folder in the missing-model check, `tools/qualification/vid_cand_ltx25`, this record, VIDEO_PIPELINE, CODEX_MAP, CODE_MAP and tools README entries |
| Demonstration | `tests/video/test_vid_cand_ltx25.py` and `tests/tools/test_vid_cand_ltx25_eval.py`: registry, opt-in, pins, graphs, probe, fake-Comfy runs, eval-kit admission, three-way sheet, all on synthetic data. Graph inputs were checked by reading the installed node sources; **the real ComfyUI has accepted only the silent graph; the audio graph is unvalidated** |
| Physical | Silent LTX graph: 2 stage 0 clips (2026-11-27) and 9 comparison clips beside 9 A14B and 9 Hunyuan clips; the rematch's 2 smoke and 18 clips beside 18 A14B (section 7). Not qualification evidence |
| Qualification | None. No ledger entry |
| Held or unverified | Qualification or approval of any version; the audio workflow (never run); square and landscape output on the GPU; other seeds; a matched-size speed run |

## 9. Recommendation and smallest next step

LTX-2.5 runs on 12 GB at 768x1344x121 in under two minutes warm. In both blind rankings its motion was preferred to
the A14B default's, and in the rematch the owner would keep its clip more often (0.75). It did not meet the rematch's
bar to be proposed as the default (stability 0.47, one picture), so **it stays the experimental option of section 10
and A14B stays the default**. No further run is recommended now. The two stage 0 clips are still kept, undecided.

## 10. Adoption as an attested experimental option (2026-11-28)

Owner decision, 2026-11-28: **"Add it as an option, let user attest to non-explicitness (no checks or blocks)."** Earlier
the same day: warn only; explicit use may violate the LTX licence and the user takes the risk; no control, block or
disallow.

- Both ids stay `experimental`, in the picker's **Show experimental** tier, never the default or preselected. The one
  spec change is 1.0.1, the reworded warning (section 1); 1.0.0 stays registered, and graphs, files and VRAM readiness
  values are the same in both.
- Every Queue asks for the confirmation and records it on the job and clip manifest (VIDEO_PIPELINE section 1.1.1).
  Only a missing record refuses a job. This adds no content check, source-label check or classifier, so section 1's
  restriction rests on the user's statement. The "open every source first" lesson of section 1 still applies to agents.
- Section 1's "for non-explicit clips only" is now each user's own confirmation rather than a rule StableNew enforces.
- The confirmation sentence opens with the 1.0.1 warning's title: "LTX-2.5: explicit content may violate its license.
  I confirm this source and prompt are not sexually explicit." It covers 1.0.0 too (it is declared by workflow id).
- The 1.0.1 description and notes still read as an eval candidate; changing them needs another spec version.
- Peak VRAM in section 7 was 11,925 MiB of 12,282 MiB. No preflight or stop rule was changed.
- The audio workflow has never run. No physical run was made for this change.
- Execution class: Standard. Model recommendation: Claude Code Sonnet 5.5 High; Codex GPT-6.1 Sol High. Controller
  Surface Assessment: small pass-through arguments on existing video submit methods; no new controller responsibility.
  Validation: `tests/video`, relevant `tests/gui_v2`, ruff ratchets, code map, PR gate, `tests/system tests/tools`.
