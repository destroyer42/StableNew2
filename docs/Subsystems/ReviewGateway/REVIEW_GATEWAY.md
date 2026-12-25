# Phone review gateway

Status: living document. Deployed and in use (proven live 2026-11-26): the gateway service (RG-110), the PC sync worker
(RG-120) and the gateway's Immich uploader (RG-130). RG-140 slice 1 (fixes, more like this) is proven live. Tested
hermetically only, not run live: RG-140 slice 2 and the inbox grouped by batch (section 7, section 3.1), requests made
while the PC is away (RG-160, section 10), and remote update and restart (LAUNCH-UPDATE-2, section 8; fake gateway, fake
Git, real update service with an injected updater).

Decisions, invariants and security controls: [RG-100](../../work_packages/RG-100_phone_review_gateway.md). Payloads:
[`stablenew.review-gateway-sync.v1`](../../schemas/stablenew.review-gateway-sync.v1.json). Deploy and operate:
[runbook](../../runbooks/review_gateway.md). Actions: [RG-140](../../work_packages/RG-140_phone_actions.md).

**Phone contract.** The lists of controls, actions, catalog sections and gateway features are declared once in
`docs/schemas/phone_contract/` (`base.json`, `features/<name>.json`) and written to the phone, gateway and PC by
`python tools/phone_contract.py` (`--check` fails when a generated file differs). Add a feature there, not in each place.

## 1. What it is

`services/review_gateway/` is a separate deployable: hash-pinned `requirements.txt`, own virtual environment, Python 3.11+,
no import of `src/` (nor `src/` of it). It is a **projection and outbox**: StableNew's repository and review evidence
stay the only authorities; republishing rebuilds all but unanswered decisions, files from the phone and
Immich uploads still owed. Its side effects: Immich upload after a Keep and [push](PHONE_NOTIFICATIONS.md) (RG-100 invariant 5). It
never compiles, admits or decides anything and has no job, lifecycle, review-evidence or file-path concept.

| Module | Owns |
|---|---|
| `contract.py` | Strict validation against the one schema file (whole-string patterns, time-zoned timestamps) |
| `store.py` | SQLite (WAL, `synchronous=FULL`): items, the decision outbox, offers, devices, retention |
| `media.py` | Content-addressed cache; a stored file is always complete and digest-verified |
| `deferred.py` | RG-160: waiting requests, cancel, the PC's last-seen time and the choice catalog |
| `upload_queue.py` | What Immich is still owed and the receipts for the PC, in the same SQLite file |
| `timing_store.py`, `timing_routes.py` | Image open times, in a SQLite file of their own (section 11) |
| `uploader.py`, `immich.py` | The upload worker (own thread) and the only calls made to Immich |
| `upload_{routes,store,check}.py` | Files a phone sends to the PC (section 66) |
| `phone_app.py` | Phone web app and API, loopback `:8443`, published by `tailscale serve` |
| `sync_app.py` | PC-facing API, one LAN address `:9443`, TLS, bearer sync secret |
| `config.py`, `server.py`, `__main__.py` | Settings and listener rules, the two servers, the admin CLI |
| `static_files.py` | The closed table of page files and their version, read once at start |
| `static/` | Bundled front end as native ES modules, no build step; no CDN, no inline script or style |

