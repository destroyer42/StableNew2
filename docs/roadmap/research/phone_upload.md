# PHONE-UPLOAD-DESIGN: sending pictures and videos from the phone to the PC

Design and security review only. Nothing is built, deployed or tested. Code read at main `c256dd3bb`.

**Recommendation:** build it in four packages (section 8). The phone sends a file in 1 MiB pieces to the gateway, which
holds it only until the PC has it. The PC decodes it, makes its own clean copy and files that copy where such files
already live: the Output Library for a start picture, the Motion Library for a drag video or mask. Everything after that
is the existing path. An upload never queues a job.

## 1. The path of a file

1. **Phone.** The person picks a file and says what it is for: `start_picture`, `drag_video` or `mask_video`. The page
   redraws a picture on a canvas (long side at most 4096) and sends the new PNG or JPEG, so location data stays on the
   phone. It reads the file with `createImageBitmap`, so the page's content policy does not change. A video goes as it
   is. The file's name is never sent.
2. **Gateway.** It stores the pieces, checks the SHA-256 of the whole and the file's structure (section 4), and adds one
   `file_upload` control record to the existing outbox.
3. **PC.** The record applier checks the phone's grant again, fetches the bytes, checks the hash, decodes and re-encodes
   them, files the clean copy and acknowledges the record.
4. **Gateway.** In handling the acknowledgement it deletes its copy. The phone shows the answer through the read-back it
   already has (`GET /api/actions/{record_id}`).

The PC still starts every connection. The gateway stays a cache and an outbox.

## 2. Routes

Phone routes are under `/api/`, so the `x-review-gateway` header that stops forged cross-site requests is required. Each
needs the enrolled session with the `review` and `queue` grants, read from the database on every request.

| Route | Use |
|---|---|
| `POST /api/uploads` | `{upload_id, purpose, media_type, size, sha256}`. The phone makes `upload_id` (a UUID). The same body again returns the same state; another body under that id is 409. All caps are checked here. |
| `PUT /api/uploads/{id}/{offset}` | One piece, at most 1 MiB, `Content-Length` required. `offset` must equal the bytes held; otherwise 409 with the right offset. |
| `GET /api/uploads/{id}` | `{state, received}`. Another phone's id is 404. |
| `POST /api/uploads/{id}/finish` | Checks the whole, then adds the outbox record in one transaction. Repeating it returns the same record. |
| `DELETE /api/uploads/{id}` | Drops an upload that is not finished. After that, the existing record cancel applies. |
| `GET /sync/v1/uploads/{id}` | PC only, behind the sync secret on the LAN listener. Serves finished, unanswered uploads. |

**No new grant.** A phone with `queue` can already start GPU work, which is the stronger right. A separate `upload` grant
would mean pairing every phone again and protect little.

**Weak signal.** After a lost connection the page asks for `received` and continues there. A piece is read fully into
memory before it is written, then the file is synced and the new offset recorded. After a crash the file is cut back to
the recorded offset. One lock per upload stops two writers. The page keeps the file only while it is open: after a
reload the person picks the file again, and a matching hash continues the same upload.

## 3. Caps

| Limit | Value | Why |
|---|---|---|
| Piece | 1 MiB | Small loss on a dropped connection through the Tailscale relay |
| Picture | 16 MiB; sides 256 to 4096 | Covers a 4096 x 4096 JPEG; a larger PNG is sent as JPEG |
| Video | 64 MiB; 30 s; long side 1920; 60 fps; 1,800 frames | Drag videos and masks are short clips |
| One phone, open or unanswered | 4 files and 256 MiB | Four of the largest videos |
| One phone, per 24 hours | 100 files and 1 GiB | Bounds a stolen session |
| Gateway, all phones | 1 GiB | See below |
| Pieces being received at once | 4 | At most 4 MiB held in memory |

Declared sizes count from `POST`, so several uploads cannot pass a cap together. Over a cap is 413 for a file, 429 for a
phone and 507 for the gateway.

Checked against the setup runbook: the container has 2 GB of memory and 2 cores, an 8 GB root disk and a 200 GB media
disk. The store goes on the media disk and 1 GiB is 0.5% of it. `MediaStore` already refuses a write that would leave
under 1 GiB free, so decisions can still be saved. Staging has no media disk; there 1 GiB plus the reserve takes 2 GB of
the 8 GB root disk. `cache_warn_gib` counts review items only, so `status` needs its own line for uploads. No body limit
for `tailscale serve` is recorded in the repository; build package 4 must try a real upload through it.

## 4. Checks on the content

**Gateway: structure only.** In plain Python it compares the first bytes with the declared type, reads width and height
from the PNG or JPEG header, and walks the top-level MP4 boxes for `ftyp` and `moov` with bounded reads. Types are PNG,
JPEG and MP4 (including MOV).

