# VIDEO-ADAPT-150C - startup recovery and close detach

Status: open

**Execution class:** Architectural. **Model recommendation:** Codex GPT-6 Astra High
or Claude Code Opus 5.5 High for startup/close ownership. One session, no children,
200k context stop. Expected usage: about 5M cache-read and 30k output tokens.
Start: 2026-12-20T15:45:23Z; Codex session 6b27f809-9d00-83ea-804a-ba5c28f2f090.
Verified clean branch codex/mac-serial-pilot-150c-1220 at
`a803a20879fd1367f036c35bf9a158fea325d457`; fresh upstream matched.

**Controller Surface Assessment:** startup composition adds an explicit injected,
default-off recovery argument. JobService shutdown and runner cancellation defer
to the durable marker. Normal local close settlement moves intact to a queue facet
so the ratcheted queue shrinks. No second scheduler, persistence or process owner.

**Token-Efficient Validation Plan:** temporary real SQLite and simulated app
composition, default-off, exact close/reopen, unknown dispatch, malformed marker,
competing claims and publication idempotence. Existing local close/start/replay
regressions; one aggregate review and prescribed local PR gate. No live app/render.

## Approved boundary and sequencing

Windows owns queue, History, SQLite and artifacts; one global serial slot remains.
`build_queue_stack` restores marked RUNNING attempts before building its runner.
`SerialRecoveryAdapters` is explicit injection only, with enabled=False by default;
there is no setting, UI, production adapter, dispatch or polling worker. Enabled
startup performs one bounded caller-supplied read pass through 150A. A successful
receipt uses 150B's existing read-only PublicationReader contract. Missing,
incorrect or uncertain evidence retains the durable slot. Unknown versions retain
a hold even when they cannot be projected as a typed Job. No POST or retry exists.

Recovery commits use the existing repository and defer observers until the queue's
transition protocol projects completion. Queue claims refresh marked ownership;
repository transactional fences remain the cross-connection backstop. Normal close
fences dispatch and detaches marked work before cancellation, whole-job requeue or
per-job local process cleanup. A recovered remote attempt owns no local worker.
Ordinary Windows close still requeues whole and crashes still require action.

This is recovery composition, not live dispatch integration: admission-to-attempt
binding, authenticated bounded adapters, a remote monitoring worker's quiescence,
physical close/restart and activation remain later work. A synchronous injected
reader must be bounded; this package supplies no network implementation and no GUI
startup scheduling policy for such an implementation. No qualification or rollout.