A staging gateway tries each merge before production (PHONE-CORE PS-1): its `environment_label` shows in the phone
header, only the operator tools hold its settings, StableNew never syncs to it
([runbook](../../runbooks/review_gateway.md#staging-gateway-and-promotion)).

**The page's files** (PHONE-CORE PC-1a/1b; design `docs/work_packages/PHONE-CORE_installable_offline_phone_app.md`):

- `static/core/` holds what every screen shares (start-up, DOM, API, router, store, outbox, session, wording, slots, bus).
  `static/features/<id>/` holds one screen or feature, entered through its `feature.js` (`id`, `order`, `routes`,
  `start(core)`). `index.html` loads one module, `core/main.js`, which imports every feature named in
  `<meta name="rg-features">` before the first screen; every import is relative.
- A feature imports only `core/` and its own directory; the core imports no feature. Features meet through named slots
  (`core/slots.js`: render, ask, claim, in feature `order`), notifications (`core/bus.js`, no return values) and the
  route table (`core/router.js`); a new slot or topic is a core change. Shared state goes through functions
  (`core/store.js`, `core/router.js`, `core/session.js`).
- Caps: 300 lines a core file, 400 a feature file (`test_static_rules.py`); an exception listed there may only shrink.
- `static/` is read once at start; only `.js`, `.css`, `.png`, `.svg` and `.webmanifest` are published. The version is 12
  hex digits of a SHA-256 over their paths and digests, the `index.html` template, `sw.js` and the manifest.
- `GET /` is `index.html` with that version, the feature names and each feature's `<id>.css` in feature `order`
  (`no-cache`). `GET /s/<version>/<path>` answers from the table only, `public, max-age=31536000, immutable`; any other
  version or path is 404. `sw.js` and the manifest have one fixed address each, outside the table.
  `GET /s/<version>/files.json` lists each path's SHA-256 and, under `shell`, those of `/` and the manifest.
- `GET /api/session` also returns `static_version` and `commit` (the release's `source.json`, or `dev`). `install.sh`
  copies the whole `static/` tree.

**The installable app** (PHONE-CORE PW-1):

- `GET /manifest.webmanifest`: start URL, scope and id all `/`, standalone, portrait; icons in `static/icons/`.
- `GET /sw.js` (`no-cache`) is `static/sw.js` + `static/sw-media.js` behind one line `const VERSION = "<v>", COMMIT =
  "<sha12>";`, so every deploy changes its bytes. It needs no pairing.
- The worker stores the shell in `rg-shell-<v>` (every listed file, `/`, the manifest), each checked against its SHA-256
  before any is stored, plus phone renditions (below). It never answers or stores anything else (`/api/`,
  `/rating-media/`, originals, video). With no gateway the app opens and says it is offline.
- `core/sw-client.js` registers it through the one Trusted Types policy `rg-sw` (only `/sw.js`; CSP `trusted-types
  rg-sw`), asks for a new worker on return to view and every 30 minutes, and requests persistent storage.
- A new worker waits: "Update available · <commit>" with Reload (sends any held decision, lets it in, reloads). Ignored,
  the new version starts after the app is fully closed.
- **Settings** (`#/settings`, linked from the home and "could not reach" screens) shows version and commit and offers
  **Repair this app**: unregister the worker, delete `rg-shell-*` and `rg-media-*`, reload. Pairing cookie, unsent work
  and settings stay; without the gateway it asks first.

**Saved phone pictures** (PHONE-CORE PW-2; `static/sw-media.js`, page side `core/media-cache.js`):

- A picture shown from `/media/<library>/<sha256>/thumb` or `/preview` (no query) comes from cache `rg-media-1` when
  saved, else is fetched and saved; a triage or compare fetches the next 4 ahead. Opened by itself or from a script, it
  goes to the gateway.
- Saved only from a direct 200 image answer of this gateway, never an address ending `/original`. The worker's fetch
  bypasses the browser HTTP cache.
- IndexedDB `rg` (v1): `media` (one row per picture: `url`, `bytes`, `stored_at`, `used_at`, `ahead`) and `meta` (limits,
  decided items). A copy without a row is never shown.
- Limits: 14 days from saving, and the lesser of 1 GB and half the browser's quota (`localStorage` `rg.media.days` and
  `rg.media.cap`, in bytes, override; no screen sets them). An expired picture is never shown and is removed. Past the
  cap, decided items' pictures go first, then the longest unused, until under 90 %.
- A 401 from any API or rendition request deletes every saved picture, row and decided mark; no answer deletes nothing;
  unsent work and settings stay. A phone that never reaches the gateway again loses its pictures when the app opens after
  they expire (accepted, OD-6). **Settings** shows count, size and limits.
- The wipe misses renditions the browser HTTP cache took with no worker in control (at most their 7-day `max-age`).

## 2. Sync HTTP binding (v1)

The schema fixes payloads; this fixes how they travel. A change here must be agreed by both sides.

TLS with a self-signed certificate made at install; the PC pins it by SHA-256 over its DER bytes (64 lowercase hex)
before sending anything (no CA or host name check). A non-loopback `sync_host` without a certificate is refused at
startup: no plain-HTTP LAN mode. Every request carries `Authorization: Bearer <sync secret>` (401 otherwise). JSON bodies
are one schema payload, UTF-8, at most 64 KiB (256 KiB for the rating payloads of section 9). Errors: `{"error": "<code>"}`.

| Method and path | Body | Success |
|---|---|---|
| `GET /sync/v1/health` | - | `{"status":"ok","schema_version":...,"features":[...]}` (rule 13) |
| `POST /sync/v1/items` | `item_manifest` | `{"status":"ready"\|"incomplete"\|"purged","missing":[sha256,...]}` |
| `HEAD /sync/v1/media/{sha256}` | - | 200 stored, 404 not |
| `PUT /sync/v1/media/{sha256}` | raw bytes | 201 stored, 200 already stored |
| `GET /sync/v1/outbox?cursor=&limit=&wait=` | - | `outbox_page` (limit default 200, max 500); `wait` holds the first page (section 27) |
| `POST /sync/v1/acknowledgements` | `acknowledgement` | `{"status":"recorded"\|"already_acknowledged"}`; 404 `unknown_record` |
| `POST /sync/v1/pairing-offers` | `pairing_offer` | `{"status":"accepted"}`; 409 `offer_conflict`; 422 `offer_expired` |
| `POST /sync/v1/device-revocations` | `device_revocation` | `{"status":"revoked"\|"unknown_device"}` |
| `POST /sync/v1/item-sources` | `item_sources` | `{"labelled": n}` (section 3.4) |
| `POST /sync/v1/withdrawals` | `item_withdrawal` | `{"withdrawn": n}` (section 3.0) |
| `GET /sync/v1/immich-receipts?cursor=` | - | `immich_receipt_page` (section 5); 400 `invalid_cursor` |
| `PUT /sync/v1/pc-status` | `pc_status` | `{"status":"stored"}` (section 8). A PC treats 404 as "not offered yet". |
| `PUT /sync/v1/choice-catalog` | `choice_catalog` | `{"status":"stored"}` (section 10) |

Rating routes: section 9. Open-times route: section 11. `immich_receipt` has no place in `outbox_page`; it has its own
route (section 5).

Rules:

1. Manifest before media: a digest no manifest declares is 409 `unknown_media`. Upload exactly the `missing` digests.
   `purged` means the gateway is finished with the item.
2. `item.sha256` equals `media.original.sha256` (else 422 `item_digest_mismatch`), so the phone decides on the bytes the PC
   re-checks. Each upload must match the declared size and SHA-256 (`size_mismatch`, `digest_mismatch`).
3. An item reaches the phone once every variant its manifest declares is stored.
4. Pairing: `code_sha256 = sha256((code_salt + code).encode("utf-8"))`, `code_salt` as the hex string sent, `code`
   uppercased with spaces and hyphens removed. An offer lives at most 5 minutes from receipt, works once, defaults to 5
   attempts; a wrong code counts against every live offer; 20 failures in 10 minutes pause all pairing.
5. The outbox lists every unacknowledged record, oldest first; `next_cursor` is null on the last page. Start each cycle
   without a cursor and acknowledge each record.
6. A record the PC has never listed is withdrawn when the user re-decides. After listing, a new decision is a new record;
   apply in page order.
7. `enrolled_devices` lists all active devices on every page (a superset of "since the last acknowledgement"): upsert by
   `device_id`. With query `device_fields=last_seen_at` (PHONE-CORE PP-1) each device also carries `last_seen_at` (last
   authenticated request, to the hour; absent if never). Only a PC that asks gets the field (an older PC refuses an
   unknown one and with it the page; an older gateway ignores the query), so either side may update first.
8. Decision records never pair `delete` with `favorite` or `needs_fix`; the PC still checks.
9. Authenticated uploads are read to the end before they are answered. A wrong secret is refused at once, so a client
   sending a large body may see a reset instead of the 401: check `health` first.
10. Uploads that would leave under 1 GiB free are refused with 507 `storage_unavailable`, so decisions can still be
    written. Sending an already stored digest again also shows any item left waiting for it.
11. Decisions a phone made before it was revoked stay in the outbox. A revoked device is absent from `enrolled_devices`;
    the PC decides whether to refuse its records (`revoked_device`).
12. Action requests (RG-140) are outbox records of kind `action_request` in the same pages. They never become an item's
    decision and never change `latest_record_id`, an Immich upload or the decision state. Only a cancel or a Delete
    supersedes one (section 10). Their answer is the ordinary acknowledgement; its `receipt` may carry `choices`,
    `action_summary`, `job_ids` and `detail` (section 7).
13. `features` in the health reply lists the optional parts of v1 this gateway accepts. The PC sends an optional part only
    to a gateway that lists it (an older gateway's schema refuses the whole payload); a gateway from before the list has
    none and gets none. Today: `item_batch` (manifest `batch`, 3.1); `item_parent` (`parent`); `item_withdraw`
    (withdrawals route, 3.0); `item_source` (manifest `source` and item-sources route, 3.4); `item_input` (`input`,
    `input_missing`, 3.6); `deferred_actions` (choice catalog, 10); `item_info` (`info`, 3.7); `item_file_name` (3.7);
    `rework_settings` (receipt `settings`, summary `changes` and `settings_resolved`, catalog `actions`,
    `info.phone_settings`; 12); `control_requests` (control records, receipt `result`, `job_ids_truncated`);
    `catalog_sections` (13); `clip_refusals` (the three Continue clip `detail` codes, 7); `item_stage_group` (manifest
    `stage_group` and `stage_group` on item-sources, REVIEW-LANES); `outbox_wait` (outbox `wait`, 27). The generated list
    is in `docs/schemas/phone_contract/`.
14. Admin requests (LAUNCH-UPDATE-2) are outbox records of kind `admin_request` with no `target`, in the same pages. The
    PC leaves one unanswered while its update runs (it can take an hour to drain, then the app restarts), so it is listed
    again every cycle until acknowledged. Its receipt carries `update` (section 8).

## 3. Phone behavior

- Enrollment sets `rg_session` (`HttpOnly; Secure; SameSite=Lax`, so outside links arrive paired); only its SHA-256 is
  stored. Every request reads the device row: revocation applies at once, and 60 days unused means pairing again. Data
  and media routes need the `review` scope; action requests also need `queue` (D6, section 7).
- JSON APIs require `X-Review-Gateway: 1`. Every response carries a `default-src 'self'` CSP with trusted types (policy
  `rg-sw`); metadata is put on screen with `textContent` only. Originals are `private, no-store`; thumbnails and image
  renditions `private, max-age=604800, immutable`; other derivatives `private, max-age=3600`.
- Inbox grouped by named batch, else by run folder, with counts (3.1); a group's grid; triage with Keep, Favorite, Delete
  buttons and swipes (right, up, left) and six reason tags. A refused item counts as "to review" again.
- A decision is shown at once and kept on the phone until the gateway accepts it, resent with the same idempotency key.
  States: sending, waiting for PC, applied, refused (with the PC's reason). A decision the gateway will not take moves to
  a "not saved" list with Try again and Dismiss; never dropped silently. The unsent list is shared safely between tabs.
- Decision buttons and swipes stay off until the item has loaded; if it cannot load, the owner may retry or decide
  without seeing it. The phone prefetches the next 4 image renditions while triaging (saved with the worker, section 1).

### 3.0 What the PC publishes (PHONE-FAST)

- **Only authoritative outputs** (`src/app/review_gateway_sources.py`): finished images and clips from job output folders
  and any folder the owner made under Output. Not published: prepared video and driving-video sources, eval plan media,
  storyboard and continue-clip frames, temporary and hidden folders, the Photo Optimize workspace except an asset's
  results, conditioning or sequence folders in a run folder, an image under `movie_clips`, an image a video manifest lists
  as a frame or poster, a retained un-smoothed clip. While a job runs, an image that may be one of its frames waits.
- **Nothing blocks the rest.** A row whose file is gone is `missing` and looked at again after a day; a row that fails
  otherwise is set aside, longer each time (up to 10 minutes). A published item's ledger row is never overwritten.
- **Window.** The last 3 days, or back to when the publisher last caught up if older; never before the first window.
- **Rate.** Up to 8 items per cycle while idle; one per 30 s while a job runs, nothing transcoded. A completed job's new
  outputs publish at once even if the next job already runs.
- **Phone rendition.** Every image goes with a WebP (JPEG where WebP is unavailable) of at most 1080 px on the long side,
  never enlarged. Images published before this get one a few at a time while the PC is idle.
- **No PC paths** (invariant 3). A video original is a bit-exact copy of picture and sound without container, stream or
  chapter metadata (no re-encode); the mobile copy is made the same way. An image original keeps pixels and its prompt and
  settings text; embedded fields that are only a path are removed and a path inside longer text keeps its file name
  (`src/app/review_gateway_scrub.py`). PC files are never touched. A changed item is known to the gateway and Immich by
  the SHA-256 of the bytes sent; the PC maps a decision back to its file (`public_digest`). Media that cannot be cleaned
  is not sent. Items sent before this are not sent again and keep their metadata.
- **One-time withdrawal.** Frames, un-smoothed clips, working files and eval outputs (section 9) published before these
  rules are withdrawn once: the PC classifies its publish ledger and posts `item_withdrawal` to a gateway listing
  `item_withdraw`. The gateway purges them without recording a decision or touching Immich and leaves any item with a
  decision or a request the PC has not refused. No PC file changes.

### 3.1 Inbox grouped by batch

A packs × models batch (N5) writes many run folders but was queued as one thing; every N5 job records
`provenance.metadata.batch` (`batch_id`, `name`, `cell`).

- **PC.** For an image the publisher reads the job id embedded in the file and that job's immutable snapshot (read only;
  `job_batch_reader` in `src/app/review_gateway_publish.py`) and puts `batch` in the manifest: `batch_id`, `name` (≤120
  characters), `cell` (PromptPack name and checkpoint file name), paths reduced to their last part. A batch with no name
  (Video Workflow, retry batch) or one that cannot be read is left out: the item groups by run folder and is never held
  back. Only a gateway listing `item_batch` gets it (rule 13).
- **Gateway.** `item.batch_id` and `item.batch` are stored (older databases gain both columns on open). `GET /api/runs`
  lists one group per named batch (`run_id` `batch:<batch_id>`, `kind` `batch`, batch `name`) and one per run folder
  otherwise (`kind` `run`, null `name`), ordered by newest item. `GET /api/runs/batch:<batch_id>` lists that batch's items
  across run folders, and `name`. A batched item appears under its batch only; each item carries `batch` (null if none).
- **Phone.** A batch card shows the name and "Batch"; the info panel shows batch and cell.
- **Compatibility.** An older PC sends no `batch`, so items stay grouped by run folder; a newer PC sends nothing new to an
  older gateway; items published before both sides were updated keep their run folder groups.

### 3.2 Sent for rework, then compare (PHONE-FAST)

- **Rework** actions are those with one result to compare: Fix face, Fix hands, Fix both, Another model, Aspect ratio.
  More like this, Add words and Make video do not change the original.
- A queued rework (a `confirm`, or one-step `queue`, the PC has not refused and the phone has not cancelled) gives an
  undecided original the state `rework`: it counts as reviewed and can still be decided from the grid; a refusal returns
  it. The state is derived from the outbox and is not a decision.
- **PC.** Every admitted rework job is recorded with its original (`rework_jobs`). When an image of such a job is
  published, the lineage is kept (`rework_result`) and the manifest names `parent`, only to a gateway listing `item_parent`.
- **Gateway.** A result takes the original's batch, or its run folder group when the original has none (so a kept result
  goes to the original's Immich album).
- **Phone.** While the original is on the gateway and not deleted, the result shows beside it; tap one to see it alone,
  tap or swipe to flip, then **Keep original** or **Keep rework**: two ordinary decisions (keep one, delete (archive) the
  other). The kept one keeps its Favorite mark and tags.

### 3.3 Triage and status (PHONE-FAST)

- **One stream.** "Review all" goes through everything still to review across runs and batches: newest-activity group
  first, oldest first within it (`GET /api/runs/all`).
- **Undo.** The last decision (or a compare's pair) is held on the phone for 8 s and can be undone; the next decision,
  hiding or closing the page, or the time running out sends it. The gateway has no "undecide".
- **Run grid.** "Keep the rest" keeps what is left to review. "Delete this run" asks first, then deletes everything not
  kept; items sent for rework stay.
- **Status.** `GET /api/status` gives every review phone the PC's last reported queue (state, number queued, arrival time)
  and the cache size; a PC reports it only where live update is available. This is the one status route. PHONE-NAV (owner,
  2026-11-29): the phone shows one small muted line under the title on every screen (`#pc-line`, "PC last seen 2 min ago ·
  Queue: idle", amber past 3 minutes, cut short not wrapped), refreshed every 20 s; the header stays 3rem. Only a cache over
  its warning size is still a line on the home screen.

### 3.4 Review sections (PHONE-FAST)

Home lists one folder per source: Pipeline, Learning, Reprocess and rework, Movie clips, Test runs, Sent from the phone,
Other. The PC takes it from the top output folder and kind (a learning output stays under Learning; any other video is a
movie clip) and sends only the id (`source`, to a gateway listing `item_source`; `phone` needs `item_source_phone`, else
Other). A rework result takes its original's section. Earlier items are named once from the ledger (`item_sources`).

- `GET /api/sections?<id>=<stamp>` returns per non-empty section `total`, `unreviewed`, `new`. `new` counts arrivals since
  the stamp (the gateway's time when this phone last opened it); a never-opened section counts what is left to review.
  Stamps and the badge choice are kept on the phone.
- `GET /api/runs?source=<id>` lists a section's groups; `GET /api/runs/all:<id>` is its review stream.
- Evaluation sittings are not a section; they belong to the rating tab (RG-170).

### 3.5 Viewing (PHONE-FAST, phone page only)

- **Compare.** A rework and its original side by side, flip, or a before/after slider (original left of the divider); the
  choice is remembered. **Scroll.** Home, section and run lists return to where they were left.
- **Full resolution.** Double tap or pinch zooms in place and loads `original`; double tap fits; one tap does nothing
  (compares keep the viewer). Info opens as a sheet (PHONE-UX-11). Videos unchanged.

### 3.6 A desk reprocess beside its input (PHONE-FAST)

For an image whose job recorded an input image, the PC reads that path from the job's immutable NJR snapshot, hashes the
file and names the Output Library item with those bytes (`input`: ids only); several inputs are matched through the run's
stage manifests. If no library item can be named the manifest says `input_missing`. Earlier images are looked at once, a
few at a time while idle. The phone shows the same compare views with "Keep both" beside the two picks; unlike a phone
rework the result is not regrouped. A result whose input the gateway does not hold shows alone as "original not found".
Retention keeps an original while a result made from it is still to be judged.

### 3.7 More info (NAME-INFO)

Every item and each side of a compare has **More info**: stage path (`txt2img → ADetailer`, `img2img`, `clip (A14B) from
<source model>`, `storyboard take (...)`), short and full model or workflow name, prompt pack, prompt number and variant,
date and time, seed, batch name. The PC derives them at publish (`src/review/output_info.py`) from embedded metadata, the
run manifest and the job's immutable snapshot, all read only (a reprocess or clip job takes pack and prompt from its
input's job, at most four hops back). They travel as the manifest's optional `info`, a closed list of bounded fields with
paths reduced to their last part, only to a gateway listing `item_info`. Short names: `src/pipeline/output_naming.py`,
`config/output_model_names.json`. Without `info` an item shows what it has (model, batch, seed, date); items already on the
phone are not republished for it. Page code: `static/features/info/moreinfo.js`. A file named by the descriptive scheme
(NAME-INFO slice 2) also sends its name (only to a gateway listing `item_file_name`) and Immich uploads under it; no other
file name and no folder leaves the PC.

### 3.8 Pairing again from a QR code (PHONE-CORE PP-1)

- **PC.** The pairing dialog shows the code as text. Once **Phone app address** is entered (only `https://host[:port]`;
  nothing built in) it also draws a QR of `<address>/#/pair/<code>`, on screen only, gone when the code is used or expires,
  never saved or logged. Both pairing buttons show it. The address is kept in the PC's sync ledger and removed by **Forget**.
- **Phone.** `#/pair/<code>` fills the form and rewrites that history entry to `#/pair`; nothing pairs until **Pair this
  phone** is pressed. A paired phone can pair again this way or go back. Typing the code works as before.
- **The code** keeps every property of rule 4 (single use, 5 minutes, attempt limits) and travels in the URL fragment (no
  server, no `Referer`). Browser history may hold the scanned address; by then the code is used or dies within 5 minutes.
- **Device list.** The desktop shows **Last seen** per phone, to tell a lost pairing from the one in use and revoke it;
  "not reported" means the gateway has not said (older gateway, or a phone silent since pairing).

## 4. Retention (D4)

Hourly and by `review-gateway-admin purge`. An item is purged only when it has no unanswered record and its latest record
was answered: 48 hours after an applied discard, 14 days after anything else (including a refusal). A kept item is purged
only after Immich has it; nothing is purged while an upload is owed or failing (a kept item waits for Immich to be
configured and reachable). An undecided item is purged 30 days after it arrived (`undecided_days`, 0 for never), counted
again from any later action request, never while a request waits for the PC; the PC's file is untouched. An unanswered
action request keeps the item's media. **Retention pin (REVIEW-LANES LANES-B):** an item the PC's current `lanes` section
lists in a lane that is not done (read from every page; the system lane `done` pins nothing) is not purged, decided or
not; once it leaves the lane its clock counts from when a pass last saw it there. A cache over `cache_warn_gib` (20
default, 0 never) is only reported, to the phone and log. Purging removes cached media only (shared files stay while
another item needs them); the item row and records remain, so republishing does not bring it back. Abandoned partial
uploads and unreferenced files older than a day are swept.

## 5. Immich upload (D3)

**When.** A Keep (or Favorite) queues the upload in the same transaction as the decision; it leaves 60 s later so a
mis-tap can be taken back. It does **not** wait for the PC's acknowledgement (D3 requires uploads while the PC sleeps).
The record is still only a request (invariant 4), so:

- a later Delete, or a PC refusal, cancels an upload that has not happened; a refused Delete leaves the earlier Keep in force;
- an upload already made stays in Immich; the gateway never deletes, trashes or restores there (its key cannot), so
  removing such an asset is done in Immich;
- an unanswered Keep from a since-revoked phone waits until the PC answers it.

**What.** The original file (never a rendition), named `<run_id>_<first 8 of sha256>.<ext>`, dated with the item's
`created_at`, into an album named exactly `run_id` (found by name, else created; made again if deleted in Immich).
Favorite sets Immich's favorite flag; taking it back clears it only if the gateway set it.

**Never twice.** Before sending, the gateway asks Immich whether it has the bytes (`bulk-upload-check`, SHA-1) and sends
`x-immich-checksum` with the upload. A copy already there is reused and reported `duplicate`; one in Immich's trash is
`failed` (`immich_asset_trashed`) until restored there.

**Failures.** Review never waits for Immich (no database transaction is held while talking to it). Nothing is given up.

| What happened | Retry | Receipt |
|---|---|---|
| Immich unreachable | All uploads pause, 30 s doubling to 15 min; other items then go first | none |
| Key, permission, redirect or version below 2 (`immich_unauthorized`, `immich_forbidden`, `immich_redirected`, `immich_unsupported_version`) | The same pause; resumes once fixed | `failed` at once |
| Immich 429 or 5xx, or an upload cut off | That item, 30 s doubling to 15 min | `failed` from the fifth try |
| Immich refuses the item (`immich_rejected_<status>`, `immich_unsupported_media`, `immich_asset_trashed`, `immich_album_refused`) | That item, same backoff | `failed` at once |

**Receipts.** Each is the schema's `immich_receipt`, keyed by the decision record: `uploaded` (this gateway created the
asset), `duplicate` (already there, including a later record for the same item) or `failed` with `error_code`; a later
success replaces a failure. `GET /sync/v1/immich-receipts` answers `{"schema_version", "type": "immich_receipt_page",
"receipts": [...], "next_cursor"}`: up to 200 receipts added or replaced after `cursor`, oldest first; `next_cursor` is
the position after the page, null only when the page is empty. The cursor is opaque and names the database, so a rebuilt
gateway is read from the start. The PC keeps the last cursor, stores receipts only for items it published, and shows no
Immich state yet.

**Settings and key (S5).** `immich_url` (http or https; redirects not followed) and `immich_key_file` (default
`immich_api_key` beside the sync secret, mode 0600). Without both, keepers wait. The key is read for every upload (a new
key needs no restart); never logged, stored in the database, passed in the environment or sent to the PC. It needs exactly
`asset.upload`, `asset.update`, `album.read`, `album.create`, `albumAsset.create`; `review-gateway-admin immich-check`
compares and changes nothing. Over plain http the key crosses the LAN unencrypted; https needs a certificate the container
trusts.

**Going forward only.** Keeps recorded before this version was installed are not uploaded and their cached originals are
not purged.

**Lanes (REVIEW-LANES LANES-B, `lane_policy.py`).** The gateway applies the PC's published `review_lists` section and
decides nothing. A decision's `lane` is resolved as the PC resolves it: a lane the lists offer for the item's media (a
video original is a clip), else the default lane.

- **Upload hold (D2).** A Keep whose lane has `upload: "on_leave"` (Rework by default) is not uploaded while it is the
  decision in force: an owed upload is cancelled and nothing is sent. A later Keep into a lane with `upload: "now"` (or
  Mark done, lane `done`) queues it with the usual 60 s settle; Immich's copy check prevents a second asset. An asset
  already in Immich stays. New lists (a new revision) re-check every owed or held upload, so changing a lane's upload rule
  takes effect without a new decision. Without lists nothing is held.
- **Gallery album.** After the run album (and favorite) the asset is added to the decision's `lane.album` when its lane
  offers the `album` action: `{id}` resolved through the lists' album list (an id not listed means the run album only),
  `{name}` used as written; found by name, else created, remade if deleted. The receipt names it in `lane_album` (`album`
  stays the run album). A refusal is `failed` with `immich_album_refused` (or the call's own code) and `lane_album`,
  retried with the usual backoff; the retry finds the asset already uploaded. A later move out of Gallery removes nothing
  from Immich.

## 6. Tests

`tests/review_gateway_service/` (hermetic: ASGI test client, temporary directories) runs in the ordinary census; its
dependencies are exact pins in `requirements-dev.txt` that a test holds equal to the gateway's lock. Immich is a small fake
HTTP server on loopback (`fake_immich.py`) with request and reply shapes read from Immich's v2.0.0 and v3.4.2 sources; no
real Immich has been used.

Coverage by file: `test_static_serving.py` (page-file table, version, traversal refusal, session fields, `/sw.js`, manifest
and icons, Trusted Types); `test_open_timing.py` (open-times routes; the page's side `tests/phone_e2e/test_open_timing.py`,
the PC report `tests/tools/test_gate_report.py`); `test_outbox_wait.py` (section 27; PC reader
`tests/app/test_review_gateway_outbox_reader.py`, phone `tests/phone_e2e/test_answer_latency.py`); `test_static_rules.py`
(no markup sinks or inline handlers, every import resolves to an exported name, no module exports a changing binding, the
import boundary, a `feature.js` per feature, size caps).

**The phone page in a real browser** (PHONE-CORE PC-0, `tests/phone_e2e/`):

- Headless Chromium (Playwright), Pixel-class viewport, real touch, drives the page from `static/` served by the real phone
  app on loopback. The PC is played through the real sync API (publish PNG renditions, offer a pairing code, list the
  outbox, answer prepares and confirms, report `pc_status`, register a rating task).
- Journeys: pairing, the HttpOnly cookie and revocation; swipes, tags, Undo, Keep the rest, Delete this run; the
  REVIEW-LANES chip row, rescue, album picker, Keep reasons, batch select (`test_review_lanes_triage.py`, section 19);
  rework compare and stage pairs (`test_stage_pairs.py`, section 24); two-step Fix face with its summary as text; Not
  saved; a decision made while unreachable and a lost reply resent with the same key; To rate; the Update screen; the
  installable shell (`test_installable.py`: manifest and controlling worker, opening with no gateway, a new version offered
  then taken by Reload, a damaged download refused, only the shell ever stored, Repair, the Trusted Types limit).
  Headless Chromium gives no installability verdict, so that is checked on the phone.
- Journeys that send decisions assert what reached the gateway's outbox, not only the screen.
- Runs only with `STABLENEW_PHONE_E2E=1` and its own hash-pinned lock (`tests/phone_e2e/requirements-e2e.txt`), in CI job
  `phone-e2e`; `full-suite` waits for it and fails when it failed. A census test (`test_phone_e2e_contract.py`) keeps lock
  and wiring in step. Local commands: `tests/phone_e2e/conftest.py`.

## 7. Phone actions (RG-140 slices 1 and 2)

**What.** On an image, a phone with the `queue` grant can ask for one of eight actions:

- **Fix face**, **Fix hands**, **Fix both**: the executor's ADetailer face pass, hand pass or both on that exact image. The
  Review re-work compile writes the result under `Reprocess` and records the parent artifact.
- **More like this**: same prompt, checkpoint and settings, 4 new seeds (1 to 8 if asked). A single-stage txt2img image
  goes through the History variation compiler; any other image whose whole recipe can be re-run (multi-stage chain, N5
  batch member) is a Replay with only the seed changed (slice 2). A recipe that does not start with txt2img, used a source
  image or makes several images is refused (`recipe_not_variable`).
- **Another model** (slice 2): Review img2img re-work of that image through another checkpoint the PC lists; keeps the
  picture's own settings and size (below); the recorded VAE is dropped.
- **Aspect ratio** (slice 2): Review's canvas extension (outpaint) to one of seven ratios; every original pixel is kept,
  only new space is generated from the image's own prompt.
- **Add words** (slice 2): up to 200 characters appended to the recorded prompt, then the Review img2img re-work.
- **Make video** (slice 2): the desktop's Make Video hand-off with the recommended approved workflow (today Wan2.2
  I2V-A14B 4-step) at its default length; motion prompt is the owner's optional words, else the image's own prompt.
- **Continue clip** (V1-6, video items only): the desktop's *Continue a clip* from the clip's last generated frame, new
  seed. Optional words **replace only the clip's motion words** (with none recorded they follow the whole prompt; no words
  keeps the clip's own); the scene prompt stays. Negative prompt, helper LoRAs and length go with it
  (`docs/work_packages/CONT-1_continue_keeps_identity.md`; a Storyboard take's own values, not the first clip's); an asked
  length wins. The summary shows the whole prompt (long scene part shortened), `Carried from this clip: …` and any `Not
  carried: …` with reason. The PC looks only at jobs the file or run folder is named after (primary-key lookups, no history
  read); a completed one must have recorded this file or, for a copy, a same-named file of identical SHA-256 still on disk
  (`resolve_published_clip`). It queues one take in the clip's Storyboard (made when needed); preparing writes and queues
  nothing. A clip whose engine cannot make takes is offered as a Make Video of its last frame (same prompt rule and
  negative, nearest length, helpers where taken) and the summary says so. Frame retention does not stop it. Refusals:
  `clip_job_unfinished`, `clip_job_unknown` (run not in history), `clip_not_generated` (input, evaluation or hand-added
  file), `provenance_unverified` (job did not record it; a gateway without `clip_refusals` gets this for all). Never left
  waiting for an away PC; update the gateway before the phone offers it. **Motion-driven** (STORY-MIX-2): offered only when
  the prepare answer's `kind` has `motion` (an older PC refuses `kind`); the movement is `motion_asset` with
  `motion_sha256`, never a path; refusals are sentences in `receipt.settings.hint`; Queue on the warned summary is the
  opt-in; strength controls stay at tested defaults; Branch and Again keep kind, movement, window and length. Code:
  `src/app/site_phone_continue.py`, `phone_control/continue_motion.py`.

`rerun_clip` (N8) stays reserved and is refused (`invalid_record`); it will call V1's shared functions.

**What a re-work starts from** (owner, 2026-11-30: inherit the picture's settings, then tweak). Every img2img re-work
(Another model, Add words, the prompt editor's Rework mode, the desktop's Review re-work) runs with: (1) the picture's
actual pixel size from the file with EXIF orientation applied; (2) sampler, scheduler, steps, CFG and CLIP skip of the
latest stage that generated it (txt2img or img2img; a later ADetailer or upscale pass does not count); (3) over those,
whatever the phone changed; (4) the desktop's current img2img settings only for what the picture never recorded. Denoise
is always the desktop's or the phone's. A value that cannot be used is swapped, never refused, and the summary says so: a
checkpoint's sampling lock (Z-Image Turbo) replaces sampler, scheduler, steps and CFG; a sampler the backend does not list
gives way to the desktop's; a side over 4,096 px is scaled down keeping shape. Aspect ratio (and the desktop's mask and
outpaint edits) keeps the same sampling values at its canvas size. An operation the checkpoint's exact profile does not
offer (img2img on the two Z-Image profile files) is still refused.

**Picking a checkpoint or ratio (slice 2).** A prepare of `another_model` or `aspect_ratio` without `params.choice` is
answered `applied` with `receipt.choices` (up to 100 of `id`, `label`, `current`), no summary, cannot be confirmed; the
phone shows the list and prepares again with `params.choice`, and that receipt repeats the choices with `selected` so the
phone offers **Change**. A checkpoint id is a hash prefix of its name, never a path; labels are file names. `params.text`
(add words, video) is one line of plain text, checked on gateway and PC, only ever used as prompt text. The confirm
repeats neither: the PC confirms what the prepare it remembers chose.

**Queueing flag (owner decision 2026-11-26).** Per phone, on by default: "Allow queueing on phone" at pairing adds
`queue` (older phones got it by a migration). "Queueing on/off" changes it; the PC refuses a withdrawn phone's requests (`not_granted`), and the gateway gets the
change (section 8).

**Two steps.** Each step is one outbox record answered by an acknowledgement.

1. *Prepare* (`params.step = "prepare"`). The PC re-hashes the file and compiles what it would queue but admits nothing. It
   answers `applied` with `receipt.action_summary`: a title and up to 8 PC-written lines; the job count; `queue_position`
   (`next` for fixes, `last` otherwise); every N1 warning with its why and fix; `revision`, a fingerprint of everything
   shown plus the recipe, without job ids or seeds. Warning texts and subjects are reduced to the last part of any path.
   The phone shows this screen (S12).
2. *Confirm* (`step = "confirm"`, `prepared_record`, `summary_revision`). The PC compiles again and admits only if the
   fresh revision equals the shown one, then answers `applied` with `receipt.job_ids`; otherwise `refused`/`summary_changed`
   with the new summary, which then counts as a prepare the phone can confirm directly.

**Admission.** Through `admit_phone_records` (`src/app/site_phone_admission.py`, the derivation the hosted relay uses)
into `JobService.submit_njrs`; fixes through `submit_reprocess_njrs`. Job ids are deterministic from device and prepare
record, so a resent or repeated confirm never admits twice. Shown warnings are frozen in provenance as `accepted_warnings`
with `surface: phone`. Fixes are `JobPriority.HIGH` (after the current job, before NORMAL, never preempting); every other
action is NORMAL. Results come back through ordinary publishing.

**Refusals.**

| Code | When |
|---|---|
| `not_granted` | The phone has no `queue` grant. |
| `revoked_device` | The phone was revoked. |
| `unknown_item`, `digest_mismatch` | The item is not one the PC published, or its file changed. |
| `invalid_record` | An action reserved for a later slice; from a PC older than slice 2, any slice-2 action (the phone then asks for a PC update). |
| `prepare_required` | The confirm names a prepare that is unknown, from another phone, for another item or action, or older than 30 minutes. |
| `summary_changed` | The summary changed since the phone showed it. |
| `action_unavailable` | The action cannot be prepared. `receipt.detail` is a closed code: `adetailer_unavailable`, `detector_unavailable`, `model_family_refused`, `provenance_unverified`, `clip_job_unfinished`, `clip_job_unknown`, `clip_not_generated`, `recipe_not_variable`, `source_changed`, `not_an_image`, `compile_failed` and others; slice 2 adds `choice_unavailable` (PC no longer lists it), `no_change` (image already has that checkpoint or ratio), `prompt_required`, `size_unsupported` (canvas over 4,096 px), `video_unavailable` (no approved Make Video workflow). Compiler text never crosses. |
| `admission_refused` | The job could not be admitted (for example `app_shutting_down`). |

An unexpected compiler error is answered `compile_failed`, so it never stalls the records behind it.

**Limits (S4 as amended 2026-11-26).** No quota on phone work (same owner); only duplicate and malformed-input guards:
the gateway is unique per device and idempotency key (a reused key is 409 `idempotency_conflict`) and the PC ledger answers
a re-sent record with its first outcome, admitting once per prepare; one job per action, 1 to 8 seeds for "more like
this", 200 characters of words, 100 choices, JSON bodies at most 64 KiB; a technical bound of 1,000 *unanswered* action
requests per phone (`too_many_pending`) protects the outbox and next sync from a looping phone (answered ones never count).

**Phone API.**

| Route | Use |
|---|---|
| `POST /api/actions` | Body `{library_id, sha256, action, params, idempotency_key}`. Answers `{record_id, state}`, or 404 `unknown_item` or 422 `not_an_image`. |
| `GET /api/actions/{record_id}` | The phone's own request and the PC's answer (`state`, `reason_code`, `receipt`). |
| `GET /api/actions?library_id=&sha256=` | The phone's last 20 requests for one item. |

**Phone (slice 2).** The action row adds Another model, Aspect ratio, Add words and Make video (words required for Add
words, optional for the video; the two pickers first show the PC's list); on the review screen they sit on the Rework and
Make clip sheets (section 19). Everything is put on screen as text. The ledger's `action_prepares` gains `options` the
first time it is opened. The phone polls every 2 s while the summary sheet is open. **Store migration:** a database made
before RG-140 gains `outbox.kind` (existing rows `decision`) and `outbox.created_at` on first open.

## 8. Remote update and restart (LAUNCH-UPDATE-2)

**What.** A phone with the `admin` grant shows the PC's commit, `origin/main` and the queue, and can ask the PC to
fast-forward its live checkout to that `origin/main` commit and restart StableNew, through the LAUNCH-UPDATE-1 service
(preflight, wait for the running job, update, restart, roll back on a failed start). Design and decisions D1–D10:
[LAUNCH-UPDATE](../../work_packages/LAUNCH-UPDATE_remote_restart.md).

**Two switches (D2), both required.** (1) The `admin` grant, from **Pair for remote update** (confirmed; normal pairing
never includes it) or **Update on/off**. Revoking removes it. (2) **Allow remote update** in the desktop Update dialog, off by default; off, the PC answers
`remote_update_disabled`.

**Grant changes (PHONE-UPDATE-TOGGLE, 2026-12-21, amends D2; queueing: PHONE-QUEUE-TOGGLE-GATEWAY).** Phone review's
**Update on/off** and **Queueing on/off** change the PC's ledger, the authority, at once. The gateway gets
`device_grant` (`admin` or `queue`) on the sync side's `/sync/v1/device-grants`, keeps only a newer `seq` per phone and
grant, and never grants a revoked phone. Without `device_grants` (update) or `device_grant_queue` (queueing) the change
waits on the PC.

**Status (D3).** Each sync cycle the PC sends `pc_status` when it changed and at least every 60 s: `HEAD`, fetched
`origin/main`, commits ahead, when origin was last fetched, queue state (`idle`, `running`, `paused`) and waiting count,
the switch, whether an update is in progress, the last update's receipt. Commit ids and counts only, no paths or commit
text. The PC fetches origin at most every 15 minutes for it, on its own thread, never while an update uses Git, and again
right after any update attempt. The gateway keeps the latest and shows it only to admin phones.

**Request.** `{action: "update_and_restart", expected_sha, idempotency_key}` with the `origin/main` the phone showed. The
gateway refuses early:

| Code | When |
|---|---|
| 403 `not_granted` | No `admin` grant. |
| 401 `not_enrolled` | Not enrolled or revoked. |
| 422 `invalid_record` | Not 40 lowercase hex characters, another action, or another field. |
| 409 `status_changed` | Not the `origin/main` the PC last reported, or no status yet. |
| 409 `update_pending` | The PC has this phone's previous request and has not answered it. |
| 409 `idempotency_conflict` | The key was used for a different request. |

A request the PC has not listed yet is replaced by a newer one (`superseded`).

**On the PC.** The record applier checks the device against the PC's ledger (`revoked_device`, `not_granted`);
`src/app/live_update_remote.py` runs `LiveUpdateService.update(source="remote")` on a worker thread. A request first seen
over an hour after the tap is `request_expired`. Until the update has a receipt the record is not acknowledged; after the
restart the new app answers it from `last_result.json`.

**Receipt.** `receipt.update`: `status` (`applied`, `refused`, `already_current`), `reason_code`, `old_sha`, `new_sha`,
`target_sha`, `health`. Git and launcher text never cross (the desktop dialog still shows it). `health`: `confirmed` (app
reported in); `unconfirmed` (relaunched old app silent for 180 s; the phone says to check it); `exited` (a launch ended
early; a new app silent for 900 s is ended and rolled back). Refusal codes are LAUNCH-UPDATE's (`target_moved`,
`environment_drift`, `busy_timeout`, `rolled_back`, others in `update_reason`) plus `request_expired` and
`update_unavailable` (no update service on this PC).

**Phone API.**

| Route | Use |
|---|---|
| `GET /api/admin` | `{pc_status, received_at, now, requests}`: the PC's last status and the phone's last 5 update requests. |
| `POST /api/admin/updates` | Body `{action, expected_sha, idempotency_key}`. Answers `{record_id, state}`. |
| `GET /api/admin/updates/{record_id}` | One of the phone's own requests and the PC's answer. |

The inbox shows **Update the PC…** on an admin phone; the update screen asks for confirmation and polls every 5 s while a
request is pending or an update is in progress.

**Rollout.** Additive; `schema_version` unchanged. An older PC refuses an `admin_request` (`invalid_record`); an older
gateway answers 404 to `pc_status` (the PC sends nothing, asks again after 10 minutes) and refuses an offer with `admin`
(the desktop's code then does not work). Install the gateway first, then update the PC. SAFE-UPDATE's `not_github_signed`
and `github_unavailable` codes work the same way: an older gateway rejects a status or receipt carrying them.

## 9. Ratings: the "To rate" tab (RG-170)

[Design and decisions](../../work_packages/RG-170_phone_rating_tab.md).

**What.** **To rate**, above the review folders, lists every rating sitting and question with its
state (to rate, partly done, waiting for the PC, done, not accepted). Kinds: A/B pairs, scores per clip,
an ordering, a pick-one question. Answers are saved per item; **Submit** is final; the PC then writes the eval's own file
and sends back the reveal.

**Navigation hook** (`static/features/rating/rating.js`): `entry(unavailable)` returns the "To rate" button with
open-count badge; on a gateway without rating tasks it hides and calls `unavailable`. Hash routes
under `#/rate` belong to ratings. Evaluation runs appear only here.

**Register a sitting** on the PC:

```powershell
python -m tools.review_gateway_rating pairs <blind folder> --task-id <id> --title "<title>"
python -m tools.review_gateway_rating scores <blind folder> --task-id <id> --title "<title>" --pick "<value>=<label>" --pick "<value>=<label>"
python -m tools.review_gateway_rating choice --task-id <id> --title "<title>" --question "<question>" --option "<value>=<label>" --option "<value>=<label>" --recommended <value>
python -m tools.review_gateway_rating register <rating set.json> [--prepared [--order N]]
python -m tools.review_gateway_rating list
python -m tools.review_gateway_rating withdraw <id>
```

A registration is one `stablenew.rating-set.v1` file in `%LOCALAPPDATA%\StableNew\review-gateway\rating_tasks`
(`src/video/video_eval_rating_task.py`, `register_rating_task()` from code). The sync worker
(`src/app/review_gateway_ratings.py`) publishes it, re-sends every 10 minutes, withdraws it when the file is removed; it
encodes at most four clips per cycle, one while a job runs. `--prepared` sets open by themselves, in order, while fewer than three (daily ten aside) are open (`src/video/rating_prepared.py`). Sessions: [rating inbox](RATING_INBOX.md).

| Route | Use |
|---|---|
| `POST /sync/v1/rating-tasks` | `rating_task` to `{status, missing}`; 409 `task_conflict` when a used task id changes shape |
| `PUT`/`HEAD /sync/v1/rating-media/{sha256}` | rating clip and picture bytes, stored in `<media_dir>/rating/` |
| `GET /sync/v1/rating-submissions` | `rating_submission_page`: submitted, unanswered ratings |
| `POST /sync/v1/rating-acknowledgements`, `.../rating-outlook` | `rating_acknowledgement`: applied (with reveal tables) or refused; `rating_outlook`: why the list is empty |
| `GET /api/rating/tasks`, `GET /api/rating/tasks/{id}` | the phone's list and one task with its saved answers |
| `POST /api/rating/tasks/{id}/answers`, `.../submit` | save one item; submit all |
| `GET /rating-media/{id}/{sha256}` | a task's media, enrolled `review` phones only |

Rules:

1. Only ids, text and media leave the PC: no path, file name, case id or key file. Clips are re-encoded (H.264 CRF 18, max
   1280 px) and pictures re-saved with **all metadata dropped** (they would unblind
   the rating).
2. A submission is a request. The PC refuses it from an unpaired or revoked phone, rechecks every answer, and writes all or
   nothing: a different value already in the eval's file refuses it (`already_rated`) and the task reopens. The key file
   must give an arm for every clip of every item: registration refuses otherwise (such a set is not published) and a key
   that breaks later refuses the submission with nothing written.
3. Gateway retention: a finished task and media go 14 days after the PC answered, a withdrawn one after 48 hours; an
   unanswered submission is never purged.
4. A gateway lists `rating_tasks` in health; a PC sends nothing about ratings to one that does not. Deploy the gateway first.
5. Result adapters: `pairwise_csv`, `ratings_csv`, `ranking_csv`, `answer_file` write the eval's own files. `review_scores`
   (REVIEW-LANES, `src/review/review_scores.py`) writes a Rate-lane sitting as one review rating per item
   (`build_review_rating_record`: Overall is the rating, the worse of Face and Hands is anatomy, Composition and Prompt
   match are the other subscores, raw scores kept as `review_scores`). Its `result` names the Learning records file and an
   item index beside the registration (each item's SHA-256 and library id). A picture whose bytes changed refuses the
   submission (`clip_changed`); a second submission with other scores is `already_rated`.

**Where a set is.** `rating_submission_page` carries an optional `pending_total` (an older gateway sends none). The phone
says "saved on this phone only", "on its way" or "sent, the PC has it" (only once the PC's acknowledgement is `applied`;
the phone's rating reply carries `received`), and how many sets are on their way; the PC's phone window shows how many
sets wait at the gateway and when the last was applied.

**Daily ten** (`src/learning/daily_ten.py`): once a day the PC offers up to 10 unrated, never-offered pictures from the last 14 days as one scores
sitting with their prompts, in To Rate and the Learning tab's "Today's Ten"; none while the last is unanswered, a job runs or the
switch is off. Answers become ordinary review ratings; the first rating of an item stands, on phone or PC.
**Submitting part of a set:** with gateway feature `rating_partial` a scores set may be submitted with items left out, and
an item can be marked as rated on the PC (an older gateway wants every item answered).

**Eval outputs are not review items.** The publisher skips anything under `video_eval` and any output whose run manifest
names a job an eval's `run.json` lists; clips published earlier are withdrawn by the one-time withdrawal of 3.0 (run once
more for this rule).

## 10. Requests made while the PC is away (RG-160)

Built and tested hermetically only; not deployed. Design and owner answers: [RG-160](../../work_packages/RG-160_offline_phone_queue.md).

**What.** With the PC away, a phone with `queue` picks one of the eight actions of section 7 with the same choices and taps
**Queue when the PC is back**. One tap queues; no summary first; warnings are listed on the receipt afterwards (owner
decision 2026-11-27). A request never expires.

**Choice catalog.** `PUT /sync/v1/choice-catalog` (`$defs/choice_catalog`), only to a gateway listing `deferred_actions`,
when content changes, after a reconnect and every 10 minutes: checkpoints (hashed id, file name, warnings), warning texts,
aspect ratios, whether a Make Video workflow is approved and its name, when the model list was read. No paths; at most 60
KiB. A PC without a connected image backend repeats the last non-empty model list. The gateway shows it only to a `queue`
phone and decides nothing from it; without a catalog the phone behaves as before.

**When the phone offers it.** At once when the PC's last outbox request is older than 3 minutes or the gateway cannot be
reached; after 10 s without an answer to a prepare or confirm; when a prepare is refused only because Forge's lists are not
loaded. A confirm becomes a waiting request only if the PC never received it.

**On the PC.** Step `queue` of the same outbox record with the same grant, item and digest checks. The record id is the
admission receipt, so job ids are deterministic and a restart before the answer never admits twice. While a needed
detector list (fixes; ComfyUI has its own) or model list is not loaded, or the app is busy or closing, the record waits and is
asked again (it holds up no ready request). Otherwise it is compiled against what is true then,
admitted at section 7's priorities with warnings frozen as accepted on the phone, or refused with the same codes. The
outbox is read to its last page every cycle.

**Phone API.**

| Route | Use |
|---|---|
| `GET /api/status` | also `pc_seen_at`, `image_backend_ready` and this phone's `waiting` count |
| `GET /api/catalog` | the latest catalog and when it arrived |
| `GET /api/requests` | this phone's waiting requests, and those answered or cancelled in the last 7 days |
| `POST /api/actions/{record_id}/cancel` | `cancelled`, `cancel_sent` (the PC had it), `delivered` (a confirm the PC has is left alone), or the answer already given |

**Cancel and Delete.** A cancelled record leaves the outbox; if the PC had it and answers `applied` anyway, the gateway
records that and the row reads "Queued (too late to cancel)". Deleting an image cancels what waits for it; the phone warns
first, including when "Keep rework" would delete an original with a request waiting.

**Phone offline.** A page already open saves the request in the same local list as unsent decisions, in order, and sends
it with the same idempotency key; the catalog is kept on the phone. Opening the page with no connection is not covered. A
request refused `too_many_pending` moves to "not saved" so it does not hold up later decisions.

**Rollout.** Gateway first, then PC. The first catalog needs one session with Forge connected to list checkpoints. A
database gains `outbox.cancelled_at` and a `pc_note` table on open.

## 11. Image open times (PHONE-FAST gate)

Built and tested hermetically only; no time from a real phone yet. It measures the gate "median image open time on the
phone"; there is no figure from before PHONE-FAST.

**What is timed.** From an item becoming current in triage or compare to its `preview` rendition's `load` event, with the
byte source: `network`, `prefetch`, `cache` (seen before, or saved) or `unknown`. Through the service worker resource timing
shows no bytes moved, so the worker adds `Server-Timing` entry `rg-source`; an answer not through it is read from resource
timing. Not timed: videos, items without a rendition, the grid and full-resolution viewer, a failed load, a page hidden
while loading, a view left before its image loaded (figures lean slightly faster).

**What is sent.** `features/timing/` only watches (asked first on slot `item.view`, never claims it) and sends
`POST /api/timings` (same session, `review` scope and header): `{"idempotency_key": <16-128 of A-Za-z0-9_->, "samples":
[{"ms": 0-600000, "source": ..., "bytes": 0-104857600 or null}]}`, 1 to 100 samples, body at most 16 KiB; any other field
or value refuses the batch (422 `invalid_record`). Answer `{"state": "stored"|"duplicate"}`. A batch goes 45 s after the
first sample waiting, and on `pagehide` (`keepalive`). Offline it is dropped; a network or server error is retried once with
the same key. No outbox, nothing kept on the phone.

**What is stored.** `timing.sqlite3` in the data directory (not `gateway.sqlite3`), one row per view: receipt time, device
id, `ms`, `source`, `bytes`, batch key (a resent batch is stored once). No item id, path, prompt, address or device name.
Rows older than 30 days or beyond the newest 100,000 are removed (on insert and hourly).

**PC read.** `GET /sync/v1/open-timings?cursor=` behind the sync secret: `{"rows": [{"at", "ms", "source", "bytes"}],
"next_cursor": n|null}`, oldest first, 5,000 a page, no device ids; 400 `invalid_cursor`. Not in the sync schema; a PC
treats 404 as "not offered yet".

**Report.** `python -m tools.gate_report` (`--json`), read only, using this Windows user's gateway settings and no running
app: per local day and overall, views, median and p90 ms, cache-hit share (`cache` + `prefetch`, of views with a known
source), count per source, median rendition size.

## 12. Adjustable rework settings (PHONE-REWORK-KNOBS)

Built and tested hermetically only; not deployed, not tried on a phone, no adjusted job has run on the GPU.

**What.** The five rework actions (`fix_face`, `fix_hands`, `fix_both`, `another_model`, `aspect_ratio`) take changed
settings. The PC's table `src/app/review_gateway_settings.py` is the only authority: per action each setting's key, label,
kind, technical bounds, help, one static hint, and where the value goes in the stage config.

| Actions | Settings (bounds) |
|---|---|
| Another model, aspect ratio | Denoise (0.05–1), CFG (1–15), Steps (4–80), Sampler (Forge's list), Seed, Add to prompt (400 characters) |
| Fix face, fix hands | that pass's Denoise (0.05–1), CFG (1–15), Steps (4–80), Confidence (0.05–0.95) |
| Fix both | the four for the face and the four for the hands |

**Descriptors** (`$defs/action_settings`, `settings_version` 1). A prepare's `receipt.settings` carries them with this
image's current values, read from the job the PC would queue by the runner's own precedence (the picture's own, the
desktop's only where none was recorded, section 7), so they differ between images. The choice catalog carries the same list
without values (`actions`) for a request made while the PC is away. The phone draws kinds `number`, `integer`, `choice`,
`seed`, `text`, ignores any other kind or member, and sends only what differs, so a new control is a table entry. A choice
entry is `{id, label, warnings}`; a plain string is also accepted.

**This picture's values.** `action_summary.settings_resolved` gives per setting `{value, source}`: `recorded` is what the
picture's embedded metadata says (latest txt2img or img2img stage; an ADetailer pass from the latest ADetailer stage); else
what the PC will use, from the `desktop` settings or the backend `default`. The sheet shows "This picture N" for recorded
values only. The revision fingerprints them.

**Intent.** `params.settings`: `{key: value}`, optional, on `prepare` and `queue`; at most 40 keys, each text (≤4,000
characters), number or boolean. Only the reworks have settings: any other action answers `setting_unknown`. A `confirm`
takes none and reuses its prepare's from the PC's ledger.

**On the PC.** An unknown key refuses `setting_unknown`; a wrong type, a seed not `keep`, `random` or an integer, or a
sampler outside the live list refuses `setting_invalid`. A value outside bounds moves to the bound, noted `clamped`. Text
loses control characters, is cut at 400 characters and is only ever prompt text. The PC compiles the action as before, then
only for changed values compiles again with them as overrides of the Reprocess, ADetailer or outpaint compile and checks the
job runs with each; unchanged, the job is the one it always was. A waiting request naming a sampler stays unanswered until
the sampler list is loaded.

**File tags in phone words.** Added, tweak, motion and continuation words may not hold a `<lora:…>`, `<lyco:…>`,
`<embedding:…>` or `<hypernet:…>` tag, a bare `embedding:name`, or a `__wildcard__` containing `/`, `\`, `..`, a drive
letter or a control character: `setting_invalid`. Every LoRA and embedding in the PC's inventory is a plain file name
(checked 2026-11-28).

**Summary and provenance.** `action_summary.changes` lists up to 40 `{key, label, from, to, note}` shown as "Denoise 0.35 →
0.55" ("Add to prompt: + words" when `from` is empty; `note` `clamped`); the revision fingerprints the values. Provenance
records `phone_settings`, `phone_settings_version`, `phone_settings_changes`; Replay keeps them, each stage manifest repeats
them, More info and the compare view show the change line (`info.phone_settings`).

**Phone.** A collapsed **Adjust settings** section on the summary and offline sheets. Edited fields replace **Queue** with
**Check the changes**, so nothing is queued that a summary did not show. The phone keeps the values last used per action
and asks with them next time; **Reset to defaults** clears them; a refused setting offers to ask again without them.
Controls: `core/controls.js` (section 14), used by the `actions` and `queued` features.

**Rollout.** Additive; `schema_version` unchanged. The gateway lists `rework_settings`; the PC sends descriptors, `changes`,
`settings_resolved`, catalog `actions` and `info.phone_settings` only to one that does. Either order works; with an older
side the phone shows no settings.

## 13. Control layer contract (PHONE-CONTROL P0a)

Contract and PC/gateway plumbing; the controls' screens live in later sections. Hermetic tests; not deployed. Design:
[PHONE-CONTROL](../../work_packages/PHONE-CONTROL_phone_control_layer.md). The control list is generated from
`docs/schemas/phone_contract/` (see the top).

**Two request kinds.** `action_request` is about one library item. `control_request` is about opaque ids: `{control,
target, params}`, each control with a closed target (or `{}`) and its own `$defs/control_params_<control>`. Both use the
same outbox, `queue` grant, idempotency key, 1,000-unanswered bound, acknowledgement and read-back.

| Phone route | Use |
|---|---|
| `POST /api/controls` | Body `{control, target, params, idempotency_key}`; answers `{record_id, state}`; 404 `unknown_item` for an item target the gateway does not hold. |
| `GET /api/actions/{record_id}` | Also reads a control: `kind`, `control`, `action` (the control's name), `target`, `params`; `library_id` and `sha256` null unless the target is an item. Cancel is the same route as for actions. |
| `GET /api/catalog/{name}` | One catalog section with `received_at`; 404 when none published. `/api/catalog` (RG-160) is unchanged. |

**Steps.** `prepare`, `confirm`, `queue` mean what they mean for actions (7, 10), through the same code: one admission per
prepare, deterministic job ids, `admit_phone_records` into `JobService.submit_njrs`. `assist` takes `prepare` only;
`queue_op` takes `prepare` and `confirm` (its confirm may repeat `op`, which must match). A confirm must name the same
control and target as its prepare, else `prepare_required`. A control that queues no job (saving a recipe) is applied
instead of admitted: `job_count` 0, `queue_position` `none`, `receipt.result.<control>`.

**Action members** on `prepare` and `queue`: `settings`, `settings_version`, `recipe {id, revision}`, `variants {key,
values[2..4]}`, `assist {suggestion_id}`. `variants` is refused (`control_unavailable`) until the clip package; `recipe`
and `assist` are recorded as sent. **Reserved:** `rerun_clip` is accepted by the gateway and answered `action_unavailable` /
`control_unavailable`, as is any control whose package has not landed. Each control has its module in
`src/app/phone_control/` (`registry.py`).

**Validation.** `phone_control/validate.py` is the one check of a descriptor set (`descriptors.py`): unknown key
`setting_unknown`; wrong value or unlisted choice `setting_invalid`; a number outside bounds moved to the bound, noted
`clamped`; text made one line and cut at its field's length; for a phone that
drew an older set, removed keys are not applied and a key whose meaning changed is `settings_stale` (rework settings, still
`settings_version` 1, never hit the older-set cases yet).

**Summary and receipt.** `action_summary` serves both kinds (`action` may be a control name); `changes` lists up to 40. A
receipt's `settings` names its set by `action`. An answer whose receipt the gateway refuses is sent again with outcome and
reason alone. `job_count` may reach 10,000 (transport bound); above 200 the first line says "This queues N jobs." and
nothing refuses. `receipt.job_ids` lists at most 64, with `job_ids_truncated`. The revision also covers the control's target
and params, `recipe`, `assist`, `variants`.

**Provenance.** Jobs of a control, and of an action that changed a setting or named a recipe, suggestion or variants, record
`phone_control`: `{surface, kind, name, settings, settings_version, clamped, recipe?, assist?, variants? {key, index, of},
deferred}`; Replay keeps it; an untouched action records none. The `phone_settings` keys of section 12 stay beside it.

**Catalog sections.** `PUT /sync/v1/catalog-sections/{name}` (`$defs/catalog_section`; names `settings`, `engines`, `packs`,
`pack/<16 hex>[/<page>]`, `recipes`, `learning`, `queue`), at most 60 KiB, body checked against `section_body_<name>`;
`revision` is the SHA-256 of the canonical body. The gateway keeps the latest per name (a `pc_note` row, no migration; at
most 500) and decides nothing from it. Bodies are refused until their package defines them (`settings` was first: rework
sets without values, on change and every ten minutes). REVIEW-LANES adds `review_lists`, `lanes`, `lanes/<id>/<page>` (17).

**Rollout.** Additive; `schema_version` unchanged. Gateway first: a gateway without `catalog_sections` gets no section; one
without `control_requests` gets no `result`, `job_ids_truncated` or new detail code. An older phone page is unaffected.

## 14. Tabs, the settings form and what the control packages plug into (PHONE-CONTROL P0b)

Design: `docs/work_packages/PHONE-CONTROL_phone_control_layer.md`. Phone side only; tested in a headless phone browser.

**Tab bar** (`core/nav.js`): Review, Lanes, Create, Queue, More, as links; hidden on the item screen, in the viewer and
while pairing. Review and Lanes come from their features through slot `nav.tabs`; `setTabCount(id, n)` puts a count on a
tab (the Lanes total). PHONE-NAV (owner, 2026-11-29): Lanes has the tab next to Review; Rate is a **To rate** row under
More (`#/rate/...` unchanged, belongs to More; "Back" from its list returns to where it was opened). Create says "coming
soon"; Queue is section 15's and also has **Waiting for the PC** (`#/requests`) for a phone that may queue. More has **To
rate**, Recipes, for a phone paired for it **Update the PC…**, and Settings last. The home screen keeps its own buttons.
"Back" from a screen opened from a tab returns to that tab.

**Routes** (`core/router.js`): a pattern may hold words (`#/create/pack/:id`), the most particular wins, a route names its
`tab` (default `review`). A feature that registers `#/create`, `#/queue` or `#/more` replaces that screen and renders the
screen's slot itself.

**Slots:** `nav.tabs`, `create.cards`, `queue.rows`, `more.rows`, `form.tools` (`{target, descriptors, read, item,
action}`), `item.result` (`{item}`, under a compare). **Topics:** `catalog:changed` (name), `form:apply` (`{target, values,
note}`), `queue:changed` (from the Queue tab, section 15).

**Settings form** (`core/controls.js`, a control per kind in `core/fields.js`): kinds `number`, `integer`, `choice`, `seed`,
`text` (several lines above 400 characters), `toggle` ("As the image has it" when the PC gives no value). `group: "advanced"` goes under **More**; `unit` is
shown with the label; an unknown kind is left out. `form:apply` fills the matching form and marks what it filled. The form
returns `read()`, `version`; the phone does not yet send `settings_version`.

**Catalog sections** (`core/catalog.js`): `refreshSection(name)` reads `GET /api/catalog/{name}` at most once a minute, keeps
the document in `localStorage` (`rg.section.<name>`) and sends `catalog:changed` when its revision changes; 404 drops it; a
401 from any call drops all. `section(name)` reads the copy. The offline sheet takes a rework's settings from the `settings`
section when present, else from the choice catalog.

**Requests** (`core/outbox.js`, `core/ask.js`): an outbox entry with `control` posts to `/api/controls` with `{control,
target, params, idempotency_key}` and may name no item. `core/ask.js` holds what was in `features/actions/`: send with
resend, wait for the PC's answer, draw its summary (no job line when `queue_position` is `none`).


## 15. The Queue tab and `queue_op` (PHONE-CONTROL P8)

Design: `docs/work_packages/PHONE-CONTROL_phone_control_layer.md` (3.2 W9, 5.1, 5.3; Q8).

**The `queue` section** (`src/app/phone_control/sections_queue.py`, `$defs/section_body_queue`): `paused`, `held`
(`closing`, `gpu`, `backend`, `update` or empty), `running` (`stopping`, `started_at`, `stage`), the first 50 waiting
jobs in claim order with `queued_total`, and the last 20 finished or failed. A job has id, label, detail (stages and
checkpoint file name), phone-queued flag and, while waiting, priority. No path, no prompt text. Read every cycle
while a phone was active in the last ten minutes, else once a minute. A cancelled job still held is `stopping`.

**`queue_op`** (`queue_ops.py`; prepare and confirm only):

| `op` | `target` | What the PC calls |
|---|---|---|
| `cancel` (running) | `{job}` | `AppController.on_cancel_current_job` (top-bar Stop); prepare answers `result.queue_op.ask` |
| `cancel` (waiting) | `{job}` | `job_service_queue_batch.remove_queued_jobs`, which never touches a started job |
| `run_next` | `{job}` | `AppController.move_queue_job_to_front`: front of the job's own priority |
| `retry` (failed only) | `{job}` | a Replay, admitted through `admit_phone_records` into `JobService.submit_njrs` |
| `pause`, `resume` | `{}` | `AppController.on_pause_queue_v2`, `on_resume_queue_v2` |

Controller calls run on the GUI thread, withdrawn after 8 s (`app_busy`). A waiting job that
started before the confirm gets a new summary (`summary_changed`). Refusals: `choice_unavailable` (job not there), `no_change`, `operation_unsupported`,
`provenance_unverified`, `app_busy`, `app_shutting_down`. `run_next` keeps the job behind higher-priority work.

**The phone** (`static/features/queue/`, `#/queue`) reads every five seconds while open and shows waiting jobs
(`queue.rows`) 20 at a time. Cancelling the running job, or a warning, shows the PC's summary first. Nothing is
saved in the outbox.

**The Mac** (`mac_hold.py`, `worker_choice.py`). `mac_hold` is the job open on the Mac, with `mac_check` and
`mac_release` (asked first); Cancel offers both. A waiting one says why. While the PC's Mac route is on
(`worker_choice`), a pack run's check step offers **This PC** (default) or **The Mac** (`worker`), checked by the route
at each step; a refusal never queues for the PC.

**Rollout.** Gateway first, then restart the PC app; an older gateway refuses a newer PC's `queue` section.

## 16. Prompt editing from the phone (PHONE-CONTROL P2)

Design: `docs/work_packages/PHONE-CONTROL_phone_control_layer.md` (W2, Q1).

**Modes.** `params.settings.mode` is `regenerate` or `rework`; without it the PC takes the first the picture allows.
**Regenerate** compiles the recorded txt2img recipe through the History variation compiler with the same seed (the
recorded final seed when the recipe's was random); offered only for what that compiler can vary and History proves made
the file, else `recipe_not_variable`. **Rework** is Review's img2img of this exact picture with `prompt_mode` replace,
not put into compare.

**Settings.** `positive` (≤ 4,000 characters), `negative` (2,000), and per mode: regenerate `steps` (1-150), `cfg`
(0-30), `seed`; rework `denoise`, `cfg`, `steps`, `sampler`, `seed` with section 12's bounds. A prompt equal to the
recorded one (spacing aside) is no change; an edited one is made one line. An empty `positive` refuses
`prompt_required`; an empty `negative` leaves none; a negative the model does not take shows "set by this model". File
tags: section 12's rule. Settings on `prompt_tweak` and `more_like_this` are refused.

**Editor start.** A prepare's `receipt.settings` carries the recorded prompts (may be longer than a descriptor's
`default`) as extra descriptor members, no schema change: `mode.default`, `mode.choices`, `mode.help`, `positive.value`,
`negative.value`, `cut: true` when only the start fits, `negative.editable: false`. Drive and share paths are cut to
their last part; a prompt's `\(` escapes stay. The `settings` section has the same sets without values: `prompt_edit`
(Regenerate) and `prompt_edit_rework`.

**Summary and provenance.** `changes` shows the prompt diff by comma-separated terms and each changed setting. The job
records `phone_settings` and `phone_control` with mode and new prompts, replacing an earlier phone job's.

**Phone** (`features/prompt/`): **Edit prompt**, for a phone that may queue; "Check the changes" shows the summary and
only **Queue** admits. PC away: it opens from the `settings` section and the prompts last read for that picture (kept
for 30, dropped on revoke), or with empty boxes that keep the picture's own, and saves a `queue` step in the outbox.

## 17. Reasons, lanes and their sections (REVIEW-LANES LANES-A)

Contract and PC authority; the phone screens are sections 19, 24 and 25. What the gateway does with a lane (upload hold,
Gallery albums, retention pin) is in sections 4 and 5. Design:
[REVIEW-LANES](../../work_packages/REVIEW-LANES_triage_chips_and_lanes.md).

**Decision members** (`$defs/decision`, all optional): `reasons` (≤ 8 ids), `note` (≤ 200 characters), `lane`
`{id, action?, album? {id} | {name}}`, `lists_revision`, `pair` `{group, role}`. `POST /api/decisions` passes on only
those sent. The gateway checks shape only; `lane` with `delete` and `pair.role: superseded` with `keep` are 422
`invalid_record`, and the PC refuses both again.

**The PC** (`src/review/review_lists.py`) drops a reason that is unknown, retired or wrong for the media (and a Keep
reason on a Delete) and records it; a Delete reason on a Keep stays. An unknown, retired or wrong lane becomes the
default (Gallery). Older phones' `tags` are mapped (`needs_fix` on a Keep is the Rework lane). The disposition row gains
`review_reasons`, `review_reason_note` (control characters and paths removed), `review_lane` `{id, action, album}`,
`review_lists_revision`, `review_reasons_dropped`, `review_lane_dropped`, `review_album_dropped` and `review_pair`, only
when there is something to say. A move is another Keep. A repeated Delete of archived bytes appends a row when reasons,
note or pair role differ.

**Lane index** (`src/review/review_lanes.py`): `review_lane*` tables in the sync ledger file, replayed from the evidence
(the authority), never a queue. **Started**: a job was admitted from the item since it entered the lane, or a rating
sitting lists it. **Done**: a result of it was decided since (Rework, Make clip, Continue), Immich has it (Gallery, in
its named album), its sitting was submitted (Rate), or it was marked done.

**Sections** (only to a gateway listing `catalog_sections` and `review_lanes`): `review_lists` (merged defaults and
`%LOCALAPPDATA%\StableNew\Settings\review_lists.json`) and `lanes`: per lane `count` (waiting plus started), `waiting`,
`started`, `done_7d`, `pages`, first items, and `not_on_phone`; pages 2 to `pages` are `lanes/{id}/{page}` (a higher
page the gateway holds is stale). Items are `{library_id, sha256, media, state, since, action?, reasons?, album?}`.
Sections need the `queue` grant, so a review-only phone sees no lists.

**Rate these N (LANES-F).** `control: "lane_op"`, target `{lane, items: 1..50}`, `op: "rate_sitting"`
(`src/app/phone_control/lane_ops.py`); prepare and confirm, or a `queue` step. The PC re-hashes every item
(`source_changed`; `choice_unavailable` for one it did not publish), refuses a lane that does not offer `rate_sitting`
(`choice_unavailable`) and registers one RG-170 `scores` sitting (section 9) `lane-rate-<receipt id>` (Overall required;
Face, Hands, Composition and Prompt match optional; 1 to 5). `result.lane_op` is `{task_id, item_count}`. Nothing is
queued or changed; items show started, then done once submitted. `fix_all_summary` is reserved
(`operation_unsupported`).

**Stage groups (LANES-H).** A txt2img → ADetailer (→ upscale) job writes one image per stage per picture; those are one
group, the last stage the final (`src/review/stage_groups.py`). Phone view: section 24.

- **PC.** The manifest carries `stage_group` `{group, order, of, role, stage_path}` to a gateway listing
  `item_stage_group`. `group` is the first 16 hex of the SHA-256 of the job id and the chain's first image name, so each
  picture of a `batch_size` job is its own group and no id leaves the PC. The place comes from embedded metadata and the
  job's NJR snapshot, never the file name. A single-stage job, unmatched chain, or failed or stopped job makes no group.
  An earlier version waits while its job runs. Items published before are labelled once through `item-sources` (entries
  may carry `stage_group`); nothing is republished.
- **"Final only"** (Phone review → "Earlier stage versions"; default "Pair them with the final"): earlier versions are
  not published (ledger state `earlier_version`) and undecided ones already sent are withdrawn once through the
  withdrawals route (not a decision; decided ones stay). Turning it back publishes the held-back ones; withdrawn ones
  stay purged on the gateway.
- **Gateway.** Only `?groups=1` on `GET /api/runs`, `GET /api/runs/{run_id}` and `GET /api/sections` groups; section
  counts then count a group once, to review while any member is. An entry is the latest-stage member's item plus
  `group` `{id, kind: "stage", stage_path, of, members}` (every member present, in stage order, each with `state`,
  `decision`, `stage_group`); a one-member group is a plain item. An ungrouped result shown beside its original
  (`compare`) gets `group` `{kind: "parent", members: [original, result]}`. The stream lists an entry while any stage
  member is undecided or refused; the run list counts a group once (kept when any member is kept, deleted when all are)
  and its final is the cover. Without `groups=1` nothing changes.
- **Decisions.** One ordinary record per member with `pair` `{group, role}`; `superseded` (set aside) is a Delete only.
  The PC applies it as any Delete (archive move); `review_pair` gains `stage`, `order`, `of`, `stage_path` and, when
  another member's current decision is a Keep, `chosen` (its SHA-256). Send the Keep before the set-aside Deletes so
  `chosen` is filled.
- **Learning** (design section 7): a group decided together is one unit, kept when any member is kept, deleted only by
  Neither; a set-aside version is never a dislike (LEARN-JOIN, recommendation soft scores and the Operator site's native
  review skip it). `src/learning/stage_picks.py` counts which version was kept per stage path and ADetailer profile
  (read-only, no window yet).

**Rollout.** Additive; `schema_version` unchanged. Gateway first, then the PC; a gateway without `review_lanes` gets
neither section.

## 18. Clip lab (PHONE-CONTROL P4)

Design: [PHONE-CONTROL](../../work_packages/PHONE-CONTROL_phone_control_layer.md) W5, Q5, Q6.

**Engines section** (`engines`, `src/app/phone_control/sections_engines.py`): the Prompt-only motion engines of the
shared Make-mode table (`src/video/make_modes.py`) the phone can fill, recommended first: `{id, label, approved,
experimental, needs_show_experimental, recommended, attest: {version, text} | null, warnings, length: {min_s, max_s,
default_s, default_frames, fps, presets_s, presets_frames}, supports, motion_presets}`. Driving-video, end-image and
retired engines are not offered. A gateway without this definition answers 422; the PC retries and the phone keeps
today's screens.

**Settings** (shared keys, `settings_version` 1):

| Action | Keys | Compiled as |
|---|---|---|
| `make_video` | `workflow_id`, `duration_seconds`, `preset`, `motion`, `prompt`, `seed`, `smooth` | The desktop's Video Workflow Prompt-only form; equal values give its job (`tests/gui_v2/test_phone_clip_parity.py`). With no setting and no variant, the plain action. |
| `rerun_clip` | `preset`, `more_motion`, `less_motion`, `duration_seconds`, `motion`, `prompt`, `seed` (`keep` = the clip's own) | V1's re-run with tweaks on the clip's job; the new job names it as parent. |
| `continue_clip` | `prompt`, `negative`, `motion`, `frame`, `frame_s`, `duration_seconds` (section 34) | V1-6's continuation. No length = the source's; with one, the engine's nearest legal. Unsent words and helper LoRAs are the clip's (CONT-1). Never left waiting. |

A length outside the engine is clamped and marked. Smoothing is on unless turned off (section 28). A driving-video clip
re-run is offered only where the desktop would reuse the prepared driver, else `operation_unsupported`.

**Variants** (`make_video`, `rerun_clip`): one key, 2 to 4 values, compiled together with one seed (unless seed varies)
and one `submit_njrs` call; two that would run the same clip are `no_change`. Each job carries a `stablenew.batch.v1`
descriptor (`Clip variants: <what varies>`), so History sees one Video Workflow batch and the inbox one group (the
publisher reads a clip's batch from its run manifest). The varied value is the first recorded phone setting, shown in
More info and compare.

**LTX-2.5.** No tick: the licence is accepted once (`VIDEO_PIPELINE.md` 1.1.1) and `engines[].attest` is null; an older
page's `licence_attestation` is dropped. `attest_required` stays in the sync schema for an older PC; none is sent. The offline form never offers a "Show experimental" engine.

**Phone** (`static/features/clips/`): Create > **Clip lab**, the **Make video**, **Continue clip** and **Again with
changes** sheets, and variants compare (side by side or flip, Keep or Delete each, Keep all). Unchanged until the PC
publishes `engines`. PC away: Make video and Again with changes use the RG-160 waiting sheet. **Rate blind** on a
variants group is not built.

## 19. Triage chips, rescue and batch select on the phone (REVIEW-LANES LANES-C)

Design: [REVIEW-LANES](../../work_packages/REVIEW-LANES_triage_chips_and_lanes.md) §3.1–3.4, 3.6.

**When it shows.** Only with the PC's `review_lists` section (`queue` grant, gateway listing `review_lanes`, PC with
LANES-A). Without it: six reason tags above the choices; decisions carry `tags` only. The phone asks on Review home and
opening triage, at most once a minute, never waiting.

**The chip row.** After Keep, Delete or ★ the stream moves on and the row shows that item's chips: **two thin
full-width lines** under the picture (thumbnail, verdict, lane, the lane's button **Fix ▸** / **Make video ▸** /
**Continue ▸**, ×; then chips scrolling sideways). The band stays when empty, so the picture never moves and keeps three
quarters of the height under the header at 375 x 812 and 412 x 915 (owner rule; design 3.1a); in a compare it lies over
the bottom. One group at a time:

- after a Delete: a typed-reason line (≤ 200 characters; kept as `other` with its `note`), then the media's Delete
  reasons, several at once;
- after a Keep: the media's lanes, one at a time (none chosen: default Gallery); **Gallery ▾** opens the album picker;
  **Why? +** swaps in Keep reasons (**‹ Lanes** back);
- a hidden, retired or system entry (`done`) is not offered.

The row stays until the next decision, Undo, × or leaving Review; at run end, over the grid.

**Item actions are in their workflow** (owner rule), none under the picture. **Rework** opens the Rework sheet (Fix face,
Fix hands, Fix both, More like this, Another model, Aspect ratio, Add words, Edit prompt); **Make clip** one with Make
video; a clip's **Continue** one with Continue clip and Again with changes. The sheet shows the just-decided item; the
row's ▸ reopens it; a rescue only parks the item. Without lists the band is the six tags, then **Rework ▸** and **Make
clip ▸** (a clip: **Continue ▸**). Sheets render the `item.tools` slot with `place` (`rework`, `clip`, `continue`); a
compare or lane item renders it without one and keeps the whole row. Delete, Favorite and Keep are the bottom row, Undo
a thin strip under them.

**The held record.** While held for Undo, a chip or typed letter changes that record (`amendHeld`, `core/outbox.js`):
same idempotency key, nothing extra sent; the hold restarts, never beyond 30 s from the decision. Later it sends a new
held decision: the gateway replaces the first if the PC has not fetched it, else the PC applies a re-decision. Undo takes
back the decision and chips. Without a chip the decision is as before; chips add `reasons`, `note`, `lane`,
`lists_revision`.

**Rescue** (D3). A Delete reason with a rescue puts **✚ Fix hands instead?** (Fix face, Fix both for Face and Hands,
Rework on the desk, Continue for a clip's Wrong length) first. It turns the held Delete into a Keep in that lane with the
action preselected, keeps the Delete reasons and queues nothing.

**Albums.** The 5 this phone chose last, then the PC's, then **New album…** (1-80 characters, no `/`, `\` or control
characters; a name the PC lists is sent by id). **Run album only** clears it.

**Batch select.** A long press in a run grid starts select mode; taps add or remove; **Select all**, **Select
undecided**. **Delete ▾** / **Keep ▾** open the same chips (without lists, the old tags), then **Apply to N** (≤ 500): N
ordinary decisions in one Undo. Items sent for rework are left out; Keep leaves a favourite one. Keep the rest and Delete
this run are unchanged.

**For other packages:** slot `review.home`, bus topics `item:suggest`, `decision:held`, `decision:undone`, and
`core/lists.js`. **Known limit:** cached lists can outlive a PC rolled back past LANES-A, which refuses the new members;
the decision is refused and made again. **Staging:** `tools.review_gateway_stage seed` publishes default lists and album
"Staging album" to a gateway listing `catalog_sections` and `review_lanes`.

## 20. AI help on the phone (PHONE-CONTROL P7)

Design: [PHONE-CONTROL](../../work_packages/PHONE-CONTROL_phone_control_layer.md) 8 (W8), Q7.

**Ask**: `control: "assist"`, target `{item}`, prepare only, never saved for an away PC. `params`: `ask`
(`rework_advice`, **What next?**; `prompt_rewrite`, **Suggest**; `motion_ideas`, section 26; `phone_action`, **Say what
you want**; `slot_proposal`, section 21), `for` (the form's descriptor set, all that may be suggested, or `say`),
`settings` (changed values, edited prompts) and `text` (`rework_advice` and `phone_action` only: one plain line, 300
characters; a file tag is `setting_invalid`).

**On the PC** (`assist.py`): code makes a line per offered setting (label, bounds or choices, recorded and tried value; a
known prompt as "words to add at its end"); these, the prompts and owner's words make `rework_advice` (1 to 3 changes,
keys from those lines). No picture is sent; `ai_assist.submit` (single-flight) sends, yielding to generation.

**Say what you want** (`assist_say.py`): the PC lists the item's actions, less what its model cannot do, plus `none`; one
id is picked, else failure; `rework_advice` (`first_run`) may add settings it quotes (`asked_settings`), all in 300 s.
The answer adds `action`, `offered`, 0-3 `suggestions` and, if the second question fails, `unavailable`. Asking changes
nothing.

**The saved look** (SR200-9): `advice_findings` adds saved findings the owner may see, as unverified closed `(category,
region)` pairs, with no new look; hidden, refused, missing or clean looks, clips and unreadable records add nothing
(`action_summary.lines`: "Used what the AI saw: …(unverified)"). **What you keep** (`assist_kept.py`): ≤ 6 closed
sampler, steps and CFG lines about an image's model, from the last-built digest (memory only), on same-model forms.

Answers are **checked** against descriptors: unknown keys, disallowed or unchanged values and several numbers
("7 to 9") are dropped, out-of-bounds numbers clamped and marked, text kept to one plain line (a file tag drops it). A
rewrite suggests `positive` (and a changed `negative`).

**Timing.** An unanswered record is asked again each sync. Another AI request gets 90 s, the answer 300 s, then cancel.
The same ask within a minute repeats its suggestions, never a refusal.

**After a refusal** (never automatic; not `motion_ideas`): where the desktop would offer one and the gateway lists
`assist_retry`, `result.assist.retry` is `uncensored`. The press sends `params.retry`; the PC resends under a new id,
approval rechecked, no local fallback. A forgotten (15 min), changed or unapproved ask ends `retry_gone`: nothing sent.

**Answer**: `applied`, `job_count` 0, `queue_position` `none`, with `receipt.result.assist` (`control_result_assist`).
**Nothing is queued**. A failure is `action_unavailable` / `assist_unavailable` with `unavailable`: `not_set_up` (no
service, not installed or enabled, integrity or outbound attestation), `cannot_load` (memory), `generating` (a job runs,
or it yielded to one), `busy`, `timed_out`, `worker_away` (lost or silent; `timed_out` without `assist_ready`),
`no_answer` (malformed or unframeable), `refused` (by the model) or `nothing_usable`.

**AI readiness** is section `assist` (`{state, say?}`), built every 15 s for a gateway listing `assist_ready`; `say: true`
(the box) needs `assist_say`. `state`: `ready`, `working`, `checking`, `generating` (only the PC's own AI, which
yields), `pc_only` (worker away; the PC's AI answers, reading no pictures), `away` or `off`; buttons stay.

**The phone** (`features/assist/`): **What next? ✦** under each picture or clip settings form and **Suggest ✦** in the
prompt editor, none on the review screen. Answers draw under the form, never over a picture: each change, why, and
**Apply** (`form:apply`, `note: from_ai`, marked "suggested"; a one-item clip form sets all it has and names what it
cannot). Queueing records `assist: {suggestion_id}` in `phone_control` provenance. **Try with the uncensored model** sits
beside **Ask again**; wait and answer name it. PC away: nothing sent. **Say what you want ✦** (`features/say/`, workflow
sheets and **More info**) opens the picked action's form filled the same way (words-only: **Use my words**; nothing
suggested: says why); `none` lists what the phone can do.

**Keeping** (`core/aiask.js`): a line by the buttons gives the state or "PC away". Closing a sheet stops nothing: the
phone keeps each form and picture's last ask (20, 24 h, wiped with the pairing), shows an unseen answer on reopening and a
seen one behind **Last answer ▸**. **Clear**, **Stop waiting** and a read refusal forget it.

## 21. Running a pack from the phone (PHONE-CONTROL P3)

Design: [PHONE-CONTROL](../../work_packages/PHONE-CONTROL_phone_control_layer.md) W3, W4; Q2, Q3.

**Sections** (`sections_packs.py`; `$defs/section_body_packs`, `section_body_pack`): the Operator Site's JSON packs
(`SitePackCatalog`), ≤ 100. `packs` lists `{id, label, digest, row_count, pages, rows}` with rows `{index, label,
positive, has_negative, cut?}` (start of words); `pack/<id>` and `pack/<id>/<n>` hold full rows (`{index, positive,
negative, loras, embeddings, cut?}`; ≤ 200, numbered as `prompt_pack_rows`). Text is cut to fit (`truncated`), LoRAs and
embeddings counted never named, paths cut to the last part. `id` is 16 hex of the name's SHA-256, `digest` the file's.
Read once a minute, sent on change (all every ten minutes), so it works with the PC away.

**`run_pack`** (`run_pack.py`; prepare and confirm, or `queue` for an away PC). Target `{pack, digest}`; params `rows`,
`row_edits` (`{"<row>": {positive?, negative?}}`), `row_slots` (below) and `settings` (set `run_pack`, version 2):
`model`, `vae`, `sampler`, `scheduler` (the backend's lists), the Site's `NUMBERS` (sizes a multiple of 8), `loop_count`
(1 to 16), `adetailer`, `upscale`, global prompts (section 59). PMF-2 `pack_settings`: settings a family does not use are
hidden, kept, not sent.

`PhonePreviewHost.compile_pack` is the Site's compile (desktop settings, pack config, Preview) with the overrides,
stages, `row_override` / `matrix_override`; equal values give the Site's jobs. **The pack file is never written** (Q2),
nor the desktop's settings (Q3). Out-of-bounds numbers are clamped and marked. Refusals: `choice_unavailable`,
`source_changed`, `setting_unknown`, `setting_invalid` (over 4 new slots), `prompt_required`, `operation_unsupported`
(txt2img off), `size_unsupported` (over 250 jobs or 64 variations in a row), `app_busy`. The summary lists rows,
checkpoint, size, changes, slot values. Jobs are `promptpack` phone jobs admitted once (`admit_phone_records`) with
`phone_control` provenance.

**Variations for this run** (`pack_variations.py`; gateway feature `pack_variations`). `row_slots` is `[{row, name,
values}]`: all values of a pack slot, or of a new one whose `[[name]]` is in the row's words. A varied row compiles with
the pack's matrix plus these, limit set to the count, so none is cut. An unchanged row runs as before (no stored limit:
the desktop's max variants, default 1). All the pack's slots multiply a varied row, used or not, as on desktop.
`matrix_expansion` records `run_only` and `slots`. The first pack page carries `slots` (`{name, count, values, fixed?}`)
and `plain_variations`.

**Asking** (`pack_ask.py`): `assist`, `ask: slot_proposal`, `for: pack_row`, target `{pack, digest}`, params `row`,
`text?` and `settings.positive?`. A row using slots asks for more values (`slot_variety`), else a new slot
(`slot_proposal`). The desktop's judges decide, repair nothing; `result.assist.variations` is `[{name, values,
positive?, why?}]`. Nothing applies without a tap.

**Phone** (`static/features/create/`): Create lists packs; a pack has row ticks, **Edit words** (prompt, negative,
variations: chips, typed values or slots, or **Ask the AI for variations**), settings, job count (`2 rows × 6 variations
× 1 batch run = 12 jobs`), **Check with the PC**, summary, **Queue**. PC away: **Queue for later**. Edits last while the
app is open. Saving words or variations into the pack is not built.

**Rollout.** Gateway first, then the PC; an older one shows no variations.

## 22. Learning tests from the phone (PHONE-CONTROL P6)

Design: [PHONE-CONTROL](../../work_packages/PHONE-CONTROL_phone_control_layer.md) section 7, W7; Learning side:
`docs/Subsystems/Learning/LEARNING.md` section 3.21.

**Controls** (`src/app/phone_control/learning.py`; prepare and confirm, or a `queue` step):

| Control | Target | Params | What the PC does |
|---|---|---|---|
| `learning_experiment` | `{item}` | `variable` (`cfg_scale`, `steps`, `sampler`, `scheduler`), `values` (2 to 8), `images_per_value` (1 to 4) | **Test a setting** on the picture's recorded txt2img recipe, same seeds for every value |
| `learning_proposal` | `{proposal}` | none | a current `EvidenceProposalPlanner` proposal for the Learning baseline's checkpoint (catalog's Queue Selected) |

Both compile through `src/learning/phone_experiment.py` with the Model Evidence catalog's compiler
(`compile_qualification_state`) and use Learning's admission (`QualificationBatchService.admit_entry`,
`submit_experiment_jobs`) via the Learning tab's service; `admit_phone_records` derives identities and checks the receipt,
then hands records to that admission (`CompiledAction.submit`). Prepare freezes the test once (Build Preview) into the
Experiment Library; later prepares and confirm compile that draft, so summary and admission agree. The same test again
(picture, variable, values, pictures) is that draft; once queued it is `no_change`.

- A number is a Learning sweep (from, to, step, two decimals); uneven values are `setting_invalid`, out-of-bounds values
  are moved in and said so, tested lowest first. A choice must be in the PC's current list (`choice_unavailable`).
- The picture's job must be proven by History (`provenance_unverified`), looked up by the job id it carries. Any later
  stage can be picked: the test varies its txt2img stage, and the summary says which stages are not repeated
  (`learning_source.py`).
- A later job's picture (fix or rework) is followed back, in the output folder or discard archive, to the originating
  txt2img job; none found is `recipe_not_variable`.
- Seed, variation seed and sent settings (sampler, scheduler, steps, CFG, size) are those of the recorded result
  (`src/learning/phone_source.py`), not the queued record (a pack job queues seed -1).
- Every picture refusal carries plain words in `receipt.result.learning_experiment.why`.
- Pickers offer, of a job's stage versions, the kept one (else latest not deleted), kept first. A deleted picture is not
  offered (`unknown_item`).
- Model policy, baseline and frozen seed policy are Learning's checks: an untestable model is `compile_failed`; no Learning
  tab is `control_unavailable`.
- `receipt.result.<control>` is `{experiment}` (Experiment Library id; a refusal's is `{why}`).

**The `learning` section** (`section_body_learning`; built every two minutes, sent on change): `model` (baseline
checkpoint), `variables` with bounds or current choices (a name with a slash is left out), `limits`, ≤ 20 runnable
`proposals` (`{id, title, why, variable, values, job_count, images}`), the 20 most recent `experiments` (`state`,
derived `outcome`, `images`, `rated`, `phone`, `rate` = sitting task id), Learning's `objectives`. No path, no prompt text.

**Rating.** Building the section registers, once, an RG-170 `scores` sitting (`learn-<hash>`, section 9) per phone test
whose jobs have all ended: pictures shuffled, Overall 1 to 5, values only in the reveal key. Its adapter `learning_rating`
(`src/learning/learning_rating.py`) puts each score through `LearningController.record_rating`, so it is an ordinary
`learning_experiment_rating` read by the Learning tab, recommendations and LEARN-JOIN. All or nothing: a changed picture
is `clip_changed`, a different score on a rated one `already_rated`; same scores again write nothing. The reveal shows
each value's mean.

**Phone** (`static/features/learn/`): Create > **Learning tests** lists proposals (with why) and recent tests (state,
rated count, outcome, **Rate**); **Test a setting on a picture** picks one, and rework and prompt-editor settings offer
**Test a setting**. No row is added to the picture view (owner rule: controls never crowd the picture; differs from the
design). The builder (S8) offers Vary, From/To/Step or ticked names and Pictures per value, with counts; the PC's summary
precedes **Queue**. Gateway out of reach: **Wait for the PC** (`queue` step).

**Rollout.** Gateway first (page and schema), then restart the PC app; until then the Create card does not show.
`python -m tools.review_gateway_stage seed` publishes a sample `learning` section.

## 23. Recipes (PHONE-CONTROL P5)

Design: [PHONE-CONTROL](../../work_packages/PHONE-CONTROL_phone_control_layer.md) W6, section 6, Q4.

**One store.** A phone recipe is a generation profile. An **image recipe** is a Custom profile
(`GenerationProfileService.save_custom`, `profiles/custom/<id>/rNNNN.json`) bound to its picture's model, so the
desktop's model picker lists it. Base Generation values (sampler, scheduler, steps, CFG, size, VAE) are profile
settings; the rest (denoise, an ADetailer pass's values) are the revision's `phone_values`, an additive profile schema 1
key older readers ignore and desktop profiles never write. A **clip recipe** (engine, length, motion preset, motion
words, prompt, seed, smoothing) is `profiles/video/<id>/rNNNN.json` (`src/generation_profiles/video_recipes.py`),
immutable per revision; no desktop picker yet. A phone save never changes the desktop's selection. A saved motion prompt
(section 26) shares the shelf (`GenerationProfileService.video_recipes`: `list_latest`, `load`, `save`, `delete`): a clip
recipe for `make_video` (or `rerun_clip`) with `motion` and optional `preset`, its origin in `provenance` keys (`surface`
sets the section's `source`).

**`recipes` section** (`sections_recipes.py`, `$defs/section_body_recipes`): ≤ 200 newest first, `{id, revision, name,
kind: image|clip, target, applies, values, settings_version, updated_at, source: phone|desktop, model_label?}`. `values`
use the `target` form's keys; `applies` lists forms sharing them (Rework, Aspect ratio and Edit prompt's rework; each fix
alone; New pictures, Edit prompt and Run a pack; Make a clip and Again with changes; Continue clip). A desktop-saved
profile is target `txt2img`; `model_label` is the checkpoint name's last part. Rebuilt every 30 s, sent on change and on
the next cycle after `recipe_save` / `recipe_delete` (`SectionSource.due`).

**`recipe_save`** (target `{recipe: null}` new, `{recipe: id}` next revision; prepare, confirm or queue): `name` (1-60
plain-text characters, no `/` or `\`), `for` (a form), `values`, `settings_version`, optional `item` (picture or clip
whose settings are saved, `values` laid over). The picture is re-hashed (`source_changed`); recorded values come from its
metadata (never its seed), its checkpoint binds the recipe; a clip's engine, length, preset and motion words come from its
job. Values are checked against the PC's current set (`setting_unknown`, `setting_invalid`, clamped and said). An image recipe with no picture and no earlier revision is `operation_unsupported`; a
recipe keeps its form (`setting_invalid`) and model; a desktop profile may only be renamed. Same name for that form (and
model), any case or spacing, makes its next revision ("Updates “…”", title "Update recipe"), never a second; the same
name for another form is another recipe. Nothing is queued: confirm applies once per receipt id, answering
`result.recipe_save` `{recipe {id, revision}, name}`.

**`recipe_delete`** (`{recipe: id}`) removes a Custom profile or clip recipe (`result.recipe_delete` `{recipe,
deleted}`). Learning or Research profiles are `operation_unsupported`; a gone one `choice_unavailable`. What a recipe made
keeps its settings.

**Used on an action.** A form filled from a recipe sends `recipe {id, revision}` (section 13); the PC resolves it again;
the summary says "From recipe “…”.", that it changed since (sent revision's values used), or is gone; changed settings are
marked `from_recipe`. `phone_control` provenance records it.

**Phone** (`static/features/recipes/`): More › **Recipes** lists picture and clip recipes; each has **Rename** and
**Delete** (PC summary first). Under every settings form (`form.tools`) and the clip lab's three sheets, **Recipes (N) ▾**
lists that form's recipes (pictures: its model's); a tap fills, marks and names it in the request. **Save as recipe**
opens in place and sends the values at send time with the picture or clip; after a save or refusal the button opens a new
form (it closes the form only while unsent). After a save the phone rereads `recipes` every 2.5 s up to 40 s until it
lists the saved revision, and redraws every list on screen. No answer: it can wait for the PC (`queue`). Without the
`queue` grant none of it shows. `core/controls.js` passes `recipe` on `form:apply` and the form returns it (`recipe()`).

**Rollout.** Gateway first, then restart the PC app; Save as recipe waits until then. Staging seed publishes five sample
recipes.

## 24. Stage pairs on the phone (REVIEW-LANES LANES-I)

Design section 3.9. The phone asks every run, the stream and home counts with `?groups=1`, so a job's stage versions of
one picture are **one** stream item, grid tile (badge: version count) and count. Without `stage_group` (older PC or
"Final only"): plain items.

**The view.** A group opens in compare (side by side, flip or slider), final right, previous version left; with three or
four members a **member strip** (`txt2img`, `+ADetailer`) picks the left one, on the view-toggle line, which scrolls
sideways. Owner rule: pictures get ≥ 75% of the height under the header (375 × 812 and 412 × 915), so the status line is
thin and per-item actions open in a sheet from **⋯** on it, in both compare views. Bottom action row: **Neither**, **Keep
this** (left), **Keep both** (Keep all for three or four), **Keep final**, **★** (final as favourite). Swipe right = Keep
final, left = Neither, up = ★; in slider view a drag from the divider moves it; in flip a tap flips.

**The records.** One ordinary decision per member with `pair` `{group, role}`, Keeps first (so the PC names the kept
member on each set-aside Delete):

| Choice | Kept | Set aside / deleted |
|---|---|---|
| Keep final (swipe right), ★ | final, `chosen` (★: favourite) | others: Delete `superseded` |
| Keep this | left version, `chosen` | others: Delete `superseded` |
| Keep both / Keep all | every member, `both` | — |
| Neither (swipe left) | — | every member: Delete `neither` |

One Undo takes the whole group back. `core/groups.js` builds these records for compare, chip row, "Keep the rest" (Keep
final on each group; only members still to review), "Delete this run" and batch select (Keep: final in the chosen lane,
others set aside without it; Delete: every member with the reasons). Neither warns as a Delete does; setting aside does
not.

**Chips.** After a group decision they edit every member's held record: Delete reasons after Neither go on every member; a
lane and Keep reasons on every kept member; **Why not the other? +** puts Delete reasons on the set-aside versions. Rescue
after Neither (**✚ Fix hands instead?**) keeps the final in its lane, sets the others aside with the same reasons, moving
the Keep before them in the queue.

**A rework or desk reprocess pair** (PHONE-FAST d, k) also has **Neither** (both deleted); its records carry no `pair`,
so a pick stays an ordinary Keep and Delete. The seed adds two- and three-stage groups (run
`20260101_140000_stage_pairs`) for a gateway listing `item_stage_group`.

## 25. The Lanes view on the phone (REVIEW-LANES LANES-D)

Design: [REVIEW-LANES](../../work_packages/REVIEW-LANES_triage_chips_and_lanes.md) sections 3.5, 3.7, 3.8. Code:
`static/features/lanes/`, plus an `item:suggest` listener in `static/features/actions/`.

**When it shows.** Only with the `queue` grant and both the PC's `review_lists` and `lanes` sections. The phone asks for
`lanes` while Review home is drawn (at most every 20 s) and for later pages when a lane opens.

**Lanes screen** (`#/lanes`, own tab next to Review, with the lanes' total, Finished not counted, as tab count; Review home
has no lanes): per lane "N waiting · N started · N finished this week", and desk-only count (`not_on_phone`). **Finished**
is the system lane Mark done moves to.

**One lane** (`#/lanes/{id}`): **Waiting**, **Started**, folded **Finished this week (N)**. A row shows thumbnail, reasons
and the lane's action; a waiting row whose lane suggests a phone action has **Fix ▸** (Rework), **Make video ▸** (Make
clip) or **Continue clip ▸** (Continue), opening the existing sheet (RG-140 prepare, KNOBS Adjust, confirm) via
`item:suggest` with `open: true`. **Select** gives a selection with **Select all**, **Move to…**, **Mark done**, **Delete**,
up to 500.

- **Fix all N ▸** (Rework, ≤ 50): one `prepare` per waiting item (Fix face, hands or both, with its last settings), then
  **one** combined summary (job counts, changed settings, each warning once); **Queue N** sends N `confirm`s, each naming
  its prepared record and summary revision. A `summary_changed` one is not queued; its **Check ▸** asks alone. Items the PC
  cannot fix are listed with the reason; pickers are left to each item's sheet. Shared with Do ▾ > Fix face / hands / both
  (section 43).

**An item** (`#/lanes/{id}/{library_id}`): picture ≥ 75% of the screen below the header (owner rule; 375 x 812 and
412 x 915), then one row: the lane's action (opens its sheet), **Move to…**, **Mark done**, **Delete**. Other per-item
actions live in their sheets; Undo stays in its strip.

**Decisions.** A move is a Keep with the new lane; Mark done a Keep into `done`; Delete an ordinary Delete with chips and
`delete.warn`. Each keeps the item's reasons unless new ones were chosen, one `decideUndoably` call, so Undo takes back a
whole selection.

**Offline** (design 3.8). The phone remembers moves (`rg.lane-moves`) over the cached section: items show in the new lane,
counts follow, "N moves not yet sent" then "N moves waiting for the PC" until the PC's next `lanes` shows them (or 15
minutes). Undo forgets a move; a refused one is dropped.

**Not built:** a lane's own "Make clip all" or "Continue all"; desk-only items are counted, never listed. **Staging:** the
seed publishes nine lane images (`stage-lane-01` to `-09`, run `20260101_150000_stage_lanes`), also undecided review
items, and a `lanes` section (Rework 3 waiting, 1 started, 1 finished, 1 desk-only; Make clip 1, Rate 2, Later 1); with no
PC, Fix all and Rate these N wait.

## 26. Motion ideas in the clip sheets (MOTION-PROMPTS)

Design: [PHONE-CONTROL](../../work_packages/PHONE-CONTROL_phone_control_layer.md) section 8.1.

**One shared list** (`src/video/motion_prompt_ideas.py`, via `src/app/motion_prompts.py`) for the phone and the desktop's
**Motion ideas ▾**:

- **Saved**: P5 clip recipes holding motion words. A star saves one holding only `motion`, never twice.
- **From kept clips**: motion phrases of clips kept or rated 4-5, from the Learning evidence file and frozen NJR
  (`video_workflow.motion_intent.motion_phrase`); ranked by clips that worked, then `(worked + 1) / (tried + 2)`, then
  newest verdict; ≤ 30.
- **Suggested**: AI Assist kind `motion_ideas` (1-3 one-line phrases ≤ 300 characters for one reduced picture; needs the
  remote vision model), styled on saved then kept phrases (`AI_ASSIST.md` section 14).

**Section** `motion_prompts` (`section_body_motion_prompts`): `{can_save, saved: [{text, name, id, revision}] (≤ 50),
kept: [{text, kept, tried, rating?}] (≤ 30)}`, ≤ 60 KiB, every 60 s, published by the `assist` handler. `can_save` false
without P5's store.

**The AI ask** is section 20's `assist` with `ask: motion_ideas`, `for` `make_video`, `rerun_clip`, `continue_clip` or
`branch_take`; the PC reads the picture, a clip's last frame or a take's start frame, and the prompt. Answer, recheck and
refusals are section 20's; each suggestion `{values: {motion}, label, why}`.

**Phone** (`static/features/motion/`): **Motion ideas ▸** and **☆** under clip forms and Branch take's words box (no ☆ on
Continue or Branch take). The list (Saved, Suggested, From kept clips) opens in the sheet; picking fills words and asks
nothing; opens on Suggested while an answer is unseen. ☆ is P5's `recipe_save` (`target {recipe: null}`, `for:
make_video`, `values {motion}`, named by the words cut near 60 characters) after the PC's summary. An older PC publishes no
section and answers `operation_unsupported`; one without P5 refuses ☆ (`control_unavailable`).

## 27. Fast answers (PHONE-LATENCY)

**Outbox read held.** `GET /sync/v1/outbox?wait=<seconds>` (≤ 25; gateway listing `outbox_wait`) holds the first page
until a pending record the PC has not read is there, then answers the ordinary page. A read-but-unanswered record (an
RG-160 request waiting for the image backend, an update under way) does not end the wait, so no busy loop; it is on every
page. Later pages never wait; at most four reads are held, one more is answered at once. Same route and secret; the
gateway never connects to the PC. Code: `wakeups.py` (generation-numbered signal after each commit; a reader takes the
number before looking, so nothing is missed), `store.outbox_undelivered`, `sync_app.outbox`.

**Answer read held.** `GET /api/actions/{record_id}?wait=<seconds>` (≤ 20) holds a pending request's read until answered
or cancelled; at most 32 held. An older gateway ignores `wait`; the phone (`core/ask.js`) then asks again a second later.
A held read that returns is followed at once.

**A reader of its own on the PC.** `ReviewGatewaySync.start` runs a second worker, "Review gateway outbox"
(`read_outbox`), that settles owed acknowledgements and reads, applies and answers the outbox; the sync worker then reads
no records. One lock (`_apply_lock`) keeps a single worker applying, in page order, once, through `RecordApplier`. Against
`outbox_wait` the read asks 25 s (5 s while a record waits for the PC) and the next follows at once; an empty reply within
a second did not wait, so the next read is a second later. Against an older gateway it polls every 5 s, every second for a
minute after an answered phone action. A stop cuts a held read (`PinnedHttpsTransport.abort`). The full cycle reads the
outbox only when no reader runs (hermetic tests' `run_cycle`). Either side may deploy first.

**Logging.** One PC log line per answered phone request: kind, step, outcome, how long after reaching the gateway it was
read (`created_at`, so includes clock difference) and how long the answer took; no id, name, path or prompt. A refused
answer's line ends `reason=<code>, detail=<code>` (`REASON_CODES`, `DETAILS` else `none`; else `other`/`none`); every
refused record is logged, including unreadable-time ones (`(record, refused)`). `python -m tools.diagnostics.refusal_tally`
counts them (older lines `not_logged`).

## 28. Smoothing on by default (SMOOTH-DEFAULT)

Owner rule: RIFE smoothing is on by default for every clip and derived clip.

- **Make a clip.** *Smooth playback* is ticked on open. Only an unticked box is sent (`smooth: false`); a missing
  `smooth` means on (sheet, clip set, recipe, older page). The job records the value.
- **Continue clip and `gateway_make_video`** (Storyboard takes) always smooth; **Again with changes** keeps what the clip
  recorded.
- **Without RIFE** the job runs with *This clip will not be smoothed* (`VIDEO_PIPELINE.md`).

## 29. Answered requests are not waiting (PHONE-STUCK)

An answered request stays listed 7 days or until dismissed (section 10), so it is set apart:

- The header reads **N waiting for PC**, otherwise **N answered**; the Queue tab's row follows.
- `#/requests` lists what waits first, then **Answered by the PC (N)** (applied, refused or cancelled), the page's title
  when nothing waits.
- An applied request reads **The PC queued N job(s)**, or **Done on the PC** when it queues nothing.

Phone page only.

## 30. Every Rework picture opens the Rework sheet (REWORK-ACTIONS)

A picture moved to Rework with no action, or marked **on the desk**, must still reach its fixes. This replaces what section
25 says about Rework's **Fix ▸** and item screen; other lanes are as before.

**The phone.** In the Rework lane every picture has **Fix ▸** on its row (waiting or started) and **Rework ▸** on its
screen. Both open the triage's Rework sheet (the actions in section 19), the decision's own fix marked: still one row of
four choices under a picture of at least 75% of the screen. **Fix all N ▸** is unchanged.

**What a model cannot do.** A `lanes` item may carry `unavailable: {family, actions}`: the Rework actions the PC would
refuse for the picture's recorded model (`unavailable_rework`, `src/review/correction_advice.py`, the compile's verdicts).
The sheet shows them **disabled**, never hidden, with a line such as *Greyed: Z-Image can't rework an existing picture
yet.* Z-Image Turbo FP8 greys Fix face, Fix hands, Fix both, Aspect ratio and Add words; More like this, Another model and
Edit prompt (Regenerate only) stay.

**Deployment.** Either first. The member goes only to a gateway listing `lane_item_unavailable` (an older schema would
refuse the section); greying needs the updated PC. **Limits:** the review screen's own Rework sheet (before the picture is
listed in a lane) greys nothing and answers *Not possible* with the PC's reason; a picture recording no model greys
nothing. The staging seed marks the second Rework fixture as Z-Image.

## 31. Learned: Learning's cards and "What changed" on the phone (LEARN-LOOP LOOP-3)

The phone shows the desktop's Suggestions and What changed panes (`docs/Subsystems/Learning/LEARNING.md` 3.23) over the
same `LearningLoop`; it derives and ranks nothing.

**The phone.** Once published, Review home and More carry **Learned · N to look at** (or **what changed**); `#/learned`
lists three cards and **More (N)**, then **What changed**. A card says what would change, why, the evidence count and
whether from controlled ratings or only observed (limit under **How sure is this?**). No picture view changes.

| Card | Phone actions |
|---|---|
| make a recipe the default (controlled evidence only) | **Accept** (summary, Confirm), **Not now**, **Never** (confirmed) |
| test a setting (observed) | **Test it**, **Not now**, **Never** |
| prompt note | **Noted**, **Not now**, **Never** |
| finish or close an experiment | **Not now**, **Never**; rating and closing stay on the PC |

Observed evidence never offers a default (OD-L1). **Undo** under What changed is confirmed. A journal entry's keep rate
reads "not enough yet" until 30 decided pictures are on each side.

**Test it** is P6 (`learning_experiment`); the gateway finds pictures by model however old (`/api/test-pictures`,
`by_model.py`), kept first; a model with none is not offered. **Test a setting** lists recent ones; an older gateway walks
the newest groups. The PC refuses another model's picture or over 16. Nothing is queued until **Queue**; the queued test is
the card's decision and the card shows the date. A model-level card leaves the variable to the owner.

**Wire** (additive). Gateway feature `learning_loop`; only such a gateway gets section `learned`. Control `learned`,
target `{proposal}`, `act` `accept`, `not_now`, `never` (each with the card's `revision`) or `undo` (with the entry's
`decision`); Accept, Never and Undo are prepare then confirm, Not now and Noted one `queue` step; no job is queued.
`learning_experiment` takes an optional `card: {id, revision}`. A refusal carries the PC's words in
`receipt.result.<control>.why`.

**Stale and repeated.** A card's revision covers its claim and the favourite it would replace: if either changed, the PC
refuses, says so and republishes next cycle. Every decision row records the receipt id, so a repeat after a restart is
answered "Already done" and writes nothing. A favourite the phone changes is announced to the desktop's model picker.

**The gateway** stores the section and holds requests; it has no queue and no Learning code (RG-100 invariant 6). Either
side may deploy first. The staging seed publishes three sample cards and one change (`learned_fixture`); an act there waits
(no PC). **Limits:** the section is re-derived when the evidence file, an experiment file or a favourite changes, checked
once a minute and after a phone act, so a desktop change reaches the phone within about a minute.

## 32. A lane without a decision (LANE-FREE)

CLIP-REVIEW OD-C9: a lane can be chosen for any image or clip, decided or not. The lane chips under a picture are that
picture's.

**One authority.** No new store. A lane without a decision is verdict `hold` on the ordinary decision record, with a
`lane` and nothing that judges the item (no favourite, tags, reasons, note, pair or clip ratings: `invalid_record` at
gateway 422 and PC). The PC writes one disposition row `review_disposition: hold` with the lane. It is not a Keep or
Delete: no Immich upload, no Learning signal, no rating, file untouched. A later Keep, Delete or Favourite supersedes it.
The lane index records it as held; a held item stays *waiting* (or *started* once a job runs from it) until decided.

| Item | Choosing a lane sends | Effect |
|---|---|---|
| not decided | `hold` | In the lane, not decided; leaves the to-review stream; the screen stays on it |
| held | `hold` | Moves |
| kept or favourite | `keep` again, same favourite, reasons, note, tags and pair | Moves; verdict unchanged |
| deleted | nothing | "Deleted: Keep it to give it a lane" |

- A `hold` on a decided item is refused `already_decided` (gateway 409; the PC checks its own evidence).
- Keep or Favourite leaves an item in its lane. In Rework the Immich upload waits until it leaves; Gallery sends it now.
- A Favourite stays one when moved (`lanes` says `favorite: true`, only to a gateway listing `lane_hold`).
- Delete takes it out of its lane. Each lane tap is its own record, so Undo takes back the last.

**The phone** (only while the lists say `lane_hold`). Triage: the first thin line under the picture is the lanes of the item
on screen, its tools button (such as Fix ▸) first; the second is the decision before it (thumbnail, where it went,
reasons, rescue, ×); picture size unchanged. A held item says "In *lane* · not decided"; run grids mark and count it ("N in
lanes") and leave it out of **Delete this run**; batch Keep leaves lanes. Lanes view: a held item shows its lane's action,
Delete, Favourite, Keep (no Mark done) and lane chips. **Lane ▾** on compare (result or group final) and per clip variant.
A stage group takes the lane for its final and is not to review while the final is held; once the final is decided, the
others are to review again.

**Desktop.** The Lanes list says "not decided"; moving keeps a held item undecided unless a decision has since arrived.
Prompt ideas and decision rates do not count a hold as a verdict.

**Gateway.** A held item is not to review, is counted `held` in a run (only above zero), queues no upload and ages on the
undecided retention clock (0: kept for ever).

**Wire** (additive): `verdict: "hold"`, reason code `already_decided`, `review_lists.lane_hold: true`, lane item `held` and
`favorite`. The PC sends these only to a gateway with health feature `lane_hold`, and the phone shows free chips only then.
Either side may deploy first.

**Limits.** After the Undo window a held item cannot return to the to-review stream (move or decide it). A decided item's
pressed chip follows this phone's own record first, so a desktop move can show late. Desktop Review Undo after deciding a
held item clears its lane with the decision. The staging seed publishes `lane_hold` and two held items.

### The Deleted lane (DELETE-OWN-LANE, first half)

The PC lists the newest 60 deleted items (`DELETED_LANE_ITEMS`, gateway `DELETED_LIMIT`) in system lane `deleted`, newest
first, each with its reasons and `note`; never offered as a move target.

- **Screens.** The phone's lane opens in two groups, "No reason yet" first; the item on screen gets one-tap reasons and a
  short note (changeable later) and **Restore** (an ordinary Keep), also for several at once. An undecided picture in no
  lane shows the Delete reasons beside the lanes (one tap deletes with that reason, asking nothing). The PC Review tab has
  "Discard because" (one button per reason) and the Deleted lane, last in its lane filter, with the same two groups,
  Reasons…, Restore and Open file (archived copy); Restore puts the file back before recording, and an item decided
  differently meanwhile is left alone.
- **Wire** (additive): lane item `note`, sent like the lane only to a gateway listing `lane_item_note`; deploy it first
  (and the gateway before the PC app for the screens).
- **Notes.** A later Delete without `note` keeps the saved one; `""` clears it (sent only when a note that was there is
  cleared). Never in a log or notification.
- **Copies.** The PC sends one again from the archive a cycle, while no job runs. The gateway keeps it while the lane lists
  it and one day after no page does (`DELETED_GRACE`), outside runs, counts and rating tasks.
- **Limits.** Set-aside stage versions are not listed; items never sent are only counted; clip copies have no phone-sized
  version; an item deleted only on the PC can show as undecided once out of the newest 60.

## 33. Wan2.2 helper LoRAs in the clip sheets (PHONE-HELPERS)

The desktop's helper slots (`docs/work_packages/WAN-LORA_helper_slots.md`) on the phone.

**The phone.** **Make a clip** and **Again with changes** have **Helpers**: up to two of the PC's helpers, each a high and
low strength (Off, or the PC's min to max in steps of 0.1), starting at the helper's default; the second row appears once
the first is filled. A workflow taking none hides it. A variant batch carries the same helpers on every clip, so engine
variants offer them only when every chosen engine takes them (else *No helpers: not every chosen engine takes them.*).
**Again with changes** starts at the source clip's helpers: untouched sends nothing (PC keeps them), **None** removes;
for an older clip the row reads **As it was** and the summary names them. **Continue clip** keeps the source's helpers and
strengths (CONT-1) unless the phone chooses others (section 35); the summary names them, or why the engine cannot take
them. A choice the engine cannot run is refused, never dropped.

**Wire** (additive). Gateway feature `clip_helpers`; only such a gateway gets the `engines` section's per-engine `helpers`
and `helper_loras` (names, defaults, bounds, accepting workflows) and a clip's `info.helpers`. The choice is
`params.settings` `helper_1`, `helper_1_high`, `helper_1_low` and the same for `helper_2`; `helper_1: "none"` removes; no
helper key is as before; any helper key is the whole choice. The PC checks it with `resolve_helper_loras` and freezes the
record into the job through the usual compiler and queue. A refusal is `setting_invalid` with the validator's reason in the
set's `hint`. Either side may deploy first. **Limits:** the PC-away form (section 10) offers none and **More info** does
not list them; recipes hold them (section 35).

## 34. The Continue sheet edits all the prompts and picks the hand-off frame (CONT-EDIT)

Design: [CONT-EDIT](../../work_packages/CONT-EDIT_continue_sheet_design.md).

**The phone** (`static/features/clips/continue.js`): **Motion** (multi-line, ≤ 1,000 characters), **Scene prompt** and
**Negative prompt** (≤ 4,000), **Start from** (**Sharpest near end**, default; **Last frame**; **This frame (3.2 s)** with a
small picture when the clip behind the sheet was past its start) and length; the sheet scrolls. Opening sends an untouched
`prepare` whose answer fills the boxes, never over typed words. A box left as filled sends nothing; an emptied Motion means
no motion words; an empty scene or negative keeps the clip's own; a prompt too long to send back is cut and read-only.
Without the `engines` section the plain RG-140 sheet is used.

**Settings** of `continue_clip` (set version 1; keys only added): `prompt`, `negative`, `motion`, `frame` (`sharpest`,
`last`, `at`), `frame_s` (presentation time seen, with `at`), `duration_seconds`. `params.text` is still the motion words
when `motion` is not sent.

**Pre-fill.** Every `continue_clip` prepare is compiled by the clip package: `receipt.settings` is that set with `value`
(and `cut`) on the three texts, drive and share paths reduced. A `prompt_required` refusal carries it; an unplaceable
`frame` is `setting_invalid` with the reason in `hint` (a looped clip, or unreadable frames).

**Hand-off** (`src/video/handoff_frame.py`). Sharpest = highest variance of the Laplacian of luminance among the last 8
frames, ties to the later. `at` is `floor(t * fps)` on generated frames (a smoothed in-between is the frame before it; a
trimmed clip adds its trim start). The take's lead-in ends at the chosen frame. The summary's first line says which, and a
take records `continue_handoff` in provenance. Preparing writes and queues nothing in a Storyboard (a clip with no frames
on disk is decoded to a temp folder). Engines that cannot make takes make a new clip from the chosen frame
(`<output>/continue_frames/<job>/`). **Desktop:** the V1-6 form starts its slider on the sharpest of the last 8 and opens
Advanced.

**Deployment.** Either first: new page with older PC gets no pre-fill and keeps the one box (200 characters); older page
with new PC gets the sharpest frame instead of the last. No schema change or gateway feature.

## 35. Recipes hold everything, and are edited and ordered on the phone (RECIPES-2)

Design: [RECIPES-2](../../work_packages/RECIPES-2_phone_recipe_editor_design.md). Extends section 23.

**A clip recipe holds** everything its sheet held when saved: engine, length (when chosen), motion preset or step, motion
words, scene and negative prompt, seed (number, or "same" on Again with changes), smoothing, helper LoRAs and strengths,
and for Continue the hand-off (`sharpest` or `last`); never the moment on screen. Saving under a used
name replaces it with what the sheet holds. Image recipes hold what they did.

**New clip settings** (set version 1; keys only added): `negative` on `make_video` and `rerun_clip` (empty: as before; *not
applied* where the engine reads none), `helper_*` on `continue_clip` (absent: the source's).

**Phone.** **More › Recipes** lists Pictures and Clips in the owner's order; each row has a handle **≡** (drag, or Arrow
Up/Down when focused), then **Save order** or **Cancel**. **New recipe** asks which clip form. A recipe's screen is its
editor: name and every field, **Check on the PC** (then **Save**), **Copy**, **Delete**; an empty field is removed. A
desktop-picker profile can only be renamed or deleted.

**Wire.** Gateway feature `recipe_editor`; only such a gateway gets what follows (older: section 23's single `recipes`).

| What | Meaning |
|---|---|
| `recipe_save.revision` | Revision the editor opened: `values` are the whole recipe. A newer one refuses `settings_stale`. |
| `recipe_save.copy_of` | With `target {recipe: null}`: the recipe a new one copies form and model from. |
| `recipe_order` (control) | `target {recipe: null}`, `order` (1 to 200 ids), `order_revision` (0: never ordered); one `queue` step. Different current revision: `settings_stale`; absent ids dropped. `result.recipe_order` `{order_revision, count}`. |
| `recipes` section | Adds `order_revision` and `pages`; owner's order, never-ordered first, newest first. |
| `recipes/<n>` | n 1 to `pages - 1`: following entries; each document ≤ 60 KiB. |
| `recipe_forms` | `{forms}`: one descriptor set per form the PC can check, without values. |

**On the PC.** The order is `<profile dir>/recipe_order.json` (`src/generation_profiles/recipe_order.py`), written
atomically, spanning image and clip recipes; a new revision keeps its place; a replayed receipt writes nothing. The
desktop picker keeps its own order; saves keep immutable revisions. Clip recipes are checked against
`src/app/phone_control/recipe_forms.py` (every engine, negative prompt, helper slots via the desktop validator).

**Deployment.** Gateway first. New page with older PC shows list, Rename and Delete, no negative box or Continue helpers.

## 36. Harvest motion from the phone (PHONE-MOTION PM-1)

Design: [PHONE-MOTION](../../work_packages/PHONE-MOTION_harvest_and_follow_design.md) section 3.

**Phone.** A clip in the **Harvest** lane (row, lane screen, lane tools under the picture), or on **Finished** (another
cut), has **Harvest ▸**: the clip (≥ 3/4 of the height under the header; tap play/pause), scrub bar with chosen part,
**‹ frame · Start · End · frame ›**, then **Harvest…**. Start and End take the frame on screen and **both are included**.
The sheet has a pre-filled name, optional label (wave, turn, dance, walk, other), the PC's summary, **Save movement**. A
harvest is permanent. PC away: **Harvest when the PC is back**. Marks stay on the phone until saved.

**Wire** (additive). Gateway feature `motion_harvest`; `review_lists` says `motion_harvest: true` only when the PC can
harvest and the gateway lists it.

| What | Meaning |
|---|---|
| `motion_harvest` (control) | `target {item}`, video only. Steps `prepare`, `confirm`, `queue`. |
| `first_s`, `last_s` | Seconds of first and last frame, both included; both absent: a facts-only `prepare`. |
| `name`, `label` | Optional, ≤ 120 and ≤ 40 characters. |
| `result.motion_harvest` (facts) | `{fps, rate, frame_count?, seconds?, follow_max_s?, existing}`; with marks also `{start, end, frames, seconds, reuse}` (`end` exclusive). |
| `result.motion_harvest` (saved) | `{status: harvested/reused/duplicate, asset_id, name, frames, seconds, start, end, not_applied, lane: done/kept/failed}`. |
| `result.motion_harvest` (refused) | `{code}` only, with `choice_unavailable` or `source_changed`; the phone words codes; harvest messages can name PC paths and are never sent. |

Codes: `library_unavailable`, `variable_frame_rate`, `frame_rate_unknown`, `window_invalid`, `window_empty`,
`window_outside`, `window_too_long`, `output_too_large`, `source_changed`, `probe_failed`, `harvest_failed`. The PC's
content filter is not applied (OD-M11).

**PC** (`motion_harvest.py`, `prep_worker.py` in `src/app/phone_control/`). The file is re-hashed, then the desktop's harvest
service runs through the one Video Workflow controller (one shared Motion Library). CPU FFmpeg only: no NJR, queue, runner
or GPU. Frames `floor(first_s * rate + 1/2)` to `floor(last_s * rate + 1/2) + 1` (exclusive), source frame rate. The encode
is a one-slot background thread; the record stays `in_progress` until done, and one request waits for another. On
`harvested`, `reused` or `duplicate`, a Harvest-lane item is marked done like the desktop button (a held item stays held). A
finished harvest is written to `motion_harvest/<receipt>.json` beside the sync ledger, so a replay harvests nothing; a
restart mid-encode harvests again (identical cut reused). Closing the app cancels FFmpeg and publishes nothing.

**Limits.** `MOTION_LIBRARY.md` 7.8 bounds; unpublished items are harvested on the desk; a `confirm` unanswered when its
summary's 30 minutes end can be refused `prepare_required` while saving (harvesting again reuses it). **Deployment:** gateway
first; new page with older gateway or PC shows the Harvest lane "on the desk"; older page ignores the flag. **Not
verified:** a real phone's frame time and stepping against the PC's frame numbers.

## 37. The recipe library is safe to share (RECIPES-3 RC-0)

Design: [RECIPES-3](../../work_packages/RECIPES-3_desktop_recipe_library_design.md) sections 6.3-6.7, 10. Extends 23 and 35.
No page, schema or wire change, so no gateway deploy is needed.

**One write path.** `src/app/clip_recipe_library.py` is the only writer of clip recipes and their order: the phone's
`recipe_save`, `recipe_delete`, `recipe_order`, the desktop's motion-prompt star and Recipes tab. It wraps the existing
store (`generation_profiles/video_recipes.py`, `recipe_order.py`, `store.py`); it adds none, and the pipeline never reads a
recipe.

| Case | Behaviour |
|---|---|
| Edited or deleted on desktop between phone's prepare and apply | Refused `settings_stale` (deleted: `choice_unavailable`); a save never resurrects a deleted recipe. |
| `recipe_delete` | Moves every revision to `<profile dir>/archive/video/<id>__<time>/` with `deleted.json` (`surface`, `receipt`); a Custom profile to `archive/custom/`. Nothing purged; the confirm summary says so. |
| Receipt replayed after restart | Found in any revision, archive marker or the last 20 order receipts: answered with its first result. |
| Desktop write | `recipes` sources due on the next cycle (~5 s; every writer bumps the profile directory's change count); the page reads `recipes` at most once a minute. |
| Recipe names an engine, preset or helper no longer offered, or a dropped key | Unchanged value kept with a summary line; choosing an unavailable value anew refused; a dropped key carried into the next revision. |
| Two writers, one revision | One lock per profile directory, expected revision checked inside: one wins. Order file replaced atomically. |

**Smoothing.** The PC adds no setting a recipe lacks: a recipe without `smooth` stays without it, and a control naming none
gets the clip builder's default (on). A recipe with no smoothing leaves the phone's Smooth playback toggle as it was.

**Reading.** A list reads each recipe's newest revision from a cache of the immutable files; `recipes` pages rebuild only
when a recipe, revision or order changed. The stored order holds ≤ 1,000 entries; a phone `recipe_order` (≤ 200) is merged:
the phone's entries take its relative order in their slots, unlisted ones keep theirs; result `count` ≤ 200.

## 39. Movements on the phone: Create > Movements (PHONE-MOTION PM-2)

Design: [PHONE-MOTION](../../work_packages/PHONE-MOTION_harvest_and_follow_design.md) section 4.

**Phone** (`static/features/movements/`). **Create > Movements** appears once the PC publishes `motions` with a movement: a
two-column grid, newest first, looping preview, name, length. Only on-screen tiles play (≤ 4), fetched once seen; reduced
motion shows the poster. A tile opens full screen (preview ≥ 3/4 of the height under the header, one thin row: name,
length, rate, Harvested or Marked good for motion; tap plays). A second button row exists only when a feature contributes
to slot `movement.tools`. The page sends nothing to the PC.

**Wire** (additive). Gateway feature `motion_media`; only such a gateway gets `motions` and previews.

| What | Meaning |
|---|---|
| Section `motions` | `{motions, total, truncated}`, ≤ 100 newest first, within 60 KiB (oldest dropped, `truncated` set). Entry: `id` (asset id), `sha256` (clip), `name`, `harvested`, optional `label`, `seconds`, `fps`, `frames`, `w`, `h`, `preview`, `poster` (media SHA-256). No path, original name or notes. |
| `PUT /sync/v1/motion/{sha256}` | PC to gateway, Bearer. `Content-Length` required (411), digest verified (422), named by current `motions` (409 `unknown_media`); over 1 MiB preview or 64 KiB poster 413; over 128 MiB total 507 `motion_media_full`. 201 created, 200 held. |
| `HEAD /sync/v1/motion/{sha256}` | 200 held, 404 not. |
| `GET /motion-media/{sha256}` | Enrolled phone session with `queue` grant only; only while the current section names the digest; `Cache-Control: private, max-age=86400`, byte ranges. |

It is not under `/api/` because a video element cannot send the `X-Review-Gateway` header; the service worker leaves the
path alone. **Gateway storage** (`motion_store.py`, `motion_routes.py`): a separate directory from review pictures, so a
review purge and cap never affect it; unnamed files are swept after 24 hours, named ones kept; replacing the section so it
no longer names a digest makes it 404 at once.

**PC** (`review_gateway_motions.py`, `sections_motions.py`, `src/video/motion_library/phone_preview.py`): called once per full
cycle after the rating copies. Lists harvested and marked-good clips from the one Motion Library; a missing or changed file
or unreadable record is left out; an unreadable library keeps the last list. Bytes are re-hashed before encoding. ≤ 1
preview per cycle, none while busy; CPU FFmpeg only (bounded child, restricted stdin input, below normal priority, 1 GiB; no
GPU, NJR or queue). H.264 `yuv420p`, long side ≤ 360 px, 12 fps, first 8 s, no audio or metadata, `+faststart`, CRF 28 then
34 to fit 1 MiB; poster JPEG ≤ 240 px, 64 KiB; cached by `(clip sha256, "p1")`, made once. A failed preview is skipped (one
log line) until restart; its entry has none. Section rebuilt within ~15 s of a library change, resent on change and at least
every 10 minutes; uploads HEAD then PUT, ≤ 6 per cycle, rechecked every 10 minutes; a refused upload is logged and skipped.
Cached files of unlisted clips are removed.

**Limits.** ≤ 100 movements ("Showing the newest N of M"); content filter not applied (OD-M11). **Deployment:** gateway
first; a new page with older PC shows no card. **Testing limit:** Playwright's Chromium cannot decode H.264, so browser tests
check `data-loop` marks, not moving pictures; a real phone and autoplay are untried.

## 40. Follow a movement on the phone (PHONE-MOTION PM-3)

Design: [PHONE-MOTION](../../work_packages/PHONE-MOTION_harvest_and_follow_design.md) section 5.

**Phone** (`static/features/follow/`): a picture or clip made to follow a harvested movement. Entry: **Follow this ▸** under a
movement (`movement.tools`; then pick a recent picture or clip), **Follow a movement ▸** on the Make clip or Continue sheet
(`item.tools`), and chips **From words** / **Follow a movement** atop Make a clip (slot `clip.modes`). The screen: start
picture ≥ 3/4 of the height under the header with the movement looping in a corner (reduced motion: poster); movement posters;
Line up (fit or not), Length, Words, Seed, Variants, and for a clip **Start: last frame / this frame** (`frame_s`); **Check
and queue**, then **Queue**. Choices are kept until done. Lining up never refuses (ALIGN-DEFAULT, replacing OD-M7): a fit
that fails, an engine that cannot take one or aligned frames that no longer match give an unaligned clip with a summary
warning; `align=none` is the off switch. PC away: **Queue when the PC is back** (RG-160). Nothing is offered until the PC
publishes a non-null `follow_engine`.

**Wire** (additive). Gateway feature `follow_motion`; only such a gateway gets `follow_engine` and the action.

| What | Meaning |
|---|---|
| `follow_motion` (item action) | **Image or video** item (either-kind rule; other actions keep their kind). Steps `prepare`, `confirm`, `queue` (may wait for an away PC, unlike a continued clip). |
| `settings` | `motion_asset` (and `motion_sha256`), `align` (`fit`, `none`), `frame` (`last`, `at`) and `frame_s` (clips only), `duration_seconds`, `prompt`, `preset`, `seed`, `smooth`. Variants differ in one of `motion_asset`, `align`, `preset`, `seed` (2 to 4). |
| Section `follow_engine` | `{engine: null}` or `{engine: {id, version, label, experimental, warnings, length {min_s, max_s, default_s, fps}, align_supported, default_prompt, motion_presets}}`. No path. Not a setting: the Follow a driving video picker's default. Driving engines stay out of `engines`. |
| `result.follow_motion` | Refusal `{code, why?}`, `code` closed: `engine_unavailable`, `movement_missing`, `movement_changed`, `align_unsupported`, `fit_failed`, `prepare_failed`, `frame_failed` (current PCs no longer send `align_unsupported`/`fit_failed`). `why` ≤ 300 characters, never a path (schema forbids `\` and `/`). |

**PC** (`src/video/follow_clip.py`, `src/review/clip_frames.py`, `src/app/phone_control/follow.py`, `sections_follow.py`): the
composer uses the Follow tab's functions: movement verified and re-hashed (`plan_driving_handoff`), length planned
(`plan_driver_clip`, `working_cover`), Prepare Motion Source, and for `align=fit` (default) `detect_alignment_fit` (never
mirrored; if mirrored would be closer the summary says do it on the PC) and `line_up`. On failure the plain source is used;
if the aligned record is refused at build, plain is prepared and the new summary shown before queuing. The job records the
desktop's `motion_alignment`; `build_phone_clip` uses `VideoWorkflowNjrBuilder`, which re-verifies records and library hash.
**No second runner or queue** (`admit_phone_records`). The summary gives engine and version, movement and how much is used,
line-up, appearance words (empty box: desktop default, shown), warnings, and "about 7 minutes a clip" (unmeasured).

- **Start picture.** An image is the re-hashed file; a clip gives its last or `frame_s` frame as a content-addressed PNG in
  `continue_frames/follow/` (never published). The job-recorded frame is used while it exists and the published video equals
  the generation; for smoothed, trimmed, looped, upscaled or frameless clips the video is decoded (bounded FFmpeg child) and
  the summary says so. The clip is unchanged; provenance `source_clip {job_id, sha256, frame}`.
- **Time.** Preparation is CPU work on Harvest's one background slot (`MotionHarvestHandler.worker`), so never overlapping;
  the request stays `in_progress`, result cached by inputs so Prepare and Confirm prepare once. Every compile re-hashes
  prepared files (`movement_changed`, `source_changed`).
- **Consent (N1).** The Animate-2 workflow is experimental: a warning, not a block. The form carries `experimental_opt_in`;
  Queue on the summary showing the warning is the recorded opt-in, frozen in NJR accepted warnings (same for a request made
  PC-away). No extra tick or global switch; without it the builder refuses.
- **Again with changes:** seed and words reuse the aligned clip; a new length is refused for a driven clip.

**Limits.** `wan_animate2_drive_i2v_v1` 1.4.0: 17-121 frames at 24 fps (≤ 5 s; long-clip advisory above 81), 480x832 or
832x480; a longer movement is cut to its start and the summary says so. Fun Control Canny is not offered (OD-M8). The aligned
first frame is not shown before queuing. **Follow again** is not built. Desktop parity is tested at controller level only.
**Deployment:** gateway first. **Not verified:** no GPU job has run from this path, so aligned motion quality, a real phone
and the 7-minute estimate are unproven.

## 41. Select many on the phone (PHONE-BATCH PB-1)

Phone only (no wire, gateway, PC or schema change). Design: [PHONE-BATCH](../../work_packages/PHONE-BATCH_batch_clips_and_fixes_design.md) sections 3, 10.

**Phone.** One selection at a time, on a run's grid (run folder or `batch:` group) and a lane's list
(`static/core/select.js`).

* **Long press** (500 ms; > 10 px movement scrolls), right click or menu key starts; **tap** adds or removes; lanes keep
  **Select**. A press on a row's own button is that button's.
* Header "N selected", **Select all**, **Select undecided** (grid) or **Select waiting** (lane), ✕. Select all is every
  tile shown; in a lane every listed row, all pages, in screen order.
* **Leaving:** ✕, Escape (closes an open sheet first), header **back** (first press only leaves selecting, only while the
  selection header is on screen), removing the last item, or `route:start`. No history entry is added.
* **Bars:** grid **Delete ▾ · Do ▾ · Keep ▾**; lane **Move to… · Do ▾ · Mark done · Delete**, one `.selectbar` line.
* **Do ▾** (slot `select.actions`): entries `{label, applies?, note?, run({items, done})}` for `{items, total, place}`;
  `items` in screen order (a stage group as its final), ≤ 50 (OD-B1; more: "Actions take 50 at a time", rest stay
  selected). Each shows "k of n"; Cancel keeps the selection. Built only for the `queue` grant with an entry.
* A lane row (`div role=button`) answers Enter and Space; focus survives redraws.

### 41.1 Step through (PHONE-BATCH PB-4)

Page only (`static/features/batch/step.js`, `core/select.js`); design section 6. Arrives with a gateway deploy.

**Flow.** **Do ▾ > Step through ›** on a selection (clips left out and said), or **Step through ›** beside **Review** (run
grid) or **Select** (lane) with nothing selected (first 50). Only when the PC offers a mark (the fixes and Add words in
settings `batch`, Make clips from `select.actions`). One picture full screen (≥ 75% of height, tap zooms); row 1 **Face ·
Hands · Both · Tweak · Clip** (only offered kinds; a tap marks and advances); row 2 **‹ Back**, **No action ›**. Header
"4 / 20 · 3 marked"; **‹** leaves (marks and selection stay); **Done** lists marks.

**Nothing is sent while stepping.** Marks are in `localStorage` (`rg.step.marks`; forgotten after two weeks, when nobody acted,
and with the pairing), resume at the first unmarked. **Done** shows counts and a row per kind, each opening that package's
sheet for exactly its pictures (fixes: 43; Add words: 44; Make clips: 42). A cancelled kind keeps marks; a queued or
saved one loses them; when none is left the screen closes and selection ends. No Keep or Delete here.

**Batch references.** Fixes of one stepping share one `params.batch` id (each kind at its place in the count of all fixes
marked at first Done), so History shows one Review batch. Add words and Make clips keep their own (inbox group "Tweaked
prompts · N pictures"; a `stablenew.batch.v1` group): up to three groups.

## 42. Make clips on the phone (PHONE-BATCH PB-2)

Design sections 4, 10 of [PHONE-BATCH](../../work_packages/PHONE-BATCH_batch_clips_and_fixes_design.md). Tests:
`test_phone_control_clip_batch.py`, `phone_e2e/test_batch_clips.py`. One sheet makes N canonical clip jobs, one group.

**Flow.** Select, **Do ▾ > Make clips** (only when engines has `batch`; clips left out and said), **Make N clips** sheet,
**Ask the PC**, one summary, **Queue N**, receipt with **Open Queue**. The sheet has Make a clip's fields (LTX-2.5: "One tick
for all N clips"), no Try variants, Follow or ☆; Motion ideas lists Saved, From kept clips and section 65. Under Prompt:
"Empty: each picture's own prompt." / "The same prompt for all N pictures." The summary shows PC lines and warnings,
skipped count with **See which ▸**, and "About 1 h 20 min of GPU time · runs after 3 queued jobs" or "No time estimate yet";
over an hour is a warning, never a refusal. PC away: **Queue when the PC is back** (one `queue` step, "Make clips").

**Wire** (`stablenew.review-gateway-sync.v1`, additive). Control `clip_batch`, listed in `PHONE_CONTROLS` and health
`features`:

| Member | Value |
|---|---|
| `target` | `{items: [{library_id, sha256}]}`, 1 to 50, unique |
| `params` | `step` (`prepare`, `confirm`, `queue`), `settings` (the `make_video` set and helper keys), `settings_version`, `recipe`; `variants` refused |
| `receipt.result.clip_batch` | `{item_count, queued_count, skipped: [{library_id, sha256, detail}] (≤ 50), estimate_s?, queued_ahead?}`, also with a refusal or `summary_changed` |
| engines section | `batch: {max_items: 50}`, only to a gateway listing health feature `clip_batch` |

**PC** (`clip_batch.py`): resolves and re-hashes each picture (`item_files.resolve_item`) and builds with Make a clip's
`clips.make_clip`, so equal values give the same job. Seeds: each picture draws its own unless typed; prompts: each
picture's recorded one unless typed. Jobs carry `stablenew.batch.v1` (`batch_kind: video_workflow`, `source_index` position,
`source_count` selected, name "Clips: <preset or engine> · N pictures", never "Clip variants"), admitted by one
`admit_phone_records` call (end of queue, `NORMAL`, deterministic ids): all or none.

* **Skipped, not refused:** `choice_unavailable`, `source_changed`, `not_an_image`, `prompt_required`, `no_change` (same bytes
  twice), `compile_failed`. A request-wide setting error (`setting_invalid`, `setting_unknown`,
  `video_unavailable`) or every picture skipped refuses all (skipped list rides along). The skipped list is part of the
  compiled identity, so a differing confirm gets `summary_changed`.
* **Warnings:** a summary carries ≤ 8 and Queue records each as accepted, so crop warnings fold into one. Known limit (also
  pack runs and variants): each job records the whole batch's warnings.
* **Estimate** (`clip_estimate.py`): median of the last 300 completed jobs with the same workflow id and frame count × clips;
  < 3 samples none. It and queue length are in `result`, not summary lines, so a changed median forces no reconfirm.
* `closed_detail` and `DETAIL_ALIASES` (`plan.py`) are the one place errors become closed codes. Compiling 50 pictures takes
  about 7 s; other phone requests wait.

## 43. Fix many pictures on the phone (PHONE-BATCH PB-3a)

Design sections 5.1, 10. Tests: `test_phone_batch_fixes.py`, `test_phone_batch.py`, `phone_e2e/test_batch_fixes.py`,
`test_rate_clips_left_out.py`. One sheet, N fix jobs, one group, the same path as a single Fix.

**Flow.** Select, **Do ▾ > Fix face / hands / both**, sheet "Fix hands: N pictures" (untouched field: "As each picture has
it"), **Ask the PC**, ONE summary ("9 jobs · Fix hands 5 · runs before 3 queued jobs"; unfixable pictures named, rest go
on), **Queue N**, receipt naming changed-summary pictures (**Check ▸** each). "k of n" excludes clips, models that cannot
take the fix (Z-Image) and pictures already waiting for it. PC away: one `queue` step per picture. Lane **Fix all N**
(section 25) uses the same loop (`fixes:run`, `static/features/batch/`).

**Wire** (additive). Still ONE `action_request` per picture with its own prepared record and revision.

| Member | Value |
|---|---|
| `params.batch` | `{id (uuid v4), index (0-based), count (1 to 50)}`, only on `prepare`/`queue` of `fix_face`, `fix_hands`, `fix_both` (never `confirm`) |
| `receipt.result.<fix>` | `{runs_before}`: QUEUED jobs it runs before (fixes keep HIGH); outside the summary so the revision is stable |
| settings section | `batch: {max_items: 50, actions: [fix_both, fix_face, fix_hands]}`, only to a gateway listing `phone_batch` |

The batch reference is part of the summary identity (`_references`): a differing confirm is `summary_changed`.

**PC.** Each picture uses the single-fix builder (`compile_gateway_fix`; Z-Image refused, #665);
`prepare_review_batch(batch=(id, count))` gives one `review_batch.batch_id` and `source_count`. `metadata.batch` is not
written (History would mark jobs ambiguous); the reference is in `phone_control` provenance. Priority HIGH (OD-B9); no
second queue or runner.

**Rate these N** leaves clips out ("N clips left out: clips are not rated here."); a Rate lane of clips only offers none
(`ratableIn`).

## 44. Add words for many pictures on the phone (PHONE-BATCH PB-3b)

Design sections 5.2, 10 (OD-B4, OD-B10). Tests: `test_prompt_ops.py`, `test_phone_batch_tweak.py`,
`phone_e2e/test_batch_tweak.py`. One edit of words, N canonical jobs, one group, through **Edit prompt**'s path.

**Flow.** Select, **Do ▾ > Add words** (clips counted out), sheet "Add words: N pictures" (**Replace**/**with**, **Remove
(whole terms)**, **Add at the end**, **Add to the negative prompt**, **How**: Each picture's best / Regenerate / Rework),
**Ask the PC** (N prepares, four at a time), one summary ("Tweak 9 prompts", "6 new pictures, same seed · 3 reworks") with a
row per picture (tick, thumbnail, words gained and lost, PC notes, **▸ full prompt**); unchangeable ones listed with reason.
Untick to leave out; **Queue N** sends one confirm per ticked row; **Edit words** returns. A changed-summary row is named,
not queued. PC away: one `queue` step per picture. Results form one inbox group.

**Edits** (setting keys of `prompt_edit`, applied by `src/review/prompt_ops.py` via `phone_control/prompt_batch.py`; the phone
never rewrites a prompt):

| Key | Meaning | Bound |
|---|---|---|
| `replace_from`, `replace_to` | Replace a whole-word word/phrase everywhere; empty `replace_to` removes | 200 each; no comma in `replace_from` |
| `remove` | Comma-separated whole terms removed | 1,000, ≤ 50 terms |
| `add` | Comma-separated terms appended, skipping present | 1,000, ≤ 50 terms |
| `negative_add` | Terms added to the negative | 1,000, ≤ 50 terms |

Order: replace, remove, add. Prompts are comma-separated terms (commas inside brackets don't split); matching ignores case
and weight wrapper (`(blue eyes:1.2)` matches and keeps weight); `<...>` tags never matched or changed; "eyes" never cuts
"bright blue eyes" ("inside a longer phrase: left as it is"). Over a bound or naming a file is `setting_invalid`, never
cut; so are a result over 4,000 (2,000 negative) characters and `positive`/`negative` beside edits; all words gone is
`prompt_required`; nothing changed `no_change`. A model without a negative says "Negative prompt: set by this model" and the
positive edit goes on.

**Mode** (OD-B10). Unnamed: **Regenerate** (same seed) where history allows, else **Rework**; a named mode applies to all
and a picture that cannot is refused (`recipe_not_variable`). Builders are `prompt_edit`'s `_regenerate` and `_rework`.

**Wire** (additive).

| Member | Value |
|---|---|
| `action_request.params.batch` | Also on `prompt_edit` (prepare or queue), edits in `params.settings`; only to a gateway listing `batch_tweak` |
| prepare `receipt.settings` | `positive`/`negative` descriptors carry `preview` beside recorded `value` |
| `receipt.result.prompt_edit` | `{notes: [≤ 3]}`, not in the revision |
| settings `batch.actions` | Names `prompt_edit` (≤ 4 members) only to `batch_tweak`; a `phone_batch`-only gateway gets today's section |

**Inbox and History.** Each job records `phone_batch: {schema: "stablenew.phone-batch.v1", batch_id, name}` ("Tweaked prompts
· N pictures", never the words); `job_batch_reader` uses it for the inbox group, ahead of any source `batch`, only while it
agrees with the job's own `phone_control.batch.id`. Rework jobs also share one Review batch; regenerated ones are not a
History batch. `metadata.batch` is never written. An older PC answers `setting_unknown` and is never sent a batch. Rules were
tried on comma-separated prompts, not sentences.

### 44.1 Cancel a batch's waiting jobs (PHONE-BATCH PB-5)

Design section 7. Tests: `test_phone_batch_cancel.py`, `phone_e2e/test_batch_cancel.py`. **Gateway redeploy first.**

**Button.** **Cancel waiting jobs** on the receipt of Make clips and batched fixes and on a `batch:` inbox group, only while
the PC's queue section says `batch_cancel` (PC lists `queue_batch`, so does the gateway; the phone keeps the section without
opening Queue). A run folder has none. **One tap asks, a second confirms:** `queue_op` (`{batch: <id>}`, `cancel`,
prepare); the summary ("4 waiting jobs are removed from the queue. Not touched: 1 running, 2 finished. A job that has started
keeps running.") confirms with its revision; a job starting in between gives `summary_changed`. Nothing waiting or running:
"That batch has nothing waiting or running any more."

**PC.** The target is the History batch (`resolve_batch_membership`) or queued jobs' `phone_batch` id;
`remove_queued_jobs` never touches a started job. Prepare reports `{batch: {waiting, running, done}}` (`done` best effort),
confirm `{batch: {waiting, running, removed}}`. Only `cancel` takes a batch here.

| Member | Value |
|---|---|
| `control_request.target` of `queue_op` | Also `{batch: <8-64 letters, digits, hyphens>}` with `op: cancel` (hold/resume: section 61); refused without `queue_batch` |
| `receipt.result.queue_op.batch` | `{waiting, running}` and `done` (prepare) or `removed` (confirm) |
| `receipt.result.clip_batch.batch_id` | The group id the receipt button names; removed for a gateway without `queue_batch` |
| queue section `batch_cancel` | `true` when this PC cancels batches, only to `queue_batch` |
| health `features` | `queue_batch` |

A cancelled job's picture stays marked as sent for rework.

## 45. The phone catches up with the recipe library (RECIPES-3 RC-4)

Page plus one PC change; additive. Design: [RECIPES-3](../../work_packages/RECIPES-3_desktop_recipe_library_design.md) sections 6, 10. Extends 35, 37.

| Case | Behaviour |
|---|---|
| Other clip forms | Recipes list: this form's, then **Other clip recipes** (Make and Again are one group, Continue the other). |
| What an apply did | "Filled from “X”: ... Not applied: ..." plus a details list (`li[data-key][data-state]`) with each reason (`core/applied.js`, bus topic `form:applied`). |
| Any length | On Again and Continue its own chip (PC uses nearest engine length, said); on Make, moves to nearest preset ("moved from X s"). ≤ 2 chip rows. |
| `smooth` | Absent leaves the toggle. Continue's recipe form has the key, so that form alone is **version 2** (`clip_sets.RECIPE_FORM_VERSION`; action sets `SETTINGS_VERSION` stays 1 so a version-1 phone's unknown key is `setting_unknown`); the phone sheet has no toggle and reports it not applied. A version-1 page is answered; version 3 is refused. |
| Stale editor | Clean: reloads, "Updated from the desktop, 14:05". Edited: banner naming changed fields, **Load theirs** / **Keep editing**. Save refused `settings_stale`: **Load theirs** / **Save as a copy** (`copy_of`, "X copy"); deleted meanwhile (`choice_unavailable`): **Save as a new recipe** / **Close**. |
| Rename after a change | Clip and desktop-profile renames name `revision` (`settings_stale` if changed); a phone-saved image recipe and an older PC send the old rename. |
| Create tab | A Recipes card, only when the PC keeps editable recipes. |

The shared apply table `tests/data/clip_recipe_apply_cases.json` runs against the desktop planner and phone sheets
(`test_clip_recipe_apply_cases_rc4.py`, `test_recipe_apply_cases.py`, `test_recipe_pages_js.py`). Needs a gateway deploy.

## 46. The clip screen (CLIP-REVIEW CR-2)

Page (`features/clipreview/`, `core/clipratings.js`) plus a small PC/gateway addition. Design:
[CLIP-REVIEW](../../work_packages/CLIP-REVIEW_design.md) sections 3, 9 (CR-2); wire and evidence of CR-1
(`decision.clip_review`, `clip_ratings`, `src/review/clip_review.py`) unchanged.

| Case | Behaviour |
|---|---|
| When | A triage clip opens it when `review_lists` says `clip_ratings` (OD-C6); else as before. Slot `item.view`, order 67 after variants compare (65). |
| Entry | **Review clips (N)** on Review home: the Movie clips undecided in stream `#/triage/all:video`. |
| Room | Clip ≥ 75% of height under header (375x812, 412x915); thin status line; two 2-rem rows (ratings, lanes); **Delete, ★ Favorite, Keep** and arrows. |
| Ratings | Motion, Action, Prompt, Same person: chips cycle unset/good/bad (Action: unset/yes/partly/no). Nothing required or preselected; Same person only for a clip with a source image. Unset sends nothing. |
| Gestures | Swipe right/**Keep**, left/**Delete**, up/★. Plain Keep sends no `clip_review`; tapped ratings ride the same decision (`{"v":1, ...}`), so Undo, outbox, receipts and refusal need nothing new. Tap on clip pauses/plays. |
| Row 2 | **Continue**, **Harvest**, **Later** (as the PC's lists offer): a Keep into that lane and move on; Continue and Harvest then open their sheet. **More** holds the rest (Storyboard, Gallery+album). No **Rate** (PC drops clips from sittings). |
| Reasons | A Delete with Motion, Prompt or Same person bad asks nothing (PC adds the reason, CR-1). Otherwise (none, or only Action "no") the reason row shows in the band, ignorable, gone at next decision or ×. |
| Undo | 8 s strip; decision and ratings are one record. |
| Offline / refused | Ordinary outbox (sent once, idempotency key). A refused clip is still to review with the reason and its chips; a gateway-refused one is in **N not saved** with ratings, **Try again** resends the same record. |
| Source image | Manifest `info.source_image: true` (`OutputDescriber`, `src/review/output_info.py`), gateway feature **`clip_source`** (separate, since a `clip_ratings`-only gateway would refuse the manifest). Older clips lack the flag until republished, so Same person is absent. |
| Rated on the PC | Section `clip_rated` (`phone_control/clip_rated.py`, feature **`clip_rated`**): what stands per clip and `rated_at`; the later answer wins on both sides (`given_at` is the decision's time). Chips not tapped follow it and send nothing; emptied ones send `{"v":1}`, which takes the rating away and keeps the group. |

**Deploy** gateway before PC. **Tests:** `test_clip_review_pages_js.py`, `test_clip_source.py`,
`test_review_gateway_clip_source.py`, `test_output_info.py`, `phone_e2e/test_clip_review.py`. Source image is not shown
under More (not published); playback and swipe feel on a phone untried (hosted Chromium cannot play clips).

## 47. Clip dispositions: Again and Frame (CLIP-REVIEW CR-4)

Page (`clipreview/`, `core/clipframe.js`, `core/lists.js`, `features/triage/`), a new default lane, control `use_frame` with
its gateway feature, and a frame writer (`src/review/clip_frames.py`). Design: CLIP-REVIEW sections 6, 9 (CR-4), OD-C4.

| Case | Behaviour |
|---|---|
| Row 2 | **Continue**, **Again**, **Frame**, **Harvest**, **Later** as offered; lane chips are Keeps; **Frame** is a plain Keep opening the sheet. Again needs lane `again`, Frame needs lists `use_frame`. |
| Again | Lane `again` (clips; action `rerun_clip`, "Again with changes"; upload `on_leave`, OD-C4). Keep into it opens the sheet (with variants); without the lane it sits on Continue. **Nothing is queued** until PC summary confirm (`admit_phone_records` only, usual lineage). Apply modules reach no queue or runner (RG-100 invariant 6, `test_no_phone_record_can_reach_the_runner`). |
| Done rule | `continue` and `again` done when a clip made from the item is decided since it entered (`review_lanes._RESULT_MEDIA`) or Mark done. The gateway hold is data-driven (`upload: on_leave`): an `again` Keep waits to leave the lane; Continue, Harvest, Frame upload as any Keep. |
| Make again instead | After any clip **Delete**, "✚ Make again instead?" (lane present) turns the held Delete into a Keep into `again` (one record, nothing queued, **Again ▸**). A rating-explained Delete shows only this; a reason's own rescue (Wrong length: Continue) wins once chosen. |
| Frame | Pause, plain Keep, sheet **Last frame** / **This frame · 1.23 s** (PC rounds to a frame); `prepare` summary, **Save picture** confirms; PC away: `queue` step. |
| PC writes | New PNG `<Output>/clip_stills/<clip sha[:16]>_frame<6 digits>.png`, lineage in PNG text `stablenew.clip_frame` (`{"v":1,"job_id","artifact_sha256","frame","source"}`; no path or workflow). Clip unchanged. `clip_stills` is published (unlike working folders such as `continue_frames`), so Make video and Rework apply. Uses the job's recorded frame while it exists and the clip is what the job generated, else decodes (smoothed, trimmed, looped, upscaled, or recycled by the 7-day clean-up); the sheet says which. |
| One file | Named by digest and frame; outcome kept in `use_frame/<receipt>.json`, so replays and repeats write nothing ("saved" then "existing"). |
| Never during a job | Runs on Harvest's `PrepWorker` slot; a running job (`queue_depth.jobs_running`; unreadable repository counts busy) leaves it unanswered (`StillWorking`). Bounded FFmpeg child (`decode_frame`): no NJR, queue, runner or GPU. |
| Cannot run | Says why, lane still recorded ("Nothing to open: ..."). Frame refusals are closed codes (`time_outside`, `variable_frame_rate`, `frame_rate_unknown`, `probe_failed`, `ffmpeg_unavailable`, `clip_unreadable`, `frame_unavailable`, `source_changed`, `use_frame_failed`), worded by the phone (a tool message can name a PC path). A time on a variable-rate clip is refused (last frame is not). |

**Wire.** Control `use_frame` (params `frame` `last`|`at`, `time_s` 0-86400 with `at`; one video item), `result.use_frame`
(`frame`, `frames`, `seconds`, `fps`, `source`, `existing`, `status`, `name`, `width`, `height`, or `code`),
`review_lists.use_frame: true`; gateway feature `use_frame` (`sync_app.FEATURES`), video items only (`VIDEO_CONTROLS`). The PC
sends `use_frame` only with its job repository and a gateway listing it; `again` needs no feature. **Deploy** gateway first.
**Tests:** `test_clip_frame_keep.py`, `test_phone_use_frame.py`, `test_review_gateway_sources.py`,
`test_review_lists_lanes_a.py`, `test_review_lanes_a.py`, `test_review_lanes_gateway.py`, `test_clip_frame_pages_js.py`,
`phone_e2e/test_clip_dispositions.py`. The phone shows the taken picture only once indexed and published.

## 48. Variant groups on the clip screen (CLIP-REVIEW CR-3)

PC derivation (`src/review/clip_group.py`, `src/app/review_gateway_clip_groups.py`), an additive manifest member with its
feature, a phone group view (`features/clipgroup/`, `core/clipgroup.js`, `core/clipchips.js`). Design: CLIP-REVIEW 3.3, 4,
9 (CR-3), OD-C3, OD-C7.

**What is a group.** Variants only: (1) jobs of one batch named **Clip variants** (Make video or Again with variants); (2) a
clip and its "Again with changes"/"Re-run with tweaks" children (recorded `parent_job_id` and `video_rerun_with_tweaks`)
with the **same source image** (OD-C3). **Never:** a desktop batch over several images, packs×models, Make-clips batches,
same name or time only, or a **continuation**. ≤ 6 clips: bigger families split into sixes, oldest first, so a late member
never moves an earlier one. Group id: first 16 hex of SHA-256 of the oldest member's job id.

**Lookup is by id** (the job, batch neighbours `list_experiment_sibling_entries` 64 each side, parent, children
`read_review_child_rows`); **nothing scans a newest-N window**; ≤ 48 jobs per clip; unreadable job or source gives no group
(clip published single).

**Same source** is compared: the NJR's `source_identity.original_sha256`, else the prepared source name
(`prepared_video_sources/<sha256[:20]>_...`, 20 hex). Unknown source: a batch still groups, a re-run family does not
(narrower than design 4.2).

| Case | Behaviour |
|---|---|
| Published | `clip_group` `{group, order, of, varies?}` (order 1-6 oldest first, of 2-6, varies ≤ 40 chars no control characters), only to feature **`clip_groups`**. Earlier-published clips join via `item_sources` (never moved between groups). Pictures never grouped. |
| Gateway | `item.clip_group`, `clip_group_id` column and index (migration), `clip_group` on every listed item (null if single), run `clipgroup:<id>` listing members **whatever their state**, oldest first; not in runs list. Schema `$defs.clip_group`; `order <= of` checked by the PC protocol. |
| Entry | A clip with group ≥ 2 opens the group view when lists say `clip_ratings` (`item.view` order 64, before 65); the stream lists each undecided clip once. Unloadable or one clip: shown alone. A PC without CR-3 sends none (older compare). |
| View | **flip** (tap a number; same moment) or **⇆** side by side (2 across, ≤ 3 down); row 1 ratings of the shown clip, row 2 numbers (`✓`, `✗`, `★`), ⇆, **★ Best**; **Delete**, **Keep**, **Best, delete rest**, arrows. Clips ≥ 75% height at both sizes with 3 and 6. |
| Decided members | Stay decided: greyed with what was done, chips/Keep/Delete off, never re-decided by group buttons. A late member joins on next open. Finished when every member decided. A refused or unsaved decision is redecided. |
| Best | **★** marks an undecided clip, not a decision; one per group (mark moves; again removes; once a decided clip is Best, no other). The Best says `best: true`, others decided meanwhile `best: false`; a deleted clip is never Best. All decisions say `clip_review.group`, `group_size` (`best` only once there is one). |
| Best, delete rest | Off until a Best is marked. Keeps Best, deletes other undecided as one Undo decision; no per-clip confirm (OD-C7: archives, never removes); button says what it does. Deleted get reason **Too similar** (`duplicate`) unless Motion/Prompt/Same person already says, and only when lists offer it for clips. |
| Undo | The 8 s Undo restores the whole group with marks and ratings. |
| Open alone | Clip screen (46) for this visit. |

**Wire.** `$defs.clip_group` in manifest and `item_sources`; `clip_review`, lists, controls, versions unchanged. **Deploy**
gateway first (migration). Compiler, NJR, queue, runner, `admit_phone_records` untouched.

**Limits.** No "Then ▾" in the group view (use **Open alone**). A Best mark not yet sent is only on this phone; once sent it
shows everywhere. Loops are not kept together in side-by-side. A group with one clip on the gateway shows as one clip.
**Tests:** `test_clip_group.py`, `test_review_gateway_clip_groups.py`, `test_clip_groups.py`, `test_clip_group_pages_js.py`,
`phone_e2e/test_clip_groups.py`.

### 48.1 One Best per group on the PC (owner decision 2026-12-05)

The PC enforces what the phone only did for itself (two phones could each send a Best).

| Case | Rule |
|---|---|
| Rule | **The later Best wins** (order the PC applies, under the evidence file lock). Saving a `video_clip_review` with `best: true` and `group` gives every other current Best of the group a new revision `best: false`, then appends the new row. The same clip again keeps it. |
| Recorded | The clearing row copies ratings, group, `group_size`, takes the next revision, with `best_cleared_by` `{artifact_sha256, job_id}` and `decision_record_id` `<record>#best-moved:<16 hex>`. No row rewritten or removed (`read_clip_reviews` takes latest). |
| Not touched | Keep/Delete, other ratings, `best: false`/absent decisions, ungrouped clips, other groups. The gateway's copy of the earlier decision still says `best: true` until re-decided; PC evidence is Learning's authority. |
| Retries | Clearing rows are written before the new row under one lock, so an unconfirmed save reapplies to one Best; a saved record appends nothing. |

Refusing the second Best was rejected: the phone already showed it decided. Code: `src/review/clip_review.py`
(`save_clip_review`, `_clear_other_bests`). Tests: `test_clip_group_one_best.py`, `test_review_gateway_clip_ratings.py`.

## 49. Rate and close the open Learning experiments from the phone (LEARN-PHONE-OPEN)

The Learned screen's **Finish or close N open experiment(s)** card lists them (supersedes section 31's last table row).
Closure rules: `docs/Subsystems/Learning/LEARNING.md`, `src/learning/phone_open.py`. Nothing is sent unasked: one tap each,
or **Send all N**.

| Case | Behaviour |
|---|---|
| Card | Counts, **Send all**, **Close all M finished**, ≤ 60 collapsed rows. A finished one is only closed. |
| Files gone | None unrated: said on card, row and PC, close only. Some: how many. Nothing sent is refused. |
| Rate on phone | One `queue` tap: an RG-170 `scores` sitting of the **unrated** pictures, shuffled, value kept off the phone; **Preparing...**, then **Open in To rate**. |
| Answers | `learning_rating` adapter (`record_rating`), all or nothing; refuses a changed picture or different score. |
| Rounds | No second sitting while one is unanswered; a longer experiment gets `id#n` (≤ 8). |
| Close | Per experiment or all finished: summary then Confirm (no `queue` tap, no waiting for an away PC). Only the `closure` block is written. Unrated closes only by **Close without rating...** (insufficient evidence); **Close all** skips it. |
| Undo | Last 10 closes made here; desk closes cannot. |
| Stale | A tap on an old list (by evidence revision) is refused. |

**Wire** (additive). Feature `learning_open`, paired `feature`/`without` sources. The finish card may carry
`open {awaiting, finished, offer, rate_revision, close_revision, items[<=60], more}`, the body `closed[<=10]`. `learned`
`act` `rate`, `rate_all`, `close`, `close_all`, `reopen` with `experiment`, `revision`; target the finish card's proposal
id; answer `receipt.result.learned.message`/`.why`. Tests: `test_phone_control_learning_open.py`, `test_learning_open.py`.

### 49.1 Every "Ready to rate" row can be acted on (LEARN-PHONE-RATE)

Each **Learning tests** row: **Rate** (listed) or **Preparing...**; **Send to To rate** (the `rate` act); the PC's sentence
for a study rated only there; or **Closed**. Unasked registration is recent-only; a **Model Comparison** or probe is never
registered unasked or offered on the finish card. A comparison is a blind sitting of 16 a round, saved
`learning_model_comparison_rating` (not causal), model files only in the reveal. **Wire:** feature `learning_rate_rows`:
`learning` may carry `finish`, state `closed`, per row `send` (revision) or `pc` (sentence). Tests:
`test_phone_control_learning_rate_rows.py`.

### 49.2 A Compatibility Probe's review (LEARN-PHONE-PROBE)

A finished probe's row sends one `choice` sitting: pictures by recipe (≤ 4 each, not blind) and the desk dialog's answers
(works, lineage, best recipe, notes), saved only through `src/learning/probe_verdict.py`. A recorded verdict counts as
rated; one per checkpoint (the phone's replaces an earlier, desk notes included, copied to `verdicts/history/`; owner,
2026-12-08). Classifying stays on the PC. **Wire:** feature `probe_review`: `rating_task.form: "probe"` allows 16 pictures
and 9 options (others 6/12 and 8); without it no probe row is sendable. Deploy gateway, app restart, phone reload. Tests:
`test_phone_control_learning_probe.py`, `test_rating_probe.py`.

## 50. Rank up to 12 pictures with per-picture answers (RG-RANK)

For the image model comparison (`docs/work_packages/IMG-BAKEOFF_cross_family_image_comparison.md` sections 6, 7): extends
`ranking`/`ranking_csv`; no new kind, adapter or store. A ranking without per-picture criteria behaves as before
(`B>A=C`, "All the same", `<criterion>_order`).

**A sitting may hold** (PC `validate_spec`, gateway `_check_manifest` and sync schema agree):

| Part | Rule |
|---|---|
| Pictures | ≤ 12 per `ranking` item (schema `clips` 12; gateway refuses > 6 for other kinds). 7-12 without per-picture criteria is allowed (old button row). |
| `checklist` | Optional item field, ≤ 6 lines of ≤ 120 chars, no PC path; needs `adherence` criterion and `ranking` kind; shown once above the grid. |
| `scope: "clip"` | Optional criterion field (default `item`); ranking only; a not-required `enum` with id `reject` (`bad`, `blocked`), `anatomy` (`yes`) or `adherence` (`met`, `partly`, `missed`), any subset, which may be one option (PC and gateway still require two for other enums). |
| Item criterion | With per-picture criteria exactly one item criterion, `rank`, required; adapter `ranking_csv`. A picture may not be named `none`. |

**Answers** (envelope unchanged: `item_id`, `clip_id`, `values`, `notes`).

- `values.rank`: strict order of non-rejected pictures, best first, `>`-joined, no `=`; none left `none`; one left its id;
  `tie` is not an answer.
- Per picture `values: {reject, anatomy, adherence}`; unset keys absent, empty clears. `reject` removes from the order
  (`blocked` = refusal card); `anatomy` flags; `adherence` marks against the checklist, required for every non-rejected
  picture of a checklist item, none on rejected or without a checklist.
- Picture criteria on the item, or order on a picture, are refused; only this task's units, criteria, values, all or nothing
  (`invalid_record`).
- PC `_valid_value` checks the order is exactly the non-rejected (from the same submission), `_checked` that items are whole.
  The gateway checks order shape on save (each picture at most once; rejects may arrive later) and the PC's rules at Submit
  (`incomplete` until whole). Progress counts whole items.

**`ranking_csv`** columns for per-picture sittings: `item_id`, `rank_order`, `rank_reject`, `anatomy_flag`, `adherence`,
`notes` (only present criteria). Picture cells are `clip:value` joined by `|` in picture order (`D:blocked|F:bad`, `B:yes`,
`A:met|B:partly`), empty if nothing. A disagreeing filled cell refuses the whole submission (`already_rated`); same answers
change nothing; a desk-filled `rank_reject` the phone leaves empty refuses. `is_rated` needs every `rank_order`. With a
`key`, reveal "Mean place per arm" puts rejected last and tied, each at the mean of the places they cover (one of four: 4;
two: 3.5; all: mean of all). A `ranking` builder sitting has no key, so no reveal. `record-outcome` refuses a per-picture
ranking (the harness scores `ranking.csv`).

**Phone** (`features/rating/grid.js`):

| Case | Behaviour |
|---|---|
| Screen | With a `scope: "clip"` criterion: title, "What was asked", checklist, 3-column square tiles (whole picture), status ("Ranked 5 of 8 - 1 rejected - 3 to mark against the checklist"), notes, Previous/Next, Submit. No "Play all"/layout. |
| Tap | Next place (badge); second tap takes it back, later move up; last picture takes last place. Saved only when whole; partial kept in `rg.rating.order`. |
| Tile menu | `...`: Reject (bad, blocked), Anatomy problem, Met/Partly/Missed (checklist, not rejected); tap again clears. Rejecting removes from order and drops its mark; a rejected tile's tap opens the menu. |
| Hold | 0.5 s: full size; tap closes; not also a tap. |
| Submit | Disabled ("N of M answered") until every item is whole. |
| Pictures | Display copies (WebP ≤ 1280 px, `encode_rating_image`), by SHA-256. |

**Wire** (additive, no flag): `rating_criterion.scope`, `rating_item.checklist`, `rating_item.clips` max 12,
`rating_criterion.options` min 1, `rating_submission.answers` max 780. A task's stored "shape" gains a marker only for
per-picture criteria or a checklist. Older gateway schema refuses a per-picture sitting: deploy gateway, then PC, reload phone.

**Builder.** `python -m tools.review_gateway_rating ranking BLIND_FOLDER --task-id ID --title TEXT` reads
`ranking_items.json` (`stablenew.img-bakeoff.ranking-items/1`: `item_id`, optional `title`, `context`, `checklist`, `clips` of
`clip_id` A-L and relative `path`), requires `ranking_key.json` (`stablenew.img-bakeoff.ranking-key/1`) but never opens or
copies it; criteria `rank`, `reject`, `anatomy`, `adherence` (if any checklist); result `ranking.csv`, no key; same folder
again is a no-op. **Tests:** `test_rating_ranking_grid.py`, `test_rating_grid.py`, `test_review_gateway_rating_ranking.py`,
`phone_e2e/test_rating_grid.py`.

## 51. PHONE-STORYBOARD: make a Storyboard from a picture or a clip, and branch a take

Approved 2026-12-07. Three item actions via the usual prepare/summary/confirm and `StoryboardSubmissionService`; no second
queue or submit path.

| Action (label) | Takes | On confirm |
|---|---|---|
| `storyboard_from_image` ("Storyboard from this") | image | `create_from_image` with the Make video workflow; saved, nothing queued, first take made at the desktop. |
| `storyboard_from_clip` ("Storyboard from this clip") | video | `create_from_clip` with its job as root; saved, nothing queued. A clip already in one gets a second (said). |
| `branch_take` ("Branch take") | a take video | One more take, same parent and handoff frame, new seed, queued last via `submit`. |

**Words** optional, one line ≤ 200: a Storyboard's name (empty: first 48 chars of prompt or motion words, else file name), or
branch motion words (empty: the take's prompt). A new Storyboard's id comes from the confirming receipt (no second on
repeat). **Refusals:** `not_a_take` (root clip or non-Storyboard video), `operation_unsupported`, `video_unavailable`,
`prompt_required`, existing clip codes. **Phone:** first in the More panel of picture and clip screens and on Make clip and
Continue sheets; creation button **Create**; none while PC away. **Wire:** the three actions, `not_a_take`,
`receipt.result.<action>` `{storyboard_id, title}`. Gateway deploy. **Tests:** `test_phone_storyboards.py`,
`test_actions.py`, `test_offline_queue.py`, `phone_e2e/test_phone_storyboard.py`.

## 53. Recipes on the Make clips sheet (BATCH-RECIPES)

Section 42's sheet has Make a clip's **Recipes** and **Save as recipe** (`recipeForm`, no new kind); apply as in section 45.
A recipe's number seed applies to all N clips (said). Each job records the recipe; a changed or deleted one is said, never
refused. Page change only (gateway deploy).

## 54. Continue and Again with changes for many clips (BATCH-CONTINUE)

With clips selected **Do ▾** offers **Continue** and **Again with changes** ("2 of 5"); picture-only entries hide if all are
clips. One sheet with the single sheet's fields and recipes (empty keeps each clip's own; typed applies to all; motion
lines: section 65), one request per clip (section 43's loop), one summary, one confirm each; refused clips named, rest go on.
Receipt has **Open Queue**; Again's jobs form group `Clips again · N clips`, Continue's none. **Wire** (additive):
`params.batch` on `continue_clip`, `rerun_clip` (prepare only, no `queue`); `batch.actions` lists them for health feature
`batch_clips`; `rerun_clip` with variants and batch is `operation_unsupported`. Deploy page, gateway, PC together.
**Limits:** **Helpers** show unless a clip's info names
an engine without them (PC refuses per clip). **Tests:** `test_phone_batch_continue.py`, `phone_e2e/test_batch_continue.py`.

## 55. PHONE-RERUN: Run again for an image job

**Run again** on an image's Rework sheet (only when the PC publishes `replay`, needing gateway feature `replay_job`) replays
the recorded recipe through the desktop path: a new linked job (`compile_replay_intent`, `parent_job_id`). Changing Steps, CFG
or Seed makes it a **variation** (`compile_history_variation`; summary "original → new"); only single-stage txt2img varies,
others replay only. The PC runs `require_execution_admission` at prepare: an unregistered model or workflow version is
`not_registered` (reason `result.replay_job.why`); no "run on current version" fallback (owner decision pending). PC away:
`queue` step. Video replay unchanged. **Wire:** action `replay_job` (`EXTENSION_ACTIONS`), detail `not_registered`,
`receipt.result.replay_job`, section `replay`, settings set `replay_job` v1. Deploy page, gateway, PC together. **Tests:**
`test_phone_replay_job.py`, `phone_e2e/test_phone_replay_job.py`.

## 59. Helper LoRAs on Continue, and global prompts on a pack run (PHONE-HELPER-GLOBALS)

**Continue's helpers:** each slot "As it was", none, or a LoRA with strengths. `ContinueRequest.helper_loras` `None` = root
clip's, `()` = none (Storyboard form drops the root's), else the slots. Desktop Continue and Branch follow it. **Global
prompts:** `run_pack` settings are `settings_version` 2 with the four global prompt keys, defaulting to desktop's (clipped to 80
chars); a sent value applies to **this run only** (`overlay_current_policy`, frozen into each job; sidebar and saved prompt
never written); blank keeps desktop's. Fields are published only if `PhonePreviewHost.global_prompt_policy` is readable, else
`setting_unknown`. **Tests:** `test_phone_control_pack_globals.py`, `test_phone_helper_globals_explicit_none.py`,
`phone_e2e/test_run_pack.py`.

## 60. About this engine, and Align offers (PHONE-ENGINE)

On Make a clip, **About this engine ▸**: a chip per engine plus Follow: Approved/Experimental/Not approved, warnings, length,
last 10 finished or failed clips, ratings per category "good of rated (partly)" or "No ratings yet." No single score.
**Source** (`engine_info.py`, section and feature `engine_info`, 300 s): approval and warnings from the pickers
(`make_modes.mode_engine`, `sections_follow.engine_warnings`); latest 500 completed/failed jobs
(`JobRepository.list_recent_jobs`, `job_facts(...).workflow`); Clip Review ratings (`read_clip_reviews`,
`build_clip_review_report`); unreadable source gives empty. **Align:** only Follow (`FollowEngine.aligns`); **Align to my
picture ▸** (needs a picture) opens Follow a movement (`follow:open`) with Align on. Needs gateway redeploy. **Tests:**
`test_phone_engine_info.py`, `test_engine_info_schema.py`, `phone_e2e/test_engine_info.py`.

## 61. Idle-GPU batches on the phone (IG-5)

Queue tab: **Idle-GPU batches (N)** above Waiting: label, "Why: <reason>", state, counts, **Hold**/**Resume**, a banner under
Hold all batches; no Cancel or Approve (IG-9). Mechanics: [IDLE-GPU-100](../../work_packages/IDLE-GPU-100_idle_batch_inbox.md)
section 4. **Wire:** queue section `batches` (≤ 20; no path or prompt) and `hold_all_batches` from the desktop panel snapshot
(feature `queue_inbox`; none with inbox off). `queue_op` `hold`/`resume` take `{batch: <inbox id>}` (≤ 64 of `a-z0-9._-`;
`cancel` keeps the strict id), prepare then confirm, no sheet. A finished rating batch registers a To Rate sitting titled
with it, "Why: <reason, one line, no PC path>" first (`rating_sitting.py`; answers in `rating_tasks/inbox_answers`). Needs
gateway redeploy, then PC. **Tests:** `test_phone_inbox_batches.py`, `test_rating_sitting.py`,
`test_queue_inbox_section.py`, `phone_e2e/test_inbox_batches.py`.

## 62. Full settings on More info (MORE-INFO-2)

More info asks once on opening: `item_settings` (target `{item}`, prepare only, read-only; health feature and
`review_lists.body.item_settings`), from the job NJR, bounded. Each prompt has **Copy**; **Save as recipe** is section 23's
`recipe_save` with PC values; only **Save** saves. PC away: a line says they appear when back. Older PC/gateway or no `queue`
grant: old panel. Needs gateway redeploy and app restart. Fields and bounds: `item_settings.py` docstring. **Again with
changes on another engine:** `review_lists.body.again_engine`; `phone_control/clip_again.py` docstring.

## 63. Viewing options (GALLERY-VIEW)

`core/view.js` over a lane's items and a run grid: **List**/**Grid** (no List on run grid), **-**/**+** thumbnail size (four),
**All / Pictures / Clips** where both exist; kept per phone (`rg.view.mode`, `size`, `type`). A filter hiding all offers
**Show all**. Select all, Select waiting, Step through, Do, Keep the rest, Fix all, Rate these act on what is shown (Delete
this run takes all); a filter change deselects hidden. A Grid tile is named with the row's words, marks clips and moved
items, leaves Fix, Make video, Continue to item screen and List. A refresh with nothing new leaves nodes alone. **Tests:**
`phone_e2e/test_gallery_view.py`, `test_gallery_view_js.py`.

## 64. What the AI saw (PHONE-AI-LOOK-CHIP)

`ai_looks` (`phone_control/ai_looks.py`, `LookIndex.look_for`): newest 2,000 sent pictures, closed values, ≤ 60 KB. Normal
triage only: a lane-line chip (**AI: face? +1**, **AI: clean**); its sheet only tells; More info says the state. None for a
hidden or failed look or without a lane line. Deleting one unrated picture with findings offers ≤ 2 dashed **AI: Face?**
chips on the chip row (a tap is that normal reason, SR200-8). Needs gateway redeploy, then PC. Unrated sitting pictures may
show a chip. **Tests:** `test_phone_ai_looks.py`, `phone_e2e/test_ai_{look_chip,delete_reason}.py`.

## 65. A motion line for each picture or clip (PHONE-BATCH-MOTION)

Make N clips (Motion ideas ▸ **Each picture**), Continue and Again: the AI drafts, the owner edits, then summary and Queue
(`features/clips/lines.js`). **Wire:** `clip_batch` `params.item_motion` (`{library_id, sha256, motion}`), gated on engines
`batch.item_motion` and gateway `clip_motion`; Continue and Again set each `settings.motion`. Tests:
`test_batch_motion_lines.py`.

## 66. Files from the phone (PHONE-UPLOAD)

[Design](../../roadmap/research/phone_upload.md). `/api/uploads` (review and queue grants): start, 1 MiB pieces at an
offset (409: what is held), finish, cancel. Finish checks digest and structure, writes one `file_upload` record;
the PC reads `/sync/v1/uploads/<id>`. An answer, cancel or revocation deletes the file; else 24 h unfinished or 7 days
unanswered (`request_expired`). Caps: `upload_store.py`. Off until the PC publishes `uploads`. Stored unencrypted; logs:
id (8), size, code. **PC:** a thread fetches and checks; the applier files (`phone_uploads/`, Motion Library)
and answers. Tests: `test_phone_uploads.py`, `test_phone_file_upload.py`. **Not built:** page. **Not verified:** phone,
live.

## 67. LoRAs for a picture from a list (PHONE-LORA-PICKER)

A pack row's edit sheet and a picture's Edit prompt list the prompt's LoRAs and **Add a LoRA** (`core/lorapicker.js`). A
pick is written into the prompt as `<lora:name:weight>`; no new parameter. **PC** (`picture_loras.py`): the
`picture_loras` section is `menu_loras` per checkpoint. `run_pack` and `prompt_edit` refuse an added or changed tag
that is gone or unfit (`setting_invalid`, `settings.hint`). **Needs a gateway redeploy, then the PC.** Tests:
`test_phone_picture_loras.py`, `phone_e2e/test_lora_picker.py`. **Not verified:** a phone, live.
