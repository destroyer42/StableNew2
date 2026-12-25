"""MATRIX-M7: blind sittings from a run folder, and the verdicts back to the cells.  Hermetic: temporary folders only."""

from __future__ import annotations

import hashlib
import json
import zlib
from pathlib import Path
from typing import Any

import pytest

from src.video.video_eval_rating_task import apply_answers, load_rating_specs, validate_spec
from tools.matrix import sittings
from tools.matrix.cli import main as cli_main
from tools.matrix.intent import edit_pictures, pattern_png
from tools.matrix.probe import CellResult
from tools.matrix.writer import FEATURES_FILE
from tools.qualification.system840.cli import main as ledger_cli
from tools.qualification.system840.ledger import LEDGER_PATH

pytestmark = pytest.mark.tool_nightly

DIGEST = "c" * 64
COMMIT = "a1b2c3d4e5"
PEAKS = {"peak_vram_mib": 9000, "peak_ram_mib": 20000}
CELLS = ("flux1.lora", "flux1.txt2img", "sdxl.lora", "sdxl.txt2img", "z_image.txt2img")
ROW = "IMG-Q1.sdxl-family"


def _result(tmp_path: Path, cell: str, **over: Any) -> dict[str, Any]:
    picture = tmp_path / "out" / f"{cell}-steps30.png"
    picture.parent.mkdir(exist_ok=True)
    # Its own size per cell: a pair of look-alike pictures is refused.
    picture.write_bytes(pattern_png(64 + zlib.crc32(cell.encode()) % 64))
    family, feature = cell.split(".")
    return {
        "cell": cell,
        "tier": "settings",
        "family": family,
        "feature": feature,
        "state": "ran_pass",
        "job_ids": [f"job-{cell}"],
        "peaks": PEAKS,
        "artifacts": [{"path": str(picture), "type": "image", "stage": "txt2img"}],
        **over,
    }


def _folder(tmp_path: Path, cells=CELLS, **over: dict[str, Any]) -> Path:
    run = tmp_path / "run"
    run.mkdir()
    (run / "plan.json").write_text(json.dumps({"digest": DIGEST, "main_sha": "b" * 40}), "utf-8")
    planned = {
        cell: {
            "cell": cell,
            "tier": "settings",
            "family": cell.split(".")[0],
            "feature": cell.split(".")[1],
            "ledger_ids": [ROW] if cell == "sdxl.txt2img" else [],
            "intent": {"prompt": "three pears on a table", "model": "secret_model.safetensors"},
        }
        for cell in cells
    }
    (run / "cells.json").write_text(json.dumps(planned), "utf-8")
    probes = [CellResult(c, *c.split("."), "runnable", "").to_dict() for c in cells]
    (run / "probe_results.json").write_text(json.dumps(probes), "utf-8")
    for cell in cells:
        _add(run, _result(tmp_path, cell, **over.get(cell.replace(".", "_"), {})))
    return run


def _add(run: Path, record: dict[str, Any]) -> None:
    with (run / "results.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")


def _key(run: Path, sitting_id: str) -> dict[str, Any]:
    return json.loads((run / "sitting_keys" / f"{sitting_id}.json").read_text("utf-8"))


def _answer(rating: Path, run: Path, verdicts: dict[str, str], day: str = "2026-12-23") -> None:
    """The app's own path for submitted answers, for every registered sitting without answers."""

    for _path, spec, error in load_rating_specs(rating):
        assert spec is not None, error
        target = spec.result_path("path")
        if target.exists():
            continue
        key = _key(run, spec.task_id)["key"]
        answers = []
        for item in spec.items:
            sides = key[item["item_id"]]
            values = {f"verdict_{s.lower()}": verdicts.get(c, "PASS") for s, c in sides.items()}
            if len(sides) == 2:
                values["better"] = "A"
            answers.append({"item_id": item["item_id"], "clip_id": "", "values": values})
        apply_answers(spec, answers)
        document = json.loads(target.read_text("utf-8"))
        document["answered_at"] = f"{day}T12:00:00+00:00"
        target.write_text(json.dumps(document), "utf-8")


