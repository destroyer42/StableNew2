"""COMFY-PACKS harness with made-up packs and fake engines: no ComfyUI, no Forge, no GPU, no live pack."""

from __future__ import annotations

import json
import re
from contextlib import contextmanager
from pathlib import Path

import pytest
from PIL import Image

from src.assets import AssetKind
from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus, ModelFamily
from src.image_backends.comfy_klein_profile import KLEIN_COMFY_MODEL_NAME
from src.utils.config import ConfigManager
from src.video.video_eval_rating_task import validate_spec
from tests.app.test_phone_control_packs import write_pack
from tools.qualification.bernini_trial.sittings import SittingRefused
from tools.qualification.comfy_packs import __main__ as cli
from tools.qualification.comfy_packs import checks, plain, sitting
from tools.qualification.comfy_packs import plan as plan_mod
from tools.qualification.comfy_packs import run as run_mod
from tools.qualification.comfy_packs import verdict as verdict_mod
from tools.qualification.comfy_packs.plan import COMFY, FORGE, KLEIN, SDXL, Compiled, Pack

pytestmark = pytest.mark.tool_nightly

LORA = "<lora:hero:0.8>"
SIZE = (64, 96)


class MadeUpPacks:
    """``refuse``: ``{(pack, row, engine): reason}``."""

    def __init__(self, packs: list[Pack], output: Path, refuse: dict | None = None) -> None:
        self.found, self.output, self.refuse = packs, output, refuse or {}

    def packs(self) -> list[Pack]:
        return self.found

    def compile(self, pack: Pack, row: int, engine: str, *, face_pass: str) -> Compiled:
        if reason := self.refuse.get((pack.name, row, engine)):
            raise plan_mod.CannotCompile(reason)
        features = [("txt2img", "base")]
        if pack.family == SDXL:
            features += [("txt2img", "lora"), ("txt2img", "negative_prompt")]
        if "adetailer" in pack.stages and face_pass == "pack":
            features += [("adetailer", "base"), ("adetailer", "face_pass")]
        settings = {"width": SIZE[0], "height": SIZE[1], "steps": 20, "seed": plan_mod.SEED}
        return Compiled(
            record={"output_plan": {"base_output_dir": str(self.output)}, "job_id": pack.name},
            model=pack.model if engine == FORGE else f"comfy-{pack.model}",
            prompt=f"a lamp {LORA}" if pack.family == SDXL else "a lamp",
            negative="blurry" if pack.family == SDXL else "",
            settings=settings,
            features=tuple(features),
        )


def pack(number: int, family: str = SDXL, *, model: str | None = None, stages=("txt2img",)) -> Pack:
    name = f"{family}-{number:02d}"
    return Pack(name, "0" * 64, f"m{number % 4}" if model is None else model, family, 3, stages)


def make_plan(tmp_path: Path, packs: list[Pack] | None = None, **options) -> dict:
    found = packs or [pack(n) for n in range(10)] + [pack(n, KLEIN, model="k") for n in range(2)]
    refuse = options.pop("refuse", None)
    return plan_mod.build_plan(MadeUpPacks(found, tmp_path / "output", refuse), **options)


# -- the plan ---------------------------------------------------------------------------------------------------------


def test_every_pack_is_in_the_plan_or_left_out_with_a_reason(tmp_path: Path) -> None:
    packs = [
        pack(1),
        pack(2, model=""),
        pack(3, "z_image"),
        pack(4, KLEIN, model="flux-2-klein-9b.safetensors"),
        pack(5, stages=("txt2img", "upscale")),
        pack(6, "unknown"),
        pack(7),
    ]
    refuse = {("sdxl-07", row, COMFY): "square brackets" for row in range(3)}

    plan = make_plan(tmp_path, packs, refuse=refuse)

    assert [entry["pack"] for entry in plan["pairs"]] == ["sdxl-01"]
    reasons = {item["pack"]: item["reason"] for item in plan["left_out"]}
    assert set(reasons) == {p.name for p in packs[1:]}
    assert "no model of its own" in reasons["sdxl-02"]
    assert "Z-Image has no ComfyUI leg" in reasons["z_image-03"]
    assert "Klein 9B has no ComfyUI profile" in reasons["flux2_klein-04"]
    assert "upscale" in reasons["sdxl-05"]
    assert "None of the 3 prompts" in reasons["sdxl-07"] and "square brackets" in reasons["sdxl-07"]


def test_the_first_prompt_both_engines_take_is_used(tmp_path: Path) -> None:
    plan = make_plan(tmp_path, [pack(1)], refuse={("sdxl-01", 0, FORGE): "no such LoRA"})

    (entry,) = plan["pairs"]
    assert entry["row"] == 1
    assert entry["rows_skipped"] == [{"row": 0, "reason": "no such LoRA"}]
    assert entry["loras"] == [["hero", 0.8]]
    assert entry["models"] == {FORGE: "m1", COMFY: "comfy-m1"}


def test_other_words_for_one_engine_are_no_pair(tmp_path: Path) -> None:
    class Loose(MadeUpPacks):
        def compile(self, pack, row, engine, *, face_pass):
            made = super().compile(pack, row, engine, face_pass=face_pass)
            return made._replace(prompt=made.prompt + engine) if row == 0 else made

    plan = plan_mod.build_plan(Loose([pack(1)], tmp_path))

    assert plan["pairs"][0]["row"] == 1
    assert "other words" in plan["pairs"][0]["rows_skipped"][0]["reason"]


