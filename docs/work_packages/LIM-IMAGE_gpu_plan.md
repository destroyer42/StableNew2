# LIM-IMAGE GPU plan: Z-Image img2img re-work (FP8 v5, full precision v3)

Status: **run 2026-12-04 (GPU-1204): 22 of 22 jobs completed (FP8 v5 11/11, full precision v3 11/11), no failure, no stop; the owner has not rated the blind sittings yet.**
Run on Claude Code Sonnet 5.5 (High), owner's go-ahead in chat the same day, StableNew closed, PCIe x16 Gen4 confirmed
before each group. Record: section "Run record 2026-12-04" at the end. Written 2026-12-04 before the run; the plan
needed the owner's go-ahead for this exact plan (`tools/qualification/README.md`), StableNew closed (the harness starts and stops its own managed
Forge), and the PCIe link confirmed at x16 Gen4 first (`docs/Subsystems/Runtime/DIAG-GPU-160_PCIe_Gen4_Resolution.md`).

Code under test: LIM-IMAGE item 3 (`docs/Subsystems/Image/MODEL_PROFILES.md` section 2.2g). The code admits img2img on
one existing picture for any denoise in (0, 1] and warns that it is not qualified. This run is what would let the
warning carry a range, or say there is none.

## What it answers

1. Does the admitted request run end to end on managed Forge for both files (FP8 v5 and full precision v3), with the
   shift on the img2img request and the pinned modules selected before it?
2. Which denoise strengths keep the source and still change it, for a picture made by Z-Image and for one that was not?
3. Does the size swap (a picture whose size is not a multiple of 16) look right?
4. Does the img2img + ADetailer chain run and keep the owner's ADetailer strengths?

It does not qualify the profile (`qualification_status` stays `not_gpu_qualified`), and it does not cover masks,
outpaint, upscale, LoRA or the BF16 LoRA slot (audit Z9; see the end).

## The matrix

Two source pictures, picked by the owner before the run (copied into the study folder, never modified):

- **A**: a Z-Image picture at 1024x1024 or another admitted size (the common case: re-working your own output).
- **B**: a picture whose size is not a multiple of 16 (for example 1000x1500, or a phone photo), so the size swap runs.

Denoise values: 0.30, 0.45, 0.60, 0.75, 0.90. One fixed prompt per source (its own recorded prompt), one fixed seed,
Euler / Beta / 9 steps / CFG 1.0 / shift 9.0 from the lock (nothing else varies).

| Block | Jobs |
|---|---|
| FP8 v5, img2img: 5 denoise x 2 sources | 10 |
| Full precision v3, img2img: 5 denoise x 2 sources | 10 |
| img2img + ADetailer, source A, denoise 0.60, each file | 2 |
| Total | 22 |

Each job is a normal queued re-work compiled by `ReprocessJobBuilder` (the same builder Review and the phone use) and
run through JobService, the queue and `run_njr`. Files run in two groups (all FP8, then all full precision) so the model
loads twice, not twenty times.

## Time estimate

From the 2026-11-30 smoke table (`MODEL_PROFILES.md` section 2.2f: FP8 1024x1024 txt2img 8.9 s warm, 38.9 s with the
model load) and the full-precision run (median 18.3 s, transformer partly offloaded). An img2img at denoise d samples
roughly d of the 9 steps plus an encode, so these are estimates, not measurements:

| Part | Estimate |
|---|---|
| Managed Forge start and stop (twice, one per file) | 2 x 2 to 3 min |
| First job of each file (model load) | about 40 s FP8, 1 to 1.5 min full precision |
| FP8 jobs (11) | about 5 to 9 s each, about 1.5 min |
| Full precision jobs (11) | about 10 to 18 s each, about 3 min |
| **GPU total** | **about 15 to 20 min** |
| Blind sitting on the phone: 22 results, 2 sittings of at most 11 | about 10 to 15 min of the owner's time |

Resource numbers are recorded, never stops (`tools/qualification/README.md`): peak VRAM, host-RAM low, commit and time.
The run stops only on out-of-memory, a crash, device loss or the wall-clock timeout. Full precision on this 48 GB host
has run with free RAM down to 0.01 GiB; that is a recorded figure, not a stop.

## How the owner rates it, blind

Same mechanism as the ADetailer study sittings (`tools/qualification/adetailer_study/sittings.py`, the phone's rating
task through `register_rating_task`): the sitting carries ids, fixed wording and pictures only. Which file, source or
denoise an item is stays in a key file in the study folder, outside the repository, until the report. Item ids are
digests and the order is shuffled, so the order says nothing about strength. At most 16 pictures per sitting.

