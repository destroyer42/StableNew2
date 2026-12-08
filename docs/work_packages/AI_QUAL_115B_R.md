# AI-QUAL-115B-R — monitored execution and lifecycle safety repair

Status: open

**A/B/C repairs independently verified; package acceptance BLOCKED by an
environment failure in the canonical gate.** No unresolved safety finding remains;
the required smoke's loopback socket was denied with Windows error 10013.

Execution Profile: Standard, security-sensitive lifecycle repair.
Model recommendation: Claude Code Sonnet 5.5 XHigh; Codex GPT-6.1 Sol XHigh.
Local/Desktop fits the Windows monitor/capture boundary. Expected usage: about
8M cache-read / 35k output tokens; a planning estimate only.

Start: clean `codex/ai-qual-115b-contract-harness` at
`0a8b795a1e8abf3ae45d75992df17a2bec384c83`, descendant of
`7234a3b37137ea3cc9e79cd83b32b1f46e268daf`; remote main verified at that parent.
Measurement start: `2026-10-29T20:56:42.601Z`, the logged turn-context timestamp
before repository discovery; first clock reading `2026-10-29T20:56:47.9772001Z`.
This is a separately bounded
repair turn in session `codex:01a18941-ba6f-7f81-bb22-ec25f9487557`; prior package
usage is excluded. The user's new repair authorization supersedes the earlier
package's HOLD for the three named classes only. Existing commit/history and
operator evidence remain intact.
The authorizing chat was reused with this exact turn/window boundary; it is not
described as a fresh session. Actual logged executor is GPT-6.1 Sol High; the
requested/recommended profile is XHigh. The independent aggregate reviewer uses
GPT-6.1 Sol XHigh. Final usage includes both exact session IDs.

Accepted evidence for reuse: original 337 passing focused tests and one sandbox
junction skip at the draft SHA; frozen digest/Qwen assertions and inert argv
checks. Changed paths will receive fresh regression coverage; physical evidence
does not exist and is not inferred from these results.

Controller Surface Assessment: no controllers/coordinators or ceilings touched.
Qualification evidence adapters consume the existing service, runtime, owned
runner and operator-controlled captures. No new process owner or production
readiness/configuration change is authorized.

## Token-Efficient Validation Plan

1. Reproduce the three reported failures with inert runners/monitors at the
   unchanged starting implementation; distinguish behavioral failures from fixtures.
2. One coherent repair of authenticated retrospective identity, explicit
   deterministic childless refusals and immediate lifecycle fencing.
3. Run reproductions first, then relevant existing qualification suites.
4. One independent aggregate security review; at most one batched repair and
   reverification for confirmed blockers within the same three classes.
5. Run the canonical PR gate once near closeout; inspect frozen digests, scoped
   diff and ratchets. Do not rebuild an environment for unrelated tooling failures.

Stop for an additional material class, unresolved safety finding after the repair
budget, architecture/contract change or need for physical execution. No push,
PR, merge, physical qualification, firewall modification or Suggest enablement.

## Reproduction and initial repair evidence

Against the unchanged starting implementation:

- A: genuine `RetrospectiveMonitor` with inert capture queries was refused with
  `authentic capture monitor required`, before the inert archive-access sentinel.
- B: after correcting a missing inert model-path fixture entry and isolating A's
  label mismatch, the first frozen delimiter case aborted the arm with
  `owned child tree not verified gone after a request`. No production source was
  changed before that behavioral reproduction.
- C: an inert timeout service with `complete=False`, one surviving child and an
  ownership violation was called twice; the regression requires one call.

The coherent repair keeps raw `host_retrospective` identity, checks the existing
monitor implementation/providers, and derives contract `host` copies only after
stopped-capture and raw owned-window verification. Deterministic childless proof
comes from the frozen case plus the production framing function; actual outcomes,
case identities, nullable process fields and unchanged scoring denominators remain.
Unsafe lifecycle results stop immediately and latch the existing monitor against
subsequent executable work, including closing canaries. No process authority is added.

Initial repair regressions: 24 passed; the added following-capture admission test
also passed. Combined qualification suites: 361 passed, 1 existing sandbox
junction skip. All execution seams are inert; no downloaded artifacts or real
ETW sessions are used. Review disposition and the canonical gate remain pending.

## Independent review and final evidence

Read-only reviewer: `codex:01a1897f-3c0e-7dc3-a7af-40894d3afc72`, GPT-6.1 Sol
XHigh. Initial aggregate review found two blocking in-scope findings, both within
the authorized B/C classes. One batched repair/reverification was performed:

- C: the outer monitor runner fences exceptions, missing owned evidence and
  provider-open refusals, including canaries. Original exceptions and partial
  records are preserved; no later request or closing child is launched.
- B: the exact ten-case delimiter-only Stage B segment (positions 440–449,
  segment 44) records explicit `no_processes_launched` and N/A teardown. Verified
  prelaunch-only captures may have analyzer kind `canary_capture`; all case IDs
  remain present, no real windows may be unexplained, and lifecycle probes are
  explicitly omitted when no launchable case exists. Previous-segment admission
  and aggregation verify the same disposition without inventing process proof.

Both findings are **fixed and independently reverified**. Final independent
security verdict: **PASS**; 31 fresh reviewer regressions passed. No unresolved
safety defect or additional material class was found. Repair batches: **1**.

Final combined focused suite: **368 passed, 1 skipped**, 35.49 seconds. The skip
is the unchanged sandbox junction limitation; no new skips or weakened guards.
Frozen LFM3 digest remains
`41e65d6769cd4090dc0e8f978014c97e82fd23c3351261f3ff276efd8a129f60`;
A/B counts remain 30/460, including 3/10 deterministic childless cases. Frozen
Qwen/LFM3 authorities, pins and production configuration have no repair diff.

Canonical gate: **one attempt, environment blocked**. Completeness, controller
surface, Ruff, mypy smoke/ratchet, format/exception ratchets, architecture ratchets,
Tk boundary and isolated collection (14,851 tests, repository unchanged) passed.
Required smoke stopped at the unchanged
`tests/tools/test_operator_journey_harness.py::test_fake_backend_speaks_the_webui_seam_and_records_generations`:
1 failed, 194 passed; `127.0.0.1` socket access was denied with `WinError 10013`.
Log: `C:\Users\rob\qual\ai115br-validation-20261029\canonical-gate.log`.
No environment rebuild, firewall change, test weakening or gate rerun occurred.
Hosted CI is NOT RUN and the full green-gate pass condition is unmet.

## Closeout and remaining decision

The local repair preserves `0a8b795a` and history. No controller/coordinator,
controller ceiling or production lifecycle authority changed. No source edits
followed the independent PASS. Earlier operator/qualification evidence is intact.

No downloaded archive/model access, extraction, import or execution; real ETW
capture; protected installation; firewall/GPU/service change; Suggest enablement;
promotion; push; PR or merge occurred. Synthetic artifacts and inert runners are
test evidence only. S2 is unapproved and NOT TESTED; no S2/model readiness is
inferred from hermetic validation.

Next decision: authorize validation where the canonical smoke's local fake-backend
socket is permitted. Protected runtime/capture copy, a fresh applicable canary,
firewall attestation, authentic host DLL provenance, exact selected-member D12a
and independent stage grants remain separate physical prerequisites. No further
gate run is authorized by this completed one-attempt package.

Final usage reports the exact repair window and both session IDs with the canonical
usage tool; executor High and reviewer XHigh are reported as actually logged.