def test_the_digest_covers_the_rule_and_the_face_pass_switch(tmp_path: Path) -> None:
    faces = [pack(n, stages=("txt2img", "adetailer")) for n in range(3)]
    with_pass, without = (make_plan(tmp_path, faces, face_pass=v) for v in ("pack", "off"))

    assert ["adetailer", "base"] in with_pass["pairs"][0]["features"]
    assert ["adetailer", "base"] not in without["pairs"][0]["features"]
    digest = plan_mod.plan_digest(with_pass)
    assert digest == plan_mod.plan_digest(make_plan(tmp_path, faces))
    assert digest != plan_mod.plan_digest(without)
    changed = {**with_pass, "rules": {**with_pass["rules"], "min_pairs": 1}}
    assert digest != plan_mod.plan_digest(changed)


def test_parts_put_sdxl_first_grouped_by_model_and_stay_under_the_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(plan_mod, "PART_MINUTES", 7)
    plan = make_plan(tmp_path)
    by_id = {entry["id"]: entry for entry in plan["pairs"]}

    order = [by_id[ident] for part in plan["parts"] for ident in part["pairs"]]
    assert [entry["family"] for entry in order] == [SDXL] * 10 + [KLEIN] * 2
    models = [entry["models"][FORGE] for entry in order]
    assert models == sorted(models[:10]) + models[10:]
    assert len(plan["parts"]) > 2
    assert all(part["minutes"] <= 7 for part in plan["parts"])
    assert plan["parts"][0]["engines"] == plan["parts"][1]["engines"][::-1]


def test_the_apps_own_planner_compiles_a_pack_for_both_engines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "src.api.webui_runtime_identity.load_backend_settings",
        lambda *_args, **_kwargs: {"image_backend_default": "automatic"},
    )
    monkeypatch.setattr(
        "src.image_backends.comfy_klein_graphs.require_klein_comfy_files", lambda profile: None
    )
    folder = tmp_path / "packs"
    folder.mkdir()
    model = "flux-2-klein-4b-fp8.safetensors"
    preset = {"txt2img": {"model": model, "width": 1024, "height": 1024}}
    path = write_pack(folder, "lanterns", [{"text": "a paper lantern on a lake"}], preset)
    write_pack(folder, "open", [{"text": "a paper lantern"}])
    before = path.read_bytes()
    manager = ConfigManager(
        presets_dir=tmp_path / "presets",
        packs_dir=folder,
        global_prompt_dir=tmp_path / "words",
        settings_dir=tmp_path / "settings",
    )

    plan = plan_mod.build_plan(plan_mod.LivePacks(tmp_path / "output", manager))

    (entry,) = plan["pairs"]
    assert entry["models"] == {FORGE: model, COMFY: KLEIN_COMFY_MODEL_NAME}
    assert entry["settings"]["seed"] == plan_mod.SEED
    for engine, record in entry["records"].items():
        assert record["workload"]["backend_options"]["image"]["backend_id"] == engine
        assert record["output_plan"]["base_output_dir"] == str(tmp_path / "output")
    assert [item["pack"] for item in plan["left_out"]] == ["open"]
    assert path.read_bytes() == before


# -- the run ----------------------------------------------------------------------------------------------------------


def facts(pair: dict, engine: str) -> dict:
    sdxl = pair["family"] == SDXL
    masks = {"face": 1} if checks.uses_face_pass(pair) else {}
    return {
        "model": pair["models"][engine],
        "seed": plan_mod.SEED,
        "variation_seed": None,
        "variation_strength": None,
        "steps": 20,
        "size": list(SIZE),
        "prompt": f"a lamp {LORA}" if sdxl and engine == FORGE else "a lamp",
        "negative": "blurry" if sdxl else "",
        "embeddings": None,
        "comfy_loras": [["hero", 0.8]] if sdxl and engine == COMFY else [],
        "approximations": [],
        "face_pass": {"ran": bool(masks), "masks": masks},
    }


class FakeEngines:
    """``fail``: job id -> how often it fails before it works."""

    def __init__(self, folder: Path, fail: dict[str, int] | None = None, stop_after: str = ""):
        self.folder, self.fail, self.stop_after = folder, dict(fail or {}), stop_after
        self.log: list[str] = []
        folder.mkdir(parents=True, exist_ok=True)

    def require_stopped(self) -> None:
        self.log.append("checked")

    @contextmanager
    def block(self, engine: str, name: str):
        self.log.append(f"start {engine}")
        try:
            yield self._run
        finally:
            self.log.append(f"stop {engine}")

    def _run(self, job: dict) -> dict:
        ident, pair, engine = job["job_id"], job["pair"], job["engine"]
        self.log.append(ident)
        if ident == self.stop_after:
            (self.folder / run_mod.STOP_FILE).write_text("", encoding="utf-8")
        failed = self.fail.get(ident, 0) > 0
        if failed:
            self.fail[ident] -= 1
        picture = self.folder / f"{ident}.png"
        Image.new("RGB", SIZE, "red" if engine == FORGE else "blue").save(picture)
        return {
            "status": "failed" if failed else "completed",
            "error": "it broke" if failed else "",
            "seconds": 10.0,
            "peaks": {"vram_peak_mib": 9000, "ram_available_min_gb": 20.0},
            "output": str(picture),
            "infotexts": ['Steps: 20, Lora hashes: "hero: abc123", Version: neo'],
            "facts": facts(pair, engine),
        }

    @property
    def jobs(self) -> list[str]:
        return [line for line in self.log if line.startswith("p")]


