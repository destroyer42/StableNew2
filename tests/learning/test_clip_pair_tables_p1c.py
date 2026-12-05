"""LEARN-PAIR P1c: the CR-5 rules over clip pairs (floors, latest revision, seed-only, categories and blind apart)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from src.learning import clip_pair_tables as t
from src.learning import learning_digest as ld
from src.learning.clip_pair_summary import ClipVerdicts
from src.learning.clip_pairs import REASON_MISSING, ClipPair
from src.learning.framing_rules import PictureKind
from src.review.clip_review import SavedClipRating, read_clip_reviews

CLOSE = PictureKind(subject_count="single", framing="close_up", orientation="portrait")
UNKNOWN_KIND = PictureKind(orientation="portrait")


def pair(
    n: int,
    *,
    picture: int | None = None,
    kind: PictureKind = CLOSE,
    workflow: str = "wan22",
    preset: str = "subtle",
    seconds: float | None = 4.0,
    helpers: tuple[str, ...] = (),
    words: bool = True,
    **more,
) -> ClipPair:
    key = hashlib.sha256(f"pic{n if picture is None else picture}".encode()).hexdigest()
    return ClipPair(
        clip_job_id=f"c{n}",
        kind="single",
        workflow_id=workflow,
        workflow_version="1",
        method="lineage",
        verified=True,
        picture_sha256=key,
        picture_job_id="t",
        hops=1,
        origin="txt2img",
        picture=kind,
        preset_id=preset,
        has_motion_words=words,
        has_motion_record=True,
        seconds=seconds,
        helper_ids=helpers,
        **more,
    )


def rating(n: int, *, motion: str = "good", revision: int = 1, group: str = "", best=None):
    return SavedClipRating(
        f"c{n}",
        "a" * 64,
        revision,
        "rec",
        {"motion": motion},
        "comfy",
        "wan22",
        group,
        best,
    )


def cell(report: t.ClipPairReport, element: str, value: str) -> t.PairCell:
    (found,) = [
        c for b in report.kinds for c in b.cells if (c.element, c.value) == (element, value)
    ]
    return found


def test_a_cell_under_twenty_rated_reads_not_enough_and_shows_no_share() -> None:
    pairs = [pair(n) for n in range(19)]
    report = t.build_clip_pair_report(
        pairs,
        ClipVerdicts(kept=frozenset(f"c{n}" for n in range(19))),
        [rating(n) for n in range(19)],
    )
    found = cell(report, "preset", "subtle")
    assert found.keep_text == "not enough yet (19 rated)"
    assert found.motion_text == "not enough yet (19 rated)"
    assert not found.shown


def test_twenty_rated_pictures_show_kept_of_n_pictures_and_motion_apart() -> None:
    pairs = [pair(n) for n in range(20)]
    kept = frozenset(f"c{n}" for n in range(12))
    ratings = [rating(n, motion="good" if n < 5 else "bad") for n in range(20)]
    found = cell(
        t.build_clip_pair_report(pairs, ClipVerdicts(kept=kept), ratings), "preset", "subtle"
    )
    assert found.keep_text == "kept 12 of 20 pictures"
    assert found.motion_text == "Motion good in 5 of 20 rated"
    assert found.tried == 20


def test_a_clips_latest_revision_counts_once() -> None:
    pairs = [pair(n) for n in range(20)]
    ratings = [rating(n, motion="bad", revision=1) for n in range(20)]
    ratings += [rating(n, motion="good", revision=2) for n in range(20)]
    found = cell(t.build_clip_pair_report(pairs, ClipVerdicts(), ratings), "preset", "subtle")
    assert (found.motion_rated, found.motion_good) == (20, 20)


def test_the_unit_is_the_picture_two_clips_of_one_picture_count_once() -> None:
    pairs = [pair(1, picture=1), pair(2, picture=1, preset="subtle")]
    found = cell(
        t.build_clip_pair_report(pairs, ClipVerdicts(kept=frozenset({"c1", "c2"}))),
        "preset",
        "subtle",
    )
    assert (found.tried, found.rated, found.kept) == (1, 1, 1)


def test_path_only_and_unjoined_clips_are_counted_never_used() -> None:
    by_path = ClipPair("p", "single", "wan22", "1", method="path", verified=False, picture=CLOSE)
    lost = ClipPair("u", "single", "wan22", "1", reason=REASON_MISSING)
    older = pair(1, words=False)
    report = t.build_clip_pair_report([older, by_path, lost], ClipVerdicts())
    assert (report.clips, report.joined, report.unjoined) == (3, 2, 1)
    assert report.unverified_path == 1
    assert report.unjoined_reasons[REASON_MISSING] == 1
    assert report.evidence_clips == 1
    lines = "\n".join(report.summary_lines())
    assert "1 of 3 clips could not be joined to their picture" in lines
    assert "1 pairs are by path, not verified" in lines
    assert "clips have no motion words recorded (older jobs)" in lines


def test_unknown_framing_is_shown_as_its_own_bucket() -> None:
    report = t.build_clip_pair_report([pair(1, kind=UNKNOWN_KIND), pair(2)], ClipVerdicts())
    labels = {block.label for block in report.kinds}
    assert "unknown / unknown / portrait" in labels and report.unknown_framing_clips == 1


def test_categories_apart_and_nothing_is_proposed() -> None:
    report = t.build_clip_pair_report([pair(1)], ClipVerdicts())
    text = "\n".join(report.summary_lines())
    assert t.PAIR_LIMITATION in text and "proposes nothing" in text
    assert not hasattr(report, "score") and not hasattr(report, "proposals")


def _grouped(count: int, *, winners_differ: bool = True, best: bool = True):
    pairs, ratings = [], []
    for g in range(count):
        a, b = 2 * g, 2 * g + 1
        pairs += [
            pair(a, picture=g),
            pair(b, picture=g, preset="gesture" if winners_differ else "subtle"),
        ]
        ratings += [
            rating(a, group=f"g{g}", best=True if best else None),
            rating(b, group=f"g{g}", best=False if best else None),
        ]
    return pairs, ratings


def test_best_of_group_shows_from_eight_groups_between_recipes_that_differed() -> None:
    pairs, ratings = _grouped(7)
    assert t.build_clip_pair_report(pairs, ClipVerdicts(), ratings).groups == ()
    pairs, ratings = _grouped(8)
    report = t.build_clip_pair_report(pairs, ClipVerdicts(), ratings)
    (shown,) = report.groups
    assert shown.groups == 8 and "beat" in shown.text()


def test_seed_only_groups_and_groups_without_a_single_best_are_left_out() -> None:
    pairs, ratings = _grouped(8, winners_differ=False)
    report = t.build_clip_pair_report(pairs, ClipVerdicts(), ratings)
    assert report.groups == () and report.seed_only_groups == 8
    pairs, ratings = _grouped(8, best=False)
    report = t.build_clip_pair_report(pairs, ClipVerdicts(), ratings)
    assert report.groups == () and report.groups_tallied == 0


def _write(path: Path, rows: list[dict]) -> None:
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")


def test_a_blind_rating_never_enters_and_a_sighted_one_does(tmp_path: Path) -> None:
    def row(job: str, blind: bool) -> dict:
        review = {
            "job_id": job,
            "artifact_sha256": "b" * 64,
            "engine": "comfy",
            "workflow_id": "wan22",
            "decision_record_id": "rec",
            "revision": 1,
            "blind": blind,
            "categories": {"motion": "good"},
        }
        return {"metadata": {"record_kind": "video_clip_review", "clip_review": review}}

    records = tmp_path / "r.jsonl"
    _write(records, [row("c1", True), row("c2", False)])
    held = read_clip_reviews(records)
    assert {key[0] for key in held} == {"c2"}


def test_sfw_hides_helper_names_and_custom_presets_but_not_closed_values() -> None:
    pairs = [pair(1, helpers=("secret_lora",), preset="my_own_words_preset")]
    report = t.build_clip_pair_report(pairs, ClipVerdicts())
    shown = [c.label(redacted=True) for b in report.kinds for c in b.cells]
    plain = [c.label() for b in report.kinds for c in b.cells]
    assert "secret_lora" in plain and "secret_lora" not in shown
    assert "my_own_words_preset" not in shown and "wan22" in shown and "3 to under 5 s" in shown


def test_reading_writes_nothing(tmp_path: Path) -> None:
    before = {p: p.read_bytes() for p in tmp_path.iterdir()}
    t.build_clip_pair_report([pair(1)], ClipVerdicts(), [rating(1)])
    assert {p: p.read_bytes() for p in tmp_path.iterdir()} == before


def test_the_digest_lists_cleared_cells_as_class_video_findings_and_proposes_nothing() -> None:
    from src.learning.decision_rates import build_report

    pairs = [pair(n) for n in range(20)]
    pairs.append(pair(99, helpers=("secret_lora",)))
    kept = frozenset(f"c{n}" for n in range(20))
    report = t.build_clip_pair_report(
        pairs, ClipVerdicts(kept=kept), [rating(n) for n in range(20)]
    )
    digest = ld.build_digest(ld.DigestInputs(report=build_report([], {}), clip_pairs=report))
    texts = [f.statement for f in digest.findings]
    assert digest.proposals == ()
    assert all(f.evidence_class == ld.CLASS_VIDEO for f in digest.findings)
    assert all(f.limitation == t.PAIR_LIMITATION for f in digest.findings)
    assert any("kept 20 of 20 pictures" in text for text in texts)
    assert not any("secret_lora" in text for text in texts)
    assert not any("not enough yet" in text for text in texts)


@pytest.mark.parametrize(
    ("seconds", "band"),
    [
        (None, t.length_band(pair(1, seconds=None))),
        (2.0, "under 3 s"),
        (5.0, "5 to under 8 s"),
        (9.0, "8 s or more"),
    ],
)
def test_length_bands(seconds, band) -> None:
    assert t.length_band(pair(1, seconds=seconds)) == band
