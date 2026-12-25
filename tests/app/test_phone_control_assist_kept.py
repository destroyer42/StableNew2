"""PHONE-AI-RESULTS B: What next? says what the owner keeps with the picture's model (invented evidence only)."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from src.ai_assist import framing
from src.app.phone_control import assist_kept, learned
from src.learning import learning_digest as ld
from src.learning.decision_rates import (
    FACTOR_BATCH,
    FACTOR_LORA,
    FACTOR_PACK,
    FACTOR_STEPS,
)
from src.review import ai_looks
from tests.app.test_phone_control_assist import (
    BASE_LINES,
    SEEN_LINE,
    AssistEnv,
    FakeHost,
    answered,
    save_look,
)
from tests.learning_v2.test_learning_digest_loop1 import Evidence

MODEL = "Meadowlark_V2"
_START = "Used what you keep with this model: "
_END = " (a tendency, not proof)"


@pytest.fixture(autouse=True)
def nothing_held(monkeypatch):
    monkeypatch.setattr(assist_kept, "_held", ("", ()))


@pytest.fixture
def picture(monkeypatch):
    """What the picture records beside its prompts: the model and scheduler a rework of it uses."""

    recorded = {"model": f"{MODEL}.safetensors", "generation": {"scheduler": "Karras"}}
    plain = FakeHost.image_baseline
    monkeypatch.setattr(
        FakeHost, "image_baseline", lambda self, path: {**plain(self, path), **recorded}
    )
    return recorded


@pytest.fixture
def env(tmp_path, picture):
    environment = AssistEnv(tmp_path)
    environment.pair()
    yield environment
    environment.close()


def finding(factor, value, signals=(("kept", 1),), model=MODEL) -> ld.DigestFinding:
    return ld.DigestFinding(
        f"fnd-{factor}-{value}",
        ld.CLASS_OBSERVATIONAL,
        f"option:{value}",
        "a statement nobody sends",
        "f" * 24,
        "a limitation",
        model,
        factor,
        value,
        signals,
    )


def hold(env, *findings) -> None:
    assist_kept.hold(env.records, findings)


def asked(env, target="aspect_ratio", **params):
    env.acks_for(env.ask(target=target, **params))
    return env.ai.requests[-1]


def used(env, record) -> list[str]:
    return answered(env, record)["receipt"]["action_summary"]["lines"][len(BASE_LINES) :]


def test_what_you_keep_with_this_model_goes_in_as_closed_values_and_the_answer_says_so(env):
    hold(
        env,
        finding("Sampler", "Euler a / Karras", (("kept", 1), ("favourites", -1))),
        finding("Steps", "30", (("kept", -1),)),
        finding("cfg_scale", 5.0, (("rated", 1),)),
    )
    record = env.ask(target="aspect_ratio")
    env.acks_for(record)

    [request] = env.ai.requests
    assert request.kept_settings == (
        ("sampler", "Euler a", ("kept_more", "favourite_less")),
        ("cfg", "5", ("rated_higher",)),
        ("steps", "30", ("kept_less",)),
    ), "what did better comes first"
    text = framing.render_prompt(request)
    assert "OPERATOR_KEPT: cfg | 5 | rated higher in a test" in text
    assert "It is a tendency and not proof." in text
    assert used(env, record) == [
        f"{_START}sampler Euler a kept more often and made a favourite less often; "
        f"CFG 5 rated higher in a test; 30 steps kept less often{_END}"
    ]


def test_a_saved_finding_and_what_you_keep_are_said_on_lines_of_their_own(env, monkeypatch):
    monkeypatch.setattr(ai_looks, "is_held_back", lambda _digest: False)
    save_look(env)
    hold(env, finding("Steps", "30"))
    record = env.ask(target="aspect_ratio")
    env.acks_for(record)

    assert used(env, record) == [SEEN_LINE, f"{_START}30 steps kept more often{_END}"]


def test_more_than_fit_keeps_six_and_every_line_stays_short(env):
    hold(env, *(finding("Steps", str(steps), (("kept", 1),)) for steps in range(20, 29)))
    record = env.ask(target="aspect_ratio")

    env.acks_for(record)
    lines = used(env, record)

    assert len(env.ai.requests[0].kept_settings) == 6
    assert len(lines) > 1 and all(len(line) <= 200 and line.startswith(_START) for line in lines)


@pytest.mark.parametrize(
    "case",
    [
        "another model",
        "not enough yet",
        "another scheduler",
        "outside the form's range",
        "not a listed sampler",
        "not a setting",
        "no model recorded",
        "unreadable",
        "another form",
        "another records file",
    ],
)
def test_nothing_to_say_leaves_the_question_as_it_was(env, picture, tmp_path, case):
    target = "another_model" if case == "another form" else "aspect_ratio"
    before = asked(env, target)
    found = {
        "another model": finding("Steps", "30", model="Kingfisher"),
        "not enough yet": finding("Steps", "30", signals=()),
        "another scheduler": finding("Sampler", "Euler a / Exponential"),
        "outside the form's range": finding("Steps", "500"),
        "not a listed sampler": finding("sampler_name", "Heun"),
        "not a setting": finding("vae", "some.safetensors"),
    }.get(case, finding("Steps", "30"))
    if case == "another records file":
        assist_kept.hold(tmp_path / "other.jsonl", [found])
    else:
        hold(env, found)
    if case == "no model recorded":
        picture["model"] = None
    if case == "unreadable":
        picture["generation"] = "not a mapping"
    env.ai.requests.clear()
    env.ticks.now += 3600

    after = asked(env, target)

    assert after.kept_settings == ()
    assert replace(after, request_id="x") == replace(before, request_id="x")
    assert after.digest() == before.digest()
    assert "OPERATOR_KEPT" not in framing.render_prompt(after)


def test_a_clip_reads_nothing(env, tmp_path):
    hold(env, finding("Steps", "30"))
    context = SimpleNamespace(host=FakeHost(), records_path=env.records)
    specs = {"steps": {"kind": "integer", "min": 4, "max": 80}}

    read = lambda path: assist_kept.kept_settings(context, "prompt_edit", path, specs)  # noqa: E731

    assert read(env.image) == (("steps", "30", ("kept_more",)),)
    assert read(tmp_path / "clip.mp4") == ()


def test_names_in_the_evidence_never_reach_the_question(env):
    evidence = (
        Evidence()
        .add(
            MODEL,
            40,
            60,
            factors={
                FACTOR_STEPS: ("20",),
                FACTOR_LORA: ("quillwork @ 1",),
                FACTOR_PACK: ("Orchard Pack",),
                FACTOR_BATCH: ("tuesday-batch",),
                "Slot: pose": ("kneeling heron",),
            },
        )
        .add(
            MODEL,
            90,
            10,
            factors={
                FACTOR_STEPS: ("30",),
                FACTOR_LORA: ("saltmarsh @ 1",),
                FACTOR_PACK: ("Harbour Pack",),
                FACTOR_BATCH: ("friday-batch",),
                "Slot: pose": ("diving tern",),
            },
        )
    )
    digest = ld.build_digest(evidence.inputs())
    assert any("quillwork" in found.statement for found in digest.findings)
    hold(env, *digest.findings)
    record = env.ask(target="aspect_ratio")
    env.acks_for(record)

    [request] = env.ai.requests
    assert [entry[:2] for entry in request.kept_settings] == [("steps", "30"), ("steps", "20")]
    said = framing.render_prompt(request) + " ".join(used(env, record))
    for name in ("meadowlark", "quillwork", "saltmarsh", "pack", "batch", "kneeling", "tern"):
        assert name not in said.lower()


def test_what_is_kept_is_fixed_when_the_question_is_built(env):
    hold(env, finding("Steps", "30"))
    record = env.ask(target="aspect_ratio")
    env.acks_for(record)
    hold(env, finding("Steps", "50"))

    assert used(env, record) == [f"{_START}30 steps kept more often{_END}"]
    assert len(env.ai.requests) == 1


def test_nothing_built_yet_adds_nothing_and_loads_nothing(env, monkeypatch):
    monkeypatch.setattr(ld, "load_digest", lambda *a, **k: pytest.fail("loaded the digest"))

    assert asked(env).kept_settings == ()


def test_only_what_next_takes_it(env):
    hold(env, finding("Steps", "30"))

    assert asked(env, "prompt_edit", ask="prompt_rewrite").kept_settings == ()


@pytest.mark.parametrize("open_work", [False, True])
def test_either_learned_section_holds_the_findings_it_built(env, tmp_path, monkeypatch, open_work):
    found = (finding("Steps", "30"),)
    loop = SimpleNamespace(
        records_path=env.records,
        experiments_root=None,
        load=lambda **_: SimpleNamespace(findings=found),
        without_start=lambda view: view,
        captured_inputs=lambda: "",
    )
    service = SimpleNamespace(store=SimpleNamespace(favorites=lambda: ()))
    context = SimpleNamespace(
        app=SimpleNamespace(generation_profiles=SimpleNamespace(service=service)),
        repository=None,
        ledger=None,
    )
    handler = SimpleNamespace(_loop=lambda _context: loop, _written=False)
    monkeypatch.setattr(learned.LearnedSectionSource, "_stamp", lambda *args: "one")
    monkeypatch.setattr(learned.LearnedSectionSource, "_section", lambda *args: "section")

    learned.LearnedSectionSource(context, handler, open_work=open_work)()

    assert assist_kept._held == (str(env.records), found)