**This departs from the request to decode on both sides.** The gateway has three direct dependencies on purpose (RG-100
S10). Decoding needs Pillow and FFmpeg, whose parsers are the likeliest target of a hostile file, on the machine that is
always on and holds every session. The gateway never shows or forwards an upload except to the PC, so decoding there
would only save a transfer. The gateway's check is a filter, not proof of type; the PC decides.

**PC: full decode in a bounded child process.**

- The child gets the bytes on stdin, with the restricted FFmpeg input options (`INPUT_OPTIONS` in
  `src/app/site_library_video.py`: no network, no playlists, a format list), a 1 GiB memory limit, a time limit, below
  normal priority and no GPU.
- The decoded type must match the declared one, and every cap is measured again on the decoded result.
- Pictures: one frame only, a pixel limit set before decoding, orientation applied, converted to RGB, written as a new
  PNG with no metadata.
- Videos: exactly one video stream; sound, subtitles, data and attachments dropped; re-encoded at a constant frame rate
  with no metadata. A mask is encoded losslessly, because blurred edges change the result.
- Only the new file enters a library. The original bytes are deleted and never reach ComfyUI or the GUI.

The receipt and the PC ledger keep both hashes: what was sent and what was stored.

## 5. How it becomes usable, without a second authority

| Purpose | Where the PC puts it | How the phone then uses it |
|---|---|---|
| Start picture | `phone_uploads/<year-month>/` below the Output root | The publisher already publishes owner-made folders as sections. It becomes an ordinary item with a `library_id`, and Make clips takes it as it takes any picture. |
| Drag video | Motion Library, managed copy, tag `ttm-drag` | `sections_motions.py` already lists that tag, and `clip_files.py` resolves the item by id and digest. |
| Mask video | The same, tag `ttm-mask` | The same |

There is no new list of uploaded files, no "upload id" in a job, and no PC path on the wire. Job admission hashes its
inputs as it does today. A start picture follows the normal rules: it can be kept or deleted, and a Keep sends it to
Immich. The receipt returns the `library_id` or motion id; the phone offers "Use it" once that item has arrived.

The PC names the file itself: `phone-<UTC time>-<first 8 of the upload id>.png` (or `.mp4`).

**Order on the PC:** file stored and recorded in the ledger under `upload_id`, then the acknowledgement. If the PC stops
in between, the record is listed again and the ledger returns the same receipt without a second copy. The fetch and
decode run in the full sync cycle, not in the outbox reader, so a large video does not delay a decision; until then the
applier answers `IN_PROGRESS`, as remote updates do.

## 6. Deleting from the gateway, and privacy

| State | Deleted |
|---|---|
| Not finished | 24 hours after the last piece, or on cancel |
| Finished and answered, applied or refused | At once, in handling the acknowledgement; the hourly sweep repeats it |
| Finished, PC away | After 7 days; the record is closed and the phone says "expired, send it again" |
| Phone revoked | At once, all its uploads |

