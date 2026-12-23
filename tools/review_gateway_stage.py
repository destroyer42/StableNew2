"""Fill the staging gateway with fixtures, make a pairing code for it, or wipe it (PHONE-CORE PS-1).

    python -m tools.review_gateway_stage seed
    python -m tools.review_gateway_stage pair [--admin]
    python -m tools.review_gateway_stage reset [--ct 121]

It talks to staging only: ``--target production`` is refused, and so are staging settings that share production's
address, certificate or secret. The fixtures are generated here (the shapes of the PHONE-CORE browser tests' seeder):
small one-colour images in several review sections, a named batch, a rework beside its original, a desk input, a video
placeholder that does not play, two stage groups and lanes with items in them (REVIEW-LANES), a rating set, a choice
catalog, the review lists (REVIEW-LANES), a PC status, and the sample queue, video engines, sample pack with its run
settings, learning tests and recipes (PHONE-CONTROL). Nothing comes from the PC's library.

``reset`` deletes nothing itself: the sync API cannot wipe a gateway. It prints one line for the Proxmox host's shell,
which does nothing unless that container's gateway is labelled as an environment other than production.

Exit codes: 0 done; 1 refused or failed; 2 usage or no staging settings; 4 the gateway is unreachable.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import struct
import sys
import zlib
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.app import review_gateway_protocol as protocol
from src.app import review_gateway_settings as rework_settings
from src.app.phone_control import run_pack
from src.app.phone_control import sections_recipes as recipe_sections
from src.app.phone_control.plan import ControlContext, Section
from src.app.phone_control.pose_set import pose_section as pose_set_section
from src.app.phone_control.sections import envelope, settings_section
from src.app.phone_control.sections_engines import engines_section
from src.app.phone_control.sections_learned import learned_section
from src.app.phone_control.sections_packs import (
    Pack,
    pack_id,
    pack_pages,
    packs_section,
    page_sections,
)
from src.app.review_gateway_client import (
    GatewayClient,
    GatewayError,
    GatewayUnauthorized,
    GatewayUnavailable,
)
from src.conditioning import identity_unit
from src.gui.controllers.learning_loop_loader import LoopView
from src.learning import decision_rates as rates
from src.learning import learning_digest as digest_kinds
from src.learning import proposal_decisions as acts
from src.learning import study_catalog
from src.learning.learning_journal import JournalEntry, KeepSince
from src.pipeline.prompt_pack_parser import PackRow
from src.review import review_lanes, review_lists
from src.utils.prompt_packs import PromptPackInfo
from tools import review_gateway_targets as targets

EXIT_OK = 0
EXIT_REFUSED = 1
EXIT_USAGE = 2
EXIT_UNREACHABLE = 4
STAGING_CT = 121

_COLOURS = (
    (200, 60, 60),
    (60, 160, 70),
    (60, 90, 200),
    (200, 170, 40),
    (150, 60, 170),
    (40, 170, 170),
)
_PACK_RUN = "20260101_100000_stage_pack"
_BATCH = {"batch_id": "5a9e0000-0000-4000-8000-000000000001", "name": "Staging batch"}
#: REVIEW-LANES: one PC album for the Gallery picker (LANES-G checks 2 and 3).
_ALBUM = "Staging album"
#: REVIEW-LANES LANES-I: one job's stage versions of one picture, as a two-stage and a three-stage group.
_STAGE_RUN = "20260101_140000_stage_pairs"
_STAGE_GROUPS = (
    ("0000000000000a01", ("txt2img", "adetailer")),
    ("0000000000000a02", ("txt2img", "adetailer", "upscale")),
)
#: REVIEW-LANES LANES-D: the lanes the fixture lane items are in, as (lane, action, reasons, state), one per item.
_LANE_RUN = "20260101_150000_stage_lanes"
_LANE_ITEMS = (
    ("rework", "fix_hands", ("hands",), review_lanes.WAITING),
    ("rework", "fix_face", ("face", "eyes"), review_lanes.WAITING),
    ("rework", "desk", ("objects",), review_lanes.WAITING),
    ("rework", "fix_hands", ("hands",), review_lanes.STARTED),
    ("rework", "fix_face", ("face",), review_lanes.DONE),
    ("clip", "", (), review_lanes.WAITING),
    ("rate", "", (), review_lanes.WAITING),
    ("rate", "", (), review_lanes.WAITING),
    ("inbox", "", (), review_lanes.WAITING),
)
_HARVEST_CLIP = "stage-video-0001"  # PHONE-MOTION: the fixture clip, in the Harvest lane
_HELD_LANE_ITEMS = (1, 9)  # LANE-FREE: a Rework and a Later item that are not decided yet


def png(width: int, height: int, colour: tuple[int, int, int]) -> bytes:
    """A decodable one-colour PNG with a darker band, so items differ visibly."""

    rows = bytearray()
    for y in range(height):
        rows.append(0)  # filter: none
        shade = 0.6 if height // 3 <= y < 2 * height // 3 else 1.0
        rows += bytes(int(part * shade) for part in colour) * width

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(bytes(rows)))
        + chunk(b"IEND", b"")
    )


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _media(data: bytes, content_type: str) -> dict[str, Any]:
    return {"sha256": _digest(data), "bytes": len(data), "content_type": content_type}


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def image_item(
    library_id: str, *, run_id: str, source: str, colour: int, **fields: Any
) -> tuple[dict[str, Any], dict[str, bytes]]:
    """One image item's manifest and its bytes by digest. The same name gives the same ``(library_id, sha256)``."""

    tint = _COLOURS[colour % len(_COLOURS)]
    blobs = {
        "thumb_320": png(32, 48, tint),
        "preview_1080": png(120, 180, tint),
        # Bytes after IEND keep it decodable and give each item its own digest.
        "original": png(240, 360, tint) + library_id.encode(),
    }
    manifest = {
        "schema_version": protocol.SCHEMA_VERSION,
        "type": "item_manifest",
        "item": {"library_id": library_id, "sha256": _digest(blobs["original"])},
        "kind": "image",
        "run_id": run_id,
        "created_at": _now(),
        "media": {name: _media(data, "image/png") for name, data in blobs.items()},
        "display": {
            "model": "staging-fixture",
            "prompt_excerpt": "a <b>lighthouse</b>",
            "seed": 42,
        },
        "source": source,
        **fields,
    }
    return manifest, {_digest(data): data for data in blobs.values()}


