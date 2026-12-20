"""IMG-LORA-IDEOGRAM4: a pack's and a typed LoRA from the job to the worker's request file, and back through replay.

Pack (or Pipeline) -> builder -> NJR -> run_njr -> request.json -> the real worker on a fake pipeline -> manifest -> replay.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.gui_v2.adaptation_notice import compact_adaptation_notice
from src.gui_v2.lora_browser import menu_loras
from src.image_backends import ImageBackendRegistry
from src.image_backends import diffusers_ideogram4_profile as profiles
from src.image_backends.diffusers_lora_admission import Ideogram4LoraAdmission
from src.image_backends.exact_model_profile import profile_prompt_refusal, refuse_unproven_loras
from src.image_backends.forge_klein_lora import (
    KLEIN_4B_RULE,
    classify_lora_fit,
    unavailable_decision,
)
from src.image_backends.model_policy import policy_for_profile
from src.pipeline.job_builder_v2 import JobBuilderV2
from src.pipeline.pipeline_runner import PipelineRunner
from src.pipeline.replay_njr_compiler import ReplayIntent, compile_replay_intent
from tests.image_backends import test_diffusers_backend_120 as base
from tests.image_backends.test_ideogram4_caption_v2 import AUTHORED
from tests.image_backends.test_ideogram4_lora import (  # noqa: F401 - lora_pipe is a fixture
    _lora_file,
    _record,
    lora_pipe,
)
from tests.pipeline.test_zimage_compile_policy import _pack

pytestmark = pytest.mark.usefixtures("isolated_cwd", "lora_pipe")

V4, V5 = profiles.IDEOGRAM4_PROFILE_V4, profiles.IDEOGRAM4_PROFILE_V5
BASE_MODELS = {"i4-style": "ideogram4", "i46-style": "ideogram4.6", "flux-style": "flux1_dev"}
PLAIN = "A ceramic teapot on a wooden table."


class _Registry:
    """Stands in for ``RegistryLoraResolver``: the real rule over made-up files."""

    path: Path

    def __init__(self, *_args, rule=KLEIN_4B_RULE, **_kwargs):
        self.rule = rule

    def for_rule(self, rule):
        return _Registry(rule=rule)

    def __call__(self, name):
        if name not in BASE_MODELS:
            return unavailable_decision(name, "not found")
        sha = hashlib.sha256(self.path.read_bytes()).hexdigest()
        return classify_lora_fit(self.rule, name, _record(BASE_MODELS[name], sha=sha))

    def locations_for(self, _name):
        return (str(self.path),)


@pytest.fixture(autouse=True)
def _made_up_files(tmp_path, monkeypatch):
    monkeypatch.setattr(_Registry, "path", _lora_file(tmp_path), raising=False)
    for module in (
        "src.image_backends.forge_klein_lora",
        "src.image_backends.exact_model_profile",
        "src.image_backends.diffusers_lora_admission",
        "src.pipeline.compile_evidence",
    ):
        monkeypatch.setattr(f"{module}.RegistryLoraResolver", _Registry, raising=False)


class _Requests(base.FakeRunner):
    """Keeps each request file the parent writes, then runs the real worker on the fake pipeline."""

    def __init__(self):
        super().__init__()
        self.requests = []

    def __call__(self, args, **kwargs):
        text = (Path(args[3]) / "request.json").read_text(encoding="utf-8")
        self.requests.append(json.loads(text))
        self.world = base.FakeWorld()  # every job is a new process
        return super().__call__(args, **kwargs)


def _runner(tmp_path):
    sent = _Requests()
    backend = base.backend(tmp_path, sent)
    backend._loras = Ideogram4LoraAdmission(find_spec=lambda _name: object())  # CI has no peft
    registry = ImageBackendRegistry()
    registry.register(backend)
    runner = PipelineRunner(
        Mock(), Mock(), runs_base_dir=str(tmp_path / "runs"), image_backend_registry=registry
    )
    runner._pipeline = base._NoWebUIPipeline()
    return runner, sent


def _run(runner, sent, record, weight):
    result = runner.run_njr(record)
    assert result.success, result.error
    request = sent.requests[-1]
    image = Path(result.output_paths[0])
    stored = json.loads(
        (image.parent / "manifests" / f"{image.stem}.json").read_text(encoding="utf-8")
    )
    [lora] = stored["ideogram4"]["loras"]
    for item in (request["lora"], lora):
        assert (Path(item["path"]), item["weight"]) == (_Registry.path.resolve(), weight)
        assert len(item["sha256"]) == 64
    assert f"<lora:i4-style:{weight}>" in stored["original_prompt"]
    assert "<lora" not in json.dumps({k: v for k, v in request.items() if k != "lora"})
    return request


def _pipeline_job(prompt, **config):
    return JobBuilderV2().build_jobs(
        base_config={
            "model": V5.model_name,
            "prompt": prompt,
            "seed": 5,
            "steps": 12,
            "width": 1024,
            "height": 1024,
            "prompt_optimizer": {"enabled": False},
            **config,
        }
    )[0]


def _frozen(profile):
    image = {"backend_id": "diffusers", "model_profile": profile.reference()}
    return {"backend_options": {"image": image}}


def _same_but_folder(first, second):
    """The per-job output folder and names are the only things a replay may change."""

    folder = {"output_dir", "job_id", "image_name", "images"}
    return {k: v for k, v in first.items() if k not in folder} == {
        k: v for k, v in second.items() if k not in folder
    }


@pytest.mark.parametrize("text", [PLAIN, AUTHORED], ids=["plain", "json_caption"])
def test_a_pack_lora_reaches_the_worker_and_replays(tmp_path, monkeypatch, text):
    builder, entry, *_ = _pack(
        tmp_path,
        monkeypatch,
        text=text,
        loras=[["i46-style", 0.5], ["i4-style", 0.7], ["flux-style", 1.0]],
    )
    config = builder._config_manager._config
    config["txt2img"].update(model=V5.model_name, steps=12, width=1024, height=1024)
    config["backend_options"] = _frozen(V5)["backend_options"]
    [record] = builder.build_jobs([entry])
    record = replace(
        record, output_plan=replace(record.output_plan, base_output_dir=str(tmp_path / "out"))
    )
    assert [(tag.name, tag.weight) for tag in record.lora_tags] == [("i4-style", 0.7)]
    notice = compact_adaptation_notice(record.provenance.metadata["prompt_adaptation"])
    assert "left out: made for another model" in notice
    runner, sent = _runner(tmp_path)
    first = _run(runner, sent, record, 0.7)
    if text == AUTHORED:
        assert AUTHORED in first.values()  # the owner's own caption, byte for byte
    replayed = compile_replay_intent(ReplayIntent(record), id_fn=lambda: "replay-1")
    assert _same_but_folder(first, _run(runner, sent, replayed, 0.7))


@pytest.mark.parametrize("text", [PLAIN, AUTHORED], ids=["plain", "json_caption"])
def test_a_typed_lora_runs_and_a_foreign_or_second_one_is_refused(tmp_path, text):
    runner, sent = _runner(tmp_path)
    _run(runner, sent, _pipeline_job(f"{text} <lora:i4-style:0.6>"), 0.6)
    for wrong in ("i46-style", "flux-style", "nobody-knows"):
        with pytest.raises(profiles.Ideogram4ProfileError, match=wrong):
            _pipeline_job(f"{text} <lora:{wrong}:0.6>")
    with pytest.raises(profiles.Ideogram4ProfileError, match="at most 1"):
        _pipeline_job(f"{text} <lora:i4-style:0.6> <lora:i4-style:0.5>")


def test_a_stored_v4_job_replays_unchanged_and_still_takes_no_lora(tmp_path):
    runner, sent = _runner(tmp_path)
    record = _pipeline_job(PLAIN, **_frozen(V4))
    replayed = compile_replay_intent(ReplayIntent(record), id_fn=lambda: "replay-1")
    for job in (record, replayed, _pipeline_job(PLAIN)):
        result = runner.run_njr(job)
        assert result.success, result.error
    old, again, new = sent.requests
    assert "lora" not in old and _same_but_folder(old, again) and _same_but_folder(old, new)
    assert replayed.backend_options["image"]["model_profile"] == V4.reference()
    with pytest.raises(profiles.Ideogram4ProfileError, match="does not support LoRA"):
        _pipeline_job(f"{PLAIN} <lora:i4-style:0.6>", **_frozen(V4))


def test_learning_and_the_pack_check_judge_every_tag():
    tagged = f"{PLAIN} <lora:i46-style:1>"
    job = SimpleNamespace(
        positive_prompt=tagged,
        source=SimpleNamespace(kind="learning"),
        lora_tags=(SimpleNamespace(name="i46-style", weight=1.0),),
        **_frozen(V5),
    )
    with pytest.raises(profiles.Ideogram4ProfileError, match="i46-style"):
        refuse_unproven_loras(job)  # declared, but Learning never judged it
    job.positive_prompt = f"{PLAIN} <lora:i4-style:1>"
    refuse_unproven_loras(job)
    assert "i46-style" in profile_prompt_refusal(V5, tagged)
    assert profile_prompt_refusal(V5, job.positive_prompt) is None
    assert "does not support LoRA" in profile_prompt_refusal(V4, job.positive_prompt)


def test_the_policy_offers_one_lora_from_v5_on():
    assert not policy_for_profile(V4).feature("lora").supported
    lora = policy_for_profile(V5).feature("lora")
    assert lora.supported and lora.limit == 1
    assert menu_loras([], policy_for_profile(V5))[0] == []
