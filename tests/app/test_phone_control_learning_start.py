# ruff: noqa: F811
"""LEARNED-2: the PC finds the pictures a Learned test can start from, proves them, and logs every refusal.

Real proofs, as in ``test_phone_control_learning_source.py``: completed jobs in a temp History, picture files carrying
their identity, a phone library ledger. Hermetic: no backend, GPU or display.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

from PIL import Image

from src.app.phone_control import learning_start
from src.app.phone_control.learning_start import REASONS, find_starts
from src.app.phone_control.sections_learned import _card
from tests.app.test_phone_control_learning_source import (  # noqa: F401 - env is a fixture
    ask,
    env,  # noqa: F401
    made,
    pack_record,
    publish,
    refusal,
    two_stage_job,
    txt2img_variant,
)

MODEL = "test.safetensors"


def _one_picture_job(env, job_id: str) -> Path:
    path = env.root / "Pipeline" / job_id / "txt2img_a.png"
    made(env, pack_record(job_id), [path], [txt2img_variant(path)])
    return path


def _reasons(caplog) -> list[str]:
    return [
        word.split("=", 1)[1]
        for record in caplog.records
        if "Learned test picture refused" in record.getMessage()
        for word in record.getMessage().split()
        if word.startswith("reason=")
    ]


def test_a_proven_published_picture_is_offered_newest_job_first(env):
    old = _one_picture_job(env, "job-old")
    new = _one_picture_job(env, "job-new")
    published = {path: publish(env, path)["item"]["library_id"] for path in (old, new)}

    starts = find_starts(env.context, MODEL)

    assert starts is not None
    assert {start.library_id for start in starts} == set(published.values())
    assert {start.job_id for start in starts} == {"job-old", "job-new"}
    assert all(len(start.sha256) == 64 for start in starts)


def test_a_pruned_or_unpublished_picture_is_skipped_and_logged(env, caplog):
    gone = _one_picture_job(env, "job-gone")
    publish(env, gone)
    gone.unlink()
    _one_picture_job(env, "job-unpublished")
    kept = _one_picture_job(env, "job-kept")
    wanted = publish(env, kept)["item"]["library_id"]

    with caplog.at_level(logging.INFO):
        starts = find_starts(env.context, MODEL)

    assert [start.library_id for start in starts] == [wanted]
    assert sorted(_reasons(caplog)) == sorted(
        [learning_start.NOT_IN_LIBRARY, learning_start.NO_FILE]
    )
    assert set(_reasons(caplog)) <= set(REASONS)
    assert "job-gone" in caplog.text  # which picture, not only why


def test_a_picture_edited_after_it_was_published_is_not_offered(env, caplog):
    path = _one_picture_job(env, "job-edited")
    publish(env, path)
    Image.new("RGB", (40, 40), "#ffffff").save(path)

    with caplog.at_level(logging.INFO):
        assert find_starts(env.context, MODEL) == []

    assert _reasons(caplog) == [learning_start.CHANGED]


def _publish_scrubbed(env, path: Path) -> tuple[str, str, str]:
    """Publish ``path`` as the phone library really does: the library row carries the digest of the bytes that were
    SENT (metadata scrubbed), and the file's own digest is kept beside it. ``(library_id, public, file)``."""

    file_sha = hashlib.sha256(path.read_bytes()).hexdigest()
    public = hashlib.sha256(b"the scrubbed bytes of " + path.read_bytes()).hexdigest()
    library_id = hashlib.sha256(str(path).encode()).hexdigest()[:32]
    relative = path.relative_to(env.root).as_posix()
    env.ledger.mark_published(
        library_id, "v1", relative, public, "image", "published", "2026-11-30T00:00:00Z"
    )
    env.ledger.set_public_digest(library_id, public, file_sha)
    return library_id, public, file_sha


def test_an_untouched_picture_that_was_scrubbed_when_sent_is_offered(env, caplog):
    path = _one_picture_job(env, "job-scrubbed")
    library_id, public, file_sha = _publish_scrubbed(env, path)
    assert public != file_sha

    with caplog.at_level(logging.INFO):
        starts = find_starts(env.context, MODEL)

    assert starts is not None and [start.library_id for start in starts] == [library_id]
    assert _reasons(caplog) == []  # not refused as changed: nothing changed it
    [start] = starts
    # The phone keeps naming the item by the digest it was sent as; the PC checks its own file.
    assert start.wire()["sha256"] == public and start.sha256 == public
    assert start.file_digest == file_sha
    assert file_sha not in start.wire().values()


