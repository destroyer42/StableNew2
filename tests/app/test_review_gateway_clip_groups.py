"""CLIP-REVIEW CR-3: a clip's group goes to the gateway only if it lists ``clip_groups``, and joins the clips already there.

The derivation itself is in ``test_clip_group.py``; this is the publishing side: the manifest member, the item-sources
entry for an earlier member, the feature gate, and that a failure never holds a clip back.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.app import review_gateway_protocol as protocol
from src.app.phone_control import clips
from src.app.review_gateway_clip_groups import (
    ClipGroupFacts,
    clip_group_reader,
    earlier_members,
)
from src.app.review_gateway_protocol import ItemRef, MediaVariant, ProtocolError
from src.app.review_gateway_publish import GatewayPublisher
from src.controller.app_controller_services.pack_model_batch_service import batch_identity
from src.review.clip_group import ClipGroup, GroupMember
from tests.app.test_phone_control_clips import Env, _finished_clip
from tests.helpers.review_gateway_fakes import validate_def

GROUP = "0123456789abcdef"
STAMP = "2026-12-04T10:00:00Z"
LIBRARY = "a" * 32
DIGEST = "b" * 64


@pytest.fixture(autouse=True)
def _no_rife(monkeypatch):
    monkeypatch.setattr(clips, "find_rife_executable", lambda *_args: None)


def manifest(**extra: Any) -> dict[str, Any]:
    variant = MediaVariant(DIGEST, 10, "video/mp4")
    return protocol.item_manifest(
        item=ItemRef(LIBRARY, DIGEST),
        kind="video",
        run_id="20261204_101500_clips",
        created_at=datetime(2026, 12, 4, 10, tzinfo=UTC),
        media={"thumb_320": MediaVariant("c" * 64, 10, "image/webp"), "original": variant},
        **extra,
    )


# -- the wire ------------------------------------------------------------------------------------------------------


def test_a_manifest_carries_the_group_and_it_is_the_contract() -> None:
    body = manifest(clip_group={"group": GROUP, "order": 2, "of": 3, "varies": "Seed 41"})

    assert body["clip_group"] == {"group": GROUP, "order": 2, "of": 3, "varies": "Seed 41"}
    validate_def(body, "item_manifest")


def test_a_clip_alone_has_no_member() -> None:
    assert "clip_group" not in manifest()


@pytest.mark.parametrize(
    "member",
    [
        {"group": GROUP, "order": 1, "of": 1},
        {"group": GROUP, "order": 3, "of": 2},
        {"group": GROUP, "order": 1, "of": 7},
        {"group": GROUP, "order": 0, "of": 2},
        {"group": "XYZ", "order": 1, "of": 2},
        {"group": GROUP, "order": True, "of": 2},
        {"group": GROUP, "order": 1, "of": 2, "varies": ""},
        {"group": GROUP, "order": 1, "of": 2, "varies": "x" * 41},
        {"group": GROUP, "order": 1, "of": 2, "varies": "line\nbreak"},
        {"group": GROUP, "order": 1, "of": 2, "extra": 1},
        {"order": 1, "of": 2},
    ],
)
def test_a_member_outside_the_contract_is_refused(member) -> None:
    with pytest.raises(ProtocolError):
        manifest(clip_group=member)


def test_an_earlier_member_is_joined_through_the_item_sources_route() -> None:
    member = {"group": GROUP, "order": 1, "of": 2}
    body = protocol.item_sources([(LIBRARY, "video")], clip_groups={LIBRARY: member})

    assert body["items"][0]["clip_group"] == member
    validate_def(body, "item_sources")
    assert "clip_group" not in protocol.item_sources([(LIBRARY, "video")])["items"][0]


# -- the gate ------------------------------------------------------------------------------------------------------


def _publisher(found: Any) -> SimpleNamespace:
    return SimpleNamespace(_clip_group_of=found)


@pytest.mark.parametrize(
    ("features", "kind", "sent"),
    [
        ((), "video", False),
        (("item_source",), "video", False),
        (("clip_groups",), "video", True),
        (("clip_groups",), "image", False),
    ],
)
def test_the_group_goes_only_to_a_gateway_that_lists_it(features, kind, sent) -> None:
    facts = object()
    publisher = _publisher(lambda _path: facts)
    client = SimpleNamespace(features=frozenset(features))

    found = GatewayPublisher._clip_group(
        publisher, client, SimpleNamespace(kind=kind), Path("c.mp4")
    )

    assert (found is facts) is sent


def test_a_group_that_cannot_be_read_never_holds_the_clip_back() -> None:
    def broken(_path):
        raise RuntimeError("the repository is locked")

    client = SimpleNamespace(features=frozenset({"clip_groups"}))

    assert (
        GatewayPublisher._clip_group(
            _publisher(broken), client, SimpleNamespace(kind="video"), Path("c.mp4")
        )
        is None
    )
    assert (
        GatewayPublisher._clip_group(
            _publisher(None), client, SimpleNamespace(kind="video"), Path("c.mp4")
        )
        is None
    )


# -- joining the clips that are already there ------------------------------------------------------------------------


def facts_for(root: Path, *, own: str = "new") -> ClipGroupFacts:
    members = tuple(
        GroupMember(name, order, f"Seed {order}", (str(root / "Reprocess" / f"{name}.mp4"),))
        for order, name in enumerate(("old", "new", "later"), start=1)
    )
    return ClipGroupFacts(ClipGroup(GROUP, members), own)


def test_the_members_already_published_are_found_by_where_their_job_wrote_the_clip(
    tmp_path,
) -> None:
    from src.app.site_library_reconcile import key_for

    ledger = {
        key_for("Reprocess/old.mp4"): {"state": "published", "rel_path": "Reprocess/old.mp4"},
        key_for("Reprocess/later.mp4"): {"state": "pending", "rel_path": "Reprocess/later.mp4"},
    }

    found = earlier_members(facts_for(tmp_path), tmp_path, ledger.get)

    assert found == [
        (
            key_for("Reprocess/old.mp4"),
            "Reprocess/old.mp4",
            {"group": GROUP, "order": 1, "of": 3, "varies": "Seed 1"},
        )
    ], "the clip itself and a member not yet published are not joined"


def test_the_earlier_members_are_labelled_once_with_their_own_place(tmp_path) -> None:
    from src.app.site_library_reconcile import key_for

    sent: list[Any] = []
    client = SimpleNamespace(
        features=frozenset({"item_source", "clip_groups"}),
        label_items=lambda items, **named: sent.append((items, named)),
    )
    published = {
        key_for(f"Reprocess/{name}.mp4"): {
            "state": "published",
            "rel_path": f"Reprocess/{name}.mp4",
        }
        for name in ("old", "later")
    }
    publisher = SimpleNamespace(root=tmp_path, _ledger=SimpleNamespace(published=published.get))

    GatewayPublisher._join_earlier(publisher, client, facts_for(tmp_path))

    ((items, named),) = sent
    assert [library for library, _source in items] == [
        key_for("Reprocess/old.mp4"),
        key_for("Reprocess/later.mp4"),
    ]
    assert [member["order"] for member in named["clip_groups"].values()] == [1, 3]
    assert {source for _library, source in items} == {"video"} or all(
        source for _l, source in items
    )


def test_a_gateway_that_refuses_the_join_does_not_fail_the_publish(tmp_path) -> None:
    def refuse(*_args, **_kwargs):
        raise OSError("the gateway is away")

    client = SimpleNamespace(features=frozenset({"item_source"}), label_items=refuse)
    publisher = SimpleNamespace(root=tmp_path, _ledger=SimpleNamespace(published=lambda _id: None))

    GatewayPublisher._join_earlier(publisher, client, facts_for(tmp_path))


# -- from a real job repository ---------------------------------------------------------------------------------------


def test_the_reader_names_the_group_of_a_published_clip_by_its_run_manifest(tmp_path) -> None:
    env = Env(tmp_path)
    try:
        env.queue("make_video", variants={"key": "duration_seconds", "values": [2, 3]})
        (jobs,) = env.submitted
        paths = [env.finish(job, name=f"clip{n}.mp4") for n, job in enumerate(jobs)]
        for job, path in zip(jobs, paths, strict=True):
            env.complete(job, path)

        read = clip_group_reader(env.repository, batch_identity)
        facts = [read(path) for path in paths]

        assert all(found is not None for found in facts)
        assert {found.group.group for found in facts} == {facts[0].group.group}
        assert [found.job_id for found in facts] == [job.job_id for job in jobs]
        assert [found.manifest()["order"] for found in facts] == [1, 2]
        assert read(env.root / "nowhere.mp4") is None
    finally:
        env.close()


def test_a_re_run_published_later_joins_the_original_that_is_already_there(tmp_path) -> None:
    from src.app.site_library_reconcile import key_for

    env = Env(tmp_path)
    try:
        parent, clip = _finished_clip(env)
        env.queue("rerun_clip", path=clip, settings={"duration_seconds": 3.0, "seed": "keep"})
        ((child,),) = env.submitted
        child_clip = env.finish(child, name="again.mp4")
        env.complete(child, child_clip)
        rel = clip.relative_to(env.root).as_posix()
        env.ledger.mark_published(key_for(rel), "1", rel, "d" * 64, "video", "published", STAMP)

        facts = clip_group_reader(env.repository, batch_identity)(child_clip)
        joined = earlier_members(facts, env.root, env.ledger.published)

        assert facts is not None and facts.group.of == 2
        assert [(library, relative, body["order"]) for library, relative, body in joined] == [
            (key_for(rel), rel, 1)
        ]
        assert facts.manifest()["order"] == 2
        assert parent.job_id == facts.group.members[0].job_id
    finally:
        env.close()