def quiet(_text: str) -> None:
    return None


def run_everything(plan: dict, root: Path) -> dict:
    results: dict = {}
    for part in plan["parts"]:
        results = run_mod.run_part(plan, root, FakeEngines(root), part["part"], log=quiet)
    return results


def test_one_engine_at_a_time_and_finished_jobs_are_not_repeated(tmp_path: Path) -> None:
    plan = make_plan(tmp_path)
    first = FakeEngines(tmp_path, stop_after=f"p03-{COMFY}")
    with pytest.raises(run_mod.RunStopped, match="stopped after p03"):
        run_mod.run_part(plan, tmp_path, first, 1, log=quiet)

    assert [line for line in first.log if " " in line] == [
        f"start {FORGE}",
        f"stop {FORGE}",
        f"start {COMFY}",
        f"stop {COMFY}",
    ]
    again = FakeEngines(tmp_path)
    with pytest.raises(plan_mod.PlanRefused, match="remove it"):
        run_mod.run_part(plan, tmp_path, again, 1, log=quiet)
    assert again.log == []

    (tmp_path / run_mod.STOP_FILE).unlink()
    results = run_mod.run_part(plan, tmp_path, again, 1, log=quiet)
    assert again.jobs[0] == f"p04-{COMFY}"
    assert not set(again.jobs) & set(first.jobs)
    assert len(results["rows"]) == 20
    loads = [row for row in results["rows"] if row["engine"] == FORGE and row["loads_model"]]
    assert len(loads) == 4

    idle = FakeEngines(tmp_path)
    run_mod.run_part(plan, tmp_path, idle, 1, log=quiet)
    assert idle.log == []


def test_one_failure_carries_on_and_is_tried_once_more(tmp_path: Path) -> None:
    plan = make_plan(tmp_path)
    bad = f"p02-{FORGE}"
    with pytest.raises(run_mod.RunStopped, match="tries them again"):
        run_mod.run_part(plan, tmp_path, FakeEngines(tmp_path, {bad: 9}), 1, log=quiet)

    again = FakeEngines(tmp_path, {bad: 9})
    results = run_mod.run_part(plan, tmp_path, again, 1, log=quiet)
    assert again.jobs == [bad]
    found = checks.collect(plan, results)
    (problem,) = found["pairs"][1]["problems"]
    assert problem["problem"] == "Forge failed: it broke"
    assert found["parts_finished"]["1"] and found["with_problems"] == 1


def test_two_failures_in_a_row_stop_the_run(tmp_path: Path) -> None:
    plan = make_plan(tmp_path)
    engines = FakeEngines(tmp_path, {f"p01-{FORGE}": 1, f"p02-{FORGE}": 1})
    with pytest.raises(run_mod.RunStopped, match="2 jobs in a row"):
        run_mod.run_part(plan, tmp_path, engines, 1, log=quiet)
    assert engines.jobs == [f"p01-{FORGE}", f"p02-{FORGE}"]
    assert engines.log[-1] == f"stop {FORGE}"


def test_results_of_another_plan_are_refused(tmp_path: Path) -> None:
    run_everything(make_plan(tmp_path), tmp_path)
    with pytest.raises(plan_mod.PlanRefused):
        run_mod.load_results(tmp_path, make_plan(tmp_path, [pack(1)]))


