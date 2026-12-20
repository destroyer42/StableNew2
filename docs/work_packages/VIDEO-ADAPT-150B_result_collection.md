# VIDEO-ADAPT-150B - isolated pilot result collection

Status: open

**Execution class:** Standard. **Model recommendation:** Codex GPT-6.1 Sol High
or Claude Code Sonnet 5.5 High; bounded existing artifact integration, one session,
no specialist. Expected usage: approximately 3M cache-read and 20k output tokens.
Session: Codex `6b27d9a2-69a8-83ea-881d-d0f7800e20e3`. First recorded local timestamp:
`2026-12-20T08:36:04.0530420-05:00`; initial discovery preceded that timestamp,
so telemetry from it cannot claim the complete discovery window.

**Controller Surface Assessment:** no controller, repository, backend or runtime
composition changes. Windows remains the only queue, History and final artifact
authority. The collector cannot create, dispatch or finish a job.

**Token-Efficient Validation Plan:** synthetic frames and read/probe fakes; one
direct 150A SQLite/reopen seam test; existing conformance, frames-out and lifecycle
regressions; one temporary CPU encode; aggregate filesystem/security review and
required local PR gate. No new FFmpeg census skip or end-to-end rehearsal.

## Implemented boundary

`src/video/serial_result_contract.py` freezes an acknowledgement, selected node
11 and full SaveImage prefix, with exactly 17 PNG frames at 480x832 and 24 fps.
The future caller must derive these from the admitted request. This module does
not prove request/target authenticity or connect admission to dispatch.

`src/video/serial_result_collector.py` accepts an acknowledged or receipt-ready
150A attempt and successful receipt. Its digest binds the acknowledgement to the
selected descriptors and hashes. Existing artifact conformance checks the selected
node; exact prefix and ordinals 1-17 further constrain it. Only validated relative
names reach the injected read-only source. Source adapters must authenticate the
original target/prompt and enforce response allocation and time bounds themselves.
The collector passes a decreasing byte allowance and independently rejects excess:
8 MiB/frame, 64 MiB total frames, 64 MiB encoded video, 256 KiB manifest.

Remote names never become local paths. Locally generated frame names live under
a fresh private staging directory outside the output root. Roots must be disjoint,
absolute local paths on one volume; existing links/reparse points are rejected.
PNG header geometry, format and animation are checked before full decode and CRC
validation. Existing `encode_frames_out` supplies ordered frames, hashes,
reconciliation and the Windows encoder policy (CRF 16, slow, yuv420p, BT.709).
Bounded contained FFprobe counts decoded frames and checks geometry, rational rate,
H.264, pixel/color format, MP4 and one stream; decode errors refuse publication.

Fsynced atomic file helpers seal the media and manifest. The complete set is
validated privately, then existing atomic directory replacement publishes into
`serial-<SHA256 of frozen contract>` under the canonical output root. A preexisting
publication is verified, never overwritten. The final set is revalidated before a
canonical artifact result is returned. Interrupted private stages are retained,
never resumed or scanned as publications; no cleanup authority is introduced.

`read_validated_publication` implements 150A's read-only PublicationReader seam.
Missing publication returns None; malformed/partial/conflicting sets raise and
retain attempt ownership. Reopen verifies the exact file set, receipt, contract,
source/frame/video hashes, decoded media and canonical frames-out paths, then
constructs the artifact record through the existing artifact contract. It performs
no downloads, encoding, publication or History writes. Only 150A's existing fenced
repository operation can finish History, including the rename-before-History gap.

## Evidence and limits

Implementation: the two unwired production modules above. Demonstration:
`tests/video/test_serial_result_collector.py` covers matching, transfer bounds,
decode/geometry/count/order, interruption, collisions, canonical paths, reopen
integrity and direct 150A completion through temporary SQLite. Its ordinary cases
use synthetic PNGs and fake encoder/probe results; they do not establish real MP4
validity. A separate local temporary CPU encode exercised the existing real
Windows encoder plus full-frame FFprobe validation and read-only reopen: 17 frames,
480x832, 24 fps, 6059-byte MP4. No real application output was written.

Reviewed offline proof only: `caeaf834ba2c96d1b5077cdae3f8f82e6b8074d5`.
It informed publication/reopen ordering; its helper, store and rehearsal were not
copied. No dependency on #1010 or edits to its translator/backend files.

Security review: selected descriptors and remote bytes cross the trust boundary;
caller-owned private local roots and manifests remain trusted. No shell commands,
remote process authority, network clients, credentials, untrusted graph execution
or new persistence authority. Same-user hostile filesystem races and loss of
underlying filesystem durability are not authentication/durability guarantees.

Qualification: none. No Mac, GPU, service, connection, setup, hardware, share,
Immich, deployment, activation, mode toggle or runtime composition was exercised.
The pilot remains disabled; [150C](VIDEO-ADAPT-150C_startup_close.md) adds explicit
injected recovery composition. Ordinary Windows behavior is unchanged.

**Next unresolved integration:** 150C supplies startup recovery, close/detach and
queue projection/claim fences with 150A. Bind the frozen admission/request identity and authenticated receipt
adapter to this collector under the existing backend boundary. Those ownership
and authentication decisions remain the architectural tranche, not 150B.