def video_item(library_id: str) -> tuple[dict[str, Any], dict[str, bytes]]:
    """A video item whose video bytes are placeholders: the page's layout and actions show, playback does not."""

    blobs = {
        "thumb_320": png(32, 48, _COLOURS[2]),
        "mobile_video": b"staging-mobile-clip" * 16,
        "original": b"staging-original-clip" * 16,
    }
    types = {"thumb_320": "image/png", "mobile_video": "video/mp4", "original": "video/mp4"}
    manifest = {
        "schema_version": protocol.SCHEMA_VERSION,
        "type": "item_manifest",
        "item": {"library_id": library_id, "sha256": _digest(blobs["original"])},
        "kind": "video",
        "duration_s": 5.0,
        "run_id": "20260101_130000_stage_clip",
        "created_at": _now(),
        "media": {name: _media(data, types[name]) for name, data in blobs.items()},
        "display": {"model": "wan-fixture", "prompt_excerpt": "a lighthouse", "seed": 7},
        "source": "video",
    }
    return manifest, {_digest(data): data for data in blobs.values()}


def fixture_items(features: frozenset[str]) -> list[tuple[dict[str, Any], dict[str, bytes]]]:
    """The fixture set. Optional manifest parts are sent only to a gateway whose health lists them."""

    items = []
    for number in range(1, 7):
        extra = {"batch": _BATCH} if number <= 4 and "item_batch" in features else {}
        if number == 1 and "item_info" in features:
            extra["info"] = {"model_name": "staging-fixture", "pack": "Fixtures", "seed": "42"}
        items.append(
            image_item(
                f"stage-pipeline-{number:02d}",
                run_id=_PACK_RUN,
                source="pipeline",
                colour=number,
                **extra,
            )
        )
    for number, source in enumerate(("testing", "testing", "learning", "other"), 1):
        items.append(
            image_item(
                f"stage-{source}-{number:02d}",
                run_id=f"20260101_110000_stage_{source}",
                source=source,
                colour=number + 2,
            )
        )
    original = items[4][0]["item"]
    for library_id, colour, field, feature in (
        ("stage-rework-01", 3, "parent", "item_parent"),
        ("stage-deskjob-01", 4, "input", "item_input"),
    ):
        if feature in features:
            extra = {field: original}
            # PHONE-REWORK-KNOBS: the compare view's line about what was changed.
            if field == "parent" and {"item_info", "rework_settings"} <= features:
                extra["info"] = {"phone_settings": "Denoise 0.42 → 0.55 · Steps 22 → 30"}
            items.append(
                image_item(
                    library_id,
                    run_id="20260101_120000_stage_reprocess",
                    source="reprocess",
                    colour=colour,
                    **extra,
                )
            )
    if "item_stage_group" in features:
        items.extend(stage_group_items())
    items.append(video_item(_HARVEST_CLIP))
    return items


def stage_group_items() -> list[tuple[dict[str, Any], dict[str, bytes]]]:
    """LANES-I: each stage version of a picture as its own item, labelled with its place in the job's group."""

    found = []
    for number, (group, stages) in enumerate(_STAGE_GROUPS, 1):
        for order, stage in enumerate(stages, 1):
            stage_group = {
                "group": group,
                "order": order,
                "of": len(stages),
                "role": "final" if order == len(stages) else "earlier",
                "stage_path": "+".join(stages),
            }
            library_id = f"stage-pair{number}-{stage}"
            found.append(
                image_item(
                    library_id,
                    run_id=_STAGE_RUN,
                    source="pipeline",
                    colour=order,
                    stage_group=stage_group,
                )
            )
    return found


