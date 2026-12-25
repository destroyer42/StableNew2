from src.learning.model_facts import (
    SOURCE_CATALOGUE,
    Answer,
    Fact,
    ModelFactsReport,
    ModelRecord,
    Unjoined,
)
from src.learning.model_record_gaps import record_gaps


def test_each_side_lists_what_the_other_does_not_have() -> None:
    known = ModelRecord(
        "a", "a-model", notes=Answer((Fact("note", f"{SOURCE_CATALOGUE}: a source"),))
    )
    report = ModelFactsReport(
        models=(known, ModelRecord("b", "b-model")),
        unjoined=(Unjoined(SOURCE_CATALOGUE, "gone-model", "no file here fits this entry"),),
    )
    gaps = record_gaps(report)
    assert gaps.no_file == ("gone-model",)
    assert gaps.no_record == ("b-model",)


def test_without_a_catalogue_nothing_is_called_missing() -> None:
    report = ModelFactsReport(models=(ModelRecord("a", "a-model"),))
    assert record_gaps(report).no_record == ()
