# Video pipeline

Status: living document, edit in place
Owner area: `src/video/`, pipeline video stages and their controllers.

Edit existing rules when behavior, ownership or governance changes; per-run details belong in evidence reports.
Pre-condensation detail: `git show 70e965717:docs/Subsystems/Video/VIDEO_PIPELINE.md`.
Current code and `AGENTS.md` take precedence.

## 1. Scope, what is accepted, and the canonical path

Covers native SVD XT, Comfy workflows, post-processing, motion sources, sequences, assembly and review.
Still images: `docs/Subsystems/Image/IMAGE_PIPELINE.md`.

### 1.1 Production versus experimental

Native `svd_native` and catalog versions marked `approved` are production backends (D2). Approval is an owner decision,
not a ledger verdict. Approved versions from `build_builtin_workflow_specs`:

| Workflow id | Approved versions |
|---|---|
| `wan22_ti2v_5b_i2v_v1` | 1.2.0, 1.3.0, 1.6.0, 1.7.0 |
| `wan22_ti2v_5b_i2v_720p_v1` | 1.0.0, 1.1.0, 1.2.0 |
| `wan22_i2v_a14b_4step_v1` | 1.0.0, 1.4.0, 1.5.0 |
| `wan22_i2v_a14b_4step_full_picture_v1` | 1.0.0, 1.1.0, 1.2.0, 1.3.0 |
| `wan22_i2v_a14b_4step_full_picture_standard_v1` | 1.0.0, 1.1.0, 1.2.0 |
| `wan_animate2_drive_i2v_v1` | 1.6.0 |

A14B full picture with CK attention is the Make Video default; standard is the approved fallback.
Promotion rests on owner-rated clips. TI2V-5B 720p is an alternate.
Other Wan-Animate-2 versions, Fun Control, A14B FLF/SVI/speed arms and LTX remain experimental; selectable does not mean promoted.
HunyuanVideo 1.5 and Animate-2 prompt mode are retired from the picker, still registered for stored jobs.
Removed LTX multi-frame-anchor IDs refuse readably. AnimateDiff execution, secondary motion and SVD GFPGAN are retired:
disabled stored settings load inertly; enabled requests refuse before dispatch, never substitute another engine.

**Warn, don't block (N1).** Preview/Queue show typed `policy_warnings` (why shown, what makes it work), PC and phone alike.
Queue on that summary records per-job `video_execution.experimental_opt_in` and freezes accepted warnings in
`provenance.metadata.accepted_warnings`; no global switch. Away-PC **Queue when the PC is back** accepts compile warnings
and lists them on the receipt. `JobService.submit_njrs` refuses an experimental job without recorded opt-in.
Other policy/qualification status warns; dispatch does not refuse for policy. Approved work needs no experimental opt-in.
Eval arms retain authored opt-in and confirmation names experimental arms; replay retains recorded authorization.

Real blocks remain: missing/changed/unreadable inputs, unsupported operations/controls, illegal frame grids/maxima,
unproven ownership/launch flags, destabilizing host/device limits, device-loss quarantine/outage holds, disabled or
execution-retired entries and security boundaries. Detect early; dispatch rechecks changing facts. Low measured RAM/VRAM
and untested sizes/lengths warn and run (4.4); allocation failures remain visible without retry.
Picker retirement alone neither deletes a registered workflow nor invalidates stored jobs.

### 1.1.1 The licence confirmation (LTX-2.5)

LTX forbids explicit content; owner requires warning/attestation without checking content. Versioned sentence lives in
`licence_attestation.py`: "LTX-2.5: explicit content may violate its license. I confirm this source and prompt are not
sexually explicit." Fresh Queue asks default No, one answer per Queue, never saved for future Queues. Per-job
`licence_attestation` records attested/text_version/attested_at, manifests/retry/replay/resume retain it. Missing record
refuses admission only; old jobs must requeue from asking surface. Site sends video-options version, else refuses;
gateway Continue states/records confirmation, cannot choose engines. Silent LTX offered, never recommended; audio
Show experimental/unrun, FLF unrun. Hunyuan regional licence needs owner download acceptance.

### 1.2 The path for a video job

