"""The AI Assist replay tool (ASSIST-FIX): counts only, no network without the owner's approval."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.ai_assist import framing, validators
from src.ai_assist.contracts import (
    SUGGESTION_SCHEMA_ID,
    AssistOutcome,
    AssistRequest,
    SuggestionKind,
)
from src.ai_assist.remote_preview import DEFAULT_MODEL, ENDPOINT, RUNTIME_VERSION, RemoteApproval
from src.app.phone_control import assist_say
from tools import ai_assist_replay as replay

pytestmark = pytest.mark.tool_nightly

CANARY = "zzcanary"
IDENTITY = RemoteApproval(ENDPOINT, DEFAULT_MODEL, "0" * 64, RUNTIME_VERSION)


def event(kind="slot_variety", outcome="suggestion", reason="", **more):
    return {"kind": kind, "outcome": outcome, "reason": reason, "provider": "remote", **more}


EVENTS = [
    *[event() for _ in range(6)],
    event(outcome="refused_by_model", reason="status_refused"),
    event(outcome="malformed", reason="not_json"),
    event("plan_proposal", "malformed", "target_not_in_closed_list"),
    event(outcome="generation_active", reason="generation_running"),
]


def packs(folder: Path) -> Path:
    document = {
        "schema_version": 1,
        "pack_data": {
            "slots": [
                {"index": 0, "text": f"{CANARY} barn in a field, soft light", "negative": ""}
            ],
            "matrix": {
                "enabled": True,
                "slots": [{"name": "lighting", "values": [f"{CANARY} glow"]}],
            },
        },
        "preset_data": {},
    }
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "one.json").write_text(json.dumps(document), encoding="utf-8")
    return folder


def test_score_counts_rates_over_all_and_over_answered_requests() -> None:
    report = replay.score(EVENTS)["all"]
    assert (report["requests"], report["answered"]) == (10, 9)
    assert report["refused_pct_of_all"] == 10.0 and report["malformed_pct_of_all"] == 20.0
    assert report["malformed_pct_of_answered"] == 22.2


def test_offline_reports_both_ends_and_leaves_infrastructure_outcomes_alone() -> None:
    report = replay.offline(EVENTS)
    best, worst = report["after_if_model_complies"], report["after_if_model_repeats"]
    assert best["outcomes"] == {"generation_active": 1, "suggestion": 9}
    assert worst["outcomes"] == report["before"]["outcomes"]


def test_live_without_approval_sends_nothing_and_prints_no_prompt_text(
    tmp_path, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(replay, "run_live", lambda *a, **k: (_ for _ in ()).throw(AssertionError()))
    assert replay.main(["live", "--packs", str(packs(tmp_path / "p")), "--limit", "2"]) == 0
    printed = capsys.readouterr().out
    assert "nothing was sent" in printed and CANARY not in printed


def test_live_arms_send_the_two_contracts_and_report_counts_only(tmp_path) -> None:
    worker = replay._ScriptedWorker(IDENTITY)
    bodies: list[dict] = []
    refusal = json.dumps(
        {"schema": "ai_assist.suggestion/1", "status": "refused", "refusal_reason": CANARY}
    )
    answer = replay.fixture_answer(
        replay.synthetic_request(SuggestionKind.SLOT_VARIETY, "a"), "suggestion", ""
    )

    def transport(path, body, token, timeout, limit):
        if path == "/api/generate":
            bodies.append(json.loads(body))
            worker.script = [(refusal, "stop") if "oneOf" in bodies[-1]["format"] else answer]
        return worker(path, body, token, timeout, limit)

    cases = replay.build_cases(packs(tmp_path / "p"), {SuggestionKind.SLOT_VARIETY: 1})
    report = replay.run_live(cases, IDENTITY, transport=transport)
    assert report["before"]["outcomes"] == {"refused_by_model": 1}
    assert report["after"]["outcomes"] == {"suggestion": 1}
    before, after = bodies
    assert "ai_assist.frame/1" in before["prompt"] and 'status to "refused"' in before["prompt"]
    assert "refus" not in after["prompt"].lower() and "oneOf" not in after["format"]
    assert CANARY not in json.dumps(report)


def test_the_previous_prompt_matches_the_frame_before_this_change() -> None:
    """Pins the before arm to the shipped ASSIST-FIX parent, without needing Git history at run time."""

    request = AssistRequest("p", SuggestionKind.TARGET_FIT_ADVICE, "a barn", allowed_targets=("m",))
    old = replay.previous_prompt(framing.render_prompt(request))
    assert (
        'For a suggestion, set status to "ok" and use the schema id and kind given above. Set target to one exact '
        'identifier from Allowed targets. If you cannot or will not help, set status to "refused" and provide a '
        "short refusal_reason.\n"
    ) in old
    assert old.endswith(framing.render_prompt(request).split(framing.BEGIN_MARKER)[1])


def test_motion_cases_run_on_the_current_contract_only(tmp_path) -> None:
    from PIL import Image

    Image.new("RGB", (64, 64), (1, 2, 3)).save(tmp_path / "still.png")
    cases = replay.motion_cases([tmp_path / "still.png"], repeats=2)
    worker = replay._ScriptedWorker(IDENTITY)
    worker.script = [
        (
            json.dumps(
                {
                    "schema": "ai_assist.suggestion/1",
                    "status": "ok",
                    "kind": "motion_phrase",
                    "phrase": "slow pan",
                }
            ),
            "stop",
        )
    ]
    report = replay.run_live(cases, IDENTITY, transport=worker)
    assert report["motion"]["outcomes"] == {"suggestion": 2}
    assert report["before"]["requests"] == report["after"]["requests"] == 0


def test_a_candidate_model_is_measured_without_approving_it() -> None:
    request = replay.synthetic_request(SuggestionKind.SLOT_VARIETY, "a")
    candidate = "sha256-" + "1" * 64 + ":local"
    sent: list[str] = []

    def worker(path, body, token, timeout, limit):
        if path == "/api/tags":
            model = {"name": "other:4B", "digest": "1" * 64}
            return 200, json.dumps({"models": [model]}).encode()
        sent.append(json.loads(body)["model"])
        answer, done = replay.fixture_answer(request, "suggestion", "")
        return 200, json.dumps({"model": sent[-1], "response": answer, "done": done}).encode()

    assert replay.candidate_reference("other:4b", worker) == candidate
    send = replay.candidate_transport(IDENTITY.model_reference, candidate, worker)
    body = json.dumps({"model": IDENTITY.model_reference}).encode()
    status, raw = send("/api/generate", body, None, 1.0, 1000)
    assert sent == [candidate] and json.loads(raw)["model"] == IDENTITY.model_reference


def test_the_phone_action_sentences_are_the_questions_the_pc_would_ask() -> None:
    cases = replay.action_cases()

    assert len(cases) >= 40 and len({case_id for case_id, _request, _expected in cases}) == len(
        cases
    )
    offered = {name for _id, request, _expected in cases for name, _line in request.action_lines}
    assert {expected for _id, _request, expected in cases} == offered, "every action has a sentence"
    assert all(request.kind is SuggestionKind.PHONE_ACTION for _id, request, _expected in cases)


def test_scoring_counts_the_right_picks_and_the_two_kinds_of_miss() -> None:
    cases = replay.action_cases()
    expected = {request.request_id: wanted for _id, request, wanted in cases}

    def ask(request: AssistRequest) -> AssistOutcome:
        wanted = expected[request.request_id]
        picked = {"replay-n01": "fix_face", "replay-p01": "none"}.get(request.request_id, wanted)
        answer = {
            "schema": SUGGESTION_SCHEMA_ID,
            "status": "ok",
            "kind": "phone_action",
            "action": picked,
        }
        checked = validators.validate_output(json.dumps(answer), request)
        return AssistOutcome(checked.code, request.request_id, suggestion=checked.suggestion)

    report = replay.run_actions(cases, ask)

    assert (report["answered"], report["right"]) == (len(cases), len(cases) - 2)
    assert report["picked_an_action_instead_of_none"] == 1
    assert report["said_none_instead_of_an_action"] == 1
    assert [row["id"] for row in report["wrong"]] == ["p01", "n01"]


def test_the_setting_sentences_ask_about_a_first_run() -> None:
    cases = replay.setting_cases()
    exact = [case for case in cases if not case.fills]

    assert len([case for case in exact if not case.wanted]) >= 5, "several name none"
    assert len([case for case in exact if case.wanted]) >= 5
    assert all(case.request.first_run and case.request.setting_lines for case in cases)
    assert all(case.request.done_by == assist_say.DONE_BY[case.action] for case in cases)


def test_the_clip_forms_are_asked_about_as_the_app_offers_them() -> None:
    cases = {case.case_id: case for case in replay.setting_cases() if case.fills}
    offered = {
        case.action: {key for key, _line in case.request.setting_lines} for case in cases.values()
    }

    assert set(offered) == {"make_video", "rerun_clip", "continue_clip"}
    assert {"motion", "duration_seconds", "negative"} <= offered["make_video"]
    assert {"motion", "more_motion", "less_motion"} <= offered["rerun_clip"]
    assert "duration_seconds" in offered["continue_clip"]
    # A words box that only adds to recorded words is not offered where nothing is recorded.
    assert "prompt" not in offered["make_video"] | offered["rerun_clip"] | offered["continue_clip"]
    assert cases["p02"].request.positive_text and not cases["c04"].request.positive_text


def _answers(keys_by_id: dict[str, tuple[frozenset[str], str]]):
    """A model that answers each question with these keys. The first entry quotes the second item and each later one
    a shorter tail of it, since one quote asks for one setting; a words setting is answered in the quoted words."""

    def ask(request: AssistRequest) -> AssistOutcome:
        keys, quote = keys_by_id[request.request_id]
        spoken = quote.split()
        entries = []
        for number, key in enumerate(sorted(keys)):
            part = " ".join(spoken[number:])
            value = part if key in _WORD_KEYS else _VALUES.get(key, "1")
            entries.append({"quote": part, "key": key, "value": value, "why": "Asked for."})
        answer = {
            "schema": SUGGESTION_SCHEMA_ID,
            "status": "ok",
            "kind": "rework_advice",
            "advice": entries,
        }
        checked = validators.validate_output(json.dumps(answer), request)
        return AssistOutcome(checked.code, request.request_id, suggestion=checked.suggestion)

    return ask


#: A value each setting takes where "1" is not one, and the settings whose value is words.
_VALUES = {"less_motion": "on", "duration_seconds": "5"}
_WORD_KEYS = frozenset({"motion", "prompt_extra"})


def test_scoring_the_settings_counts_what_was_added_and_what_was_missed() -> None:
    cases = [case for case in replay.setting_cases() if not case.fills]
    given = {case.request.request_id: (case.wanted, case.request.goal_text) for case in cases}
    given["replay-set-p04"] = (
        frozenset({"ad_cfg"}),
        given["replay-set-p04"][1],
    )  # added, shown too
    given["replay-set-p06"] = (frozenset({"ad_hands_confidence"}), "words it never said")
    given["replay-set-s01"] = (frozenset(), "")

    report = replay.run_settings(cases, _answers(given))

    assert report["answered"] == len(cases)
    model, shown = report["model"], report["shown"]
    assert (model["right"], model["added_unasked"], model["missed"]) == (len(cases) - 3, 2, 1)
    assert (shown["right"], shown["added_unasked"], shown["missed"]) == (len(cases) - 2, 1, 1)
    assert [row["id"] for row in model["wrong"]] == ["p04", "p06", "s01"]
    assert [row["id"] for row in shown["wrong"]] == ["p04", "s01"]


def test_a_fills_case_needs_one_of_its_settings_and_no_other() -> None:
    cases = [case for case in replay.setting_cases() if case.fills]
    given = {
        case.request.request_id: (frozenset({min(case.wanted)}), case.request.goal_text)
        for case in cases
    }
    given["replay-set-p02"] = (frozenset(), "")  # nothing filled: missed
    given["replay-set-c04"] = (
        frozenset({"motion", "duration_seconds"}),
        given["replay-set-c04"][1],
    )
    given["replay-set-c05"] = (frozenset({"less_motion"}), "words it never said")

    report = replay.run_settings(cases, _answers(given))

    model, shown = report["model"], report["shown"]
    assert (model["right"], model["added_unasked"], model["missed"]) == (len(cases) - 2, 1, 1)
    assert (shown["right"], shown["added_unasked"], shown["missed"]) == (len(cases) - 3, 1, 2)
    assert model["wrong"] == [
        {"id": "p02", "keys": [], "added": [], "missed": ["motion"]},
        {
            "id": "c04",
            "keys": ["duration_seconds", "motion"],
            "added": ["duration_seconds"],
            "missed": [],
        },
    ]
    assert [row["id"] for row in shown["wrong"]] == ["p02", "c04", "c05"]


@pytest.mark.parametrize(
    ("case", "why"),
    [
        ({"expected": "prompt_tweak", "fills": ["positive"]}, "no settings form"),
        ({"expected": "make_video", "fills": ["prompt"]}, "does not offer"),
        ({"expected": "make_video", "fills": []}, "names no setting"),
        ({"expected": "fix_face", "fills": ["ad_cfg"], "settings": []}, "not both"),
    ],
)
def test_a_case_the_app_could_not_be_asked_about_is_refused(tmp_path, case, why) -> None:
    path = tmp_path / "cases.json"
    path.write_text(json.dumps({"cases": [{"id": "x1", "said": "words", **case}]}), "utf-8")

    with pytest.raises(ValueError, match=why):
        replay.setting_cases(path)


def test_the_actions_command_sends_nothing_without_approval(capsys) -> None:
    assert replay.main(["actions"]) == 0
    assert "Plan only" in capsys.readouterr().out
