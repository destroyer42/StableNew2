"""REFPACK-FACE-SCREEN: a face match is information only, is made while no job runs, and is held back in a blind sitting.

Made-up pictures (plain colours) and a stand-in scorer: no face model is needed or loaded.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.app.face_match import scorer as scorer_module
from src.app.face_match import service as service_module
from src.app.face_match.held import FileDigests, read_sittings
from src.app.face_match.references import references_of_record
from src.app.face_match.scorer import IdentScorer, ScoreFailed, ScoreStopped, match_of_report
from src.app.face_match.service import FaceMatchService
from src.app.face_match.store import FaceMatchStore
from src.app.face_match.words import NO_FACE, NO_REFERENCE_FACE, SCORED, FaceMatch
from src.app.phone_control.face_match import match_section, section_sources
from src.app.phone_control.plan import ControlContext
from src.video.video_eval_rating_task import register_rating_task

ROOT = Path(__file__).resolve().parents[2]


def picture(path: Path, colour: tuple[int, int, int]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (8, 8), colour).save(path)
    return path


class FakeScorer:
    def __init__(self) -> None:
        self.present = True
        self.answer: Any = FaceMatch(SCORED, 0.62)
        self.asked: list[tuple[str, tuple[str, ...]]] = []

    def installed(self) -> bool:
        return self.present

    def score(self, path: Path, references: Any, cancel: Any) -> FaceMatch:
        self.asked.append((path.name, tuple(item.name for item in references)))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class Bench:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.busy = False
        self.now = 0.0
        self.scorer = FakeScorer()
        self.sent: list[tuple[str, str, str]] = []
        self.reference = picture(root / "ref.png", (1, 2, 3))
        self.shown = picture(root / "out/shown.png", (9, 9, 9))
        self.folder = root / "rating_tasks"
        self.service = self.make()

    def make(self) -> FaceMatchService:
        def clock() -> float:
            self.now += 10
            return self.now

        return FaceMatchService(
            FaceMatchStore(self.root / "state"),
            None,
            busy=lambda: self.busy,
            output_root=lambda: self.root / "out",
            published=lambda limit: self.sent[:limit],
            rating_folder=self.folder,
            scorer=self.scorer,
            references=lambda path, _repository: (self.reference,),
            clock=clock,
        )

    def send(self, path: Path) -> str:
        digest = FileDigests().of(path)
        sent = "e" * 63 + str(len(self.sent))
        self.sent.append((sent, digest, path.name))
        return sent

    def sitting(self, clip: Path) -> None:
        register_rating_task(
            {
                "schema": "stablenew.rating-set.v1",
                "task_id": "made-up-set",
                "title": "Made-up set",
                "kind": "scores",
                "created_at": "2026-12-22T10:00:00+00:00",
                "root": str(self.root),
                "criteria": [
                    {
                        "criterion_id": "motion",
                        "label": "Motion",
                        "type": "score",
                        "required": True,
                    }
                ],
                "items": [
                    {
                        "item_id": "one",
                        "title": "One",
                        "reference": str(self.reference),
                        "clips": [{"clip_id": "a", "label": "A", "path": str(clip)}],
                    }
                ],
                "result": {
                    "adapter": "answer_file",
                    "path": "answers.json",
                },
            },
            self.folder,
        )

    def answered(self) -> None:
        state = self.folder / "state" / "made-up-set.json"
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(json.dumps({"status": "done"}), encoding="utf-8")


@pytest.fixture
def bench(tmp_path: Path) -> Bench:
    return Bench(tmp_path)


# -- the words ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("score", "word"),
    [
        (0.9, "strong"),
        (0.5, "strong"),
        (0.496, "strong"),
        (0.49, "fair"),
        (0.3, "fair"),
        (0.29, "weak"),
        (-0.1, "weak"),
    ],
)
def test_the_word_agrees_with_the_number_shown(score: float, word: str) -> None:
    match = FaceMatch(SCORED, score)
    assert match.line == f"Face match: {word} ({score:.2f})"


def test_a_match_without_a_face_has_no_number() -> None:
    assert FaceMatch(NO_FACE).line == "Face match: no face found"
    assert "exactly one face" in FaceMatch(NO_REFERENCE_FACE).line
    for bad in (lambda: FaceMatch(NO_FACE, 0.5), lambda: FaceMatch(SCORED), lambda: FaceMatch("x")):
        with pytest.raises(ValueError):
            bad()


def test_a_clip_is_its_middle_frame_with_a_face() -> None:
    items = [{"score": 0.2}, {"score": None}, {"score": 0.6}, {"score": 0.5}]
    assert match_of_report({"items": items}) == FaceMatch(SCORED, 0.5)
    assert match_of_report({"items": [{"score": None}]}) == FaceMatch(NO_FACE)


# -- what it is compared with --------------------------------------------------------------------------------------------


def test_the_face_reference_goes_before_the_start_picture(tmp_path: Path) -> None:
    face, start, pose = (picture(tmp_path / f"{n}.png", (n, 0, 0)) for n in (1, 2, 3))
    output = tmp_path / "out.png"
    units = [
        {"modality": "openpose", "asset": str(pose)},
        {"modality": "identity", "asset": str(face)},
    ]
    record = SimpleNamespace(config={"txt2img": {"units": units}}, input_image_paths=[str(start)])
    assert references_of_record(record, output) == (face,)
    record.config = {"txt2img": {"units": units[:1]}}
    assert references_of_record(record, output) == (start,)
    record.input_image_paths = [str(start), str(pose)]
    assert references_of_record(record, output) == ()  # several plain inputs do not say who
    record.input_image_paths = [str(tmp_path / "gone.png")]
    assert references_of_record(record, output) == ()


# -- the background work -------------------------------------------------------------------------------------------------


def test_the_shown_file_is_scored_once_and_kept_for_the_next_start(bench: Bench) -> None:
    bench.service.show(bench.shown)
    assert bench.service.line_for(bench.shown) == service_module.WORKING
    bench.service.step()
    assert bench.service.line_for(bench.shown) == "Face match: strong (0.62)"
    assert bench.service.line_for(bench.reference) == ""
    again = bench.make()
    again.show(bench.shown)
    again.step()
    assert again.line_for(bench.shown) == "Face match: strong (0.62)"
    assert bench.scorer.asked == [("shown.png", ("ref.png",))]


def test_changed_bytes_or_another_scorer_version_are_scored_again(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FaceMatchStore(bench.root / "state")
    store.put("a", "r", FaceMatch(SCORED, 0.4))
    assert store.get("a", "r") == FaceMatch(SCORED, 0.4)
    assert store.get("b", "r") is None and store.get("a", "other") is None
    monkeypatch.setattr("src.app.face_match.store.SCORER_VERSION", "next")
    assert store.get("a", "r") is None


def test_nothing_is_scored_while_a_job_runs(bench: Bench) -> None:
    bench.busy = True
    bench.send(bench.shown)
    bench.service.show(bench.shown)
    assert bench.service.step() == service_module.BUSY_SECONDS
    assert bench.service.line_for(bench.shown) == service_module.WAITING
    assert not bench.scorer.asked
    bench.busy = False
    bench.service.step()
    assert bench.service.line_for(bench.shown) == "Face match: strong (0.62)"


def test_a_score_stopped_by_a_job_is_asked_again(bench: Bench) -> None:
    bench.scorer.answer = ScoreStopped()
    bench.service.show(bench.shown)
    bench.service.step()
    bench.scorer.answer = FaceMatch(NO_FACE)
    bench.service.step()
    assert bench.service.line_for(bench.shown) == "Face match: no face found"


def test_a_file_that_cannot_be_scored_is_not_tried_for_ever(bench: Bench) -> None:
    bench.scorer.answer = ScoreFailed("no")
    bench.send(bench.shown)
    bench.service.show(bench.shown)
    for _ in range(3):
        bench.service.step()
    assert len(bench.scorer.asked) == 1
    assert bench.service.line_for(bench.shown) == service_module.FAILED


def test_the_switch_turns_everything_off_and_is_kept(bench: Bench) -> None:
    bench.send(bench.shown)
    assert bench.service.enabled  # on when never set
    assert bench.service.set_enabled(False) == ""
    bench.service.show(bench.shown)
    bench.service.step()
    assert bench.service.line_for(bench.shown) == "" and not bench.scorer.asked
    assert not bench.make().enabled
    assert bench.service.phone_rows().items == ()
    (bench.root / "state/switch.json").write_text("{", encoding="utf-8")
    assert not bench.make().enabled  # a damaged file never turns it on


def test_without_the_scorer_it_says_so_and_does_nothing(bench: Bench) -> None:
    bench.scorer.present = False
    bench.send(bench.shown)
    bench.service.show(bench.shown)
    bench.service.step()
    assert bench.service.line_for(bench.shown) == "Face match: not installed"
    assert not bench.scorer.asked and bench.service.phone_rows().items == ()


def test_without_a_reference_there_is_no_line(bench: Bench) -> None:
    bench.service._references = lambda _path, _repository: ()
    bench.service.show(bench.shown)
    bench.service.step()
    assert bench.service.line_for(bench.shown) == "" and not bench.scorer.asked


# -- the blind sitting ---------------------------------------------------------------------------------------------------


def test_a_file_of_an_open_sitting_is_held_back_everywhere(bench: Bench) -> None:
    sent = bench.send(bench.shown)
    bench.service.step()  # scored before the sitting was registered
    assert [entry[0] for entry in bench.service.phone_rows().items] == [sent]

    bench.sitting(bench.shown)
    bench.service.show(bench.shown)
    bench.service.step()
    assert bench.service.line_for(bench.shown) == service_module.HELD
    rows = bench.service.phone_rows()
    assert rows.items == () and rows.ratings == ()

    bench.answered()
    for _ in range(3):
        bench.service.step()
    assert bench.service.line_for(bench.shown) == "Face match: strong (0.62)"
    rows = bench.service.phone_rows()
    assert [entry[0] for entry in rows.items] == [sent]
    assert [(r.task_id, r.item_id, r.clip_id) for r, _m in rows.ratings] == [
        ("made-up-set", "one", "a")
    ]


def test_a_copy_of_the_picture_is_held_back_too(bench: Bench) -> None:
    copy = bench.root / "sitting/copy.png"
    copy.parent.mkdir()
    copy.write_bytes(bench.shown.read_bytes())
    bench.sitting(copy)
    assert read_sittings(bench.folder, FileDigests()).held == {FileDigests().of(bench.shown)}


# -- what the phone is told ----------------------------------------------------------------------------------------------


def test_the_section_holds_a_word_and_a_number(bench: Bench) -> None:
    sent = bench.send(bench.shown)
    bench.sitting(bench.shown)
    bench.answered()
    for _ in range(3):
        bench.service.step()
    section = match_section(bench.service, 60_000)
    said = {"status": "scored", "word": "strong", "score": 0.62}
    ids = {"task_id": "made-up-set", "item_id": "one", "clip_id": "a"}
    assert section.body == {"items": [{"sha256": sent, **said}], "ratings": [{**ids, **said}]}
    assert match_section(bench.service, 40).truncated


def test_the_section_is_built_again_only_when_something_changed(bench: Bench) -> None:
    (source,) = section_sources(ControlContext(SimpleNamespace(face_match=bench.service)), 60_000)
    assert source.feature == "face_match" and source.due is not None
    assert source.due() and list(source.build()) and not source.due()
    bench.send(bench.shown)
    bench.service.step()
    assert source.due()
    (none,) = section_sources(ControlContext(SimpleNamespace()), 60_000)
    assert not none.due() and list(none.build()) == []


# -- the child process ---------------------------------------------------------------------------------------------------


def outcome(**changes: Any) -> Any:
    return SimpleNamespace(**{"cancelled": False, "returncode": 0, "stderr": b"", **changes})


def test_the_scorer_runs_the_one_tool_on_the_cpu_and_leaves_nothing_behind(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    def run(command: list[str], **options: Any) -> Any:
        out = Path(command[command.index("--out") + 1])
        out.mkdir(parents=True)
        (out / "report.json").write_text(json.dumps({"items": [{"score": 0.41}]}), encoding="utf-8")
        seen.update(command=command, out=out, **options)
        return outcome()

    monkeypatch.setattr("src.utils.managed_process.run_bounded", run)
    made = IdentScorer(bench.root / "forge").score(bench.shown, (bench.reference,), lambda: False)
    assert made == FaceMatch(SCORED, 0.41)
    assert "tools.qualification.ident_score" in seen["command"] and "--pictures" in seen["command"]
    assert seen["below_normal"] and seen["cwd"] == ROOT and not seen["out"].exists()


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        (outcome(cancelled=True, returncode=1), ScoreStopped),
        (outcome(returncode=2, stderr=b"refused: w600k_r50.onnx: SHA-256 differs"), ScoreFailed),
        (outcome(), ScoreFailed),  # no report
    ],
)
def test_a_run_that_says_nothing_is_no_score(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, given: Any, expected: type[Exception]
) -> None:
    monkeypatch.setattr("src.utils.managed_process.run_bounded", lambda *_a, **_k: given)
    with pytest.raises(expected):
        IdentScorer(bench.root).score(bench.shown, (bench.reference,), lambda: False)


def test_a_reference_without_one_clear_face_is_said_plainly(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    given = outcome(returncode=2, stderr=b"refused: reference ref.png: 2 faces (need exactly one)")
    monkeypatch.setattr("src.utils.managed_process.run_bounded", lambda *_a, **_k: given)
    made = IdentScorer(bench.root).score(bench.shown, (bench.reference,), lambda: False)
    assert made == FaceMatch(NO_REFERENCE_FACE)


def test_installed_needs_the_python_the_package_and_all_three_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scorer = IdentScorer(tmp_path)
    assert not scorer.installed()
    python = tmp_path / "venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    python.parent.mkdir(parents=True)
    python.touch()
    (tmp_path / "venv/Lib/site-packages/insightface").mkdir(parents=True)
    names = ("det_10g.onnx", "w600k_r50.onnx", "1k3d68.onnx")
    files = [
        SimpleNamespace(
            root=scorer_module.ROOT_FORGE_INSIGHTFACE, relative=f"buffalo_l/{n}", size=3
        )
        for n in names
    ]
    monkeypatch.setattr(scorer_module, "IDENTITY_MODELS", {"m": SimpleNamespace(files=files)})
    folder = tmp_path / "data/models/insightface/models/buffalo_l"
    folder.mkdir(parents=True)
    for name in names:
        assert not scorer.installed()
        (folder / name).write_bytes(b"abc")
    assert scorer.installed()