def lane_fixture_items() -> list[tuple[dict[str, Any], dict[str, bytes]]]:
    """REVIEW-LANES LANES-D: one image for each lane fixture item, in a run of their own."""

    return [
        image_item(f"stage-lane-{number:02d}", run_id=_LANE_RUN, source="pipeline", colour=number)
        for number in range(1, len(_LANE_ITEMS) + 1)
    ]


def lanes_sections(
    refs: Sequence[Mapping[str, str]], now: datetime, features: frozenset[str] = frozenset()
) -> list[tuple[str, dict[str, Any]]]:
    """REVIEW-LANES LANES-D: the ``lanes`` section a PC would publish with the fixture items in lanes (Rework with
    waiting, started and finished items and one on the desk only, Make clip, Rate and Later), built by the PC's own
    ``lane_documents``, so the phone's Lanes view has something to show on staging."""

    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    states: dict[str, str] = {}
    published: dict[str, tuple[str, str]] = {}
    entries = []
    away = {
        "library_id": "stage-lane-desk",
        "sha256": "0" * 64,
    }  # a desktop-only item: counted, not listed
    for number, (ref, (lane, action, reasons, state)) in enumerate(
        zip(
            [*refs, away],
            [*_LANE_ITEMS, ("rework", "desk", ("background",), review_lanes.WAITING)],
            strict=True,
        ),
        1,
    ):
        digest = f"{number:064x}"
        entries.append(
            review_lanes.LaneEntry(
                digest=digest,
                library_id=ref["library_id"],
                media=review_lists.IMAGE,
                lane=lane,
                action=action,
                album=None,
                since=stamp,
                evidence_id=f"stage-evidence-{number}",
                source="phone",
                record_id="",
                reasons=reasons,
                image_path="",
                held="lane_hold" in features and number in _HELD_LANE_ITEMS,
            )
        )
        states[digest] = state
        if ref is not away:
            published[digest] = (ref["library_id"], ref["sha256"])
    if "motion_harvest" in features:
        # PHONE-MOTION: the fixture clip waits in the Harvest lane, so the harvest screen can be looked at.
        ref = video_item(_HARVEST_CLIP)[0]["item"]
        digest = f"{len(entries) + 1:064x}"
        entries.append(
            review_lanes.LaneEntry(
                digest=digest,
                library_id=ref["library_id"],
                media=review_lists.CLIP,
                lane="harvest",
                action="desk",
                album=None,
                since=stamp,
                evidence_id="stage-evidence-harvest",
                source="phone",
                record_id="",
                reasons=(),
                image_path="",
                held=False,
            )
        )
        states[digest] = review_lanes.WAITING
        published[digest] = (ref["library_id"], ref["sha256"])
    lists = review_lists.default_lists()
    documents = review_lanes.lane_documents(
        entries,
        lane_ids=[lane.id for lane in lists.lanes if not lane.retired],
        state_of=lambda entry: (
            states[entry.digest],
            stamp if states[entry.digest] == review_lanes.DONE else "",
        ),
        published_of=lambda entry: published.get(entry.digest),
        now=now,
        budget=60 * 1024,
        # The second Rework picture stands for a Z-Image one, so staging shows the greyed actions and their reason.
        unavailable_of=lambda entry, _ref: (
            {
                "family": "z_image",
                "actions": ["fix_face", "fix_hands", "fix_both", "aspect_ratio", "prompt_tweak"],
            }
            if entry.library_id == "stage-lane-02"
            else None
        ),
    )
    return [
        (name, envelope(Section(name, body, truncated), now)) for name, body, truncated in documents
    ]


def publish(client: GatewayClient, manifest: Mapping[str, Any], blobs: Mapping[str, bytes]) -> str:
    state, missing = client.post_manifest(manifest)
    for digest in sorted(missing):
        client.upload_media(digest, blobs[digest], len(blobs[digest]))
    return state


def rating_task() -> tuple[dict[str, Any], dict[str, tuple[bytes, str]]]:
    reference = png(120, 180, _COLOURS[0])
    clips = {"A": b"staging-clip-a" * 16, "B": b"staging-clip-b" * 16}
    task = {
        "schema_version": protocol.SCHEMA_VERSION,
        "type": "rating_task",
        "task_id": "stage-pairs",
        "title": "Staging A/B",
        "kind": "pairs",
        "state": "open",
        "instructions": "Fixtures: the clips do not play.",
        "created_at": _now(),
        "criteria": [
            {"criterion_id": "motion", "label": "Better motion", "type": "choice", "required": True}
        ],
        "items": [
            {
                "item_id": item_id,
                "context": "a placeholder request",
                "reference": _media(reference, "image/png"),
                "clips": [
                    {"clip_id": name, "label": name, "media": _media(data, "video/mp4")}
                    for name, data in clips.items()
                ],
            }
            for item_id in ("p01", "p02")
        ],
    }
    blobs = {_digest(reference): reference, **{_digest(data): data for data in clips.values()}}
    return task, blobs


