"""QWEN20-LIGHTNING-DEFAULT: Qwen-Image 20B starts at the rated 8-step recipe; every other step count stays as it was."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus, ModelFamily
from src.gui_v2.adaptation_notice import compact_adaptation_notice, negative_left_out
from src.gui_v2.lora_browser import visible_resource
from src.image_backends import comfy_image_readiness as readiness
from src.image_backends import comfy_qwen_image_profile as qwen
from src.image_backends.comfy_image_graphs import ComfyImageGraphError, graph_for_profile
from src.image_backends.comfy_image_readiness import ComfyInstallationStatus
from src.image_backends.comfy_qwen_image_catalog import QWEN_IMAGE_LIGHTNING_8_STEP as FAST
from src.image_backends.comfy_qwen_image_lora import is_step_lora, qwen_lora_selection
from src.image_backends.forge_klein_lora import classify_lora_fit
from src.image_backends.frozen_negative import policy_at_saved_steps
from src.image_backends.model_policy import Support, policy_for_profile
from src.learning.model_capabilities import policy_context
from src.learning.model_policy_service import policy_from_context
from src.pipeline.job_builder_v2 import JobBuilderV2
from src.pipeline.replay_njr_compiler import ReplayIntent, compile_replay_intent
from tests.gui_v2.test_lora_browser_240 import resource
from tests.pipeline.test_zimage_compile_policy import _pack
from tools.qualification.model_sets_4 import graphs as rated
from tools.qualification.model_sets_4 import plan as plan_mod

V5, V6 = qwen.QWEN_IMAGE_20B_FP8_PROFILE_V5, qwen.QWEN_IMAGE_20B_FP8_PROFILE_V6
MODEL = "renamed-original.safetensors"
STEP_FILE = FAST.lora.filename
_REAL_CHECK = readiness.check_installation


@pytest.fixture(autouse=True)
def installed(monkeypatch: pytest.MonkeyPatch) -> list:
    """The model is known and its files are there; returns the step counts the compile checked them for."""

    asked: list = []

    def check(*_args, steps=None, **_kwargs):
        asked.append(steps)
        return ComfyInstallationStatus(True, (), {}, sha256_verified=True)

    monkeypatch.setattr(qwen, "_structural_lookup", lambda name: name == MODEL)
    monkeypatch.setattr(readiness, "check_installation", check)
    return asked


def _graph(profile, **values):
    return graph_for_profile(profile).build(
        **{
            "prompt": "A ceramic teapot",
            "seed": 7,
            "width": 1328,
            "height": 1328,
            "filename_prefix": "p",
            **values,
        }
    )


def _job(**config):
    return JobBuilderV2().build_jobs(
        base_config={
            "model": MODEL,
            "prompt": "A ceramic teapot",
            "seed": 5,
            "width": 1328,
            "height": 1328,
            "prompt_optimizer": {"enabled": False},
            **config,
        }
    )[0]


def _frozen(profile) -> dict:
    return {"image": {"backend_id": "comfyui", "model_profile": profile.reference()}}


# -- the graph ----------------------------------------------------------------------------------------------------


def test_the_default_graph_is_the_one_the_owner_rated() -> None:
    case = {"prompt": "A ceramic teapot", "size": (1328, 1328)}
    expected = rated.lightning_graph(case, SimpleNamespace(seed=7, arm=plan_mod.LIGHT8))
    built = _graph(
        V6,
        filename_prefix=rated.PREFIX,
        diffusion_model=rated.QWEN_20B_FILE,
        vae=rated.QWEN_20B_VAE,
    )
    # Only the name of the step LoRA's node differs.
    expected["19"] = expected.pop("lightning")
    expected["2"]["inputs"]["model"] = ["19", 0]
    assert built == expected
    assert (built["7"]["inputs"]["steps"], built["7"]["inputs"]["cfg"]) == (8, 1.0)
    assert built["19"]["inputs"] == {
        "model": ["1", 0],
        "lora_name": STEP_FILE,
        "strength_model": 1.0,
    }


@pytest.mark.parametrize("steps", [10, 20, 32, 40, 50])
@pytest.mark.parametrize("loras", [(), (("a.safetensors", 0.8), ("b.safetensors", 1.0))])
@pytest.mark.parametrize("negative", ["", "blurry"])
def test_every_other_step_count_makes_exactly_the_old_graph(steps, loras, negative) -> None:
    values = {"steps": steps, "loras": loras, "negative_prompt": negative}
    assert _graph(V6, **values) == _graph(V5, **values)


@pytest.mark.parametrize("steps", [1, 7, 9, 51])
def test_a_step_count_without_a_recipe_is_refused(steps: int) -> None:
    with pytest.raises(ComfyImageGraphError, match="steps"):
        _graph(V6, steps=steps)
    with pytest.raises(ComfyImageGraphError, match="steps"):
        _graph(V5, steps=8)


def test_three_own_loras_run_beside_the_step_lora() -> None:
    own = tuple((f"{name}.safetensors", 0.5) for name in "abc")
    built = _graph(V6, steps=8, loras=own)
    chain, node = [], built["2"]["inputs"]["model"][0]
    while built[node]["class_type"] == "LoraLoaderModelOnly":
        chain.append(built[node]["inputs"]["lora_name"])
        node = built[node]["inputs"]["model"][0]
    assert chain == ["c.safetensors", "b.safetensors", "a.safetensors", STEP_FILE] and node == "1"
    with pytest.raises(ComfyImageGraphError):
        _graph(V6, steps=8, loras=(*own, ("d.safetensors", 0.5)))


def test_the_graph_refuses_a_negative_prompt_it_would_ignore() -> None:
    with pytest.raises(ComfyImageGraphError):
        _graph(V6, steps=8, negative_prompt="blurry")


# -- which step count a job gets ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("config", "steps", "cfg"),
    [
        ({}, 8, 1.0),
        ({"steps": 8, "cfg_scale": 7.0}, 8, 1.0),
        ({"steps": 20, "cfg_scale": 1.0}, 20, 4.0),
        ({"txt2img": {"steps": 30}}, 30, 4.0),
        ({"steps": 40}, 40, 4.0),
        ({"steps": 9}, 8, 1.0),  # no version ever ran 9 steps: the default
    ],
)
def test_a_new_job_keeps_the_steps_it_names_and_gets_8_without_any(
    installed, config, steps, cfg
) -> None:
    job = _job(**config)
    assert (job.steps, job.cfg_scale) == (steps, cfg)
    assert job.backend_options["image"]["model_profile"] == V6.reference()
    assert set(installed) == {steps}  # the step file is looked for only when it is used
    again = compile_replay_intent(ReplayIntent(job), id_fn=lambda: "replay-1")
    assert (again.steps, again.cfg_scale) == (steps, cfg)
    assert again.backend_options == job.backend_options


def test_work_frozen_before_this_version_keeps_20_steps_and_its_negative_words() -> None:
    job = _job(backend_options=_frozen(V5), negative_prompt="blurry")
    again = compile_replay_intent(ReplayIntent(job), id_fn=lambda: "replay-1")
    for record in (job, again):
        assert (record.steps, record.cfg_scale, record.negative_prompt) == (20, 4.0, "blurry")
        assert record.backend_options["image"]["model_profile"] == V5.reference()


# -- negative words -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("config", "said"),
    [
        ({"negative_prompt": "secretword"}, True),
        ({"negative_prompt": "secretword", "steps": 20}, False),
        ({}, False),
    ],
)
def test_a_job_says_when_its_negative_words_are_not_used(config, said) -> None:
    job = _job(**config)
    assert negative_left_out(job) == (FAST.negative_note if said else "")
    assert job.negative_prompt == ("secretword" if config.get("steps") == 20 else "")
    assert "secretword" not in str((job.extra_metadata or {}).get("effective_configuration"))


@pytest.mark.parametrize(("steps", "said"), [(None, True), (8, True), (20, False)])
def test_a_pack_says_it_too_and_keeps_its_own_steps(tmp_path, monkeypatch, steps, said) -> None:
    builder, entry, path, original = _pack(tmp_path, monkeypatch, negative="blurry hands")
    config = builder._config_manager._config
    config["txt2img"].update(model=MODEL, width=1328, height=1328)
    config["txt2img"].pop("steps", None)
    if steps:
        config["txt2img"]["steps"] = steps
    config["backend_options"] = _frozen(V6)
    builder._model_family_lookup = lambda name: _family() if name == MODEL else None
    [job] = builder.build_jobs([entry])
    assert (job.steps, job.negative_prompt) == ((8, "") if said else (20, "blurry hands"))
    assert negative_left_out(job) == (FAST.negative_note if said else "")
    notice = compact_adaptation_notice(job.provenance.metadata["prompt_adaptation"])
    assert ("Negative words are not used at 8 steps" in notice) is said
    assert path.read_bytes() == original


def _family():
    return CompatibilityProfile(
        CompatibilityStatus.RESOLVED,
        ModelFamily.QWEN_IMAGE,
        (),
        checkpoint_architecture="qwen_image_20b_fp8",
    )


def test_the_pack_check_follows_the_steps_the_pack_saved() -> None:
    policy = policy_for_profile(V6)

    def support(preset):
        return policy_at_saved_steps(policy, preset).feature("negative_prompt").support

    assert support({"txt2img": {"model": MODEL, "steps": 8}}) is Support.UNSUPPORTED
    assert support({"txt2img": {"model": MODEL, "steps": 20}}) is Support.SUPPORTED


def test_a_comparison_run_reads_cfg_by_steps_from_its_frozen_context() -> None:
    policy = policy_for_profile(V6)
    rebuilt = policy_from_context(policy_context(policy, MODEL, "txt2img"))
    for steps, cfg in ((8, 1.0), (20, 4.0), (40, 4.0)):
        assert policy.control("cfg_scale").value_at(steps) == cfg
        assert rebuilt.control("cfg_scale").value_at(steps) == cfg


# -- the step LoRA file -------------------------------------------------------------------------------------------


def test_a_missing_or_damaged_step_file_refuses_8_steps_and_names_the_way_on(tmp_path) -> None:
    folders = {"loras": [tmp_path]}

    def step_problems(steps):
        status = _REAL_CHECK(V6, folders=folders, model_name=MODEL, steps=steps)
        assert not status.ready
        return [text for text in status.problems if STEP_FILE in text]

    [missing] = step_problems(8)
    assert "choose 20 steps to go on without it" in missing
    (tmp_path / STEP_FILE).write_bytes(b"cut short")
    [damaged] = step_problems(8)
    assert "choose 20 steps to go on without it" in damaged
    assert step_problems(20) == step_problems(None) == []


def test_a_job_without_the_step_file_is_refused_before_it_is_queued(monkeypatch) -> None:
    text = f"Missing {STEP_FILE}: choose 20 steps to go on without it."
    monkeypatch.setattr(
        readiness,
        "check_installation",
        lambda *_a, steps=None, **_k: ComfyInstallationStatus(steps != 8, (text,) * (steps == 8)),
    )
    with pytest.raises(qwen.QwenImageProfileError, match="choose 20 steps to go on without it"):
        _job()
    assert _job(steps=20).steps == 20


def test_the_step_file_cannot_be_picked_and_is_in_no_lora_list() -> None:
    record = SimpleNamespace(
        sha256="a" * 64,
        embedded_metadata={},
        locations=(SimpleNamespace(sidecar_metadata={"baseModel": "Qwen-Image"}, path=None),),
        compatibility=SimpleNamespace(status=CompatibilityStatus.UNKNOWN, family=None, evidence=()),
    )
    fits = SimpleNamespace(for_rule=lambda rule: lambda name: classify_lora_fit(rule, name, record))
    stem = STEP_FILE.removesuffix(".safetensors")
    problems, _, _ = qwen_lora_selection(V6, f"x <lora:{stem}:1>", fits)
    assert any("choose 8 steps" in problem for problem in problems)
    own = " ".join(f"<lora:own{number}:1>" for number in range(3))
    problems, _, tags = qwen_lora_selection(V6, f"x {own}", fits)
    assert problems == [] and len(tags) == 3
    assert is_step_lora(rf"styles\{STEP_FILE}") and not is_step_lora("own.safetensors")
    assert not visible_resource(resource(stem), "nsfw")
    assert visible_resource(resource("own"), "nsfw")
