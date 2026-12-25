"""MODEL-PAGE part 1: the facts of one model. Everything here is made up."""

from __future__ import annotations

import json
import subprocess
import sys
from types import SimpleNamespace

import pytest

from src.analytics.model_catalogue import empty_catalogue
from src.image_backends.flux_refused_policy import flux_refused_policy
from src.image_backends.model_policy import (
    sdxl_policy_with_evidence,
    unclassified_policy,
)
from src.learning import model_facts as mf
from src.learning.decision_rates import Decision, JobFacts
from src.learning.model_facts_reader import ModelFactsReader, library_files, saved_recipe
from src.learning.model_run_history import FailureGroup, RunRow, summarize_runs
from src.learning.probe_verdict import ProbeVerdict, VerdictStore

SHA_A, SHA_B = "a" * 64, "b" * 64


def _file(name="alpha.safetensors", sha=SHA_A, **extra) -> mf.LibraryFile:
    return mf.LibraryFile(name, sha, (f"/models/{name}",), **extra)


def _snapshot(model: str, **stage) -> dict:
    return {
        "normalized_job": {
            "stages": [{"stage_type": "txt2img", "model": model, "steps": 20, **stage}]
        }
    }


def _run(status: str, when: str | None, model="alpha", error=None) -> RunRow:
    return RunRow(status, when, when, json.dumps(_snapshot(model)), error)


def _catalogue(entries=(), **rows) -> dict:
    doc = empty_catalogue("2026-12-21T10:00:00")
    base = {"area": "image", "origins": ["ours"], "source": "sheet"}
    doc["models"] = [{**base, **entry} for entry in entries]
    for key, listed in rows.items():
        doc[key] = [
            {"id": f"{key}-{index}", "area": "image", "origin": "ours", "source": "sheet", **row}
            for index, row in enumerate(listed)
        ]
    return doc


def _build(**sources) -> mf.ModelFactsReport:
    return mf.build_model_facts(mf.Sources(**sources))


def _one(**sources) -> mf.ModelRecord:
    sources.setdefault("library", [_file()])
    (model,) = _build(**sources).models
    return model


def _values(answer: mf.Answer) -> list:
    return [fact.value for fact in answer.facts]


# -- not known ----------------------------------------------------------------------------------------------------


def test_a_model_no_source_mentions_is_not_known_everywhere_and_never_zero():
    model = _one(policy_for=lambda _name: unclassified_policy())
    for name in ("works", "keep_rate", "best_settings", "speed", "failures", "limits", "family"):
        answer = getattr(model, name)
        assert answer.state == mf.NOT_KNOWN and answer.facts == (), name
    assert model.lora.state == mf.NOT_KNOWN  # allowed but unverified is no claim


def test_a_timing_listed_as_not_measured_is_not_a_fact():
    entry = {"id": "image:x", "name": "X", "variant": "alpha"}
    doc = _catalogue([entry], timings=[{"model_id": "image:x", "stage": "t", "seconds": None}])
    assert _one(catalogue=doc).speed.state == mf.NOT_KNOWN


# -- joining ------------------------------------------------------------------------------------------------------


def test_history_joins_by_any_spelling_of_the_file_name():
    runs = summarize_runs(
        [_run("completed", "2026-12-01T10:00:00Z", "sdxl\\Alpha.safetensors [a1b2c3d4]")]
    )
    model = _one(history=runs)
    fact = model.works.facts[0]
    assert (fact.source, fact.date, fact.scope) == (mf.SOURCE_HISTORY, "2026-12-01", mf.SCOPE_FILE)
    assert dict(model.settings_used.facts[0].value)["steps"] == (("20", 1),)


def test_a_name_two_different_files_share_is_not_shown_as_about_this_file():
    runs = summarize_runs([_run("completed", "2026-12-01T10:00:00Z")])
    report = _build(library=[_file(), _file(sha=SHA_B)], history=runs)
    assert [m.works.facts[0].scope for m in report.models] == [mf.SCOPE_SHARED_NAME] * 2
    assert all(m.works.about_family_only for m in report.models)
    assert len(report.find("alpha")) == 2 and report.find(SHA_B)[0].sha256 == SHA_B