def choice_catalog(features: frozenset[str] = frozenset()) -> dict[str, Any]:
    catalog = {
        "schema_version": protocol.SCHEMA_VERSION,
        "type": "choice_catalog",
        "published_at": _now(),
        "models": [{"id": "staging-model", "label": "Staging model", "warnings": []}],
        "warnings": [],
        "ratios": [{"id": "2x3", "label": "2:3"}],
        "video": {"available": True, "label": "Staging video"},
        "image_backend_ready": True,
        "truncated": False,
    }
    if (
        "rework_settings" in features
    ):  # PHONE-REWORK-KNOBS: the PC's own table, with fixture samplers
        catalog["settings_version"] = rework_settings.SETTINGS_VERSION
        catalog["actions"] = [
            rework_settings.descriptors(action, samplers=("Euler", "Euler a", "DPM++ 2M"))
            for action in rework_settings.SETTINGS
        ]
    return catalog


def review_lists_section(features: frozenset[str] = frozenset()) -> dict[str, Any]:
    """REVIEW-LANES: the PC's default reason and lane lists with one fixture album, as the PC publishes them."""

    album = review_lists.Album(review_lists.album_id(_ALBUM), _ALBUM)
    lists = dataclasses.replace(review_lists.default_lists(), albums=(album,))
    body, truncated = lists.body()
    if "lane_hold" in features:
        # LANE-FREE: lane chips that decide nothing, as from a PC that takes a hold.
        body["lane_hold"] = True
    if "motion_harvest" in features:
        # PHONE-MOTION: as from a PC that can harvest; staging has no PC, so a request stays waiting.
        body["motion_harvest"] = True
    if "use_frame" in features:
        # CLIP-REVIEW CR-4: as from a PC that can keep a frame of a clip; staging has no PC, so a request stays waiting.
        body["use_frame"] = True
    if "item_settings" in features:
        # MORE-INFO-2: as from a PC that reads an item's job; staging has no PC, so a request stays waiting.
        body["item_settings"] = True
    return envelope(Section("review_lists", body, truncated), datetime.now(UTC))


def queue_fixture(now: datetime) -> Section:
    """PHONE-CONTROL P8: a sample queue (one running, three waiting, two finished), so the Queue tab has rows."""

    def at(minutes: int) -> str:
        return datetime.fromtimestamp(now.timestamp() - minutes * 60, UTC).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )

    def job(n: int, label: str, detail: str, **extra: Any) -> dict[str, Any]:
        return {
            "job": f"staging-job-{n}",
            "label": label,
            "detail": detail,
            "phone": n % 2 == 0,
            **extra,
        }

    body = {
        "paused": False,
        "held": "",
        "running": job(1, "Staging portrait", "txt2img · SDXL", stopping=False, started_at=at(2)),
        "queued": [
            job(2, "Staging rework", "img2img · denoise 0.45", priority="normal"),
            job(3, "Staging clip", "Make video · A14B · 81 frames", priority="normal"),
            job(4, "Staging pack", "Pack · 4 images", priority="low"),
        ],
        "queued_total": 3,
        "finished": [
            job(5, "Staging landscape", "txt2img · SDXL", status="completed", at=at(9)),
            job(6, "Staging upscale", "Upscale · SeedVR2", status="failed", at=at(15)),
        ],
    }
    return Section("queue", body)


def learning_fixture() -> Section:
    """PHONE-CONTROL P6: a sample Learning section (what a test may vary, one proposed test, two recent tests), so
    Create > Learning tests has rows. Staging has no PC: a test asked for there waits unanswered."""

    body = {
        "model": "staging-model.safetensors",
        "variables": [
            {
                "key": "cfg_scale",
                "label": "CFG Scale",
                "stage": "txt2img",
                "kind": "number",
                "min": 1.0,
                "max": 30.0,
                "step": 0.5,
            },
            {
                "key": "steps",
                "label": "Steps",
                "stage": "txt2img",
                "kind": "integer",
                "min": 1,
                "max": 150,
                "step": 1,
            },
            {
                "key": "sampler",
                "label": "Sampler",
                "stage": "txt2img",
                "kind": "choice",
                "choices": [
                    {"id": name, "label": name} for name in ("Euler", "Euler a", "DPM++ 2M")
                ],
            },
            {
                "key": "scheduler",
                "label": "Scheduler",
                "stage": "txt2img",
                "kind": "choice",
                "choices": [{"id": name, "label": name} for name in ("Automatic", "Karras")],
            },
        ],
        "limits": {"values": [2, 8], "images": [1, 4]},
        "proposals": [
            {
                "id": "evidence800-" + "5" * 32,
                "title": "Steps: 30, 50",
                "why": "unknown: no reviewed claim for this checkpoint yet.",
                "variable": "steps",
                "values": ["30", "50"],
                "job_count": 2,
                "images": 12,
            }
        ],
        "experiments": [
            {
                "id": "phone-" + "6" * 32,
                "title": "Phone test: CFG Scale 5 vs 6.5 vs 8 on staging-model.safetensors",
                "variable": "CFG Scale",
                "values": ["5", "6.5", "8"],
                "state": "review",
                "outcome": "Awaiting ratings",
                "images": 6,
                "rated": 0,
                "phone": True,
                "rate": "stage-pairs",  # the seeded sitting, so Rate opens something
            },
            {
                "id": "staging-desk-test",
                "title": "Sampler sweep from the desk",
                "variable": "Sampler",
                "values": ["Euler", "DPM++ 2M"],
                "state": "complete",
                "outcome": "Inconclusive",
                "images": 4,
                "rated": 4,
                "phone": False,
                "rate": "",
            },
        ],
        "objectives": [
            {"id": objective.key, "label": objective.label}
            for objective in study_catalog.OBJECTIVES
        ],
    }
    return Section("learning", body)


