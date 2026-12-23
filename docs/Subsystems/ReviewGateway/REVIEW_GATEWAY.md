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

The home screen lists one folder per source: Pipeline runs, Learning runs, Reprocess and rework, Movie clips, Test runs,
Other. The PC derives the category from the top output folder and kind (a learning output stays under Learning; any other
video is a movie clip) and sends only the id (`source`, to a gateway listing `item_source`). A rework result takes its
original's section. Items published earlier are named once from the publish ledger (`item_sources`); until then they are Other.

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

**What.** **To rate**, above the review folders, lists every rating sitting and question the owner has been asked with its
state (to rate, partly done, waiting for the PC, done, or not accepted with reason). Kinds: A/B pairs, 1-5 and yes/no scores
per clip, an N-way ordering, a pick-one question. Answers are saved per item; **Submit** is explicit and final; the PC then
writes the eval's own file and sends back the reveal.

**Navigation hook** (`static/features/rating/rating.js`): `entry(unavailable)` returns the full-width "To rate" button with
open-count badge for the home screen; on a gateway without rating tasks it hides and calls `unavailable`. Hash routes
under `#/rate` belong to ratings. Evaluation runs appear only here, never as a review folder.

**Register a sitting** on the PC (nothing else on the gateway):

```powershell
python -m tools.review_gateway_rating pairs <blind folder> --task-id <id> --title "<title>"
python -m tools.review_gateway_rating scores <blind folder> --task-id <id> --title "<title>" --pick "<value>=<label>" --pick "<value>=<label>"
python -m tools.review_gateway_rating choice --task-id <id> --title "<title>" --question "<question>" --option "<value>=<label>" --option "<value>=<label>" --recommended <value>
python -m tools.review_gateway_rating register <rating set.json>
python -m tools.review_gateway_rating list
python -m tools.review_gateway_rating withdraw <id>
```

A registration is one `stablenew.rating-set.v1` file in `%LOCALAPPDATA%\StableNew\review-gateway\rating_tasks`
(`src/video/video_eval_rating_task.py`, `register_rating_task()` from code). The sync worker
(`src/app/review_gateway_ratings.py`) publishes it, re-sends every 10 minutes, withdraws it when the file is removed; it
encodes at most four clips per cycle, one while a job runs. Sessions: [rating inbox](RATING_INBOX.md).

| Route | Use |
|---|---|
| `POST /sync/v1/rating-tasks` | `rating_task` to `{status, missing}`; 409 `task_conflict` when a used task id changes shape |
| `PUT`/`HEAD /sync/v1/rating-media/{sha256}` | rating clip and picture bytes, stored in `<media_dir>/rating/` |
| `GET /sync/v1/rating-submissions` | `rating_submission_page`: submitted, unanswered ratings |
| `POST /sync/v1/rating-acknowledgements` | `rating_acknowledgement`: applied (with reveal tables) or refused |
| `GET /api/rating/tasks`, `GET /api/rating/tasks/{id}` | the phone's list and one task with its saved answers |
| `POST /api/rating/tasks/{id}/answers`, `.../submit` | save one item; submit all |
| `GET /rating-media/{id}/{sha256}` | a task's media, enrolled `review` phones only |

Rules:

1. Only ids, text and media leave the PC: no path, file name, case id or key file. Clips are re-encoded (H.264 CRF 18, max
   1280 px) and pictures re-saved with **all metadata dropped** (StableNew clips otherwise carry workflow, backend and a PC
   path, which would also unblind the rating).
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
admission receipt, so job ids are deterministic and a restart before the answer never admits twice. While the detector
list (fixes) or model list (another model) is not loaded, or the app is busy or closing, the record is left unanswered and
asked again (a ready request is not held up by one that waits). Otherwise it is compiled against what is true then,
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
`clamped`; text made one line and cut at its field's length; an unticked attestation `attest_required`; for a phone that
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
`text` (several lines above 400 characters), `toggle` ("As the image has it" when the PC gives no value), `attest` (never
filled from last use, a recipe or a suggestion; its set opens expanded). `group: "advanced"` goes under **More**; `unit` is
shown with the label; an unknown kind is left out. `form:apply` fills the matching form and marks what it filled. The form
returns `read()`, `unticked()`, `version`; the phone does not yet send `settings_version`.

**Catalog sections** (`core/catalog.js`): `refreshSection(name)` reads `GET /api/catalog/{name}` at most once a minute, keeps
the document in `localStorage` (`rg.section.<name>`) and sends `catalog:changed` when its revision changes; 404 drops it; a
401 from any call drops all. `section(name)` reads the copy. The offline sheet takes a rework's settings from the `settings`
section when present, else from the choice catalog.

**Requests** (`core/outbox.js`, `core/ask.js`): an outbox entry with `control` posts to `/api/controls` with `{control,
target, params, idempotency_key}` and may name no item. `core/ask.js` holds what was in `features/actions/`: send with
resend, wait for the PC's answer, draw its summary (no job line when `queue_position` is `none`).


## 15. The Queue tab and `queue_op` (PHONE-CONTROL P8)

Design: `docs/work_packages/PHONE-CONTROL_phone_control_layer.md` (3.2 W9, 5.1, 5.3; owner decision Q8). Hermetic and
headless-browser tests only; not tried on a phone.

**The `queue` section** (`src/app/phone_control/sections_queue.py`, `$defs/section_body_queue`): `paused`, `held`
(`closing`, `gpu`, `backend`, `update` or empty), `running` (`stopping`, `started_at`, `stage`: video
phase, step, ETA, chain position), the first 50 waiting jobs in claim order with `queued_total`, and the last 20 finished or failed. A job is its
id, a label (pack and row, or kind), a detail (stages and checkpoint file name), whether the phone queued it and, while
waiting, its priority. No path and no prompt text. It is looked at every sync cycle while a phone has asked the gateway
for something in the last ten minutes, else once a minute, and sent on change. A cancelled job the runner still
holds is `stopping`, as on the desktop.

**`queue_op`** (`src/app/phone_control/queue_ops.py`; prepare and confirm only):

| `op` | `target` | What the PC calls |
|---|---|---|
| `cancel` (running) | `{job}` | `AppController.on_cancel_current_job` (the top-bar Stop); the prepare answers `result.queue_op.ask` |
| `cancel` (waiting) | `{job}` | `job_service_queue_batch.remove_queued_jobs`, which never touches a started job |
| `run_next` | `{job}` | `AppController.move_queue_job_to_front`: the front of the job's own priority |
| `retry` (failed only) | `{job}` | a Replay, admitted through `admit_phone_records` into `JobService.submit_njrs` |
| `pause`, `resume` | `{}` | `AppController.on_pause_queue_v2`, `on_resume_queue_v2` |

Controller calls run on the GUI thread; one it does not take within 8 s is withdrawn (`app_busy`). The summary's
identity holds the state the operation depends on, so a waiting job that started before the confirm gets a new summary
(`summary_changed`) instead of being stopped unasked. Refusals use existing codes: `choice_unavailable` (the job is not
there), `no_change`, `operation_unsupported`, `provenance_unverified`, `app_busy`, `app_shutting_down`.

**`run_next` is not a priority change.** The design says "raise to HIGH"; the queue has no operation that changes a
queued job's priority, so this moves the job to the front of its priority, behind any higher-priority work.

**The phone** (`static/features/queue/`) takes over `#/queue`, reads the section every five seconds while the tab is
open, shows waiting jobs 20 at a time, and then renders `queue.rows` (the waiting list). Cancelling the running job, and
any operation with a warning, shows the PC's summary first; the others confirm themselves. Buttons are off while one
operation is being asked and while the PC is away. Queue operations are not saved in the outbox.

**Rollout.** Gateway first (it carries the page and the schema), then restart the app on the PC. Until the PC is
updated the tab says the queue has not been sent. A PC updated first has its `queue` section refused by the older
gateway and tries again; nothing else changes.

## 16. Prompt editing from the phone (PHONE-CONTROL P2)

Design: `docs/work_packages/PHONE-CONTROL_phone_control_layer.md` (W2, Q1). Tested hermetically and in a headless browser.

**Modes.** `params.settings.mode` is `regenerate` or `rework`; without it the PC takes the first the picture allows.
**Regenerate** compiles the recorded txt2img recipe through the History variation compiler with the same seed (the recorded final seed when the recipe's was random); offered only for what that compiler can vary and what History proves made the file. **Rework** is Review's img2img of this exact picture with `prompt_mode` replace, not put into compare. Regenerate where not offered refuses `recipe_not_variable`.

**Settings.** `positive` (≤ 4,000 characters), `negative` (2,000), and per mode: regenerate `steps` (1-150), `cfg` (0-30), `seed`; rework `denoise`, `cfg`, `steps`, `sampler`, `seed` with section 12's bounds. A prompt equal to the recorded one (spacing aside) is no change; an edited one is made one line. An empty `positive` refuses `prompt_required`; an empty `negative` leaves none; a negative prompt the model does not take is shown "set by this model". File tags: section 12's rule. Settings on `prompt_tweak` and `more_like_this` are still refused.

**What the editor starts from.** A prepare's `receipt.settings` carries the recorded prompts (longer than a descriptor's `default` may be) as extra descriptor members (no schema change): `mode.default`, `mode.choices`, `mode.help` (why Regenerate is not one), `positive.value`, `negative.value`, `cut: true` when only the start fits, `negative.editable: false`. Drive and share paths are cut to their last part; a prompt's `\(` escapes stay. The `settings` catalog section has the same sets without values: `prompt_edit` (Regenerate) and `prompt_edit_rework`.

**Summary and provenance.** `changes` shows the prompt diff by comma-separated terms ("Prompt: + in the snow", "Prompt golden hour → removed") and each changed setting. The job records `phone_settings` and `phone_control` with the mode and new prompts, replacing an earlier phone job's on the source.

**Phone** (`features/prompt/`). **Edit prompt** under a picture, for a phone that may queue. "Check the changes" shows the summary; only **Queue** admits. PC away: the editor opens from the `settings` section and the prompts last read for that picture (kept for 30, dropped on revoke), or with empty boxes that keep the picture's own, and saves a `queue` step in the same outbox.

## 17. Reasons, lanes and their sections (REVIEW-LANES LANES-A)

Contract and PC authority only: **no phone screen sends or shows any of it yet, and `lane_op` is refused.** What the
gateway does with a lane (the upload hold, Gallery albums and the retention pin, LANES-B) is in sections 4 and 5. Tested hermetically; not deployed. Design:
[REVIEW-LANES](../../work_packages/REVIEW-LANES_triage_chips_and_lanes.md).

**Decision members** (`$defs/decision`, all optional): `reasons` (up to 8 ids), `note` (up to 200 characters), `lane`
`{id, action?, album? {id} | {name}}`, `lists_revision` and `pair` `{group, role}`. `POST /api/decisions` passes on only
those the phone sent. The gateway checks shape only; `lane` with `delete` and `pair.role: superseded` with `keep` are
422 `invalid_record`, and the PC refuses both again.

**The PC** (`src/review/review_lists.py`) drops a reason that is unknown, retired or wrong for the media (and a Keep
reason on a Delete) and records it; a Delete reason on a Keep stays. An unknown, retired or wrong lane becomes the
default lane (Gallery). Older phones' `tags` are mapped (`needs_fix` on a Keep is the Rework lane). The disposition row
gains `review_reasons`, `review_reason_note` (control characters and paths removed), `review_lane`
`{id, action, album}`, `review_lists_revision`, `review_reasons_dropped`, `review_lane_dropped`,
`review_album_dropped` and `review_pair`, only where there is something to say. A move is another Keep. A repeated
Delete of archived bytes appends a row when its reasons, note or pair role differ from the current one.

**Lane index** (`src/review/review_lanes.py`): `review_lane*` tables in the sync ledger file, replayed from the
evidence (the authority) and never a queue. State is derived: **started** when a job was admitted from the item since it
entered the lane (or a rating sitting lists it); **done** when a result of it was decided since then (Rework, Make
clip, Continue), Immich has it (Gallery, in its album when it named one), its sitting was submitted (Rate), or it was
marked done.

**Sections** (published only to a gateway that lists `catalog_sections` and `review_lanes`): `review_lists` (the merged
defaults and the owner's `%LOCALAPPDATA%\StableNew\Settings\review_lists.json`) and `lanes`. `lanes` holds every lane's
`count` (waiting plus started), `waiting`, `started`, `done_7d`, `pages` and its first items, and `not_on_phone`; the
rest are in `lanes/{id}/{page}` for pages 2 up to `pages` (a higher page the gateway still holds is stale). Items are
`{library_id, sha256, media, state, since, action?, reasons?, album?}`. A phone needs the `queue` grant to read any
section, so a review-only phone sees no lists.

**Rate these N (LANES-F).** `control: "lane_op"` with target `{lane, items: 1..50}` and `op: "rate_sitting"`
(`src/app/phone_control/lane_ops.py`). It takes prepare and confirm, or a `queue` step that waits for the PC. The PC
re-hashes every item (`source_changed`, `choice_unavailable` for one it did not publish) and refuses a lane that does not
offer `rate_sitting` (`choice_unavailable`). It then registers one RG-170 `scores` sitting (section 9) named
`lane-rate-<receipt id>` over the items, with the PC's criteria (Overall required; Face, Hands, Composition and Prompt
match optional; 1 to 5). The receipt's `result.lane_op` is `{task_id, item_count}`. Nothing is queued and no file is
changed. The lane index notes the sitting, so its items show as started, and as done once it is submitted.
`fix_all_summary` stays reserved (`operation_unsupported`).

**Stage groups (LANES-H).** A job that runs txt2img → ADetailer (→ upscale) writes one image per stage for each picture;
those images are one group, the last stage the final (`src/review/stage_groups.py`). The phone reviews them together
(LANES-I, section 24).

- **PC.** The manifest carries `stage_group` `{group, order, of, role, stage_path}` to a gateway listing
  `item_stage_group`. `group` is the first 16 hex of the SHA-256 of the job id and the name of the chain's first image,
  so each picture of a `batch_size` job is its own group and no id leaves the PC. The place comes from the image's
  embedded metadata and the job's NJR snapshot, never the file name. A single-stage job, an unmatched chain and a job
  that failed or was stopped make no group. An earlier version waits while its job runs. Items published before are
  labelled once through `item-sources` (entries may carry `stage_group`); nothing is published again.
- **"Final only".** Phone review → "Earlier stage versions" on the desktop (default "Pair them with the final"). With
  Final only, earlier versions are not published (ledger state `earlier_version`) and the undecided ones already sent
  are withdrawn once through the withdrawals route (not a decision; decided ones stay). Turning it back publishes the
  held-back ones; withdrawn ones stay purged on the gateway.
- **Gateway.** Only `?groups=1` on `GET /api/runs`, `GET /api/runs/{run_id}` and (LANES-I) `GET /api/sections` groups;
  the sections' counts then count a group once, to review while any member is. An entry is then the latest-stage
  member's item plus `group` `{id, kind: "stage", stage_path, of, members}` (every member present, in stage order, each
  with its own `state`, `decision` and `stage_group`); a group with one member present is a plain item. An ungrouped
  result shown beside its original (`compare`) gets `group` `{kind: "parent", members: [original, result]}`. The
  stream lists an entry while any stage member is undecided or refused; the run list counts a group once (kept when any
  member is kept, deleted when all are) and shows its final as the cover. Without `groups=1` nothing changes.
- **Decisions.** One ordinary record per member with `pair` `{group, role}`; `superseded` (set aside) is a Delete only.
  The PC applies it as any Delete (archive move) and its row's `review_pair` gains `stage`, `order`, `of`,
  `stage_path` and, when another member's current decision is already a Keep, `chosen` (that file's SHA-256). Send
  the Keep before the set-aside Deletes so `chosen` is filled.
- **Learning** (design section 7): a group decided together is one unit, kept when any member is kept and deleted only
  by Neither; a set-aside version is never a dislike (LEARN-JOIN, the recommendation engine's soft scores and the
  Operator site's native review skip it). `src/learning/stage_picks.py` counts "which version you kept" per stage path
  and ADetailer profile (read-only; not shown in a window yet).

**Rollout.** All additive; `schema_version` is unchanged. Deploy the gateway first, then update and restart the PC app.
A gateway without `review_lanes` gets neither section. The phone page is unchanged.

## 18. Clip lab (PHONE-CONTROL P4)

Built and tested hermetically and in a headless browser; not deployed, not tried on a phone, no clip made on the GPU.
Design: [PHONE-CONTROL](../../work_packages/PHONE-CONTROL_phone_control_layer.md) W5, owner decisions Q5 and Q6.

**Engines section** (`engines`, `src/app/phone_control/sections_engines.py`): the Prompt-only motion engines of the
shared Make-mode table (`src/video/make_modes.py`) that the phone can fill, the recommended one first. Each entry is
`{id, label, approved, experimental, needs_show_experimental, recommended, attest: {version, text} | null, warnings,
length: {min_s, max_s, default_s, default_frames, fps, presets_s, presets_frames}, supports, motion_presets}`. Driving
video, end-image and retired engines are not offered. A gateway without this definition answers 422 and the PC tries
again later; the phone then keeps today's screens.

**Settings** (shared keys, `settings_version` 1):

| Action | Keys | Compiled as |
|---|---|---|
| `make_video` | `workflow_id`, `duration_seconds`, `preset`, `motion`, `prompt`, `seed`, `smooth` | The Video Workflow tab's Prompt-only form, from the same suggestion, preset and motion-intent functions; equal values give the desktop's job (`tests/gui_v2/test_phone_clip_parity.py`). With no setting and no variant, the action is what it was. |
| `rerun_clip` | `preset`, `more_motion`, `less_motion`, `duration_seconds`, `motion`, `prompt`, `seed` (`keep` is the clip's own) | V1's re-run with tweaks on the finished clip's own job; the new job names it as parent. |
| `continue_clip` | `prompt`, `negative`, `motion`, `frame`, `frame_s`, `duration_seconds` (section 34) | V1-6's continuation. Without a length it is the source clip's own; with one, the engine's nearest legal one. Words not sent and helper LoRAs are the clip's (CONT-1). Still never left waiting. |

A length outside the engine is clamped and marked. Smoothing is on unless turned off (section 28), as on the desktop. A re-run of a driving-video clip is offered only where the desktop would
reuse the prepared driver; one that needs preparing again is `operation_unsupported`.

**Variants** (`make_video`, `rerun_clip`): one key, 2 to 4 values. Compiled together, one seed (unless the seed is
what varies), admitted by one `submit_njrs` call. Two that would run the same clip are `no_change`. Each job carries a
named `stablenew.batch.v1` descriptor (`Clip variants: <what varies>`), so History's batch tools see one Video
Workflow batch and the inbox shows one group: the publisher now reads a clip's batch from its run manifest. The varied
value is the first of the job's recorded phone settings, which More info and the compare view show.

**LTX-2.5.** No tick: the licence is accepted once (`VIDEO_PIPELINE.md` 1.1.1) and `engines[].attest` is null. A
`licence_attestation` from an older page is dropped. The offline form never offers an engine that needs "Show
experimental".

**Phone** (`static/features/clips/`): Create > **Clip lab** (pick a picture), the sheets behind **Make video**,
**Continue clip** and **Again with changes**, and the variants compare (side by side or flip, Keep or Delete each,
Keep all). Everything stays as before until the PC has published `engines`. With the PC away, Make video and Again
with changes use the RG-160 waiting sheet.

**Not built:** **Rate blind** on a variants group (design W5, Q5 "blind optional"). The closed `control` list has no
member for it, and a blind sitting also needs the group's clips kept out of the inbox.

## 19. Triage chips, rescue and batch select on the phone (REVIEW-LANES LANES-C)

**Not checked on a phone or staging** (headless Chromium, loopback gateway). Design:
[REVIEW-LANES](../../work_packages/REVIEW-LANES_triage_chips_and_lanes.md) §3.1–3.4, 3.6.

**When it shows.** Only with the PC's `review_lists` section (needs the `queue` grant, a gateway listing `review_lanes`
and a PC with LANES-A). Without it: six reason tags above the choices, decisions carry `tags` only. The phone asks
on the Review home and on opening triage, at most once a minute, never waiting.

**The chip row.** After Keep, Delete or ★ (swipe or tap) the stream moves on; the row shows that item's chips.
It is **two thin full-width lines** under the picture: thumbnail, verdict and lane, the lane's workflow
button (**Fix ▸**, **Make video ▸**, **Continue ▸**) and ×; then the chips, scrolling sideways. The band stays when
empty, so the picture never moves and keeps three quarters of the height under the header at
375 x 812 and 412 x 915 (owner, 2026-11-29; design 3.1a). In a compare it lies over the bottom of the pictures. One
group shows at a time:

- after a Delete: a typed-reason line (≤200 characters; kept as `other` with its `note`), then the media's Delete
  reasons, several at once;
- after a Keep: the media's lanes, one at a time; with none chosen the PC's default lane (Gallery) applies; **Gallery ▾**
  opens the album picker; **Why? +** swaps in the Keep reasons (**‹ Lanes** swaps back);
- a hidden, retired or system entry (`done`) is not offered.

The row stays until the next decision, Undo, × or leaving Review; at the end of a run, over the grid.

**Item actions are in their workflow** (owner, 2026-11-29), none under the picture. **Rework**
opens the Rework sheet (Fix face, Fix hands, Fix both, More like this, Another model, Aspect ratio, Add words, Edit
prompt); **Make clip** one with Make video; a clip's **Continue** one with Continue clip and Again with changes. The
sheet shows the just-decided item it acts on; the row's ▸ reopens it; a rescue only parks the item. Without the lists the band is the six tags, then **Rework ▸** and **Make clip ▸** (a clip:
**Continue ▸**) for the item on screen. The sheets render the `item.tools` slot with `place` (`rework`, `clip` or
`continue`); a compare or a lane's item renders it without one and keeps the whole row. Delete, Favorite and Keep are
the bottom row, Undo a thin strip under them.

