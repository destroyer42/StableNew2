"""The PC-facing sync API (LAN only, S2). Every request carries the per-installation sync secret."""

from __future__ import annotations

import hmac
import logging
from collections.abc import AsyncIterator
from functools import partial

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from . import catalog_sections
from .contract import SCHEMA_VERSION, Contract, ContractError
from .deploy_inbox import DeployInbox
from .errors import GatewayError
from .media import is_digest
from .motion_routes import sync_motion_routes
from .motion_store import MotionStore
from .phone_contract import FEATURES
from .push_crypto import VapidKey
from .push_routes import sync_push_routes
from .push_store import PushStore
from .rating_routes import sync_rating_routes
from .rating_store import RatingStore
from .store import Store
from .timing_routes import sync_timing_routes
from .timing_store import TimingStore
from .upload_routes import sync_upload_routes
from .upload_store import UploadStore
from .use_routes import sync_use_routes
from .use_store import UseStore
from .wakeups import OUTBOX_WAIT_MAX, wait_seconds
from .web import EXCEPTION_HANDLERS, read_json, refusal

PAGE_DEFAULT = 200
PAGE_LIMIT = 500
#: Optional parts of the v1 contract this gateway accepts, listed by health so a PC sends them only here (an older
#: gateway's schema would refuse the whole payload). ``item_batch``: the manifest's ``batch`` (N5 inbox grouping).
#: ``item_parent``: the manifest's ``parent`` (PHONE-FAST rework lineage). ``item_withdraw``: the withdrawals route.
#: ``item_source``: the manifest's ``source`` and the item-sources route (PHONE-FAST review sections).
#: ``item_input``: the manifest's ``input`` and ``input_missing`` (the image a desk job started from).
#: ``rating_tasks``: the RG-170 rating routes.
#: ``deferred_actions``: the choice catalog route (RG-160 requests made while the PC is away).
#: ``item_info``: the manifest's ``info`` (NAME-INFO "More info").
#: ``item_file_name``: ``info.file_name``, the descriptive name Immich uploads under.
#: ``rework_settings`` (PHONE-REWORK-KNOBS): ``params.settings`` on rework requests, the receipt's ``settings`` and
#: summary ``changes``, the catalog's ``actions`` and ``info.phone_settings``.
#: ``control_requests`` (PHONE-CONTROL): control records and what their answers may carry (``result``,
#: ``job_ids_truncated``, the new detail codes). ``catalog_sections``: the sections route.
#: ``review_lanes`` (REVIEW-LANES): decisions may carry reasons, a note, a lane and a pair, the ``review_lists`` and
#: ``lanes`` sections are taken, and so is the ``lane_op`` control.
#: ``clip_refusals`` (BUG-CONTINUE-CLIP): the ``receipt.detail`` codes saying why a video has no job.
#: ``item_stage_group`` (REVIEW-LANES LANES-H): the manifest's ``stage_group`` and ``stage_group`` on the item-sources
#: route (a job's stage versions of one picture, grouped for a phone that asks with ``?groups=1``).
#: ``outbox_wait`` (PHONE-LATENCY): the outbox read takes ``wait=<seconds>`` (at most ``OUTBOX_WAIT_MAX``) and is held
#: until a record the PC has not read yet is there. A PC that does not ask is answered at once, as before.
#: ``learning_loop`` (LEARN-LOOP LOOP-3): the ``learned`` section, the ``learned`` control and a Learning test's
#: ``card``.
#: ``clip_ratings`` (CLIP-REVIEW): a decision may carry ``clip_review``, and the ``review_lists`` section may say
#: the PC takes it.
#: ``clip_source`` (CLIP-REVIEW CR-2): a manifest's ``info`` may say ``source_image`` (a clip made from a picture), which
#: is what lets the phone offer "Same person". It is its own feature because a gateway deployed with ``clip_ratings``
#: only would refuse the whole manifest.
#: ``lane_hold`` (LANE-FREE): a decision may be ``hold`` (a lane without a Keep or a Delete), the ``review_lists``
#: section may say the PC takes it, and a lane item may be ``held``.
#: ``lane_item_note`` (DELETE-OWN-LANE): the PC may list the lane ``deleted``, whose items may carry their ``note`` and may
#: have a copy here again after they were purged.
#: ``clip_helpers`` (PHONE-HELPERS): the ``engines`` section may say which engines take helper LoRAs and publish their
#: catalog, and a manifest's ``info`` may carry a clip's ``helpers``.
#: ``recipe_editor`` (RECIPES-2): the ``recipe_order`` control, ``recipe_save``'s ``revision`` and ``copy_of``, the
#: ``recipe_forms`` section and the pages ``recipes/<n>``.
#: ``recipe_extras`` (MODEL-RECIPE-EXTRAS-PHONE): the ``recipe_extras`` control and section, and ``run_pack``'s
#: ``recipe_extras`` switch and its result's ``why``.
#: ``character_coach`` (CTW-1): the ``characters`` section's ``coach`` and ``walk``, and the ``character_plan``
#: control.
#: ``character_pictures`` (CHAR-TRAIN-3B1): the ``character_pictures`` section and control.
#: ``character_set`` (CHAR-TRAIN-3B2): the ``character_set`` section, and the control's acts ``missing`` and ``export``.
#: ``character_reference`` (CTW-2): the ``character_reference`` section and control.
#: ``character_angles`` (CTW-3): the ``character_angles`` section and control.
#: ``lora_labels`` (LORA-LABEL-IN-APP): the ``lora_labels`` section and control.
#: ``motion_harvest`` (PHONE-MOTION PM-1): the ``motion_harvest`` control, its result, and the ``review_lists`` section
#: may say the PC takes it.
#: ``motion_media`` (PHONE-MOTION PM-2): the ``motions`` section and the movement preview upload route.
#: ``follow_motion`` (PHONE-MOTION PM-3): the ``follow_motion`` item action (image or clip), its
#: ``result.follow_motion`` and the ``follow_engine`` section.
#: ``clip_batch`` (PHONE-BATCH PB-2): the ``clip_batch`` control (Make clips: one settings set for up to 50 pictures,
#: target ``{items}``), its ``result.clip_batch`` and the ``engines`` section's ``batch`` member.
#: ``phone_batch`` (PHONE-BATCH PB-3a): ``params.batch`` on ``fix_face``, ``fix_hands`` and ``fix_both`` (prepare or
#: queue), their ``result.<fix>.runs_before`` and the ``settings`` section's ``batch`` member.
#: ``batch_tweak`` (PHONE-BATCH PB-3b): ``prompt_edit`` among those actions (Tweak prompt for many pictures).
#: ``batch_clips`` (BATCH-CONTINUE): ``continue_clip`` and ``rerun_clip`` among those actions (Continue and Again with
#: changes for many clips).
#: ``replay_job`` (PHONE-RERUN): the ``replay_job`` item action (run a finished picture's job again, or as a variation),
#: its ``result.replay_job``, the ``not_registered`` detail and the ``replay`` section.
#: ``use_picture`` (PHONE-PICTURE-TOOLS): the ``use_picture`` item action (a new picture guided by this one's pose,
#: outlines, depth or face), its ``result.use_picture`` and the ``use_picture`` section.
#: ``fix_eyes`` (EYE-REPAIR-PASS): the ``fix_eyes`` item action (repair only a picture's eyes), its ``result.fix_eyes``
#: and the ``fix_eyes`` section.
#: ``paint_part`` (PHONE-PICTURE-TOOLS slice 2): the ``paint_part`` section and ``params.drawing`` (what was painted over
#: a picture, as strokes) on ``use_picture``.
#: ``motion_scene`` (MOTION-SCENE): the ``motion_scene_save`` control (save a clip's whole movement), the
#: ``motion_scene`` item action (run a saved movement with this picture), their results and the ``motion_scenes`` section.
#: ``model_pages`` (MODEL-PAGE): the ``model_pages`` sections (what the PC knows about each picture model).
#: ``model_next_tests`` (NEXT-TESTS-ON-ANALYTICS): in them, ``next`` (what to test next on a model) and ``gaps`` (what the
#: PC's files and the catalogue do not share).
#: ``engine_info`` (PHONE-ENGINE): the ``engine_info`` section (what the phone's engine sheet says about each engine).
#: ``item_settings`` (MORE-INFO-2): the ``item_settings`` control (More info's full prompt and settings, prepare
#: only), its ``result.item_settings``, and the ``review_lists`` section may say the PC takes it.
#: ``queue_batch`` (PHONE-BATCH PB-5): ``queue_op`` may target ``{batch}`` (cancel the waiting jobs of a batch), its
#: ``result.queue_op.batch``, the ``queue`` section's ``batch_cancel`` and ``result.clip_batch.batch_id``.
#: ``queue_runtime_hold`` (POISON-HOLD): ``pc_status.queue.state`` may be ``held``, the ``queue`` section's ``held`` may
#: be ``runtime`` and carry ``held_reason``.
#: ``queue_video_hold`` (VIDEO-BACKEND-HOLD-RECHECK): the ``queue`` section's ``held`` may be ``video`` (ComfyUI did
#: not start, the GPU looks fine) and ``queue_op`` ``try_again`` (no target) lets the PC release that hold.
#: ``queue_order`` (PHONE-QUEUE-REORDER): the ``queue`` section's ``moves``, ``chip`` and ``queued[].time``, and
#: ``queue_op`` ``move_up``, ``move_down`` and ``move_back`` with a ``{job}`` target.
#: ``queue_inbox_decide`` (PHONE-IDLE-BATCH-OK): a batch's ``can_approve`` and ``can_cancel`` in that section, and
#: ``queue_op`` ``inbox_approve`` and ``inbox_cancel`` with a ``{batch}`` target (an inbox batch id).
#: ``queue_stray_stop`` (OOM-FIRST-AID): that section's ``stray`` (a leftover engine of ours, beside a memory hold) and
#: ``queue_op`` ``stop_stray`` (no target).
#: ``queue_mac_hold`` (FARM-6A): the ``queue`` section's ``mac_hold`` (the job open on the Mac) and ``queue_op``
#: ``mac_check``, ``mac_release`` and ``mac_release_unreadable`` with a ``{job}`` target.
#: ``queue_running_jobs`` (FARM-2A-4): the ``queue`` section's ``running_jobs``, every running job with its ``worker``.
#: ``queue_two_slots`` (FARM-2B-3): that section's ``two_slots`` (the setting for one job on each computer) and
#: ``queue_op`` ``two_slots_on`` and ``two_slots_off`` (no target).
#: ``queue_pause_note``: that section's ``pause_note`` (who paused the queue and since when).
#: ``follow_setting`` (COMPOSE-SCENE-FORM): the ``follow_setting`` section (whether ``follow_motion`` takes a setting
#: picture, ``setting_library_id`` and ``setting_sha256``).
#: ``worker_choice`` (FARM-PHONE-WORKER-CHOICE): the ``worker_choice`` section, ``run_pack``'s ``worker`` (this PC or the
#: Mac) and its ``result.run_pack.worker``.
#: ``queue_inbox`` (IG-5): the ``queue`` section's ``batches`` and ``hold_all_batches`` (idle-GPU inbox batches the PC
#: shows in its Queue panel) and ``queue_op`` ``hold`` and ``resume`` with a ``{batch}`` target (an inbox batch id).
#: ``use_frame`` (CLIP-REVIEW CR-4): the ``use_frame`` control (Frame: a clip's last or paused frame kept as a new
#: picture), its ``result.use_frame``, and the ``review_lists`` section may say the PC takes it.
#: ``clip_groups`` (CLIP-REVIEW CR-3): the manifest's ``clip_group`` (a clip's place in a group of variants), the same on
#: the item-sources route for an earlier member of a group, and the run ``clipgroup:<id>`` that lists a group's members.
#: ``learning_open`` (LEARN-PHONE-OPEN): the ``learned`` section's ``cards[].open`` and ``closed`` members and the
#: ``learned`` control's ``rate``, ``rate_all``, ``close``, ``close_all`` and ``reopen`` acts (with ``experiment``).
#: ``learning_rate_rows`` (LEARN-PHONE-RATE): the ``learning`` section's ``finish``, ``experiments[].send`` and ``pc``
#: members and the ``closed`` experiment state.
#: ``assist_ready`` (PHONE-AI-ASKS): the ``assist`` section (whether the PC's AI help would answer now) and
#: ``result.assist.unavailable`` ``worker_away``.
#: ``pack_variations`` (PHONE-PACK-VARIATIONS): ``run_pack``'s ``row_slots``, ``result.assist.variations`` and the
#: ``pack/<id>`` section's ``slots`` and ``plain_variations`` members.
#: ``ai_looks`` (SR200-7): the ``ai_looks`` section (what the PC's AI saw in a picture; the phone only shows it).
#: ``clip_rated`` (PC-RATINGS-LEFT): the ``clip_rated`` section (the rating that stands for each clip, and since when).
#: ``face_models`` (INSTANTID-USE): the ``face_models`` section, and a face entry's model and numbers in ``row_units``.
#: ``face_match`` (REFPACK-FACE-SCREEN): the ``face_match`` section (a word and a number the phone only shows).
#: ``clip_motion`` (PHONE-BATCH-MOTION): ``clip_batch``'s ``item_motion`` (a motion line for each picture) and the
#: ``engines`` section's ``batch.item_motion``.
#: ``assist_retry`` (PHONE-AI-RETRY): the ``assist`` control's ``retry``, ``result.assist.retry`` and the reason
#: ``retry_gone``.
#: ``assist_say`` (PHONE-AI-SAY): the ``assist`` control's ``phone_action`` ask, ``result.assist.action`` and
#: ``offered``, and the ``assist`` section's ``say``.
#: ``movement_setup`` (MOVE-B2): rating sets with ``form: setup`` (the phone's Movement setup screen).
#: ``pack_fit`` (PMF-1): the ``pack_fit`` section (each pack's mark for each model family the PC has).
#: ``pack_size_offer`` (KLEIN-COMFY-SIZES): a mark's ``size_offer`` (the nearest size the model makes).
#: ``pack_words`` (PMF-5): the ``pack_words_save`` control and the ``pack_sections`` and ``pack_words`` sections (a
#: pack's own words for a model family, read and saved from the phone).
#: ``device_grants`` (PHONE-UPDATE-TOGGLE): ``/sync/v1/device-grants``, the PC's change of a phone's update grant.
#: ``device_grant_queue`` (PHONE-QUEUE-TOGGLE-GATEWAY): the same route carries the queue grant.
#: ``phone_upload`` (PHONE-UPLOAD): the ``uploads`` section, the ``file_upload`` record and ``/sync/v1/uploads/{id}``.
#: ``pc_runs`` (PHONE-NOTIFY): ``pc_status.runs``, when the PC's last run finished.
#: ``picture_loras`` (PHONE-LORA-PICKER): the ``picture_loras`` section (the LoRAs that fit each checkpoint).
#: ``rating_outlook`` (TO-RATE-FLOW): ``/sync/v1/rating-outlook``, why the phone has nothing to rate.
#: ``rating_history`` (TO-RATE-HISTORY): ``/sync/v1/rating-history``, the PC's list of every set it ever sent.
#: ``push_switch`` (PHONE-NOTIFY): ``/sync/v1/push``, how many phones get notifications and the switch for all of them.
#: ``setting_sources`` (UXM-05): an ``action_summary``'s ``settings_sources`` (what decided each setting of the run).
#: ``control_use`` (CONTROL-USE-COUNT): ``/sync/v1/control-use``, the phones' control counts for the PC.
#: The list is ``phone_contract.FEATURES``, written from ``docs/schemas/phone_contract/`` (PHONE-UX-29).
_WRITE_BUFFER = 1024 * 1024
_LOG = logging.getLogger("review_gateway")


