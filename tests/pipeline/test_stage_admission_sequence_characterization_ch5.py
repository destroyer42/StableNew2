"""CODE-HEALTH slice 5: the order in which each stage asks for runtime admission, pinned before the preambles merge.

Each WebUI stage runs pressure assessment, (upscale only) the unsafe-pressure resize downgrade, pressure mitigation,
(not img2img) the workload launch policy, runtime admission, then the entry model-drift check. A recording fake on
each of those steps records its name and arguments; the sequence per stage is compared with the one taken from the
code before the move. The stages run on the slice 2 characterization harness (a real ``Pipeline``, a fake client).
"""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import pytest

from tests.pipeline.test_stage_artifact_characterization_ch2 import _pipeline, _run_stage


class _Recorder:
    def __init__(self, pipeline: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        self.calls: list[tuple[Any, ...]] = []

        def assess(**kwargs: Any) -> dict[str, Any]:
            self.calls.append(("assess", tuple(sorted(kwargs.items()))))
            return {
                "tag": f"assessed-{len(self.calls)}",
                "status": "normal",
                "stage": kwargs["stage_name"],
            }

        def downgrade(**kwargs: Any) -> dict[str, Any]:
            assessment = kwargs.pop("pressure_assessment")
            config = kwargs.pop("config")
            self.calls.append(
                (
                    "downgrade",
                    assessment["tag"],
                    config.get("upscaling_resize"),
                    tuple(sorted(kwargs.items())),
                )
            )
            return {**assessment, "tag": f"downgraded-{len(self.calls)}"}

        def mitigate(assessment: Any) -> None:
            self.calls.append(("mitigate", assessment["tag"]))

        def launch(**kwargs: Any) -> None:
            assessment = kwargs.pop("pressure_assessment")
            self.calls.append(("launch", assessment["tag"], tuple(sorted(kwargs.items()))))

        def admit(**kwargs: Any) -> dict[str, Any]:
            assessment = kwargs.get("pressure_assessment")
            tag = assessment["tag"] if isinstance(assessment, dict) else assessment
            self.calls.append(("admit", kwargs["stage_name"], tag))
            return {"status": "healthy", "reasons": []}

        def drift(**kwargs: Any) -> None:
            self.calls.append(("drift", tuple(sorted(kwargs.items()))))

        for name, fake in {
            "_assess_stage_pressure": assess,
            "_maybe_autodowngrade_upscale_for_pressure": downgrade,
            "_mitigate_stage_pressure": mitigate,
            "_maybe_apply_workload_launch_policy": launch,
            "_ensure_runtime_admissible": admit,
            "_check_model_drift": drift,
        }.items():
            monkeypatch.setattr(pipeline, name, fake)


_MODEL = "frozen-model.safetensors"

_EXPECTED: dict[str, list[tuple[Any, ...]]] = {
    "txt2img": [
        (
            "assess",
            (
                ("batch_size", 1),
                ("height", 64),
                ("stage_name", "txt2img"),
                ("steps", 12),
                ("width", 64),
            ),
        ),
        ("mitigate", "assessed-1"),
        ("launch", "assessed-1", (("requested_model", _MODEL), ("stage_name", "txt2img"))),
        ("admit", "txt2img", "assessed-1"),
    ],
    "img2img": [
        (
            "assess",
            (
                ("batch_size", 1),
                ("height", 64),
                ("stage_name", "img2img"),
                ("steps", 12),
                ("width", 64),
            ),
        ),
        ("mitigate", "assessed-1"),
        ("admit", "img2img", "assessed-1"),
    ],
    "adetailer": [
        (
            "assess",
            (
                ("batch_size", 1),
                ("enabled_passes", 1),
                ("height", 16),
                ("stage_name", "adetailer"),
                ("steps", 12),
                ("width", 16),
            ),
        ),
        ("mitigate", "assessed-1"),
        (
            "launch",
            "assessed-1",
            (("enabled_passes", 1), ("requested_model", _MODEL), ("stage_name", "adetailer")),
        ),
        ("admit", "adetailer", "assessed-1"),
    ],
    "upscale img2img": [
        (
            "assess",
            (
                ("batch_size", 1),
                ("height", 32),
                ("stage_name", "upscale"),
                ("steps", 12),
                ("width", 32),
            ),
        ),
        ("downgrade", "assessed-1", 2.0, (("orig_height", 16), ("orig_width", 16))),
        ("mitigate", "downgraded-2"),
        ("launch", "downgraded-2", (("requested_model", _MODEL), ("stage_name", "upscale"))),
        ("admit", "upscale", "downgraded-2"),
    ],
    "upscale single": [
        (
            "assess",
            (
                ("batch_size", 1),
                ("height", 48),
                ("stage_name", "upscale"),
                ("steps", 12),
                ("width", 48),
            ),
        ),
        ("downgrade", "assessed-1", 3.0, (("orig_height", 16), ("orig_width", 16))),
        ("mitigate", "downgraded-2"),
        ("launch", "downgraded-2", (("requested_model", _MODEL), ("stage_name", "upscale"))),
        ("admit", "upscale", "downgraded-2"),
        ("drift", (("requested_model", _MODEL), ("stage_name", "upscale"), ("when", "entry"))),
    ],
    "upscale single, size unreadable": [
        ("admit", "upscale", None),
        ("drift", (("requested_model", _MODEL), ("stage_name", "upscale"), ("when", "entry"))),
    ],
}


def _admission_calls(recorder: _Recorder) -> list[tuple[Any, ...]]:
    # Only the preamble: everything up to and including the entry drift check.
    calls: list[tuple[Any, ...]] = []
    for call in recorder.calls:
        calls.append(call)
        if call[0] == "drift" and ("when", "entry") in call[1]:
            break
    return [call for call in calls if call[0] != "drift" or ("when", "entry") in call[1]]


@pytest.mark.parametrize("case", list(_EXPECTED))
def test_stage_admission_sequence(
    case: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pipeline = _pipeline(monkeypatch)
    recorder = _Recorder(pipeline, monkeypatch)
    if case.startswith("upscale"):
        config: dict[str, Any] = {"model": _MODEL}
        if case == "upscale img2img":
            config.update(upscale_mode="img2img", upscaling_resize=2.0)
        else:
            config.update(upscale_mode="single", upscaling_resize=3.0)
        if case.endswith("unreadable"):
            monkeypatch.setattr(
                pipeline,
                "_load_image_base64",
                lambda _path: base64.b64encode(b"not an image").decode("ascii"),
            )
        _run_stage(pipeline, "upscale", tmp_path, **config)
    else:
        _run_stage(pipeline, case, tmp_path)

    calls = _admission_calls(recorder)
    expected = _EXPECTED[case]
    if case in {"txt2img", "img2img", "adetailer", "upscale img2img"}:
        # These stages check drift later (after model sync); only the admission preamble is pinned.
        calls = [call for call in calls if call[0] != "drift"]
    assert calls == expected
