"""REVIEW-LANES LANES-C: the staging seed publishes the PC's review lists, and only to a gateway that takes them."""

from __future__ import annotations

from typing import Any

from review_gateway.contract import Contract

from tests.review_gateway_service.conftest import SCHEMA_PATH


class _Client:
    def __init__(self, features: set[str]) -> None:
        self.features = frozenset(features)
        self.sections: list[tuple[str, dict[str, Any]]] = []

    def health(self) -> frozenset[str]:
        return self.features

    def send_catalog_section(self, name: str, payload: dict[str, Any]) -> bool:
        self.sections.append((name, payload))
        return True

    def send_pc_status(self, status: dict[str, Any]) -> bool:
        return True

    def post_manifest(self, manifest: dict[str, Any]) -> tuple[str, list[str]]:
        return "stored", []


def test_the_review_lists_fixture_is_a_valid_section_with_one_album() -> None:
    from tools.review_gateway_stage import review_lists_section

    payload = review_lists_section()
    contract = Contract(SCHEMA_PATH)
    contract.validate("catalog_section", payload)
    contract.validate("section_body_review_lists", payload["body"])
    assert [album["label"] for album in payload["body"]["albums"]] == ["Staging album"]
    assert {"hands", "face", "other"} <= {reason["id"] for reason in payload["body"]["reasons"]}
    assert payload["body"]["default_lane"] == {"image": "gallery", "clip": "gallery"}


def test_the_seed_sends_the_lists_only_to_a_gateway_that_lists_review_lanes() -> None:
    from tools.review_gateway_stage import seed

    older = _Client({"catalog_sections"})
    seed(older)  # type: ignore[arg-type]
    assert "review_lists" not in [name for name, _payload in older.sections]

    newer = _Client({"catalog_sections", "review_lanes"})
    seed(newer)  # type: ignore[arg-type]
    assert [name for name, _payload in newer.sections].count("review_lists") == 1


def test_the_seed_puts_lane_items_into_a_valid_lanes_section_for_the_lanes_view() -> None:
    """REVIEW-LANES LANES-D: staging has lanes with items in them, built by the PC's own ``lane_documents``."""

    from datetime import UTC, datetime

    from tools.review_gateway_stage import lane_fixture_items, lanes_sections, seed

    items = lane_fixture_items()
    sections = lanes_sections([manifest["item"] for manifest, _blobs in items], datetime.now(UTC))
    contract = Contract(SCHEMA_PATH)
    for name, payload in sections:
        contract.validate("catalog_section", payload)
        contract.validate("section_body_lanes", payload["body"])
        assert payload["name"] == name
    overview = dict(sections)["lanes"]["body"]
    lanes = {lane["id"]: lane for lane in overview["lanes"]}
    rework = lanes["rework"]
    assert (rework["waiting"], rework["started"], rework["done_7d"], rework["count"]) == (
        4,
        1,
        1,
        5,
    )
    assert overview["not_on_phone"] == {"rework": 1}, "a desktop-only item is counted, not listed"
    assert [item["state"] for item in rework["items"]] == ["waiting"] * 3 + ["started", "done"]
    assert {lane: lanes[lane]["count"] for lane in ("clip", "rate", "inbox", "gallery")} == {
        "clip": 1,
        "rate": 2,
        "inbox": 1,
        "gallery": 0,
    }
    listed = {item["library_id"] for lane in overview["lanes"] for item in lane["items"]}
    assert listed == {manifest["item"]["library_id"] for manifest, _blobs in items}

    older = _Client({"catalog_sections"})
    seed(older)  # type: ignore[arg-type]
    assert "lanes" not in [name for name, _payload in older.sections]
    newer = _Client({"catalog_sections", "review_lanes"})
    seed(newer)  # type: ignore[arg-type]
    assert [name for name, _payload in newer.sections].count("lanes") == 1


def test_the_seed_offers_lane_hold_only_to_a_gateway_that_takes_it() -> None:
    """LANE-FREE: staging has the free lane chips and two lane items that are not decided yet."""

    from tools.review_gateway_stage import seed

    def published(features: set[str]) -> tuple[bool, int]:
        client = _Client(features)
        seed(client)  # type: ignore[arg-type]
        sections = dict(client.sections)
        contract = Contract(SCHEMA_PATH)
        contract.validate("section_body_review_lists", sections["review_lists"]["body"])
        contract.validate("section_body_lanes", sections["lanes"]["body"])
        items = [item for lane in sections["lanes"]["body"]["lanes"] for item in lane["items"]]
        held = sum(1 for item in items if item.get("held"))
        return sections["review_lists"]["body"].get("lane_hold", False), held

    assert published({"catalog_sections", "review_lanes"}) == (False, 0)
    assert published({"catalog_sections", "review_lanes", "lane_hold"}) == (True, 2)


def test_the_seed_offers_harvest_with_a_clip_in_the_lane_only_to_a_gateway_that_takes_it() -> None:
    """PHONE-MOTION: staging shows the Harvest lane's button and screen."""

    from tools.review_gateway_stage import seed

    def published(features: set[str]) -> tuple[bool, list[str]]:
        client = _Client(features)
        seed(client)  # type: ignore[arg-type]
        sections = dict(client.sections)
        contract = Contract(SCHEMA_PATH)
        contract.validate("section_body_review_lists", sections["review_lists"]["body"])
        contract.validate("section_body_lanes", sections["lanes"]["body"])
        lanes = {lane["id"]: lane for lane in sections["lanes"]["body"]["lanes"]}
        clips = [item["media"] for item in lanes.get("harvest", {}).get("items", [])]
        return sections["review_lists"]["body"].get("motion_harvest", False), clips

    assert published({"catalog_sections", "review_lanes"}) == (False, [])
    assert published({"catalog_sections", "review_lanes", "motion_harvest"}) == (True, ["clip"])