**The held record.** While held for Undo, a chip or typed letter changes that record (`amendHeld`,
`core/outbox.js`): same idempotency key, nothing extra sent; the hold restarts, never beyond 30 s from the decision.
Later it sends a new decision, also held: the gateway replaces the first if the PC has not fetched it, else
the PC applies a re-decision. Undo takes back the decision and its chips. Without a chip a decision is sent as before;
chips add `reasons`, `note`, `lane` and `lists_revision`.

**Rescue** (owner decision D3). A Delete reason with a rescue puts **✚ Fix hands instead?** (Fix face, Fix both for Face
and Hands, Rework on the desk, Continue for a clip's Wrong length) first in the row. It turns the held Delete into a
Keep in that lane with the action preselected, keeps the Delete reasons and queues nothing.

**Albums.** The 5 this phone chose last, the PC's, then **New album…** (1 to 80 characters, no `/`, `\` or
control characters; a name the PC lists is sent by its id). **Run album only** clears it.

**Batch select.** In a run's grid a long press starts select mode; taps add or remove; **Select all**, **Select
undecided**. **Delete ▾** and **Keep ▾** open the same chips (without lists, the old tags), then **Apply to N** (at most
500): N ordinary decisions in one Undo. Items sent for rework are left out; Keep leaves a favourite one. Keep the rest
and Delete this run are unchanged.

**For LANES-D:** slot `review.home` (after the folders), bus topics `item:suggest`, `decision:held` and
`decision:undone`, and `core/lists.js` (chips, album picker, selection sheet).

**Known limit.** Cached lists can outlive a PC rolled back past LANES-A, which refuses the new members: the
decision is refused and made again.

**Staging.** `tools.review_gateway_stage seed` also publishes default lists and one album, "Staging
album", to a gateway listing `catalog_sections` and `review_lanes`.

## 20. AI help on the phone (PHONE-CONTROL P7)

Design: [PHONE-CONTROL](../../work_packages/PHONE-CONTROL_phone_control_layer.md) 8 (W8), Q7.

**Ask**: `control: "assist"`, target `{item}`, prepare only, never saved for an away PC. `params`: `ask`
(`rework_advice`, **What next?**; `prompt_rewrite`, **Suggest**; `motion_ideas`, section 26; `phone_action`, **Say what
you want**; `slot_proposal`, section 21), `for` (the form's descriptor set, all that may be suggested, or `say`),
`settings` (changed values, edited prompts) and `text` (the owner's words, `rework_advice` and `phone_action` only: one
plain line, 300 characters; a file tag is `setting_invalid`).

**On the PC** (`assist.py`): code makes a line per offered setting (label, bounds or choices, recorded and tried value;
a known prompt as "words to add at its end"). These, the prompts and owner's words make `rework_advice` (1 to 3 changes,
keys from those lines). No picture is sent; `ai_assist.submit` (single-flight) sends, yielding to
generation.

**Say what you want** (`assist_say.py`): the PC lists the item's actions, less what its model cannot do, plus `none`;
one id is picked, else failure; `rework_advice` (`first_run`) may add settings it quotes (`asked_settings`), all in
300 s. The answer adds `action`, `offered`, 0-3 `suggestions` (cards: a tap fills) and, if the second
question fails, `unavailable`. Asking changes nothing.

**The saved look** (SR200-9): `advice_findings` adds the picture's saved findings its owner may see as unverified closed `(category, region)` pairs, no new look; hidden, refused, missing
or clean looks, clips and unreadable records add nothing. `action_summary.lines` then says "Used what the AI saw: hands,
bottom left (unverified)". **What you keep** (`assist_kept.py`): up to six closed sampler, steps and CFG lines about an
image's model, from the last-built digest (memory only), on same-model forms.

Answers are **checked** against descriptors: unknown keys, disallowed or unchanged values and several numbers
("7 to 9") are dropped, out-of-bounds numbers clamped and marked, text kept to one plain line (a file tag drops it). A
rewrite suggests `positive` (and a changed `negative`).

**Timing.** An unanswered record is asked again each sync. Another AI request gets 90 s, the answer 300 s,
then cancel. The same ask within a minute repeats its suggestions, never a refusal.

**After a refusal** (never by itself; not `motion_ideas`): where the desktop would offer one and
the gateway lists `assist_retry`, `result.assist.retry` is `uncensored`. The press sends `params.retry`; the PC resends
that request under a new id, approval rechecked, no local fallback. A forgotten (15 minutes), changed or
unapproved ask ends `retry_gone`: nothing is sent.

**Answer**: `applied`, `job_count` 0, `queue_position` `none`, with `receipt.result.assist`
(`control_result_assist`). **Nothing is queued**. A failure is `action_unavailable` / `assist_unavailable` with
`unavailable`: `not_set_up` (no service, not installed or enabled, integrity or outbound attestation), `cannot_load`
(memory), `generating` (a job runs, or it yielded to one), `busy`, `timed_out`, `worker_away` (lost or silent;
`timed_out` without `assist_ready`), `no_answer` (malformed or unframeable), `refused` (by the model) or
`nothing_usable`.