`Intent -> Compiler -> NJR -> JobService -> Queue/Repository -> PipelineRunner.run_njr -> Handler -> Artifacts/History`

SVD uses `SVDController._build_svd_njr`, workflows `VideoWorkflowNjrBuilder`, assembly its compiler, all via
`ReprocessJobBuilder`/`JobService.submit_njrs`. Immutable NJR carries `VideoWorkloadSpec`; SQLite owns lifecycle,
queue/history project it. Run Now queues. Video is `INDEPENDENT_VIDEO`; CPU assembly bypasses GPU quarantine;
historical enabled AnimateDiff remains WebUI-classified until refused. SVD's `SourceKind.VIDEO_WORKFLOW` includes it
in that history filter. Stage handlers route resolver/registry or assembly; GUI/controllers never execute backends.

## 2. The neutral video execution contract

`video_backend_types.py` owns capabilities/request/result/interface. Known task: `image_to_video`; controls describe
semantic inputs, not models. Registry: `svd_native`, `comfy`, no AnimateDiff. Resolver alone validates backend/task/
controls, raises `VideoContractError` on invalid/missing/unsupported identity or control; no fallback/drop.
New producers write `video_execution` via `build_video_execution_block`; Comfy validates workflow before execution
and records `video_contract`. **SVD still uses `LEGACY_STAGE_BINDINGS/get_for_stage`.** Remove bridge only when all
producers write neutral intent and existing SVD replay is proven.

## 3. Native SVD XT

### 3.1 Flow

Controller validates/read-only preflights, freezes and submits once. Folder batch is flat/all-or-none; unreadable image
refuses batch. EXIF-aware target selects seven stride-64 sizes near 0.6 MP. Residency coordinator releases only owned
conflicts before backend -> executor -> SVDRunner validate/load/prepare/generate/postprocess/export/provenance/manifest.
Cancel checks phases/denoising steps; failure cleans partials.

### 3.2 Config, defaults and post-processing

SVD dataclass: XT/25f/7fps/bucket127/online allowed; tab/controller local-only/25f/bucket110/noise.02/chunk8, untouched
old XT14 defaults upgrade. Online may download/cache-refresh. Fresh admission fixes seeds/model maxima (XT25/base14),
XT1.1 bucket127/fps6; replay frozen. EXIF/alpha padding, fps conditions generation, balanced decode; OOM never retries/
downgrades, phase diagnostic. Config/model/capability modules own exact fields.
Order **CodeFormer/upscale/RIFE**, manifest-recorded/current replay order. Owned bounded worker/adapters, import-only
readiness, optional reports. Temporal face smoothing defaults on/reset jumps/dropouts/cuts/keep failed originals;
synthetic evidence, real benefit unmeasured. Fidelity .85, saved unchanged. Exact2x prefers configured/sibling x2 else
recorded general resize; missing configured x2 refuses. RIFE config/env/PATH/tools, configured/newest complete v4 model;
x2/x4 only (suggest x2 >=14fps else x4), record model/commands/rate. Fresh surfaces suggest on, saved/explicit/frozen wins,
eval authored only/dataclass off. Missing/failed RIFE warns/keeps native; SVD sequence frame-holds preserve planned rate;
cancel propagates. Short paths avoid260 bug, unreadable output fails despite exit0. Worker/RIFE bounded1800s/capped/
cancellable/Windows-contained. Ping-pong omits repeated ends; cycle extension <=60s/3600f prechecked/export recorded.
Retired GFPGAN/secondary/AnimateDiff enabled refuses; disabled stored loads. Compatibility removal owner-decided.

### 3.3 Encoding

`VideoCreator.create_video_from_images` stages ordered `frame_%06d.png` privately.
`VideoEncodeSettings`: x264/x265, CRF 16 (draft 20, archival 12), even sizes, BT.709 matrix/primaries/transfer,
`setparams`, faststart, legacy presets. `run_ffmpeg/run_bounded`: contained/capped, 900 s encode;
cancel removes partials. GIF: one FFmpeg palette/Pillow. Assembly shares these settings in its complex filter.
[150B](../../work_packages/VIDEO-ADAPT-150B_result_collection.md): disabled serial pilot collector.

## 4. Comfy Video Workflow

### 4.1 Layers

