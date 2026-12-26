"""NEXT-TEST-FIXED: a model with fixed settings gets a test its profile allows, or the true reason."""

from __future__ import annotations

import copy
from dataclasses import replace
from types import SimpleNamespace

import pytest

from src.app.phone_control import model_next_tests as phone_next
from src.assets.compatibility import CompatibilityStatus
from src.generation_profiles.evidence_catalog import EvidenceCatalog
from src.generation_profiles.identity import ModelIdentityResolver
from src.gui.controllers.model_evidence_proposals import compile_qualification_state
from src.gui.learning_state import LearningState
from src.gui_v2.next_test_view import build_view
from src.image_backends.comfy_klein_profile import KLEIN_COMFY_PROFILE_V1, KLEIN_COMFY_PROFILE_V3
from src.image_backends.comfy_qwen_image_profile import LATEST_QWEN_IMAGE_20B_FP8_PROFILE
from src.image_backends.diffusers_ideogram4_profile import IDEOGRAM4_PROFILE_LATEST
from src.image_backends.exact_model_profile import validate_profile_njr
from src.image_backends.flux_refused_policy import flux_refused_policy
from src.image_backends.forge_flux1_profile import FLUX1_DEV_PROFILE_V3
from src.image_backends.forge_klein_lora import (
    KLEIN_4B_RULE,
    classify_lora_fit,
    unavailable_decision,
)
from src.image_backends.forge_zimage_profile import latest_zimage_profile
from src.image_backends.model_policy import policy_for_profile
from src.learning.evidence_autopilot import (
    EvidenceProposalPlanner,
    ProposalPlanningContext,
    model_baseline,
)
from src.learning.evidence_proposals import _same_model, evidence_gaps
from src.learning.execution_controller import LearningExecutionController
from src.learning.experiment_store import LearningExperimentStore
from src.learning.fixed_profile_proposals import TEST_SEEDS
from src.learning.intelligence_sources import ExperimentView
from src.learning.model_capabilities import project_learning_capabilities
from src.learning.next_actions import ActionInputs, build_actions
from src.learning.next_test_pick import planning_context_for
from src.learning.qualification_batch import QualificationBatchService

FILE_SHA = "c" * 64
PROMPT = ("a lighthouse at dusk", "", {"prompt_source": "custom"})
IDEOGRAM = "ideogram"
FLUX = "flux"
QWEN20 = "qwen20"


def _context(policy, name: str, sha: str | None = None) -> ProposalPlanningContext:
    resolver = ModelIdentityResolver(
        policy_resolver=lambda _name: policy, sha_lookup=lambda _name: sha
    )
    baseline = {  # what the Learning tab holds for some other model: nothing here fits these profiles
        "txt2img": {
            "model": "another.safetensors",
            "vae": "other_vae.safetensors",
            "steps": 30,
            "cfg_scale": 7.0,
            "sampler_name": "DPM++ 2M",
            "scheduler": "Karras",
            "width": 832,
            "height": 1216,
            "seed": 7,
        },
        "backend_options": {"image": {"backend_id": "forge_webui"}},
    }
    resources = {"models": [name], "samplers": [], "schedulers": [], "vaes": []}
    return ProposalPlanningContext(resolver.resolve(name), EvidenceCatalog(()), baseline, resources)


def _case(kind: str) -> ProposalPlanningContext:
    if kind == IDEOGRAM:
        profile = IDEOGRAM4_PROFILE_LATEST
        return _context(policy_for_profile(profile), profile.model_name)
    if kind == FLUX:
        return _context(policy_for_profile(FLUX1_DEV_PROFILE_V3), "dev.gguf", FILE_SHA)
    profile = LATEST_QWEN_IMAGE_20B_FP8_PROFILE
    return _context(policy_for_profile(profile), profile.model_name, FILE_SHA)


def _actions(context, experiments=()):
    plan = EvidenceProposalPlanner().plan(context)
    return build_actions(
        ActionInputs(context.target, plan, tuple(experiments), {}, {}, (), None, "f" * 64)
    ).actions


