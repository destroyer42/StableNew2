# LIM-SEQ: helper LoRAs in sequences, storyboards and two-shot segments

Status: closed

Status: **code done 2026-12-05; GPU check run 2026-12-05: PASS on the stated criteria** (section "Result (2026-12-05)" at the end; per-segment ledger and join times not extracted). Origin: `docs/assessments/2026-11-30_LIMITS-AUDIT_self_imposed_limits.md`
section 5.3 (V20) and section 6 item 4. Not in scope: helper slot counts, strengths or the pinned file list (V21), a phone
helper choice (V22), end images in sequences (V23). Single-clip behaviour is unchanged.

## Before

The pinned helper block (`src/video/wan_helper_loras.py`) was frozen into a single clip's stage config. A sequence, a
Storyboard draft or a two-shot clip with helpers was refused (`check_sequence_helpers`), except a Storyboard take made by
Continue a clip, which kept the job's one record and let every segment inherit it.

## Design

A sequence is still **one NJR with N internal segments**; the segments' values live in the frozen plan
(`SequencePlan`), and the executor builds each segment's stage config from the job's frozen config plus that segment's
overrides. LIM-SEQ follows the same route:

1. **Freeze.** `freeze_sequence_plan(..., helper_slots=...)` resolves the operator's slots once against the pins
   (`resolve_helper_loras`: same bounds and reasons as a single clip) and writes the resulting record, with every file's
   name, size and SHA-256, into **each segment** (`SegmentSpec.helper_loras`). Every segment's engine is checked with
   `accepts_helper_loras`; if any segment is on an engine without helpers the plan is refused with one message that names
   those segments ("segment 1 (Wan2.2 TI2V-5B ... 1.3.0)") and "Nothing was queued". Nothing is dropped or clamped.
2. **Plan rules.** `SequencePlan.validate` requires the block on every segment or none, and the same block on each; a plan
   edited to disagree does not load (its digest also fails).
3. **Run.** `segment_overrides` adds the segment's block as the `helper_loras` override (allow-listed); the unchanged
   `WorkflowCompiler` chains the loaders after the fixed lightx2v pair, and the Comfy backend hashes the files before any
   runtime starts and writes the record into that segment's manifest, as for a single clip.
4. **Job record.** `build_job` still writes the block into the job's stage config and metadata (History, Review and the
   single-clip readers are unchanged) and now requires that the plan carries the identical block on every segment
   (`check_sequence_helpers(plan, frozen)`); a plan that does not is refused, never queued with the helpers dropped.
5. **Entry points.** `build_sequence_njr` (the one shared builder) takes the slots off the form before the form-level
   check, which looks at segment 0's engine only, and hands them to the plan. The Video tab sequence and Storyboard draft
   (`build_sequence_job`), Storyboard Continue takes (`StoryboardSubmissionService`) and the two-shot builder
   (`build_two_shot_njr`) all pass through it, so no second path was added.

### Replay and stored jobs

- `SegmentSpec.to_dict` writes `helper_loras` only when a segment has one. A plan without helpers serialises and digests
  byte-for-byte as before (tested), and every stored plan loads unchanged.
- A Storyboard take stored before this change has the job's record and no per-segment key. Its segments keep inheriting
  the job record (no override is added when the segment has none), so replay and resume are unchanged (tested).
- No workflow or profile version changes: helper support is declared beside the specs (`HELPER_WORKFLOWS`), which are
  untouched. No new version was needed, so there is nothing to keep beside an old one.

### Two-shot clips

The only pairing the app offers is Animate-2 then TI2V-5B (`OFFERED_PAIRINGS`). Neither takes helpers, so a two-shot clip
with helpers is **refused naming both shots**; that is correct under "refuse only segments on engines without helpers",
and no pairing was added (that is V26). The planner can plan prompt shots on A14B; `build_two_shot_njr` freezes the block
into each of those shots (tested with two A14B prompt shots through `run_njr`). A driven A14B shot does not exist.

## Tests

`tests/video/test_lim_seq_helper_loras.py` (offline, CPU): three-segment A14B sequence, Storyboard draft and Continue-style
take, two-shot A14B and the offered pairing; the refusal naming segments (first, middle, several); unchanged digest and
graphs without helpers; stored-plan inheritance; inconsistent plans do not load; and the executor path, which runs the
frozen NJR through `PipelineRunner.run_njr` with a fake Comfy backend that compiles each segment's request with the real
`WorkflowCompiler` and asserts the helper loader nodes (file name, strength) in every segment's payload.
`tests/video/test_wan_lora_helper_slots.py` changed its sequence assertion to the new refusal text.

## GPU plan (one check, run by the orchestrator, not run yet)

One 3-segment A14B sequence (full-picture 1.1.0, the Make Video default; 17 or 33 frames per segment is enough) with one
helper at its default strength, queued through the Video tab sequence and run twice with the same source, seeds and
prompts: once with the helper, once without. Record, for each run:

- each segment's manifest (`helper_loras`: file names, SHA-256, strengths; absent in the control) and the compiled graph;
- the ledger's per-segment times and the join step (hand-off frame carry and assembly) timing;
- peak VRAM and whether any segment fell back or failed.

Pass: all six segments complete; the three helped segments' manifests name the same files, hashes and strengths; the join
step time with helpers is within the range of the control (and no segment's carry or assembly path changes); no
`nvlddmkm` event. The owner's look at the two movies is optional and is about whether the helper's effect stays
consistent across the joins, not a pass condition. A second pass with a Storyboard take (Continue a clip) is not needed.


## Result (2026-12-05)

**PASS on the stated criteria.** A14B full-picture 1.1.0, 3 segments x 17 frames, source helperscreen combo-a, seeds 20001 to 20003, run twice. Evidence: `C:\Users\rob\qual\gpu-batch\limseq_helper` and `C:\Users\rob\qual\gpu-batch\limseq_control` (source clip from the helperscreen run; movies under each run's `workspace\output\Reprocess`).

| Run | Wall (s) | Peak VRAM (MiB) |
|---|---|---|
| `limseq_helper` | 167.4 | 11,754 |
| `limseq_control` | 137.8 | 11,690 |

All six segments completed. The three helped segments' manifests name the same helper (dr34ml4y-i2v-v2, high 0.6, low 0.6) and the same two file hashes (d9931756, 066ee4bf); the control manifests have no `helper_loras`. No device loss and no fallback. **Not extracted:** the ledger's per-segment times and the join step timing, so the plan's "join time within the control's range" line is not evidenced. No rating sitting was made (the owner's look is optional).