def test_a_verdict_joins_by_the_bytes_and_not_by_the_name():
    verdict = ProbeVerdict(
        SHA_B, "alpha", "works", "pony", "30 steps", recorded_at="2026-12-02T01:00:00"
    )
    report = _build(
        library=[_file(), _file("renamed.safetensors", SHA_B)], verdicts={SHA_B: verdict}
    )
    alpha, renamed = report.models
    assert alpha.works.state == mf.NOT_KNOWN
    assert _values(renamed.works) == ["Works"] and renamed.works.facts[0].date == "2026-12-02"
    assert _values(renamed.best_settings) == ["30 steps"]


def test_a_verdict_counts_for_both_names_of_the_same_bytes():
    verdict = ProbeVerdict(SHA_A, "alpha", "works")
    report = _build(library=[_file(), _file("copy.safetensors")], verdicts={SHA_A: verdict})
    assert [m.works.state for m in report.models] == [mf.KNOWN] * 2 and not report.unjoined


def test_the_catalogue_joins_by_a_file_name_in_the_entry():
    entry = {
        "id": "image:x",
        "name": "X",
        "variant": "alpha (12 GB), profile v7",
        "pros": ["Fast."],
    }
    timing = {
        "model_id": "image:x",
        "stage": "1024",
        "seconds": 4.5,
        "date": "2026-12-03",
        "host": "64 GB",
    }
    model = _one(catalogue=_catalogue([entry], timings=[timing]))
    (fact,) = model.speed.facts
    assert (fact.value.seconds, fact.value.host, fact.date) == (4.5, "64 GB", "2026-12-03")
    assert fact.scope == mf.SCOPE_FILE and "file name" in fact.joined_by
    assert _values(model.pros) == ["Fast."]


def test_the_catalogue_joins_by_an_exact_profile_in_the_entry():
    policy = _klein_policy()
    entry = {
        "id": "image:k",
        "name": "K",
        "variant": f"profile {policy.profile_ref['id']} v2",
        "cons": ["c"],
    }
    model = _one(
        library=[_file("other.safetensors")],
        policy_for=lambda _n: policy,
        catalogue=_catalogue([entry]),
    )
    assert model.cons.facts[0].scope == mf.SCOPE_FILE and "profile" in model.cons.facts[0].joined_by


def test_the_catalogue_joins_by_the_written_name_rule_last():
    entry = {"id": "image:sdxl-hades", "name": "SDXL Hades checkpoint", "cons": ["c"]}
    report = _build(
        library=[_file("realHades_v3.safetensors"), _file("beta.safetensors", SHA_B)],
        catalogue=_catalogue([entry]),
    )
    beta, hades = report.models
    assert hades.cons.facts[0].scope == mf.SCOPE_FILE and beta.cons.state == mf.NOT_KNOWN


def test_an_entry_that_fits_two_files_is_about_the_group():
    entry = {"id": "image:sdxl-hades", "name": "SDXL Hades checkpoint", "cons": ["c"]}
    files = [_file("hades_v3.safetensors"), _file("hades_v4.safetensors", SHA_B)]
    report = _build(library=files, catalogue=_catalogue([entry]))
    assert all(m.cons.about_family_only for m in report.models)


def test_a_family_entry_is_marked_as_about_the_family():
    entry = {"id": "image:sdxl", "name": "SDXL family", "variant": "alpha and others"}
    timing = {"model_id": "image:sdxl", "stage": "1024", "seconds": 9.0}
    policies = {"alpha.safetensors": sdxl_policy_with_evidence("registry_evidence")}
    report = _build(
        library=[_file(), _file("beta.safetensors", SHA_B)],
        policy_for=policies.get,
        catalogue=_catalogue([entry], timings=[timing]),
    )
    alpha, beta = report.models
    assert alpha.speed.facts[0].scope == mf.SCOPE_FAMILY and alpha.speed.about_family_only
    assert beta.speed.state == mf.NOT_KNOWN