#: PHONE-CONTROL P3: the sample pack's rows (words, negative words, LoRAs kept as authored).
_PACK_ROWS = (
    ("misty forest path, golden light, morning haze", "blurry, low quality", 0),
    ("old oak tree in a meadow, low sun, long shadows", "", 1),
    ("red door in a stone wall, ivy, soft daylight", "", 0),
    ("mountain lake at dawn, mirror reflection", "people", 0),
    ("lighthouse on a cliff, stormy sea, dramatic sky", "", 0),
    ("snowy village street at dusk, warm windows", "", 1),
)
_PACK_NAME = "Staging pack"
#: The backend lists a real PC would read from Forge; the run's form draws its choices from them.
_PACK_RESOURCES = {
    "models": ["Staging model.safetensors"],
    "samplers": ["Euler", "Euler a", "DPM++ 2M"],
    "schedulers": ["Automatic", "Karras"],
    "vaes": ["Staging vae.safetensors"],
}


def pack_fixture() -> list[Section]:
    """PHONE-CONTROL P3: one sample pack, its rows page and the settings with the run's set, as the PC publishes them.

    Staging has no PC, so a run asked for there is never answered; the screens, the job count and the waiting request
    can be checked.
    """

    rows = tuple(
        PackRow(
            embeddings=(),
            quality_line=words,
            subject_template="",
            lora_tags=(("staging_detail", 0.6),) * loras,
            negative_embeddings=(),
            negative_phrases=tuple(part.strip() for part in negative.split(",") if part.strip()),
        )
        for words, negative, loras in _PACK_ROWS
    )
    digest = hashlib.sha256(repr(_PACK_ROWS).encode("utf-8")).hexdigest()
    pack = Pack(
        pack_id(_PACK_NAME),
        _PACK_NAME,
        PromptPackInfo(_PACK_NAME, Path("staging.json")),
        digest,
        rows,
    )
    pages = pack_pages(pack)
    sets = settings_section(
        ControlContext(), lambda: _PACK_RESOURCES["samplers"], handlers=()
    ).body["sets"]
    settings = Section("settings", {"sets": [*sets, run_pack.descriptor_set(_PACK_RESOURCES)]})
    return [settings, packs_section([(pack, len(pages))]), *page_sections(pack, pages)]


def refpack_fixture() -> Section:
    """REFPACK-PHONE: the pictures a pack row's run-only Face reference and Pose units may use, as the PC lists them
    (a made pose, a library pose and a face from the identity folder); the default model and weight are the app's."""

    body = {
        "pictures": [
            {
                "name": "staging_face.png",
                "digest": hashlib.sha256(b"face").hexdigest(),
                "kind": "face",
            },
            {
                "name": "refpack_stand_yaw00.png",
                "digest": hashlib.sha256(b"stand").hexdigest(),
                "kind": "pose",
            },
            {
                "name": "sitting.png",
                "digest": hashlib.sha256(b"sit").hexdigest(),
                "kind": "library",
            },
        ],
        "face": {"model": identity_unit.DEFAULT_MODEL, "weight": identity_unit.DEFAULT_WEIGHT},
    }
    return Section("refpack", body)


def face_models_fixture() -> Section:
    """INSTANTID-USE: the default face model, InstantID with its own numbers, and one with a file missing."""

    def model(key: str, *missing: str, **extra: Any) -> dict[str, Any]:
        label = identity_unit.model_label(key)
        return {
            "id": key,
            "label": label,
            "available": not missing,
            "missing": [*missing],
            **extra,
        }

    other = "ip-adapter-plus-face_sdxl_vit-h"
    numbers = {
        "weight": identity_unit.INSTANTID_WEIGHT,
        "keypoints_weight": identity_unit.KEYPOINTS_WEIGHT,
        "keypoints_start": identity_unit.KEYPOINTS_GUIDANCE_START,
        "keypoints_end": identity_unit.KEYPOINTS_GUIDANCE_END,
    }
    models = [
        model(identity_unit.DEFAULT_MODEL),
        model(other, f"models/ControlNet/{other}.safetensors"),
        model(identity_unit.INSTANTID_MODEL, values=numbers, cfg=identity_unit.INSTANTID_CFG),
    ]
    return Section("face_models", {"models": models})