def _files(folder: Path) -> dict[str, bytes]:
    return {str(p): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


# -- out ------------------------------------------------------------------------------------------------------------


def test_nothing_registered_names_a_cell_a_model_or_the_key(tmp_path):
    run, rating = _folder(tmp_path), tmp_path / "rating"
    made = sittings.make_sittings(run, rating)
    assert sorted(s["title"] for s in made["sittings"]) == ["Blind check", "Blind comparison"]
    registered = sorted(rating.glob("*.json"))
    assert len(registered) == 2
    for path in registered:
        spec = json.loads(path.read_text("utf-8"))
        root = spec.pop("root")  # a local path; the sync worker never sends it
        text = json.dumps(spec).lower()
        for word in (
            "flux",
            "sdxl",
            "z_image",
            "lora",
            "txt2img",
            "secret",
            "steps",
            "job-",
            "key",
        ):
            assert word not in text
        assert {i["context"] for i in spec["items"]} == {"Asked for: three pears on a table"}
        assert not list(Path(root).glob("*key*"))
        for item in spec["items"]:
            assert all((Path(root) / clip["path"]).is_file() for clip in item["clips"])


def test_pairs_share_a_feature_and_every_cell_is_judged_once(tmp_path):
    run = _folder(tmp_path)
    made = sittings.make_sittings(run, tmp_path / "rating")
    seen = []
    for spec in made["sittings"]:
        for sides in _key(run, spec["task_id"])["key"].values():
            assert len({cell.split(".")[1] for cell in sides.values()}) == 1
            seen += sides.values()
    assert sorted(seen) == sorted(CELLS)


def test_the_seed_fixes_the_order(tmp_path):
    run = _folder(tmp_path)

    def order(seed: int) -> list[Any]:
        cells, _left = sittings._candidates(run, set())
        return [k["key"] for _s, k in sittings._plan_sittings(run, DIGEST, seed, 20, cells)]

    assert order(1) == order(1)
    assert len({json.dumps(order(seed)) for seed in range(12)}) > 1


def test_a_dry_run_writes_nothing_and_a_second_run_registers_nothing_new(tmp_path, capsys):
    run, rating = _folder(tmp_path), tmp_path / "rating"
    argv = ["sitting", "--run-dir", str(run), "--rating-folder", str(rating)]
    before = _files(tmp_path)
    assert cli_main([*argv, "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert _files(tmp_path) == before and not rating.exists()
    assert "would register blind-" in out and "sdxl" not in out and "flux1" not in out
    assert cli_main(argv) == 0
    first = _files(tmp_path)
    assert cli_main(argv) == 0
    assert _files(tmp_path) == first
    assert "nothing new to register" in capsys.readouterr().out


def test_a_crash_before_the_registration_is_finished_by_the_next_run(tmp_path, monkeypatch):
    run, rating = _folder(tmp_path), tmp_path / "rating"
    with monkeypatch.context() as patch:
        patch.setattr(
            sittings, "register_checked", lambda *a, **k: (_ for _ in ()).throw(OSError())
        )
        with pytest.raises(OSError):
            sittings.make_sittings(run, rating)
    assert len(sittings.make_sittings(run, rating)["sittings"]) == 2
    assert len(list(rating.glob("*.json"))) == 2
    assert len(list((run / "sittings").iterdir())) == 2


def test_only_passed_cells_with_a_file_are_shown_and_a_new_run_is_asked_again(tmp_path):
    run = _folder(
        tmp_path,
        sdxl_lora={"state": "ran_fail"},
        flux1_lora={"artifacts": [{"path": str(tmp_path / "gone.png")}]},
    )
    made = sittings.make_sittings(run, tmp_path / "rating")
    assert {i["cell"]: i["why"] for i in made["left_out"]} == {
        "sdxl.lora": "its last run is ran_fail",
        "flux1.lora": "its output file is gone",
    }
    _add(run, _result(tmp_path, "sdxl.lora", job_ids=["job-again"]))
    again = sittings.make_sittings(run, tmp_path / "rating")
    assert [len(s["items"]) for s in again["sittings"]] == [1]


def test_sittings_are_split_and_the_size_has_a_limit(tmp_path, capsys):
    run = _folder(tmp_path, cells=tuple(f"f{n:03d}.txt2img" for n in range(8)))
    made = sittings.make_sittings(run, tmp_path / "rating", size=3)
    assert [len(s["items"]) for s in made["sittings"]] == [3, 1]
    assert made["sittings"][0]["title"] == "Blind comparison, part 1 of 2"
    argv = ["sitting", "--run-dir", str(run), "--rating-folder", str(tmp_path / "rating")]
    for size in ("0", "61"):
        assert cli_main([*argv, "--sitting-size", size, "--dry-run"]) == 2


def test_a_request_that_names_the_model_is_not_shown():
    cell = {"family": "sdxl", "feature": "lora", "intent": {"prompt": "an SDXL picture"}}
    assert sittings._request(cell) == ""
    assert sittings._request({**cell, "intent": {"prompt": "a pear"}}) == "a pear"


# -- back -----------------------------------------------------------------------------------------------------------


def test_answers_come_back_through_the_key_once(tmp_path):
    run, rating = _folder(tmp_path), tmp_path / "rating"
    sittings.make_sittings(run, rating)
    _answer(rating, run, {"sdxl.lora": "FAIL", "flux1.txt2img": "KEEP"})
    found = sittings.read_verdicts(run, COMMIT)
    lines = {line["cell"]: line for line in found["added"]}
    assert {c: line["verdict"] for c, line in lines.items()} == {
        "flux1.lora": "PASS",
        "flux1.txt2img": "KEEP",
        "sdxl.lora": "FAIL",
        "sdxl.txt2img": "PASS",
        "z_image.txt2img": "PASS",
    }
    pair = (lines["sdxl.lora"], lines["flux1.lora"])
    assert {line["comparison"] for line in pair} == {"better", "worse"}
    assert pair[0]["compared_with"] == "flux1.lora" and pair[0]["date"] == "2026-12-23"
    for line in lines.values():
        sides = _key(run, line["sitting_id"])["key"][line["item_id"]]
        if len(sides) == 2:
            assert (line["comparison"] == "better") == (sides["A"] == line["cell"])
    assert sittings.read_verdicts(run, COMMIT)["added"] == []
    assert sittings.read_verdicts(run)["added"] == []  # the commit given before is kept


@pytest.mark.parametrize("half", [False, True])
def test_an_unanswered_or_half_answered_sitting_changes_nothing(tmp_path, half):
    run, rating = _folder(tmp_path), tmp_path / "rating"
    made = sittings.make_sittings(run, rating)
    if half:
        _answer(rating, run, {})
        for spec in made["sittings"]:
            path = validate_spec(spec).result_path("path")
            document = json.loads(path.read_text("utf-8"))
            document["answers"][0]["values"].pop("verdict_a")
            path.write_text(json.dumps(document), "utf-8")
    before = _files(tmp_path)
    found = sittings.read_verdicts(run, COMMIT)
    assert found["added"] == [] and len(found["waiting"]) == 2
    assert all("not rated yet" in why for why in found["waiting"].values())
    assert _files(tmp_path) == before and sittings.owner_states(run) == {}


# -- the usable bar -------------------------------------------------------------------------------------------------


def _judged(tmp_path: Path, verdict: str = "PASS", commit: str = COMMIT, **record: Any) -> Path:
    run = _folder(tmp_path, cells=("sdxl.txt2img",), sdxl_txt2img=record)
    sittings.make_sittings(run, tmp_path / "rating")
    _answer(tmp_path / "rating", run, {"sdxl.txt2img": verdict})
    sittings.read_verdicts(run, commit)
    return run


def _feature(run: Path, tmp_path: Path) -> dict[str, Any]:
    assert cli_main(["report", "--run-dir", str(run), "--out", str(tmp_path / "data")]) == 0
    return json.loads((tmp_path / "data" / FEATURES_FILE).read_text("utf-8"))["cells"][0]


@pytest.mark.parametrize("verdict", ["PASS", "KEEP"])
def test_validated_needs_the_run_with_peaks_and_the_owners_pass(tmp_path, verdict):
    cell = _feature(_judged(tmp_path, verdict), tmp_path)
    assert cell["validated"] is True and cell["check_state"] == "ran_pass"
    assert cell["owner_verdict"]["verdict"] == verdict
    assert cell["owner_verdict"]["sitting_id"].startswith("blind-")


@pytest.mark.parametrize(
    ("over", "why"),
    [
        ({"peaks": None}, "VRAM peak and host RAM peak"),
        ({"peaks": {"peak_vram_mib": 9000, "peak_ram_mib": None}}, "host RAM peak"),
        ({"peaks": {"peak_vram_mib": 0, "peak_ram_mib": 5}}, "VRAM peak"),
        ({"commit": ""}, "commit"),
        ({"verdict": "FAIL"}, "newest verdict is FAIL"),
    ],
)
def test_anything_missing_is_named_and_never_validated(tmp_path, over, why):
    cell = _feature(_judged(tmp_path, **over), tmp_path)
    assert cell["validated"] is False and why in cell["owner_verdict"]["why"]


def test_the_commit_can_be_given_later(tmp_path):
    run = _judged(tmp_path, commit="")
    assert not sittings.owner_states(run)["sdxl.txt2img"]["validated"]
    assert len(sittings.read_verdicts(run, COMMIT)["added"]) == 1
    assert sittings.owner_states(run)["sdxl.txt2img"]["validated"]
    assert cli_main(["verdicts", "--run-dir", str(run), "--app-commit", "unverified:abc"]) == 2


@pytest.mark.parametrize(
    ("first", "second", "day", "validated"),
    [
        ("PASS", "FAIL", "2026-12-24", False),
        ("FAIL", "KEEP", "2026-12-24", True),
        ("PASS", "FAIL", "2026-12-23", False),
        ("FAIL", "PASS", "2026-12-23", False),
    ],
)
def test_the_newest_answer_wins_and_fail_wins_on_one_date(tmp_path, first, second, day, validated):
    run = _judged(tmp_path, first)
    _add(run, _result(tmp_path, "sdxl.txt2img", job_ids=["job-2"]))
    sittings.make_sittings(run, tmp_path / "rating")
    _answer(tmp_path / "rating", run, {"sdxl.txt2img": second}, day)
    sittings.read_verdicts(run, COMMIT)
    assert sittings.owner_states(run)["sdxl.txt2img"]["validated"] is validated


def test_a_later_failed_check_takes_validated_away(tmp_path):
    run = _judged(tmp_path)
    assert _feature(run, tmp_path)["validated"] is True
    _add(run, _result(tmp_path, "sdxl.txt2img", state="ran_fail", job_ids=["job-2"]))
    cell = _feature(run, tmp_path)
    assert cell["validated"] is False and "did not pass" in cell["owner_verdict"]["why"]


def test_the_ledger_is_never_written_and_its_lines_are_accepted_by_its_own_command(
    tmp_path, capsys, monkeypatch
):
    run = _judged(tmp_path)
    before = LEDGER_PATH.read_bytes()
    assert cli_main(["verdicts", "--run-dir", str(run), "--app-commit", COMMIT]) == 0
    out = capsys.readouterr().out
    assert "sdxl.txt2img: check ran_pass, owner PASS" in out
    lines = [line for line in out.splitlines() if line.startswith("python -m tools.qual")]
    assert [line.split()[3] for line in lines] == ["record-run", "record-outcome"]
    assert LEDGER_PATH.read_bytes() == before
    # the printed line parses and names a real row: the ledger's command gets as far as its own writer
    import shlex

    from tools.qualification.system840 import cli as ledger_module

    calls = []
    monkeypatch.setattr(ledger_module, "_cmd_record_run", lambda args: calls.append(args) or 0)
    assert ledger_cli(shlex.split(lines[0])[3:]) == 0
    assert calls[0].capability == ROW and calls[0].vram_gb == 8.79 and calls[0].ram_peak_gb == 19.53
    assert ROW in before.decode("utf-8")


def test_a_commit_recorded_with_the_result_needs_no_option(tmp_path):
    run = _judged(tmp_path, commit="", app_commit="0123456789abcdef")
    assert _feature(run, tmp_path)["validated"] is True
    assert sittings.load_verdicts(run)[0]["app_commit"] == "0123456789abcdef"
    # The option is for results that have none: it never replaces a recorded commit.
    assert sittings.read_verdicts(run, COMMIT)["added"] == []


def test_read_back_takes_the_commit_the_app_recorded():
    from tools.matrix.readback import result_record

    cell = {"cell": "sdxl.txt2img", "tier": "settings", "checks": [], "intent": {}}
    result = {"metadata": {"app_commit": "0123456789"}}
    row = {"job_id": "j", "status": "failed", "result": result}
    assert result_record(cell, {}, row, DIGEST)["app_commit"] == "0123456789"
    assert result_record(cell, {}, {**row, "result": None}, DIGEST)["app_commit"] is None


def _with_sources(run: Path, intents: dict[str, dict[str, Any]]) -> None:
    planned = json.loads((run / "cells.json").read_text("utf-8"))
    for cell, extra in intents.items():
        planned[cell]["intent"].update(extra)
    (run / "cells.json").write_text(json.dumps(planned), "utf-8")


def _source_of(sha: str) -> dict[str, dict[str, Any]]:
    return {
        "img2img": {"img2img": {"source_sha256": sha}},
        "i2v": {"source_sha256": sha},
        "edit": {"edit": {"source_sha256": sha}},
    }


@pytest.mark.parametrize("kind", ["img2img", "i2v", "edit"])
def test_a_cell_made_from_a_picture_is_shown_with_it_under_a_neutral_name(tmp_path, kind):
    data = edit_pictures()["source"] if kind == "edit" else pattern_png()
    run = _folder(tmp_path, cells=("flux1.lora", "sdxl.lora"))
    intent = _source_of(hashlib.sha256(data).hexdigest())[kind]
    _with_sources(run, {"flux1.lora": intent, "sdxl.lora": intent})
    (spec,) = sittings.make_sittings(run, tmp_path / "rating")["sittings"]
    (item,) = spec["items"]
    assert item["reference"] == "i01-source.png"
    assert (Path(spec["root"]) / item["reference"]).read_bytes() == data
    assert "test_pattern" not in json.dumps(spec)
    ((_path, loaded, error),) = load_rating_specs(tmp_path / "rating")
    assert loaded is not None, error


def test_cells_with_different_sources_are_never_paired(tmp_path):
    run = _folder(tmp_path, cells=("flux1.lora", "sdxl.lora", "flux1.txt2img"))
    sha = hashlib.sha256(pattern_png()).hexdigest()
    _with_sources(run, {"flux1.lora": {"source_sha256": sha}})
    specs = sittings.make_sittings(run, tmp_path / "rating")["sittings"]
    for spec in specs:
        for item in spec["items"]:
            # A source shown beside only one side would say which side it is.
            assert not ("reference" in item and len(item["clips"]) == 2)
    assert sum("reference" in i for s in specs for i in s["items"]) == 1


def test_a_source_that_cannot_be_made_again_is_not_shown(tmp_path):
    run = _folder(tmp_path, cells=("sdxl.lora",))
    _with_sources(run, {"sdxl.lora": {"source_sha256": "0" * 64}})
    (spec,) = sittings.make_sittings(run, tmp_path / "rating")["sittings"]
    assert "reference" not in spec["items"][0]