def test_what_fits_no_file_is_listed():
    report = _build(
        library=[_file()],
        history=summarize_runs([_run("completed", "2026-12-01T10:00:00Z", "gone")]),
        verdicts={SHA_B: ProbeVerdict(SHA_B, "lost", "works")},
        decisions=[
            Decision("1", "retain", job_id="j", model="old"),
            Decision("2", "retain", job_id="missing"),
        ],
        jobs={"j": JobFacts("old", "Old")},
        catalogue=_catalogue(
            [{"id": "image:none", "name": "Nothing here"}],
            timings=[{"model_id": None, "model_name": "stray", "stage": "s", "seconds": 1.0}],
        ),
    )
    listed = {(item.source, item.name) for item in report.unjoined}
    assert listed == {
        (mf.SOURCE_HISTORY, "gone"),
        (mf.SOURCE_VERDICT, "lost"),
        (mf.SOURCE_DECISIONS, "Old"),
        (mf.SOURCE_DECISIONS, ""),
        (mf.SOURCE_CATALOGUE, "Nothing here"),
        (mf.SOURCE_CATALOGUE, "stray"),
    }


def _klein_policy():
    from src.image_backends.forge_klein_profile import latest_klein_profile
    from src.image_backends.model_policy import policy_for_profile

    return policy_for_profile(latest_klein_profile())


def test_a_model_with_an_exact_profile_gets_a_record_without_a_library_file():
    runs = summarize_runs([_run("completed", "2026-12-01T10:00:00Z", "flux-klein")])
    policy = _klein_policy()
    report = _build(history=runs, policy_for=lambda _name: policy)
    (model,) = report.models
    assert not model.in_library and model.sha256 == "" and not report.unjoined
    assert model.lora.facts[0].source == mf.SOURCE_POLICY


# -- clashes ------------------------------------------------------------------------------------------------------


def test_two_sources_that_disagree_are_both_returned_as_a_clash():
    runs = summarize_runs([_run("completed", "2026-12-01T10:00:00Z")])
    verdict = ProbeVerdict(SHA_A, "alpha", "does_not_work", "flux")
    model = _one(
        library=[_file(family_evidence=(("sdxl", "sidecar"),))],
        history=runs,
        verdicts={SHA_A: verdict},
    )
    assert model.works.state == mf.CLASH and len(model.works.facts) == 2
    assert model.family.state == mf.CLASH and _values(model.family) == ["sdxl", "flux"]


def test_a_figure_the_catalogue_also_recorded_differently_is_a_clash_and_an_equal_one_is_not():
    entry = {"id": "image:x", "name": "X", "variant": "alpha"}

    def speed(other: float) -> mf.Answer:
        row = {"model_id": "image:x", "stage": "s", "seconds": 4.0, "date": "2026-12-03"}
        row["also_recorded"] = [
            {"seconds": other, "origin": "theirs", "source": "page", "date": ""}
        ]
        return _one(catalogue=_catalogue([entry], timings=[row])).speed

    assert speed(6.0).state == mf.CLASH and [f.value.seconds for f in speed(6.0).facts] == [
        4.0,
        6.0,
    ]
    assert speed(4.0).state == mf.KNOWN
    assert speed(6.0).facts[1].date == ""  # the other source's own missing day, not the row's


def test_a_family_fact_does_not_clash_with_a_fact_about_the_file():
    file_fact = mf.Fact("no", "a", claims={"lora": "no"})
    family_fact = mf.Fact("yes", "b", scope=mf.SCOPE_FAMILY, claims={"lora": "yes"})
    assert mf.Answer((file_fact, family_fact)).state == mf.KNOWN