def _root_with_plan(tmp_path: Path) -> tuple[Path, dict]:
    root = tmp_path / "run"
    root.mkdir()
    plan = make_plan(root)
    (root / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    return root, plan


def test_run_needs_the_approved_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root, plan = _root_with_plan(tmp_path)
    profile = tmp_path / "forge.json"
    profile.write_text('{"endpoint": "http://127.0.0.1:7871"}', encoding="utf-8")
    monkeypatch.setattr(run_mod, "PackEngines", lambda *_args: FakeEngines(root))
    common = ["run", "--root", str(root), "--part", "1", "--forge-profile", str(profile)]
    digest = plan_mod.plan_digest(plan)

    assert cli.main([*common, "--run"]) == cli.EXIT_REFUSED
    assert cli.main([*common, "--run", "--plan-digest", "0" * 64]) == cli.EXIT_REFUSED
    assert cli.main([*common, "--plan-digest", digest]) == cli.EXIT_REFUSED
    assert digest in capsys.readouterr().err
    assert not (root / "results.json").exists()
    assert cli.main([*common, "--run", "--plan-digest", digest]) == cli.EXIT_OK


def test_dry_run_lists_the_jobs_and_minutes_and_writes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root, _plan = _root_with_plan(tmp_path)
    before = sorted(root.iterdir())

    assert cli.main(["run", "--root", str(root), "--dry"]) == cli.EXIT_OK

    text = capsys.readouterr().out
    assert "part1-forge_webui: 10 jobs to run on Forge" in text
    assert "GPU minutes" in text
    assert sorted(root.iterdir()) == before


def test_the_open_app_and_a_running_engine_refuse_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    free = {"app": False}

    class Lock:
        def acquire(self) -> bool:
            return free["app"]

        def release(self) -> None:
            return None

    def busy(_self) -> None:
        raise plan_mod.PlanRefused("an engine is already running")

    monkeypatch.setattr("src.utils.single_instance.SingleInstanceLock", Lock)
    monkeypatch.setattr(run_mod.AppEngines, "require_stopped", busy)
    plan = make_plan(tmp_path)
    engines = run_mod.PackEngines(plan, tmp_path, {"endpoint": "http://127.0.0.1:7871"})

    with pytest.raises(plan_mod.PlanRefused, match="the app is open"):
        run_mod.run_part(plan, tmp_path, engines, 1, log=quiet)
    free["app"] = True
    with pytest.raises(plan_mod.PlanRefused, match="already running"):
        run_mod.run_part(plan, tmp_path, engines, 1, log=quiet)
    assert not (tmp_path / "results.json").exists()


def test_a_plan_runs_only_in_the_folder_it_was_made_for(tmp_path: Path) -> None:
    plan = make_plan(tmp_path)
    run_mod.require_output_folder(plan, tmp_path)
    with pytest.raises(plan_mod.PlanRefused):
        run_mod.require_output_folder(plan, tmp_path / "elsewhere")


# -- the machine checks -----------------------------------------------------------------------------------------------


def test_facts_are_read_the_same_way_from_both_engines(tmp_path: Path) -> None:
    folder = tmp_path / "run1" / "manifests"
    folder.mkdir(parents=True)
    base = {"stage": "txt2img", "job_id": "j", "actual_seed": 5, "final_negative_prompt": "n"}
    config = {"steps": 20, "width": 64, "height": 96}
    comfy = {
        "assets": {"loras": [{"requested": "hero", "weight": 0.8}]},
        "embeddings": ["neg"],
    }
    (folder / "a.json").write_text(json.dumps({**base, "config": config, "comfy_sdxl": comfy}))
    (folder / "other.json").write_text(json.dumps({**base, "job_id": "k"}))
    manifests = run_mod.manifests_of(tmp_path, "j")

    found = run_mod.facts_of(manifests, {"face": ["x.png"]})

    assert len(manifests) == 1
    assert (found["seed"], found["steps"], found["size"]) == (5, 20, [64, 96])
    assert found["comfy_loras"] == [["hero", 0.8]] and found["embeddings"] == ["neg"]
    assert found["face_pass"] == {"ran": False, "masks": {"face": 1}}
    forge = {**base, "config": config, "backend_textual_inversion": {"names": ["neg"]}}
    face = {"stage": "adetailer", "adetailer_localized": {}}
    found = run_mod.facts_of([forge, face], {})
    assert found["embeddings"] == ["neg"] and found["face_pass"]["ran"]


def test_a_face_pass_that_found_nothing_is_known_from_the_job_result() -> None:
    result = {"variants": [{"stage": "adetailer", "adetailer_localized": {"mask_count": 0}}]}

    assert run_mod.facts_of([], {}, result)["face_pass"] == {"ran": True, "masks": {}}
    assert not run_mod.facts_of([], {}, {})["face_pass"]["ran"]


def test_a_job_tried_twice_is_read_from_its_last_attempt() -> None:
    first, second = ({"stage": "txt2img", "actual_seed": seed} for seed in (1, 2))
    assert run_mod.facts_of([first, second], {})["seed"] == 2


def _checked_pair(tmp_path: Path, engine: str, change: dict, features=()) -> list[str]:
    plan = make_plan(tmp_path, [pack(1, stages=("txt2img", "adetailer"))])
    plan["pairs"][0]["features"] += [list(item) for item in features]
    results = run_everything(plan, tmp_path)
    row = next(r for r in results["rows"] if r["engine"] == engine)
    row["infotexts"] = change.pop("infotexts", row["infotexts"])
    row["facts"].update(change)
    return [p["problem"] for p in checks.collect(plan, results)["pairs"][0]["problems"]]


@pytest.mark.parametrize(
    ("engine", "change", "words"),
    [
        (FORGE, {"seed": 7}, "Forge used seed 7"),
        (COMFY, {"steps": 8}, "ComfyUI used number of steps 8, not 20"),
        (FORGE, {"infotexts": ["Steps: 20"]}, "Forge did not load the LoRA hero"),
        (FORGE, {"infotexts": []}, "Forge did not say which LoRAs"),
        (COMFY, {"comfy_loras": []}, "ComfyUI did not load the LoRA hero"),
        (COMFY, {"comfy_loras": [["hero", 0.5]]}, "other LoRAs or strengths"),
        (COMFY, {"negative": ""}, "negative words did not reach ComfyUI"),
        (COMFY, {"negative": "ugly"}, "different negative words"),
        (FORGE, {"face_pass": {"ran": False, "masks": {}}}, "face pass did not run on Forge"),
    ],
)
def test_each_check_names_the_engine_and_the_problem(
    tmp_path: Path, engine: str, change: dict, words: str
) -> None:
    (problem,) = _checked_pair(tmp_path, engine, dict(change))
    assert words in problem


def test_a_clean_pair_has_no_problem_and_embeddings_are_compared(tmp_path: Path) -> None:
    assert _checked_pair(tmp_path / "clean", FORGE, {}) == []
    embedding = [("txt2img", "embedding")]
    found = _checked_pair(tmp_path / "one", FORGE, {"embeddings": ["EasyNeg"]}, embedding)
    assert found == ["ComfyUI reports no embedding, and the job has one"]


def _embedding_pair(tmp_path: Path, forge: dict, comfy: dict) -> dict:
    """The checked pair of a job with an embedding, with these facts changed on each engine."""

    plan = make_plan(tmp_path, [pack(1)])
    plan["pairs"][0]["features"].append(["txt2img", "embedding"])
    results = run_everything(plan, tmp_path)
    for row in results["rows"]:
        row["facts"].update(forge if row["engine"] == FORGE else comfy)
    return checks.collect(plan, results)["pairs"][0]


def test_a_negative_embedding_that_forge_does_not_list_is_no_fault(tmp_path: Path) -> None:
    found = _embedding_pair(
        tmp_path,
        {"negative": "blurry, EasyNeg", "embeddings": None},
        {"negative": "blurry, embedding:EasyNeg", "embeddings": ["EasyNeg"]},
    )

    assert found["problems"] == [] and found["ok"]
    assert found["notes"] == ["the negative embedding easyneg cannot be read from Forge's picture"]


def test_a_positive_embedding_forge_does_not_list_is_still_a_fault(tmp_path: Path) -> None:
    found = _embedding_pair(
        tmp_path,
        {"prompt": f"a lamp, Soft {LORA}", "negative": "blurry, EasyNeg", "embeddings": ["x"]},
        {
            "prompt": "a lamp, embedding:Soft",
            "negative": "blurry, embedding:EasyNeg",
            "embeddings": ["Soft", "x", "EasyNeg"],
        },
    )

    assert [p["problem"] for p in found["problems"]] == [
        "Forge did not use the embedding soft, and ComfyUI did"
    ]


@pytest.mark.parametrize("words", ["(Gone:1.2)", "<embedding:Gone>", "Gone"])
def test_an_embedding_that_is_not_installed_is_a_note_and_no_fault(
    tmp_path: Path, words: str
) -> None:
    found = _embedding_pair(
        tmp_path,
        {"prompt": f"a lamp, {words} {LORA}", "negative": "blurry", "embeddings": None},
        {"negative": "blurry", "embeddings": [], "missing_embeddings": ["Gone"]},
    )

    assert found["problems"] == []
    assert found["notes"] == [
        "embedding gone: not installed, left out by ComfyUI, plain words on Forge",
        "no embedding is installed: left out of the sets and the verdict",
    ]


def test_the_not_installed_names_are_read_from_the_jobs_notices() -> None:
    notice = "The embedding Gone is not installed, so its name was left out of the words."
    variant = {"image_backend_metadata": {"notices": [notice]}}

    found = run_mod.facts_of([], {}, {"variants": [variant, variant]})

    assert found["missing_embeddings"] == ["Gone"]


def test_a_pair_with_no_installed_embedding_is_left_out_of_the_verdict(tmp_path: Path) -> None:
    pair = _embedding_pair(
        tmp_path,
        {"prompt": f"a lamp, Gone {LORA}", "negative": "blurry", "embeddings": None},
        {"negative": "blurry", "embeddings": [], "missing_embeddings": ["Gone"]},
    )
    assert pair["no_embedding"] is True

    used = ["txt2img", "embedding"]
    planned = [{"id": "p1", "models": {FORGE: "m"}, "features": [used]}]
    row = verdict_mod.judge(plan_mod.RULES, (SDXL, *used), planned, {"p1": pair}, {}, frozenset())

    assert (row["planned_pairs"], row["pairs_left_out"], row["pairs_that_count"]) == (1, 1, 0)
    assert "fell out" not in row["reason"]


# -- plain words ------------------------------------------------------------------------------------------------------


def test_the_kept_prompts_are_sixteen_adults_places_and_things() -> None:
    prompts = plain.read_prompts(plain.KEPT_PROMPTS)

    assert len(prompts) == len(set(prompts)) == 16
    for text in prompts:
        ages = [int(age) for age in re.findall(r"(\d+)[- ]year[- ]old", text)]
        assert all(30 <= age <= 70 for age in ages)
        person = re.search(r"\b(man|woman|men|women|person|people|hands?)\b", text)
        assert not person or ages, text


@pytest.mark.parametrize(
    ("name", "why"),
    [
        ("BigBreastsXL_v2", True),
        ("nude-style", True),
        ("Perfect_Ass", True),
        ("glass_and_brass", False),
        ("film grain", False),
        ("detailed-hands", False),
    ],
)
def test_a_lora_for_nudity_or_a_body_part_is_told_by_its_words(name: str, why: bool) -> None:
    assert plain.for_the_body(name) is why


def test_plain_words_replace_the_packs_and_a_body_lora_leaves_the_pack_out(
    tmp_path: Path,
) -> None:
    class Sourced(MadeUpPacks):
        def compile(self, pack, row, engine, *, face_pass, words=None):
            made = super().compile(pack, row, engine, face_pass=face_pass)
            tag = "<lora:topless:1>" if pack.name == "sdxl-02" else LORA
            return made._replace(prompt=f"{words} {tag}")

    packs = [pack(n) for n in (1, 2, 3)]

    plan = plan_mod.build_plan(Sourced(packs, tmp_path), prompts=["a red kite"])

    assert plan["words"] == "plain"
    assert [entry["pack"] for entry in plan["pairs"]] == ["sdxl-01", "sdxl-03"]
    (left,) = plan["left_out"]
    assert left["pack"] == "sdxl-02" and "topless" in left["reason"]


def test_the_planner_compiles_plain_words_without_the_packs_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "src.api.webui_runtime_identity.load_backend_settings",
        lambda *_args, **_kwargs: {"image_backend_default": "automatic"},
    )
    monkeypatch.setattr(
        "src.image_backends.comfy_klein_graphs.require_klein_comfy_files", lambda profile: None
    )
    folder = tmp_path / "packs"
    folder.mkdir()
    model = "flux-2-klein-4b-fp8.safetensors"
    preset = {"txt2img": {"model": model, "width": 1024, "height": 1024}}
    write_pack(folder, "lanterns", [{"text": "a paper lantern on a lake"}], preset)
    manager = ConfigManager(
        presets_dir=tmp_path / "presets",
        packs_dir=folder,
        global_prompt_dir=tmp_path / "words",
        settings_dir=tmp_path / "settings",
    )
    source = plan_mod.LivePacks(tmp_path / "output", manager)

    plan = plan_mod.build_plan(source, prompts=["a red kite over a hill"])

    (entry,) = plan["pairs"]
    for record in entry["records"].values():
        text = json.dumps(record)
        assert "a red kite over a hill" in text and "lantern on a lake" not in text