#: Made-up LoRA files and the base model each one says it was made for.
MADE_UP_LORAS = {
    "klein-style": "FLUX.2 Klein 4B",
    "flux-style": "Flux.1 D",
    "ideogram-style": "ideogram-ai/ideogram-4",
    "q20-style": "Qwen-Image",
    "xl-style": "SDXL 1.0",
}


class _Loras:
    """Stands in for ``RegistryLoraResolver``: the profile's real rule over made-up files."""

    def __init__(self, *_args, rule=KLEIN_4B_RULE, **_kwargs):
        self.rule = rule

    def for_rule(self, rule):
        return _Loras(rule=rule)

    def __call__(self, name):
        if name not in MADE_UP_LORAS:
            return unavailable_decision(name, "not found")
        record = SimpleNamespace(
            sha256="b" * 64,
            embedded_metadata={},
            locations=(SimpleNamespace(sidecar_metadata={"baseModel": MADE_UP_LORAS[name]}),),
            compatibility=SimpleNamespace(status=CompatibilityStatus.UNKNOWN, family=None),
        )
        return classify_lora_fit(self.rule, name, record)


@pytest.fixture(autouse=True)
def installed(monkeypatch) -> list[str]:
    """The installed LoRA names, none unless a test adds some; the real list on this machine is never read."""

    names: list[str] = []
    monkeypatch.setattr(
        "src.learning.fixed_profile_proposals.installed_lora_names", lambda: tuple(names)
    )
    for module in (
        "src.learning.fixed_profile_proposals",
        "src.image_backends.forge_klein_lora",
        "src.image_backends.comfy_qwen_image_lora",
        "src.learning.model_policy_service",
        "src.image_backends.exact_model_profile",
        "src.pipeline.compile_evidence",
    ):
        monkeypatch.setattr(f"{module}.RegistryLoraResolver", _Loras, raising=False)
    return names


def _finished(proposal_id: str) -> ExperimentView:
    return ExperimentView(
        experiment_id=proposal_id,
        state="completed",
        study_type="controlled_variable",
        stage="txt2img",
        variable="steps",
        values=(),
        model_sha="",
        model_family="",
        proposal_id=proposal_id,
        fixed_digest="",
        prompt_context="",
        variants=(),
    )


@pytest.mark.parametrize(
    ("kind", "values"), [(IDEOGRAM, [20, 12, 48]), (FLUX, [20, 40]), (QWEN20, [8, 20])]
)
def test_a_profile_with_step_choices_gets_a_steps_test_inside_them(kind, values):
    context = _case(kind)
    plan = EvidenceProposalPlanner().plan(context)
    assert [p.document["values"] for p in plan.proposals] == [values] * len(TEST_SEEDS)
    assert [p.document["seed_policy"]["requested_base_seed"] for p in plan.proposals] == list(
        TEST_SEEDS
    )
    assert all(p.runnable and p.document["variable"] == "steps" for p in plan.proposals)
    [action] = _actions(context)
    assert action.kind == "run_experiment"
    assert action.target_id == plan.proposals[0].proposal_id
    assert action.workload_map()["images_to_generate"] == len(values)


def test_the_model_list_row_never_calls_open_steps_fixed():
    context = _case(IDEOGRAM)
    [gap] = evidence_gaps(context.catalog, context.target)
    assert "its step count can be compared" in gap.reason


def test_the_next_seed_follows_a_finished_one_even_after_the_model_list_changed():
    context = _case(IDEOGRAM)
    ids = [p.proposal_id for p in EvidenceProposalPlanner().plan(context).proposals]
    later = replace(
        context, resources={**context.resources, "models": [*context.resources["models"], "new"]}
    )
    assert _actions(later, [_finished(ids[0])])[0].target_id == ids[1]
    done = _actions(later, [_finished(i) for i in ids])
    assert [a.kind for a in done] == ["no_safe_experiment"]


@pytest.mark.parametrize(
    ("profile", "words"),
    [
        (KLEIN_COMFY_PROFILE_V1, "only the seed and the prompt can change"),
        (KLEIN_COMFY_PROFILE_V3, "it does take a LoRA"),
        (latest_zimage_profile(None), "profile fixes its sampler, scheduler, steps and CFG"),
    ],
)
def test_a_fully_fixed_profile_gets_the_true_reason(profile, words):
    context = _context(policy_for_profile(profile), "any.safetensors")
    [action] = _actions(context)
    assert action.kind == "no_safe_experiment"
    assert words in action.reasons[0]
    assert action.reasons[0] in action.blockers