def test_lora_support_from_rules_and_catalogue():
    entry = {"id": "image:x", "name": "X", "variant": "alpha"}
    policy = _klein_policy()
    said = "yes" if policy.feature("lora").supported else "no"
    other = "no" if said == "yes" else "validated"
    rows = [{"model_id": "image:x", "feature": "lora", "state": other}]
    model = _one(policy_for=lambda _n: policy, catalogue=_catalogue([entry], features=rows))
    assert model.lora.state == mf.CLASH
    rows[0]["state"] = "unknown"
    model = _one(policy_for=lambda _n: policy, catalogue=_catalogue([entry], features=rows))
    assert model.lora.state == mf.KNOWN and model.lora.facts[0].value.startswith(said)


def test_a_recipe_that_contradicts_a_fixed_setting_is_a_clash():
    policy = _klein_policy()
    fixed = [name for name, control in policy.controls.items() if control.mode.value == "fixed"]
    name = "steps" if "steps" in fixed else "cfg_scale"
    value = policy.control(name if name in fixed else "cfg").value
    assert value is not None

    def answer(setting) -> mf.Answer:
        recipe = mf.SavedRecipe("custom: mine", {name: setting}, "2026-12-04T10:00:00")
        return _one(policy_for=lambda _n: policy, recipe_for=lambda _n: recipe).best_settings

    assert answer(value).state == mf.KNOWN and answer(value + 1).state == mf.CLASH
    assert answer(value).facts[-1].date == "2026-12-04"


def test_two_words_for_one_family_are_not_a_clash():
    model = _one(
        library=[_file(family_evidence=(("flux", "structure"),))],
        policy_for=lambda _n: _klein_policy(),
    )
    assert _values(model.family) == ["flux", "flux2_klein"] and model.family.state == mf.KNOWN


def test_a_family_recipe_is_marked_as_about_the_family():
    recipe = mf.SavedRecipe("research: SDXL", {"steps": 30}, family_wide=True)
    assert _one(recipe_for=lambda _n: recipe).best_settings.about_family_only


# -- failures -----------------------------------------------------------------------------------------------------


def test_failures_followed_by_successes_say_since_when_and_never_fixed():
    runs = summarize_runs(
        [
            _run("failed", "2026-12-01T10:00:00Z", error="Out of memory at step 12"),
            _run("failed", "2026-12-03T10:00:00Z", error="Out of memory at step 7"),
            _run("completed", "2026-12-02T10:00:00Z"),
            _run("completed", "2026-12-03T12:00:00Z"),
            _run("completed", "2026-12-04T10:00:00Z"),
        ]
    )
    (fact,) = _one(history=runs).failures.facts
    assert fact.value == FailureGroup("Out of memory at step 7", 2, "2026-12-01", "2026-12-03", 2)
    text = mf.describe_failure(fact.value)
    assert "not seen since 2026-12-03, 2 completed runs later" in text and "fixed" not in text


def test_a_failure_without_a_time_does_not_claim_what_came_after():
    rows = [_run("failed", None, error="Boom"), _run("completed", "2026-12-04T10:00:00Z")]
    (group,) = summarize_runs(rows)["alpha"].failures
    assert group.completed_after is None and "not known" in mf.describe_failure(group)


def test_different_failures_stay_apart_and_a_failure_without_text_is_counted():
    rows = [
        _run("failed", "2026-12-01T10:00:00Z", error="Model file missing"),
        _run("failed", "2026-12-02T10:00:00Z", error="Out of memory"),
        _run("failed", "2026-12-03T10:00:00Z", error=None),
    ]
    groups = summarize_runs(rows)["alpha"].failures
    assert [g.message for g in groups] == [
        "(no message recorded)",
        "Out of memory",
        "Model file missing",
    ]
    assert all(g.completed_after == 0 for g in groups)


# -- keep rate ----------------------------------------------------------------------------------------------------


def _decisions(job: str, kept: int, deleted: int) -> list[Decision]:
    made = ["retain"] * kept + ["discard"] * deleted
    return [
        Decision(f"{job}{i}", what, job_id=job, decided_at="2026-12-05T10:00:00")
        for i, what in enumerate(made)
    ]