def test_a_plain_plan_holds_no_saved_global_word_and_no_face_pass_word(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "src.api.webui_runtime_identity.load_backend_settings",
        lambda *_args, **_kwargs: {"image_backend_default": "automatic"},
    )
    monkeypatch.setattr("src.pipeline.image_engine_choice._comfy_refusal", lambda _job: None)
    sdxl = CompatibilityProfile(CompatibilityStatus.RESOLVED, ModelFamily.SDXL, ())
    monkeypatch.setattr(
        "src.image_backends.model_policy_lookup.RegistryFamilyLookup.__call__",
        lambda _self, _name: sdxl,
    )
    folder = tmp_path / "packs"
    folder.mkdir()
    preset = {
        "txt2img": {"model": "made_up_sdxl_xl.safetensors", "width": 1024, "height": 1024},
        "adetailer": {
            "adetailer_prompt": "saved face words",
            "adetailer_negative_prompt": "saved face dislikes",
            "ad_prompt": "older face words",
        },
        "pipeline": {"txt2img_enabled": True, "adetailer_enabled": True},
    }
    write_pack(folder, "lanterns", [{"text": "a paper lantern on a lake"}], preset)
    manager = ConfigManager(
        presets_dir=tmp_path / "presets",
        packs_dir=folder,
        global_prompt_dir=tmp_path / "words",
        settings_dir=tmp_path / "settings",
    )
    manager.save_global_positive_state("saved liked words", True)
    manager.save_global_negative_state("saved disliked words", True)
    source = plan_mod.LivePacks(tmp_path / "output", manager)

    plan = plan_mod.build_plan(source, prompts=["a red kite over a hill"])

    (entry,) = plan["pairs"]
    text = json.dumps(entry)
    assert "a red kite over a hill" in text
    for words in ("saved face", "older face", "saved liked", "saved disliked"):
        assert words not in text
    assert set(entry["negative"].values()) == {plain.NEGATIVE}


