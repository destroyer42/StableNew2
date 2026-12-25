"""Pictures, records and a clock for the LEARNING-DAILY-TEN tests. Everything lives under the test's own folder."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from PIL import Image

from src.learning.daily_ten import DailyTen
from src.learning.learning_record import LearningRecordWriter
from src.review.review_evidence import save_disposition
from src.utils.image_metadata import build_contract_kv, write_image_metadata


def picture(
    path: Path,
    number: int,
    *,
    model: str = "common.safetensors",
    sampler: str = "Euler a",
    prompt: str = "a red teapot on a table",
    face_words: str = "",
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (16, 16), (number % 256, number // 256, 90)).save(path)
    config = {"sampler_name": sampler, "scheduler": "Karras", "steps": 20, "model": model}
    made: dict[str, Any] = {"stage": "txt2img", "config": config}
    if prompt:
        made |= {"original_prompt": "the words before", "final_prompt": prompt}
    payload: dict[str, Any] = {"stage": "txt2img", "stage_manifest": made}
    if face_words:
        face = {"stage": "adetailer", "config": config, "final_prompt": face_words}
        payload = {"stage": "adetailer", "stage_manifest": face, "stage_history": [made]}
    kv = build_contract_kv(payload, job_id="job", run_id="run", stage=payload["stage"])
    assert write_image_metadata(path, kv)
    return path


class Rig:
    """A ``DailyTen`` over a folder of recent pictures, with a clock the test moves."""

    def __init__(self, base: Path, *, folder: Path | None = None) -> None:
        self.output = base / "output"
        self.records = base / "learning" / "learning_records.jsonl"
        self.records.parent.mkdir(parents=True)
        self.folder = folder or base / "rating_tasks"
        self.now = datetime.now(UTC)
        self.recent: list[Path] = []
        self.asked: list[datetime] = []
        self.daily = self.again()

    def again(self) -> DailyTen:
        """A new one over the same files, as after a restart."""

        def recent(since: datetime) -> list[Path]:
            self.asked.append(since)
            return list(self.recent)

        return DailyTen(
            self.folder, self.records, recent, lambda: self.output, clock=lambda: self.now
        )

    def add(self, count: int, **settings: str) -> list[Path]:
        start = len(self.recent)
        made = [
            picture(self.output / "run" / f"p{number}.png", number, **settings)
            for number in range(start, start + count)
        ]
        self.recent += made
        return made

    def decide(self, path: Path, disposition: str, *, favorite: bool = False) -> None:
        save_disposition(
            LearningRecordWriter(self.records),
            image_path=str(path),
            disposition=disposition,
            metadata={"favorite": True} if favorite else None,
        )

    def tomorrow(self) -> None:
        self.now += timedelta(days=1)
