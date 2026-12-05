"""CLIP-REVIEW CR-2 at the gateway: a manifest's ``info.source_image`` is carried to the phone as sent, and only the
value ``true`` is accepted."""

from __future__ import annotations

import pytest


def publish(rig, name: str, info: dict) -> int:
    manifest, blobs = rig.manifest(name, kind="video")
    manifest["info"] = info
    response = rig.sync.post("/sync/v1/items", json=manifest)
    if response.status_code == 200:
        for digest in response.json()["missing"]:
            rig.sync.put(f"/sync/v1/media/{digest}", content=blobs[digest])
    return response.status_code


def test_the_health_lists_the_feature(rig) -> None:
    assert "clip_source" in rig.sync.get("/sync/v1/health").json()["features"]


def test_a_clip_made_from_a_source_image_is_served_with_the_flag(rig) -> None:
    assert publish(rig, "clip", {"source_image": True}) == 200
    rig.pair(scopes=("review", "queue"))

    [served] = rig.phone.get("/api/runs/all").json()["items"]

    assert served["info"] == {"source_image": True}


@pytest.mark.parametrize("value", [False, "yes", 1, None])
def test_any_other_value_is_refused(rig, value) -> None:
    assert publish(rig, "clip", {"source_image": value}) == 422
