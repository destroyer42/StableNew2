"""PHONE-LEARNED-SLOW: many models are assessed over one read of the rating log; each rating is hashed once for it."""

from __future__ import annotations

import copy

import pytest

from src.generation_profiles.evidence_catalog import EvidenceCatalog
from src.learning import profile_publication
from src.learning.intelligence_sources import RatingLog
from src.learning.preference_evidence import attribute_ratings
from src.learning.rating_facts import RatingFacts
from tests.learning_v2.intelligence_fixtures_830 import conflicting_steps_catalog
from tests.learning_v2.test_profile_publication_660 import make_publication, records

MODEL = "test.safetensors"


@pytest.fixture
def publication(tmp_path):
    return make_publication(tmp_path)


def test_one_log_is_hashed_once_for_every_model_and_a_new_log_afresh(publication, monkeypatch):
    rows = records(publication)
    hashed = []
    real = profile_publication.snapshot_digest
    monkeypatch.setattr(
        profile_publication, "snapshot_digest", lambda value: hashed.append(1) or real(value)
    )
    target = publication.resolver.resolve(MODEL)
    facts = RatingFacts()
    for _model in range(4):
        publication.evaluate(rows, MODEL, facts=facts)
        attribute_ratings(rows, target, facts=facts)
    assert len(hashed) == len(rows)

    # A rating changed on disk is read into a new log, which has facts of its own.
    before = publication.evaluate(rows, MODEL, facts=facts)
    changed = copy.deepcopy(rows)
    changed[1]["metadata"]["frozen_experiment"]["snapshot_sha256"] = "0" * 64
    after = publication.evaluate(changed, MODEL, facts=RatingFacts())
    assert after == publication.evaluate(changed, MODEL)
    assert (before.sample_count, after.sample_count) == (3, 0)  # two samples are too few


def test_each_read_of_the_log_has_its_own_facts():
    assert RatingLog((), "a", ()).facts is not RatingLog((), "a", ()).facts
    assert RatingLog((), "a", ()) == RatingLog((), "a", ())


def _broken(rows, how):
    meta = rows[0]["metadata"]
    frozen = meta["frozen_experiment"]
    if how == "digest":
        frozen["snapshot_sha256"] = "0" * 64
    elif how == "proposal":
        frozen["snapshot"]["evidence_proposal"] = {"identity": {}}
    elif how == "identity":
        frozen["snapshot"]["model_identity"] = {}
    elif how == "no snapshot":
        del frozen["snapshot"]
    elif how == "seeds":
        frozen["actual_all_seeds"] = []
    return rows


@pytest.mark.parametrize("how", ["none", "digest", "proposal", "identity", "no snapshot", "seeds"])
def test_shared_facts_change_no_answer_and_no_reason(publication, how):
    rows = _broken(records(publication), how)
    target = publication.resolver.resolve(MODEL)
    facts = RatingFacts()
    alone = publication.evaluate(rows, MODEL)
    apart = attribute_ratings(rows, target)
    for _model in range(2):
        assert publication.evaluate(rows, MODEL, facts=facts) == alone
        assert attribute_ratings(rows, target, facts=facts) == apart


def test_a_look_that_raises_is_not_kept_and_equal_rows_are_told_apart():
    facts = RatingFacts()
    one, other = {"a": 1}, {"a": 1}

    def fails():
        raise ValueError("no")

    with pytest.raises(ValueError):
        facts.once(one, "x", fails)
    assert facts.once(one, "x", lambda: 1) == 1
    assert facts.once(one, "x", fails) == 1
    assert facts.once(other, "x", lambda: 2) == 2


def test_the_catalog_revision_follows_its_records():
    catalog = conflicting_steps_catalog()
    first = catalog.revision
    assert catalog.revision == first == EvidenceCatalog(catalog.records).revision
    catalog.records = ()
    assert catalog.revision == EvidenceCatalog().revision != first