Files are private to the service user (the service's `UMask` is 0077), never offered to any phone, and kept out of the
service worker's media cache. The media disk is excluded from the nightly backup; on a gateway without one, uploads sit
on the root disk and can be in that backup. Logs hold a short upload id, size and refusal code: no digest, name or
content. The files are **not encrypted** on the gateway, and deleting does not wipe disk blocks. Anyone with root on the
host can read a waiting file.

## 7. Security review

| Case | Answer | What remains |
|---|---|---|
| Stolen phone session | Caps, the 24-hour allowance, no reading back of files, revocation on the next request | Until it is revoked the thief can add files, and can already queue jobs with the `queue` grant |
| Forged request from another site | Required custom header and the `SameSite=Lax` cookie | None known |
| Oversized file, or a false size | Declared size is capped first; a piece stops at 1 MiB; more than declared is 413 | None known |
| Many slow connections | Four pieces at once, a 60 s limit per piece, 24-hour expiry | An enrolled phone can make uploads slow, not decisions |
| Picture or video bomb | Header size on the gateway; pixel, frame, time and memory limits on the PC | A decoder fault inside the limits |
| Hostile file that attacks a decoder | Bounded child; only re-encoded output is kept | The child runs as the PC's user. This is the largest remaining risk; keep FFmpeg and Pillow updated |
| File that is two types at once | Decoded by the declared type, then rewritten | None known |
| Video that names other files or addresses | Protocol and format lists; input only on stdin | None known |
| Path tricks | No name is accepted. The id must be a UUID, and files are named by the id or digest | None known |
| Replay | `upload_id` is used once, bound to the phone and the first body; the PC ledger repeats its receipt | The same file under a new id is a duplicate: the Motion Library finds it by hash; a picture is stored again |
| Changed on the way or on the gateway | The PC compares the bytes with the hash in the record | A compromised gateway can replace both, or invent an upload |
| Compromised gateway | It can send bad files for an enrolled phone, under the same checks; it cannot choose a path | The same trust as today's decisions and job requests |
| Harmful text in metadata | All metadata dropped, no name shown | None known |

### Rejected

| Idea | Why |
|---|---|
| Phone sends straight to the PC | Opens a listener on the PC; the PC must start every sync |
| Files inside the JSON outbox | 64 KiB body limit, a third larger as base64, and they would fill the decision database |
| One large request | Starts from zero on a weak signal |
| The tus protocol or a library | A new dependency for four small routes |
| Reusing `motion_store` | It accepts only digests the PC has named, and its files are readable by phones |
| Decoding on the gateway | Section 4 |
| Removing metadata but keeping the video stream as sent | Hostile stream data would reach ComfyUI |
| Encrypting files on the gateway | The key would be on the same host. Encrypting to a PC key would work, but the gateway could then check nothing |
| A web address to fetch from | Lets a phone make the server read internal addresses |
| HEIC, WebP, GIF, WebM, ZIP | More parsers. A picture the browser can open is redrawn as JPEG anyway |
| Uploading and queueing in one tap | A bad file would fail after admission; the second step is the existing request |

### Old phones, gateways and PCs

| Combination | Result |
|---|---|
| New gateway, old PC | The PC publishes no `uploads` section, so the button is hidden and `POST` answers 409 `pc_unsupported` |
| PC downgraded after publishing the section | It refuses the record; the gateway deletes the file and the phone says so |
| Old gateway, new PC | No `phone_upload` in `features`, so the PC sends no section |
| Old page still open | It ignores the section; nothing changes |

The new `uploads` section holds the purposes and caps, so the page has no limits of its own. The gateway applies its own
caps whatever the section says. Deploy the gateway first, then the PC.

## 8. Build plan

No two packages share a file. Package 1 goes first because it fixes the wire; 2, 3 and 4 can then run at the same time.

| Package | Files | Tests | Model, effort |
|---|---|---|---|
| **1. PHONE-UPLOAD-GATEWAY** | New `upload_store.py`, `upload_routes.py`, `upload_check.py`; `store.py` (acknowledge, revoke, expiry), `phone_app.py`, `sync_app.py`, `app.py`; the sync schema; `REVIEW_GATEWAY.md` | New `tests/review_gateway_service/test_phone_uploads.py`: both grants, other phone's id, every cap, resume, crash between write and record, bad structure, deletion in each state, revocation, old PC | Opus, high |
| **2. PHONE-UPLOAD-PC-CHECK** | New `src/app/phone_upload_media.py`: bytes and purpose in, clean file or closed refusal code out | New test file: real small files of each type, wrong type, bombs, extra streams, metadata gone, lossless mask, child killed at its limits | Opus, high |
| **3. PHONE-UPLOAD-PC-PULL** | `review_gateway_client.py` (bounded download to a file), `review_gateway_sync.py`, `review_gateway_protocol.py`, `review_gateway_store.py`; new `phone_control/file_upload.py` and `sections_uploads.py`; `registry.py` | New test file: hash mismatch, replay, stop before the acknowledgement, revoked phone, refusal, each destination, decisions not delayed. Uses a stand-in for package 2 until it lands | Opus, medium |
| **4. PHONE-UPLOAD-PAGE** | New `static/features/upload/`, its registration in the page, the picker on the Create and clip-file forms | `tests/phone_e2e`: choose, progress, lost connection, resume, refusal, hidden without the section | Sonnet, medium |

After all four: a security check of the merged code, then staging, then a real phone on mobile data with one file of each
purpose. Deploys remain the owner's step.

**To prove while building:** that the publisher picks up `phone_uploads/` without a change; that OpenCV and ComfyUI read
the lossless mask; that the clip forms refresh when a new library item arrives.

## 9. Questions for the owner

1. **May waiting files sit unencrypted on the gateway for up to 7 days while the PC is off?** Recommended: yes. A shorter
   time is safer but loses uploads made during a trip.
2. **Should uploaded start pictures appear in Review like any other picture?** Recommended: yes, in their own
   `phone_uploads` section. The alternative needs a second list of pictures.
3. **Is sending a ready-made mask video enough for now?** Few phone apps make one. Drawing the cut-out and its path on a
   picture, with the PC making both videos (`src/video/drag_video_maker.py`), would be easier to use. Recommended: build
   this channel first, then that as its own package; it needs no file upload for the drag video or mask.
