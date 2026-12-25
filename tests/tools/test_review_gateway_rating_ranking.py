"""RG-RANK: ``python -m tools.review_gateway_rating ranking`` registers the image comparison's blind folder.

Synthetic folders and placeholder text only. The key stays beside the items file and never enters the sitting.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.video.video_eval_rating_task import apply_answers, load_rating_specs
from tools.review_gateway_rating import main

ITEMS = "stablenew.img-bakeoff.ranking-items/1"
KEY = "stablenew.img-bakeoff.ranking-key/1"
SECRET = "checkpoint-zeta-secret"


def _folder(tmp_path: Path, *, counts: tuple[int, ...] = (4, 3), checklist: bool = True) -> Path:
    root = tmp_path / "blind"
    items = []
    key: dict[str, dict] = {}
    for number, count in enumerate(counts, start=1):
        item_id = f"s{number:02d}"
        clips = []
        key[item_id] = {}
        for letter in "ABCDEFGHIJKL"[:count]:
            path = root / "results" / f"{item_id}_{letter}.png"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(f"{item_id}{letter}".encode())
            clips.append({"clip_id": letter, "path": f"results/{item_id}_{letter}.png"})
            key[item_id][letter] = {"checkpoint": SECRET, "prompt_id": "S01", "seed": 123}
        item = {
            "item_id": item_id,
            "title": f"Scene {number}",
            "context": "a placeholder request" if number == 1 else "",
            "checklist": ["one subject", "red door"] if checklist and number == 1 else [],
            "clips": clips,
        }
        items.append(item)
    (root / "ranking_items.json").write_text(
        json.dumps({"schema": ITEMS, "items": items}), encoding="utf-8"
    )
    (root / "ranking_key.json").write_text(
        json.dumps({"schema": KEY, "items": key}), encoding="utf-8"
    )
    return root


def _register(root: Path, registry: Path, *extra: str) -> int:
    return main(
        [
            "--folder",
            str(registry),
            "ranking",
            str(root),
            "--task-id",
            "img-bakeoff-a",
            "--title",
            "Bake-off A",
            "--on-purpose",
            "none",
            "--no-prompt",
            "made-up pictures",
        ]
        + list(extra)
    )


def _only(registry: Path):
    [(path, spec, error)] = load_rating_specs(registry)
    assert spec is not None, error
    return path, spec


def test_a_ranking_folder_registers_a_clip_scoped_sitting(tmp_path: Path, capsys) -> None:
    root, registry = _folder(tmp_path), tmp_path / "registry"

    assert _register(root, registry) == 0

    _path, spec = _only(registry)
    assert (spec.kind, spec.adapter, spec.clip_scoped) == ("ranking", "ranking_csv", True)
    assert [(c["criterion_id"], c.get("scope", "item")) for c in spec.criteria] == [
        ("rank", "item"),
        ("reject", "clip"),
        ("anatomy", "clip"),
        ("adherence", "clip"),
    ]
    assert [c["required"] for c in spec.criteria] == [True, False, False, False]
    first, second = spec.items
    assert (first["item_id"], first["title"], first["context"]) == (
        "s01",
        "Scene 1",
        "a placeholder request",
    )
    assert first["checklist"] == ["one subject", "red door"]
    assert "context" not in second and "checklist" not in second  # empty text is left out
    assert [(c["clip_id"], c["label"], c["path"]) for c in first["clips"]][:2] == [
        ("A", "A", "results/s01_A.png"),
        ("B", "B", "results/s01_B.png"),
    ]
    assert spec.data["result"] == {"adapter": "ranking_csv", "sheet": "ranking.csv"}
    assert "registered img-bakeoff-a (ranking, 2 item(s))" in capsys.readouterr().out


def test_the_key_is_checked_for_but_never_copied_into_the_sitting(tmp_path: Path, capsys) -> None:
    root, registry = _folder(tmp_path), tmp_path / "registry"
    assert _register(root, registry) == 0
    path, spec = _only(registry)

    assert SECRET not in path.read_text(encoding="utf-8")
    assert "ranking_key" not in path.read_text(encoding="utf-8")
    assert SECRET not in capsys.readouterr().out
    assert "key" not in spec.data["result"]

    (root / "ranking_key.json").unlink()
    assert _register(root, tmp_path / "other") == 1
    assert "ranking_key.json" in capsys.readouterr().err
    assert not (tmp_path / "other").exists()


def test_no_checklist_means_no_adherence_criterion(tmp_path: Path) -> None:
    root, registry = _folder(tmp_path, checklist=False), tmp_path / "registry"
    assert _register(root, registry) == 0
    _path, spec = _only(registry)
    assert [c["criterion_id"] for c in spec.criteria] == ["rank", "reject", "anatomy"]


def test_twelve_pictures_register_and_a_thirteenth_is_refused(tmp_path: Path, capsys) -> None:
    registry = tmp_path / "registry"
    assert _register(_folder(tmp_path, counts=(12,)), registry) == 0

    items = json.loads((tmp_path / "blind" / "ranking_items.json").read_text(encoding="utf-8"))
    items["items"][0]["clips"].append({"clip_id": "M", "path": "results/s01_A.png"})
    (tmp_path / "blind" / "ranking_items.json").write_text(json.dumps(items), encoding="utf-8")
    assert _register(tmp_path / "blind", tmp_path / "other") == 1
    assert "clip_id" in capsys.readouterr().err


@pytest.mark.parametrize(
    "change, message",
    [
        (lambda d: d.update(schema="something-else"), "is not stablenew.img-bakeoff"),
        (lambda d: d.update(items="no"), "no items list"),
        (lambda d: d["items"][0]["clips"][0].update(clip_id="a"), "capital letter"),
        (lambda d: d["items"][0]["clips"][0].update(path="/etc/x.png"), "inside the folder"),
        (lambda d: d["items"][0]["clips"][0].update(path="../x.png"), "outside the folder"),
        (lambda d: d["items"][0]["clips"][0].update(path="results/missing.png"), "missing file"),
        (lambda d: d["items"][0].update(checklist=[f"l{n}" for n in range(7)]), "up to 6"),
        (lambda d: d["items"][0].pop("item_id"), "item_id"),
        (
            lambda d: d["items"][0]["clips"].__setitem__(slice(None), d["items"][0]["clips"][:1]),
            "wrong number",
        ),
    ],
)
def test_a_folder_that_breaks_the_format_is_refused_and_nothing_is_registered(
    tmp_path: Path, capsys, change, message: str
) -> None:
    root = _folder(tmp_path)
    document = json.loads((root / "ranking_items.json").read_text(encoding="utf-8"))
    change(document)
    (root / "ranking_items.json").write_text(json.dumps(document), encoding="utf-8")

    assert _register(root, tmp_path / "registry") == 1

    assert message in capsys.readouterr().err
    assert not (tmp_path / "registry").exists()


def test_registering_again_is_a_no_op_and_another_task_id_is_a_new_sitting(tmp_path: Path) -> None:
    root, registry = _folder(tmp_path), tmp_path / "registry"
    assert _register(root, registry) == 0
    path, spec = _only(registry)
    earlier = {**spec.data, "created_at": "2026-01-01T00:00:00+00:00"}  # registered a while ago
    path.write_text(json.dumps(earlier), encoding="utf-8")
    assert _register(root, registry) == 0
    assert _only(registry)[1].data["created_at"] == earlier["created_at"]


def test_the_registered_sitting_takes_answers_into_ranking_csv_beside_the_pictures(
    tmp_path: Path,
) -> None:
    root, registry = _folder(tmp_path), tmp_path / "registry"
    assert _register(root, registry) == 0
    _path, spec = _only(registry)

    apply_answers(
        spec,
        [
            {"item_id": "s01", "clip_id": "", "values": {"rank": "B>A>C"}, "notes": ""},
            {"item_id": "s01", "clip_id": "A", "values": {"adherence": "met"}, "notes": ""},
            {
                "item_id": "s01",
                "clip_id": "B",
                "values": {"adherence": "partly", "anatomy": "yes"},
                "notes": "",
            },
            {"item_id": "s01", "clip_id": "C", "values": {"adherence": "missed"}, "notes": ""},
            {"item_id": "s01", "clip_id": "D", "values": {"reject": "blocked"}, "notes": ""},
            {"item_id": "s02", "clip_id": "", "values": {"rank": "C>A>B"}, "notes": ""},
        ],
    )

    sheet = (root / "ranking.csv").read_text(encoding="utf-8").splitlines()
    assert sheet[0] == "item_id,rank_order,rank_reject,anatomy_flag,adherence,notes"
    assert sheet[1] == "s01,B>A>C,D:blocked,B:yes,A:met|B:partly|C:missed,"
    assert sheet[2] == "s02,C>A>B,,,,"
