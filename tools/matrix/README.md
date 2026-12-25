# tools/matrix

A tool, not part of the app: nothing in `src/` imports it, and it never runs a job itself. GPU jobs go only through the
idle-GPU batch inbox (`src/app/batch_inbox/`). Design notes: `docs/work_packages/MATRIX-M0_spec_probe_plan.md`.

```
python -m tools.matrix probe|plan|write            # M0/M1: what each cell is, the plan and its digest, matrix_*.json
python -m tools.matrix run --tier smoke --family sdxl --family flux1 --recipe sdxl=<recipe>@<rev> --recipe flux1=<recipe>@<rev>
python -m tools.matrix readback --run-dir <run folder> --jobs-db <app jobs.sqlite3>
python -m tools.matrix sitting  --run-dir <run folder> [--dry-run] [--seed N] [--sitting-size 20]
python -m tools.matrix verdicts --run-dir <run folder> [--app-commit <commit, for older results>]
python -m tools.matrix report   --run-dir <run folder>        # regenerates matrix_features.json / matrix_timings.json
python -m tools.matrix release  --run-dir <run folder> --release-note "<why>"
python -m tools.matrix app-closed --tier full [--run --hold-timeout 600 -- <command>]
```

(add `--asset-cache`, `--comfy-models`, `--model-root`, `--ledger`, `--inbox-root`, `--dry-run` as for `plan`.)

* **Exact-profile recipes.** A cell of an exact family names the profile and its version in its intent. The app runs a
  recipe saved for an exact profile with that version and with a model file the profile's own engine offers, and refuses
  the batch with the reason for a setting the profile does not allow, a moved version or an absent file.
* **What counts as installed.** `--asset-cache` gives image checkpoints and LoRAs, as fresh as the app's last scan.
  With it or `--webui-root`, ADetailer face models (`*face*.pt`) are looked for in the web UI's `models/adetailer` and in
  the Hugging Face cache ADetailer downloads into.
  `--comfy-models` gives the video models: file names in the folders the app's saved settings give its ComfyUI, and a file the
  workflow pins to a folder must lie in that one, as the batch inbox checks. Without it video models are only found by name under
  `--model-root`. A video LoRA cell needs the files of the first pinned Wan helper; a family whose workflows take no helper
  is refused. The asset registry knows no Ideogram LoRA family, so that cell stays `missing` and says so.

* **Tiers.** `smoke` = txt2img and plain i2v; `settings` = everything the inbox's `image_recipe` intent can carry (txt2img,
  negative prompt, img2img, LoRA, and since M6 masked inpaint, outpaint and SDXL ControlNet), and for video i2v, LoRA, smooth,
  SeedVR2; `full` adds two groups the inbox cannot carry, so they are listed in the app-closed lane (`app_closed.json`)
  instead of being worked round: first-last frame, driving video and audio (no intent yet), and hires, ADetailer and upscale
  (planned off by the inbox).
* **Edit cells (M6).** Generated source, mask and Canny map, sent as the `mask`, `outpaint` or `controlnet` block of the inbox's
  `image_recipe` intent. `--webui-root` or `--asset-cache` finds the ControlNet models. The mask tolerance is provisional.
  Notes: `docs/work_packages/MATRIX-M6_mask_controlnet.md`.
* **Video intents (M4).** Every video cell of `plan` / `write --dry-run` shows a compiled job digest (built as the inbox's
  `video_workflow` intent would be), the builder's own refusal, or the probe's or a plain "no intent" reason (first-last
  frame, driving video, audio). `lora` uses the first pinned Wan
  helper, the only video LoRA an inbox intent can name.
* **Video batches.** `run` writes the compiled video cells as `video_workflow` intents, the test picture as the one source; no
  recipe is needed. Without `--family` it takes every family, and a clip costs minutes of GPU. Cells whose job raises a warning
  (an experimental workflow, or SeedVR2) go in a batch of their own (`...-ok`), which the inbox holds until Rob approves it; `run` says
  so. Video batches ask for no rating and name no ledger capability. The `continue` cell takes a finished clip further:
  `--clip family=path` names it (in the app's output folder, made by the cell's workflow, which the inbox checks); without
  it the cell is app-closed. Its `plan` digest is the engine's own job, as the continuation is built from the clip.
* **Recipes.** The inbox image intent names the owner's recipe (Custom profile) at a revision; that recipe supplies the model,
  sampler and steps. `--recipe family=name@revision` binds one per family; without it a family's cells are app-closed.
* **Run folder** `<runs-dir>/<digest12>/`: `plan.json`, `probe_results.json`, `cells.json`, `batches/`, `state.jsonl`
  (append-only), `results.jsonl`, `app_closed.json`. One batch per family, tier and attempt: `matrix-<digest8>-<family>-<tier>[-ok][-rN]`.
  A batch is written once; running the command again admits nothing twice.
* **State.** `pending` -> `written` -> `running` -> `done`/`failed`; `refused` (product refusal), `gap` (app-closed). A cell
  left `running` is *state unknown*: it is listed and never re-run until `release` turns it into `failed`; then
  `--retry-missing` writes it again as a new batch (`-r2`).
* **Results.** Read back by the app's job id from a private read-only copy of the repository. `state` is `ran_pass` or
  `ran_fail` (from the M2 checks), or `failed` with the exact error. A check never says *validated*: that is the USABLE bar, below.
* **Refused batches.** `readback` also looks in the inbox the batch was written to. When the inbox refused the batch, or it
  was cancelled there, the cells that got no job become `failed` with the inbox's own reason; `--retry-missing` writes them as
  a new batch. A batch the inbox holds (`needs_ok`, `stalled`) stays `written`, and `why` in the output says what it waits for.
* **Blind sittings (M7).** `sitting` registers every `ran_pass` cell no sitting covers yet on the phone's To Rate list. Two cells
  with the same feature, medium and starting picture are compared as A and B, a cell without a partner is judged alone; the plan digest and
  `--seed` fix who meets whom and in which order. The set (`sittings/<id>/`) has neutral names, the request text and, for an edit,
  image-to-image or image-to-video cell, the picture it started from. The
  key is `sitting_keys/<id>.json`: do not open it before the answers are in. Running it again registers nothing twice. To
  ask again, withdraw the sitting (`tools.review_gateway_rating withdraw`), delete its folder and its key, and use another seed.
* **Verdicts (M7).** `verdicts` reads completely answered sittings through the key into `verdicts.jsonl` (PASS, KEEP or FAIL,
  sitting id, date, and for pairs better, worse or tie); any other sitting changes nothing. `report` shows it as `owner_verdict`.
  A cell is `validated` only when its judged run recorded its VRAM and host RAM peaks, the app's commit is known and the newest
  verdict is PASS or KEEP (on one date FAIL wins); otherwise `why` says what is missing. The app records its commit on
  each job result while the idle-batch inbox is on. For an older result without one, `--app-commit` is your statement; it
  holds for every such job of the run folder and never replaces a recorded commit. The printed `system840` lines
  are for a person to run or not: one cell's FAIL is not always a verdict on the whole ledger row.
* **Damaged files.** A torn last line of `state.jsonl` or `results.jsonl` (a crash during an append) is ignored and marked by
  the next append. Any other unreadable line, or an unreadable `plan.json`, `cells.json` or `probe_results.json`, stops the
  command (exit 2) before anything is written; repair or move the file yourself. `run` also refuses another plan's run folder.
* **App-closed lane.** `app-closed --run -- <command>` runs the operator's command inside `queue_control.py hold`; only on request.
