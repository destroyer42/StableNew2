# MATRIX-M5: video time by stage from ComfyUI /history

Status: open

Code: `src/video/stage_timings.py`. Written by `ComfyWorkflowBackend` into the same provenance as the other video
provenance (manifest, container metadata, `backend_metadata`) under `video_stage_timings`. Old jobs lack the key and
read as absent. No new ComfyUI request: it reads the history entry the backend already waited for.

Record `video_stage_timings.v1`: `total_seconds`, `load_seconds`, `sampling_seconds` (map: `high_noise` / `low_noise`
for a two-sampler graph such as Wan 2.2 A14B, `single` for one sampler, `pass_N` for more), `decode_seconds`,
`finishing_seconds`, `cold_warm` (`cold` / `warm` / `partial`), `cached_node_count`, `reasons` (field -> why it is
`None`). Nothing is estimated.

What the history holds: `status.messages` `execution_start`, `execution_cached` and `execution_success`
(millisecond timestamps) and the graph in `prompt`. That gives the total and cold/warm (all loader nodes in the cached
list = warm). A stock history has **no per-node durations**, so the per-stage seconds are `None` with a reason unless the
entry also carries per-node `executing` events (`{"node", "timestamp"}`); then each node's time runs to the next event.
Encode of PNG frames by StableNew happens outside ComfyUI and is not in this record.

Stage map (one table, `NODE_STAGE_MAP`): samplers (`KSampler`, `KSamplerAdvanced`, `SamplerCustom`,
`SamplerCustomAdvanced`) -> sampling; any class containing `Loader` -> load; `VAEDecode`/`VAEDecodeTiled` -> decode;
`SaveImage`, `SaveVideo`, `CreateVideo`, `VHS_VideoCombine`, `SaveWEBM`, `SeedVR2TemporalChunk`, `RIFE VFI`,
`ImageUpscaleWithModel` -> finishing. Experts are ordered by `start_at_step`.