def test_a_scrubbed_picture_edited_after_it_was_published_is_still_refused(env, caplog):
    path = _one_picture_job(env, "job-scrubbed-edited")
    _publish_scrubbed(env, path)
    Image.new("RGB", (40, 40), "#ffffff").save(path)

    with caplog.at_level(logging.INFO):
        assert find_starts(env.context, MODEL) == []

    assert _reasons(caplog) == [learning_start.CHANGED]


def test_a_picture_the_history_does_not_vouch_for_is_not_offered(env, caplog):
    stray = env.root / "Pipeline" / "stray.png"
    stray.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (16, 16), "#000000").save(stray)
    publish(env, stray)

    with caplog.at_level(logging.INFO):
        assert find_starts(env.context, MODEL) == []  # not in any finished job's record

    # A later stage picture whose job is known is proven back to its txt2img job.
    _base, fixed = two_stage_job(env)
    published = publish(env, fixed)["item"]["library_id"]
    found = find_starts(env.context, MODEL)
    assert [start.library_id for start in found] == [published]


def test_another_model_has_no_start_and_a_card_says_so(env):
    path = _one_picture_job(env, "job-other")
    publish(env, path)

    assert find_starts(env.context, "another-model.safetensors") == []


def test_the_phone_picture_the_pc_refuses_is_logged_with_the_reason(env, caplog):
    stray = env.root / "Pipeline" / "stray.png"
    stray.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (16, 16), "#000000").save(stray)

    with caplog.at_level(logging.INFO):
        detail, _why = refusal(ask(env, publish(env, stray))[1])

    assert detail == "provenance_unverified"
    assert _reasons(caplog) == [learning_start.NOT_PROVEN]
    assert "stray.png" in caplog.text


def test_the_card_carries_the_pcs_starts_and_an_empty_list_means_none(env):
    from types import SimpleNamespace

    proposal = SimpleNamespace(
        proposal_id="prp-1",
        kind="test_this",
        title="Test",
        changes="",
        reasons=(),
        evidence="",
        evidence_class="observational",
        limitation="",
        model=MODEL,
        factor="cfg",
        previous_favorite=None,
        fingerprint="f",
    )
    path = _one_picture_job(env, "job-card")
    publish(env, path)
    starts = find_starts(env.context, MODEL)

    with_one = _card(proposal, "", None, starts)
    none = _card(proposal, "", None, [])
    unknown = _card(proposal, "", None, None)

    assert [row["library_id"] for row in with_one["test"]["starts"]] == [starts[0].library_id]
    assert none["test"]["starts"] == []
    assert "starts" not in unknown["test"]
    assert "Pipeline" not in str(with_one)  # no path crosses


def test_the_pc_pane_provider_gives_one_line_per_start_and_none_without_history(env):
    from dataclasses import replace
    from types import SimpleNamespace

    path = _one_picture_job(env, "job-pane")
    publish(env, path)
    card = SimpleNamespace(model=MODEL, proposal_id="prp-1")

    lines = learning_start.line_provider(env.context)(card)
    blind = learning_start.line_provider(replace(env.context, repository=None))(card)

    assert lines is not None and len(lines) == 1 and "job-pane"[:8] in lines[0]
    assert blind is None


def test_the_finder_gives_the_pictures_and_their_files_and_remembers_a_model(env):
    path = _one_picture_job(env, "job-finder")
    publish(env, path)
    finder = learning_start.StartFinder(env.context, ttl=600.0)
    card = type("Card", (), {"model": MODEL, "proposal_id": "prp-x"})()

    first = finder.starts_of(card)
    assert first is not None and [one.path for one in first] == [path]
    assert "path" not in first[0].wire()
    [line] = finder(card)
    assert "job-find" in line
    path.unlink()
    assert finder.starts_of(card) is first  # cached for the ttl: no second look at the disk


def test_the_finder_says_none_for_a_model_with_no_proven_picture(env):
    finder = learning_start.StartFinder(env.context)
    card = type("Card", (), {"model": "other.safetensors", "proposal_id": "prp-y"})()
    assert finder.starts_of(card) in ([], None)
