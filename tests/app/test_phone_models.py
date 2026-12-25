"""MODEL-PAGE part 3: the phone's model page as sections. Every name and figure here is made up."""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

import pytest

from src.app.phone_control import sections_models as sm
from src.app.phone_control.plan import ControlContext, SectionSource
from src.app.phone_control.sections import MAX_SECTION_BYTES, SectionPublisher, envelope
from src.app.review_gateway_protocol import encode_json, utc_now
from src.learning import model_facts as mf
from src.learning.model_run_history import FailureGroup

PHONE_FIXTURE = Path(__file__).parents[1] / "phone_e2e" / "model_pages_sections.json"
LIMIT = MAX_SECTION_BYTES - 512
SHA = "ab12" * 16


def _answer(*facts: mf.Fact) -> mf.Answer:
    return mf.Answer(tuple(facts))


def _rule(value, **claims) -> mf.Fact:
    note = mf.DATE_IN_APP
    return mf.Fact(value, mf.SOURCE_POLICY, date_note=note, joined_by="profile one", claims=claims)


def _full(name: str = "Alpha One") -> mf.ModelRecord:
    """A model every source says something about, two of them different things."""

    history, day = mf.SOURCE_HISTORY, "2026-03-04"
    rate = mf.KeepRate(40, 10, 3, False, "keeps more than the others", (("hands", 4),))
    group = FailureGroup(
        "Could not load D:\\Models\\My Files\\alpha.safetensors", 3, "2026-02-01", "2026-02-03", 20
    )
    speeds = [
        mf.Fact(
            mf.Speed(10.0 + n, f"stage {n}", 9.0, 12.5, "warm", "64 GB"),
            "model catalogue: bench",
            day,
        )
        for n in range(8)
    ]
    return mf.ModelRecord(
        key=name.lower(),
        name=name,
        sha256=SHA,
        paths=("D:\\Models\\My Files\\alpha.safetensors",),
        keep_rate=_answer(mf.Fact(rate, mf.SOURCE_DECISIONS, day, "last decision")),
        ratings=_answer(
            mf.Fact({"measure": "Hands", "result": "good", "score": 4.5}, "model catalogue: r", day)
        ),
        works=_answer(
            mf.Fact("Works", mf.SOURCE_VERDICT, day, claims={"runs": "yes"}),
            mf.Fact("Usually runs", history, day, "last run", claims={"runs": "yes"}),
        ),
        best_settings=_answer(
            _rule({"steps": 28}, steps="28"),
            _rule({"cfg_scale": 1.0}, cfg_scale="1"),
            mf.Fact(
                {"steps": 50, "adds": ("prompt text: a secret garden", "LoRA soft at 0.6")},
                "saved recipe, user: Mine",
                day,
                claims={"steps": "50"},
            ),
        ),
        settings_used=_answer(
            mf.Fact({"steps": (("28", 12), ("50", 2)), "size": (("1024x1024", 14),)}, history, day)
        ),
        speed=_answer(*speeds),
        features={"lora": _answer(_rule("yes, at most 4", lora="yes"))},
        failures=_answer(mf.Fact(group, history, "2026-02-03", "last time")),
        limits=_answer(
            _rule("steps is fixed at 28"), _rule("sampler_name must be one of euler, heun")
        ),
        family=_answer(_rule("sdxl", family="sdxl")),
    )


def _report(*models: mf.ModelRecord, **extra) -> mf.ModelFactsReport:
    return mf.ModelFactsReport(models, **extra)


def _said(entry: dict, ask: str) -> dict:
    return next(answer for answer in entry["answers"] if answer["ask"] == ask)


def phone_fixture() -> list[dict]:
    """What the phone's browser tests publish: a clash, a model nothing is known about, a family fact, few decisions."""

    family = mf.Fact("yes", mf.SOURCE_POLICY, date_note=mf.DATE_IN_APP, scope=mf.SCOPE_FAMILY)
    few = mf.Fact(mf.KeepRate(1, 1, 0, True), mf.SOURCE_DECISIONS, "2026-03-01", "last decision")
    most = mf.Fact(mf.KeepRate(95, 5, 0, False), mf.SOURCE_DECISIONS, "2026-03-02", "last decision")
    report = _report(
        _full(),
        mf.ModelRecord("beta", "Beta", features={"lora": _answer(family)}),
        mf.ModelRecord("gamma", "Gamma", keep_rate=_answer(few)),
        mf.ModelRecord("delta", "Delta", keep_rate=_answer(most)),
    )
    catalogue = {"models": [{"id": "m1", "name": "Alpha", "area": "image", "variant": "beta"}]}
    sections = sm.paged(sm.model_entries(report, catalogue), (), 6_000)
    return [{"name": section.name, "body": dict(section.body)} for section in sections]


