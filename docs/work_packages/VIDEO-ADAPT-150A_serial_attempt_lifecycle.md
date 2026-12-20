# VIDEO-ADAPT-150A - durable serial attempt foundation

Status: open

## Authorized outcome and delivery boundary

Rob selected "Build the serial pilot path" on 2026-12-19. This first tranche
implements only lifecycle/recovery seams, exercised with fakes and temporary
existing JobRepository/SQLite. It stays on main's `dc0b9126fe31df969580a20c0cd477efb186f9de`.
There is no remote submission path, network client, SSH management, activation
setting, GPU run, real-data transfer, remote cleanup, deployment or publication.
Windows stays the sole queue, History and final media authority. One Windows
and one explicitly named Mac attempt run serially; eventual three paired clips,
3+3 and any concurrency are later scopes. No frontend imports or target fallback.

**Execution class:** Architectural. **Model recommendation:** Codex GPT-6 Astra
High or Claude Code Opus 5.5 High for transactional ownership and recovery;
single session, one reviewer-style/security pass, no further delegation, hard
200k task cap. Actual model/usage must come from telemetry, not this recommendation.
Session: Codex `6b2706c3-4f38-83e9-b00a-4f84dd4df0d0`. First recorded local timestamp:
`2026-12-19T17:36:13.6911241-05:00`; initial branch/guidance reads preceded that
measurement, so a later usage window cannot claim complete task discovery coverage.

**Controller Surface Assessment:** no controller changes or new composition root.
The repository metadata serializers move to a small module so the ratcheted
repository shrinks. New repository operations use its existing transaction,
connection and job row, never another persistence or scheduling authority.

**Token-Efficient Validation Plan:** focused lifecycle/SQLite tests, existing
transition and close regressions, one aggregate reviewer-style pass including
persistence/security boundaries, one prescribed local PR gate. No physical
qualification, network, models or GUI. Reuse unchanged green results.

## Contract and state machine

`JobExecutionMetadata.serial_attempt` is optional and absent from old serialized
rows. Its strict version-1 record binds job ID, opaque attempt and target IDs,
canonical stored NJR fingerprint, prepared-input digest and compiled-request
digest. It contains no address, credentials, prompt text or remote path. This
foundation binds supplied identities; future readiness/compiler integration must
prove that those digests describe the authorized registered request and bytes.
It does not itself validate a graph or a remote machine.

| State | Permitted next event | Reopen projection |
|---|---|---|
| prepared | durable dispatch intent | action required; no automatic action |
| dispatch_unknown | matching acknowledgement | action required; never resubmit |
| acknowledged | exact terminal receipt | read that target/prompt only |
| receipt_ready | trusted canonical publication, or confirmed failed receipt | validate local publication |
| completed / failed | identical idempotent observation only | terminal; no new reads or History writes |

Dispatch intent is committed **before** a future potentially ambiguous POST.
There is no transition back to prepared and no automatic retry, lease expiry,
slot stealing or fallback. A late acknowledgement may resolve the same unknown
attempt; no guessed prompt IDs. Missing history, mismatches, exceptions and
partial publication leave ownership intact. A remote failure receipt is distinct
from an unknown outcome and can finish FAILED without a local artifact result.
Attempt states are metadata, not new JobStatus values or a second job lifecycle.

Every mutation checks full identity plus monotonically increasing revision under
`JobRepository.transaction()` (`BEGIN IMMEDIATE`, existing connection/lock).
Reservation requires the matching RUNNING job and no other RUNNING job. Generic
claims inspect RUNNING rows only and refuse while any marked attempt owns the
slot. Two connections therefore cannot race a reservation and another claim
successfully. No external callback runs within the write transaction.

Generic lifecycle/runtime writers cannot create, replace, erase, cancel,
requeue or finalize a marked attempt. Completion goes through the existing
`_apply_transition`, with an internal expected-attempt fence; attempt state,
result, artifact references and History commit in the same transaction, then
observers run. Receipt and result identities must match. A repeated identical
completed result returns the existing row without a second notification or
completion timestamp. A conflicting result fails closed.

The successful-result input is a **trusted collector seam**, not remote evidence:
`PublicationReader.read_validated_publication` must verify an already published
local set. This tranche supplies only test doubles; the unwired production
implementation is now described in [150B](VIDEO-ADAPT-150B_result_collection.md).
150A does not implement or
claim filesystem containment, decoding, transfer bounds, encoding, atomic media
publication or manifest validation. ReceiptReader is likewise a typed read-only
protocol, not authentication or a real Comfy history parser.