def test_the_keep_rate_carries_its_count_and_says_when_there_are_too_few():
    jobs = {"a": JobFacts("alpha", "alpha"), "b": JobFacts("beta", "beta")}
    files = [_file(), _file("beta.safetensors", SHA_B)]
    few = _build(library=files, decisions=_decisions("a", 3, 1) + _decisions("b", 40, 0), jobs=jobs)
    fact = few.models[0].keep_rate.facts[0]
    assert (fact.value.decisions, fact.value.too_few, fact.date) == (4, True, "2026-12-05")
    assert "too few" in fact.value.describe() and "%" not in fact.value.describe()
    enough = _build(
        library=files, decisions=_decisions("a", 10, 30) + _decisions("b", 40, 0), jobs=jobs
    )
    rate = enough.models[0].keep_rate.facts[0].value
    assert (
        not rate.too_few and rate.describe() == "10 of 40 kept (25%)" and "kept" in rate.difference
    )


# -- the reader ---------------------------------------------------------------------------------------------------


class _Repository:
    def __init__(self, path, rows):
        self.path, self.rows, self.pages, self.looked_up = path, rows, 0, []

    def read_run_evidence_page(self, *, before_cursor, window):
        self.pages += 1
        return SimpleNamespace(rows=tuple(self.rows), exhausted=True, next_cursor=0)

    def read_snapshots_for_jobs(self, _path, job_ids):
        self.looked_up.append(list(job_ids))
        return {job_id: _snapshot("alpha") for job_id in job_ids}


def _decision_line(digest: str, job: str) -> str:
    metadata = {
        "record_kind": "review_disposition",
        "artifact_sha256": digest,
        "source_job_id": job,
        "review_disposition": "retain",
        "image_path": "x.png",
    }
    return json.dumps({"timestamp": "2026-12-05T10:00:00", "metadata": metadata}) + "\n"


@pytest.fixture()
def reading(tmp_path):
    records = tmp_path / "records.jsonl"
    records.write_text(_decision_line("1", "j1"), encoding="utf-8")
    database = tmp_path / "jobs.sqlite3"
    database.write_text("1", encoding="utf-8")
    repository = _Repository(database, [_run("completed", "2026-12-01T10:00:00Z")])
    location = SimpleNamespace(kind=_checkpoint_kind(), path=tmp_path / "alpha.safetensors")
    record = SimpleNamespace(
        sha256=SHA_A,
        locations=(location,),
        compatibility=None,
        structural_evidence={"architecture": "sdxl_base"},
    )
    snapshot = SimpleNamespace(records_for=lambda _kind: (record,))
    registry = SimpleNamespace(
        cached_snapshot=lambda: snapshot, cache_path=tmp_path / "registry.json"
    )
    policy = sdxl_policy_with_evidence("registry_evidence")
    profiles = SimpleNamespace(
        resolve=lambda _name: SimpleNamespace(policy=policy),
        plan_for_model=lambda *_a: (SimpleNamespace(status="no_profile"), None),
    )
    clock = SimpleNamespace(now=0.0)
    reader = ModelFactsReader(
        records_path=records,
        repository=repository,
        registry=registry,
        profiles=profiles,
        verdicts=VerdictStore(tmp_path / "verdicts"),
        catalogue_path=tmp_path / "catalogue.json",
        clock=lambda: clock.now,
    )
    return SimpleNamespace(**locals())


def _checkpoint_kind():
    from src.assets import AssetKind

    return AssetKind.CHECKPOINT


def test_the_reader_joins_every_source_and_names_a_missing_one(reading):
    before = {p: p.read_bytes() for p in reading.tmp_path.rglob("*") if p.is_file()}
    report = reading.reader.read()
    (model,) = report.models
    assert model.keep_rate.facts[0].value.kept == 1 and _values(model.architecture) == ["sdxl_base"]
    assert model.works.state == mf.KNOWN and report.read_at
    assert report.problems == ("There is no model catalogue file yet.",)
    assert {p: p.read_bytes() for p in reading.tmp_path.rglob("*") if p.is_file()} == before


