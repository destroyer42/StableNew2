# MATRIX-M1: image probe intent through the product's own builders

Status: open

Rob reviews. Builds on [MATRIX-M0](MATRIX-M0_spec_probe_plan.md). Offline: no job runs, no batch inbox
write, no download, no GPU, no ledger write. Video intent is M4; masks and ControlNet are M6.

## What it does

Every `runnable` image cell gets one complete, concrete intent (`tools/matrix/intent.py`, `INTENT_VERSION = 1`):

| field | value |
|---|---|
| prompt | a still life of pears (no people, ever); seed 1234 |
| negative prompt | a fixed short list; the bare `txt2img` cell carries none, so it isolates the mode |
| size, steps, guidance, sampler, scheduler | the exact profile's own values and first geometry (`product.image_defaults`); SDXL: 1024x1024, 24 steps, 6.0, DPM++ 2M Karras |
| `lora` | one installed LoRA of the family, weight 0.7, as the `<lora:name:0.7>` prompt tag |
| `hires` | enable_hr, scale 1.5, Latent, denoise 0.5, 10 second-pass steps |
| `adetailer` | the first installed ADetailer model, face pass, confidence 0.3 |
| `upscale` | the first installed upscaler, factor 2.0 |
| `img2img` | denoise 0.45, source = a generated 256x256 test pattern PNG (stdlib, never one of the owner's pictures) |

A LoRA cell with no installed LoRA of its family stays `missing` ("ask Rob", M0). LTX-2.5 stays `needs_owner`.

## How the intent becomes a job

Only through the product: `build_cli_njr` (txt2img, negative prompt, LoRA tag, hires, ADetailer and upscale stages; it
runs `apply_model_compile_policy` and the one NJR compiler) and `ReprocessJobBuilder.build_reprocess_job` (img2img),
reached through `tools/matrix/product.py`, the only module importing `src`. There is no second builder and no `src/`
change. A refusal raised by the product is stored as `refusal` in the product's own words and never worked round. Where a
locked recipe changes a field on its own (Z-Image and Ideogram 4 drop the negative prompt), the result lists it in
`product_changed`.

## In the plan and the digest

`build_plan(spec, results, sha, intents)` adds each cell's `compiled` result (`intent`, `job`, `job_digest`,
`product_changed` or `refusal`) and folds all of them into the plan `digest`: a changed intent changes the digest, equal
inputs give an equal digest. The source picture enters the digest by its content hash, not its path. `plan` and
`write --dry-run` build the picture in a scratch folder and delete it; only a real `write` keeps it, in `--source-dir`
(default `_matrix_sources/` inside the output folder: the batch inbox takes sources only there).

## Also in this PR: matrix file names

The writer now writes `matrix_features.json` and `matrix_timings.json`. `features.json` and `timings.json` belong to
`refresh_catalogue.py` (other layout) in the same folder. `write` refuses to overwrite an existing file whose `schema` is
not the matrix one; both files are checked before either is written.

## Tests

`tests/tools/matrix/test_matrix_m1.py`: each image family and feature carries exactly the intent asked for, the
refusal is quoted and not retried, LoRA missing and LTX-2.5 stay as they are, digest stability and sensitivity, no people
in the prompts, the generated pattern, and the writer names and foreign-file refusal.