Each item shows the source and one result side by side, and asks three questions (enum answers, one tap each):

1. **How different from the source?** Same picture / A little changed / Clearly changed / A different picture.
2. **Quality against the source:** Worse / The same / Better / Can't tell.
3. **Problems:** None / Face / Hands / Artifacts or seams / More than one.

An item with a visibly broken result (black frame, duplicated subject, tiling) is marked as such; the harness also
flags them from the images' decoded size and metadata. The two img2img + ADetailer items are rated in the same sitting
and keyed apart.

## Reading it

- **Range**: the denoise values where "quality" is not "worse" and "how different" is not "a different picture", on both
  sources and both files. If they agree, the warning text can state the range; if not, it stays "not qualified" and says
  what was seen. Nothing is enforced either way: the validator keeps accepting (0, 1] until the owner decides a range.
- **Size swap** (source B): the swapped size is judged by the same two questions.
- **FP8 against full precision**: reported side by side; this is not a ranking of the files.
- **Request check** (automatic, from each job's recorded request and `/options` readback): steps 9, CFG 1.0, Euler,
  Beta, `distilled_cfg_scale` 9.0, no negative, checkpoint and module set as pinned, `init_images` one, size as stated
  in the Preview notice.

## Harness command

The harness is `tools/qualification/zimage_img2img/` (ADS-1 shape: plan digest, `--approved-plan-sha256` gate, managed
Forge start and stop, key file, phone sittings). Jobs are compiled by `ReprocessJobBuilder` and run through
JobService, the queue and `run_njr`; nothing calls Forge directly. `DIR` is under the evidence area
(`D:\StableNew-Assets`, behind the C: junctions), outside the repository. Run from the repository root with the
project interpreter.

    python -m tools.qualification.zimage_img2img init --root DIR --source-a A.png --prompt-a "A's prompt" --source-b B.png --prompt-b "B's prompt"
    python -m tools.qualification.zimage_img2img plan --root DIR
    python -m tools.qualification.zimage_img2img run --root DIR --file fp8 --approved-plan-sha256 DIGEST --pcie-x16-confirmed
    python -m tools.qualification.zimage_img2img run --root DIR --file bf16 --approved-plan-sha256 DIGEST --pcie-x16-confirmed
    python -m tools.qualification.zimage_img2img sittings --root DIR
    python -m tools.qualification.zimage_img2img report --root DIR

- `init` copies the two pictures in (originals only read). A must be an admitted size; B must have a side that is not a
  multiple of 16, or `init` refuses (the size swap would not run).
- `plan` (and `run` without the digest) compiles and checks all 22 jobs, prints cell, denoise, file, source hash, run
  size, seed and expected warnings/notices, and the plan digest. It contacts nothing. A missing or changed source
  refuses the plan. The digest covers all 22 jobs: the owner approves it once for both `run`s.
- `run` needs the matching digest and `--pcie-x16-confirmed` (the owner has checked x16 Gen4), then starts managed
  Forge (StableNew must be closed; the application lock refuses otherwise), runs the group, stops Forge and writes
  `runs/<file>/results.json` (per-job wall time, flags for a black frame, wrong size or unreadable output; peak VRAM and
  host-RAM low from the sampler, recorded, never a stop) and `manifest.json`. A group is never submitted twice.
- `sittings` registers the blind sheet from both results files: 22 items in 2 sittings of at most 11, ids are digests
  in shuffled order, result pictures are re-saved without metadata, and the labels stay in `sittings/*.key.json`.
  `report` reads the answers against the key.

Not automatic yet: the per-job `/options` readback of the request check (the request itself is checked at compile
time: locked recipe, profile, denoise, seed, admission).

## Needs before it can run

- The owner's go-ahead for this plan (matrix, sources, the 22 jobs and the digest).
- StableNew and any other Forge or ComfyUI process closed; the GPU link width confirmed.
- The two source pictures chosen and copied in.
- The `tools/qualification/zimage_img2img/` harness (the follow-up PR) reviewed and merged.

## Left out on purpose

- **BF16 LoRA slot (audit Z9).** Not added in LIM-IMAGE. The two pinned LoRAs and their bounds (strength 0.4 to 1.0,
  combined 1.4) were pinned and exercised against the FP8 transformer's version 3. Giving full precision a LoRA slot is
  a new profile version plus one run of a pinned LoRA on the BF16 file (the audit's accept test), so it is a later
  package, not a catalog edit.
- **Upscale (audit Z3)** and masked inpaint or outpaint on Z-Image: still refused.
- **Learning's stage list**: Learning does not offer img2img for Z-Image; a range from this run would be the reason to.


## Run record 2026-12-04 (GPU-1204)

Run on Claude Code Sonnet 5.5 (High) from branch `claude/gpu-1204`, StableNew closed (ports 7860/8188 free, no `src.main`),
PCIe 4 of 4 and x16 of x16 before each group. Plan digest approved by the owner's go-ahead in chat:
`536db766d0f61c79a6da75566655a288c72d5c645741512f7a47fd4787212a1a`. Study folder (outside the repository):
`C:\Users\rob\qual\limimage\study`; sources and hashes in `C:\Users\rob\qual\limimage\source_record.json`.

| Item | Value |
|---|---|
| A (admitted size) | Z-Image FP8 picture, 1024x1024, a spearman in a blue uniform, `output\Pipeline\20261017_163527_Stormlight_c-zImageTurb3fnKJ-none\txt2img_p01_v01_Stormlight_aad3bef2.png`, SHA-256 `a5d22eba6c5e...` (copied unchanged) |
| B (size swap) | Pillow centre crop to 1000x950 of the same folder's `txt2img_p04_v01_Stormlight_12d97c13.png` (armoured commander, 1024x1024, SHA-256 `69df572b53e8...`); the crop is a new file, SHA-256 `79ddfb7da77e...`, and runs with its recorded prompt |
| Both pictures | clothed, viewed before use |
| FP8 v5 | 11 of 11 completed, no flag (black frame, wrong size, unreadable), 5.1 to 33.4 s per img2img job (33.4 s is the first, with the model load), 54.1 s for img2img + ADetailer; peak VRAM 11,186 MiB (baseline 1,779), host-RAM low 0.48 GB, peak GPU 73 C |
| Full precision v3 | 11 of 11 completed, no flag, 8.1 to 40.9 s per img2img job (40.9 s first), 79.9 s for img2img + ADetailer; peak VRAM 11,306 MiB (baseline 1,788), host-RAM low 0.01 GB (recorded, not a stop), peak GPU 70 C |
| Stops | none; no device loss, no `nvlddmkm` event, no resource refusal |
| Notes | the runtime admission state logged `degraded` (cause `process_warning`: "suspicious long-lived StableNew-like processes detected"), a warning the runs continued past; the harness's `plan` listed the expected `image_mode_unqualified` warning and the lock notices |

Blind sittings: `limimg-01` and `limimg-02` (22 items, ids are digests, shuffled) are registered in the default rating
folder (`default_rating_folder()`, shared by every checkout on this PC), for the phone. The key (`study/sittings/*.key.json`)
stays in the study folder. An unblinded contact sheet for the report meeting (do not look at it before rating) is
`C:\Users\rob\qual\limimage\contact_sheet_UNBLINDED.png`.

The owner's blind ratings of these sittings are in "Ratings 2026-12-05" below.

## Ratings 2026-12-05

The owner rated `limimg-01` and `limimg-02` blind (22 items); source: `C:\Users\rob\qual\limimage\study\report.md`.
Each cell is difference / quality / problems. A = admitted size, B = size swap. "ad" = ADetailer after img2img at 0.60.

| Denoise | FP8 A | FP8 B | BF16 A | BF16 B |
|---|---|---|---|---|
| 0.30 | little / better / none | little / cant_tell / none | little / same / none | little / worse / face |
| 0.45 | clearly / worse / face | little / same / hands | little / better / none | little / same / none |
| 0.60 | clearly / same / none | little / better / none | clearly / same / none | clearly / same / none |
| 0.60 + ad | clearly / same / none | not run | clearly / same / none | not run |
| 0.75 | clearly / worse / artifacts | clearly / worse / face | clearly / better / none | clearly / better / face |
| 0.90 | clearly / worse / face | clearly / same / none | clearly / same / none | clearly / better / none |

**Applying "Reading it":** the only denoise with no "worse" and no "a different picture" on both sources and both files is
0.60 (the report's own line: `Denoise values with no 'worse' and no 'different picture': [0.6]`).

**What was seen:**

- 0.30 to 0.45 changed little and were mixed: FP8 A at 0.45 was worse with face problems, BF16 B at 0.30 was worse.
- 0.75 to 0.90 were often worse on FP8 (face and artifacts) but better or the same on BF16.
- ADetailer after 0.60 was rated "same" on both files.

**Decision:** one point is not a range, so the profile stays "not qualified" and nothing is enforced; the validator keeps
accepting (0, 1]. The warning text now says one blind test has been rated, that 0.6 was the only strength not rated worse,
and suggests starting at 0.6.
