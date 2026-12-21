# MATRIX-M5: video time by stage

Status: open

Code: `src/video/stage_timings.py`; `ComfyWorkflowBackend` writes it as `video_stage_timings` into the video provenance
(manifest, container metadata, `backend_metadata`). Old jobs lack the key. No new ComfyUI request or connection.

Record `video_stage_timings.v1`: `total_seconds`, `load_seconds`, `sampling_seconds` (`high_noise`/`low_noise` for two
samplers, `single`, or `pass_N`), `decode_seconds`, `finishing_seconds`, `cold_warm`, `cached_node_count`, `reasons`
(field -> why `None`), `node_times_source`, `node_times_resolution_seconds`. Nothing is estimated. Stage map:
`NODE_STAGE_MAP` (samplers; `*Loader*` -> load; VAE decode; save/combine/upscale/RIFE -> finishing).

A stock `/history` has the total and cold/warm (`execution_start`/`cached`/`success`, ms) but **no per-node times**. Those
come from per-node `executing` events in the history (`comfy_history`) or, since MATRIX-M5-NODE-TIMES, from the progress
socket the display already holds open (`progress_socket`): `ComfyPromptProgress.arrivals()` keeps when each event of its
own prompt was read (other prompts, and events before its start or after its end, never count).

- Clocks: arrivals are StableNew's monotonic clock; the total, cold/warm and cached count stay ComfyUI's. They are never
  added or subtracted. A node runs to the next arrival (the prompt's end for the last); a cached node sends no event.
- Coarseness: the socket is read once per history poll (0.5 s plus the answer time) and once more when the history says
  done (the end is sent first; up to 0.25 s grace). Under 1 s, so no extra reads. `node_times_resolution_seconds` is the
  widest wait at a node boundary; a stalled loop shows there, not as a better time.
- Gaps are `None` with a reason: socket not opened (it opens only for a job with a status line), dropped before the end,
  start never seen, an output node with no event and not cached. No end alone: only the last node's stage.
- Both new keys are optional in v1; `video_stage_timings_from_dict` reads old records (source `None`).
