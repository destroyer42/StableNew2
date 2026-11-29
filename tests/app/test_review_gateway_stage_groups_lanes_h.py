"""REVIEW-LANES LANES-H on the PC: stage groups are published, held while the job runs, labelled once, turned off
("Final only") with a withdrawal, and a set-aside Delete names the member that was kept (hermetic)."""

from __future__ import annotations

from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest
from PIL import Image

from src.app.review_gateway_client import GatewayClient
from src.app.review_gateway_publish import GatewayPublisher
from src.app.review_gateway_sources import StageFacts, job_stage_reader
from src.app.review_gateway_store import EARLIER_HELD_BACK
from src.queue.job_model import JobStatus
from src.review.review_evidence import REVIEW_PAIR
from src.review.stage_groups import FINAL_ONLY, PAIR_THEM, StageMember, group_id
from src.utils.image_metadata import build_contract_kv, write_image_metadata
from tests.app.test_review_gateway_backlog import indexed
from tests.app.test_review_gateway_sync import RUN, Env, copy_strip
from tests.helpers.review_gateway_fakes import SECRET, validate_def

GROUP = group_id("job-1", "picture")
EARLIER_MEMBER = StageMember(GROUP, 1, 2, "txt2img+adetailer", "txt2img")
FINAL_MEMBER = StageMember(GROUP, 2, 2, "txt2img+adetailer", "adetailer")


class Stages:
    """``stage_of``: ``large.png`` is the job's txt2img image (earlier) and ``small.png`` its ADetailer final."""

    def __init__(self) -> None:
        self.finished = True
        self.completed = True
        self.calls = 0

    def __call__(self, path: Path) -> StageFacts | None:
        self.calls += 1
        member = {"large.png": EARLIER_MEMBER, "small.png": FINAL_MEMBER}.get(path.name)
        return StageFacts(member, self.finished, self.completed) if member else None


@pytest.fixture
def env(tmp_path):
    environment = Env(tmp_path)
    environment.stages = Stages()
    environment.publisher = GatewayPublisher(
        environment.library,
        environment.ledger,
        transcode=None,
        strip=copy_strip,
        stage_of=environment.stages,
    )
    yield environment
    environment.applier.lanes.close()
    environment.close()


def client(env, features=("item_stage_group", "item_source", "item_withdraw")):
    env.gateway.features = list(features)
    found = GatewayClient(env.gateway, SECRET)
    found.health()
    return found


def publish(env, gateway):
    indexed(env, 2)
    return env.publisher.publish(gateway, limit=8, cancel=Event())


def by_file(env) -> dict[str, dict]:
    found = {}
    for library_id, manifest in env.gateway.manifests.items():
        found[Path(env.ledger.published(library_id)["rel_path"]).name] = manifest
    return found


def test_a_two_stage_job_is_sent_as_one_group_of_two(env):
    assert publish(env, client(env)).published == 2

    manifests = by_file(env)
    assert manifests["large.png"]["stage_group"] == EARLIER_MEMBER.manifest()
    assert manifests["small.png"]["stage_group"] == FINAL_MEMBER.manifest()
    for manifest in manifests.values():
        validate_def(manifest, "item_manifest")
    assert [member.stage for _id, member in env.ledger.stage_group_members(GROUP)] == [
        "txt2img",
        "adetailer",
    ]


def test_an_older_gateway_gets_no_stage_group(env):
    assert publish(env, client(env, ("item_source",))).published == 2

    assert all("stage_group" not in manifest for manifest in env.gateway.manifests.values())


def test_an_earlier_version_waits_while_its_job_runs(env):
    env.stages.finished = False

    result = publish(env, client(env))

    assert (result.published, result.pending) == (1, 1)
    assert list(by_file(env)) == ["small.png"]  # the final may go: the job writes nothing after it
    env.stages.finished = True
    env.publisher._deferred.clear()  # the hold is a short deferral; skip waiting for it
    assert publish(env, client(env)).published == 1
    assert set(by_file(env)) == {"large.png", "small.png"}


def test_a_failed_job_leaves_its_images_ungrouped(env):
    env.stages.completed = False

    assert publish(env, client(env)).published == 2
    assert all("stage_group" not in manifest for manifest in env.gateway.manifests.values())


def test_final_only_holds_earlier_versions_back_and_withdraws_undecided_ones_once(env):
    gateway = client(env)
    assert publish(env, gateway).published == 2
    earlier_id = next(i for i, m in env.gateway.manifests.items() if m["stage_group"]["order"] == 1)

    env.ledger.set_stage_versions(FINAL_ONLY)
    env.publisher.withdraw_earlier_versions(gateway, Event())
    env.publisher.withdraw_earlier_versions(gateway, Event())  # once

    assert env.gateway.withdrawn == [earlier_id]


def test_final_only_does_not_send_earlier_versions_until_it_is_turned_off(env):
    env.ledger.set_stage_versions(FINAL_ONLY)
    gateway = client(env)

    assert publish(env, gateway).published == 1
    assert list(by_file(env)) == ["small.png"]

    env.ledger.set_stage_versions(PAIR_THEM)
    assert publish(env, gateway).published == 1
    assert set(by_file(env)) == {"large.png", "small.png"}


def test_the_held_back_state_is_recorded_in_the_ledger(env):
    env.ledger.set_stage_versions(FINAL_ONLY)
    publish(env, client(env))

    with env.ledger._transaction() as db:  # read the one row the publisher set aside
        states = [row["state"] for row in db.execute("SELECT state FROM published")]
    assert sorted(states) == sorted([EARLIER_HELD_BACK, "published"])