Contracts own frozen specs/bindings/dependencies/tags; catalog owns private templates, registry exact lookup.
Declarative control/frame/source/readiness/guidance modules interpret specs; compiler binds frozen values;
backend probes/executes/localizes/manifests. API/probe/health/process manager retain roles. No model-name branches in
generic builder/compiler/backend.

### 4.2 Catalog and picker

Published graph/files/prompts are immutable id/version/digest, revise/retain for replay; owner governance/operational
edits re-pin deliberately. Envelope revisions only: Wan4n+1/TI2V+A14B<=241, LTX8n+1/25..241, Animate prompt<=121.
Above run_up_to warns, grid/max refuses. Batch>25 warns/all queue, 1000 guard, presets base lengths.
Picker owner pin else newest approved else eligible; picker_default:false suppresses unpinned eval. Comfy048 module
owns copies/runs/pins (drive1.6/full-picture1.3), old0.38 explicit rollback. Runs not blanket qualification.
Tiers presentation only: approved/task-unique/silent LTX normally offered; alternatives saved Show experimental initially
off; retired hidden, selected restore visible; only offered count. Make default approved declaration else first approved.
Least-crop declared families, >5% source/end warning, outside run_sizes warns/runs/new revision after run. FLF freezes
end to start size, no sequence/take. SVI segment0 prepared ref_pad_image/node-input required, blind long result last/
ghosting, Pro separate. Fun pose stock RTDETR/SDPose extra assets, unrun/licence unverified; Canny distinct representation.

### 4.3 Building the job

One `VideoWorkflowNjrBuilder`: validate capabilities, freeze seed/source/preparation/driving hashes, controls/count/rate/
version, neutral intent/accepted warnings/lineage; `ReprocessJobBuilder` then canonical admission. Experiments enforce
one variable; batches preview/assess/admit all-or-none, submit once (`stablenew.batch.v1`, 0-based index). Failed/stale
preparation refuses, never falls back. Fun exact-prepared pins ordered frames/graph/model/resource identity/concrete seed;
old not-qualified policy now warns. Up to two supported A14B helper LoRAs freeze/hash-check before launch, chain after
fixed lightx2v; per-segment frozen in sequences/takes/two-shot, unsupported segments refuse by name. Continue discloses
omissions; no helper leaves graph unchanged. Handoff lineage binds exact source; single source identity includes embedded
picture job ID. Recipe/motion intent remains provenance only.

### 4.4 Execution, readiness and finishing

Validate -> residency/runtime -> dependencies/readiness -> compile -> one prompt POST -> history -> outputs/manifest.
History decides outcome, websocket phase/ETA observes; spec timeout >=120s. Readiness reads only command/flags/RAM/
driver/GET stats+nodes; worker drops stale, explicit refresh/engine change, known blockers retained. Known setup/flags/
dependencies block; offline unknown/probe errors do not. Queue reserves nothing. Driver free+allocator memory measured;
low numeric RAM/VRAM warns/runs/records failure context; no CUDA/unreadable driver refuses, allocation failures visible.
Owned flags verified against entrypoint; opaque/unsupported/external-unproven blocks. CK switch required/baseline excludes;
both no pinned memory/dynamic VRAM. Prove listener/tree/server argv/startup, record PID/profile; switch releases owned
idle child. Approved version mismatch warns. Release-after-job owned-only; successful global warm hold120s,
same workflow/version/PID, other job/transition releases, failure/cancel no hold; sequence end holds too. Watcher/shutdown quiesces,
no stale PID stop. Verified warm reuse skips GPU probe/records it, misses other programs' new memory; cold/change probes.
Frames-out ordered PNG/shared encode/frame+last hashes/reconciliation; missing/corrupt fails/no skipping. Standalone
count mismatch records, sequence fails; RIFE uses PNGs. Seven-day Recycle Bin after dry-run consent/empty queue; retain
outputs/first/last/references, skip sequences/evals/archive; unknown/full/unavailable bin moves nothing/no hard delete,
marker records sweep, Continue decodes clip. Finishing off: native/upscale/RIFE/trim/loop, derivatives retained/last primary,
native for Continue. SeedVR2 opt-in/pinned assets/owner downloads; >121f/480p or low memory warns/runs after owned unload/
bounded wait, failure native+warning. Sequences refuse trim/loop/upscale. No downgrade/ambiguous dispatch retry.