def test_a_plain_plan_that_still_holds_a_saved_word_is_not_frozen(tmp_path: Path) -> None:
    class Leaking(MadeUpPacks):
        def compile(self, pack, row, engine, *, face_pass, words=None):
            made = super().compile(pack, row, engine, face_pass=face_pass)
            record = {**made.record, "config": {"adetailer_prompt": "Saved  Face Words, x"}}
            return made._replace(prompt=words, record=record)

        def held_words(self, pack):
            return ["saved face words"]

    with pytest.raises(plan_mod.PlanRefused, match="saved face words"):
        plan_mod.build_plan(Leaking([pack(1)], tmp_path), prompts=["a red kite"])


def test_a_pack_whose_lora_is_not_on_this_pc_is_left_out(tmp_path: Path) -> None:
    class Sourced(MadeUpPacks):
        def compile(self, pack, row, engine, *, face_pass):
            made = super().compile(pack, row, engine, face_pass=face_pass)
            tag = "<lora:gone:1>" if pack.name == "sdxl-02" else LORA
            return made._replace(prompt=f"a lamp {tag}")

        def lora_missing(self, name):
            return name == "gone"

    plan = plan_mod.build_plan(Sourced([pack(n) for n in (1, 2)], tmp_path))

    assert [entry["pack"] for entry in plan["pairs"]] == ["sdxl-01"]
    assert plan["left_out"] == [{"pack": "sdxl-02", "reason": "Its LoRA gone is not on this PC."}]


