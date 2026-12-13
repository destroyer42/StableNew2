"""The worker's Ollama version and model names are written once, in ``config/ai_worker_manifest.json``."""

import json
import re
from pathlib import Path

from src.ai_assist import remote_preview
from tools.ai_worker_check import MANIFEST
from tools.qualification.ai111 import remote_plan

ROOT = Path(__file__).resolve().parents[2]
SCANNED = ("src", "tools", "config")
TEXT_SUFFIXES = frozenset(
    ".bat .cfg .cmd .css .html .ini .js .json .md .ps1 .psm1 .py .sh .toml .ts .txt .yaml .yml".split()
)
PINS = json.loads(MANIFEST.read_text(encoding="utf-8"))


def test_every_reader_takes_its_values_from_the_manifest():
    names = tuple(model["name"] for model in PINS["models"])
    roles = {model["role"]: model["name"] for model in PINS["models"]}
    assert len(roles) == len(names) == len(set(names))
    assert remote_preview.WORKER_MANIFEST == MANIFEST
    assert remote_preview.RUNTIME_VERSION == PINS["ollama"]["version"]
    assert remote_preview.MODELS == names
    # Approvals are read in this order, and the "default" selection takes the first one.
    assert names[0] == remote_preview.DEFAULT_MODEL == roles["default"]
    assert remote_preview.UNCENSORED_MODEL == roles["uncensored"]
    assert remote_plan.MODEL_NAMES == (roles["default"], roles["comparison"])


def test_no_model_name_or_runtime_version_is_written_anywhere_else():
    values = [PINS["ollama"]["version"], *(model["name"] for model in PINS["models"])]
    # Not inside a longer number or name; case is ignored as the worker check ignores it.
    pattern = re.compile(
        r"(?<![\w.])(?:" + "|".join(map(re.escape, values)) + r")(?![\w]|\.\d)", re.IGNORECASE
    )
    found = []
    for top in SCANNED:
        for path in sorted((ROOT / top).rglob("*")):
            if path == MANIFEST or path.suffix.lower() not in TEXT_SUFFIXES or not path.is_file():
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            found += [
                f"{path.relative_to(ROOT).as_posix()}:{text.count(chr(10), 0, hit.start()) + 1}: {hit[0]}"
                for hit in pattern.finditer(text)
            ]
    assert not found, "read these from src.ai_assist.remote_preview:\n" + "\n".join(found)