### 4.4.1 Presentation and media inspection

Make Video/handoffs/recipes fill intent, never queue or carry consent. One task Queue routes existing submission;
source writer/crop transform shared, list clearing asks. Seconds round legally; Re-run gets new seed/NJR; Follow worker
preparation bounds upload/timing, Queue waits, phone shares planner. Continue uses native frame/identity settings through
Storyboard service; unsupported takes explain/offer ordinary prompt-only. Hidden controls require declared support.
Recent bundles: <=60 jobs/12 clips, no scan/startup read. Inspector: cancellable worker preview <=256px/120 frames/24MiB,
stale/hidden/denied/destroy/dock releases resources; detached labelled preview. History prefers recorded video, missing/
frames-only explicit; Open/Reveal exact file. Experiment clock separate; Movie Clips no player. Errors/save failures visible.

### 4.5 Managed Comfy runtime

Installation contract: base 0.38.0/Python 3.13 GIL/Torch 2.14+cu130, separate from app 3.14 and versioned workflow runtime
copies; bootstrap/verifier/constraints pin it. Loopback, no pinned memory/auto-launch; custom nodes owned-only/hash-allowed,
no arbitrary packs. Settings select install, base command distinct from effective argv. Process manager alone launches
on free endpoint, owns contained kill-on-close child, waits >=180 s cold (working launch: until 60 s idle, max 900 s)/end on exit. External retains configured bounds,
never adopted/stopped/restarted; health is not ownership. Typed HTTP distinguishes unavailable/refusal/malformed/unknown.
Non-idempotent prompt POST never retries; unknown means possibly running. Cancel before dispatch sends nothing; afterward
interrupt only acknowledged running ID/delete only pending ID, log errors without replacing cancellation. Poll wakes on
cancel, in-flight HTTP bounded. See managed runtime guide.

### 4.6 Clip recipes

One ClipRecipeLibrary writer/planner for PC/phone/ideas: immutable revisions/lock/CAS, archive+Undo, never recreate
deleted/queue. Descriptor Not set/conflict copies, reorder preserves others/unsent phone slots. Apply only usable fields,
name skips/rounding, pin in engine/preset/explicit order; no consent/queue/later auto-rewrite. Rows affect only themselves;
metadata provenance only, malformed drops. Transfer v1 exports values/form/name/version, hidden SFW excluded/count shown;
imports new only/dedup/rename/report adjustments. Invalid entry refuses individually; bad schema/kind, >4MiB/500,
duplicate keys/NaN whole-refuse before write. No history/order import. Cross-form phone/drag unbuilt; Continue Save Smooth
awaits descriptor. Recipe sources/tests and guide links retain detailed bounds.

### 4.7 Face detail: implemented, not physically demonstrated

