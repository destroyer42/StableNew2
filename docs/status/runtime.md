# Status: runtime, queue and limits

Part of `STATUS.md`; the rules in its "Keeping this file true" cover this file.

**Runtime and AI** (`docs/Subsystems/Runtime/QUEUE_AND_RUNTIME.md`, `docs/Subsystems/AiAssist/AI_ASSIST.md`)

- Single-flight endpoint lifecycle, backend-scoped outage containment, GPU-loss quarantine, shutdown fence, crash-safe writes.
- External A1111/Comfy processes are never adopted or killed. Ambiguous dispatched POSTs are never replayed, except at the next start: a normal app close re-queues the running job, and a crash or kill puts back a job that provably had made nothing.
- A runtime-fault admission refusal returns the job to the queue and holds claims until a fresh check passes, instead of failing every queued job.
- At start Forge stays off when the next queued job does not need it (`src/controller/webui_start_policy.py`); a Forge job starts it at its turn, and the drop-downs show the lists last seen. It still starts when those lists are missing or over 30 days old.
- A lost GPU now holds queued ComfyUI video jobs too: the job in flight fails, the rest stay queued (GPU-LOSS-HOLD); tested with fakes, not on a real GPU loss.
- Idle-GPU runner: IG-1 to IG-5, IG-7, IG-8 built; IG-9 first live batch ran 2026-12-11 (4 jobs completed, one at a time; phone Hold, Resume, mid-batch fix not yet checked by the owner; no batch Cancel on the phone); IG-6 next (`docs/work_packages/IDLE-GPU-100_idle_batch_inbox.md` 9.1). RG-145 follows
  (`docs/work_packages/RG-145_touchup_lane_rule.md`); its live check includes the restart check.
- Limits: image and video done. Left: sequence end images and finishing (V23, V24), an A14B 720p size (V8), Animate-2 driven over 121, and the audit's GPU-test rows.

## Next

- LIMITS-AUDIT item 5: A14B and TI2V-5B measured at 64 GB RAM (2026-12-13); open: LTX, TI2V keep-warm, pinned memory, image floors. A14B's free-RAM warning is now 20 GB (owner).
- Limit register: 129 listed of 190 records; 127 depend on host RAM and wait for a 64 GB check (`python -m tools.diagnostics.limit_records`).