def recipes_fixture() -> Section:
    """PHONE-CONTROL P5: sample recipes (pictures for the fixtures' model, one from the desktop, and two clips), so
    More > Recipes, a rework form's Recipes and the clip lab's Recipes have something to show and fill."""

    def image(
        n: int, name: str, target: str, values: dict[str, Any], **extra: Any
    ) -> dict[str, Any]:
        return {
            "id": f"custom-stage0000000{n}",
            "revision": 1,
            "name": name,
            "kind": "image",
            "target": target,
            "applies": recipe_sections.applies(target),
            "values": values,
            "settings_version": 1,
            "updated_at": f"2026-11-29T10:0{n}:00+00:00",
            "source": "phone",
            "model_label": "staging-fixture",
            **extra,
        }

    def clip(n: int, name: str, target: str, values: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": f"clip-stage0000000{n}",
            "revision": 1,
            "name": name,
            "kind": "clip",
            "target": target,
            "applies": recipe_sections.applies(target),
            "values": values,
            "settings_version": 1,
            "updated_at": f"2026-11-29T09:0{n}:00+00:00",
            "source": "phone",
        }

    body = {
        "recipes": [
            image(1, "Soft face", "fix_face", {"ad_denoise": 0.45, "ad_cfg": 5.0}),
            image(2, "Gentle rework", "another_model", {"denoise": 0.3, "cfg": 6.0, "steps": 30}),
            image(3, "Staging portrait", "txt2img", {"steps": 28, "cfg": 5.5}, source="desktop"),
            clip(
                1,
                "Little wave",
                "make_video",
                {"preset": "gesture", "motion": "she waves at the camera"},
            ),
            clip(2, "More motion", "rerun_clip", {"more_motion": True, "duration_seconds": 3}),
        ]
    }
    return Section("recipes", body)


def learned_fixture(open_work: bool = False) -> Section:
    """LEARN-LOOP LOOP-3: sample Learned cards (a make-default, a test and a prompt note) and one change, built by the
    PC's own section code. Staging has no PC: an act asked for there waits unanswered. The test card names the
    fixtures' model, so its picture picker has pictures. LEARN-PHONE-OPEN (``open_work``, for a gateway listing
    ``learning_open``): also the finish-or-close card with sample open experiments and one close to undo."""

    def card(kind: str, number: int, title: str, **fields: Any) -> digest_kinds.Proposal:
        return digest_kinds.Proposal(
            proposal_id=f"prp-{number:016x}",
            kind=kind,
            title=title,
            fingerprint=f"{number:024x}",
            model="staging-fixture",
            **fields,
        )

    proposals = (
        card(
            digest_kinds.KIND_MAKE_DEFAULT,
            1,
            "Use steps=40 for staging-fixture",
            factor="recipe",
            reasons=(
                "steps=40: 24 saved controlled ratings in 2 experiments across 3 tested values.",
            ),
            changes=(
                "Makes the published Learning profile the recipe for staging-fixture. The current favourite is "
                "kept for Undo."
            ),
            evidence="24 controlled ratings in 2 experiment(s)",
            evidence_class=digest_kinds.CLASS_CONTROLLED,
            limitation="A sample for staging; no rating was made.",
        ),
        card(
            digest_kinds.KIND_TEST_THIS,
            2,
            "Test CFG Scale on staging-fixture",
            factor=rates.FACTOR_CFG,
            reasons=("staging-fixture, CFG 7: kept 91% of 120; more often than the others.",),
            changes="Prepares a CFG Scale test of at most 16 pictures.",
            evidence="320 of your Keep and Delete decisions",
            evidence_class=digest_kinds.CLASS_OBSERVATIONAL,
            limitation=digest_kinds.OBSERVED_LIMITATION,
        ),
        card(
            digest_kinds.KIND_PROMPT_NOTE,
            3,
            "Embedding makes a difference on staging-fixture",
            factor="Embedding",
            reasons=(
                "staging-fixture, Embedding sample: kept 62% of 80; less often than the others.",
            ),
            changes="Records that you noted it. No PromptPack or setting changes.",
            evidence="80 of your Keep and Delete decisions",
            evidence_class=digest_kinds.CLASS_OBSERVATIONAL,
            limitation=digest_kinds.OBSERVED_LIMITATION,
        ),
    )
    accepted = "00000000-0000-4000-8000-000000000001"
    change = JournalEntry(
        accepted,
        "2026-11-29T12:00:00",
        "staging-fixture",
        "On 2026-11-29, staging-fixture's recipe became Learned scheduler=Karras.",
        "Because of a controlled finding, 18 saved ratings in 2 experiment(s).",
        KeepSince(
            rates.Counts(kept=40, deleted=8), rates.Counts(kept=5, deleted=1), matched_jobs=2
        ),
        undoable=True,
    )
    row = acts.ProposalDecision(
        decision_id=accepted,
        timestamp="2026-11-29T12:00:00",
        proposal_id=f"prp-{4:016x}",
        evidence_fingerprint="",
        kind=digest_kinds.KIND_MAKE_DEFAULT,
        decision=acts.ACCEPTED,
    )
    if not open_work:
        return learned_section(LoopView(proposals, 1, (change,)), (row,))
    finish = digest_kinds.Proposal(
        proposal_id=digest_kinds.proposal_id_for(digest_kinds.KIND_FINISH_OR_CLOSE),
        kind=digest_kinds.KIND_FINISH_OR_CLOSE,
        title="Finish or close 3 open experiment(s)",
        fingerprint=f"{5:024x}",
        reasons=("2 await ratings; 1 finished and was left open.",),
        changes="Opens Learning Review, or closes an experiment as it stands.",
        evidence="3 open experiment(s)",
        evidence_class=digest_kinds.CLASS_CONTROLLED,
        limitation=digest_kinds.FINISH_LIMITATION,
        targets=("stage-open-1", "stage-open-2", "stage-open-3"),
    )

    def sample(number: int, state: str, label: str, rate: str, task: str = "") -> dict[str, Any]:
        return {
            "id": f"stage-open-{number}",
            "name": f"Sample experiment {number}",
            "state": state,
            "label": label,
            "unrated": 9 if state == "awaiting" else 0,
            "revision": f"{number:024x}",
            "rate": rate,
            "task": task,
        }

    items = [
        sample(1, "awaiting", "Awaiting ratings (3 more needed)", "offer"),
        sample(2, "awaiting", "Awaiting ratings (2 more needed)", "sent", "learn-" + "a" * 32),
        sample(3, "finished", "Inconclusive", "none"),
    ]
    block = {
        "awaiting": 2,
        "finished": 1,
        "offer": 1,
        "rate_revision": "1" * 24,
        "close_revision": "2" * 24,
        "items": items,
        "more": 0,
    }
    closed = [
        {
            "id": "stage-closed-1",
            "proposal": finish.proposal_id,
            "name": "Sample closed experiment",
            "date": "2026-12-04",
        }
    ]
    return learned_section(
        LoopView((finish, *proposals), 1, (change,)),
        (row,),
        open_block=block,
        closed=closed,
    )