## Recovery ordering and compatibility

1. The future composition fences dispatch before startup recovery/reconnect.
2. Repository recovery preserves marked RUNNING attempts before applying normal
   interrupted recovery to unmarked local jobs. Unknown versions/malformed marked
   records keep the slot and require action; they never become ordinary queued work.
3. Restore the authorized original target, project the attempt, then perform only
   acknowledged receipt reads and validated-publication reads. Unknown dispatch
   stays action-required indefinitely. Do not start local work while unresolved.
4. Finish through the fenced repository transition, refresh the queue projection
   under its existing transition protocol, then permit the next canonical claim.

The repository backstop is implemented and tested. [150C](VIDEO-ADAPT-150C_startup_close.md)
adds default-off injected startup recovery, queue projection and close detach;
no remote worker or dispatch adapter is supplied. `SerialAttemptService` requires
`enabled=True` at explicit construction; 150C calls it only with explicit injected adapters. No UI,
settings or normal path can create an attempt. Its `recovery()` projection works
on a read-only repository and can be used for detach; it does not cancel anything.
Normal close detaches a marked row without changing its durable ownership. Ordinary local close/restart behavior is unchanged.

There is no schema migration, new SQLite table or new status. Older rows retain
the same JSON shape and behavior. Rolling back to code unaware of serial attempts
while one is pending is **not supported**: old writers can discard additive
metadata. Settle or explicitly preserve the repository before such a downgrade;
activation must add a version compatibility gate. No current deployment changes.

## Ordered next tranche, qualification and activation

1. Integrate recovery/close sequencing before transport. Precise sites:
   `src/app/runtime_stack.py` and `JobQueue.__init__/load_runnable_jobs` for restore;
   `SingleNodeJobRunner.begin_shutdown`, `cancel_current_job`, `_settle_cancel`,
   `JobQueue.requeue_for_app_close`, `job_service_shutdown.py` and forced-exit
   `JobRepository.close_leaving_interrupted` for detach/quiescence. Do not route
   a remote attempt through ordinary cancel, whole-job requeue or local runtime
   teardown. Adapt queue projections/holds before enabling the service.
2. Implement external readiness and authenticated transport behind the existing
   backend boundary after VIDEO-ADAPT-100/120 integration, using the frozen
   registered request. Verify target/runtime/node/model identity and Mac memory
   independently of local CUDA. Persist intent before send, ack immediately;
   uncertain send never repeats. SSH/credentials/endpoint changes need separate
   authorization. Windows default endpoint stays Windows. No Comfy backend edits
   from this tranche compete with #1006/#1010 (the latter remains at f67c6ad).
3. Compose the unwired [150B collector](VIDEO-ADAPT-150B_result_collection.md)
   with canonical bounded frame collection and local encode/publication.
   Validate exact receipt, allowlisted output descriptors, byte/count/geometry
   limits, hashes and decoded media. Private staging, atomic publication and
   validated final manifest must survive the rename-before-History gap. Connect
   PublicationReader to that canonical validator; never duplicate its ownership.
4. Qualify the serial synthetic 1+1 physically with exact runtime/workflow/model
   identities and owner review through the existing qualification authority.
   Test actual close/restart, SSH loss and ambiguous ack without remote cancel.
   Activation is separately reviewed; three paired clips are an eventual goal,
   not authority for this tranche to run 3+3 or concurrent slots.

## Evidence boundaries and prior work

Implementation: typed attempt/service/repository seams and additive guards.
Demonstration: `tests/queue/test_serial_attempt_lifecycle.py` uses temporary real
SQLite and fake receipts/publications. It checks fences, rollback, races,
read-only reconnect, recovery ordering, slot retention and idempotent History.
It does not demonstrate media validity or production close behavior.
Qualification: none. Live dispatch, transport security, artifact collection,
physical Mac readiness, rollout/downgrade and activation are unverified/held.

Studied with `git show` only: offline pair return `caeaf834ba2c96d1b5077cdae3f8f82e6b8074d5`,
old serial fixture `301959e47`, transport seam `55600ec84`. The first teaches
publication-before-History recovery, the second exact receipt matching, and the
third why an in-memory one-shot guard is insufficient. None was copied into
production or edited; their artifact/transport test ownership stays separate.