def test_what_is_known_goes_with_its_source_and_day() -> None:
    (entry,) = sm.model_entries(_report(_full()))

    keep = _said(entry, "keep_rate")
    assert keep["state"] == "known"
    assert keep["facts"] == [
        {
            "text": "40 of 50 kept (80%); keeps more than the others; deleted for: hands (4)",
            "source": "keep and delete decisions",
            "when": "last decision 2026-03-04",
            "scope": "file",
        }
    ]
    assert entry["keep"] == {"kept": 40, "deleted": 10, "few": False}
    assert _said(entry, "ratings")["facts"][0]["text"] == "Hands: good (4.5)"
    used = _said(entry, "settings_used")["facts"][0]["text"]
    assert used == "Steps 28 (12 runs), 50 (2 runs); Size 1024x1024 (14 runs)"
    assert [fact["text"] for fact in _said(entry, "limits")["facts"]] == [
        "Sampler must be one of euler, heun"
    ]
    assert (
        "not seen since 2026-02-03, 20 completed runs"
        in _said(entry, "failures")["facts"][0]["text"]
    )
    speed = _said(entry, "speed")
    assert speed["facts"][0]["text"] == "10 s (9 to 12.5), stage 0, warm, PC memory 64 GB"
    assert (len(speed["facts"]), speed["more"]) == (sm.MAX_FACTS, 2)


def test_what_is_not_known_says_so_and_is_no_zero() -> None:
    (entry,) = sm.model_entries(_report(mf.ModelRecord("beta", "Beta")))

    assert "keep" not in entry
    assert {answer["state"] for answer in entry["answers"]} == {"not known"}
    assert not any(answer["facts"] for answer in entry["answers"])
    assert {"keep_rate", "best_settings", "speed", "lora", "failures"} <= {
        answer["ask"] for answer in entry["answers"]
    }


def test_a_clash_sends_both_sides_and_the_apps_rules_as_one_line() -> None:
    (entry,) = sm.model_entries(_report(_full()))

    best = _said(entry, "best_settings")
    assert best["state"] == "clash"
    assert [(fact["text"], fact["source"]) for fact in best["facts"]] == [
        ("Steps 28, CFG 1", "app rules for this model"),
        ("Steps 50; adds prompt text, LoRA soft at 0.6", "saved recipe, user: Mine"),
    ]
    assert entry["fixed"] == ["Steps", "CFG"]


def test_a_late_side_of_a_clash_is_not_cut_off() -> None:
    same = [mf.Fact("yes", f"source {n}", claims={"runs": "yes"}) for n in range(9)]
    other = mf.Fact("no", "source last", claims={"runs": "no"})

    sent = sm.answer("works", _answer(*same, other))

    assert sent["state"] == "clash"
    assert "source last" in {fact["source"] for fact in sent["facts"]}


def test_the_next_tests_of_a_model_go_with_its_page() -> None:
    tests = {"beta": {"status": "Ready", "cards": []}}

    sent = sm.model_entries(_report(mf.ModelRecord("beta", "Beta")), None, tests)
    other = sm.model_entries(_report(mf.ModelRecord("gamma", "Gamma")), None, tests)

    assert sent[0]["next"] == tests["beta"]
    assert "next" not in other[0]


def test_an_older_gateway_gets_the_pages_without_the_next_tests_and_the_gaps() -> None:
    tests = {"beta": {"status": "Ready", "cards": []}}
    entries = sm.model_entries(_report(mf.ModelRecord("beta", "Beta")), None, tests)
    page, head = sm.paged(entries, (), LIMIT, {"no_file": ["Alpha"]})

    old_page, old_head = sm.without_next_tests((page, head))

    assert "next" in page.body["models"][0] and "gaps" in head.body
    assert "next" not in old_page.body["models"][0] and "gaps" not in old_head.body
    assert old_page.body["copy"] == old_head.body["copy"] == head.body["copy"]
    old, new = sm.section_sources(ControlContext(), LIMIT)
    assert (old.feature, old.without) == (sm.FEATURE, sm.NEXT_FEATURE)
    assert new.feature == sm.NEXT_FEATURE  # one of the two is sent, never both


def test_two_files_of_one_name_are_two_pages() -> None:
    twins = [mf.ModelRecord("beta", "Beta", sha256=sha * 64) for sha in "ab"]

    assert [entry["id"] for entry in sm.model_entries(_report(*twins))] == ["beta", "beta (2)"]


@pytest.mark.parametrize(
    "text",
    [
        "Could not open C:\\Users\\someone\\My Models\\x.safetensors",
        "Could not open \\\\server\\share\\x.safetensors",
        "Could not open /home/someone/models/x.safetensors",
        "Could not open ~/models/x.safetensors",
        f"Digest {SHA} did not match",
        'Refused: {"prompt": "a secret garden", "steps": 3}',
        "Refused, negative_prompt=secret words",
    ],
)
def test_no_path_hash_or_prompt_word_leaves_the_pc(text: str) -> None:
    line = sm.said(text)

    assert not re.search(r"[\\/]|someone|server|safetensors|secret|garden|ab12", line)
    assert line.split()[0] in text


