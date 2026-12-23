"""ADS-1: the ADetailer fix-strength pilot harness (``tools/qualification/adetailer_study``).

Fakes only: synthetic pictures, a fake companion response and a fake WebUI transport. Jobs still travel
``NJR -> JobService -> SQLite -> PipelineRunner.run_njr -> executor``; nothing contacts a runtime or a GPU.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.api.forge_client import ForgeWebUIClient
from src.controller.job_service import JobService
from src.controller.pipeline_controller import PipelineController
from src.pipeline.adetailer_localized import LOCALIZED_ONLY, SCHEMA, encode_png, pixel_sha256
from src.pipeline.pipeline_runner import PipelineRunner
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.queue.single_node_runner import SingleNodeJobRunner
from src.state.workspace_paths import workspace_paths
from src.utils import StructuredLogger
from src.video.video_eval_rating_task import apply_answers, load_rating_specs
from tests.helpers.fake_webui_transport import FakeResponse, FakeWebUITransport
from tests.tools.test_img_forge_100_acceptance_driver import (
    canonical_context,  # noqa: F401  (fixture)
)
from tools.qualification.adetailer_study import __main__ as cli
from tools.qualification.adetailer_study import analysis, jobs, run, selection, sittings
from tools.qualification.adetailer_study.study import (
    FACE_PASS,
    STAGE_A_DENOISE,
    Study,
    init_study,
    sha256_text,
)

pytestmark = pytest.mark.tool_nightly

CHECKPOINT = "sdxl.safetensors"
SIZE = (96, 96)


@pytest.fixture(autouse=True)
def _forge_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "src.image_backends.image_backend_types.configured_image_backend_id", lambda: "forge_webui"
    )


def _picture(path: Path, shade: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", SIZE, (shade, 90, 120))
    image.putpixel((shade % SIZE[0], 0), (255, 255, 255))
    image.save(path)
    return path


def _study(tmp_path: Path, count: int) -> Study:
    study = init_study(tmp_path / "study", checkpoint=CHECKPOINT)
    for index in range(count):
        study.add_source(
            _picture(tmp_path / "in" / f"{index}.png", 10 + index),
            origin="base",
            prompt=f"a person in a park, number {index}, detailed eyes",
            negative="blurry",
            source_stage="txt2img",
        )
    return study


def _answer(folder: Path, values_for: Any) -> list[str]:
    """Answer every registered, unanswered sitting through the real ``answer_file`` adapter."""

    done = []
    for _path, spec, error in load_rating_specs(folder):
        assert spec is not None, error
        if spec.result_path("path").exists():
            continue
        answers = [
            {
                "item_id": item_id,
                "clip_id": clip_id,
                "values": values_for(spec.task_id, item_id),
                "notes": "",
            }
            for item_id, clip_id in spec.units()
        ]
        apply_answers(spec, answers)
        done.append(spec.task_id)
    return done


def _classify(study: Study, folder: Path, faces: dict[str, str]) -> None:
    assert sittings.register_classification(study, folder)

    def values(task_id: str, item_id: str) -> dict[str, str]:
        source_id = sittings.keys(study, sittings.CLASSIFY)[task_id]["items"][item_id]["source_id"]
        return {"face": faces[source_id], "hands": "not_visible"}

    _answer(folder, values)


def _leaf_changes(first: Any, second: Any) -> set[str]:
    one, two = jobs._leaves(jobs._intent(first)), jobs._leaves(jobs._intent(second))
    return {key[-1] for key in one.keys() | two.keys() if one.get(key) != two.get(key)}


# ------------------------------------------------------------------------------------------------------------ arms


def test_arms_of_a_source_differ_only_in_the_varied_value(tmp_path: Path) -> None:
    study = _study(tmp_path, 1)
    source = study.sources[0]
    seed = source["seed"]
    arms = [jobs.Arm(source["source_id"], "a", denoise, 28, seed) for denoise in STAGE_A_DENOISE]
    arms += [jobs.Arm(source["source_id"], "b", 0.35, steps, seed) for steps in (20, 40)]
    arms += [jobs.Arm(source["source_id"], "a", 0.35, 28, seed + 1, "seed2")]
    records = [jobs.compile_arm(study, source, arm, tmp_path / "out") for arm in arms]

    jobs.verify_arms(list(zip(arms, records, strict=True)))

    denoise = {"denoising_strength", "adetailer_denoise"}
    for record in records[1:4]:
        assert _leaf_changes(records[0], record) == denoise
    for record in records[4:6]:
        assert _leaf_changes(records[1], record) == {"steps", "adetailer_steps"}
    assert _leaf_changes(records[1], records[6]) == {"seed"}
    assert {jobs.requested_seed(record) for record in records[:6]} == {seed}
    for record in records:
        stage = record.stage_chain[0].to_dict()
        merged = {**stage, **stage["extra"]}
        assert [item.stage_type for item in record.stage_chain] == ["adetailer"]
        assert merged["adetailer_execution_mode"] == LOCALIZED_ONLY
        assert {key: merged[key] for key in FACE_PASS} == FACE_PASS  # same face-only mask settings
        assert record.base_model == CHECKPOINT


def test_a_record_that_differs_elsewhere_or_is_not_localized_is_refused(tmp_path: Path) -> None:
    study = _study(tmp_path, 1)
    source = study.sources[0]
    first = jobs.Arm(source["source_id"], "a", 0.2, 28, source["seed"])
    second = jobs.Arm(source["source_id"], "a", 0.5, 28, source["seed"])
    record = jobs.compile_arm(study, source, first, tmp_path / "out")
    other = jobs.compile_arm(study, source, second, tmp_path / "out")

    changed = replace(other, workload=replace(other.workload, positive_prompt="something else"))
    with pytest.raises(ValueError, match="differs from"):
        jobs.verify_arms([(first, record), (second, changed)])

    stage = other.stage_chain[0]
    extra = {k: v for k, v in stage.to_dict()["extra"].items() if k != "adetailer_execution_mode"}
    with pytest.raises(ValueError, match="localized_only"):
        jobs.verify_arms([(second, replace(other, stages=(replace(stage, extra=extra),)))])
    with pytest.raises(ValueError, match="seed"):
        jobs.verify_arms([(replace(second, seed=second.seed + 1), other)])


def test_base_set_is_fixed_seed_txt2img_with_adetailer_off(tmp_path: Path) -> None:
    study = init_study(tmp_path / "study", checkpoint=CHECKPOINT)
    first = jobs.compile_base(study, 1, tmp_path / "out")
    again = jobs.compile_base(study, 1, tmp_path / "out")

    assert len(first) == 80 and len({record.job_id for record in first}) == 80
    assert all([s.stage_type for s in r.stage_chain if s.enabled] == ["txt2img"] for r in first)
    assert {record.seed for record in first} == {1101, 1102, 1103, 1104}
    assert jobs.plan_digest(first) == jobs.plan_digest(again)
    assert not {e["seed"] for e in jobs.base_entries(1)} & {e["seed"] for e in jobs.base_entries(2)}


def test_a_study_keeps_its_settings(tmp_path: Path) -> None:
    init_study(tmp_path / "study", checkpoint=CHECKPOINT)
    init_study(tmp_path / "study", checkpoint=CHECKPOINT)
    with pytest.raises(ValueError):
        init_study(tmp_path / "study", checkpoint="other.safetensors")


# ------------------------------------------------------------------------------------------------------- selection


def test_owner_pictures_are_selected_by_metadata_and_the_records_file_is_untouched(
    tmp_path: Path,
) -> None:
    study = init_study(tmp_path / "study", checkpoint=CHECKPOINT)
    pictures = {
        name: _picture(tmp_path / "lib" / f"{name}.png", 30 + i)
        for i, name in enumerate(
            (
                "by_reason",
                "by_tag",
                "other_model",
                "other_flaw",
                "cleared",
                "base_of_fixed",
                "fixed",
            )
        )
    }

    def row(
        name: str, *, model: str = CHECKPOINT, state: str = "needs_rework", **metadata: Any
    ) -> str:
        digest = hashlib.sha256(pictures[name].read_bytes()).hexdigest()
        return json.dumps(
            {
                "primary_model": model,
                "metadata": {
                    "record_kind": "review_disposition",
                    "review_disposition": state,
                    "artifact_sha256": digest,
                    "image_path": str(pictures[name]),
                    **metadata,
                },
            }
        )

    records = tmp_path / "learning_records.jsonl"
    records.write_text(
        "\n".join(
            [
                row("by_reason", review_reasons=["eyes"]),
                row("by_tag", review_tags=["hands"]),
                row("other_model", model="another.safetensors", review_tags=["face"]),
                row("other_flaw", review_reasons=["composition"]),
                row("cleared", review_tags=["face"]),
                row("cleared", state="cleared", review_tags=["face"]),
                row("fixed", review_tags=["face"]),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    before = records.read_bytes()

    def read(path: Path) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "stage": "txt2img",
            "generation": {
                "positive_prompt": f"a person, {path.stem}",
                "negative_prompt": "blurry",
            },
            "stage_manifest": {"stage": "txt2img", "final_prompt": f"a person, {path.stem}"},
        }
        if path.stem == "fixed":
            payload["stage"] = payload["stage_manifest"]["stage"] = "adetailer"
            payload["artifact"] = {"input_image_path": str(pictures["base_of_fixed"])}
        return payload

    found = selection.tagged_pictures(records)
    assert sorted(Path(item.path).stem for item in found) == [
        "by_reason",
        "by_tag",
        "fixed",
        "other_model",
    ]
    assert selection.select_owner_pictures(study, records, read=read, dry=True)["eligible"] == 3
    assert study.sources == []

    counts = selection.select_owner_pictures(study, records, read=read)

    assert counts["added"] == 3 and counts["other_checkpoint"] == 1
    assert {s["origin"] for s in study.sources} == {"owner"}
    kept = {s["sha256"] for s in study.sources}
    # the picture before ADetailer is used where the job kept it
    assert hashlib.sha256(pictures["base_of_fixed"].read_bytes()).hexdigest() in kept
    assert hashlib.sha256(pictures["fixed"].read_bytes()).hexdigest() not in kept
    assert records.read_bytes() == before


def test_base_pictures_come_back_from_the_canonical_path_as_sources(
    tmp_path: Path,
    canonical_context: Any,  # noqa: F811
) -> None:
    study = init_study(tmp_path / "study", checkpoint=CHECKPOINT)
    _phase, records, described, _extra = cli.build_phase(study, "base", 1)
    transport = FakeWebUITransport(flavor="forge", checkpoint=CHECKPOINT)

    def refused(_state: Path, _output: Path) -> Any:
        raise RuntimeError("preflight")

    with pytest.raises(
        RuntimeError, match="preflight"
    ):  # nothing was submitted, so the phase can still run
        run.run_phase(study, "base-1", records[:2], described[:2], stack_factory=refused)

    rows = run.run_phase(
        study,
        "base-1",
        records[:2],
        described[:2],
        stack_factory=_stack_factory(transport),
        timeout_seconds=60.0,
    )

    assert [row["status"] for row in rows] == ["completed", "completed"]
    assert [body["seed"] for body in transport.payloads["/sdapi/v1/txt2img"]] == [1101, 1101]
    assert all(
        "ADetailer" not in (body.get("alwayson_scripts") or {})
        for body in transport.payloads["/sdapi/v1/txt2img"]
    )
    assert all(Path(row["path"]).is_file() for row in rows)
    assert cli.add_base_sources(study, "base-1", rows) >= 1
    assert (
        study.sources[0]["origin"] == "base"
        and study.sources[0]["prompt"] == described[0]["prompt"]
    )


# ------------------------------------------------------------------------------------------- rules and plan gating


def test_verdict_buckets_and_the_best_strength_rule() -> None:
    assert (
        analysis.verdict("fixed", "yes") == analysis.verdict("fixed", "slightly") == analysis.GOOD
    )
    assert (
        analysis.verdict("partly", "yes")
        == analysis.verdict("not_fixed", "yes")
        == analysis.TOO_WEAK
    )
    assert (
        analysis.verdict("worse", "yes") == analysis.verdict("fixed", "no") == analysis.DESTRUCTIVE
    )
    assert analysis.verdict("partly", "slightly") == analysis.UNCLEAR

    def cell(good: int, destructive: int, n: int = 8) -> dict[str, int]:
        return {"n": n, analysis.GOOD: good, analysis.DESTRUCTIVE: destructive}

    assert analysis.acceptable(cell(5, 1)) and not analysis.acceptable(cell(4, 0))
    assert not analysis.acceptable(cell(8, 2)) and not analysis.acceptable(cell(0, 0, 0))
    # the weakest acceptable strength within one picture of the best one
    assert analysis.best_denoise({0.2: cell(5, 0), 0.35: cell(6, 0), 0.5: cell(7, 1)}) == (
        0.35,
        True,
    )
    assert analysis.best_denoise({0.2: cell(1, 0), 0.35: cell(3, 2), 0.5: cell(3, 1)}) == (
        0.5,
        False,
    )
    assert analysis.best_denoise({0.2: cell(0, 0)}) == (None, False)


def test_gpu_commands_start_nothing_without_the_matching_digest(
    tmp_path: Path, capsys: Any
) -> None:
    root = tmp_path / "study"
    assert cli.main(["init", "--root", str(root), "--checkpoint", CHECKPOINT]) == 0
    capsys.readouterr()

    def never(*_a: Any) -> list[Any]:
        raise AssertionError("nothing may run")

    assert cli.main(["base", "--root", str(root), "--batch", "1"], executor=never) == 0
    dry = json.loads(capsys.readouterr().out)
    assert dry["dry"] is True and dry["jobs"] == 80
    assert (
        cli.main(["base", "--root", str(root), "--approved-plan-sha256", "0" * 64], executor=never)
        == 1
    )
    assert cli.main(["stage-a", "--root", str(root)], executor=never) == 1  # nothing classified yet

    def fake(
        study: Study, phase: str, records: list[Any], described: list[dict], _extra: dict
    ) -> list[dict]:
        picture = _picture(tmp_path / "made.png", 77)
        return [{**described[0], "status": "completed", "path": str(picture)}]

    approved = ["base", "--root", str(root), "--approved-plan-sha256", dry["plan_sha256"]]
    assert cli.main(approved, executor=fake) == 0
    added = Study(root).sources
    assert len(added) == 1 and added[0]["origin"] == "base" and added[0]["prompt"]


def test_a_run_is_refused_before_any_job_without_the_companion_or_checkpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.utils import managed_forge_runtime as managed

    install = tmp_path / "neo"
    monkeypatch.setattr(managed, "managed_install_dir", lambda *_a, **_k: install)
    stack = SimpleNamespace(
        client=SimpleNamespace(get_models=lambda: [{"title": "SDXL.safetensors [abc123]"}])
    )

    with pytest.raises(RuntimeError, match="not installed"):
        cli._preflight(stack, CHECKPOINT)
    (install / "data" / "extensions" / "stablenew-adetailer-local").mkdir(parents=True)
    cli._preflight(stack, CHECKPOINT)
    with pytest.raises(RuntimeError, match="not listed"):
        cli._preflight(stack, "another.safetensors")


# ---------------------------------------------------------------------------------------- the whole pilot, faked


def _decoded(value: str) -> Image.Image:
    return Image.open(io.BytesIO(base64.b64decode(value.split(",", 1)[-1]))).convert("RGB")


class _Companion(FakeWebUITransport):
    """The localized-ADetailer endpoint. The refined colour follows strength, steps and seed, except where a test
    asks for no detection or for two strengths to give the same pixels."""

    def __init__(self, *, no_face: str, merged: str) -> None:
        super().__init__(flavor="forge", checkpoint=CHECKPOINT)
        self.no_face, self.merged = no_face, merged
        self.localized: list[dict[str, Any]] = []

    def _post(self, path: str, body: Any) -> FakeResponse:
        if path != "/stablenew/v1/adetailer/localized":
            return super()._post(path, body)
        self.localized.append(body)
        source = _decoded(body["image"])
        identity = pixel_sha256(source)
        args = body["passes"][0]["args"]
        strength = float(args["ad_denoising_strength"])
        if identity == self.merged:
            strength = min(strength, 0.5)
        steps = int(args.get("ad_steps") or body["steps"])
        boxes = [] if identity == self.no_face else [(32, 32, 63, 63)]
        masks = []
        for box in boxes:
            mask = Image.new("L", source.size, 0)
            mask.paste(255, (box[0], box[1], box[2] + 1, box[3] + 1))
            masks.append(encode_png(mask))
        colour = (round(strength * 200), steps * 3 % 256, int(body["seed"]) % 251)
        return FakeResponse(
            {
                "schema": SCHEMA,
                "companion_version": "1.0.0",
                "adetailer_version": "26.2.0",
                "source": {"width": source.width, "height": source.height, "sha256": identity},
                "sampled": bool(masks),
                "image": encode_png(Image.new("RGB", source.size, colour)) if masks else None,
                "passes": [
                    {
                        "label": body["passes"][0]["label"],
                        "model": args["ad_model"],
                        "mask_count": len(masks),
                        "masks": masks,
                    }
                ],
            }
        )


def _stack_factory(transport: FakeWebUITransport) -> Any:
    def build(state_dir: Path, output_dir: Path) -> Any:
        client = ForgeWebUIClient(base_url="http://127.0.0.1:7861", options_write_enabled=True)
        client._session.request = transport  # type: ignore[method-assign]
        client._options_min_interval_seconds = 0.0
        state_dir.mkdir(parents=True, exist_ok=True)
        repository = JobRepository(state_dir / "jobs.sqlite3")
        queue = JobQueue(repository=repository)
        worker = SingleNodeJobRunner(queue, run_callable=None, poll_interval=0.01)
        service = JobService(queue, runner=worker, history_store=repository)
        runner = PipelineRunner(
            api_client=client, structured_logger=StructuredLogger(), runs_base_dir=str(output_dir)
        )
        worker.run_callable = PipelineController(
            pipeline_runner=runner, job_service=service
        )._run_job
        service.auto_run_enabled = True
        return SimpleNamespace(service=service, repository=repository, client=client)

    return build


def _learning_state() -> tuple[bool, bytes]:
    path = workspace_paths.learning_records(create_parent=False)
    return path.is_file(), path.read_bytes() if path.is_file() else b""


def _operator(root: Path, transport: _Companion, capsys: Any) -> tuple[Any, Any]:
    """``(command, gpu)``: the CLI with its GPU phases run by the real queue against ``transport``."""

    def execute(
        study_: Study, phase: str, records: list[Any], described: list[dict], extra: dict
    ) -> list[dict]:
        return run.run_phase(
            study_,
            phase,
            records,
            described,
            stack_factory=_stack_factory(transport),
            extra_plan=extra,
            timeout_seconds=60.0,
        )

    def command(*args: str) -> Any:
        capsys.readouterr()
        code = cli.main([*args, "--root", str(root)], executor=execute)
        captured = capsys.readouterr()
        assert code == 0, captured.err
        return captured.out

    def gpu(name: str) -> None:
        digest = json.loads(command(name).splitlines()[-1])["plan_sha256"]
        assert not transport.localized or name != "stage-a"  # the dry run reached no backend
        command(name, "--approved-plan-sha256", digest)

    return command, gpu


def test_pilot_runs_on_the_canonical_path_and_counts_the_fixed_answers(
    tmp_path: Path,
    canonical_context: Any,  # noqa: F811
    capsys: Any,
) -> None:
    study = _study(tmp_path, 6)
    root, folder = study.root, tmp_path / "ratings"
    # Source ids come from file bytes, which differ between PNG encoders, and the harness picks sources in the order
    # of a digest of the id. Roles are dealt in that order, so the same role gets the same arms on every machine: the
    # source with no detection is the third major face: not repeated, and not one the seed check compares.
    sources = {source["source_id"]: source for source in study.sources}
    ids = sorted(sources, key=sha256_text)
    faces = dict(zip(ids, ["minor", "minor", "major", "major", "major", "fine"], strict=True))
    shades = {s: pixel_sha256(Image.open(study.source_path(sources[s]))) for s in ids}
    transport = _Companion(no_face=shades[ids[4]], merged=shades[ids[0]])
    learning_before = _learning_state()

    command, gpu = _operator(root, transport, capsys)

    _classify(study, folder, faces)
    gpu("stage-a")

    # 5 sources with a face problem x 4 strengths, plus 5 second-seed and 2 repeated arms; all on the localized route
    results = analysis.results(study, "a")
    assert len(results) == 27 and {r["status"] for r in results} == {"completed"}
    assert len(transport.localized) == 27
    assert (
        "/sdapi/v1/img2img" not in transport.paths()
        and "/sdapi/v1/txt2img" not in transport.paths()
    )
    assert ids[5] not in {r["source_id"] for r in results}
    assert ids[4] not in {r["source_id"] for r in results if r["role"] == "repeat"}

    # every arm keeps its own published file: nothing was overwritten by another arm of the same source and seed
    written = [r for r in results if r["pixel_sha256"]]
    assert len({r["path"] for r in written}) == len(written)
    for result in written:
        with Image.open(result["path"]) as published:
            assert pixel_sha256(published) == result["pixel_sha256"]

    # what the backend was actually sent: per source, the same pass settings and only the arm's strength and seed
    for source_id in ids[:5]:
        calls = [b for b in transport.localized if b["source"]["sha256"] == shades[source_id]]
        arms = [r for r in results if r["source_id"] == source_id]
        assert sorted(
            (b["passes"][0]["args"]["ad_denoising_strength"], b["seed"]) for b in calls
        ) == sorted((r["denoise"], r["seed"]) for r in arms)
        held = {
            json.dumps(
                {k: v for k, v in b["passes"][0]["args"].items() if k != "ad_denoising_strength"},
                sort_keys=True,
            )
            for b in calls
        }
        assert len(held) == 1 and len(calls[0]["passes"]) == 1
    sent = transport.localized[0]["passes"][0]["args"]
    assert (
        sent["ad_model"],
        sent["ad_confidence"],
        sent["ad_dilate_erode"],
        sent["ad_mask_blur"],
    ) == ("face_yolov8n.pt", 0.3, 4, 4)
    assert (
        sent["ad_inpaint_only_masked"],
        sent["ad_inpaint_only_masked_padding"],
        sent["ad_steps"],
    ) == (True, 32, 28)
    assert sent["ad_use_steps"] is True and sent["ad_use_inpaint_width_height"] is False
    assert (
        sent["ad_mask_min_ratio"] == 0.0
    )  # a face under 1% of a full-body picture is still refined

    command("verdicts", "--stage", "a", "--rating-folder", str(folder))
    keys = sittings.keys(study, sittings.VERDICT, "a")
    shown = [key for sitting in keys.values() for key in sitting["items"].values()]
    judged_sources = {key["source_id"] for key in shown}
    assert ids[4] not in judged_sources  # no detection: reported, not shown
    # the merged source has 3 distinct pictures over 4 strengths (and its second-seed picture where it has one)
    merged_pixels = {
        r["pixel_sha256"] for r in results if r["source_id"] == ids[0] and r["role"] == "grid"
    }
    assert len(merged_pixels) == 3
    distinct = {
        (r["source_id"], r["pixel_sha256"])
        for r in results
        if r["role"] != "repeat" and r["source_id"] != ids[4]
    }
    assert sorted((k["source_id"], k["pixel_sha256"]) for k in shown) == sorted(distinct)

    # nothing a phone is sent names a strength, a step count, a checkpoint or a place on this PC
    for _path, spec, _error in load_rating_specs(folder):
        assert spec is not None
        published = json.dumps(
            [spec.data["title"], spec.data["instructions"], spec.task_id, spec.criteria]
            + [
                [item["item_id"], [(c["clip_id"], c["label"]) for c in item["clips"]]]
                for item in spec.items
            ]
        ).lower()
        files = " ".join(
            [item["clips"][0]["path"] for item in spec.items] if "-fix-" in spec.task_id else []
        )
        for word in (
            "denois",
            "strength",
            "step",
            "0.2",
            "0.35",
            "0.65",
            "sdxl",
            "safetensors",
            "\\\\",
            "s-",
        ):
            assert word not in published, (spec.task_id, word)
        assert not any(source_id in published or source_id in files for source_id in ids)
        assert len(spec.items) <= 16

    # fixed answers by what the arm was: 0.2 too weak, 0.35 and 0.5 good, 0.65 destructive
    by_picture = {
        (r["source_id"], r["pixel_sha256"]): r["denoise"]
        for r in sorted(results, key=lambda r: r["denoise"], reverse=True)
        if r["pixel_sha256"] and r["role"] != "repeat"
    }
    answer_for = {
        0.2: {"fixed": "not_fixed", "same": "yes"},
        0.35: {"fixed": "fixed", "same": "yes"},
        0.5: {"fixed": "fixed", "same": "slightly"},
        0.65: {"fixed": "fixed", "same": "no"},
    }

    def values(task_id: str, item_id: str) -> dict[str, str]:
        phase = "a" if "-a-" in task_id else "b"
        key = sittings.keys(study, sittings.VERDICT, phase)[task_id]["items"][item_id]
        return answer_for.get(by_picture.get((key["source_id"], key["pixel_sha256"]), 0.35))

    _answer(folder, values)
    gpu("stage-b")

    second = analysis.results(study, "b")
    assert (
        sorted(b["passes"][0]["args"]["ad_steps"] for b in transport.localized[27:])
        == [20] * 4 + [40] * 4
    )
    assert {(r["denoise"], r["steps"]) for r in second} == {(0.35, 20), (0.35, 40)}
    assert {r["source_id"] for r in second} == set(ids[:4])
    command("verdicts", "--stage", "b", "--rating-folder", str(folder))
    _answer(folder, values)
    text = command("report")
    report = json.loads((root / "report.json").read_text(encoding="utf-8"))

    cells = {(row["severity"], row["denoise"]): row for row in report["stage_a"]}
    for severity in ("minor", "major"):
        assert (cells[severity, 0.2]["n"], cells[severity, 0.2]["too_weak"]) == (2, 2)
        assert (cells[severity, 0.35]["n"], cells[severity, 0.35]["good"]) == (2, 2)
        assert (cells[severity, 0.5]["n"], cells[severity, 0.5]["good"]) == (2, 2)
    assert (cells["major", 0.65]["destructive"], cells["major", 0.65]["good"]) == (2, 0)
    # the merged source's 0.65 arm is the same picture as its 0.5 arm, so it takes that one verdict
    assert (cells["minor", 0.65]["destructive"], cells["minor", 0.65]["good"]) == (1, 1)
    assert cells["minor", 0.2]["by_origin"]["base"]["too_weak"] == 2
    assert {(r["severity"], r["steps"], r["n"], r["good"]) for r in report["stage_b"]} == {
        (severity, steps, 2, 2) for severity in ("minor", "major") for steps in (20, 28, 40)
    }
    assert report["excluded"] == {
        "no_mask_sources": 1,
        "mask_differs_sources": 0,
        "failed_jobs": 0,
        "unchanged_passes": len([r for r in results if r["source_id"] == ids[4]]),
    }
    assert report["merged_identical"] == 1
    assert report["determinism"] == {"compared": 2, "identical": 2}
    assert report["seed_check"]["compared"] == 4 and report["seed_check"]["same_pixels"] == 0
    assert report["go_no_go"]["grid_shows_too_weak_and_destructive"] is True
    assert report["go_no_go"]["a_strength_is_acceptable_for_minor"] is True
    assert "park" not in text and str(tmp_path) not in text
    assert _learning_state() == learning_before

    # a phase is never submitted twice
    capsys.readouterr()
    assert cli.main(["stage-b", "--root", str(root), "--approved-plan-sha256", "0" * 64]) == 1
    with pytest.raises(FileExistsError):
        run.run_phase(study, "b", [], [], stack_factory=_stack_factory(transport))


def test_a_seed_check_source_with_no_detected_face_is_replaced_by_the_next(
    tmp_path: Path,
    canonical_context: Any,  # noqa: F811
    capsys: Any,
) -> None:
    study = _study(tmp_path, 7)
    root, folder = study.root, tmp_path / "ratings"
    sources = {source["source_id"]: source for source in study.sources}
    ids = sorted(sources, key=sha256_text)  # the order the harness picks sources in
    faces = dict(
        zip(ids, ["minor", "minor", "major", "major", "major", "major", "fine"], strict=True)
    )
    # The arms are planned minor, major in turn: ids 0, 2, 1, 3, 4, 5. The second in line has no detection.
    no_face = pixel_sha256(Image.open(study.source_path(sources[ids[2]])))
    command, gpu = _operator(root, _Companion(no_face=no_face, merged=""), capsys)

    _classify(study, folder, faces)
    gpu("stage-a")
    command("verdicts", "--stage", "a", "--rating-folder", str(folder))
    _answer(folder, lambda _task, _item: {"fixed": "fixed", "same": "yes"})
    command("report")
    report = json.loads((root / "report.json").read_text(encoding="utf-8"))

    second_seed = {
        (r["source_id"], r["pixel_sha256"])
        for r in analysis.results(study, "a")
        if r["role"] == "seed2"
    }
    shown = {
        (key["source_id"], key["pixel_sha256"])
        for sitting in sittings.keys(study, sittings.VERDICT, "a").values()
        for key in sitting["items"].values()
    }
    # four sources are compared, the next in line taking the empty place; a spare picture is never shown
    assert {source_id for source_id, _pixels in second_seed & shown} == {
        ids[0],
        ids[1],
        ids[3],
        ids[4],
    }
    assert report["seed_check"] == {"compared": 4, "changed": 0, "same_pixels": 0}
    assert report["go_no_go"]["verdicts_survive_second_seed"] is True
    assert report["excluded"]["no_mask_sources"] == 1
    assert report["merged_identical"] == 0


def test_too_few_second_seed_comparisons_are_not_a_no_go() -> None:
    assert analysis.seed_verdict({"compared": 4, "changed": 1}) is True
    assert analysis.seed_verdict({"compared": 4, "changed": 2}) is False
    assert analysis.seed_verdict({"compared": 2, "changed": 2}) is False
    assert analysis.seed_verdict({"compared": 3, "changed": 0}) == "not measured: 3 of 4 compared"
