"""The Z9 accept harness with fakes: the plan, the dry run, the refusals, the run records and the pass rule."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from tools.qualification.char_lib_cls1.run import Guards
from tools.qualification.zimage_bf16_lora import __main__ as cli
from tools.qualification.zimage_bf16_lora import plan as plan_mod
from tools.qualification.zimage_bf16_lora import run as run_mod

QUIET = Guards(app_running=lambda: False, forge_listening=lambda: None)
MODEL = plan_mod.PROFILE.transformer.filename


@pytest.fixture(autouse=True)
def _forge(monkeypatch):
    for target in ("src.image_backends.image_backend_types.configured_image_backend_id",):
        monkeypatch.setattr(target, lambda: "forge_webui")


def digest() -> str:
    return plan_mod.plan_digest(
        [plan_mod.describe(picture, record) for picture, record in plan_mod.compile_all()]
    )


def test_the_plan_is_two_prompts_by_four_arms_with_the_controls_first():
    pairs = plan_mod.compile_all()
    assert [picture.arm for picture, _ in pairs] == [
        arm for arm in ("control", "first-08", "second-08", "both-07") for _ in range(2)
    ]
    for picture, record in pairs:
        row = plan_mod.describe(picture, record)
        assert row["model_profile"] == {"id": "z_image_turbo_bf16", "version": 6}
        assert (row["model"], row["size"], row["recipe"]) == (
            MODEL,
            [1024, 1024],
            [9, 1.0, "Euler", "Beta"],
        )
        assert (
            row["seed"] == plan_mod.PROMPTS[picture.prompt_id][0] and row["negative_prompt"] == ""
        )
        strengths = [item["strength"] for item in row["loras"]]
        assert (
            strengths
            == {
                "control": [],
                "first-08": [0.8],
                "second-08": [0.8],
                "both-07": [0.7, 0.7],
            }[picture.arm]
        )
    assert digest() == digest()


def test_the_dry_run_prints_and_writes_the_plan_without_running(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(run_mod, "execute", lambda *a, **k: pytest.fail("a dry run must not run"))
    assert cli.main(["--dry-run", "--workdir", str(tmp_path)]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "8 pictures" in out and f"plan digest: {digest()}" in out
    written = json.loads((tmp_path / "plan.json").read_text(encoding="utf-8"))
    assert written["plan_sha256"] == digest() and len(written["pictures"]) == 8
    assert sorted(p.name for p in tmp_path.iterdir()) == ["plan.json"]


@pytest.mark.parametrize(
    "guards,reason",
    [
        (Guards(app_running=lambda: True, forge_listening=lambda: None), "StableNew is running"),
        (Guards(app_running=lambda: False, forge_listening=lambda: "http://x"), "already listens"),
    ],
    ids=["app", "forge"],
)
def test_the_run_refuses_a_busy_pc_or_a_wrong_digest(tmp_path, capsys, guards, reason):
    def executor(*args, **kwargs):
        pytest.fail("nothing may start")

    code = cli.run_check(tmp_path, digest(), guards=guards, executor=executor)
    assert code == cli.EXIT_GUARD and reason in capsys.readouterr().out
    assert cli.run_check(tmp_path, "0" * 64, guards=QUIET, executor=executor) == cli.EXIT_REFUSED
    (tmp_path / "submitted.json").write_text("{}", encoding="utf-8")
    assert cli.run_check(tmp_path, digest(), guards=QUIET, executor=executor) == cli.EXIT_REFUSED
    assert not (tmp_path / "results.json").exists()


# -- a fake Forge: a stack that "renders" a flat picture per job and writes the LoRA line to its log -------------------


class FakeRuntime:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def start(self):
        self.calls.append("start")

    def stop(self):
        self.calls.append("stop")
        return {"surviving_pids": [], "listening_pids": []}


class FakeSampler:
    peaks = SimpleNamespace(as_dict=lambda: {"vram_peak_mib": 11000, "ram_available_min_gb": 1.5})

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None


def fake_stack(folder: Path, log: Path, *, shade=None, error: str = "", listings=None):
    entries: dict = {}
    shade = shade or (lambda job_id: 40 if job_id.endswith("control") else 90)

    def submit(records, _policy):
        [record] = records
        job_id = record.job_id
        names = [name for name, _ in plan_mod.ARMS[job_id.split("-", 2)[2]]]
        with log.open("a", encoding="utf-8") as handle:
            for name in names:
                handle.write(
                    f"[LORA] Loaded {name}.safetensors for lumina2 with 180 keys at weight 0.8 (skipped 0 keys)\n"
                )
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{job_id}.png"
        Image.new("RGB", (1024, 1024), (shade(job_id),) * 3).save(path)
        started = datetime(2026, 12, 7, 12, 0, 0)
        failed = error and job_id == "z9-keeper-first-08"
        entries[job_id] = SimpleNamespace(
            status=SimpleNamespace(value="failed" if failed else "completed"),
            error_message=error if failed else "",
            started_at=started,
            completed_at=started + timedelta(seconds=20),
            result={
                "variants": [
                    {
                        "image_backend_metadata": {
                            "zimage_profile": {
                                "model_profile": plan_mod.PROFILE.reference(),
                                "loras": [{"name": n, "served": {"verified": True}} for n in names],
                            }
                        }
                    }
                ]
            },
            path=path,
        )

    queue = list(listings if listings is not None else [[{"model_name": MODEL}]])
    return SimpleNamespace(
        service=SimpleNamespace(submit_njrs=submit, stop=lambda: None),
        repository=SimpleNamespace(get_job=entries.get, close=lambda: None),
        client=SimpleNamespace(get_models=lambda: queue.pop(0) if len(queue) > 1 else queue[0]),
    )


def run_fake(tmp_path, monkeypatch, **stack_options):
    from tools.qualification.zimage_img2img import run as img2img_run

    monkeypatch.setattr(
        img2img_run,
        "collect_canonical_artifacts",
        lambda result: [{"primary_path": str(current["path"])}],
    )
    monkeypatch.setattr("time.sleep", lambda _seconds: None)
    current: dict = {}
    log = tmp_path / "forge_stdout.log"
    log.write_text("Forge started\n", encoding="utf-8")
    stack = fake_stack(tmp_path / "pictures", log, **stack_options)
    get_job = stack.repository.get_job

    def remembering(job_id):
        entry = get_job(job_id)
        current["path"] = entry.path
        return entry

    stack.repository.get_job = remembering
    runtime = FakeRuntime()
    folder = tmp_path / "study"

    def executor(folder, pairs, descriptions, *, plan_sha):
        return run_mod.execute(
            folder,
            pairs,
            descriptions,
            plan_sha=plan_sha,
            runtime=runtime,
            stack_builder=lambda state, output: stack,
            log_factory=lambda _runtime: run_mod.ForgeLog(lambda: [log]),
            sampler_factory=lambda path: FakeSampler(),
        )

    code = cli.run_check(folder, digest(), guards=QUIET, executor=executor)
    results = json.loads((folder / "results.json").read_text(encoding="utf-8"))
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    return code, results, report, runtime, folder


def test_a_good_run_passes_on_one_forge_and_records_each_picture(tmp_path, monkeypatch):
    # The readiness probe can pass before any checkpoint is listed: the run waits for it.
    code, results, report, runtime, folder = run_fake(
        tmp_path, monkeypatch, listings=[[], [], [{"model_name": MODEL}]]
    )
    assert code == cli.EXIT_OK and report["passed"] and results["complete"]
    assert runtime.calls == ["start", "stop"]
    assert [row["job_id"] for row in report["pictures"]][:2] == [
        "z9-keeper-control",
        "z9-baker-control",
    ]
    for row in results["pictures"]:
        names = [item["name"] for item in row["loras"]]
        assert len(row["forge_lora_records"]) == len(names)
        assert all(row["forge_lora_observed"][name]["consumed"] for name in names)
        assert (row["wall_seconds"], row["peaks"]["vram_peak_mib"]) == (20.0, 11000)
    differences = {r["job_id"]: r["mean_diff_from_control"] for r in report["pictures"]}
    assert differences["z9-keeper-control"] is None and differences["z9-baker-both-07"] == 50.0
    assert (folder / "forge_logs" / "forge_stdout.log").is_file()
    assert "Verdict: **PASS**" in (folder / "report.md").read_text(encoding="utf-8")
    assert cli.main(["--report", "--workdir", str(folder)]) == cli.EXIT_OK


def test_a_lora_picture_equal_to_its_control_fails_the_check(tmp_path, monkeypatch):
    code, _results, report, _runtime, _folder = run_fake(
        tmp_path, monkeypatch, shade=lambda job_id: 42 if "second" in job_id else 40
    )
    assert code == cli.EXIT_FAILED and not report["passed"]
    assert any("z9-keeper-second-08: mean difference 2" in p for p in report["problems"])


def test_a_wrapped_forge_lora_record_is_joined_and_memory_wording_is_found():
    lines = [
        "[LORA] Loaded ZPenisv2.safetensors for lumina2 with  networks.py :: INFO    ",
        "240 keys at weight 0.8 (skipped 0 keys)             ",
    ]
    assert run_mod.lora_records(lines) == [
        "[LORA] Loaded ZPenisv2.safetensors for lumina2 with 240 keys at weight 0.8 (skipped 0 keys)"
    ]
    assert run_mod.failure_lines("loading\nRan out of memory, retrying tiled\ndone") == [
        "Ran out of memory, retrying tiled"
    ]


def test_out_of_memory_stops_the_run_and_fails_it(tmp_path, monkeypatch):
    code, results, report, runtime, _folder = run_fake(
        tmp_path, monkeypatch, error="CUDA out of memory"
    )
    assert code == cli.EXIT_STOPPED and not report["passed"] and not results["complete"]
    assert len(results["pictures"]) == 3 and runtime.calls == ["start", "stop"]
    assert any("not run" in p for p in report["problems"])
