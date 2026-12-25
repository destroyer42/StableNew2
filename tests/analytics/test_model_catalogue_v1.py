"""ANALYTICS-1: the model_catalogue_v1 contract, the exporter's merge rules and the Tk-free view model."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.analytics import catalogue_view as cv
from src.analytics import model_catalogue as mc
from tests.analytics.catalogue_fixture import GAPS_MD, merged, ours, theirs
from tools.model_catalogue import export as exporter
from tools.model_catalogue.merge import merge_all, parse_gap_markdown
from tools.model_catalogue.names import canonical_key, host_class, warm_cold

# --- contract ------------------------------------------------------------------------------------------------


def test_the_merged_document_follows_the_contract() -> None:
    doc = merged()
    assert mc.validate_catalogue(doc) == []
    assert doc["schema"] == mc.SCHEMA and doc["version"] == 1
    for table in ("models", "timings", "ratings", "features", "outside", "gaps", "unmatched"):
        assert all(row["origin"] in mc.ORIGINS for row in doc[table] if "origin" in row)
        assert all(row.get("source") is not None for row in doc[table])


def test_the_validator_names_each_kind_of_fault() -> None:
    assert mc.validate_catalogue([]) == ["The file is not a JSON object."]
    doc = mc.empty_catalogue()
    assert mc.validate_catalogue(doc) == []
    doc["features"].append(
        {
            "id": "f",
            "area": "audio",
            "model_name": "m",
            "feature": "x",
            "state": "great",
            "origin": "ours",
            "source": "s",
        }
    )
    problems = mc.validate_catalogue(doc)
    assert any("area" in p for p in problems) and any("state" in p for p in problems)
    broken = mc.empty_catalogue()
    del broken["timings"]
    assert "timings is missing" in mc.validate_catalogue(broken)[0]
    bad_num = mc.empty_catalogue()
    bad_num["timings"].append(
        {
            "id": "t",
            "area": "image",
            "model_name": "m",
            "stage": "s",
            "seconds": "fast",
            "warm_cold": "warm",
            "host": "64 GB",
            "origin": "ours",
            "source": "s",
        }
    )
    assert any("seconds" in p for p in mc.validate_catalogue(bad_num))


# --- the three file problems -----------------------------------------------------------------------------------


def test_a_missing_file_says_how_to_create_it(tmp_path: Path) -> None:
    result = mc.load_catalogue(tmp_path / "none.json")
    assert result.status == "missing" and not result.ok
    assert "tools.model_catalogue.export --source" in result.message


def test_a_broken_file_is_a_plain_message(tmp_path: Path) -> None:
    for text in ("{not json", "[]", json.dumps({"schema": mc.SCHEMA, "version": 1})):
        path = tmp_path / "c.json"
        path.write_text(text, encoding="utf-8")
        result = mc.load_catalogue(path)
        assert result.status == "broken" and result.doc is None and result.message
    path.write_bytes(b"\xff\xfe\x00bad")
    assert mc.load_catalogue(path).status == "broken"


def test_a_newer_version_is_refused_plainly(tmp_path: Path) -> None:
    doc = merged()
    doc["version"] = 2
    path = tmp_path / "c.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    result = mc.load_catalogue(path)
    assert result.status == "newer" and "version 2" in result.message


def test_a_good_file_loads(tmp_path: Path) -> None:
    path = tmp_path / "c.json"
    path.write_text(json.dumps(merged()), encoding="utf-8")
    assert mc.load_catalogue(path).ok


def test_the_default_path_is_in_the_ignored_state_folder() -> None:
    assert (
        mc.default_catalogue_path(Path("/repo"))
        .as_posix()
        .endswith("/repo/state/analytics/model_catalogue_v1.json")
    )


# --- merge rules -------------------------------------------------------------------------------------------------


def test_names_from_both_sources_meet_on_one_key() -> None:
    assert (
        canonical_key("image", "flux-klein4b") == canonical_key("image", "Klein 4B") == "klein-4b"
    )
    assert canonical_key("video", "A14B standard attention") == "a14b-standard"
    assert canonical_key("image", "something new").startswith("~")
    assert host_class("64 GB (after upgrade)") == "64 GB" and host_class("ram_48gb") == "48 GB"
    assert host_class("see source") == "unknown"
    assert warm_cold("txt2img, warm (bake-off)") == "warm" and warm_cold("run") == "unknown"


def test_where_both_sources_have_a_figure_ours_is_shown_and_theirs_stays_visible() -> None:
    doc = merged()
    warm64 = [
        t for t in doc["timings"] if t["model_name"] == "flux-klein4b" and t["warm_cold"] == "warm"
    ]
    assert len(warm64) == 1 and warm64[0]["seconds"] == 5.0 and warm64[0]["origin"] == "ours"
    assert warm64[0]["host"] == "64 GB"
    assert [o["seconds"] for o in warm64[0]["also_recorded"]] == [5.9]
    assert warm64[0]["also_recorded"][0]["origin"] == "theirs"


def test_another_ram_class_is_a_separate_row_never_averaged() -> None:
    doc = merged()
    page_48 = [t for t in doc["timings"] if t["origin"] == "theirs" and t["host"] == "48 GB"]
    assert len(page_48) == 1 and page_48[0]["seconds"] == 6.3 and page_48[0]["also_recorded"] == []
    assert not any(t["seconds"] in (5.65, 5.95, 6.1) for t in doc["timings"])


def test_a_missing_figure_stays_null_and_unmatched_names_are_listed_not_dropped() -> None:
    doc = merged()
    gateway = [t for t in doc["timings"] if t["area"] == "gateway"]
    assert gateway and gateway[0]["seconds"] is None
    names = {(u["origin"], u["name"]) for u in doc["unmatched"]}
    assert ("ours", "mystery-arm") in names
    assert any(t["model_name"] == "mystery-arm" and t["model_id"] is None for t in doc["timings"])
    assert any(g["kind"] == "unmatched" and "mystery-arm" in g["text"] for g in doc["gaps"])
    assert ("theirs", "Gemma 4 12B QAT Q4_0") in names  # a model only one source has


def test_matching_models_become_one_row_with_both_origins() -> None:
    doc = merged()
    klein = [m for m in doc["models"] if m["id"] == "image:klein-4b"]
    assert len(klein) == 1 and klein[0]["origins"] == ["ours", "theirs"]
    assert "Klein Four" in klein[0]["aliases"] or klein[0]["name"] == "Klein Four"
    assert klein[0]["source"].count("|") == 1


def test_feature_states_merge_with_ours_shown() -> None:
    doc = merged()
    hires = [f for f in doc["features"] if f["feature"] == "hires"]
    assert len(hires) == 1 and hires[0]["state"] == "validated" and hires[0]["origin"] == "ours"
    assert hires[0]["also_recorded"][0]["state"] == "tested"
    assert [f["state"] for f in doc["features"] if f["feature"] == "adetailer"] == ["no"]
    assert any(f["feature"] == "txt2img" and f["origin"] == "theirs" for f in doc["features"])


def test_gaps_come_from_the_notes_and_from_what_is_missing() -> None:
    assert parse_gap_markdown(GAPS_MD) == [
        ("not_measured", "Nothing on 64 GB."),
        ("stale_doc", "STATUS says X."),
    ]
    kinds = {g["kind"] for g in merged()["gaps"]}
    assert {"not_measured", "stale_doc", "no_timing", "no_rating", "unmatched"} <= kinds


def test_the_exporter_writes_a_valid_file_from_a_folder(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = tmp_path / "src"
    data = src / "data"
    data.mkdir(parents=True)
    own = ours()
    for name in (
        "image_models",
        "video_models",
        "gateway_models",
        "features",
        "timings",
        "ratings",
    ):
        (data / f"{name}.json").write_text(json.dumps(own[name]), encoding="utf-8")
    (data / "duet_analysis.json").write_text(json.dumps(theirs()), encoding="utf-8")
    (data / "name_aliases.json").write_text("{}", encoding="utf-8")
    (src / "analysis.md").write_text(GAPS_MD, encoding="utf-8")
    out = tmp_path / "out" / "c.json"
    assert exporter.main(["--source", str(src), "--out", str(out)]) == 0
    assert "Rows:" in capsys.readouterr().out
    assert mc.load_catalogue(out).ok
    assert exporter.main(["--source", str(tmp_path / "nowhere"), "--out", str(out)]) == 1


def test_a_hand_written_alias_joins_a_name_to_its_model_and_keeps_the_name() -> None:
    own = ours()
    plain = merge_all(own, theirs())
    target = next(model["id"] for model in plain["models"] if model["name"] == "Klein Four")
    assert any(item["name"] == "mystery-arm" for item in plain["unmatched"])

    own["name_aliases"] = {"image": {"mystery-arm": target}}
    doc = merge_all(own, theirs())
    rows = [row for row in doc["timings"] if row["model_name"] == "mystery-arm"]
    assert rows and {row["model_id"] for row in rows} == {target}
    assert not any(item["name"] == "mystery-arm" for item in doc["unmatched"])


def test_an_alias_to_no_model_is_refused_without_naming_it() -> None:
    own = ours()
    own["name_aliases"] = {"image": {"a private name": "image:nothing"}}
    with pytest.raises(ValueError) as fault:
        merge_all(own, theirs())
    assert "private name" not in str(fault.value)


def test_merge_all_of_nothing_is_a_valid_empty_catalogue() -> None:
    assert mc.validate_catalogue(merge_all({}, {})) == []


# --- view model ------------------------------------------------------------------------------------------------


def test_overview_counts_and_fastest_warm_per_host() -> None:
    info = cv.overview(merged())
    assert info.counts["models"] == len(merged()["models"])
    assert "image" in info.fastest_warm and "64 GB" in info.fastest_warm["image"]
    assert info.feature_states["validated"] >= 1


def test_bar_chart_filters_by_host_and_lists_models_without_a_figure() -> None:
    doc = merged()
    chart = cv.bar_chart(doc, "image", host="64 GB", warm_cold="warm")
    assert [b.seconds for b in chart.bars] == sorted(b.seconds for b in chart.bars)
    assert all(b.host == "64 GB" and b.warm_cold == "warm" for b in chart.bars)
    shown = next(b for b in chart.bars if b.seconds == 5.0)
    assert shown.low == 4.0 and shown.high == 6.0
    text = "\n".join(shown.details)
    assert (
        "2026-12-20" in text and "64 GB" in text and "own-run-1" in text and "Also recorded" in text
    )
    video = cv.bar_chart(doc, "video")
    assert video.bars[0].low == 140
    gateway = cv.bar_chart(doc, "gateway")
    assert gateway.bars == () and gateway.not_measured


def test_tables_sort_filter_and_keep_not_measured_last() -> None:
    doc = merged()
    view = cv.table_for(doc, "timings", area="image")
    up = cv.query_table(view, sort_key="seconds")
    down = cv.query_table(view, sort_key="seconds", descending=True)
    assert [r["seconds"] for r in up.rows][0] != cv.mc.NOT_MEASURED
    assert up.rows[0]["_raw"]["seconds"] == min(r["_raw"]["seconds"] for r in view.rows)
    assert down.rows[0]["_raw"]["seconds"] == max(r["_raw"]["seconds"] for r in view.rows)
    only_cold = cv.query_table(view, filters={"warm_cold": "cold"})
    assert only_cold.rows and all(r["warm_cold"] == "cold" for r in only_cold.rows)
    assert all(
        "klein" in " ".join(r.get(c.key, "") for c in view.columns).lower()
        for r in cv.query_table(view, text="KLEIN").rows
    )
    gate = cv.query_table(
        cv.table_for(doc, "timings", area="gateway"), sort_key="seconds", descending=True
    )
    assert gate.rows[-1]["seconds"] == mc.NOT_MEASURED


def test_the_matrix_has_a_letter_and_a_word_for_every_cell() -> None:
    view = cv.matrix(merged(), "image")
    assert view.cells
    for cell in view.cells.values():
        assert cell.letter and cell.word and cell.state in mc.FEATURE_STATES
    hires = view.cells[("Klein Four", "hires")] if ("Klein Four", "hires") in view.cells else None
    cell = next(c for (m, f), c in view.cells.items() if f == "hires")
    assert cell.letter == "V" and "also recorded" in cell.detail.lower()
    assert hires is None or hires.letter == "V"
    assert len({cv.STATE_LETTER[s] for s in mc.FEATURE_STATES}) == len(mc.FEATURE_STATES)


def test_things_to_test_lists_possible_and_likely_cheapest_first() -> None:
    view = cv.tests_table(merged())
    assert [r["_raw"]["feature"] for r in view.rows] == ["lora", "inpaint"]
    assert [r["_raw"]["feature"] for r in cv.tests_table(merged(), cost="needs code").rows] == [
        "inpaint"
    ]
    assert view.rows[1]["how"] == "needs a mask file"


def test_another_stage_stays_its_own_row_and_an_empty_figure_never_hides_one() -> None:
    page = theirs()
    row = dict(page["timings"][1])
    page["timings"] = [row, {**row, "stage": "txt2img 2048x2048, warm", "seconds": 30.0}]
    own = ours()
    doc = merge_all(own, page)
    assert [t["seconds"] for t in doc["timings"] if t["origin"] == "theirs"] == [30.0]
    own["timings"][0]["median_s"] = None
    doc = merge_all(own, page)
    assert [t["seconds"] for t in doc["timings"] if t["origin"] == "theirs"] == [5.9, 30.0]


def test_the_matrix_has_one_row_for_a_model_both_sources_name_differently() -> None:
    view = cv.matrix(merged(), "image")
    assert view.models == ("Klein Four",)
    assert {"hires", "txt2img"} <= set(view.features)
    assert cv.matrix(merged(), "image", text="Klein 4B").models == ("Klein Four",)


def test_an_unmatched_arm_is_never_the_fastest_model() -> None:
    assert "mystery-arm" not in cv.overview(merged()).fastest_warm["image"]


@pytest.mark.parametrize(
    "spelling",
    [
        "Dream_Model-v2.safetensors",
        "dream_model-v2.CKPT",
        "sdxl\\Dream_Model-v2.safetensors [a1b2c3d4e5]",
        "SDXL/dream_model-v2",
        "DREAM_MODEL-V2 [0123456789]",
    ],
)
def test_a_file_spelling_meets_the_plain_name(spelling: str) -> None:
    assert canonical_key("image", spelling) == canonical_key("image", "Dream_Model-v2")


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("dream_model-v2", "dream_model-v3"),
        ("dream_model-v2", "dream_model-v2-inpaint"),
        ("dream_model-v1.0", "dream_model-v10"),
        ("Dream [inpaint]", "Dream"),
        ("Dream text/image", "image"),
        ("x-Q4_K_M.gguf", "x-Q8_0.gguf"),
    ],
)
def test_close_names_of_different_models_stay_apart(left: str, right: str) -> None:
    assert canonical_key("image", left) != canonical_key("image", right)


def test_rules_see_the_base_name_not_the_folder_or_extension() -> None:
    assert canonical_key("image", "sdxl.safetensors") == "sdxl"
    assert canonical_key("image", "klein4b/dream.safetensors") == "~dream"
    assert canonical_key("gateway", "lfm3-1.7b.gguf") != canonical_key("gateway", "lfm3:1.7b")


def test_a_file_spelled_model_of_one_source_joins_the_other_sources_row() -> None:
    doc = merge_all(
        {"image_models": [{"id": "Dream_v2", "name": "Dream_v2"}]},
        {"image_models": [{"model": "sdxl\\dream_v2.safetensors [a1b2c3d4e5]"}]},
    )
    assert [m["origins"] for m in doc["models"]] == [["ours", "theirs"]]


def test_the_missing_message_names_the_setting_before_the_command(tmp_path: Path) -> None:
    message = mc.load_catalogue(tmp_path / "absent.json").message
    assert message.index('Engine Settings, Paths, "Model catalogue folder"') < message.index(
        "tools.model_catalogue.export"
    )
    assert "settings.json" not in message