def test_a_missing_model_file_and_a_lora_named_as_model_are_said_as_such(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models = tmp_path / "models"
    for name in ("checkpoints/real.safetensors", "loras/look.safetensors"):
        (models / name).parent.mkdir(parents=True, exist_ok=True)
        (models / name).write_bytes(b"x")

    class Roots:
        def supported_roots(self):
            return (
                (AssetKind.CHECKPOINT, models / "checkpoints"),
                (AssetKind.LORA, models / "loras"),
            )

    folder = tmp_path / "packs"
    folder.mkdir()
    for name, model in (("gone", "nowhere.safetensors"), ("wrong", "look.safetensors")):
        write_pack(folder, name, [{"text": "a lamp"}], {"txt2img": {"model": model}})
    manager = ConfigManager(
        presets_dir=tmp_path / "presets",
        packs_dir=folder,
        global_prompt_dir=tmp_path / "words",
        settings_dir=tmp_path / "settings",
    )
    monkeypatch.setattr(
        "src.image_backends.model_policy_lookup.RegistryFamilyLookup.__call__",
        lambda _self, _name: None,
    )
    source = plan_mod.LivePacks(tmp_path / "output", manager, registry=Roots())

    with pytest.raises(plan_mod.PlanRefused):
        plan_mod.build_plan(source, log=(said := []).append)

    assert said == [
        "gone: Its model file nowhere.safetensors is not on this PC.",
        "wrong: Its model look.safetensors is a LoRA file, not a checkpoint.",
    ]


def test_words_are_compared_without_what_the_engines_spell_differently() -> None:
    forge = "a Lamp, <lora:hero:0.8>, <embedding:EasyNeg>, (soft light:1.2)"
    comfy = "a lamp, embedding:EasyNeg, (soft light:1.2)"
    assert checks.plain_words(forge) == checks.plain_words(comfy)
    assert checks.plain_words(forge) != checks.plain_words("a lamp")


# -- the blind sets ---------------------------------------------------------------------------------------------------


def test_sets_hold_at_most_twelve_pairs() -> None:
    assert sitting.set_sizes(27) == [9, 9, 9]
    assert sitting.set_sizes(13) == [7, 6]
    assert sitting.set_sizes(12) == [12]
    assert sitting.set_sizes(0) == []


def _build(plan: dict, root: Path, part: int = 1) -> tuple[Path, Path, dict]:
    results = run_mod.load_results(root, plan)
    folder, key_file = root / "sittings" / f"part{part}", root / "keys" / f"key-part{part}.json"
    made = sitting.build_sets(plan, results, checks.collect(plan, results), part, folder, key_file)
    return folder, key_file, made


def test_blind_sets_mix_the_sides_and_keep_the_key_apart(tmp_path: Path) -> None:
    plan = make_plan(tmp_path, [pack(n) for n in range(20)])
    run_everything(plan, tmp_path)

    folder, key_file, made = _build(plan, tmp_path)

    assert made["pairs"] == 20 and len(made["sets"]) == 2
    key = json.loads(key_file.read_text(encoding="utf-8"))["key"]
    left = [item["engines"]["A"] for items in key.values() for item in items.values()]
    assert left.count(FORGE) == left.count(COMFY) == 10
    for number, path in enumerate(made["sets"], start=1):
        text = Path(path).read_text(encoding="utf-8")
        spec = json.loads(text)
        validate_spec(spec)
        assert len(spec["items"]) == 10
        shown = json.dumps({**spec, "root": ""}).lower()
        assert not any(word in shown for word in ("forge", "webui", "sdxl-", "p01"))
        for item_id, item in key[spec["task_id"]].items():
            with Image.open(folder / f"set{number}" / "clips" / f"{item_id}A.png") as image:
                red = image.getpixel((0, 0)) == (255, 0, 0)
                assert not image.info
            assert red == (item["engines"]["A"] == FORGE)
    with pytest.raises(SittingRefused, match="never rebuilt"):
        _build(plan, tmp_path)


def test_a_pair_with_a_problem_is_not_shown_and_an_unfinished_part_has_no_set(
    tmp_path: Path,
) -> None:
    plan = make_plan(tmp_path)
    with pytest.raises(SittingRefused, match="has not finished"):
        _build(plan, tmp_path)
    results = run_everything(plan, tmp_path)
    results["rows"][0]["facts"]["seed"] = 1
    (tmp_path / "results.json").write_text(json.dumps(results), encoding="utf-8")

    _folder, key_file, made = _build(plan, tmp_path)

    assert made["pairs"] == 9
    shown = json.loads(key_file.read_text(encoding="utf-8"))["key"].values()
    assert results["rows"][0]["pair"] not in {i["pair"] for items in shown for i in items.values()}


def test_sets_from_a_chosen_number_of_pairs_are_judged_on_those(tmp_path: Path) -> None:
    packs = [pack(n) for n in range(19)] + [pack(19, stages=("txt2img", "adetailer"))]
    plan = make_plan(tmp_path, packs)
    results = run_everything(plan, tmp_path)
    folder, key_file = tmp_path / "sittings", tmp_path / "keys" / "key.json"
    checked = checks.collect(plan, results)

    made = sitting.build_sets(plan, results, checked, 1, folder, key_file, 12)

    assert made["pairs"] == 12
    spec = json.loads(Path(made["sets"][0]).read_text(encoding="utf-8"))
    assert {item["context"] for item in spec["items"]} == {"a lamp"}
    saved = json.loads(key_file.read_text(encoding="utf-8"))
    chosen = [item["pair"] for items in saved["key"].values() for item in items.values()]
    (face,) = [e["id"] for e in plan["pairs"] if ["adetailer", "base"] in e["features"]]
    assert (
        face in chosen
        and len({e["models"][FORGE] for e in plan["pairs"] if e["id"] in chosen}) == 4
    )
    assert sitting.choose(plan["pairs"], 12) == sitting.choose(plan["pairs"][::-1], 12)
    assert len(sitting.not_chosen(key_file)) == 8

    _answer(folder, key_file, lambda _pair, _engines: ("same", "none"))
    answers = sitting.read_answers(plan, folder, key_file)
    found = verdict_mod.verdict(plan, checked, answers, frozenset(sitting.not_chosen(key_file)))

    assert (found["pairs_rated"], found["pairs_not_chosen"]) == (12, 8)
    assert _states(found)[(SDXL, "txt2img", "base")] == verdict_mod.ENOUGH
    assert verdict_mod.in_words(found)[0].startswith("12 pairs were rated; 8 good pairs")


# -- the verdict ------------------------------------------------------------------------------------------------------


def _answer(folder: Path, key_file: Path, choose) -> None:
    """``choose(pair, engines) -> (better, broken)``."""

    key = json.loads(key_file.read_text(encoding="utf-8"))["key"]
    for number, (task_id, items) in enumerate(key.items(), start=1):
        answers = []
        for item_id, item in items.items():
            better, broken = choose(item["pair"], item["engines"])
            answers.append({"item_id": item_id, "values": {"better": better, "broken": broken}})
        path = folder / f"set{number}" / "answers" / f"{task_id}.json"
        path.parent.mkdir()
        path.write_text(json.dumps({"answers": answers}), encoding="utf-8")


def _verdict(tmp_path: Path, choose, packs: list[Pack] | None = None) -> dict:
    plan = make_plan(tmp_path, packs or [pack(n) for n in range(10)])
    results = run_everything(plan, tmp_path)
    folder, key_file, _made = _build(plan, tmp_path)
    if choose:
        _answer(folder, key_file, choose)
    answers = sitting.read_answers(plan, folder, key_file)
    return verdict_mod.verdict(plan, checks.collect(plan, results), answers)


def _side(engines: dict, engine: str) -> str:
    return next(side for side, name in engines.items() if name == engine)


def _states(found: dict) -> dict:
    return {(r["family"], r["stage"], r["feature"]): r["verdict"] for r in found["rows"]}


def test_equal_pictures_are_enough_evidence_for_every_feature(tmp_path: Path) -> None:
    found = _verdict(tmp_path, lambda _pair, _engines: ("same", "none"))

    assert _states(found) == {
        (SDXL, "txt2img", feature): "enough" for feature in ("base", "lora", "negative_prompt")
    }
    assert found["packs_covered_by_the_enough_rows"] == 10
    assert "No row was added" in verdict_mod.in_words(found)[-1]


def test_forge_better_or_comfy_broken_is_not_enough(tmp_path: Path) -> None:
    better = _verdict(tmp_path / "a", lambda _pair, engines: (_side(engines, FORGE), "none"))
    assert set(_states(better).values()) == {"not enough"}
    assert "Forge has 10 of 10 points" in better["rows"][0]["reason"]

    def two_broken(pair, engines):
        return "same", _side(engines, COMFY) if pair in ("p01", "p02") else "none"

    broken = _verdict(tmp_path / "b", two_broken)
    assert set(_states(broken).values()) == {"not enough"}
    assert "ComfyUI broke 2 pictures and Forge 0" in broken["rows"][0]["reason"]


def test_unanswered_is_open_and_few_pairs_are_not_enough(tmp_path: Path) -> None:
    assert set(_states(_verdict(tmp_path / "a", None)).values()) == {"open"}

    faces = [pack(n, stages=("txt2img", "adetailer") if n < 3 else ("txt2img",)) for n in range(10)]
    found = _verdict(tmp_path / "b", lambda _pair, _engines: ("same", "none"), faces)
    states = _states(found)
    assert states[(SDXL, "txt2img", "base")] == "enough"
    assert states[(SDXL, "adetailer", "face_pass")] == "not enough"
    assert found["packs_covered_by_the_enough_rows"] == 7


def test_a_face_pass_that_found_nothing_does_not_count_for_the_face_pass(tmp_path: Path) -> None:
    faces = [pack(n, stages=("txt2img", "adetailer")) for n in range(10)]
    plan = make_plan(tmp_path, faces)
    results = run_everything(plan, tmp_path)
    for row in results["rows"]:
        if row["pair"] in ("p01", "p02", "p03") and row["engine"] == COMFY:
            row["facts"]["face_pass"]["masks"] = {}

    found = verdict_mod.verdict(plan, checks.collect(plan, results), [])

    counts = {(r["stage"], r["feature"]): r["pairs_that_count"] for r in found["rows"]}
    assert counts[("txt2img", "base")] == 10
    assert counts[("adetailer", "face_pass")] == 7