def test_the_seed_offers_frame_and_the_again_lane_only_as_the_pc_would() -> None:
    """CLIP-REVIEW CR-4: staging shows the clip screen's Again and Frame chips; the Again lane is a list entry (it is the
    PC's own default), Frame is a feature the gateway must take."""

    from tools.review_gateway_stage import seed

    def published(features: set[str]) -> tuple[bool, dict[str, str]]:
        client = _Client(features)
        seed(client)  # type: ignore[arg-type]
        body = dict(client.sections)["review_lists"]["body"]
        Contract(SCHEMA_PATH).validate("section_body_review_lists", body)
        return body.get("use_frame", False), {
            lane["id"]: lane["upload"] for lane in body["lanes"] if lane["id"] == "again"
        }

    assert published({"catalog_sections", "review_lanes"}) == (False, {"again": "on_leave"})
    assert published({"catalog_sections", "review_lanes", "use_frame"}) == (
        True,
        {"again": "on_leave"},
    )


def test_the_seed_offers_full_settings_only_for_a_gateway_that_takes_them() -> None:
    """MORE-INFO-2: staging shows More info's full settings block; with no PC there, its ask stays waiting."""

    from tools.review_gateway_stage import seed

    def published(features: set[str]) -> bool:
        client = _Client(features)
        seed(client)  # type: ignore[arg-type]
        body = dict(client.sections)["review_lists"]["body"]
        Contract(SCHEMA_PATH).validate("section_body_review_lists", body)
        return body.get("item_settings", False)

    assert published({"catalog_sections", "review_lanes"}) is False
    assert published({"catalog_sections", "review_lanes", "item_settings"}) is True


def test_the_seed_has_two_stage_groups_only_for_a_gateway_that_groups() -> None:
    """LANES-I: the owner's staging check needs a two-stage and a three-stage group, each labelled as LANES-H does."""

    from tools.review_gateway_stage import fixture_items

    def grouped(features: set[str]) -> list[dict[str, Any]]:
        manifests = [manifest for manifest, _blobs in fixture_items(frozenset(features))]
        return [manifest for manifest in manifests if "stage_group" in manifest]

    assert grouped({"item_batch"}) == []
    members = grouped({"item_stage_group"})
    contract = Contract(SCHEMA_PATH)
    for manifest in members:
        contract.validate("item_manifest", manifest)
    by_group: dict[str, list[dict[str, Any]]] = {}
    for manifest in members:
        by_group.setdefault(manifest["stage_group"]["group"], []).append(manifest["stage_group"])
    assert [len(found) for found in by_group.values()] == [2, 3]
    for found in by_group.values():
        assert [one["order"] for one in found] == list(range(1, len(found) + 1))
        assert [one["role"] for one in found][-1] == "final"
        assert {one["of"] for one in found} == {len(found)}


def test_the_seed_offers_the_pose_set_only_to_a_gateway_that_takes_it() -> None:
    """REFPACK-POSE-SET: staging shows the OpenPose poses row with three pictures made, and a schema-valid section."""

    from tools.review_gateway_stage import seed

    older = _Client({"catalog_sections"})
    seed(older)  # type: ignore[arg-type]
    assert "pose_set" not in [name for name, _payload in older.sections]

    newer = _Client({"catalog_sections", "pose_set"})
    seed(newer)  # type: ignore[arg-type]
    [payload] = [payload for name, payload in newer.sections if name == "pose_set"]
    Contract(SCHEMA_PATH).validate("catalog_section", payload)
    Contract(SCHEMA_PATH).validate("section_body_pose_set", payload["body"])
    assert payload["body"]["in_library"] == ["stand_yaw00", "apose_yaw00", "wave_yaw00"]


def test_the_seed_offers_a_rows_pictures_only_to_a_gateway_that_takes_row_units() -> None:
    """REFPACK-PHONE: staging lists a face, a made pose and a library pose, and the section fits its schema."""

    from tools.review_gateway_stage import seed

    older = _Client({"catalog_sections"})
    seed(older)  # type: ignore[arg-type]
    assert "refpack" not in [name for name, _payload in older.sections]

    newer = _Client({"catalog_sections", "row_units"})
    seed(newer)  # type: ignore[arg-type]
    [payload] = [payload for name, payload in newer.sections if name == "refpack"]
    Contract(SCHEMA_PATH).validate("catalog_section", payload)
    Contract(SCHEMA_PATH).validate("section_body_refpack", payload["body"])
    assert [one["kind"] for one in payload["body"]["pictures"]] == ["face", "pose", "library"]
    assert "face_models" not in [name for name, _payload in newer.sections]


def test_the_seed_offers_face_models_only_to_a_gateway_that_takes_them() -> None:
    from tools.review_gateway_stage import seed

    client = _Client({"catalog_sections", "face_models"})
    seed(client)  # type: ignore[arg-type]
    [payload] = [payload for name, payload in client.sections if name == "face_models"]
    Contract(SCHEMA_PATH).validate("catalog_section", payload)
    Contract(SCHEMA_PATH).validate("section_body_face_models", payload["body"])
    assert [one["available"] for one in payload["body"]["models"]] == [True, False, True]
