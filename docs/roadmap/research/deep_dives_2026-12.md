# Deep dives of 21 and 22 December 2026

Read-only studies of the backlog, the job evidence, the repository figures, the fault paths, gateway security, and phone and PC
parity, plus the earlier studies of sound, hosted checks, evidence, Mac jobs and the roadmap. The full reports are on the
owner's PC. On 22 December every recommendation was compared with the roadmap, the merged pull requests and the code. This page
says what came of them; the open work is in the [roadmap](../ROADMAP.md).

## What they found

| Study | Main result | Rows |
|---|---|---|
| Fault paths | A frozen ComfyUI clip is only stopped by its full time limit (40 to 90 minutes); a late cancel can reach the next job; one broken engine can fail a whole batch (18 jobs in 40 seconds on 22 December) | COMFY-VIDEO-STALL, QUEUE-CANCEL-AND-BRAKE, CRASH-REQUEUE-RULE, COMFY-BUSY-NOT-DOWN, GPU-PROBE-SILENT-HOLD, SHUTDOWN-CLOSE-BOUND |
| Gateway security | No high finding. Details stay in the private report | PHONE-IDLE-EXPIRY, PHONE-VOLUME-BRAKE, PHONE-PAIRING-TIGHTEN, GATEWAY-PHONE-SHARE, GATEWAY-DEPLOY-TRUST, GATEWAY-UNIT-HARDEN, SEC-PC-LOOPBACK-DIVE |
| Phone and PC parity | 119 features: 80 on both, 28 only on the PC, 11 only on the phone; most phone feature flags are finished with | the PHONE and PC rows that link here; old flags go with AUDIT-17 |
| Audit figures again | Hosted runs grew from 54 to 243 a day between 15 and 21 December | SCORECARD-MONTHLY, CI-FAIL-CAUSES, SCAFFOLD-RATCHET, USAGE-LEDGER-COVERAGE, BRANCH-AUTO-DELETE |
| Sound | Several sound models are worth testing before anything is built on them | AUDIO-MODEL-TESTS |
| Evidence | Two questions can be answered without the GPU | EVIDENCE-FREE-SITTINGS |
| Backlog, job evidence, roadmap, hosted checks | Nearly all already on the roadmap or done | JOB-EVIDENCE-QUESTIONS for the owner's answers |

## Corrected by a second reading

- A clip that times out does not leave a ComfyUI running that StableNew started: the runtime is released on any failure. Only
  an external ComfyUI can keep working on the old prompt.
- The hold's automatic re-check does nothing after a failed start. Making it work needs a lock around ComfyUI's start and stop,
  because there is none today.
- Service restrictions for the gateway must be tried in its unprivileged container; not all of the proposed ones work there.
- Do not hide Klein base 9B on its bad pictures: a batch gave it SDXL settings.

## Looked at and left out

- Forge cancel escalation: a real gap, but Forge only and with no recorded case.
- Own or paid CI runners and install caching: the study advises against them.
- A content filter for LTX-2.5: declined by the owner. Removing captured test folders: the owner keeps them.
- Pruning old results and snapshots: not approved.
- A full suite before every merge: accepted by design that it runs after the merge.
- Voice fields on characters before the sound phase; small display differences between phone and PC, which are taken when that
  screen is next changed.
