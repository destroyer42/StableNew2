"""The backtest on a fixture folder of drawn pictures and a small records file."""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import pytest

from src.review import face_quality as fq
from tests.review.test_face_quality import drawn_face
from tools import face_quality_backtest as bt

pytestmark = pytest.mark.tool_nightly


def _row(digest: str, path: Path, disposition: str, reasons: list[str] | None = None) -> str:
    meta = {
        "source": "review_tab_disposition",
        "artifact_sha256": digest,
        "review_disposition": disposition,
        "image_path": str(path),
    }
    if reasons is not None:
        meta["review_reasons"] = reasons
    return json.dumps({"metadata": meta})


def test_backtest_counts_and_writes_table(tmp_path, monkeypatch) -> None:
    green, white = (40, 170, 60), (245, 245, 245)
    rows = []
    for index, (kind, sclera, reasons) in enumerate(
        [
            ("discard", green, ["eyes"]),
            ("retain", white, None),
            ("retain", white, None),
            ("discard", white, ["hands"]),
        ]
    ):
        path = tmp_path / f"p{index}.png"
        cv2.imwrite(
            str(path), drawn_face(sclera=sclera, iris=sclera if sclera == green else (200, 120, 40))
        )
        rows.append(_row(f"{index:064x}", path, kind, reasons))
    records = tmp_path / "records.jsonl"
    records.write_text("\n".join(rows), encoding="utf-8")

    class Stub:
        def setInputSize(self, size) -> None:  # noqa: N802
            pass

        def detect(self, image):
            import numpy as np

            from tests.review.test_face_quality import yunet_row

            return 1, np.array([yunet_row()])

    monkeypatch.setattr(fq, "_detector", Stub())
    out = tmp_path / "out" / "backtest.md"
    assert bt.main(["--records", str(records), "--out", str(out), "--pause", "0"]) == 0
    text = out.read_text(encoding="utf-8")
    assert "Pictures: 1 positive, 2 negative" in text
    assert "| 0.35 | 1 | 0 | 0 | 2 | 100% | 0.0% |" in text
    assert all(p.is_file() for p in tmp_path.glob("p*.png"))  # read-only
