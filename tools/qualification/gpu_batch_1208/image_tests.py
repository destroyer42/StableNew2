"""GPU-BATCH-1208 image tests: one named test per process, on the image-model-smoke executor.

Each test is a smoke job with the few values it changes (size, steps, prompt, an ADetailer stage). The stack, the
managed backends, the resource sampling and the evidence files are ``image_model_smoke``'s; nothing here executes.

    python -m tools.qualification.gpu_batch_1208.image_tests I1 --reports-dir <new dir> [--compile-only]
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from tools.acceptance import image_model_smoke as smoke

PORTRAIT_PROMPT = "a studio portrait of a middle-aged gardener in a green apron, smiling, looking at the camera, soft daylight"
PLAIN_PROMPT = (
    "a red bicycle leaning against a blue wall, yellow flowers in a clay pot, morning light"
)
WEIGHTED_PROMPT = (
    "a red bicycle leaning against a blue wall, (yellow flowers:1.3) in a clay pot, morning light"
)


@dataclass(frozen=True)
class Test:
    model: str
    width: int = 0
    height: int = 0
    steps: int = 0
    #: ``(row label suffix, prompt)``: every entry runs with the same seed.
    prompts: tuple[tuple[str, str], ...] = (("", smoke.PROMPT),)
    adetailer: bool = False


IDEOGRAM = "ideogram"
Z_IMAGE = "zImageTurbo_turbo"
TESTS: dict[str, Test] = {
    "I1": Test(IDEOGRAM, width=1536, height=1536),
    "F2": Test("flux1-dev-Q4_K_S", steps=30),
    "ZAD": Test(Z_IMAGE, prompts=(("", PORTRAIT_PROMPT),), adetailer=True),
    "Z8": Test(Z_IMAGE, prompts=(("plain", PLAIN_PROMPT), ("weighted", WEIGHTED_PROMPT))),
    "Q8": Test("qwenImage_qwenImageFp8E4m3fn"),
    "I8": Test(IDEOGRAM),
    "K9": Test("flux-2-klein-base-9b-fp8"),
}


def pick_job(jobs: list[smoke.ModelJob], model: str) -> smoke.ModelJob:
    if model == IDEOGRAM:
        found = [job for job in jobs if job.family == "ideogram"]
    else:
        found = [job for job in jobs if job.model == model]
    if len(found) != 1:
        raise SystemExit(f"STOP: {len(found)} installed jobs match {model!r}")
    return found[0]


def jobs_for(name: str, jobs: list[smoke.ModelJob]) -> list[tuple[smoke.ModelJob, str]]:
    """``(job, prompt)`` for each picture of the test."""

    test = TESTS[name]
    base = pick_job(jobs, test.model)
    changes = {k: getattr(test, k) for k in ("width", "height", "steps") if getattr(test, k)}
    return [
        (replace(base, label=f"{name}-{suffix}" if suffix else name, **changes), prompt)
        for suffix, prompt in test.prompts
    ]


def freeze(job: smoke.ModelJob, prompt: str, output_dir: Path, *, adetailer: bool) -> Any:
    if not adetailer:
        return smoke.freeze_njr(job, output_dir, prompt=prompt)

    from src.image_backends.forge_zimage_profile import zimage_rework_adetailer_defaults
    from src.pipeline.cli_njr_builder import build_cli_njr
    from tools.acceptance.img_forge_100_acceptance import _frozen_policy

    policy = _frozen_policy({}, adetailer_enabled=True)
    section = {
        "model": job.model,
        "steps": job.steps,
        "seed": smoke.SEED,
        "width": job.width,
        "height": job.height,
        "negative_prompt": "",
        "batch_size": 1,
        "n_iter": 1,
        "enable_hr": False,
        "prompt_optimizer": {"enabled": False},
        **{
            k: policy[k]
            for k in (
                "global_positive_prompt",
                "global_negative_prompt",
                "global_prompt_policy_source",
            )
        },
    }
    config = {
        "txt2img": section,
        "pipeline": policy["pipeline"],
        "adetailer": {
            "adetailer_model": "face_yolov8n.pt",
            **zimage_rework_adetailer_defaults(job.model)["adetailer"],
        },
    }
    njr = build_cli_njr(
        prompt=prompt, config=config, batch_size=1, run_name=f"gpu-batch-{job.label}"
    )
    return replace(njr, output_plan=replace(njr.output_plan, base_output_dir=str(output_dir)))


def _write_njr(njr: Any, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(njr.to_dict(), indent=2, default=str), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("test", choices=sorted(TESTS))
    parser.add_argument("--reports-dir", required=True)
    parser.add_argument(
        "--compile-only", action="store_true", help="freeze the NJRs and write them; no GPU"
    )
    parser.add_argument("--job-timeout-minutes", type=float, default=40.0)
    args = parser.parse_args(argv)

    plan = smoke.load_plan(argparse.Namespace(webui_root="", only=[], skip=[]))
    todo = jobs_for(args.test, plan)
    test = TESTS[args.test]
    reports = Path(args.reports_dir).resolve()
    if args.compile_only:
        for job, prompt in todo:
            njr = freeze(job, prompt, reports / "output", adetailer=test.adetailer)
            _write_njr(njr, reports / f"njr_{job.label}.json")
            print(f"compiled {job.label}: {job.model} {job.width}x{job.height} {job.steps} steps")
        return smoke.EXIT_OK

    if reports.exists() and any(reports.glob("acceptance.json")):
        print(f"STOP: {reports} already holds evidence.")
        return smoke.EXIT_REFUSED
    from tools.acceptance import vid190_queue_recycling_acceptance as harness
    from tools.acceptance.eval_suite_acceptance import gui_is_running

    state = harness.preflight()
    print(json.dumps(state, indent=2))
    problems = smoke.refusals(state, gui_is_running())
    if problems:
        print("STOP:\n" + "\n".join(f"  - {p}" for p in problems))
        return smoke.EXIT_REFUSED

    prompts = {job.label: prompt for job, prompt in todo}

    class _Batch(smoke._Real):
        def freeze(self, job: smoke.ModelJob) -> Any:
            njr = freeze(job, prompts[job.label], reports / "output", adetailer=test.adetailer)
            _write_njr(njr, reports / f"njr_{job.label}.json")
            return njr

    reports.mkdir(parents=True, exist_ok=True)
    real = _Batch(reports, args.job_timeout_minutes * 60)
    evidence: dict[str, Any] = {
        "test": args.test,
        "preflight": state,
        "seed": smoke.SEED,
        "prompts": prompts,
        "plan": [asdict(job) for job, _ in todo],
    }
    rows: list[smoke.SmokeRow] = []
    code = smoke.EXIT_JOB_FAILED
    try:
        rows, code = smoke.run_plan(
            [job for job, _ in todo], real, on_backend_change=real.on_backend_change
        )
    except BaseException as exc:
        evidence["aborted"] = f"{type(exc).__name__}: {exc}"[:500]
        raise
    finally:
        evidence["teardown_errors"] = real.close()
        smoke.write_reports(rows, reports, evidence)
    print(smoke.format_table(rows))
    return code


if __name__ == "__main__":
    sys.exit(main())