def test_an_untested_model_says_it_can_be_tried():
    context = _context(flux_refused_policy("flux2_klein_9b"), "nine.safetensors", FILE_SHA)
    [action] = _actions(context)
    assert "has not been tested here. It can be tried" in action.reasons[0]


def test_an_unknown_file_still_gets_the_identity_step():
    resolver = ModelIdentityResolver(
        family_lookup=lambda _name: None, sha_lookup=lambda _name: None
    )
    context = replace(_case(FLUX), target=resolver.resolve("mystery.safetensors"))
    assert [a.kind for a in _actions(context)] == ["resolve_identity", "no_safe_experiment"]


def test_a_structural_profile_without_verified_bytes_still_asks_for_them():
    context = _context(policy_for_profile(FLUX1_DEV_PROFILE_V3), "dev.gguf", None)
    assert _actions(context)[0].kind == "resolve_identity"


OFFERS = "src.image_backends.model_backend_routing.offered_backend_models"


@pytest.mark.parametrize("kind", [IDEOGRAM, QWEN20])
def test_a_model_with_its_own_runtime_needs_no_webui_list_entry(kind, monkeypatch):
    context = _case(kind)
    name = context.resources["models"][0]
    monkeypatch.setattr(OFFERS, lambda: (("Shown name", name),))
    webui_only = replace(context, resources={**context.resources, "models": ["other"]})
    assert _actions(webui_only)[0].kind == "run_experiment"


def test_a_missing_file_or_an_active_lora_blocks_the_test_and_says_so(monkeypatch):
    monkeypatch.setattr(OFFERS, lambda: ())
    context = _case(IDEOGRAM)
    gone = replace(context, resources={**context.resources, "models": []})
    [action] = _actions(gone)
    assert action.kind == "no_safe_experiment"
    assert any("not in the current model list" in text for text in action.blockers)
    baseline = copy.deepcopy(dict(context.baseline))
    baseline["txt2img"]["lora_strengths"] = [{"name": "x", "strength": 0.5, "enabled": True}]
    [action] = _actions(replace(context, baseline=baseline))
    assert any("LoRA switched on" in text for text in action.blockers)


def test_only_listed_values_open_a_restricted_control():
    context = _case(IDEOGRAM)
    capability = project_learning_capabilities(context.target.policy, "m", "txt2img")
    capability.require("Steps", [20, 48])
    for values in ((), [20, 21]):
        with pytest.raises(ValueError, match="restricted_control"):
            capability.require("Steps", values)


@pytest.mark.parametrize(
    ("kind", "lora"),
    [
        (IDEOGRAM, ""),
        (FLUX, ""),
        (QWEN20, ""),
        (IDEOGRAM, "ideogram-style"),
        (FLUX, "flux-style"),
        (QWEN20, "q20-style"),
    ],
)
def test_every_proposed_test_passes_admission_and_changes_nothing_else(
    kind, lora, tmp_path, monkeypatch, installed
):
    installed.extend([lora] if lora else [])
    raw = _case(kind)
    context = planning_context_for(  # the entry the PC window and the phone call
        raw.target.identity.display_name,
        raw.baseline,
        raw.resources,
        catalog=raw.catalog,
        resolver=SimpleNamespace(resolve=lambda _name: raw.target),
    )
    before = copy.deepcopy(context.baseline)
    monkeypatch.setattr(
        "src.generation_profiles.identity.ModelIdentityResolver",
        lambda: SimpleNamespace(resolve=lambda _name: context.target),
    )
    monkeypatch.setattr(  # the scan for the real model files; the profile's own value checks stay real
        "src.image_backends.comfy_image_readiness.check_installation",
        lambda *_a, **_k: SimpleNamespace(ready=True, summary=""),
    )
    service = QualificationBatchService(
        LearningExperimentStore(tmp_path / "experiments"),
        LearningExecutionController(LearningState(), None),
        compile_qualification_state,
    )
    plan = EvidenceProposalPlanner().plan(context)
    batch = service.prepare(plan, tuple(p.proposal_id for p in plan.proposals), context, PROMPT)
    seeds = TEST_SEEDS * (2 if lora else 1)
    assert len(batch.experiments) == len(seeds)
    for seed, proposal, entry in zip(seeds, plan.proposals, batch.experiments, strict=True):
        records = entry.records
        if proposal.document["variable"] == "steps":
            assert [r.config["txt2img"]["steps"] for r in records] == proposal.document["values"]
        else:
            assert [r.config["prompt"].split("<lora:")[1] for r in records] == [
                f"{lora}:0.5>",
                f"{lora}:1.0>",
            ]
            assert len({r.config["txt2img"]["steps"] for r in records}) == 1
        assert {r.seed for r in records} == {seed}
        assert {r.images_per_prompt for r in records} == {1}
        for record in records:
            validate_profile_njr(record)
            image = record.backend_options["image"]
            assert image["model_profile"] == context.target.policy.profile_ref
    assert context.baseline == before


