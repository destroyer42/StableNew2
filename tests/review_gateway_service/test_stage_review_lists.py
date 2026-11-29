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
