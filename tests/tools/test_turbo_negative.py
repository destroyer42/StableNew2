"""TURBO-NEGATIVE harness: plan, gated run, collect, the blind sitting, its verdict. No GPU, no ComfyUI."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from src.image_backends.comfy_image_graphs import QWEN_IMAGE_21_TURBO_T2I_V12
from src.video.rating_prepared import is_prepared
from src.video.video_eval_rating_task import apply_answers, load_rating_specs
from tools.qualification.turbo_negative import __main__ as cli
from tools.qualification.turbo_negative import run, sitting, study

pytestmark = pytest.mark.tool_nightly

QWEN = study.QWEN
REPORT = {"evaluations": 8, "applied": 80, "layers": 10, "positive_padded": 0}


@pytest.mark.parametrize("model", study.STUDY_MODELS)
def test_the_plan_is_a_warm_up_then_sets_that_differ_only_in_the_method(model) -> None:
    jobs = study.build_jobs(model)
    assert len(jobs) == 25 and len({j.job_id for j in jobs}) == 25
    assert [j.warm_up for j in jobs] == [True] + [False] * 24
    places = []
    for left in range(1, 25, 3):
        group = {j.arm: j for j in jobs[left : left + 3]}
        assert set(group) == set(study.ARMS)
        assert len({j.entry for j in group.values()}) == 1
        places.append([j.arm for j in jobs[left : left + 3]])
        added = {arm: set(j.graph) - set(group["today"].graph) for arm, j in group.items()}
        assert added == {"today": set(), "guided": {"30", "31"}, "cfg": {"30"}}
    for place in range(3):
        assert {
            arm: [p[place] for p in places].count(arm) >= 2 for arm in study.ARMS
        } == dict.fromkeys(study.ARMS, True)


def test_today_on_qwen_is_the_graph_of_the_app() -> None:
    job = next(j for j in study.build_jobs(QWEN) if j.arm == study.TODAY)
    entry = job.entry
    assert job.graph == QWEN_IMAGE_21_TURBO_T2I_V12.build(
        prompt=entry.prompt,
        seed=entry.seed,
        width=entry.width,
        height=entry.height,
        filename_prefix=f"turbo_negative/{job.job_id}",
    )


@pytest.mark.parametrize(("model", "guider"), [(QWEN, "12"), (study.ZIMAGE, "7")])
def test_each_method_is_wired_between_model_and_sampler(model, guider) -> None:
    graphs = {j.arm: j.graph for j in study.build_jobs(model)[1:4]}
    guided, cfg = graphs["guided"], graphs["cfg"]
    inputs = guided[guider]["inputs"]
    assert [inputs[k] for k in ("model", "positive", "negative")] == [["30", n] for n in range(3)]
    assert inputs["cfg"] == 1.0 and guided["8"]["inputs"]["samples"] == ["31", 0]
    assert cfg[guider]["inputs"]["model"] == ["30", 0] and cfg[guider]["inputs"]["cfg"] == 1.0
    assert cfg["30"]["class_type"] == "CFGOverride" and cfg["30"]["inputs"]["cfg"] == 2.0
    assert study.NEGATIVE in json.dumps(guided) and study.NEGATIVE in json.dumps(cfg)
    assert study.NEGATIVE not in json.dumps(graphs["today"])


def test_every_prompt_is_longer_than_the_negative() -> None:
    def size(text):
        return len(re.findall(r"\w+|[^\w\s]", text))

    for entry in (*study.ENTRIES, study.WARM_UP):
        assert size(entry.prompt) > size(study.NEGATIVE), entry.entry_id


def test_the_digest_is_stable_and_covers_the_graphs_and_the_rule(monkeypatch) -> None:
    digests = {model: study.plan_digest(model) for model in study.MODELS}
    assert digests == {model: study.plan_digest(model) for model in study.MODELS}
    assert len(set(digests.values())) == 3
    monkeypatch.setattr(study, "FEWER_AT", 2)
    assert study.plan_digest(QWEN) != digests[QWEN]
    monkeypatch.undo()
    monkeypatch.setattr(study, "GUIDANCE", {**study.GUIDANCE, "strength": 3.0})
    assert study.plan_digest(QWEN) != digests[QWEN]


def test_run_needs_the_digest_of_this_plan(tmp_path: Path, capsys) -> None:
    calls = []

    def executor(root, model, jobs):
        calls.append((root, model, len(jobs)))
        return [{"job_id": j.job_id, "status": "completed", "error": ""} for j in jobs]

    base = ["run", "--root", str(tmp_path), "--model", QWEN]
    assert cli.main(base, executor=executor) == 0
    assert json.loads(capsys.readouterr().out)["dry"] is True
    assert cli.main([*base, "--approved-plan-sha256", "0" * 64], executor=executor) == 1
    assert calls == [] and list(tmp_path.iterdir()) == []
    approved = [*base, "--approved-plan-sha256", study.plan_digest(QWEN)]
    assert cli.main(approved, executor=executor) == 0
    assert calls == [(tmp_path.resolve(), QWEN, 25)]


# -- the run ---------------------------------------------------------------------------------------------------------


class _Stream:
    def __init__(self, node):
        self._messages = [
            json.dumps({"type": "progress", "data": {"node": node, "value": n}}) for n in (1, 2, 3)
        ]

    def read_messages(self):
        return [self._messages.pop(0)] if self._messages else []

    def close(self):
        self.closed = True


class _Client:
    """A ComfyUI that draws a flat picture per arm; ``report`` is what the guidance node leaves in the history."""

    colours = {"today": 40, "guided": 120, "cfg": 200, "reference": 90}

    def __init__(self, report=None, error_on=""):
        self.report, self.error_on = report or REPORT, error_on
        self.prompts = []

    def open_progress_socket(self, _client_id):
        return _Stream("13")

    def queue_prompt(self, payload):
        self.prompts.append(payload["prompt"])
        return {"prompt_id": str(len(self.prompts))}

    def get_history(self, prompt_id):
        prefix = self.prompts[-1]["9"]["inputs"]["filename_prefix"]
        if self.error_on and self.error_on in prefix:
            error = {"node_type": "Guider", "exception_message": "not drawn together"}
            status = {"status_str": "error", "messages": [["execution_error", error]]}
            return {prompt_id: {"status": status, "outputs": {}}}
        messages = [
            ["execution_start", {"timestamp": 1000}],
            ["execution_success", {"timestamp": 21500 if prefix.endswith("guided") else 13500}],
        ]
        outputs = {"9": {"images": [{"filename": prefix}]}}
        if "31" in self.prompts[-1]:
            outputs["31"] = {"guidance": [self.report]}
        return {
            prompt_id: {"status": {"completed": True, "messages": messages}, "outputs": outputs}
        }

    def download_view(self, filename, target, **_kwargs):
        target.parent.mkdir(parents=True, exist_ok=True)
        level = self.colours[filename.rsplit("-", 1)[1]]
        Image.new("RGB", (16, 16), (level, level, level)).save(target)


class _Sampler:
    def __init__(self):
        self.peaks = SimpleNamespace(vram_series=[9000])

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return None


class _Fake:
    """Lock and process manager in one, with what happened to them."""

    def __init__(self, free=True, ready=True):
        self.free, self.ready, self.log = free, ready, []

    def acquire(self):
        self.log.append("acquire")
        return self.free

    def release(self):
        self.log.append("release")

    def ensure_running(self):
        self.log.append("start")
        return self.ready

    def stop(self):
        self.log.append("stop")


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(run, "POLL_SECONDS", 0.0)


def _execute(root: Path, client=None, fake=None, model=QWEN):
    fake, client = fake or _Fake(), client or _Client()
    rows = run.execute(
        root,
        model,
        study.build_jobs(model),
        start=lambda _folder: (fake, client),
        lock=fake,
        sampler=_Sampler(),
    )
    return rows, client, fake


def test_a_run_draws_every_job_once_and_ends_its_comfyui(tmp_path: Path) -> None:
    rows, client, fake = _execute(tmp_path)
    assert [r["status"] for r in rows] == ["completed"] * 25 and len(client.prompts) == 25
    assert fake.log == ["acquire", "start", "stop", "release"]
    assert rows[0]["total_seconds"] == 20.5 and rows[0]["guidance"] == REPORT
    with pytest.raises(RuntimeError, match="already submitted"):
        _execute(tmp_path)


def test_an_open_application_or_a_dead_comfyui_submits_nothing(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="close the application"):
        _execute(tmp_path, fake=_Fake(free=False))
    fake = _Fake(ready=False)
    with pytest.raises(RuntimeError, match="did not become ready"):
        _execute(tmp_path, fake=fake)
    assert fake.log == ["acquire", "start", "stop", "release"]
    assert not (tmp_path / QWEN / "submitted.json").exists()


def test_a_failed_warm_up_ends_the_run_and_a_later_failure_does_not(tmp_path: Path) -> None:
    rows, _, fake = _execute(tmp_path / "a", _Client(error_on="warm_up"))
    assert len(rows) == 1 and rows[0]["error"] == "Guider: not drawn together"
    assert fake.log[-2:] == ["stop", "release"]
    rows, _, _ = _execute(tmp_path / "b", _Client(error_on="yoga-cfg"))
    assert len(rows) == 25 and [r["status"] for r in rows].count("failed") == 1


@pytest.mark.parametrize(
    "report", [{**REPORT, "applied": 0}, {**REPORT, "applied": 79}], ids=["nothing", "partly"]
)
def test_a_guidance_that_did_nothing_or_only_part_is_a_failure(tmp_path: Path, report) -> None:
    rows, _, _ = _execute(tmp_path, _Client(report=report))
    assert len(rows) == 1 and rows[0]["status"] == "failed" and "guidance" in rows[0]["error"]


def test_the_stop_file_ends_a_run(tmp_path: Path) -> None:
    (tmp_path / QWEN).mkdir()
    (tmp_path / QWEN / "stop").touch()
    rows, client, fake = _execute(tmp_path)
    assert [r["status"] for r in rows] == ["stopped"] and client.prompts == []
    assert fake.log[-2:] == ["stop", "release"]


def test_sampling_time_leaves_out_the_load_before_the_first_step() -> None:
    timer = run.StepTimer("7")
    for value, now in ((1, 30.0), (2, 32.0), (3, 34.0), (4, 35.0)):
        timer.feed(json.dumps({"type": "progress", "data": {"node": "7", "value": value}}), now)
    timer.feed(json.dumps({"type": "progress", "data": {"node": "8", "value": 1}}), 99.0)
    timer.feed("not json", 99.0)
    assert timer.seconds() == 7.0  # three gaps of 2, 2, 1 and the first step, as long as the second
    assert run.StepTimer("7").seconds() is None


# -- collect, sitting, verdict ---------------------------------------------------------------------------------------


@pytest.fixture()
def collected(tmp_path: Path) -> Path:
    _execute(tmp_path)
    sitting.collect(tmp_path, QWEN)
    return tmp_path


def test_collect_reports_added_seconds_and_a_pair_that_did_not_change(tmp_path: Path) -> None:
    client = _Client()
    client.colours = {**client.colours, "cfg": 40}
    _execute(tmp_path, client)
    document = sitting.collect(tmp_path, QWEN)
    assert document["added_seconds"]["guided"]["total_seconds"] == 8.0
    assert document["added_seconds"]["cfg"]["total_seconds"] == 0.0
    assert document["missing"] == [] and document["positive_padded"] == []
    assert document["no_effect"] == sorted(f"{e.entry_id}:cfg" for e in study.ENTRIES)
    assert "arms" not in sitting.summary(document)
    with pytest.raises(ValueError, match="changed nothing in: bench:cfg"):
        sitting.build_sitting(tmp_path, QWEN, tmp_path, register=True, prepared=True)


def test_a_missing_picture_refuses_the_sitting(tmp_path: Path) -> None:
    _execute(tmp_path, _Client(error_on="yoga-cfg"))
    assert sitting.collect(tmp_path, QWEN)["missing"][0]["entry_id"] == "yoga"
    with pytest.raises(ValueError, match="needs all 8 sets"):
        sitting.build_sitting(tmp_path, QWEN, tmp_path, register=False, prepared=False)


def test_letters_do_not_carry_an_arm() -> None:
    for model in study.STUDY_MODELS:
        sides = sitting.sides_of(model)
        assert len(sides) == 8 and all(set(o) == set(study.ARMS) for o in sides.values())
        for place in range(3):
            letters = [order[place] for order in sides.values()]
            assert all(2 <= letters.count(arm) <= 3 for arm in study.ARMS)


def test_the_sitting_is_registered_only_as_prepared(collected: Path, capsys) -> None:
    folder = collected / "ratings"
    base = ["build-sitting", "--root", str(collected), "--model", QWEN]
    assert cli.main(base) == 0
    assert json.loads(capsys.readouterr().out)["registered"] is False
    register = [*base, "--register", "--rating-folder", str(folder)]
    assert cli.main(register) == 1 and "--prepared" in capsys.readouterr().err
    assert not folder.exists()
    assert cli.main([*register, "--prepared"]) == 0
    assert is_prepared(folder, sitting.task_id(QWEN))
    text = (folder / f"{sitting.task_id(QWEN)}.json").read_text(encoding="utf-8")
    assert not any(word in text for word in ("guided", "today", '"cfg"'))
    assert cli.main([*register, "--prepared"]) == 1


def test_the_reference_has_no_sitting(tmp_path: Path) -> None:
    rows, _, _ = _execute(tmp_path, model=study.QWEN_20B)
    assert len(rows) == 4
    assert sitting.collect(tmp_path, study.QWEN_20B)["added_seconds"] == {}
    with pytest.raises(ValueError, match="no sitting"):
        sitting.build_sitting(tmp_path, study.QWEN_20B, None, register=False, prepared=False)


def _answer(root: Path, faults: dict[str, int], marks: dict[str, str], count: int = 8) -> dict:
    """Register and answer: the first ``faults[arm]`` sets show a clear fault in that arm."""

    folder = root / "ratings"
    sitting.build_sitting(root, QWEN, folder, register=True, prepared=True)
    ((_path, spec, error),) = load_rating_specs(folder)
    assert spec is not None, error
    units = sorted(spec.units())
    key = study.read_json(root / QWEN / "sittings" / f"{sitting.task_id(QWEN)}.key.json")["items"]
    answers = []
    for number, (ident, sides) in enumerate(sorted(key.items())[:count]):
        values = {}
        for side in sitting.SIDES:
            arm = sides[side]
            values[f"body_{side}"] = "clear" if number < faults[arm] else "fine"
            values[f"picture_{side}"] = marks[arm]
        answers.append(dict(zip(("item_id", "clip_id"), units[number], strict=True)))
        assert answers[-1]["item_id"] == ident
        answers[-1].update(values=values, notes="")
    if count == len(units):
        apply_answers(spec, answers)
    else:
        path = root / QWEN / "answers" / f"{sitting.task_id(QWEN)}.json"
        path.write_text(json.dumps({"answers": answers}), encoding="utf-8")
    return sitting.verdict(root, QWEN)


SAME = {"today": "3", "guided": "3", "cfg": "3"}


def test_a_pass_needs_fewer_faults_and_a_picture_as_good(collected: Path) -> None:
    result = _answer(
        collected, {"today": 5, "guided": 1, "cfg": 2}, {"today": "3", "guided": "4", "cfg": "2"}
    )
    assert result["passed"] == {"guided": True, "cfg": False}
    assert result["best"] == "guided" and result["not_worse"] == {"guided": 8, "cfg": 0}
    assert result["faults"]["today"] == {"small": 0, "clear": 5}
    assert result["too_few_faults_today"] is False


def test_an_unfinished_sitting_passes_nothing(collected: Path) -> None:
    result = _answer(collected, {"today": 7, "guided": 0, "cfg": 0}, SAME, count=7)
    assert result["answered"] == 7 and not any(result["passed"].values())
    assert result["best"] is None


def test_too_few_faults_today_is_said(collected: Path) -> None:
    result = _answer(collected, {"today": 2, "guided": 0, "cfg": 0}, SAME)
    assert result["too_few_faults_today"] and not any(result["passed"].values())


def test_a_method_that_costs_too_much_time_does_not_pass(collected: Path, monkeypatch) -> None:
    monkeypatch.setattr(sitting, "MAX_ADDED_SECONDS", 5.0)
    result = _answer(collected, {"today": 5, "guided": 0, "cfg": 1}, SAME)
    assert result["passed"] == {"guided": False, "cfg": True} and result["best"] == "cfg"