def test_a_changed_profile_version_is_not_the_same_model():
    target = _case(IDEOGRAM).target.identity
    other = replace(target, exact_profile={**target.exact_profile, "version": 1})
    assert _same_model(target, target)
    assert not _same_model(target, other)


def _report(context):
    actions = build_actions(
        ActionInputs(
            context.target,
            EvidenceProposalPlanner().plan(context),
            (),
            {},
            {},
            (),
            None,
            "f" * 64,
        )
    )
    return SimpleNamespace(
        display_name="m",
        family="f",
        identity_verified=True,
        findings=(),
        preference=SimpleNamespace(groups=(), excluded=()),
        actions=actions,
        problems=(),
    )


@pytest.mark.parametrize("profile", [KLEIN_COMFY_PROFILE_V3, KLEIN_COMFY_PROFILE_V1])
def test_a_fixed_model_is_offered_a_lora_weight_test_only_when_it_takes_one(profile, installed):
    installed.extend(["klein-style", "xl-style"])
    context = _context(policy_for_profile(profile), "any.safetensors")
    plan = EvidenceProposalPlanner().plan(context)
    if profile is KLEIN_COMFY_PROFILE_V1:  # takes no LoRA: only the true reason
        assert [p.runnable for p in plan.proposals] == [False]
        return
    documents = [p.document for p in plan.proposals]
    assert [d["variable"] for d in documents] == ["lora_strength"] * len(TEST_SEEDS)
    assert documents[0]["values"] == [
        {"name": "klein-style", "weight": 0.5},
        {"name": "klein-style", "weight": 1.0},
    ]
    before = model_baseline(context.baseline, context.target)["txt2img"]
    for d in documents:
        section = d["baseline"]["txt2img"]
        for key in ("steps", "cfg_scale", "sampler_name", "scheduler"):
            assert section.get(key) == before.get(key)


def test_a_model_with_both_gets_a_steps_test_and_a_lora_weight_test(installed):
    installed.append("q20-style")
    actions = [a for a in _actions(_case(QWEN20)) if a.kind == "run_experiment"]
    assert [a.purpose.split(" alternatives ")[0] for a in actions] == [
        "Test steps",
        "Test LoRA weight",
    ]
    assert "(q20-style at 0.5, q20-style at 1)" in actions[1].purpose


@pytest.mark.parametrize(
    ("profile", "words"),
    [
        (KLEIN_COMFY_PROFILE_V1, "only the seed and the prompt can change"),
        (KLEIN_COMFY_PROFILE_V3, "none of the installed ones is known to fit it"),
        (latest_zimage_profile(None), "Learning cannot compare LoRA weights on it"),
    ],
)
def test_with_nothing_to_offer_the_pc_and_the_phone_give_the_same_reason(profile, words, installed):
    installed.append("xl-style")
    report = _report(_context(policy_for_profile(profile), "any.safetensors"))
    reason = build_view(report).status
    assert words in reason
    sent = phone_next.shown(report)
    assert sent["status"] == reason[:200]
    assert [c["why"] for c in sent["cards"]] == [reason[:200]]
    assert not any(c["ready"] for c in sent["cards"])