def seed(client: GatewayClient) -> int:
    """Publish the fixtures. Running it again is harmless: purged items stay purged until a ``reset``."""

    features = client.health()
    states = [publish(client, manifest, blobs) for manifest, blobs in fixture_items(features)]
    print(f"published {len(states)} items ({states.count('purged')} already purged)")
    if "rating_tasks" in features:
        task, blobs = rating_task()
        _state, missing = client.post_rating_task(task)
        for digest in sorted(missing):
            client.upload_rating_media(digest, blobs[digest], len(blobs[digest]))
        print("published 1 rating set")
    if "deferred_actions" in features and client.send_choice_catalog(choice_catalog(features)):
        print("published the choice catalog")
    # A real PC publishes these too, every ten minutes; the seed's copy is the same defaults.
    lanes = {"catalog_sections", "review_lanes"} <= features
    if lanes and client.send_catalog_section("review_lists", review_lists_section(features)):
        print("published the review lists")
    if lanes:
        lane_items = lane_fixture_items()
        for manifest, blobs in lane_items:
            publish(client, manifest, blobs)
        sections = lanes_sections(
            [manifest["item"] for manifest, _blobs in lane_items], datetime.now(UTC), features
        )
        if all(client.send_catalog_section(name, payload) for name, payload in sections):
            print(f"published {len(lane_items)} lane items and the lanes")
    status = protocol.pc_status(
        head_sha="1" * 40,
        origin_main_sha="1" * 40,
        commits_behind=0,
        queue_state="idle",
        queued=0,
        remote_update_enabled=False,
    )
    if client.send_pc_status(status):
        print("published a PC status")
    if "catalog_sections" in features and client.send_catalog_section(
        "queue", envelope(queue_fixture(datetime.now(UTC)), datetime.now(UTC))
    ):
        print("published a sample queue")
    # PHONE-CONTROL P4: the clip lab shows once the PC has published its video engines; staging has no PC.
    if "catalog_sections" in features and client.send_catalog_section(
        "engines", envelope(engines_section(), datetime.now(UTC))
    ):
        print("published the video engines")
    # PHONE-CONTROL P6: Create > Learning tests shows once the PC has published its learning section.
    if "catalog_sections" in features and client.send_catalog_section(
        "learning", envelope(learning_fixture(), datetime.now(UTC))
    ):
        print("published the learning tests")
    # LEARN-LOOP LOOP-3: the Learned row on Review home and under More.
    if {"catalog_sections", "learning_loop"} <= features and client.send_catalog_section(
        "learned",
        envelope(learned_fixture("learning_open" in features), datetime.now(UTC)),
    ):
        print("published the Learned cards")
    # PHONE-CONTROL P3: Create lists the sample pack once the PC has published its packs and the run's settings.
    if "catalog_sections" in features:
        sent = [
            client.send_catalog_section(section.name, envelope(section, datetime.now(UTC)))
            for section in pack_fixture()
        ]
        if all(sent):
            print("published a sample pack and the run's settings")
    # REFPACK-PHONE: the pictures a pack row's run-only units may use.
    if {"catalog_sections", "row_units"} <= features and client.send_catalog_section(
        "refpack", envelope(refpack_fixture(), datetime.now(UTC))
    ):
        print("published the pictures for a row's Face reference and Pose")
    if {"catalog_sections", "face_models"} <= features and client.send_catalog_section(
        "face_models", envelope(face_models_fixture(), datetime.now(UTC))
    ):
        print("published the face models")
    # PHONE-CONTROL P5: staging has no PC to save one, so a few sample recipes.
    if "catalog_sections" in features and client.send_catalog_section(
        "recipes", envelope(recipes_fixture(), datetime.now(UTC))
    ):
        print("published sample recipes")
    # REFPACK-POSE-SET: the OpenPose poses row under More; staging has no PC, so a few of the set as already made.
    if {"catalog_sections", "pose_set"} <= features and client.send_catalog_section(
        "pose_set",
        envelope(
            pose_set_section(
                lambda: tuple(
                    f"app_made/refpack_{body}_yaw00.png" for body in ("stand", "apose", "wave")
                )
            ),
            datetime.now(UTC),
        ),
    ):
        print("published the OpenPose pose set")
    return EXIT_OK


