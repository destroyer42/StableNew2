"""CLIP-REVIEW CR-2: a clip's ``info.source_image`` goes only to a gateway that lists ``clip_source``.

A gateway deployed with ``clip_ratings`` alone would refuse the whole manifest over the unknown member, so the flag has
its own feature name.
"""

from __future__ import annotations

from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest

from src.app.review_gateway_publish import GatewayPublisher


@pytest.mark.parametrize(
    ("features", "sent"),
    [((), False), (("clip_ratings",), False), (("clip_ratings", "clip_source"), True)],
)
def test_the_flag_goes_only_to_a_gateway_that_takes_it(features, sent) -> None:
    publisher = SimpleNamespace(_info_of=lambda _path, _item: {"source_image": True, "seed": "7"})
    client = SimpleNamespace(features=frozenset({"item_info", *features}))

    info = GatewayPublisher._info(publisher, client, Path("clip.mp4"), Event())

    assert ("source_image" in info) is sent
    assert info["seed"] == "7"
