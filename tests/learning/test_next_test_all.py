"""The next tests of every model: the library's names, one read of the saved evidence, the phone's and PC's lines."""

from __future__ import annotations

from types import SimpleNamespace

from src.app.phone_control import model_next_tests as phone_next
from src.assets import AssetKind
from src.learning import next_test_all as nta


def _record(variant: dict, *names: str) -> SimpleNamespace:
    places = [
        SimpleNamespace(kind=AssetKind.CHECKPOINT, path=SimpleNamespace(name=name))
        for name in names
    ]
    return SimpleNamespace(embedded_metadata=variant, locations=places)


def test_the_library_gives_each_file_name_once_in_order() -> None:
    records = [_record({}, "b.safetensors", "a.safetensors"), _record({}, "A.safetensors")]
    registry = SimpleNamespace(
        cached_snapshot=lambda: SimpleNamespace(records_for=lambda _kind: records)
    )

    assert [model.name for model in nta.library_models(registry)] == [
        "a.safetensors",
        "b.safetensors",
    ]


def test_without_a_learning_tab_the_phone_sends_no_lists() -> None:
    context = SimpleNamespace(app=None)

    assert phone_next.read_next_tests(context, SimpleNamespace(is_set=lambda: False)) == {}


def test_every_models_list_comes_from_one_read_of_the_saved_evidence(monkeypatch) -> None:
    reads = []

    def load(context, **_kw):
        reads.append(context)
        return SimpleNamespace(context=context)

    monkeypatch.setattr(nta, "planning_context_for", lambda name, *_a, **_kw: name)
    monkeypatch.setattr(nta, "load_sources", load)
    monkeypatch.setattr(nta, "assess", lambda sources: f"report {sources.context}")
    monkeypatch.setattr(nta, "replace", lambda _sources, context: SimpleNamespace(context=context))
    services = SimpleNamespace(
        records_path=None, store=None, publication=None, snapshot_lookup=None
    )
    models = [nta.ModelFile("a"), nta.ModelFile("b")]

    found = nta.derive_all(models, {}, {}, services, registry=None)

    assert [report for _model, report in found] == ["report a", "report b"]
    assert reads == ["a"]
