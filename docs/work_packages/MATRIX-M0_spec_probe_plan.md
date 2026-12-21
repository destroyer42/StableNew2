# MATRIX-M0: spec, offline capability probe, plan, writer

Status: open

`tools/matrix/` is a tool. Nothing in `src/` imports it, and it runs no jobs, contacts no backend, touches no GPU and
writes no batch inbox. GPU jobs run only through the idle-GPU batch inbox (MATRIX-M3, later).

```
python -m tools.matrix probe  --dry-run     # one outcome per cell, as a short table
python -m tools.matrix plan                  # the runnable cells in order, plus the digest
python -m tools.matrix write  --dry-run     # prints what would be written; without --dry-run writes the two files
```

Inputs the owner or orchestrator may pass: `--asset-cache` / `--webui-root` (the asset registry's persisted cache, read
without a refresh), `--model-root` (folders scanned for bare file names, e.g. the Comfy model folders), `--ledger`,
`--main-sha`, `--out` (default `docs/private/model-catalogue/data/`, never committed). With no inventory given, every
needed model counts as absent, so most cells come out `missing`; that is the honest answer, not an error.

## What a cell is

A **cell** is one model family times one feature, id `family.feature` (for example `qwen_image.negative_prompt`,
`wan22_5b.driver`). A cell is not a ledger row. The families come from the app's own registries and are listed in
`tools/matrix/spec/families.v1.yaml`: SDXL (Pony and Illustrious checkpoints included), FLUX.1, Z-Image, Ideogram 4 and
4.6, FLUX.2 Klein, Qwen-Image, and the video families Wan 2.2 A14B, Wan 2.2 5B (with Fun-Control), Wan Animate 2,
Wan 2.1 (MagRef, WanMove) and LTX-2.5. Image features: `txt2img`, `img2img`, `negative_prompt`, `lora`, `hires`,
`adetailer`, `upscale`. Video features: `i2v`, `flf`, `driver`, `lora`, `audio`. Masks and ControlNet come with M6.
`probes.v1.yaml` holds one probe per cell: its intent fields, the checks a later run applies (M2 owns them), and what
makes the cell refused, missing or needs_owner. Both files have a JSON schema next to them and a schema test; a test
also fails when the app registers a video workflow that no family claims (Hunyuan 1.5 is listed as excluded: retired).

## The four probe outcomes (strongest first)

| outcome | meaning | where it comes from |
|---|---|---|
| `refused` | the product refuses it, and the reason is the product's own | model policy / exact profile (`policy_for_profile`, `sdxl_policy_with_evidence`), the video workflow registry (no workflow supports the feature), a ledger NO-GO |
| `needs_owner` | an owner decision is open | `owner_decisions` in the probes spec (all LTX-2.5 cells), a ledger HOLD |
| `missing` | a needed model, LoRA or asset is not installed | the profile's required files, the workflow's `model_file` dependencies, a checkpoint of the family, an installed adetailer/upscaler model; a LoRA cell is probed only if a LoRA of that family is installed, otherwise `missing` with "ask Rob" |
| `runnable` | nothing above applies | |

For video cells an open owner decision wins over everything, so every LTX-2.5 cell stays `needs_owner`.
Custom ComfyUI nodes are not checked yet (only stock-node and model-file dependencies are read); that is left for M3.

## The plan and its digest

The plan lists the `runnable` cells in spec order. Its `digest` is the sha256 of the canonical JSON (sorted keys, no
spaces) of: the spec versions (version number plus a content hash of each spec file), every probe result, and the main
SHA. The same inputs give the same digest; changing a spec file, an inventory, a ledger status or the SHA changes it. A
later run quotes the digest to prove which plan it ran.

## ran_pass / ran_fail versus validated

- A check on a run says only `ran_pass` or `ran_fail`. M0 runs nothing, so it writes neither: `check_state` is `null`.
  A state already recorded by a later package is kept; any other word (including "validated") is dropped.
- A cell is `validated` only when every ledger row its probe names (`ledger_ids`) has status `USABLE` in
  `tools/qualification/system840/ledger.v1.json` (a canonical run with peaks, plus the owner's PASS or keep with the
  sitting). The ledger is read, never written, and a check result never makes a cell validated.

## Output files

`matrix_features.json` (one entry per cell: probe outcome and reason, workflow id, `check_state`, `validated`, ledger rows and
their status, plus the plan digest and main SHA) and `matrix_timings.json` (`runs`, empty until M5/M3 add timings; existing
entries are kept). Both go to the private catalogue folder, which is gitignored.

The two names carry the `matrix_` prefix because `refresh_catalogue.py` owns `features.json` and `timings.json` in the same
folder (other layout). `write` refuses to overwrite an existing file whose `schema` is not the matrix one: it checks both
files first and writes neither on a refusal.