def test_items_published_before_are_labelled_once_and_nothing_is_sent_again(env):
    publish(env, client(env, ("item_source",)))  # an older gateway: no groups sent
    sent = dict(env.gateway.manifests)
    gateway = client(env)

    env.publisher.label_stage_groups(gateway, Event())
    reads = env.stages.calls
    env.publisher.label_stage_groups(gateway, Event())  # done: nothing is read again

    assert env.stages.calls == reads
    assert env.gateway.manifests == sent
    assert sorted(group["order"] for group in env.gateway.stage_groups.values()) == [1, 2]
    assert set(env.gateway.stage_groups) == set(sent)
    assert len(env.ledger.stage_group_members(GROUP)) == 2


def test_labelling_needs_a_gateway_that_groups(env):
    publish(env, client(env, ("item_source",)))

    env.publisher.label_stage_groups(client(env, ("item_source",)), Event())

    assert env.gateway.stage_groups == {}


def test_the_reader_groups_by_the_embedded_job_and_its_snapshot(tmp_path):
    image = tmp_path / "anything.png"
    Image.new("RGB", (8, 8)).save(image)
    payload = {
        "job_id": "job-1",
        "stage": "adetailer",
        "stage_manifest": {"stage": "adetailer", "name": "after"},
        "stage_history": [{"stage": "txt2img", "name": "picture"}],
    }
    assert write_image_metadata(
        image, build_contract_kv(payload, job_id="job-1", run_id=RUN, stage="adetailer")
    )
    snapshot = {
        "normalized_job": {"stages": [{"stage_type": "txt2img"}, {"stage_type": "adetailer"}]}
    }
    entry = SimpleNamespace(snapshot=snapshot, status=JobStatus.RUNNING)
    repository = SimpleNamespace(get_job=lambda job_id: entry if job_id == "job-1" else None)

    facts = job_stage_reader(repository)(image)

    assert facts is not None and facts.member == FINAL_MEMBER
    assert (facts.finished, facts.wait) == (False, False)  # the final does not wait
    entry.status = JobStatus.COMPLETED
    assert job_stage_reader(repository)(image).finished
    assert job_stage_reader(SimpleNamespace(get_job=lambda _id: None))(image) is None


# -- apply ------------------------------------------------------------------------------------------------------------


@pytest.fixture
def paired(env):
    env.gateway.features = ["item_stage_group", "item_source"]
    env.publish_all()
    env.pair()
    return env


def test_a_set_aside_delete_names_the_kept_member_and_its_stage(paired):
    env = paired
    final_id, final_sha = env.item(env.small)
    earlier_id, earlier_sha = env.item(env.large)
    file_final = env.ledger.file_digest(final_id, final_sha)

    keep = env.gateway.decide(final_id, final_sha, "keep", pair={"group": GROUP, "role": "chosen"})
    aside = env.gateway.decide(
        earlier_id, earlier_sha, "delete", pair={"group": GROUP, "role": "superseded"}
    )
    env.sync.run_cycle()

    assert env.ack(keep)["outcome"] == "applied" and env.ack(aside)["outcome"] == "applied"
    kept = env.disposition(env.small, env.ledger.file_digest(final_id, final_sha))["metadata"]
    assert kept["review_disposition"] == "retain"
    assert kept[REVIEW_PAIR] == {
        "group": GROUP,
        "role": "chosen",
        "stage": "adetailer",
        "order": 2,
        "of": 2,
        "stage_path": "txt2img+adetailer",
    }
    archived = next(
        row for row in env.records.read_text(encoding="utf-8").splitlines() if '"superseded"' in row
    )
    assert '"review_disposition": "discard"' in archived
    assert f'"chosen": "{file_final}"' in archived
    assert not env.large.exists()  # in the central archive, like any Delete


def test_a_set_aside_delete_before_any_keep_names_no_member(paired):
    env = paired
    earlier_id, earlier_sha = env.item(env.large)

    aside = env.gateway.decide(
        earlier_id, earlier_sha, "delete", pair={"group": GROUP, "role": "superseded"}
    )
    env.sync.run_cycle()

    assert env.ack(aside)["outcome"] == "applied"
    row = next(r for r in env.records.read_text(encoding="utf-8").splitlines() if "superseded" in r)
    assert '"chosen"' not in row


# -- contract ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "change",
    [
        {"order": 3},
        {"of": 5},
        {"role": "final"},  # order 1 of 2 is earlier
        {"stage_path": "txt2img/adetailer"},
        {"group": "../../etc"},
        {"extra": 1},
    ],
)
def test_a_malformed_stage_group_never_leaves_the_pc(change):
    from src.app.review_gateway_protocol import ProtocolError, checked_stage_group

    with pytest.raises(ProtocolError):
        checked_stage_group({**EARLIER_MEMBER.manifest(), **change})


def test_labels_carry_the_stage_group_only_for_the_items_that_have_one():
    from src.app.review_gateway_protocol import item_sources

    body = item_sources(
        [("lib-00000001", "pipeline"), ("lib-00000002", "pipeline")],
        {"lib-00000001": FINAL_MEMBER.manifest()},
    )

    validate_def(body, "item_sources")
    assert [("stage_group" in entry) for entry in body["items"]] == [True, False]