def test_the_reader_reads_again_only_what_changed(reading):
    reading.reader._catalogue_path.write_text(json.dumps(_catalogue()), encoding="utf-8")
    first = reading.reader.read()
    assert reading.reader.read() is first and reading.repository.pages == 1
    with reading.records.open("a", encoding="utf-8") as stream:
        stream.write(_decision_line("2", "j2"))
    second = reading.reader.read()
    assert second.models[0].keep_rate.facts[0].value.kept == 2
    assert reading.repository.looked_up == [["j1"], ["j2"]] and reading.repository.pages == 1


def test_a_changed_history_is_read_again_after_its_age_or_on_refresh(reading):
    reading.reader.read()
    reading.database.write_text("changed", encoding="utf-8")
    reading.reader.read()
    assert reading.repository.pages == 1
    reading.clock.now = 601.0
    reading.reader.read()
    assert reading.repository.pages == 2
    reading.reader.read(refresh=True)
    assert reading.repository.pages == 3


def test_an_unreadable_source_leaves_the_others(reading):
    def broken(**_kwargs):
        raise OSError("no")

    reading.repository.read_run_evidence_page = broken
    report = reading.reader.read()
    assert "The job history could not be read (OSError)." in report.problems
    assert (
        report.models[0].keep_rate.state == mf.KNOWN
        and report.models[0].works.state == mf.NOT_KNOWN
    )


def test_reading_can_be_cancelled(reading):
    with pytest.raises(InterruptedError):
        reading.reader.read(cancelled=lambda: True)
    with pytest.raises(InterruptedError):
        mf.build_model_facts(mf.Sources(library=[_file()]), cancelled=lambda: True)


def test_one_content_in_two_folders_is_one_model_and_two_names_are_two(tmp_path):
    kind = _checkpoint_kind()
    places = [
        tmp_path / "x" / "alpha.safetensors",
        tmp_path / "y" / "alpha.safetensors",
        tmp_path / "b.ckpt",
    ]
    record = SimpleNamespace(
        sha256=SHA_A,
        locations=tuple(SimpleNamespace(kind=kind, path=place) for place in places),
        compatibility=None,
        structural_evidence={},
    )
    snapshot = SimpleNamespace(records_for=lambda _kind: (record,))
    files = library_files(SimpleNamespace(cached_snapshot=lambda: snapshot))
    assert [(file.name, len(file.paths)) for file in files] == [
        ("alpha.safetensors", 2),
        ("b.ckpt", 1),
    ]


def test_the_saved_recipe_comes_from_the_picker_s_own_service(tmp_path):
    from src.generation_profiles.identity import ModelIdentityResolver
    from src.generation_profiles.service import GenerationProfileService
    from src.generation_profiles.store import GenerationProfileStore

    policy = sdxl_policy_with_evidence("registry_evidence")
    resolver = ModelIdentityResolver(
        sha_lookup=lambda _name: None, policy_resolver=lambda _name: policy
    )
    service = GenerationProfileService(GenerationProfileStore(tmp_path), resolver)
    _plan, profile = service.plan_for_model("alpha", {"model": "alpha"})
    found = saved_recipe(service, "alpha")
    assert (found is None) == (profile is None)
    if found is not None:
        assert found.settings == dict(profile.settings)


def test_importing_the_modules_pulls_in_no_tk():
    code = (
        "import sys, src.learning.model_facts, src.learning.model_facts_reader;"
        "assert 'tkinter' not in sys.modules;"
        "assert not [m for m in sys.modules if m == 'src.gui' or m.startswith('src.gui.')]"
    )
    child = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=120
    )
    assert child.returncode == 0, child.stderr


def test_an_untested_model_is_said_to_be_tryable_not_refused():
    model = _one(policy_for=lambda _name: flux_refused_policy("flux2_klein_9b"))
    assert _values(model.works) == ["Not tested here; it can be tried (Queue warns first)"]