**AI readiness** is section `assist` (`{state, say?}`), built every 15 s from the app's monitor and queue
for a gateway listing `assist_ready`; `say: true` (the box) needs `assist_say`. `state`: `ready`,
`working` (an ask runs), `checking`, `generating` (only the PC's own AI, which yields), `pc_only` (worker away; the
PC's AI answers, reading no pictures), `away` or `off`; buttons stay.

**The phone** (`features/assist/`): **What next? ✦** under each settings form about a picture or clip and
**Suggest ✦** in the prompt editor, none on the review screen. Answers draw under the form, never over a picture: each
change, why and **Apply** (`form:apply`, `note: from_ai`, marked "suggested"; a one-item clip form sets all it has and
names what it cannot). Queueing records `assist: {suggestion_id}` in `phone_control` provenance. **Try with the
uncensored model** sits beside **Ask again**; wait and answer name it. With the PC away nothing is sent. **Say what you
want ✦** (`features/say/`, workflow sheets and **More info**) opens the picked action's own form, filled the same way
(words-only forms: **Use my words**; nothing suggested: it says why); `none` lists what the phone can do.

**Keeping** (`core/aiask.js`): a line by the buttons gives the state or "PC away". Closing
a sheet stops nothing: the phone keeps each form and picture's last ask (20, 24 h, wiped with the pairing), shows an
unseen answer on reopening and a seen one behind **Last answer ▸**. **Clear**, **Stop waiting** and a read refusal forget
it.

## 21. Running a pack from the phone (PHONE-CONTROL P3)

Design: [PHONE-CONTROL](../../work_packages/PHONE-CONTROL_phone_control_layer.md) W3, W4; owner decisions Q2, Q3.
Tested in code and a 375x812 headless browser; not on a phone.

**Sections** (`sections_packs.py`; `$defs/section_body_packs`, `section_body_pack`). The Operator Site's JSON packs
(`SitePackCatalog`), at most 100. `packs` lists `{id, label, digest, row_count, pages, rows}`, a row
`{index, label, positive, has_negative, cut?}` with the start of its words; `pack/<id>` and `pack/<id>/<n>` hold rows in
full (`{index, positive, negative, loras, embeddings, cut?}`; at most 200, numbered as `prompt_pack_rows`). Text is cut
to fit (`truncated`), LoRAs and embeddings are counted, never named, and paths cut to their last part. The id is 16 hex
of the name's SHA-256, the digest the file's. Read once a minute, sent on change (all every ten minutes), so the screen
works with the PC away.

**`run_pack`** (`run_pack.py`; prepare and confirm, or `queue` for an away PC). Target `{pack, digest}`; params `rows`,
`row_edits` (`{"<row>": {positive?, negative?}}`), `row_slots` (below) and `settings` (set `run_pack`, version 2):
`model`, `vae`, `sampler`, `scheduler` (the backend's lists), the Site's `NUMBERS` (sizes to a multiple of 8),
`loop_count` (1 to 16), `adetailer`, `upscale`, global prompts (section 59). PMF-2 `pack_settings`: settings a family does
not use are hidden, kept, not sent.

`PhonePreviewHost.compile_pack` is the Site's compile (desktop settings, pack config, Preview) with the
overrides, stages, `row_override` / `matrix_override`. Equal values give the Site's jobs. **The
pack file is never written** (Q2), nor the desktop's settings (Q3). Out-of-bounds numbers are clamped and marked.
Refusals: `choice_unavailable`, `source_changed`, `setting_unknown`, `setting_invalid` (over 4 new slots),
`prompt_required`, `operation_unsupported` (txt2img off), `size_unsupported` (over 250 jobs or 64 variations in a
row), `app_busy`. The summary lists rows, checkpoint, size, changes, slot values. Jobs are `promptpack` phone
jobs admitted once (`admit_phone_records`) with `phone_control` provenance.

**Variations for this run** (`pack_variations.py`; gateway feature `pack_variations`). `row_slots` is
`[{row, name, values}]`: all the values of a pack slot, or of a new one whose `[[name]]` is in the row's words. A varied
row compiles with the pack's matrix plus these, its limit set to the count, so none is cut. An unchanged row runs as
before: a pack with no stored limit takes the desktop's max variants (default 1). All the pack's slots multiply a varied
row, used or not, as on the desktop. `matrix_expansion` records `run_only` and `slots`. The pack's first page carries
`slots` (`{name, count, values, fixed?}`) and `plain_variations`.

**Asking** (`pack_ask.py`): `assist`, `ask: slot_proposal`, `for: pack_row`, target `{pack, digest}`, params `row`,
`text?` (the wish) and `settings.positive?`. A row using slots asks for more values (`slot_variety`), else a new slot
(`slot_proposal`). The desktop's judges decide and repair nothing; `result.assist.variations` is
`[{name, values, positive?, why?}]`. Nothing is applied without a tap.

**Phone** (`static/features/create/`). Create lists the packs; a pack's screen has row ticks, **Edit words** (prompt,
negative, variations: chips, values or slots typed by hand, or **Ask the AI for variations**), the settings, the job
count (`2 rows × 6 variations × 1 batch run = 12 jobs`) then **Check with the PC**, its summary and **Queue**.
With the PC away: **Queue for later**. Edits last while the app is open.

**Rollout.** Gateway first, then the PC; an older one shows no variations.

**Not built.** Saving words or variations into the pack; recipes on the pack screen (P5, `form.tools`).

## 22. Learning tests from the phone (PHONE-CONTROL P6)

Built and tested hermetically and in a headless browser (375 x 812); not deployed, not on a phone, nothing
generated. Design: [PHONE-CONTROL](../../work_packages/PHONE-CONTROL_phone_control_layer.md) section 7 and W7. The
Learning side is `docs/Subsystems/Learning/LEARNING.md` section 3.21.

**Controls** (`src/app/phone_control/learning.py`; prepare and confirm, or a `queue` step that waits for the PC):

| Control | Target | Params | What the PC does |
|---|---|---|---|
| `learning_experiment` | `{item}` | `variable` (`cfg_scale`, `steps`, `sampler`, `scheduler`), `values` (2 to 8), `images_per_value` (1 to 4) | **Test a setting** on the picture's own recorded txt2img recipe, the same seeds for every value |
| `learning_proposal` | `{proposal}` | none | one of `EvidenceProposalPlanner`'s current proposals for the Learning baseline's checkpoint, as the catalog's Queue Selected |

Both compile through `src/learning/phone_experiment.py` with the Model Evidence catalog's own compiler
(`compile_qualification_state`) and are admitted through Learning's admission
(`QualificationBatchService.admit_entry` and `submit_experiment_jobs`), reached through the Learning tab's service.
The jobs keep the phone's identities: `admit_phone_records` derives them and checks for a receipt as always, then hands
the records to that admission (`CompiledAction.submit`) instead of calling `submit_njrs` itself. The prepare freezes
the test once (Build Preview) and saves the frozen draft in the Experiment Library; every later prepare and the confirm
compile that draft, so the summary and the admission agree. The same test asked for again (same picture, variable,
values and pictures) is that draft; once queued it is `no_change`.

- A number is a sweep Learning can make (from, to and step, two decimals); uneven values are `setting_invalid`, values
  outside Learning's bounds are moved to them and said so, and they are tested lowest first. A choice must be in the
  PC's current list (`choice_unavailable`).
- The picture's job must be proven by History (`provenance_unverified` otherwise), looked up by the job id the
  picture carries. A picture of any later stage can be picked: the test varies the txt2img stage under it, and the
  summary says which stage was picked and which are not repeated (`src/app/phone_control/learning_source.py`).
- A picture a later job made from an earlier one (a fix or rework) is followed back, wherever each earlier picture now
  is (the output folder or its discard archive), to the txt2img job that began it. With none to be found it is
  `recipe_not_variable`.
- The seed, variation seed and sent settings (sampler, scheduler, steps, CFG, size) are the ones the job's recorded
  result says that txt2img picture was made with (`src/learning/phone_source.py`); the queued record is not enough (a
  pack job is queued with seed -1). The variation seed is kept when one was used and recorded.
- Every refusal of a picture carries plain words in `receipt.result.learning_experiment.why`.
- The phone's pickers offer, of a job's stage versions, the kept one (else the latest not deleted), kept pictures
  first. A deleted picture is not offered: its file has left the output folder (`unknown_item` if asked anyway).
- Model policy, the baseline and the frozen seed policy are Learning's own checks: a model Learning cannot test is
  `compile_failed`. Without the Learning tab there is nothing to offer (`control_unavailable`).
- `receipt.result.<control>` is `{experiment}`, the Experiment Library id (a refusal's is `{why}`).

**The `learning` section** (`section_body_learning`, built every two minutes, sent when it changed): `model` (the
Learning baseline's checkpoint), `variables` with Learning's bounds or the PC's current choices (a name with a slash is
left out), `limits`, up to 20 runnable `proposals` (`{id, title, why, variable, values, job_count, images}`), the 20 most
recent `experiments` with their lifecycle `state`, derived `outcome`, `images`, `rated`, `phone` and `rate` (the
sitting's task id), and Learning's `objectives`. No path and no prompt text.

**Rating.** Building the section also registers, once, an RG-170 `scores` sitting (`learn-<hash>`, section 9) for each
phone test whose jobs have all ended: its pictures shuffled, Overall 1 to 5, the value each was made with only in the
reveal key. Its adapter is `learning_rating` (`src/learning/learning_rating.py`): each score goes through
`LearningController.record_rating` on the saved experiment, so it is an ordinary `learning_experiment_rating` (frozen
snapshot by hash, executed configuration, seed read-back) that the Learning tab, recommendations and LEARN-JOIN read.
All or nothing: a changed picture is `clip_changed`, a picture already rated with another score `already_rated`; the
same scores again write nothing. The reveal shows each value's mean. The registration file format is unchanged.

**Phone** (`static/features/learn/`): Create > **Learning tests** lists the proposed tests (with their "why") and the
recent ones (state, rated count, outcome, **Rate**), and **Test a setting on a picture** picks a recent picture. A
rework sheet's or the prompt editor's settings also offer **Test a setting** for their picture. The picture view gains no
row (owner rule: controls never crowd the picture), which differs from the design's item-view button. The builder (S8)
offers Vary, From / To / Step or the names to tick, and Pictures per value, with the picture and job counts; the PC's
summary comes before **Queue**. With the gateway out of reach the test can **Wait for the PC** (a `queue` step).

**Rollout.** Gateway first (it carries the page and the schema), then restart the app on the PC. Until then the Create
card does not show. `python -m tools.review_gateway_stage seed` publishes a sample `learning` section whose phone test
opens the seeded sitting.

## 23. Recipes (PHONE-CONTROL P5)

Tested hermetically and in a headless phone browser only. Design:
[PHONE-CONTROL](../../work_packages/PHONE-CONTROL_phone_control_layer.md) W6 and section 6, owner decision Q4.

**One store.** A phone recipe is a generation profile. An **image recipe** is a Custom profile
(`GenerationProfileService.save_custom`, `profiles/custom/<id>/rNNNN.json`) bound to its source picture's model, so
the desktop's model picker lists it too. Its Base Generation values (sampler, scheduler, steps, CFG,
size, VAE) are profile settings; the rest (denoise, an ADetailer pass's values) are the revision's
`phone_values`, an additive profile schema 1 key older readers ignore and desktop profiles never write. A
**clip recipe** (engine, length, motion preset, motion words, prompt, seed, smoothing) sits beside them in the same
store and layout, `profiles/video/<id>/rNNNN.json` (`src/generation_profiles/video_recipes.py`), immutable per
revision. A phone save never changes the desktop's selection. Clip recipes have no desktop picker yet.
A saved motion prompt (section 26) shares the shelf (`GenerationProfileService.video_recipes`: `list_latest`, `load`,
`save`, `delete`): a clip recipe for `make_video` (or `rerun_clip`) with values `motion` and optional `preset`, its
origin in its own `provenance` keys (`surface` sets the section's `source`).

**`recipes` section** (`src/app/phone_control/sections_recipes.py`, `$defs/section_body_recipes`): up to 200,
newest first, each `{id, revision, name, kind: image|clip, target, applies, values, settings_version, updated_at,
source: phone|desktop, model_label?}`. `values` use the `target` form's keys; `applies` lists the forms sharing
them (Rework, Aspect ratio and Edit prompt's rework; each fix alone; New pictures, Edit prompt and Run a pack; Make a
clip and Again with changes; Continue clip). A profile saved in the desktop picker is target `txt2img`. `model_label`
is the checkpoint name's last part. Rebuilt every 30 s, sent on change and on the next sync cycle after a
`recipe_save` or `recipe_delete` writes the store (`SectionSource.due`), so the asking phone lists it at once.

**`recipe_save`** (target `{recipe: null}` for a new one, `{recipe: id}` for its next revision; prepare, confirm or
queue): `name` (1-60 plain-text characters, no `/` or `\`), `for` (a form), `values`, `settings_version` and,
optionally, `item`: the picture or clip whose own settings are saved, with `values` laid over them. The picture is
re-hashed (`source_changed`); its recorded values for the form come from its metadata (never its seed), and its
checkpoint binds the recipe. A clip's own engine, length, preset and motion words come from its job. Every value is
checked against the PC's current set for the form (`setting_unknown`, `setting_invalid`, clamped and said); a
confirmation tick is never saved. An image recipe with no picture and no earlier revision is `operation_unsupported` (it
needs a model); a recipe keeps its form (`setting_invalid`) and its model; a desktop profile may only be renamed. Saving
under an existing recipe's name for that form (and, for a picture, that model), any case or spacing, makes its
next revision ("Updates “…”", title "Update recipe"), never a second one; the same name for another form is another
recipe. Nothing is queued: the confirm applies it, once per receipt id, and answers `result.recipe_save` `{recipe {id,
revision}, name}`.

**`recipe_delete`** (`{recipe: id}`) removes a Custom profile or clip recipe and answers `result.recipe_delete`
`{recipe, deleted}`. A Learning or Research profile is `operation_unsupported`; one that is gone is
`choice_unavailable`. What a recipe made keeps its own settings.

**Used on an action.** A form filled from a recipe sends `recipe {id, revision}` (section 13). The PC resolves it
again; the summary says "From recipe “…”.", that it changed since (the sent revision's values are used), or that it is
gone; its changed settings are marked `from_recipe`. The job's `phone_control` provenance records it.

**Phone** (`static/features/recipes/`): More › **Recipes** lists pictures and clips; each recipe's screen has **Rename**
and **Delete** (each shows the PC's summary first). Under every settings form (`form.tools`) and in the clip lab's three
sheets, **Recipes (N) ▾** lists that form's recipes (for a picture, its model's); a tap fills the form, marks it ("from
recipe") and names it in the request. **Save as recipe** opens in place (the sheet stays) and sends the form's values at
send time, with the picture or clip. After a save or refusal the same button opens a new form, so one sheet saves recipe
after recipe; it closes the form only while unsent. After a save the phone rereads the `recipes` section every 2.5
s, up to 40 s, until it lists the saved revision; every Recipes list on screen is redrawn when the section changes
(owner report, 2026-11-29). With no answer it can wait for the PC (a `queue` step). Without the `queue` grant none of it
shows. `core/controls.js` passes `recipe` on `form:apply` and the form returns it (`recipe()`); the rework and prompt
sheets send it.

**Rollout.** Gateway first (page and schema), then restart the PC app; Save as recipe waits until then.

**Staging.** `python -m tools.review_gateway_stage seed` also publishes five sample recipes (three for the fixtures'
model, one from the desktop; two clips).

## 24. Stage pairs on the phone (REVIEW-LANES LANES-I)

Design section 3.9. The phone asks every run, the review stream and the home counts with `?groups=1`, so a job's stage
versions of one picture (txt2img → ADetailer → upscale, img2img → ADetailer) are **one** stream item, one grid tile
(with a small badge: the number of versions) and one count. A gateway with no `stage_group` on its items (an older
PC, or "Final only") gives plain items, as before.

**The view.** A group opens straight in the compare view (side by side, flip or slider, as a rework does), the final on
the right and the version before it on the left. With three or four members a **member strip** (`txt2img`,
`+ADetailer`) picks the left version; it shares the line of the view toggles, which scrolls sideways, so the picture
keeps its room. Owner, 2026-11-29: the pictures get at least 75% of the height under the header (checked at 375 × 812
and 412 × 915), so the status line is thin and the per-item actions (Fix face, Add words, …) open in a sheet from
**⋯** on it, in both compare views. The choices sit in the one action row at the bottom: **Neither**, **Keep this** (the left
version), **Keep both** (Keep all for three or four), **Keep final** and **★** (the final as a favourite). Swipe right
is Keep final, left is Neither, up is ★; in the slider view a drag that starts on the divider moves it, and in flip a
tap flips.

**The records.** One ordinary decision per member, with `pair` `{group, role}`, Keeps first (so the PC can name the kept
member on each set-aside Delete):

| Choice | Kept | Set aside / deleted |
|---|---|---|
| Keep final (swipe right), ★ | the final, `chosen` (★: favourite) | the others: Delete `superseded` |
| Keep this | the left version, `chosen` | the others: Delete `superseded` |
| Keep both / Keep all | every member, `both` | — |
| Neither (swipe left) | — | every member: Delete `neither` |

One Undo takes the whole group back. `core/groups.js` builds these records for the compare, the chip row, "Keep the
rest" (Keep final on each group; only members still to review are decided), "Delete this run" and batch select (Keep:
the final in the chosen lane, the others set aside without it; Delete: every member with the chosen reasons). Neither
warns as a Delete does; setting an earlier version aside does not.

**Chips.** The row after a group decision edits every member's held record: Delete reasons after Neither go on every
member; a lane and Keep reasons go on every kept member; **Why not the other? +** puts Delete reasons on the versions
set aside. Rescue after Neither (**✚ Fix hands instead?**) keeps the final in its lane and sets the others aside with
the same reasons, moving the Keep before them in the queue.

**A rework or desk reprocess pair** (PHONE-FAST d, k) gains **Neither** (both deleted) beside Keep original, Keep rework
and Keep both. Its records carry no `pair`: a pick there stays an ordinary Keep and Delete, as before.

**Staging.** The seed adds a two-stage and a three-stage group in the run `20260101_140000_stage_pairs` for a gateway
that lists `item_stage_group`.

## 25. The Lanes view on the phone (REVIEW-LANES LANES-D)

Built and tested in headless Chromium against a real gateway on loopback; **not yet checked on a phone or on staging.**
Design: [REVIEW-LANES](../../work_packages/REVIEW-LANES_triage_chips_and_lanes.md) sections 3.5, 3.7 and 3.8. The code
is `static/features/lanes/`, plus a listener for `item:suggest` in `static/features/actions/`.

**When it shows.** Only on a phone with the `queue` grant that holds both the PC's `review_lists` and `lanes` sections.
Without them Review home is as before. The phone asks for `lanes` while Review home is drawn (at most every 20 s), and
for a lane's later pages (`lanes/{id}/{page}`) when that lane is opened.

**The Lanes screen** (`#/lanes`, its own tab next to Review since PHONE-NAV, with the lanes' total, Finished not
counted, as the tab's count; Review home has no lanes since PHONE-UX-17C): one row per lane with "N waiting · N started · N finished this
week", and how many are on the desk only (`not_on_phone`). **Finished** is the system lane that Mark done moves to.

**One lane** (`#/lanes/{id}`): **Waiting**, **Started**, and **Finished this week (N)** folded. A row shows the item's
thumbnail, its reasons and the lane's action ("Hands · Fix hands", "Anatomy · on the desk"). A waiting row whose lane
suggests a phone action has **Fix ▸** (Rework), **Make video ▸** (Make clip) or **Continue clip ▸** (Continue): it opens
the existing action sheet (RG-140 prepare, KNOBS Adjust, confirm) through `item:suggest` with `open: true`, which
`features/actions` listens to. **Select**
turns the rows into a selection, with **Select all**, then **Move to…**, **Mark done** and **Delete** for up to 500.

- **Fix all N ▸** (Rework, at most 50): one `prepare` per waiting item (Fix face, Fix hands or Fix both, with the settings last used for it), then **one** combined summary (job counts, changed settings, each warning once); **Queue N** sends N `confirm`s, each naming its prepared record and summary revision. One refused with `summary_changed` is not queued; its **Check ▸** asks for it alone. Items the PC cannot fix are listed with its reason; pickers are left to each item's sheet. Shared with Do ▾ > Fix face / Fix hands / Fix both (section 43).

**An item** (`#/lanes/{id}/{library_id}`): the picture fills at least 75% of the screen below the header (owner,
2026-11-29; checked at 375 x 812 and 412 x 915), then one row of choices at the bottom: the lane's suggested action
(**Fix hands ▸**, which opens its sheet), **Move to…**, **Mark done** and **Delete**. Per-item actions are not shown on
this screen; they live in their sheets. Undo stays in its strip under the choices.

**The decisions.** A move is a Keep with the new lane; Mark done is a Keep into `done`; Delete is an ordinary Delete with the reason chips (and `delete.warn` warnings). Each keeps the item's reasons unless new ones were chosen, and is one `decideUndoably` call, so Undo takes back a whole selection.

**Offline and not yet published** (design 3.8). The phone remembers its own moves (`rg.lane-moves`) and lays them over the cached section: the item shows in its new lane and the counts follow, with "N moves not yet sent" in the outbox and "N moves waiting for the PC" once sent, until the PC's next `lanes` shows them (or 15 minutes pass). Undo forgets a move; a refused one is dropped.

**Not built:** a lane's own "Make clip all" or "Continue all"; a desk-only item is counted, never listed.

**Staging.** `python -m tools.review_gateway_stage seed` also publishes nine lane images (`stage-lane-01` to `-09`, run `20260101_150000_stage_lanes`) and a `lanes` section built by the PC's `lane_documents`: Rework with three waiting, one started, one finished and one on the desk only; Make clip 1, Rate 2 and Later 1. They are also undecided review items. Staging has no PC, so Fix all and Rate these N wait for an answer there.

## 26. Motion ideas in the clip sheets (MOTION-PROMPTS)

Tested with fakes in a headless browser. Design: [PHONE-CONTROL](../../work_packages/PHONE-CONTROL_phone_control_layer.md) section 8.1.

**One shared list** (`src/video/motion_prompt_ideas.py`, via `src/app/motion_prompts.py`) for the phone and the
desktop's **Motion ideas ▾**:

- **Saved**: P5's clip recipes that hold motion words. A star saves one holding only `motion`, never twice.
- **From kept clips**: motion phrases of clips kept or rated 4 or 5, read from the Learning evidence file and the
  clip's frozen NJR (`video_workflow.motion_intent.motion_phrase`). Ranked by clips that worked, then
  `(worked + 1) / (tried + 2)`, then the newest verdict; ≤ 30.
- **Suggested**: the AI Assist kind `motion_ideas` (1-3 one-line phrases of ≤ 300 characters for one reduced
  picture; needs the remote vision model), styled on saved, then kept, phrases (`AI_ASSIST.md` section 14).

**The section** `motion_prompts` (`section_body_motion_prompts`): `{can_save, saved: [{text, name, id, revision}] (≤
50), kept: [{text, kept, tried, rating?}] (≤ 30)}`, ≤ 60 KiB, built every 60 s, published by the `assist` handler.
`can_save` is false on a PC without P5's store.

**The AI ask** is section 20's `assist` with `ask: motion_ideas`, `for` `make_video`, `rerun_clip`, `continue_clip`
or `branch_take`. The PC reads the picture, a clip's last frame or (`branch_take`) its take's start frame, and the prompt.
Answer, recheck and refusals are section 20's, each suggestion `{values: {motion}, label, why}`.

**The phone** (`static/features/motion/`) adds **Motion ideas ▸** and **☆** under the clip forms and Branch take's words
box (no ☆ on Continue or Branch take). The list opens in the sheet (Saved, Suggested, From kept clips); picking
fills the words, asking nothing. It opens on Suggested while an answer is unseen (section 20). ☆ is P5's `recipe_save`
(`target {recipe: null}`, `for: make_video`, `values {motion}`, named by the words cut near 60 characters), saved
after the PC's summary.

An older PC publishes no section and answers the ask `operation_unsupported`; one without P5 refuses ☆ (`control_unavailable`).

## 27. Fast answers (PHONE-LATENCY)

**Why.** A request waited on the PC's outbox read (2026-11-29: p90 8.4 s, worst 39.5 s, because the read ran inside the sync cycle; 8.2 s on average) and on the phone's once-a-second answer read.

**Outbox read held.** `GET /sync/v1/outbox?wait=<seconds>` (at most 25; a gateway listing `outbox_wait`) holds the first page until a pending record the PC has not read yet is there, then answers with the ordinary page. A record the PC has read but not answered (an RG-160 request waiting for the image backend, an update under way) does not end the wait, so there is no busy loop; it is on every page. Later pages never wait; at most four reads are held, one more is answered at once. Same route and secret; the gateway never connects to the PC. Code: `wakeups.py` (a generation-numbered signal after each commit; a reader takes the number before it looks, so nothing is missed), `store.outbox_undelivered`, `sync_app.outbox`.

**Answer read held.** `GET /api/actions/{record_id}?wait=<seconds>` (at most 20) holds a pending request's read until it is answered or cancelled (another request's answer only makes it look again); at most 32 are held. An older gateway ignores `wait`; the phone (`core/ask.js`) then asks again a second later. A held read that returns is followed at once.

**A reader of its own on the PC.** `ReviewGatewaySync.start` runs a second worker, "Review gateway outbox"
(`read_outbox`), that settles owed acknowledgements and reads, applies and answers the outbox; the "Review gateway
sync" worker keeps everything else and no longer reads records while the reader runs. One lock (`_apply_lock`) keeps a
single worker applying, in page order, once, through the same `RecordApplier` rules. Against an `outbox_wait` gateway
the read asks for 25 s (5 s while a record waits for the PC) and the next follows at once; an empty reply within a
second did not wait, so the next read is a second later. Against an older gateway it polls every 5 s, every second for a
minute after an answered phone action. A stop cuts a held read short (`PinnedHttpsTransport.abort`). The full cycle
reads the outbox only when no reader runs (the hermetic tests' `run_cycle`).

**Measured each time.** One PC log line per answered phone request: kind, step, outcome, how long after reaching the
gateway it was read (`created_at`, so it includes clock difference) and how long the answer took. No id, name, path or
prompt.

**Why a refusal was refused (PHONE-REFUSAL-REASON).** A refused answer's line ends with `reason=<code>, detail=<code>`
(`REASON_CODES`, `DETAILS` else `none`; anything else is `other`/`none`). Every refused record is logged, including
ones whose time cannot be read (`(record, refused)`).
`python -m tools.diagnostics.refusal_tally` counts them; older lines count as `not_logged`. Which requests are refused is unchanged.

Either side may deploy first: a new gateway answers an older PC and phone as before; a new PC polls an older gateway.

## 28. Smoothing on by default (SMOOTH-DEFAULT)

Owner rule, 2026-11-29: RIFE smoothing is on by default for every clip and derived clip.

- **Make a clip.** *Smooth playback* is ticked on open. Only an unticked box is sent (`smooth: false`); a missing
  `smooth` means on (sheet, clip set, recipe, older phone page). The job records the value.
- **Continue clip and `gateway_make_video`** (Storyboard takes) always smooth. **Again with changes** keeps what the
  clip recorded.
- **Without RIFE** the job is queued with *This clip will not be smoothed* and runs (`VIDEO_PIPELINE.md`).

Either side may deploy first; an older page omits `smooth` when unticked, so a newer PC smooths until the gateway updates.

## 29. Answered requests are not waiting (PHONE-STUCK)

**Why.** On 2026-11-29 four **Make clip** requests made while the PC was away looked lost, but the PC had made the
clips. The phone listed them under **Waiting for the PC** ("Queued, 1 job"): an answered request stays listed for 7 days
or until dismissed (section 10), and nothing set it apart.

- The header reads **N waiting for PC**, otherwise **N answered**; the Queue tab's row follows it.
- `#/requests` lists what waits first, then **Answered by the PC (N)** (applied, refused or cancelled). With nothing
  waiting the page is titled **Answered by the PC**.
- An applied request reads **The PC queued N job(s)**, or **Done on the PC** when it queues nothing.

Phone page only. The "outbox read paused: offline" log line is no longer written at app stop.

## 30. Every Rework picture opens the Rework sheet (REWORK-ACTIONS)

Bug (owner, 2026-11-29): pictures kept into Rework offered only Move to…, Mark done and Delete. The item screen drew
an action only when the decision named one the phone can run, so a picture moved there with **no action**, or marked
**on the desk**, had no way to its fixes (all 23 pictures in the lane that evening, all SDXL). This replaces what
section 25 says about Rework's **Fix ▸** and its item screen; the other lanes are as before.

**The phone.** In the Rework lane every picture has **Fix ▸** on its row (waiting or started) and **Rework ▸** on its
own screen. Both open the same Rework sheet as the triage: Fix face, Fix hands, Fix both, More like this, Another
model, Aspect ratio, Add words and Edit prompt, with the decision's own fix marked. It is still one row of four
choices under a picture of at least 75% of the screen. **Fix all N ▸** is unchanged.

**What a model cannot do.** A `lanes` item may carry `unavailable: {family, actions}`: the Rework actions the PC would
refuse for the picture's own recorded model (`unavailable_rework` in `src/review/correction_advice.py`, the same
verdicts the compile uses). The sheet shows them **disabled**, never hidden, with one line, for example *Greyed:
Z-Image can't rework an existing picture yet.* Z-Image Turbo FP8 greys Fix face, Fix hands, Fix both, Aspect ratio and
Add words; **More like this**, **Another model** (img2img through the checkpoint chosen) and **Edit prompt**
(Regenerate only; the PC's summary says why) stay.

**Order of deployment.** Either side may go first. The PC sends the member only to a gateway listing
`lane_item_unavailable` (an older gateway's schema would refuse the whole section). The buttons need only the gateway;
the greying also needs the updated PC. Without it, a refused action still says why when asked.

**Limits.** The review screen's own Rework sheet (before the PC lists the picture in a lane) does not grey anything: a
refused action there answers *Not possible* with the PC's reason. A picture that records no model greys nothing.

**Staging.** `seed` marks the second Rework fixture as a Z-Image picture.

## 31. Learned: Learning's cards and "What changed" on the phone (LEARN-LOOP LOOP-3)

The phone shows what the desktop's Suggestions and What changed panes show (`docs/Subsystems/Learning/LEARNING.md`
3.23), over the same `LearningLoop`. It derives no evidence and ranks nothing of its own.

**The phone.** Once the PC publishes it, Review home and More carry a row **Learned · N to look at** (or **Learned ·
what changed**). The screen (`#/learned`) lists three cards and **More (N)**, then **What changed**. A card says what
would change, why, the evidence count and whether it is from controlled ratings or only observed; its limit is under
**How sure is this?**. No picture view changes.

| Card | Phone actions |
|---|---|
| make a recipe the default (controlled evidence only) | **Accept** (summary, Confirm), **Not now**, **Never** (confirmed) |
| test a setting (observed) | **Test it**, **Not now**, **Never** |
| prompt note | **Noted**, **Not now**, **Never** |
| finish or close an experiment | **Not now**, **Never**; rating and closing stay on the PC |

Observed evidence never offers a default (OD-L1). **Undo** under What changed is confirmed too. A journal entry's keep
rate reads "not enough yet" until 30 decided pictures are on each side.

**Test it** is P6 (`learning_experiment`). The gateway finds pictures by model (`/api/test-pictures`, `by_model.py`),
however old, kept first; a model with none is not offered. **Test a setting** lists recent ones. An older gateway walks
the newest groups. The PC refuses another model's picture or over 16. Nothing is queued until **Queue** is confirmed;
the queued test is the card's decision, and the card shows the date. A model-level card leaves the variable to the owner.

**The wire** (additive).
- Gateway feature `learning_loop`. The PC publishes the catalog section `learned` only to a gateway listing it.
- Control `learned`, target `{proposal}`, `act` `accept`, `not_now`, `never` (each with the card's `revision`) or
  `undo` (with the journal entry's `decision`). Accept, Never and Undo are `prepare` then `confirm`; Not now and Noted
  are one `queue` step. It queues no job.
- `learning_experiment` takes an optional `card: {id, revision}`.
- A refusal carries the PC's words in `receipt.result.<control>.why`, and the phone shows them.

**Stale and repeated requests.** A card's revision covers its claim and the favourite it would replace: if either
changed, the PC refuses and says so, and republishes the section on the next cycle. Every decision row records the
receipt id, so a `learned` request repeated after a restart is answered "Already done" and writes nothing again. A favourite the
phone changed is announced to the desktop's model picker.

**The gateway** stores the section and holds the requests. It has no queue and no Learning code (RG-100 invariant 6).

**Order of deployment.** Either side may go first. An older gateway gets no `learned` section from a newer PC; with an
older PC there is no section, so a newer phone page shows nothing.

**Staging.** `seed` publishes three sample cards and one change (`learned_fixture`). Staging has no PC, so an act asked
for there waits unanswered.

**Limits.** The section is derived again when the evidence file, an experiment file or a favourite changes, looked at
once a minute and after a phone act. A change made on the desktop therefore reaches the phone within about a minute.

## 32. A lane without a decision (LANE-FREE)

Owner, 2026-11-30 (CLIP-REVIEW OD-C9): a lane can be chosen for any image or clip, decided or not, without a Keep,
Delete or Favourite first. This changes REVIEW-LANES' rule that a lane rides on a Keep.

**Why it was needed.** After a decision the review screen advanced, and the lane chips under the picture belonged to the
picture just decided while the screen showed the next one. Giving a rated picture another lane meant rating it again.
Now the lane chips under a picture are that picture's.

**One authority.** No new store. A lane without a decision is verdict `hold` on the ordinary decision record, with a
`lane` and nothing that judges the item (no favourite, tags, reasons, note, pair or clip ratings: 422
`invalid_record` at the gateway, `invalid_record` refusal at the PC). The PC writes one disposition row with
`review_disposition: hold` and the lane. It is not a Keep or a Delete: no Immich upload, no keep or delete Learning
signal, no rating, and the file is not touched. A later Keep, Delete or Favourite supersedes it. The lane index records
the row as held; a held item stays *waiting* (or *started* once a job runs from it) until it is decided.

**Rules.**

| Item | Choosing a lane sends | Effect |
|---|---|---|
| not decided | `hold` | In the lane, not decided; leaves the to-review stream; the screen stays on it |
| held | `hold` | Moves |
| kept or favourite | `keep` again, same favourite, reasons, note, tags and pair | Moves; the verdict does not change |
| deleted | nothing | "Deleted: Keep it to give it a lane" |

- A `hold` on an item already decided is refused: 409 `already_decided` at the gateway, and the PC refuses with
  `already_decided` when its evidence already holds a Keep or Delete for those bytes. A decision never turns back into
  "not decided".
- Keep or Favourite on an item that is in a lane leaves it in that lane. In Rework the Immich upload still waits until it
  leaves the lane, and the phone says so; choose Gallery to send it now.
- A Favourite stays one when it moves, from the phone or the desktop Lanes list. The `lanes` section says
  `favorite: true` on such an item (only to a gateway listing `lane_hold`). Before this, a move dropped it.
- Delete takes it out of its lane.
- Undo, the offline outbox and receipts work as for any decision. Each lane tap is its own record, so Undo takes back
  the last one.

**The phone** (only while the lists say `lane_hold`).
- Triage: the first thin line under the picture is the lanes of the item on screen, with that lane's tools button (such
  as Fix ▸) first. The second line is the decision before it: thumbnail, where it went, its reasons, rescue and ×. The
  picture keeps its size.
- A held item says "In *lane* · not decided". Run grids mark it, count it ("N in lanes") and leave it out of
  **Delete this run**; batch Keep leaves each item in its lane.
- The Lanes view: a held item shows its lane's action, Delete, Favourite and Keep (no Mark done), and lane chips.
- Compare: **Lane ▾** gives the result (or the group's final) a lane. Clip variants: **Lane ▾** per clip.
- A stage group takes the lane for its final and is not to review while the final is held. Once the final is decided,
  the other versions are to review again.

**The desktop.** The Lanes list says "not decided"; moving a held item keeps it undecided, unless a decision has arrived
since. Prompt ideas and decision rates do not count a hold as a verdict.

**The gateway.** A held item is not to review, is counted as `held` in a run (listed only when above zero), queues no
upload, and ages on the undecided retention clock (0: kept for ever).

**Wire** (additive): decision `verdict: "hold"`, reason code `already_decided`, `review_lists.lane_hold: true`, lane
item `held: true` and `favorite: true`.

**Order of deployment.** Either side may go first. The gateway lists the health feature `lane_hold`; the PC puts
`lane_hold: true` in the lists only for such a gateway, and the phone shows the free lane chips only when the lists say
it. With an older PC or gateway the phone behaves as before. A gateway without the feature is not sent held lane items.

**Limits.**
- After the Undo window a held item cannot go back to the to-review stream; it can be moved or decided.
- Choosing a lane replaces the row about the previous decision.
- A decided item's pressed chip follows this phone's own record first, so a move made on the desktop can show late.
- Undo on the desktop's Review tab, after deciding an item that was held, clears its lane with the decision.

**Staging.** `seed` publishes `lane_hold` and marks two fixture lane items held (one Rework, one Later). Staging has no
PC, so a choice made there stays pending.

### The Deleted lane (DELETE-OWN-LANE, first half)

The PC adds a system lane `deleted` to `review_lists` and `lanes`: the newest 60 deleted pictures and clips
(`DELETED_LANE_ITEMS`), those without a reason first, each with its reasons and `note` (at most 200 characters). It is
derived from the review evidence, like Finished; a decision never names it. **The phone page and the desktop do not show
it yet**: both pass it over and never offer it as a place to move to.

- **Wire** (additive): lane item `note`. The PC sends the lane and the note only to a gateway listing `lane_item_note`.
- **Notes.** A later Delete that carries no `note` keeps the saved one; `note: ""` clears it. The note is private: it is
  in no log and no notification.
- **Copies.** The PC sends a listed item's copy again from the archive, one a cycle and only while no job runs. The
  gateway takes a purged item back only while the lane lists it, and drops the copy when it leaves the lane. Such an
  item is in no run, stream, count, notification or rating task. A Keep makes it an ordinary item again.
- **Order of deployment.** The gateway first, then the PC app.
- **Limits.** A stage version that was set aside is not listed. An item never sent to the phone is only counted in
  `not_on_phone`. A clip's new copy has no phone-sized version. An item deleted on the PC only can show as undecided
  again once it is no longer among the newest 60.

## 33. Wan2.2 helper LoRAs in the clip sheets (PHONE-HELPERS)

The desktop's helper slots (`docs/work_packages/WAN-LORA_helper_slots.md`) on the phone.

**The phone.** **Make a clip** and **Again with changes** have a **Helpers** choice: up to two of the PC's helpers, each
with a high and a low strength (Off, or the PC's minimum to its maximum in steps of 0.1), starting at the helper's own
default. The second row appears once the first holds a helper. A workflow that takes none hides the choice. A variant
batch carries the same helpers on every clip (each is its own single clip), so engine variants offer them only when
every chosen engine takes them, and otherwise say *No helpers: not every chosen engine takes them.*

**Again with changes** starts at the source clip's helpers. An untouched choice sends nothing and the PC keeps them;
**None** removes them. For a clip published before this change the phone does not know them: the row reads **As it was**,
and the PC's summary names the helpers it keeps.

**Continue clip** keeps the source clip's helpers and strengths (CONT-1) unless the phone chooses others
(RECIPES-2, section 35); the summary names them, or says why the continuing engine cannot take them. A choice the
engine cannot run is refused, never dropped.

**The wire** (additive).
- Gateway feature `clip_helpers`. Only such a gateway is sent the `engines` section's per-engine `helpers` and its
  `helper_loras` (names, defaults, bounds, accepting workflows), and a published clip's `info.helpers`.
- The choice travels in the action's `params.settings` as `helper_1`, `helper_1_high`, `helper_1_low` and the same for
  `helper_2`; `helper_1: "none"` removes them. No helper key means as before. Any helper key is the whole choice.
- The PC checks it with the desktop's validator (`resolve_helper_loras`) and freezes the record into the job through
  the usual Compiler and queue path. A refusal is `setting_invalid` with the validator's reason in the setting set's
  `hint`, which the phone shows.

**Order of deployment.** Either side may go first. With an older gateway or PC there is no catalog, so the sheets show
no Helpers choice and queue as before.

**Limits.** The PC-away form (section 10) offers none, and **More info** does not list them. Recipes hold them since
RECIPES-2 (section 35).

## 34. The Continue sheet edits all the prompts and picks the hand-off frame (CONT-EDIT)

Built and tested hermetically and in a headless browser; not deployed, not tried on a phone, no clip made on the GPU.
Design and open decisions: [CONT-EDIT](../../work_packages/CONT-EDIT_continue_sheet_design.md).

**The phone** (`static/features/clips/continue.js`). The Continue sheet has **Motion** (multi-line, grows, at most
1,000 characters), **Scene prompt** and **Negative prompt** (multi-line, grow, at most 4,000), **Start from**
(**Sharpest near end**, the default; **Last frame**; **This frame (3.2 s)** with a small picture, when the clip behind
the sheet was past its start) and the length. The sheet scrolls. On opening it sends an untouched `prepare`; the answer
fills the boxes, never over typed words. A box left as filled sends nothing. An emptied Motion means no motion words; an
empty scene or negative keeps the clip's own. A prompt too long to send back is shown cut and read-only. Without the
PC's `engines` section the plain RG-140 sheet is used as before.

**Settings** of `continue_clip` (set version 1; keys only added): `prompt`, `negative`, `motion` (text), `frame`
(`sharpest`, `last`, `at`), `frame_s` (the presentation time seen, with `at`), `duration_seconds`. `params.text` is
still the motion words when `motion` is not sent.

**Pre-fill.** Every `continue_clip` prepare is compiled by the clip package, so an untouched one too: its
`receipt.settings` is the set above with `value` (and `cut`) on the three text entries, drive and share paths reduced. A
`prompt_required` refusal carries it; a `frame` that cannot be placed refuses `setting_invalid` with the reason in the
set's `hint` (a looped clip, or frames the PC cannot read).

**The hand-off** (`src/video/handoff_frame.py`). Sharpest is the highest variance of the Laplacian of luminance among
the last 8 frames, a tie going to the later. `at` is `floor(t * fps)` on the generated frames (a smoothed in-between is
the frame before it; a trimmed clip adds its trim start). The take's lead-in ends at the chosen frame, so later frames
are not in the joined video. The summary's first line says which (`Continues from frame 79 of 81 (sharpest of the last
8; 2 later frames left out), in its Storyboard.`), and a take records `continue_handoff` in its provenance. Preparing
writes and queues nothing in a Storyboard: a clip with no frames on disk is decoded into a temporary folder. Engines that
cannot make takes make a new clip from the chosen frame (kept under `<output>/continue_frames/<job>/`).

**Desktop.** The V1-6 form starts its frame slider on the sharpest of the last 8 and opens Advanced, so the scene
prompt, motion words and Avoid are visible.

**Order of deployment.** Either side may go first. A new page with an older PC gets no pre-filled prompts and keeps the
one box (200 characters). An older page with a new PC sends what it did, and gets the sharpest frame instead of the
last. No schema change and no gateway feature.

## 35. Recipes hold everything, and are edited and ordered on the phone (RECIPES-2)

Built and tested hermetically and in a headless browser; not deployed, drag not tried on a real phone, no clip made on
the GPU. Design and open decisions: [RECIPES-2](../../work_packages/RECIPES-2_phone_recipe_editor_design.md). Extends
section 23.

**What a clip recipe holds.** Everything its sheet holds when it is saved: engine, length (when chosen), motion preset
or step, motion words, scene prompt, negative prompt, seed (a number, or "same" on Again with changes), smoothing,
helper LoRAs and strengths, and for Continue clip the hand-off (`sharpest` or `last`). Never a confirmation tick or the
moment on screen. Saving a clip sheet under a name already used replaces that recipe with what the sheet holds. Image
recipes hold what they did.

**New clip settings** (set version 1; keys only added): `negative` on `make_video` and `rerun_clip` (empty: as before;
shown *not applied* where the engine's graph reads none), and `helper_*` on `continue_clip` (absent: the source
clip's own).

**The phone.** **More › Recipes** lists Pictures and Clips in the owner's order; each row has a handle **≡** (drag, or
Arrow Up and Down when focused), then **Save order** or **Cancel**. **New recipe** asks which clip form. A recipe's
screen is its editor: the name and every field of its form, boxes growing with their words; **Check on the PC** (summary,
then **Save**), **Copy**, **Delete**. A field left empty is removed. A profile saved in the desktop's model picker can
only be renamed or deleted.

**Wire.** Gateway feature `recipe_editor`; the PC sends what follows only to a gateway that lists it, and an older one
gets section 23's single `recipes` section.

| What | Meaning |
|---|---|
| `recipe_save.revision` | The revision the editor opened: `values` are the whole recipe. A newer one refuses `settings_stale`. |
| `recipe_save.copy_of` | With `target {recipe: null}`: the recipe a new one copies its form and model from. |
| `recipe_order` (control) | `target {recipe: null}`, `order` (1 to 200 ids), `order_revision` (0: never ordered). The phone sends one `queue` step. A different current revision refuses `settings_stale`; ids no longer present are dropped. `result.recipe_order`: `{order_revision, count}`. |
| `recipes` section | Adds `order_revision` and `pages`. The owner's order; recipes never ordered first, newest first. |
| `recipes/<n>` | n from 1 to `pages - 1`: the following entries; each document within 60 KiB. |
| `recipe_forms` | `{forms}`: one descriptor set per recipe form the PC can check, without values. |

**On the PC.** The order is `<profile dir>/recipe_order.json` (`src/generation_profiles/recipe_order.py`), written
atomically; it spans image and clip recipes, a new revision keeps its place, and a replayed receipt writes nothing.
The desktop's model picker keeps its own order. Saves keep the immutable-revision rule. Clip recipes are checked
against `src/app/phone_control/recipe_forms.py` (every engine, the negative prompt, the helper slots, checked by the
desktop's helper validator).

**Order of deployment.** Gateway first, then the PC. A new page with an older PC (no `order_revision`) shows the list,
Rename and Delete as before, and the clip sheets show no negative box and no helpers on Continue. An older page ignores
the new members.

## 36. Harvest motion from the phone (PHONE-MOTION PM-1)

Built and tested hermetically and in a headless browser; not deployed, not tried on a real phone, no staging run. Design
and owner decisions: [PHONE-MOTION](../../work_packages/PHONE-MOTION_harvest_and_follow_design.md) section 3.

**The phone.** A clip in the **Harvest** lane has **Harvest ▸** (its row, its lane screen, and the lane's tools button
under the picture); a clip on the **Finished** lane's screen has it too, for another cut. The screen: the clip (at least
three quarters of the height under the header; tap to play or pause), a scrub bar with the chosen part, **‹ frame ·
Start · End · frame ›**, then **Harvest…**. Start and End take the frame on screen and **both are included**. The sheet
has a pre-filled name, an optional movement label (wave, turn, dance, walk, other), the PC's summary, and **Save
movement**. A harvest is permanent. With the PC away or silent, **Harvest when the PC is back** queues it. Marks stay on
the phone until the movement is saved.

**Wire** (additive). Gateway feature `motion_harvest`; the `review_lists` section says `motion_harvest: true` only when
the PC can harvest and the gateway lists the feature.

| What | Meaning |
|---|---|
| `motion_harvest` (control) | `target {item}`, a video item only. Steps `prepare`, `confirm`, `queue`. |
| `first_s`, `last_s` | Seconds of the first and last frame, both included. Both absent: a facts-only `prepare`. |
| `name`, `label` | Optional, at most 120 and 40 characters. |
| `result.motion_harvest` (facts) | `{fps, rate, frame_count?, seconds?, follow_max_s?, existing}`; with marks also `{start, end, frames, seconds, reuse}` (`end` exclusive). |
| `result.motion_harvest` (saved) | `{status: harvested/reused/duplicate, asset_id, name, frames, seconds, start, end, not_applied, lane: done/kept/failed}`. |
| `result.motion_harvest` (refused) | `{code}` only, with `choice_unavailable` or `source_changed`. The phone words each code; harvest messages can name PC paths and are never sent. |

Codes: `library_unavailable`, `variable_frame_rate`, `frame_rate_unknown`, `window_invalid`, `window_empty`,
`window_outside`, `window_too_long`, `output_too_large`, `source_changed`, `probe_failed`, `harvest_failed`. The PC's
content filter is not applied (owner decision OD-M11).

**On the PC** (`src/app/phone_control/motion_harvest.py`, `prep_worker.py`). The item's file is re-hashed, then the
desktop's harvest service runs through the application's one Video Workflow controller, so phone and desktop share one
Motion Library store. CPU FFmpeg only: no NJR, no queue, no runner, no GPU. The frames are
`floor(first_s * rate + 1/2)` to `floor(last_s * rate + 1/2) + 1` (exclusive), at the source frame rate. The encode runs
on a one-slot background thread; the record stays unanswered (`in_progress`) until it ends, and one request waits for
another. On `harvested`, `reused` or `duplicate`, an item in the Harvest lane is marked done exactly as the desktop
button does (a held item stays held). A finished harvest is written to `motion_harvest/<receipt>.json` beside the sync
ledger, so a replayed request harvests nothing; a restart during the encode harvests again and the engine reuses an
identical cut. Closing the application cancels FFmpeg and publishes nothing.

**Limits.** The bounds of `MOTION_LIBRARY.md` 7.8. An item not published to the phone is harvested on the desk. A
`confirm` still unanswered when its summary's 30 minutes end can be refused `prepare_required` although the movement is
being saved; harvesting the same frames again reuses it.

**Order of deployment.** Gateway first, then the PC. A new page with an older gateway or PC shows the Harvest lane "on
the desk" as before; an older page ignores the new flag.

**Not verified.** A real phone browser: whether its frame time (`requestVideoFrameCallback`) and frame stepping on the
phone rendition match the PC's frame numbers; staging; a production harvest.

## 37. The recipe library is safe to share (RECIPES-3 RC-0)

Built and tested hermetically on the PC; no phone page, gateway schema or wire member changed, so nothing here needs a
gateway deploy and an older page or gateway behaves as before. Design:
[RECIPES-3](../../work_packages/RECIPES-3_desktop_recipe_library_design.md) sections 6.3 to 6.7 and 10. Extends
sections 23 and 35.

**One write path.** `src/app/clip_recipe_library.py` is the only place clip recipes and their order are written: the
phone's `recipe_save`, `recipe_delete` and `recipe_order` controls, the desktop's motion-prompt star and (from RC-1) the
desktop's Recipes tab call it. It wraps the existing store (`generation_profiles/video_recipes.py`, `recipe_order.py`,
`store.py`); it adds no store, and the pipeline never reads a recipe.

**What the phone sees.**

| Case | Before | Now |
|---|---|---|
| A recipe is edited or deleted on the desktop between the phone's prepare and its apply | The phone's write replaced it | Refused `settings_stale`; for a deleted recipe `choice_unavailable`. A save never brings a deleted recipe back. |
| `recipe_delete` | Removed every revision | Moves the recipe, every revision, to `<profile dir>/archive/video/<id>__<time>/` with a `deleted.json` marker (`surface`, `receipt`); a Custom profile to `archive/custom/`. Nothing is purged; the restore screen arrives with RC-1. The confirm summary says so. |
| A receipt replayed after a restart | Looked for in each recipe's newest revision only | Found in any revision, in the archive marker and in the last 20 order receipts: a replayed save, delete or order is answered with its first result, not applied again or refused. |
| A desktop write | Reached the phone at the 30 s rebuild | The `recipes` sources are due on the next sync cycle (about 5 s): every writer of the profile directory bumps its change count. The phone page still reads `recipes` at most once a minute. |
| A recipe names an engine, preset or helper this PC no longer offers, or a key the form dropped | Could not be renamed or edited from the phone | An unchanged value is kept as saved, with a line in the summary; choosing an unavailable value anew is still refused. A key the form no longer has is carried into the next revision. |
| Two writers, one revision | Last write won, or a file error | Under one lock per profile directory, with the expected revision checked inside it: one wins, the other is refused. The order file is replaced atomically (its second save used to fail). |

**Smoothing.** The PC never adds a setting the recipe did not hold: a clip recipe saved without `smooth` stays without
it (tested), and a control that names no `smooth` gets the clip builder's default (on, SMOOTH-DEFAULT). The phone page still turns
Smooth playback **on** when it applies a recipe that holds no `smooth` (`static/features/clips/sheets.js`, the
`apply` line) and saves it as an explicit value; that is a page change, assigned to RC-4 (G8) with a gateway deploy.

**Reading.** A list reads each recipe's newest revision only, from a cache of the immutable revision files, and the
`recipes` pages are rebuilt only when a recipe, a revision or the order changed (names are scanned, nothing parsed): a
200 x 10 library builds unchanged in under 30 ms (design 6.7 measured 265 ms before).

**Since RC-1.** The stored order holds at most 1,000 entries, and a phone `recipe_order` (at most 200, the phone's own
window) is merged into the longer stored order: the phone's entries take the phone's relative order and keep their slots,
and recipes the phone does not list keep theirs. The phone's result `count` stays at most 200; the wire is unchanged.
G8 was pulled forward into RC-0: a recipe that names no smoothing leaves the phone's Smooth playback toggle as it was.

**Not built here.** The Video Workflow picker and the apply planner (RC-2, RC-3). The phone page fixes are in section 45
(RC-4).

## 39. Movements on the phone: Create > Movements (PHONE-MOTION PM-2)

Built and tested hermetically (gateway, PC, real FFmpeg) and written as headless-browser tests that the hosted `phone-e2e`
job runs; not deployed, not tried on a real phone, no staging run. Design and owner decisions:
[PHONE-MOTION](../../work_packages/PHONE-MOTION_harvest_and_follow_design.md) section 4.

**The phone** (`static/features/movements/`). **Create > Movements** is a card that appears once the PC has published
the `motions` section with at least one movement. The screen is a two-column grid, newest first; each tile has a looping
preview, the name and the length. Only tiles on screen play, at most four at a time, and a tile fetches its preview only
once it is seen. A phone that asks for reduced motion shows the poster and plays nothing. A tile opens the movement full
screen: the preview takes at least three quarters of the height under the header, then one thin row (name, length, rate,
Harvested or Marked good for motion); a tap plays or pauses. A second row of buttons exists only when another feature
contributes to the new slot `movement.tools` (PM-3's "Follow this" will); with none there is no second row. The page
sends nothing to the PC. Without the section (an older PC or gateway) Create is as before.

**Wire** (additive). Gateway feature `motion_media`; the PC publishes `motions` and uploads previews only to a gateway
that lists it.

| What | Meaning |
|---|---|
| Section `motions` | `{motions, total, truncated}`, at most 100 entries, newest first, within the 60 KiB section limit (oldest dropped first, `truncated` set). An entry: `id` (asset id), `sha256` (the clip), `name`, `harvested`, optional `label`, `seconds`, `fps`, `frames`, `w`, `h`, `preview`, `poster` (SHA-256 of the media). No path, original file name or notes. |
| `PUT /sync/v1/motion/{sha256}` | PC to gateway, Bearer. `Content-Length` required (411), bytes verified against the digest (422). The digest must be named by the current `motions` section (409 `unknown_media`); over 1 MiB for a preview or 64 KiB for a poster is 413; over 128 MiB held in all is 507 `motion_media_full`. 201 created, 200 already held. |
| `HEAD /sync/v1/motion/{sha256}` | 200 held, 404 not. How the PC learns what the gateway lacks. |
| `GET /motion-media/{sha256}` | Phone, enrolled session with the `queue` grant only. Served only while the current section names the digest, `Cache-Control: private, max-age=86400`, byte ranges. |

**Deviation from the design.** The design put the picture at `/phone/api/motion/...`; it is `/motion-media/{sha256}`
beside `/media/`. A video element cannot send the `X-Review-Gateway` header the `/api/` routes require, and the cookie
alone is what rating pictures already rely on. The service worker leaves the path alone.

**Gateway storage** (`motion_store.py`, `motion_routes.py`). A separate directory beside the review pictures, so a review
purge never touches it and its cap never takes review room. A file the current section no longer names is removed by the
retention sweep after 24 hours; a named file is kept. Replacing the section so that it no longer names a digest makes
that digest 404 at once.

**On the PC** (`review_gateway_motions.py`, `sections_motions.py`, `src/video/motion_library/phone_preview.py`). The
sync worker calls it once per full cycle after the rating copies. The listed clips are the harvested ones and those
marked good for motion, read from the application's one Motion Library store (through the Video Workflow controller, so
phone and desktop share it); a clip whose file is missing or changed on disk, or whose record cannot be read, is left
out, and an unreadable library keeps the phone's last list. The clip's bytes are re-hashed against the library's record
before any encoding. At most one preview is made per cycle and none while the worker is busy; CPU FFmpeg only (a bounded
child fed through stdin with the restricted input options, below normal priority, 1 GiB memory limit; no GPU, no NJR, no
queue). The preview is H.264 `yuv420p`, long side at most 360 px, 12 fps, the first 8 s, no audio, no metadata,
`+faststart`, CRF 28 then 34 until it fits 1 MiB; the poster is a JPEG of at most 240 px and 64 KiB. Both are cached
beside the sync ledger by `(clip sha256, recipe "p1")` and made once. A failed preview is skipped with one log line until
the application restarts; its entry shows no preview. The section is rebuilt within about 15 s of a library change (a new
harvest appears without waiting for a preview), resent when it changes, and at least every 10 minutes; uploads are HEAD
then PUT, at most six per cycle, each checked again every 10 minutes. A refused upload is logged and skipped and does not
stop the cycle. The cached files of a clip the library would no longer list are removed.

**Limits.** At most 100 movements on the phone ("Showing the newest N of M" when there are more). The PC's content filter
is not applied (owner decision OD-M11). A preview shows the first 8 s of the clip.

**Order of deployment.** Gateway first, then the PC. A PC that publishes to a gateway without `motion_media` sends
nothing; a new page with an older PC shows no card; an older page ignores the section.

**Not verified.** The browser tests have not run here (Playwright is not installed locally; CI runs them), and Chromium as
Playwright ships it cannot decode H.264, so they check the page's `data-loop` marks, not moving pictures. A real phone
browser, autoplay of muted inline video on it, staging and an end-to-end run with a real library are all untried.

## 40. Follow a movement on the phone (PHONE-MOTION PM-3)

Tested hermetically (gateway, PC, real FFmpeg, a stubbed pose detector) and in the hosted `phone-e2e` job; not deployed, not tried on a phone, **no GPU job run**. Design
and owner decisions: [PHONE-MOTION](../../work_packages/PHONE-MOTION_harvest_and_follow_design.md) section 5.

**The phone** (`static/features/follow/`). A picture or a clip is made to follow one of the PC's harvested movements.
Entry is from **Follow this ▸** under a movement (the `movement.tools` slot PM-2 left; the screen then offers recent
pictures and clips to start from), from **Follow a movement ▸** on a picture's Make clip sheet or a clip's Continue sheet
(`item.tools`), and from two chips at the top of the Make a clip sheet, **From words** and **Follow a movement** (the new
slot `clip.modes`; `features/clips/sheets.js` gains one line). The screen: the start picture takes at least three quarters
of the height under the header with the movement looping in a corner inset (reduced motion sees the
poster); row 1 is the movements as moving posters; row 2 is Line up (fit or not lined up), Length, Words, Seed and
Variants, and for a clip **Start: last frame / this frame** (the frame on screen is sent as `frame_s`); **Check and
queue** asks the PC for its summary, then **Queue**. Choices are kept on the phone until the owner is done. Lining up
never refuses (ALIGN-DEFAULT, 2026-12-07, replaces OD-M7's refusal): a fit that cannot be done, an engine that cannot
take one, or aligned frames that no longer match give an unaligned clip, said in the summary with a warning; **not lined
up** (`align=none`) is the off switch. With the PC away the request can wait on the phone (RG-160): **Queue when the PC is back**. Nothing is offered until the PC has published a non-null `follow_engine` section, so an older PC or
gateway leaves every screen as before.

**Wire** (additive). Gateway feature `follow_motion`; the PC publishes `follow_engine` and accepts the action only on a
gateway that lists it.

| What | Meaning |
|---|---|
| `follow_motion` (item action) | An **image or a video** item (the gateway's new either-kind rule; every other action keeps its kind). Steps `prepare`, `confirm`, `queue`: a follow may wait for an away PC, unlike a continued clip. |
| `settings` | `motion_asset` (and `motion_sha256`), `align` (`fit`, `none`), `frame` (`last`, `at`) and `frame_s` (clips only), `duration_seconds`, `prompt`, `preset`, `seed`, `smooth`. Variants differ in one of `motion_asset`, `align`, `preset`, `seed` (2 to 4). |
| Section `follow_engine` | `{engine: null}` or `{engine: {id, version, label, experimental, warnings, length {min_s, max_s, default_s, fps}, align_supported, default_prompt, motion_presets}}`. No path. The engine is not a setting: it is the Follow a driving video picker's default. Driving engines stay out of `engines`. |
| `result.follow_motion` | On a refusal: `{code, why?}`. `code` is closed: `engine_unavailable`, `movement_missing`, `movement_changed`, `align_unsupported`, `fit_failed`, `prepare_failed`, `frame_failed` (since ALIGN-DEFAULT the PC no longer sends `align_unsupported` or `fit_failed`; an older PC does). `why` is a short reason from the PC, at most 300 characters, never a path (the schema forbids `\` and `/`). The phone words each code. |

**On the PC** (`src/video/follow_clip.py`, `src/review/clip_frames.py`, `src/app/phone_control/follow.py`,
`sections_follow.py`). The composer does what the Follow a driving video tab does with the same functions: the movement is
verified and re-hashed (`plan_driving_handoff`), the driver's length is planned (`plan_driver_clip`, `working_cover`), the
movement is prepared (Prepare Motion Source), and for `align=fit` (the default) the detector chooses the fit (`detect_alignment_fit`,
never mirrored; if mirrored would be closer the summary says to do that on the PC) and the aligned source is prepared
(`line_up`, shared with the desktop). If that fails, the plain source is prepared; if the aligned record is refused when
the job is built, it is prepared plain and the new summary is shown before anything is queued. The job records the same
`motion_alignment` outcome as a desktop job. The
form it fills is the tab's, and `build_phone_clip` builds the job with the existing `VideoWorkflowNjrBuilder`, which
re-verifies the prepared or aligned record and the library hash. There is **no second runner or queue**: the job is
admitted through the PC's Preview/confirm and queue (`admit_phone_records`) like any clip. The summary gives the engine
and version, the movement and how much of it is used, how it was lined up, the appearance words sent (an empty box sends
the desktop's default, shown), the warnings, and "about 7 minutes a clip" (the design's estimate: unmeasured).

* **Start picture.** An image item is the re-hashed file. A clip item gives its last frame, or the frame at `frame_s`, as a
  new content-addressed PNG in `continue_frames/follow/`, a working folder the gateway never publishes as an item. The
  frame the job recorded is used while it exists and the published video is exactly what the job generated; for a smoothed,
  trimmed, looped or upscaled clip, or one with no recorded frames, the published video is decoded and the summary says
  so. The decode is a bounded FFmpeg child handed the open file. The clip is never changed. The job's provenance records
  `source_clip {job_id, sha256, frame}`.
* **Time.** Preparation (hashes, FFmpeg, pose detection, for a clip a decoded frame) is CPU work of unmeasured length. It
  runs on the one background slot Harvest uses (the small additive `PrepWorker` accessor `MotionHarvestHandler.worker`),
  so the two never overlap; the request stays `in_progress` and is asked again, and the result is kept by its inputs so
  Prepare and Confirm prepare once. Every compile still builds the job, which re-hashes the prepared files, so a movement
  or picture changed in between is refused (`movement_changed`, `source_changed`).
* **Consent (N1).** The Animate-2 workflow is experimental, which is a warning and not a block. The form carries
  `experimental_opt_in` and the phone warning surface; Queue on the summary that shows the warning is the job's recorded
  opt-in, frozen in the NJR's accepted warnings. A request made while the PC was away is that same one tap. There is no
  extra tick and no global switch. A job built without the opt-in is refused by the builder.
* **Again with changes** is today's rule: seed and words reuse the aligned clip, a new length is refused for a driven clip.

**Limits.** Engine `wan_animate2_drive_i2v_v1` 1.4.0 (the picker's version since 2026-12-06; was 1.3.0): 17 to 121 frames at 24 fps (up to 5 s,
the long-clip advisory above 81), 480x832 or 832x480; a longer movement is cut to its start and the summary says so. Fun Control Canny is not offered (OD-M8). The aligned first
frame is not shown before queuing. **Follow again** (a button on a followed clip that reopens this screen prefilled) is not
built. Parity with the desktop tab is tested at controller level (the tab's own steps run by hand on the same controller),
not through a Tk tab.

**Order of deployment.** Gateway first, then the PC. A new page with an older PC shows nothing new; a PC that publishes to a
gateway without `follow_motion` sends neither the section nor the action.

**Not verified.** No ComfyUI or GPU job has run: whether an aligned 1.3.0 job from the phone produces good motion is
unproven until one owner-authorized job runs. The browser tests have not run here (Playwright is not installed locally; CI
runs them) and Chromium as Playwright ships it cannot decode H.264, so they check what the page sends and shows, not moving
pictures. A real phone browser, staging and the "about 7 minutes" figure are untried.

## 41. Select many on the phone (PHONE-BATCH PB-1)

Built and syntax-checked (`node --check`, `tests/review_gateway_service/test_static_rules.py` and the style tests) and
written as headless-browser tests (`tests/phone_e2e/test_batch_select.py`) that the hosted `phone-e2e` job runs; not
deployed, not tried on a real phone, no staging run. Phone only: **no wire, gateway, PC or schema change**. Design and owner
decisions: [PHONE-BATCH](../../work_packages/PHONE-BATCH_batch_clips_and_fixes_design.md) sections 3 and 10.

**The phone.** One selection at a time, the same way on a run's grid (a run folder or a named `batch:` group) and on a lane's
list, by `static/core/select.js` (moved out of `features/inbox/select.js`).

* A **long press** (500 ms, a finger that moves more than 10 px is scrolling) starts selecting; a right click or the menu key
  does too. A **tap** adds or takes away; the lane keeps its **Select** button. On a lane row a press that begins on the row's
  own button (Fix ▸) is that button's.
* The header reads "N selected" and has **Select all** and **Select undecided** (grid) or **Select waiting** (lane), and ✕
  ("Stop selecting"). In a grid Select all is every tile the grid shows; in a lane it is every listed row, every page
  included, in the order the screen lists them (Waiting, Started, Finished).
* **Leaving.** ✕, **Escape**, the header's **back button** (the first press leaves selecting and stays on the screen; the next
  goes back, so the "To review" and every other back button work as before, also after leaving), taking the last item away,
  and moving to another screen (`route:start`). The back button is only taken by selecting while the selection's header is on
  screen. Escape closes an open sheet first and keeps the selection. The phone's own back gesture changes the address, which
  ends the selection with its screen; no history entry is added.
* **Bars.** Grid **Delete ▾ · Do ▾ · Keep ▾**; lane **Move to… · Do ▾ · Mark done · Delete**: one `.selectbar` line (core.css),
  each button as wide as its words, so a wide font does not wrap one. The lane bar lost its count text to the header.
* **Do ▾** (new slot `select.actions`). A feature contributes entries `{label, applies?, note?, run({items, done})}` for a
  context `{items, total, place}`: `items` is the selection in screen order (a stage group as its final), at most 50
  (OD-B1); with more, the sheet says "Actions take 50 at a time" and the rest stay selected. The sheet shows each entry with
  "k of n" and its note; Cancel keeps the selection; `done()` ends it. The button is built only for a phone with the `queue`
  grant and at least one entry. Make clips (section 42) is the first contribution; a phone shows Do ▾ only when the PC offers it (the fixes, section 43, are the second); the e2e tests of PB-1 contribute through the page's own slots module.
* Keyboard: a lane row (a `div` with `role=button`) answers Enter and Space; the focused item stays focused when the screen is
  drawn again.

**Not verified.** The browser tests have not run here (Playwright is not installed locally; CI runs them). The bar's one-line
fit at 375 and 412 px is asserted in them, not measured on a real phone; the long press against a real phone's own gestures
and the focus behaviour with a screen reader are untried (design section 9).

### 41.1 Step through (PHONE-BATCH PB-4)

Built as a phone-only page change (`static/features/batch/step.js`, `core/select.js`, no wire, gateway, PC or schema change) and
written as headless-browser tests (`tests/phone_e2e/test_batch_step.py`, run locally against hosted Chromium and by the
`phone-e2e` job); not deployed, not tried on a real phone. Design: [PHONE-BATCH](../../work_packages/PHONE-BATCH_batch_clips_and_fixes_design.md)
section 6. The page is served by the gateway, so the phone gets it with the next gateway deploy; the PC needs nothing.

**The flow.** **Do ▾ > Step through ›** on a selection (its pictures; a clip is left out and said so), or **Step through ›**
beside **Review** on a run's grid, or beside **Select** on a lane, with nothing selected (its first 50 in screen order). It
appears only when the PC offers something to mark a picture for (the fixes and Add words in the settings section's `batch`
member, Make clips from the clips feature's `select.actions` entry). A full screen shows one picture, at least 75% of the
height, a tap on it zooms. Row 1 is **Face · Hands · Both · Tweak · Clip** (only the kinds the PC offers): a tap marks the
picture and moves on. Row 2 is **‹ Back** and **No action ›**; going back and tapping another kind changes the mark. The header
reads "4 / 20 · 3 marked", **‹** leaves (the marks and the selection stay) and **Done** lists what was marked.

**Nothing is sent while stepping.** The marks live in this phone's `localStorage` (`rg.step.marks`, forgotten after two weeks, on
a mark nobody acted on, and with the pairing) and are read again the next time the same pictures are stepped through, which starts
on the first unmarked one. **Done** shows the counts ("Fix hands 7 · Fix face 3 · Clip 4") and a row for each kind; a row opens
that package's own sheet for exactly its pictures (Fix face / hands / both: section 43; Add words: section 44; Make clips:
section 42), whose summary and **Queue** are those packages'. A kind can be left for later (its sheet's Cancel keeps its marks);
a kind that is queued, or saved for an away PC, loses its marks, and when none is left the step screen closes and the selection
ends. Keep and Delete are not on the screen (design section 6).

**Batch references.** The fixes of one stepping share one reference (`params.batch`: one id, each kind at its own place inside the
count of every fix marked when Done was first opened), so History shows them as one Review batch. Add words and Make clips keep
their own: Add words' reference names its inbox group ("Tweaked prompts · N pictures", N its own count) and Make clips is its own
`stablenew.batch.v1` group. A step through is therefore up to three groups, as the design says ("clips make their own clip group").

**Not verified.** A real phone's gestures and the zoom on a real picture; the screen with more than 50 pictures (the first 50 are
taken). The Make clips path in the test reaches its sheet and the prepare, not the PC's summary.

## 42. Make clips on the phone (PHONE-BATCH PB-2)

Tests: `test_phone_control_clip_batch.py`, protocol, schema and `phone_e2e/test_batch_clips.py`. Design and owner decisions: [PHONE-BATCH](../../work_packages/PHONE-BATCH_batch_clips_and_fixes_design.md)
sections 4 and 10. One sheet makes N canonical clip jobs, one group.

**The flow.** Select pictures (section 41), **Do ▾ > Make clips**, the **Make N clips** sheet, **Ask the PC**, one summary,
**Queue N**, a receipt with **Open Queue**. The sheet has the Make a clip fields (engine, length, motion preset, motion words,
prompt, negative prompt where the PC takes one, seed, smoothing, helper LoRAs, the LTX-2.5 tick with "One tick for all N
clips") and no Try variants and no Follow a movement. Motion ideas lists Saved, From kept clips and section 65; no ☆. Under Prompt: "Empty: each picture's own prompt." or "The same prompt for all N
pictures." The summary shows the PC's lines and warnings, how many pictures were skipped with **See which ▸** (a thumbnail and
the reason each), and a time line: "About 1 h 20 min of GPU time · runs after 3 queued jobs", or "No time estimate yet". Over an
hour the estimate is also a warning; it never refuses. With the PC away (or unreachable) **Queue when the PC is back** saves
one `queue` step in the outbox; the list names it "Make clips" and, once answered, says how many pictures were skipped.
Do ▾ shows Make clips when the engines section has `batch`; a selected clip is left out and said so.

**The wire** (schema `stablenew.review-gateway-sync.v1`, additive; no version change). A new control `clip_batch`:

| Member | Value |
|---|---|
| `target` | `{items: [{library_id, sha256}]}`, 1 to 50, unique (a new `control_target` variant) |
| `params` | `step` (`prepare`, `confirm`, `queue`), `settings` (the `make_video` set and helper keys), `settings_version`, `recipe`. `variants` is refused by the schema and the codec |
| `receipt.result.clip_batch` | `{item_count, queued_count, skipped: [{library_id, sha256, detail}] (at most 50), estimate_s?, queued_ahead?}`, also with a refusal and with a `summary_changed` |
| engines section | `batch: {max_items: 50}`, sent only to a gateway that lists the health feature `clip_batch` |

The gateway lists `clip_batch` in `PHONE_CONTROLS` and health `features` and stores it like any control.

**The PC** (`src/app/phone_control/`). Handler `clip_batch.py`: for each picture it resolves and re-hashes the file
(`item_files.resolve_item`) and builds the clip with the same `clips.make_clip` that Make a clip
uses, so equal values give a picture the same job. Seeds: each picture draws its own unless the phone typed one. Prompt: each
picture's own recorded prompt unless one was typed. Every job carries the batch descriptor (`stablenew.batch.v1`,
`batch_kind: video_workflow`, `source_index` the position in the selection, `source_count` the number selected, name "Clips:
<preset or engine> · N pictures", never "Clip variants"). All jobs are admitted by one `admit_phone_records` call (end of the
queue, `NORMAL`, deterministic ids): all or none.

* **Skipped, not refused.** `choice_unavailable`, `source_changed`, `not_an_image`, `prompt_required`, `no_change` (the same
  bytes twice) and `compile_failed` skip one picture and name it; the others queue. A setting wrong for the whole request
  (`setting_invalid`, `setting_unknown`, `attest_required`, `video_unavailable`) or every picture skipped refuses all and queues
  nothing (the skipped list rides on that refusal). The skipped list is part of the compiled identity, so a confirm that finds a
  different list answers `summary_changed` with the new summary and its result.
* **Warnings.** A summary carries at most 8 and Queue records each as accepted, so the crop
  warnings are folded into one ("N pictures will be cropped by more than 5%") before the summary. Known limit, shared with pack
  runs and variants: each job records the whole batch's warnings.
* **Time estimate** (`clip_estimate.py`): the median run time of the last 300 completed jobs with the same workflow id and frame
  count, times the clips; fewer than 3 samples gives none. It and the queue length travel in `result`, not in the summary lines,
  so a changed median never forces a second confirm.
* **Detail codes.** `closed_detail` and `DETAIL_ALIASES` (`plan.py`) are the one place a raised error becomes a closed code.

**Not verified.** The estimate's reading of the job snapshot (`normalized_job` stages, provenance) is tested against a
real `JobRepository`, not a GPU-run job. Compiling 50 pictures takes about 7 s (design 4.2); other phone requests wait.

## 43. Fix many pictures on the phone (PHONE-BATCH PB-3a)

Built and tested hermetically (`tests/app/test_phone_batch_fixes.py`, `tests/review_gateway_service/test_phone_batch.py`, the
protocol, schema and section tests, `node --check`, `test_static_rules.py`) and written as headless-browser tests
(`tests/phone_e2e/test_batch_fixes.py`, and `test_rate_clips_left_out.py` for the follow-up below) that the hosted `phone-e2e`
job runs; not deployed, not tried on a real phone, no fix run on the GPU. Design and owner decisions:
[PHONE-BATCH](../../work_packages/PHONE-BATCH_batch_clips_and_fixes_design.md) sections 5.1 and 10. One settings sheet applies
to N selected pictures and produces N canonical fix jobs as one group, over the same gateway, controller and JobService path as
a single Fix.

**The flow.** Select pictures (section 41), **Do ▾ > Fix face / Fix hands / Fix both**, a sheet "Fix hands: N pictures" with
that fix's own fields (a field left alone says "As each picture has it" and stays as each picture has it), **Ask the PC**, ONE
combined summary ("9 jobs · Fix hands 5 · runs before 3 queued jobs"; a picture the PC cannot fix is named with its reason and
the rest go on), **Queue N**, and a receipt that names any picture whose summary changed meanwhile (its own **Check ▸** asks
again). Each Do ▾ entry says "k of n": clips, pictures whose model cannot take the fix (Z-Image), and pictures already waiting
for the same fix are counted out. With the PC away **Queue when the PC is back** saves one `queue` step per picture. Fix all N
in a lane (section 25) runs through the same loop (`bus` event `fixes:run`, feature `static/features/batch/`), so its N
prepares, one summary and N confirms are the same code.

**The wire** (schema `stablenew.review-gateway-sync.v1`, additive; no version change). The phone still sends ONE
`action_request` per picture, with its own prepared record and summary revision; nothing about the existing steps changed.

| Member | Value |
|---|---|
| `params.batch` | `{id (uuid v4), index (0-based), count (1 to 50)}`, allowed only on `prepare` and `queue` of `fix_face`, `fix_hands`, `fix_both` (a codec and schema rule; `confirm` never carries it) |
| `receipt.result.<fix>` | `{runs_before}`: how many QUEUED jobs the fix runs before (fixes keep HIGH priority); beside the summary, never in it, so the revision does not change as the queue does |
| settings section | `batch: {max_items: 50, actions: [fix_both, fix_face, fix_hands]}`, sent only to a gateway that lists the health feature `phone_batch` |

The batch reference is part of the summary's identity (`_references`), so a confirm that finds a different one answers
`summary_changed`. An older PC or gateway has no `batch` member: the phone offers no Do ▾ fixes and sends no reference.

**The PC.** Each picture is compiled by the same per-picture builders as a single Fix (`compile_gateway_fix`; Z-Image is
refused as before, #665). `prepare_review_batch(batch=(id, count))` gives the N fixes one `review_batch.batch_id` and
`source_count`, so History shows one Review batch. `metadata.batch` is not written (it would make History mark the jobs
ambiguous); the reference is recorded in each job's `phone_control` provenance block. Priority stays HIGH (OD-B9). No second
queue or runner: Intent, Compiler, NJR, JobService, Queue, `PipelineRunner.run_njr`.

**Rate follow-up (PR #683).** The PC leaves clips out of a "Rate these N" sitting and says "N clips left out: clips are not
rated here." A Rate lane of clips alone no longer offers **Rate these N** (`ratableIn`); a mix does, and the PC's line shows in
the summary as sent.

**Not verified.** The browser tests have not run here (Playwright is not installed locally; CI runs them). The strings the
tests assert were read from the page's code, not from a running page. No job has run on the GPU: whether N fixes submitted at
once behave under a real queue is untried. Compiling 50 pictures takes about 50 x 0.14 s, during which other phone requests
wait (as section 42).

## 44. Add words for many pictures on the phone (PHONE-BATCH PB-3b)

Tests: `tests/review/test_prompt_ops.py`, `tests/app/test_phone_batch_tweak.py`, `tests/phone_e2e/test_batch_tweak.py`. Design:
[PHONE-BATCH](../../work_packages/PHONE-BATCH_batch_clips_and_fixes_design.md) sections 5.2 and 10 (OD-B4, OD-B10). One edit
of words applies to N selected pictures and makes N canonical jobs, as one group, through the single **Edit prompt**'s path.

**The flow.** Select pictures (section 41), **Do ▾ > Add words** ("k of n": clips are counted out), a sheet "Add words: N
pictures" with five fields (**Replace** / **with**, **Remove (whole terms)**, **Add at the end**, **Add to the negative prompt**)
and **How** (**Each picture's best**, **Regenerate**, **Rework**), **Ask the PC**, the same N prepares as the fixes (four at a time,
section 43's loop), and one summary ("Tweak 9 prompts", "6 new pictures, same seed · 3 reworks") with **a row for each picture**:
a tick, thumbnail, the words it gains and loses ("+ sharp eyes  − blurry"), the PC's notes, and
**▸ full prompt**. A picture the edit does nothing to or cannot be made for is listed with its reason
and the rest go on. Unticking a row leaves it out; **Queue N**
sends one confirm per ticked row; **Edit words** returns to the sheet with what was typed. A row whose summary changed is named, not queued. With the PC away, **Queue when the PC is back** saves one `queue` step per picture. The results arrive as one inbox group.

**The edits** (setting keys of `prompt_edit`, applied by `src/review/prompt_ops.py` through `phone_control/prompt_batch.py`; the phone
never rewrites a prompt):

| Key | Meaning | Bound |
|---|---|---|
| `replace_from`, `replace_to` | Replace a word or phrase wherever it appears as whole words; `replace_to` empty takes it out | 200 each; no comma in `replace_from` |
| `remove` | Comma-separated terms taken out, whole terms only | 1,000, at most 50 terms |
| `add` | Comma-separated terms added at the end, skipping any already there | 1,000, at most 50 terms |
| `negative_add` | Terms added to the negative prompt | 1,000, at most 50 terms |

Order: replace, remove, add. A prompt is read as comma-separated terms (a comma inside brackets does not split); matching ignores case
and a term's weight wrapper, so `(blue eyes:1.2)` matches "blue eyes" and keeps its weight. `<...>` tags are never matched or changed.
"eyes" never cuts into "bright blue eyes" ("inside a longer phrase: left as it is"). A value over its bound or naming a file is
refused, never cut (`setting_invalid`); so is a result over
4,000 characters (2,000 for the negative) and `positive` or `negative` (a whole prompt) beside the edits; every word gone is `prompt_required`; nothing changed is `no_change`. A model with no negative prompt says "Negative
prompt: set by this model" and the positive edit goes on.

**Mode** (OD-B10). Unnamed, each picture takes **Regenerate** (same seed) where its history allows and **Rework** (img2img of
this picture) otherwise; a named mode applies to all and a picture that cannot is refused with its reason (`recipe_not_variable`
for Regenerate). The builders are `prompt_edit`'s own `_regenerate` and `_rework`; the edit only decides the words.

**The wire** (schema `stablenew.review-gateway-sync.v1`, additive; no version change).

| Member | Value |
|---|---|
| `action_request.params.batch` | Now also allowed on `prompt_edit` (prepare or queue), with the edits in `params.settings`; sent only to a gateway whose health lists `batch_tweak` |
| `receipt.settings` of a prepare | The `positive` and `negative` descriptors carry `preview` beside the recorded `value`: the prompt the edits make of this picture's own |
| `receipt.result.prompt_edit` | `{notes: [at most 3 strings]}`, beside the summary and not in its revision |
| settings section `batch.actions` | `prompt_edit` is named in it (at most 4 members), only to a gateway that lists `batch_tweak`; a gateway that lists only `phone_batch` is sent today's section |

**Inbox and History.** These results replace no original, so they would land in N run folders. Each job records
`phone_batch: {schema: "stablenew.phone-batch.v1", batch_id, name}` in its metadata ("Tweaked prompts · N pictures", never the
words); the publisher's batch reader (`job_batch_reader`) uses it for the inbox group, ahead of any `batch` the source carried, only
while it agrees with the job's own `phone_control.batch.id` (a job made from a batched picture inherits the block and is no member).
Rework-mode jobs also share one Review batch (`prepare_review_batch(batch=...)`), so History shows one **Review** batch;
regenerated ones are not a History batch. `metadata.batch` is never written.

**Not verified.** No job ran on the GPU, so grouping of real tweaked batches is untried; the rules were tried on comma-separated prompts, not sentences (the preview shows every result before Queue). An older PC answers `setting_unknown` and is never sent a batch.

### 44.1 Cancel a batch's waiting jobs (PHONE-BATCH PB-5)

Tests: `tests/app/test_phone_batch_cancel.py`, the protocol, schema and sync API tests, `tests/phone_e2e/test_batch_cancel.py`;
not deployed, not tried on a phone or a running queue. Design: [PHONE-BATCH](../../work_packages/PHONE-BATCH_batch_clips_and_fixes_design.md)
section 7. **The gateway needs a redeploy**, gateway first, then the PC; a PC newer than its gateway sends nothing new.

**The button.** **Cancel waiting jobs** is on the receipt of **Make clips** and of a batched fix (Fix face, hands, both), and on a
batch's group in the inbox (`batch:` runs, Tweak and clip groups included). It is offered only while the PC's queue section says
`batch_cancel` (the PC lists the feature `queue_batch`, and so does the gateway); the phone keeps that section without the Queue tab
being opened. Without it there is no button and the receipts are as before. A run folder is no batch and has none.

**One tap asks, a second confirms.** The tap sends `queue_op` (`target: {batch: <id>}`, `op: cancel`, prepare). The PC's summary is shown first ("4 waiting jobs are removed from the queue. Not touched: 1 running, 2 finished. A job that has started
keeps running."); nothing is cut until **Cancel waiting jobs** on that sheet sends the confirm, which carries the summary's revision as
every queue operation does. If a job started in between, the PC refuses the confirm with `summary_changed` and the new summary. A batch with nothing waiting or running gives "That batch has nothing waiting or running any more."

**On the PC.** The target is the History batch (`resolve_batch_membership`) or the `phone_batch` id of the queued jobs (how a Tweak group or a
phone-made fix batch is found). `remove_queued_jobs` never touches a started job (`BatchOperationsService` counts); the prepare reports `{batch: {waiting, running, done}}` (`done` is the count
History knows, best effort) and the confirm `{batch: {waiting, running, removed}}`. Only `cancel` takes a batch; there is no pause,
move or priority for a batch.

**The wire** (schema `stablenew.review-gateway-sync.v1`, additive; no version change).

| Member | Value |
|---|---|
| `control_request.target` of `queue_op` | Also `{batch: <8 to 64 characters of letters, digits and hyphens>}` with `op: cancel` (hold and resume: section 61); a gateway that does not list `queue_batch` refuses it |
| `receipt.result.queue_op.batch` | `{waiting, running}` and `done` (prepare) or `removed` (confirm) |
| `receipt.result.clip_batch.batch_id` | The id the clips were grouped under, which the receipt's button names; removed for a gateway without `queue_batch` |
| queue section `batch_cancel` | `true` when this PC cancels a batch, sent only to a gateway that lists `queue_batch` |
| health `features` | `queue_batch` |

**Not verified.** A real queue. A cancelled job's picture stays marked as sent for rework.

## 45. The phone catches up with the recipe library (RECIPES-3 RC-4)

A phone page change (`review_gateway/static`) plus one PC change; additive, and an older PC or gateway is answered as it
was. Design: [RECIPES-3](../../work_packages/RECIPES-3_desktop_recipe_library_design.md) sections 6 and 10. Extends
sections 35 and 37. The pipeline is untouched.

| Case | Now |
|---|---|
| Recipes of the other clip forms | A sheet's Recipes list shows this form's recipes, then a heading **Other clip recipes** with the rest (Make and Again are one group, Continue the other). Page-side only: entries already carry `kind`, `target` and `applies`. |
| What an apply did | One line, the desktop's sentence: "Filled from “X”: ... Not applied: ...", and a details list (`li[data-key][data-state]`) with the reason for each value not applied (no such setting on this form, helper not on this PC, engine not offered, a name over the limit). The report is `core/applied.js`; the sheet announces it on the new bus topic `form:applied`. |
| Any length | Applies on Again and Continue as its own chip (the PC uses the engine's nearest length, and the line says so); on Make a length the engine lacks moves to the nearest preset and says "moved from X s". At most two chip rows. |
| `smooth` | An absent `smooth` leaves the toggle alone (RC-0). Continue's recipe form now has the key (that form alone is **version 2**, `clip_sets.RECIPE_FORM_VERSION`; the action sets, `SETTINGS_VERSION`, stay at 1 so `setting_unknown` still refuses an unknown key from a version-1 phone); the phone's own sheet has no such toggle, so it reports it not applied. A phone page still at version 1 is answered (the PC tolerates the older set's keys); a version-3 phone is refused `setting_unknown`. |
| A stale editor | The open editor watches the list. A clean one reloads with "Updated from the desktop, 14:05". An edited one shows a banner naming the changed fields: **Load theirs** or **Keep editing**. A save the PC refuses `settings_stale` offers **Load theirs** and **Save as a copy** (`recipe_save` target `{recipe: null}`, `copy_of`, "X copy"); a recipe deleted meanwhile (`choice_unavailable`) offers **Save as a new recipe** and **Close**. |
| A rename after a change | A clip or desktop-profile rename names its `revision`, so a recipe changed meanwhile is refused `settings_stale` and offers Load theirs. A phone-saved image recipe and an older PC send the rename they always did. |
| Create tab | A Recipes card opens the list, drawn only when the PC keeps editable recipes (an older PC keeps "coming soon"). |

The shared apply table, `tests/data/clip_recipe_apply_cases.json`, is run against the desktop planner
(`tests/video/test_clip_recipe_apply_cases_rc4.py`) and against the phone sheets
(`tests/phone_e2e/test_recipe_apply_cases.py`); where the phone's form differs by design (no smooth, seed or preset on
Continue, no start frame on Again), the table says so per surface. The page's pure wording is also run under Node
(`tests/review_gateway_service/test_recipe_pages_js.py`).

**Gateway deploy.** The page files changed, so the phone needs the gateway deployed to see them; the PC change (the Continue recipe form's version 2)
is harmless without it.

**Not verified.** The 8-poll "Load theirs" wait (about 20 s) is as long as the phone waits for
the PC's next sync; a PC that never republishes leaves the old copy with a message.

## 46. The clip screen (CLIP-REVIEW CR-2)

A phone page change (`review_gateway/static/features/clipreview/`, `core/clipratings.js`) plus one small PC and gateway
addition; additive, and an older PC or gateway is answered as it was. Design:
[CLIP-REVIEW](../../work_packages/CLIP-REVIEW_design.md) sections 3 and 9 (CR-2). Builds on the wire and evidence of CR-1
(`decision.clip_review`, feature `clip_ratings`, `src/review/clip_review.py`); that contract is unchanged. Not in this
package: variant groups and Best (CR-3), Again, Frame and the Continue and Again sheets from the screen (CR-4), the
Learning view (CR-5).

| Case | Now |
|---|---|
| When it shows | A clip in the triage (from the review stream, a run grid or a lane) opens the clip screen when the PC's `review_lists` section says `clip_ratings`, so both ends take ratings (OD-C6). Otherwise the clip is shown as before. It takes the `item.view` slot after the variants compare (feature order 67 against 65), so a group of variants still goes there. |
| Entry | **Review clips (N)** on Review home (the `review.home` slot, which now also gets `sections`): the Movie clips section's undecided clips in the ordinary stream `#/triage/all:video`. No second inbox. |
| Room | The clip fills the picture screen's frame: at 375 x 812 and 412 x 915 at least 75% of the height under the header, a thin status line, a band of two 2-rem rows and **Delete, ★ Favorite, Keep** at the bottom (with the arrows). Row 1 is the ratings, row 2 the lanes. |
| Ratings | Motion, Action, Prompt and Same person, each a chip that cycles unset, good, bad (Action: unset, yes, partly, no). Nothing is required or preselected. Same person is drawn only for a clip made from a source image (below). A tap that returns to unset sends nothing. |
| One gesture | Swipe right or **Keep**, left or **Delete**, up or **★**. A plain Keep sends the ordinary decision and no `clip_review`. Ratings, if any were tapped, ride on the same decision as `clip_review` (`{"v":1, ...}`, only the categories set), so Undo, the outbox, the receipts and a refusal need nothing of their own. A tap on the clip pauses or plays it. |
| Row 2 | **Continue**, **Harvest** and **Later**, as the PC's lists offer them for a clip: each is a Keep into that lane and moves on; Continue and Harvest then open their workflow's sheet for the clip kept, as a lane chip does on the picture screen. Under **More** (the status line's button) are the rest of the clip lanes (Storyboard, Gallery with its album pick). **Rate** is not offered for a clip: the PC drops clips from a rating sitting (PR 683), so a clip put there would never be rated. Again and Frame arrive with CR-4. |
| Reasons | A Delete with a Motion, Prompt or Same person marked bad asks nothing more: the PC adds the reason it stands for (CR-1). A Delete with none (or only Action "no", which stands for no reason) shows the picture screen's reason row in the same band, taking the second line (the compact row) or both (the older two-line row); it can be ignored and goes with the next decision or its ×. |
| Undo | The existing 8 s strip. The held decision and its ratings are one record, so Undo takes both back and the clip returns with its chips unset. |
| Offline | The ordinary outbox: the decision, with its ratings, waits on the phone and is sent once with its idempotency key when the gateway is back. |
| Refused | A decision the PC refuses is still to be reviewed (the run, the stream and **Review clips (N)** count it), its status line says why, and its chips come back as they were tapped. A decision the gateway will not take is in **N not saved** with its ratings written under the reason, and **Try again** sends the same record. |
| New fact: source image | The phone had no way to know that a clip was made from a source image, so a manifest's `info` may carry `source_image: true` for a clip whose job names one (`OutputDescriber`, `src/review/output_info.py`). It is its own gateway feature, **`clip_source`**, because a gateway deployed with `clip_ratings` alone would refuse the whole manifest over the new member; the PC sends it only to a gateway that lists it. Clips published before this change have no flag until they are published again, so Same person is absent for them (the safe side). |

**Not changed.** The sync schema's `clip_review` and `review_lists.clip_ratings`, the writer and reader, the
category-to-reason map, `SETTINGS_VERSION` and every action set version. The only schema addition is `info.source_image`.
The canonical path, the queue, the runner and the compiler are untouched.

**Gateway deploy.** Deploy the gateway before the PC (the page files and the `clip_source` feature are the gateway's).
Without the new gateway the PC sends no flag, Same person is absent, and everything else works.

**Tests.** `tests/review_gateway_service/test_clip_review_pages_js.py` (the pure rating logic under Node),
`tests/review_gateway_service/test_clip_source.py`, `tests/app/test_review_gateway_clip_source.py`,
`tests/review/test_output_info.py`, and the browser journeys in `tests/phone_e2e/test_clip_review.py` (both viewport
heights, one-gesture keep, ratings, Same person, Undo, offline once, a refusal).

**Not verified.** The browser tests were not run where this was written (Playwright is not installed there); CI runs
them. Nothing was tried on a phone, and playback, tap-to-pause and swipe feel are unobserved (hosted Chromium cannot
play the clips). The source image itself is not shown under More (it is not published for a clip); only whether the clip
has one is said.

## 47. Clip dispositions: Again and Frame (CLIP-REVIEW CR-4)

A phone page change (`review_gateway/static/features/clipreview/`, `core/clipframe.js`, `core/lists.js`,
`features/triage/`), one new lane in the PC's default lists, one new control (`use_frame`) with its gateway feature, and a
frame writer in `src/review/clip_frames.py`; additive. Design:
[CLIP-REVIEW](../../work_packages/CLIP-REVIEW_design.md) sections 6 and 9 (CR-4), OD-C4. Builds on section 46. Not in this
package: variant groups and Best (CR-3), the Learning view (CR-5), a compiler change, smoothing, looping or upscaling.

| Case | Now |
|---|---|
| Row 2 | **Continue**, **Again**, **Frame**, **Harvest**, **Later**, as the PC's lists offer them. Each lane chip is a Keep into that lane; **Frame** is a plain Keep that opens the Frame sheet (below). Again appears only when the PC's lists have the `again` lane, Frame only when they say `use_frame`. |
| Again | New lane `again` (clips; action `rerun_clip`, labelled "Again with changes"; **upload `on_leave`**, OD-C4, as Rework). The chip is a Keep into it and opens the **Again** sheet, which holds today's Again with changes (`rerun_clip`, with variants). A PC without the lane has it on the Continue sheet, as before. **Nothing is queued** until the owner asks the PC and confirms its summary; queueing is still `admit_phone_records` only, with today's lineage (a re-run's `parent_job_id`, a continuation's take). No queue or runner is reachable from the apply modules (RG-100 invariant 6, `test_no_phone_record_can_reach_the_runner`). |
| Done rule | `continue` and `again` are done when a clip made from the item has been decided since it entered the lane (`review_lanes._RESULT_MEDIA`), or by Mark done. The gateway's hold is data driven (`upload: on_leave` in the lists): an `again` Keep waits for the item to leave the lane; Continue, Harvest and Frame upload as any Keep. |
| Make again instead | After any **Delete** of a clip, the chip row offers "✚ Make again instead?" when the PC has the `again` lane. The held Delete becomes a Keep into `again` (one record), nothing is queued, and the row then has **Again ▸**. A Delete a bad rating already explained shows only this (no reasons, section 46); a reason's own rescue (Wrong length: Continue) takes precedence once chosen. |
| Frame | The chip pauses the clip, keeps it (a plain Keep, no lane) and opens the **Frame** sheet: **Last frame** or **This frame · 1.23 s** (the time the clip was paused at; the phone sends it, the PC rounds it to a frame). The sheet asks the PC (`prepare`), shows its summary (which frame, where it comes from) and **Save picture** confirms it. With the PC away, "Save when the PC is back" queues the request on the phone (`step: queue`). |
| What the PC writes | A **new PNG**, `<Output>/clip_stills/<clip sha[:16]>_frame<6 digits>.png`, with the lineage `(job_id, artifact_sha256, frame number)` in a PNG text chunk (`stablenew.clip_frame`: `{"v":1,"job_id","artifact_sha256","frame","source"}`; no path, no engine workflow). The clip's bytes are never changed. `clip_stills` is a root folder the publisher does not treat as working files (`continue_frames` and the others still are), so the picture is published as an ordinary image and Make video and the Rework actions apply to it. It uses the job's recorded frame while it exists and the clip is what the job generated (exact pixels), else it is **decoded from the video** (a smoothed, trimmed, looped or upscaled clip, or a frame the 7-day clean-up recycled); the sheet says which. |
| One file | The name is the clip's digest and the frame, and each receipt's outcome is kept in `use_frame/<receipt>.json` beside the sync ledger, so a replayed record, a repeated tap or the same frame asked again writes nothing ("saved" the first time, "existing" after). |
| Never during a job | `use_frame` runs on the one background slot Harvest uses (`PrepWorker`), so their CPU work never overlaps. Before an extraction starts, a running job (`queue_depth.jobs_running`; an unreadable repository counts as busy) leaves the record unanswered (`StillWorking`) until the next cycle; one already started finishes. It is a bounded FFmpeg child (`clip_frames.decode_frame`), never a generation job: no NJR, queue, runner or GPU. |
| A disposition that cannot run | It says why and the lane is still recorded. A Continue or Again chip whose sheet cannot open (no queue grant, or no video engines published) keeps the clip and says "Nothing to open: ..."; the PC's refusals of a Frame are closed codes (`time_outside`, `variable_frame_rate`, `frame_rate_unknown`, `probe_failed`, `ffmpeg_unavailable`, `clip_unreadable`, `frame_unavailable`, `source_changed`, `use_frame_failed`) that the phone words itself, since a tool's message can name a PC path. A time on a clip whose frame rate varies is refused (the last frame is not). |

**Wire.** `docs/schemas/stablenew.review-gateway-sync.v1.json` gains the control `use_frame` (params `frame`: `last` or
`at`, `time_s` 0 to 86400 with `at` only; target: one video item), its `result.use_frame` (`frame`, `frames`, `seconds`,
`fps`, `source`, `existing`, then `status`, `name`, `width`, `height`, or only `code`) and `review_lists.use_frame: true`.
The gateway lists the feature **`use_frame`** (`sync_app.FEATURES`) and accepts the control for a video item only
(`VIDEO_CONTROLS`). The PC says `use_frame` in its lists only with its job repository and a gateway that lists the
feature, so an older gateway or PC shows no Frame chip. The `again` lane needs no feature: it is a lists entry.

**Not changed.** The compiler, NJR, queue and runner; `admit_phone_records`; every settings or action set
version (`SETTINGS_VERSION` included: an unknown setting is still tolerated); `clip_review` and the CR-1 evidence.

**Gateway deploy.** Deploy the gateway before the PC (the page files and the `use_frame` feature are the gateway's).
Without the new gateway the PC sends no flag, there is no Frame chip, and the Again lane is an ordinary lane.

**Deviation from the design.** The design says to reuse `clip_last_frame` and `decode_clip_to_frames`. The writer uses the
single-frame decode `clip_frames.decode_frame` (PM-3: one bounded FFmpeg child, handed the open file) and the same
recorded-frame evidence `clip_last_frame` reads (`video_workflow_artifact.frame_paths`), because `decode_clip_to_frames`
decodes the whole clip to a folder and one frame is all a Frame needs.

**Tests.** `tests/review/test_clip_frame_keep.py` (real FFmpeg: rounding, lineage, one file, recorded against decoded, the
clip unchanged), `tests/app/test_phone_use_frame.py` (the composed handler: prepare, confirm, queue, restart, refusals,
never during a job, no job queued, the lists flag), `tests/app/test_review_gateway_sources.py` (the publisher),
`tests/review/test_review_lists_lanes_a.py` and `test_review_lanes_a.py` (the lane, its upload hold and done rule),
`tests/review_gateway_service/test_review_lanes_gateway.py` (the hold at the gateway), `test_control_requests.py`,
`tests/app/test_phone_control_protocol.py`, `test_clip_frame_pages_js.py` (the page logic under Node) and the browser
journeys in `tests/phone_e2e/test_clip_dispositions.py`.

**Not verified.** The browser tests were not run where this was written (Playwright is not installed there); CI runs them.
Nothing was tried on a phone: the pause position, "This frame" against what is on screen, and tap feel are unobserved
(hosted Chromium cannot play the clips). The phone cannot show the picture it took until the Output Library has indexed and
the publisher has published it; the receipt says the frame number and where it came from, and the picture then appears in
Review as an ordinary image.

## 48. Variant groups on the clip screen (CLIP-REVIEW CR-3)

A PC derivation (`src/review/clip_group.py`, `src/app/review_gateway_clip_groups.py`), one additive manifest member with
its gateway feature, and a phone group view (`review_gateway/static/features/clipgroup/`, `core/clipgroup.js`,
`core/clipchips.js`); additive, and an older PC or gateway is answered as it was. Design:
[CLIP-REVIEW](../../work_packages/CLIP-REVIEW_design.md) sections 3.3, 4 and 9 (CR-3), OD-C3 and OD-C7. Builds on sections
46 and 47. Not in this package: the Learning view (CR-5), a compiler change, a new queue or runner path.

| Case | Now |
|---|---|
| What is a group | Clips that are variants of one another, and nothing else: (1) the jobs of one batch named **Clip variants** (the phone's P4 batch: Make video or Again with changes with variants), and (2) a clip and its "Again with changes" / "Re-run with tweaks" children (the recorded `parent_job_id` and the `video_rerun_with_tweaks` marker) **with the same source image** (OD-C3). **Never** a group: a desktop batch over several source images, a packs x models batch, a Make-clips batch (other names), clips that only share a name or a time, and a **continuation** (it has no re-run marker, so it is a different request). A group has at most six clips: a bigger family is cut into groups of six, oldest first, so a late member never moves an earlier clip into another group. The group id is the first 16 hex of the SHA-256 of the oldest member's job id, so it stays the same while the family grows. |
| Lookup is by id | Every read is for a known job: the job, the rows next to it that its batch id names (`list_experiment_sibling_entries`, 64 rows each side), its recorded parent and the jobs that name it as their parent (`read_review_child_rows`). **Nothing scans a newest-N window**, so a group older than a long run of later jobs is still whole (the mistake BUG-CONTINUE-CLIP was). At most 48 jobs are read for one clip. A job or source that cannot be read gives no group: the clip is published single, never held back. |
| Same source | Compared, not assumed. A job's NJR freezes the source as `source_identity.original_sha256` when it records one, else the content-addressed name of its prepared source image (`prepared_video_sources/<sha256[:20]>_...`, compared on those 20 hex). A job with neither has an unknown source: a batch still groups it (one batch is one source), a re-run family does not. This is narrower than design 4.2's "same source image SHA-256 as frozen in each NJR": a re-run reuses the parent's path without an expected digest, so the prepared name is the only digest it carries. |
| Published | A clip's manifest gets `clip_group` `{group, order, of, varies?}` (`order` 1 to 6 oldest first, `of` 2 to 6, `varies` a short text of what differs: "Seed 41", at most 40 characters, no control characters), only to a gateway that lists the feature **`clip_groups`** (`sync_app.FEATURES`). A clip published before a later variant existed (the original of a re-run) is joined through the item-sources route (`item_sources` entries gain `clip_group`; never moved between groups), so the group has every member the gateway holds and nothing is published again. A picture is never grouped. |
| Gateway | `item.clip_group` and `clip_group_id` (a column and an index, a migration), `clip_group` on every listed item (null for a single clip), and the run `clipgroup:<id>` that lists one group's members **whatever their state** (decided, pending, refused), oldest first. It is not in the runs list. The gateway checks the shape (the schema's `$defs.clip_group`); `order <= of` is checked by the PC's protocol, since the schema cannot say it. |
| Entry | A clip with a `clip_group` of two or more clips opens the **group view** instead of the clip screen when the PC's lists say `clip_ratings`; it takes the `item.view` slot first (feature `clipgroup`, order 64, before the variants compare, 65). The review stream still lists each undecided clip once; the group view loads the whole group by its id. If it cannot be loaded or has one clip, the clip is shown alone. A PC without CR-3 sends no `clip_group`, so a variants batch is the older compare. |
| The view | One clip is shown full size (**flip**: tap a number to show another, and it starts at the same moment) or all of them (**⇆**, side by side, two across, up to three down: a tap selects a clip; the clips are set to the same moment when the view changes, their loops are not otherwise kept together). Row 1 is the ratings of the clip shown (the clip screen's chips, one set of ratings each clip); row 2 is the numbers (`✓` kept, `✗` deleted, `★` the Best), ⇆ and **★ Best**. Choices: **Delete**, **Keep**, **Best, delete rest**, and the arrows. At 375 x 812 and 412 x 915 the clips have at least 75% of the height under the header with three and six clips (the browser tests measure it). |
| Decided members | A member decided before (here, on another phone, or at the desk) **stays decided**: greyed with what was done, its chips, Keep and Delete off, never decided again by the group's buttons. A member published late joins the next time the group is opened. A group is finished when every member has a decision; half decided keeps the rest in the stream. A refused or unsaved decision is decided again. |
| Best | **★ Best** *marks* a clip still to decide; it is not a decision. **One Best per group**: marking another clip moves the mark, marking it again takes it off, and once a decided clip is the Best no other can be marked. The mark goes with the decisions: the marked clip says `best: true` when decided, every other clip decided while the group has a Best says `best: false`, and a deleted clip is never the Best. Every decision made in the group view says `clip_review.group` and `group_size`, with `best` only once the group has one (the CR-1 wire, unchanged). |
| Best, delete rest | Off until a Best is marked. It **keeps the Best and deletes every other clip still to decide**, as one decision held for the one Undo strip: **no confirm per clip** (OD-C7: it archives, never removes the file), and the button says what it does ("Best, delete rest: keeps Seed 42, deletes 2"). Each deleted clip gets the reason **Too similar** (`duplicate`, which the PC's default lists now offer for clips too) unless a Motion, Prompt or Same person mark already says why, and only when the PC's lists offer it for a clip. Members decided before are left as they are. |
| Undo | The decisions of one Best, delete rest (or of one Keep or Delete) are held by the existing 8 s Undo, so **one Undo restores the whole group**, with every clip to decide and the marks and ratings as they were. |
| Open alone | The status line's **Open alone** shows the clip on the clip screen of section 46, for this visit. |

**Wire.** `docs/schemas/stablenew.review-gateway-sync.v1.json` gains `$defs.clip_group`, used by the manifest and by the
`item_sources` entries. Nothing else changes: `clip_review`, the lists, the controls and every settings or action set
version are as they were, and so is the evidence the PC writes (`video_clip_review`, CR-1).

**Not changed.** The compiler, the NJR, the queue and the runner; `admit_phone_records`; the canonical path.

**Gateway deploy.** Deploy the gateway before the PC (the page files, the migration and the `clip_groups` feature are the
gateway's). Without the new gateway the PC sends no `clip_group`, and the clips are as before.

**Limits, said plainly.**

- **No "Then ▾" in the group view.** The design (3.3) lists it among the group's controls. A clip is sent to a lane from its own screen (**Open alone**), where Continue, Again and Frame are as in sections 46 and 47. This keeps the group's second row to the members, the view and the Best.
- **The Best mark is held on the phone until a decision carries it.** Reloading the page, or another phone, does not see a mark that was never sent. Once a clip is decided as the Best (or Best, delete rest is used) it is on the gateway and shown on every phone. The PC records each `video_clip_review` row on its own and does not check that a group has one Best: the phone does, so a second Best is only possible from two phones deciding at the same moment.
- **Side by side does not keep the loops together,** only the moment the view was changed at.
- **A group that has only one clip left on the gateway** (the others were never published, or have been pruned) is shown as one clip.

**Tests.** `tests/app/test_clip_group.py` (the derivation: the batch and the re-run family, the batch kinds that are not
groups, a continuation, a different source, lookup beyond any recent window, a failed member, a long family cut by age
without moving an earlier group), `tests/app/test_review_gateway_clip_groups.py` (publish, the join of an earlier clip and
of a re-run published later, an older gateway),
`tests/review_gateway_service/test_clip_groups.py` (the gateway: the member, the run by id, decided and late members, the join),
`tests/review_gateway_service/test_clip_group_pages_js.py` (the page logic under Node: one Best, the rest plan, the wire)
and the browser journeys in `tests/phone_e2e/test_clip_groups.py` (the view at both heights with three and six clips,
Best, Best delete rest, one Undo for the group, a decided member greyed, Open alone, an older PC).

**Not verified.** The browser tests were not run where this was written (Playwright is not installed there); CI runs
them, and the group view was written without a browser to look at it. Nothing was tried on a phone: how the six clips
read side by side on a real screen, tap feel, and whether the numbers row is comfortable are unobserved (hosted Chromium
cannot play the clips). Nothing was run against the app or a real job history: the derivation was tested on seeded job
rows.

### 48.1 One Best per group on the PC (owner decision 2026-12-05)

The PC now enforces what the phone only enforced for itself. This replaces the limit above that said the PC records each
`video_clip_review` row on its own: two phones deciding at the same moment could each send a Best for a different clip of
one group.

| Case | Rule |
|---|---|
| Rule | **The later Best wins.** When the PC saves a `video_clip_review` row with `best: true` and a `group`, every *other* clip of that group whose current rating is the Best gets a new revision with `best: false`, then the new Best's own row is appended. "Later" is the order the PC applies the records (under the evidence file's lock), not the time on either phone. The same clip decided Best again keeps its mark and clears nobody. |
| Recorded | The clearing row copies the earlier clip's ratings, group and `group_size`, takes the next revision, and says what moved it: `best_cleared_by` `{artifact_sha256, job_id}` of the new Best, with its own `decision_record_id` (`<record>#best-moved:<16 hex>`). No row is rewritten or removed; readers still take the latest revision (`read_clip_reviews`), so a group shows one Best. |
| Not touched | The clip's Keep or Delete (`review_disposition`) and its other ratings; a decision with `best: false` or no `best`; clips with no group; other groups. The earlier clip is not refused or un-decided, so the phone and gateway still show it as decided. The gateway's copy of the earlier clip's decision still says `best: true` until that item is decided again; the PC's evidence is the authority Learning reads. |
| Retries | The clearing rows are written before the new Best's own row, under one lock, so a save that is not confirmed (the record stays pending and is applied again) ends with one Best, and a record already saved appends nothing again. |

Why not refuse the second Best: the phone has already shown the owner that clip as decided, a refusal would leave it
pending or ask for a decision again for a choice that was valid, and the owner chose it a moment before. Not changed: the
wire, the manifest, the gateway, the phone page, `admit_phone_records`, the canonical path. Code:
`src/review/clip_review.py` (`save_clip_review`, `_clear_other_bests`). Tests: `tests/review/test_clip_group_one_best.py`
(the rule, a third Best, other groups, a failed append retried, six threads deciding at once) and
`tests/app/test_review_gateway_clip_ratings.py` (two records for two clips through `RecordApplier`).

## 49. Rate and close the open Learning experiments from the phone (LEARN-PHONE-OPEN)

The Learned screen's **Finish or close N open experiment(s)** card lists them (supersedes the last row of section 31's
table). Closure rules: `docs/Subsystems/Learning/LEARNING.md` and `src/learning/phone_open.py`. Nothing is sent unasked;
one tap each, or **Send all N**.

| Case | Behaviour |
|---|---|
| The card | Counts, **Send all**, **Close all M finished**, at most 60 collapsed rows. A finished one is only closed. |
| Files gone | No unrated picture file: said on card, row and PC, close only. Some: how many. Nothing sent is refused. |
| Rate on phone | One tap (`queue`): an RG-170 `scores` sitting over the **unrated** pictures, shuffled, the varied value kept off the phone. **Preparing...** until the gateway lists it, then **Open in To rate**. |
| Answers | The `learning_rating` adapter, through `LearningController.record_rating`, all or nothing; it refuses a changed picture or a different score. |
| Rounds | No second sitting while one is unanswered. A longer experiment gets the next round (`id#n`, at most 8). |
| Close | Per experiment or all finished: the PC's summary, then Confirm (no one-tap `queue`, no waiting for an away PC). Only the `closure` block is written. An unrated one closes only by **Close without rating...** (insufficient evidence); **Close all** skips it. |
| Undo | The last 10 closes made here; one made at the desk cannot. |
| Stale | A tap on an old list (by its evidence revision) is refused; nothing changes. |

**Wire** (additive). Feature `learning_open`, paired `feature`/`without` section sources. The finish card may carry
`open {awaiting, finished, offer, rate_revision, close_revision, items[<=60], more}`, the body `closed[<=10]`. Control
`learned` takes `act` `rate`, `rate_all`, `close`, `close_all` or `reopen`, with `experiment` and `revision`; the target
is the finish card's proposal id, the answer `receipt.result.learned.message` or `.why`.

**Tests.** `test_phone_control_learning_open.py` (`tests/app`), `test_learning_open.py` (gateway, `tests/phone_e2e`).

### 49.1 Every "Ready to rate" row can be acted on (LEARN-PHONE-RATE)

Each **Learning tests** row says what it can do: **Rate** (sitting listed) or **Preparing...**; **Send to To rate**
(none yet: the `rate` act above); the PC's sentence for a study rated only there; or **Closed**. Registration unasked is
recent-only. A **Model Comparison** or probe is never registered unasked and is not offered on the finish card. A
comparison is a blind sitting of 16 a round, saved as `learning_model_comparison_rating` (not causal), the model files
named only in the reveal.

**Wire.** Feature `learning_rate_rows`: the `learning` section may carry `finish`, state `closed`, and per row `send`
(the revision) or `pc` (the sentence). Tests: `test_phone_control_learning_rate_rows.py` (`tests/app`).

### 49.2 A Compatibility Probe's review (LEARN-PHONE-PROBE)

A finished probe's row sends one `choice` sitting: its pictures by recipe (up to 4 each, not blind) and the desk
dialog's answers (works, lineage, best recipe, notes), saved only through `src/learning/probe_verdict.py`. A recorded
verdict counts as rated. One is kept per checkpoint: the phone's replaces an earlier one, desk notes included, copied to
`verdicts/history/` (owner, 2026-12-08). Classifying the checkpoint stays on the PC.

**Wire.** Feature `probe_review`: `rating_task.form: "probe"` allows 16 pictures and 9 options (others keep 6/12 and 8).
Without it no probe row is sendable. **Deploy:** gateway, app restart, phone reload. Tests:
`tests/app/test_phone_control_learning_probe.py`, `tests/review_gateway_service/test_rating_probe.py`.

## 50. Rank up to 12 pictures with per-picture answers (RG-RANK)

The `ranking` sitting (RG-170) held 2 to 6 clips and one required order. The image model comparison
(`docs/work_packages/IMG-BAKEOFF_cross_family_image_comparison.md` sections 6, 7) shows 9 to 10 pictures per screen
and wants, for each, a place, a reject, an anatomy flag and a checklist mark. This extends `ranking` and `ranking_csv`;
no new kind, adapter or store. A ranking without per-picture criteria behaves and stores as before (`B>A=C`, "All the same", `<criterion>_order`).

**What a sitting may now hold** (the PC's `validate_spec`, the gateway's `_check_manifest`, and the sync schema agree).

| Part | Rule |
|---|---|
| Pictures per item | A `ranking` item holds up to 12 (schema `clips` 12, the gateway refuses more than 6 for any other kind). A ranking of 7 to 12 pictures with no per-picture criteria is allowed and keeps the old row of buttons. |
| `checklist` | An optional item field of up to 6 lines of at most 120 characters, no PC path. It needs an `adherence` criterion and a `ranking` kind. Shown once above the grid. |
| `scope: "clip"` | An optional criterion field (`item` when absent). Only a `ranking` may use it; the criterion is an `enum`, **not required**, and its id is one of `reject` (`bad`, `blocked`), `anatomy` (`yes`) or `adherence` (`met`, `partly`, `missed`), offering a subset of those values. A per-picture criterion may offer one option (the schema's options minimum is now 1; the PC and the gateway still require two for every other enum). |
| The item criterion | With any per-picture criterion the sitting has exactly one item-level criterion: `rank`, required. The result adapter must be `ranking_csv`. A picture may not be named `none`. |

**Answers** (the envelope is unchanged: `item_id`, `clip_id`, `values`, `notes`).

- The item answer `values.rank` is a strict order of the pictures that are **not rejected**, best first, joined by `>`, with
  no ties and no `=`. When none is left it is `none`; when one is left it is that picture's id. `tie` is not an answer.
  (One left is its id; `none` means none left.)
- Each picture has its own answer `values: {reject, anatomy, adherence}`; the keys the owner did not set are absent, and an
  empty answer clears itself. `reject` takes the picture out of the order (`blocked` is the refusal card), `anatomy` flags it
  whatever its place, `adherence` marks it against the checklist.
- `adherence` is required for every non-rejected picture of an item that has a checklist, and a rejected picture has none.
  An item without a checklist asks for no mark.
- A picture criterion on the item, or the order on a picture, is refused. Nothing else changed in `_checked`: only this
  task's units, criteria and values, all or nothing (`invalid_record`).
- **Where each check runs.** The PC's `_valid_value` checks that the order is exactly the pictures not rejected, from the
  rejects in the same submission, and `_checked` that every item is whole. The gateway checks an order's shape when it is saved
  (each picture at most once, in the item; the rejects may arrive later from the offline queue) and the same rules as the PC
  at Submit, which answers `incomplete` until every item is whole. A clip-scoped sitting's progress ("3 of 20") counts whole
  items, not answers.

**`ranking_csv`.** The sheet of a sitting with per-picture criteria has the columns `item_id`, `rank_order`, `rank_reject`,
`anatomy_flag`, `adherence`, `notes` (only the criteria the sitting has). The three picture cells are `clip:value` joined by
`|`, in the item's picture order: `D:blocked|F:bad`, `B:yes`, `A:met|B:partly`; a cell with nothing to say is empty. As before,
a filled cell that disagrees refuses the whole submission (`already_rated`, nothing written) and the same answers again change
nothing; a desk-filled `rank_reject` that the phone leaves empty also refuses. `is_rated` needs every item's `rank_order`.
**Reveal:** with a `key`, "Mean place per arm" puts the rejected pictures last and tied, each at the mean of the places they
cover (one rejected of four is place 4; two are 3.5; all rejected, the mean of all). A sitting registered by `ranking` below
has no key, so it has no reveal (the key stays with the harness). **Outcome:** `record-outcome` refuses a per-picture
ranking (no outcome row; the harness scores it from `ranking.csv`).

**The phone** (`features/rating/grid.js`; the rest of `features/rating` is unchanged).

| Case | Now |
|---|---|
| The screen | A task with a `scope: "clip"` criterion shows each item as: title, "What was asked", the checklist once above the grid, a 3-column grid of square tiles (the picture fits whole), a one-line status ("Ranked 5 of 8 - 1 rejected - 3 to mark against the checklist"), the item's notes, Previous/Next and Submit. No "Play all" or layout button. |
| A tap | Gives the picture the next place (a badge); a second tap takes it back and the later places move up. When one picture is left it takes the last place itself. The order is saved only when whole; a half-made one is kept in this phone's storage (`rg.rating.order`) across a reload. |
| The tile menu | The `...` on each tile opens the sheet: Reject (bad, blocked), Anatomy problem, and, when the item has a checklist and the picture is not rejected, Met / Partly / Missed. Each button is tapped again to clear. Rejecting removes the picture from the order and drops its mark; a rejected picture's own tap opens its menu (to undo). |
| Hold | A hold of half a second on a tile shows the picture full size; a tap closes it. The hold is not also a tap. |
| Submit | Disabled ("N of M answered") until every item is whole: its order is exactly the pictures not rejected, and each of those has its checklist mark. |
| Pictures | The existing display copies (WebP up to 1280 px, `encode_rating_image`), served by SHA-256. |

**The wire** (additive, no new feature flag): `rating_criterion.scope`, `rating_item.checklist`, `rating_item.clips`
maximum 12, `rating_criterion.options` minimum 1, and `rating_submission.answers` maximum 780 (60 items x 12 pictures + the item
answers). A task's stored "shape" (the guard that a published task with answers cannot change) gains a marker only for a
per-picture criterion or a checklist, so every stored task keeps its shape.

**The builder.** `python -m tools.review_gateway_rating ranking BLIND_FOLDER --task-id ID --title TEXT` reads
`BLIND_FOLDER/ranking_items.json` (`stablenew.img-bakeoff.ranking-items/1`: items with `item_id`, optional `title`, `context`
and `checklist`, and `clips` of `clip_id` A to L and `path` relative to the folder), requires `ranking_key.json` beside it
(`stablenew.img-bakeoff.ranking-key/1`, clip to checkpoint, prompt and seed) but never opens or copies it, and registers the
sitting like `pairs`, `scores` and `choice`: criteria `rank`, `reject`, `anatomy` and, only if some item has a checklist,
`adherence`; result `ranking.csv` in the blind folder, no key. Registering the same folder again is a no-op.

**Tests** (hermetic): `tests/video/test_rating_ranking_grid.py`, `tests/review_gateway_service/test_rating_grid.py`,
`tests/tools/test_review_gateway_rating_ranking.py`, `tests/phone_e2e/test_rating_grid.py`.

**Not verified.** The owner's phone, the live gateway, a real sitting; tile size and the hold are first guesses. Deploy the
gateway first, then the PC app, then reload the phone; an older gateway's schema refuses a per-picture sitting.

## 51. PHONE-STORYBOARD: make a Storyboard from a picture or a clip, and branch a take

Approved 2026-12-07. The phone could continue a Storyboard but not start one. Three item actions use the existing
prepare, summary and confirm steps and `StoryboardSubmissionService`; no second queue or submit path.

| Action (label) | Takes | On confirm |
|---|---|---|
| `storyboard_from_image` ("Storyboard from this") | an image | `create_from_image` with the Make video workflow. Saved on the PC, nothing queued, no takes yet: the first take is made at the desktop. |
| `storyboard_from_clip` ("Storyboard from this clip") | a video | `create_from_clip` with the job that made the clip, which becomes the root. Saved, nothing queued. A clip already in a Storyboard gets a second one, and the summary says so. |
| `branch_take` ("Branch take") | a video that is a take | One more take of the same shot: the same parent and handoff frame, a new seed, queued last through `submit`. |

**Words** are optional, one line of up to 200 characters: a new Storyboard's name (empty: the first 48 characters of the
picture's prompt or the clip's motion words, else the file name), or a branch's replacement motion words (empty: the
take's own prompt, new seed).

**Once only.** A new Storyboard's id comes from the confirming receipt: a repeated confirm makes no second. A branch is admitted like a continuation.

**Refusals** (closed codes): `not_a_take` (new: a root clip or a video outside a Storyboard cannot be branched),
`operation_unsupported`, `video_unavailable`, `prompt_required` (a take with no words), and the existing clip codes.

**The phone.** The three are first in the More panel of the picture and clip screens and on the Make clip and Continue
sheets; a creation's button says **Create**. None is offered while the PC is away (no `queue` step).

**The wire** (additive, no flag): the three actions, `not_a_take`, and `receipt.result.<action>` of
`{storyboard_id, title}`. Deploy the gateway (page, store, schema); either order with the PC is safe.

**Tests.** `test_phone_storyboards.py`, `test_actions.py`, `test_offline_queue.py`, `tests/phone_e2e/test_phone_storyboard.py`.
**Not verified:** phone, live gateway, a GPU take.

## 53. Recipes on the Make clips sheet (BATCH-RECIPES)

The sheet of section 42 has Make a clip's **Recipes** list and **Save as recipe** (`recipeForm`: no new recipe kind), and
an apply fills it as in section 45. A recipe's number seed is that seed for all N clips, and the report says so. Every
job records the recipe; a changed or deleted one is said in the summary, never refused. Page change only (deploy the
gateway). Browser test in CI; not tried on a real phone.

## 54. Continue and Again with changes for many clips (BATCH-CONTINUE)

With clips selected, **Do ▾** offers **Continue** and **Again with changes**, each with its count ("2 of 5"); picture-only entries hide when all are clips. One sheet with the single sheet's fields and recipes (empty keeps each clip's own, typed applies to all; motion lines: section 65), one request per clip (section 43's loop), one summary, one confirm each. A refused clip is named with its reason; the rest go on. The receipt has **Open Queue**; Again's jobs form one group, `Clips again · N clips`, Continue's join none.

**Wire** (additive): `params.batch` on `continue_clip`, `rerun_clip` (prepare only, no `queue` step); `batch.actions` lists them for a gateway whose health `features` has `batch_clips`; `rerun_clip` with variants and a batch is `operation_unsupported`. Deploy page, gateway, PC together. **Limits:** no licence tick in the batch Again sheet (that clip is refused alone). **Helpers** show unless a clip's info names an engine without them; the PC refuses per clip. **Tests:** `test_phone_batch_continue.py`, `phone_e2e/test_batch_continue.py`. **Not verified:** Continue's confirm (FFmpeg), a phone, the live gateway.

## 55. PHONE-RERUN: Run again for an image job

**Run again** on the Rework sheet (image items; offered only when the PC publishes the `replay` section, which needs the gateway feature `replay_job`) runs the recorded recipe again through the desktop's replay path: a new job linked to the original (`compile_replay_intent`, `parent_job_id`). Steps, CFG and Seed can change; then the request is a **variation** (`compile_history_variation`) and the summary shows each change as "original → new". Only a single-stage txt2img recipe can vary; any other image recipe is replay-only. The PC runs `require_execution_admission` at prepare: a model or workflow version no longer registered is refused as `not_registered`, reason in `result.replay_job.why`; there is no "run on the current version" fallback (owner decision pending). PC away: the request waits (`queue` step). Video replay is unchanged.

**Wire** (additive): action `replay_job` (`EXTENSION_ACTIONS`), detail `not_registered`, receipt `result.replay_job`,
section `replay`, settings set `replay_job` v1. Deploy page, gateway, PC together. **Tests:**
`tests/app/test_phone_replay_job.py`, `tests/phone_e2e/test_phone_replay_job.py`. **Not verified:** the owner's phone,
the live gateway, a real replay on the GPU.

## 59. Helper LoRAs on Continue, and global prompts on a pack run (PHONE-HELPER-GLOBALS)

**Continue's helpers.** Each helper slot is "As it was", none, or a LoRA with strengths. `ContinueRequest.helper_loras` is `None` (the root clip's), `()` (none; the Storyboard form drops the root's) or the slots. Desktop Continue and Branch follow it.

**Global prompts.** `run_pack` settings are `settings_version` 2: the four global prompt keys above, defaulting to the desktop's (clipped to 80 characters). A sent value applies to **this run only**: laid over the desktop's current policy (`overlay_current_policy`) and frozen into each job; the desktop's sidebar and saved prompt are never written. Blank words keep the desktop's, as does the published default.

**Compatibility.** The PC publishes the fields only if its host can read the policy (`PhonePreviewHost.global_prompt_policy`), else a request for them is `setting_unknown`. An older gateway or phone runs as before. **Tests:** `test_phone_control_pack_globals.py`, `test_phone_helper_globals_explicit_none.py`, `phone_e2e/test_run_pack.py`.

## 60. About this engine, and Align offers (PHONE-ENGINE)

On Make a clip, **About this engine ▸** opens a sheet over it with a chip per engine, plus the Follow engine: Approved, Experimental or Not approved, warnings, length, the last 10 finished or failed clips, and ratings per category as good of rated (partly), or "No ratings yet." No single score.

**Source (`engine_info.py`, section `engine_info`, feature `engine_info`, refreshed every 300 s).** Approved and warnings are the pickers' own (`make_modes.mode_engine`, `sections_follow.engine_warnings`). Results: the latest 500 completed or failed jobs (`JobRepository.list_recent_jobs`), matched by `job_facts(...).workflow`; ratings: the Clip Review records (`read_clip_reviews`) by job id, tallied by `build_clip_review_report`. An unreadable source gives empty results.

**Align.** Only the Follow engine offers it (`FollowEngine.aligns`). **Align to my picture ▸** (needs a picture) opens Follow a movement (`follow:open`), Align Motion already on. Without the section nothing shows. **Needs a gateway redeploy.** **Tests:** `test_phone_engine_info.py`, `test_engine_info_schema.py`, `phone_e2e/test_engine_info.py`.

## 61. Idle-GPU batches on the phone (IG-5)

The Queue tab shows **Idle-GPU batches (N)** above Waiting: label, "Why: <reason>", state, counts, **Hold** or **Resume** where it applies, and a banner under Hold all batches. No Cancel or Approve (IG-9). Mechanics: [IDLE-GPU-100](../../work_packages/IDLE-GPU-100_idle_batch_inbox.md) section 4.

**Wire.** Queue section `batches` (at most 20; no path, no prompt) and `hold_all_batches`, from the desktop panel's snapshot (gateway feature `queue_inbox`); none with the inbox off. `queue_op` `hold` and `resume` take `target: {batch: <inbox id>}` (up to 64 of `a-z0-9._-`; `cancel` keeps the strict id), prepare then confirm with no sheet. A finished rating batch registers a To Rate sitting titled with the batch, "Why: <reason, one line, no PC path>" first (`rating_sitting.py`; answers under `rating_tasks/inbox_answers`).

**Compatibility.** An older PC or gateway: none shown. **Needs a gateway redeploy, then the PC.** **Tests:** `test_phone_inbox_batches.py`, `test_rating_sitting.py`, `test_queue_inbox_section.py`, `phone_e2e/test_inbox_batches.py`. **Not verified:** a live batch, a phone.

## 62. Full settings on More info (MORE-INFO-2)

More info asks the PC once, on opening, how the item was made: `item_settings` (target `{item}`, prepare only,
read-only; health feature and `review_lists.body.item_settings`), read from the job's NJR, fields bounded. Each prompt
has **Copy**; **Save as recipe** is section 23's `recipe_save` with the PC's values; only **Save** saves. PC away: a
line says they appear when it is back. An older PC or gateway, or no `queue` grant: the old panel. **Needs a gateway
redeploy and an app restart.** Design, fields, bounds: the `src/app/phone_control/item_settings.py` docstring.

**Again with changes on another engine:** `review_lists.body.again_engine`; the `phone_control/clip_again.py` docstring.

## 63. Viewing options (GALLERY-VIEW)

Controls (`core/view.js`) over a lane's items and a run's grid: **List** or **Grid**, **-** and **+** thumbnail size (four steps) and **All / Pictures / Clips**, where the list holds both; a run's grid has no List. Kept per phone (`rg.view.mode`, `size`, `type`) for every lane and run. A filter that hides all offers **Show all**. Select all, Select waiting, Step through, Do, Keep the rest, Fix all and Rate these act on what is shown (Delete this run takes all); a filter change deselects what it hides. A Grid tile is named with the row's words, marks a clip and a moved item, and leaves Fix, Make video and Continue to the item screen and List. A refresh with nothing new leaves the nodes alone. **Tests:** `phone_e2e/test_gallery_view.py`, `test_gallery_view_js.py`. **Not verified:** a phone.

## 64. What the AI saw (PHONE-AI-LOOK-CHIP)

`ai_looks` (`phone_control/ai_looks.py`, `LookIndex.look_for`): newest 2,000 sent pictures, closed values, ≤60 KB.
Normal triage only: a lane-line chip (**AI: face? +1**, **AI: clean**); its sheet only tells, More info says the state.
None for a hidden or failed look, or without a lane line. Deleting one unrated picture with findings then offers up to
two dashed **AI: Face?** chips on the chip row; a tap is that normal reason (SR200-8).
**Needs a gateway redeploy, then the PC.** **Tests:** `test_phone_ai_looks.py`, `phone_e2e/test_ai_{look_chip,delete_reason}.py`.
**Not verified:** a phone; unrated sitting pictures may show a chip.

## 65. A motion line for each picture or clip (PHONE-BATCH-MOTION)

Make N clips (Motion ideas ▸ **Each picture**), Continue and Again: the AI drafts, the owner edits, then summary and
Queue (`features/clips/lines.js`). **Wire:** `clip_batch` `params.item_motion`
(`{library_id, sha256, motion}`), gated on engines `batch.item_motion` and gateway `clip_motion`; Continue and Again
only set each `settings.motion`. Tests: `test_batch_motion_lines.py`. **Not verified:** phone, live gateway, AI, GPU.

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
