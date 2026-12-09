"""LEARN-PHONE-PROBE on the gateway: the ``probe`` form of a choice sitting holds more, and only that form does."""

from __future__ import annotations

from typing import Any

import pytest

from tests.review_gateway_service import rating_samples as samples
from tests.review_gateway_service.conftest import Rig


def probe_task(pictures: int = 16, options: int = 9, form: bool = True) -> dict[str, Any]:
    task = samples.choice_task("demo-probe")
    task["criteria"][0]["options"] = [
        {"value": f"v{n}", "label": f"Option {n}"} for n in range(options)
    ]
    task["items"][0]["clips"] = [
        {
            "clip_id": f"c{n:02d}",
            "label": f"Picture {n}",
            "media": samples.media(f"picture-{n}".encode(), "image/png"),
        }
        for n in range(pictures)
    ]
    if form:
        task["form"] = "probe"
    return task


def post(rig: Rig, task: dict[str, Any]):
    return rig.sync.post("/sync/v1/rating-tasks", json=task)


def test_the_probe_form_takes_sixteen_pictures_and_nine_options(rig: Rig) -> None:
    assert "probe_review" in rig.sync.get("/sync/v1/health").json()["features"]
    reply = post(rig, probe_task())
    assert reply.status_code == 200, reply.text


@pytest.mark.parametrize(
    "task",
    [
        probe_task(pictures=17),
        probe_task(options=10),
        probe_task(pictures=7, options=2, form=False),
        probe_task(pictures=2, options=9, form=False),
        {**samples.pair_task(), "form": "probe"},
        {**probe_task(), "form": "other"},
    ],
    ids=["17-pictures", "10-options", "7-plain", "9-plain", "pairs-form", "unknown-form"],
)
def test_anything_larger_or_on_another_kind_is_refused(rig: Rig, task: dict[str, Any]) -> None:
    assert post(rig, task).status_code == 422