def pair(client: GatewayClient, *, admin: bool, phone_url: str | None) -> int:
    scopes = ("review", "queue", "admin") if admin else ("review", "queue")
    offer = protocol.new_pairing_offer(label="Staging phone", scopes=scopes)
    if not client.send_pairing_offer(offer.payload()):
        print("The gateway refused the pairing offer.")
        return EXIT_REFUSED
    print(f"Open {phone_url or 'the staging phone address'} and enter this code within 5 minutes:")
    print(f"    {protocol.display_code(offer.code)}")
    print(f"grants: {', '.join(scopes)}")
    return EXIT_OK


def reset_command(ct: int) -> str:
    """One line for the Proxmox host. It stops before anything unless the container is labelled (not production)."""

    return (
        f"pct exec {ct} -- sh -c 'set -e; "
        'grep -Eq "^environment_label *= *\\"[^\\"]+\\"" /etc/review-gateway/config.toml; '
        "systemctl stop review-gateway; "
        "find /var/lib/review-gateway/data /var/lib/review-gateway/media -mindepth 1 -delete; "
        "systemctl start review-gateway; echo wiped'"
    )


def reset(ct: int) -> int:
    print("The sync API cannot wipe a gateway. Paste this into the Proxmox host's shell:\n")
    print(f"    {reset_command(ct)}\n")
    print(
        "It prints 'wiped'. It deletes staging's items, decisions and paired phones; the sync secret, the"
    )
    print("certificate and the settings stay. Then run seed again and pair the phone again.")
    return EXIT_OK


def main(
    argv: Sequence[str] | None = None,
    *,
    client: GatewayClient | None = None,
    phone_store: targets.StagingPhoneStore | None = None,
) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.review_gateway_stage", description=__doc__.split("\n\n")[0]
    )
    parser.add_argument(
        "--target", choices=targets.TARGETS, default=targets.STAGING, help="staging only"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("seed", help="publish the fixtures")
    pairing = commands.add_parser("pair", help="make a pairing code for a phone")
    pairing.add_argument("--admin", action="store_true", help="also grant the Update screen")
    wipe = commands.add_parser("reset", help="how to wipe staging at its console")
    wipe.add_argument("--ct", type=int, default=STAGING_CT, help="the staging container's id")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exit_:
        return EXIT_USAGE if exit_.code else EXIT_OK
    if args.target != targets.STAGING:
        print(
            "Refused: this tool writes fixtures and wipes data; it never addresses production.",
            file=sys.stderr,
        )
        return EXIT_REFUSED
    if args.command == "reset":
        if args.ct <= 0 or args.ct == 120:  # CT 120 is production (DEPLOY-PROXMOX)
            print("Refused: that is not the staging container.", file=sys.stderr)
            return EXIT_REFUSED
        return reset(args.ct)
    try:
        client = client or targets.staging_client()
        if args.command == "seed":
            return seed(client)
        phone_url = (phone_store or targets.StagingPhoneStore()).load()
        return pair(client, admin=args.admin, phone_url=phone_url)
    except targets.NoSettings:
        print(f"No staging gateway settings: {targets.CONFIGURE_HINT}", file=sys.stderr)
        return EXIT_USAGE
    except targets.TargetMixup as error:
        print(error, file=sys.stderr)
        return EXIT_USAGE
    except GatewayUnauthorized:
        print(f"The gateway refused the sync secret: run {targets.CONFIGURE_HINT} again.")
        return EXIT_REFUSED
    except GatewayUnavailable:
        print("The staging gateway is unreachable from this PC.")
        return EXIT_UNREACHABLE
    except GatewayError as error:
        print(f"The gateway answered unexpectedly: {error}")
        return EXIT_REFUSED
    except (OSError, ValueError) as error:
        print(f"The staging settings cannot be read: {error}", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    raise SystemExit(main())