def test_a_full_record_carries_none_of_them() -> None:
    sent = json.dumps(phone_fixture())

    assert not re.search(r"Models|My Files|secret|ab12ab12", sent)


def test_eighty_models_fit_the_section_limits() -> None:
    entries = sm.model_entries(_report(*[_full(f"Model Number {n}") for n in range(80)]))
    sections = sm.paged(entries, ("The job history could not be read (OSError).",), LIMIT)

    *pages, head = sections
    assert (head.name, head.body["pages"], head.body["count"]) == ("model_pages", len(pages), 80)
    assert [entry["id"] for page in pages for entry in page.body["models"]] == [
        entry["id"] for entry in entries
    ]
    for section in sections:
        assert len(encode_json(envelope(section, utc_now()))) <= MAX_SECTION_BYTES
        assert section.body["copy"] == head.body["copy"]
    assert len(pages) <= 6  # about 3.4 KB a model that every source knows


def test_an_entry_of_the_catalogue_finds_its_model_by_the_records_own_rule() -> None:
    catalogue = {
        "models": [
            {"id": "one", "name": "First", "area": "image", "variant": "beta.safetensors"},
            {"id": "two", "name": "Second", "area": "image", "variant": "one"},
            {"id": "three", "name": "Unknown", "area": "image"},
            {"id": "four", "name": "beta", "area": "video"},
        ]
    }
    entries = sm.model_entries(_report(_full(), mf.ModelRecord("beta", "Beta")), catalogue)

    assert [entry["entries"] for entry in entries] == [["two"], ["one"]]


class Client:
    features = (sm.FEATURE,)

    def __init__(self) -> None:
        self.sent: list[tuple[str, dict]] = []

    def send_catalog_section(self, name: str, payload: dict) -> bool:
        self.sent.append((name, payload["body"]))
        return True


class Bench:
    def __init__(self, read) -> None:
        self.now = 0.0
        context = ControlContext(repository=object(), records_path=Path("records.jsonl"))
        self.source = sm.ModelPagesSource(context, LIMIT, read=read, clock=lambda: self.now)
        self.client = Client()
        due, seconds = self.source.due, sm.BUILD_SECONDS
        self.publisher = SectionPublisher(
            (SectionSource(self.source, seconds, due=due, feature=sm.FEATURE),)
        )

    def step(self, now: float) -> list[tuple[str, dict]]:
        self.now = now
        self.client.sent.clear()
        self.publisher.step(self.client, now)
        return list(self.client.sent)

    def finish(self) -> None:
        deadline = time.monotonic() + 10
        while not self.source.due():
            assert time.monotonic() < deadline
            time.sleep(0.005)


def test_the_first_read_is_on_a_worker_and_the_same_facts_are_not_sent_again() -> None:
    go, threads = threading.Event(), []

    def read(_cancel):
        go.wait(10)
        threads.append(threading.current_thread())
        return _report(_full(), read_at=f"moment {len(threads)}"), None

    bench = Bench(read)
    ((name, waiting),) = bench.step(0.0)
    assert (name, waiting["state"], waiting["pages"]) == ("model_pages", "reading", 0)
    assert bench.step(1.0) == []

    go.set()
    bench.finish()
    sent = bench.step(2.0)
    assert [name for name, _body in sent] == ["model_pages/0", "model_pages"]
    assert sent[-1][1]["state"] == "ready"
    assert bench.step(100.0) == []
    assert len(threads) == 1

    bench.step(601.0)  # the second read starts
    bench.finish()
    assert (
        bench.step(601.5) == []
    )  # at 602 the publisher sends everything once more, as for all sections
    assert len(threads) == 2
    assert threading.current_thread() not in threads


def test_a_read_that_fails_is_said_and_never_hides_the_last_good_pages() -> None:
    reports = [OSError("D:\\private"), _report(_full()), OSError("again")]

    def read(_cancel):
        found = reports.pop(0)
        if isinstance(found, Exception):
            raise found
        return found, None

    bench = Bench(read)
    states = []
    for start in (0.0, 1000.0, 2000.0):
        bench.step(start)
        bench.finish()
        bench.step(start + 1)
        states.append(bench.source()[-1].body["state"])
    assert states == ["failed", "ready", "ready"]


def test_without_a_job_repository_nothing_is_sent() -> None:
    assert sm.ModelPagesSource(ControlContext(), LIMIT)() == ()


def test_the_phone_browser_tests_use_what_this_code_sends() -> None:
    """The browser tests run without the app's packages, so they read its sections from a file kept in step here."""

    kept = json.loads(PHONE_FIXTURE.read_text(encoding="utf-8"))
    assert kept == phone_fixture()