VIDEO-09A (PR 920): owned `StableNewFaceTrackCrop`/`StableNewFacePaste` in
`comfy_nodes/stablenew/stablenew_face_detail.py`; pinned `FACE_DETAIL_PASS`/`build_face_detail_prompt` in
`src/video/comfy_face_detail_pass.py`. Core MediaPipe boxes track one face, smooth a 512-square crop, repair with Wan
A14B low-noise expert (4 steps, denoise 0.3, optional character LoRA), feather-paste back. Short gaps interpolate;
frames without tracked face keep originals. Torch imports lazily; `tests/video/test_face_detail.py` covers CPU tracking,
gaps/masks/crop/paste, graph/file digest and missing detector. This is not a job option/default.
**VIDEO-09B NOT RUN:** Rob must approve 5.4 MB `mediapipe_face_fp32.safetensors` download to 0.48.2 `models/detection`,
then the GPU run (gate 3). Seams/flicker/quality benefit unverified. **VIDEO-09C waits for 09B to pass:** option on PC and
phone together, colour-match pasted square if seams show. [Roadmap](../../roadmap/ROADMAP.md) owns status;
[research item 9](../../roadmap/research/video_pathway.md#identity) describes the method, not a local demonstration.

## 5. Motion sources and guidance

Freeze hashes; driving inspection is bounded/read-only/local-file FFprobe/FFmpeg. Prepare Motion Source writes
content-addressed lossless derivative, verifies ordered frames against plan, freezes/rechecks source/derived/window/rate/
workflow; no geometry change. Verify pinned graph ports/zero offset/no continuation before claiming frame consumption,
not pose fidelity. Manual keeps geometry; Follow uses cover. Driver modes fit/hold/loop/ping-pong/slow >=50%/lead-in need
matching preparation/supported engine; >=100-frame FFmpeg expressions balanced.
Supported Align defaults on: worker fit, no auto-mirror, fixed uniform transform; manual wins, Queue without lining up
off for app run. Failed/stale queues unaligned with accepted fallback warning; preparing waits. Record outcome/reason.
Single/two-shot/whole-driver only; >121 distinct frames falls back, parts <=121. Aligned derivative verifies transform,
not original pixels, source/target/workflow-bound/rechecked admission+dispatch; replay uses frozen file. Unsupported
graph/Fun Canny refuses alignment. Readiness/guidance display-only, no input mutation/fidelity promise.

### 5.1 Experiment and controlled-motion review

Persisted-ID/bounded-query sibling review excludes replays/look-alikes, checks variable/order, shows unplayable states.
No queue/retry/delete; synchronized repeats/holds disclose timing without speed change. Learning append ratings bind
job/artifact, separate from image; consumer imports no runner/compiler/backend/queue. Suite v2 pins case driver/window/
action/preparation/library, v1 unchanged; compile/hash verify, all-or-none submit existing path. Context/artifact changes
retain but invalidate ratings. Report integrity/denominators/global-motion diagnostic, not pose fidelity; campaign unrun.

### 5.2 Motion Library

Atomic versioned catalog, not execution. Preserve corrupt/future/original files; rehash handoff fills selected engine's
driver only, no engine choice/preview/queue, identity provenance only. No runtime/GPU/network; 3D assets require rendered
video (optional owned Blender CPU conversion). Harvest original/independent asset/workflow derivative stay distinct,
same verified lossless engine. Findability/integrity is not transfer-quality evidence; guide owns details.

## 6. Qualification evidence versus production

Eval fixes cases/arms/hashes/seeds; eval_plans/video override/video_eval run roots, production builders/all-or-none
rehash/one submit, membership run.json not NJR. Post-execution report never ranks/promotes. Source/NJR/artifact/context
bind applicability; stale/legacy ratings retained/uncounted, explicit rebind. One lossless writer keeps unknown/orphan
data/refuses malformed/recovery-copies/readback-verifies. Canonical rubric/ordinal ratings/bounded metrics not identity/
pose proof; SFW hides text/source not clips. Owner accepts. TI2V target evidence; Animate guardrail failed despite motion
value, not promotion-ready. Identity never guaranteed. Operator physical harnesses not CI, exact authorization/quarantine.

## 7. Movie Clips and assembly

Queued CPU, list order preserved. Worker compiler freezes hashes/EXIF/probe/durations/audio/target <=4096/fps/transition/
encoder into movie_assembly.v1. Handler rehashes run/retry/replay, stages RGB, bounded contained cancellable FFmpeg
(30 s/output second, 900 s..4 h), publishes after success; cancel cleans partials. Images-as-frames or slideshow exact
holds/playback/fitting/padding/rate. Crossfade subtracts transition, >half shortest refuses, zero concat. Music pad/trim/
fade AAC, clip audio discarded. No individual video trims/audio passthrough/assembly interpolation; guide owns operations.

### 7.1 Sequences and Storyboard takes

One NJR/queue/run_njr, <=12 segments/972 requested frames/one backend. Digest-checked typed plan freezes all per-shot
inputs/opt-in; unknown/unsupported/illegal intent refuses. Exact hashed native PNG carry (decoded basis disclosed for
encoded-only), count/size/PNG/hash mismatch stops. Overrides copy/allow-list/isolate IDs, never mutate NJR.
Atomic prefix ledger before next dispatch, write failure stops; ledger artifact never owns lifecycle. Preserve completed
files. Hold owned Comfy across segments, release once finally; release errors never replace original. Resume is new
lineage/NJR: verify parent/plan/ledger/job/in-run paths/PNGs/hashes at admission+dispatch, copy/re-hash prefix, run suffix
or assembly only. Bad prefix refuses, no full fallback/automatic device-loss resume. Replay recomputes, records divergence.
Assembly inside same job verifies order/overlap/count/size/hash; movie primary, segments retained. Colour match off,
derived copies only/not identity repair. Cut RIFE chunks 200/keeps native on failure. Continue reuses verified same-rate/
factor parent smooth prefix + new smoothing, otherwise whole-cut; records scope/reason/counts, lossy decode noted;
old plans unchanged. Guide/evidence below owns overlap, text inheritance, authoring and smoothing contracts.
Draft edits never queue, revision/atomic/future-schema protection/changed-byte acceptance. Take v2 preserves v1 digests,
always assembly/no colour/no SVD; exact handoff/hashed lead-in exempt from caps. Tree CAS/lock/2MB, Drop hides/no delete;
1..6 takes/one submit, preserve admitted on partial failure. External roots bounded/import-recorded, job match path-only.
Driven windows freeze/reverify, replace whole overrides/None; align segment0 only, prepare nonzero windows, exclude retired
picker engines. Mixed-rate assembled non-take Comfy needs declared rife_x4_nearest, >native <=4x, endpoint on grid;
native frames exact, failed RIFE nearest-native/judder warning, cancel propagates. Carry native, overlap after conversion,
seam blend in-place 0..24. Whole-driver <=481/24fps/parts <=121/overlap1, original identity+continue_motion, 0..8 blend,
frozen controls/windows/sequence-only cache versions. Synthetic tests not GPU qualification. No middle rerender/suffix reuse/
FLF. Old total_segments refuses, artifacts readable; retired authoring never deletes/migrates user files.

## 8. Provenance, artifacts and replay

SVD portable v2.6 raw/gzip+base64 payload digest/media hash verified after remux; embed failure fails export. Manifests
record config/source/pre/postprocess or graph/probe/queue/history/actual runtime/controls. Runner publishes primary/video
artifacts/backend/sequence/continuity via artifact v2.6. Replay creates new HISTORY_REPLAY lineage/frozen hash checks,
never active batch inheritance. Workflow pins/SVD frozen config apply. Atomic state, run-directory outputs/partial cleanup.

## 9. Compatibility and remaining traps

SVD legacy bridge remains required; optional warnings may accompany success, non-SVDError exceptions may become
no-output. Audit debt: unbounded provenance gzip read, pre-dump/download disk checks, qualification embedded in specs
(P4-6). Motion Library lacks remove/bulk reverify. Undeclared depth/camera hidden. Startup snapshot performs no launch/network/
launch/download; offline dependencies unknown. Retired user files/history remain untouched/readable per sections 1/7.

## 10. Invariants

One canonical queue/runner/repository/video builder; immutable frozen inputs; no silent substitution/control loss;
per-job warned opt-in; early real blocks; no external process adoption/kill or ambiguous POST retry; residency via existing
coordinator; guidance display-only/review post-execution; atomic state and bounded cancellable children.
AGENTS.md owns protected-action authorization; physical plans need exact scope/quarantine compliance. Tests start no
real Comfy, load no models and touch no GPU.

## 11. Validation

Pyproject alone configures pytest. Focused hermetic fakes/temp artifacts/synthetic CPU media before required PR gate.
Version pins: test_pr_comfy_runtime_100_workflow_versions; runtime: test_managed_comfy_runtime; review safety:
test_video_review_211_architecture; face detail: tests/video/test_face_detail.py. Refusals assert no queue_prompt.
No real backend/model/GPU except explicitly opted-in tests; qualification tools never run in CI.

## 12. Open decisions

09B/09C per 4.7; owner decides physical plans/promotions/new backend/material ownership/compatibility removal.
Research never authorizes execution.

## 13. Extending video behavior

Experimental specs pin files/nodes/digest/declarative policy; registry/compiler/version/fake tests. Revisions retain old.
New control needs constants/backend/tags/intent; native backend owner architecture approval/registry/residency/dependency/
neutral producer. Promotion owner-named versions/pins/affected authorities. SVD stage config/capabilities/order/bounded
cancel. Changed limits record origin/evidence/date/runtime/host/review trigger, never replace admission. Refusals need
reason/conversion list; host/pin changes reconfirm/list requalification. Records end "Not tested, therefore not limits";
refusal tally observes, never owns policy.

## 14. Guides and historical evidence

Dated reports support only their recorded identities and scopes. Retained links:

- [DIAG-GPU-160](../Runtime/DIAG-GPU-160_PCIe_Gen4_Resolution.md)
- [Operator guide and proposed suffix-regeneration boundary](STORYBOARDS.md)
- [CAM-343](../../work_packages/CAM-343_camera_control_evaluation.md)

Evidence and procedure filenames, grouped under their repository-relative directory:

`docs/`:

`AGENT_OPERATING_MODEL.md`, `ARCHITECTURE_v2.6.md`.

`docs/Subsystems/AiAssist/`:

`AI_ASSIST.md`.

`docs/Subsystems/Image/`:

`IMAGE_PIPELINE.md`.

`docs/Subsystems/Learning/`:

`LEARNING.md`.

`docs/Subsystems/Video/`:

`CONTROLLED_MOTION_ROADMAP.md`, `MOTION_LIBRARY.md`, `Movie_Clips_Workflow_v2.6.md`, `PR-COMFY-RUNTIME-100_Managed_Comfy_Runtime.md`, `PR-POSTPROC-100_Restoration_Isolation.md`, `PR-SVD-100_Folder_Batch_Submission.md`, `PR-VID-110_Directed_Motion_Qualification.md`, `PR-VID-120_Neutral_Video_Execution_Contract.md`, `PR-VID-130_Wan22_Experimental_Vertical_Slice.md`, `PR-VID-150_Wan22_Motion_Characterization.md`, `PR-VID-185_Wan_Animate_2_Promotion_Readiness_Adjudication.md`, `PR-VID-190_Comfy_Runtime_Recycling_and_Frame_Count.md`, `PR-VID-192_Animate2_Control_Truth.md`, `PR-VID-194_Animate2_One_Variable_Operator_Experiments.md`, `PR-VID-196_Motion_Source_Readiness.md`, `PR-VID-BATCH-200_MultiSource_Workflow_Batch.md`, `PR-VID-CAND-382_HunyuanVideo15_Candidate_Eval.md`, `PR-VID-MOTION-210_Prepare_Motion_Source.md`, `PR-VID-MOTION-212_Conditioning_Semantics_and_Fidelity.md`, `PR-VID-MOTION-410_Motion_Fidelity_and_Transfer_Evaluation.md`, `PR-VID-MOTION-420_Subject_Alignment_and_Compatibility.md`, `PR-VID-QUALITY-211_Experiment_Review.md`, `PR-VID-UX-360_Task_First_Video_Workflow_Design.md`.

`docs/audits/`:

`2026-10-16_repo_audit_and_roadmap.md`, `2026-10-20_video_experience_roadmap.md`.

`docs/research/`:

`EDIT-CAM-RESEARCH_qwen_edit_and_wan_camera.md`.

`docs/runbooks/`:

`eval_plans.md`, `managed_comfy_runtime.md`, `motion_alignment.md`, `motion_conditioning_and_engine_evaluation.md`, `motion_harvesting.md`, `video_eval_kit.md`.

`docs/superpowers/specs/`:

`2026-11-21-storyboard-tree-of-takes-design.md`.

`docs/work_packages/`:

`ANIM-LONG_follow_whole_driver.md`, `CONT-1_continue_keeps_identity.md`, `FUN-POSE_pose_map_fun_control.md`, `KEEP-SPACE_storage.md`, `LIM-LONG_121_frame_clips.md`, `LIM-SEQ_helper_loras_in_sequences.md`, `LIM-VIDEO_gpu_plan.md`, `LTX-CONTROL_keyframes_and_driving_motion_research.md`, `SVI-TEST_long_clip_head_to_head.md`, `V1_motion_controls.md`, `VID-CAND-LTX25_ltx25_candidate.md`, `VID-FINISH_loop_trim_upscale.md`, `VIDEO-UX_video_workflow_redesign.md`, `VUX-6_driver_length_modes.md`, `WAN-LORA_helper_slots.md`.
