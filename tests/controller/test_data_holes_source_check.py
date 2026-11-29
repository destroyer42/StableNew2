"""DATA-HOLES: Queue refuses a batch that names an unreadable source image, before any job exists."""

from __future__ import annotations

import pytest

from src.pipeline import source_image_check
from src.pipeline.source_image_check import UnreadableSourceError
from tests.helpers.batch_ops_201 import image_file, make_stack, review_njr


def test_one_bad_source_refuses_the_whole_batch_once_with_the_reason(tmp_path, monkeypatch):
    stack = make_stack(tmp_path)
    good = image_file(tmp_path / "good.png", 1)
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not a picture")
    gone = tmp_path / "gone.jpg"
    opened: list[str] = []
    real = source_image_check.unreadable_reason
    monkeypatch.setattr(
        source_image_check,
        "unreadable_reason",
        lambda path: opened.append(str(path)) or real(path),
    )
    records = [review_njr(f"engine-{i}", "b", source=bad) for i in range(4)]
    records += [review_njr("good", "b", source=good), review_njr("gone", "b", source=gone)]

    with pytest.raises(UnreadableSourceError) as refused:
        stack.service.submit_njrs(records)

    assert refused.value.problems == {
        str(bad): "it is not a picture this app can read",
        str(gone): "the file does not exist",
    }
    assert str(refused.value).startswith("Nothing was queued.")
    assert sorted(opened) == sorted([str(bad), str(good), str(gone)])  # each source once
    assert stack.repository.list_job_models() == []


def test_readable_sources_and_non_image_inputs_are_queued(tmp_path):
    stack = make_stack(tmp_path)
    good = image_file(tmp_path / "good.png", 1)
    clip = tmp_path / "clip.mp4"  # a movie assembly names clips, which are not checked here

    admitted = stack.service.submit_njrs(
        [review_njr("a", "b", source=good), review_njr("m", "b", sources=(clip,))]
    )

    assert admitted == ["a", "m"]