class _SyncSecret:
    """Refuse everything, including unknown paths, without ``Authorization: Bearer <secret>``."""

    def __init__(self, app: ASGIApp, secret: bytes) -> None:
        self.app = app
        self.expected = b"Bearer " + secret

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":
            return
        sent = dict(scope["headers"]).get(b"authorization", b"")
        if not hmac.compare_digest(sent, self.expected):
            await refusal(401, "unauthorized")(scope, receive, send)
            return
        await self.app(scope, receive, send)


async def _drain(stream: AsyncIterator[bytes]) -> None:
    """Read what is left of an authenticated upload: urllib and others only read a reply after sending."""

    async for _chunk in stream:
        pass


def build_sync_app(
    store: Store,
    contract: Contract,
    secret: bytes,
    deploys: DeployInbox | None,
    ratings: RatingStore,
    timings: TimingStore,
    motions: MotionStore | None = None,
    uploads: UploadStore | None = None,
    pushes: PushStore | None = None,
    push_key: VapidKey | None = None,
    uses: UseStore | None = None,
) -> Starlette:
    async def payload(request: Request, name: str) -> dict:
        body = await read_json(request)
        try:
            contract.validate(name, body)
        except ContractError as error:
            _LOG.warning("refused sync payload: %s", error)  # field path only, never values
            raise
        return body

    async def health(_request: Request) -> Response:
        return JSONResponse(
            {"status": "ok", "schema_version": SCHEMA_VERSION, "features": list(FEATURES)}
        )

    async def items(request: Request) -> Response:
        manifest = await payload(request, "item_manifest")
        status, missing = await run_in_threadpool(store.publish, manifest)
        return JSONResponse({"status": status, "missing": missing})

    async def receive_media(digest: str, stream: AsyncIterator[bytes]) -> bool:
        """Stream one declared upload to disk. Returns False when it was already stored."""

        writer = await run_in_threadpool(store.upload, digest)
        if writer is None:
            # A stop between storing a file and marking its items ready is repaired by sending it again.
            await run_in_threadpool(store.stored, digest)
            return False
        try:
            buffer = bytearray()
            async for chunk in stream:
                buffer += chunk
                if len(buffer) >= _WRITE_BUFFER:
                    await run_in_threadpool(writer.write, bytes(buffer))
                    buffer.clear()
            await run_in_threadpool(writer.write, bytes(buffer))
            await run_in_threadpool(writer.commit)
        finally:
            writer.discard()
        await run_in_threadpool(store.stored, digest)
        return True

    async def media(request: Request) -> Response:
        digest = request.path_params["digest"]
        if not is_digest(digest):
            raise GatewayError(404, "not_found")
        if request.method == "HEAD":
            return Response(status_code=200 if store.media.size(digest) is not None else 404)
        stream = request.stream()
        try:
            try:
                created = await receive_media(digest, stream)
            except GatewayError:
                await _drain(stream)
                raise
            await _drain(stream)
        except ClientDisconnect:
            return Response(status_code=400)
        return JSONResponse({"status": "stored"}, status_code=201 if created else 200)

    async def outbox(request: Request) -> Response:
        try:
            after = int(request.query_params.get("cursor", "0"))
            limit = int(request.query_params.get("limit", str(PAGE_DEFAULT)))
        except ValueError:
            raise GatewayError(400, "invalid_cursor") from None
        if not (0 <= after < 2**62 and 1 <= limit <= PAGE_LIMIT):
            raise GatewayError(400, "invalid_cursor")
        # PHONE-CORE PP-1: optional device fields the PC says it understands.
        last_seen = request.query_params.get("device_fields") == "last_seen_at"
        # PHONE-LATENCY: only the first page waits, and only while every pending record has been read already.
        wait = (
            wait_seconds(request.query_params.get("wait"), OUTBOX_WAIT_MAX) if after == 0 else 0.0
        )
        if wait:
            generation = store.outbox_added.generation
            if not await run_in_threadpool(store.outbox_undelivered):
                await store.outbox_added.wait(generation, wait)
        page = partial(store.outbox_page, after, limit, last_seen=last_seen)
        return JSONResponse(await run_in_threadpool(page))

    async def acknowledgements(request: Request) -> Response:
        body = await payload(request, "acknowledgement")
        return JSONResponse({"status": await run_in_threadpool(store.acknowledge, body)})

    async def pairing_offers(request: Request) -> Response:
        await run_in_threadpool(store.add_offer, await payload(request, "pairing_offer"))
        return JSONResponse({"status": "accepted"})

    async def device_revocations(request: Request) -> Response:
        body = await payload(request, "device_revocation")
        known = await run_in_threadpool(store.revoke_device, body["device_id"])
        return JSONResponse({"status": "revoked" if known else "unknown_device"})

    async def device_grants(request: Request) -> Response:
        # PHONE-UPDATE-TOGGLE: sync side only, behind the sync secret; no phone route ever changes scopes.
        body = await payload(request, "device_grant")
        scope = "admin" if "admin" in body else "queue"  # the contract allows exactly one
        change = partial(store.set_device_grant, body["device_id"], scope, body[scope], body["seq"])
        return JSONResponse({"status": await run_in_threadpool(change)})

    async def pc_status(request: Request) -> Response:
        await run_in_threadpool(store.set_pc_status, await payload(request, "pc_status"))
        return JSONResponse({"status": "stored"})

    async def withdrawals(request: Request) -> Response:
        body = await payload(request, "item_withdrawal")
        count = await run_in_threadpool(store.withdraw, body["library_ids"])
        return JSONResponse({"withdrawn": count})

    async def ended_reworks(request: Request) -> Response:
        body = await payload(request, "rework_ends")
        return JSONResponse({"ended": await run_in_threadpool(store.end_reworks, body["jobs"])})

    async def choice_catalog(request: Request) -> Response:
        await run_in_threadpool(store.set_choice_catalog, await payload(request, "choice_catalog"))
        return JSONResponse({"status": "stored"})

    async def catalog_section(request: Request) -> Response:
        body = await payload(request, "catalog_section")
        if body["name"] != request.path_params["name"]:
            raise GatewayError(422, "invalid_payload")
        definition = catalog_sections.body_definition(body["name"])
        try:
            contract.validate(definition, body["body"])
        except ContractError as error:
            _LOG.warning("refused sync payload: %s", error)  # field path only, never values
            raise
        await run_in_threadpool(store.set_catalog_section, body)
        return JSONResponse({"status": "stored"})

    async def item_sources(request: Request) -> Response:
        body = await payload(request, "item_sources")
        pairs = [(entry["library_id"], entry["source"]) for entry in body["items"]]
        groups = {
            entry["library_id"]: entry["stage_group"]
            for entry in body["items"]
            if "stage_group" in entry
        }
        clip_groups = {
            entry["library_id"]: entry["clip_group"]
            for entry in body["items"]
            if "clip_group" in entry
        }
        labelled = await run_in_threadpool(store.label_sources, pairs, groups, clip_groups)
        return JSONResponse({"labelled": labelled})

    async def immich_receipts(request: Request) -> Response:
        cursor = request.query_params.get("cursor", "")
        return JSONResponse(await run_in_threadpool(store.immich_receipts, cursor))

    def deploy_inbox() -> DeployInbox:
        if deploys is None:
            raise GatewayError(404, "not_found")
        return deploys

    async def deploy_requests(request: Request) -> Response:
        inbox = deploy_inbox()
        body = await payload(request, "deploy_request")
        status = await run_in_threadpool(inbox.submit, body)
        _LOG.info(
            "deploy request accepted"
        )  # never the commit or request id: the deployer's history has them
        return JSONResponse({"status": status, "request_id": body["request_id"]}, status_code=202)

    async def deploy_status(_request: Request) -> Response:
        return JSONResponse(await run_in_threadpool(deploy_inbox().status))

    return Starlette(
        routes=[
            Route("/sync/v1/health", health, methods=["GET"]),
            Route("/sync/v1/items", items, methods=["POST"]),
            Route("/sync/v1/media/{digest}", media, methods=["PUT", "HEAD"]),
            Route("/sync/v1/outbox", outbox, methods=["GET"]),
            Route("/sync/v1/acknowledgements", acknowledgements, methods=["POST"]),
            Route("/sync/v1/pairing-offers", pairing_offers, methods=["POST"]),
            Route("/sync/v1/device-revocations", device_revocations, methods=["POST"]),
            Route("/sync/v1/device-grants", device_grants, methods=["POST"]),
            Route("/sync/v1/immich-receipts", immich_receipts, methods=["GET"]),
            Route("/sync/v1/deploy-requests", deploy_requests, methods=["POST"]),
            Route("/sync/v1/deploy-status", deploy_status, methods=["GET"]),
            Route("/sync/v1/pc-status", pc_status, methods=["PUT"]),
            *(sync_push_routes(pushes, push_key, store, payload) if pushes and push_key else []),
            *sync_rating_routes(ratings),
            *sync_timing_routes(timings),
            *(sync_use_routes(uses, payload) if uses is not None else []),
            *(sync_motion_routes(motions) if motions is not None else []),
            *(sync_upload_routes(uploads) if uploads is not None else []),
            Route("/sync/v1/withdrawals", withdrawals, methods=["POST"]),
            Route("/sync/v1/rework-ends", ended_reworks, methods=["POST"]),
            Route("/sync/v1/item-sources", item_sources, methods=["POST"]),
            Route("/sync/v1/choice-catalog", choice_catalog, methods=["PUT"]),
            Route("/sync/v1/catalog-sections/{name:path}", catalog_section, methods=["PUT"]),
        ],
        middleware=[Middleware(_SyncSecret, secret=secret)],
        exception_handlers=EXCEPTION_HANDLERS,
    )
