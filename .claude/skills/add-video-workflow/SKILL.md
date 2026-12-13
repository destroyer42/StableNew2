---
name: add-video-workflow
description: Add a new Comfy video workflow to StableNew, or a new version of one, including catalog, picker, pinned tests and docs.
---
Follow `AGENTS.md`.

## When to use

A new experimental Comfy workflow, or a new version of a published one. A new
neutral control, native backend, SVD stage or promotion to `approved` has its
own bullet in the checklist below; some of those need an owner decision.

## Open, in order

1. `docs/Subsystems/Video/VIDEO_PIPELINE.md` section 13 (the checklist), then
   the version rule in section 4 (search "Version rule") and section 11 (tests).
2. The nearest sibling `src/video/workflow_catalog_*.py`, plus
   `build_builtin_workflow_specs` in `src/video/workflow_catalog.py`.
3. A worked example. Run `git diff --stat <sha>^1 <sha>` (both are merge
   commits, so plain `git show` prints no diff), then open only the files that
   teach the pattern:
   - `acb06770` (LTX first and last frame): a new engine for an existing task.
   - `80401c1c` (FUN-POSE): a new conditioning input with two new model files.

## Steps

- [ ] Choose new workflow id or new version row. A published (id, version) is
      never edited.
- [ ] Write the `WorkflowSpec` builder and register it. Pin model files by name
      and SHA-256; put controls and policy in `backend_defaults`.
- [ ] Picker (`src/video/workflow_picker.py`): tier with its reason, short name.
- [ ] `config/output_model_names.json`: the output-name entry.
- [ ] Only where the workflow needs them: a loader folder in
      `src/services/model_file_health.py` (new loader node), the licence
      declaration in `src/video/licence_attestation.py`, task choice in
      `src/video/workflow_tasks.py`, warnings in `src/video/workflow_warnings.py`.
- [ ] Limit records in `src/video/limit_records.json` (section 13, LIM-PROC).
- [ ] New test file modeled on `tests/video/test_ltx25_flf.py` or
      `test_fun_pose_workflow.py`; then update the pinned lists.
- [ ] Docs named in the last bullet of section 13; regenerate the code map with
      `python tools/generate_code_map.py`.
- [ ] Leave physical qualification as written steps for the owner.

## Tests

Run the new file, then these pinned-list tests, which usually fail first:

- `tests/video/test_workflow_registry.py`
- `tests/video/test_workflow_compiler.py`
- `tests/video/test_pr_comfy_runtime_100_workflow_versions.py`
- `tests/video/test_pr_vid_gov_316_ti2v_governance.py` (counts)
- `tests/video/test_n13_picker_tiers.py`
- `tests/video/test_pr_vid_196_readiness_and_guidance.py`
- `tests/controller/test_video_workflow_controller.py`
- `tests/tools/test_limit_records_lim_proc.py`

Then `python tools/ci/run_pr_gate.py`.

## Usual mistakes

- Branching on a workflow name in the builder, compiler or backend; add a
  neutral control instead.
- Editing an older version or its digest to make a test pass.
- An experimental engine that becomes a task's default choice without that being
  intended (check `choose_workflow`).
- A test that starts ComfyUI; use the `_FakeComfy` seam.
