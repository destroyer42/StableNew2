"""The worker's Ollama version and model names are written once, in ``src/ai_assist/worker_pins.py``."""

import json
import re
import subprocess
import sys
from pathlib import Path

from src.ai_assist import remote_preview, worker_pins
from tools.ai_worker_check import MANIFEST
from tools.qualification.ai111 import remote_plan

ROOT = Path(__file__).resolve().parents[2]
PINS_MODULE = ROOT / "src" / "ai_assist" / "worker_pins.py"
SCANNED = ("src", "tools", "config")
TEXT_SUFFIXES = frozenset(
    ".bat .cfg .cmd .css .html .ini .js .json .md .ps1 .psm1 .py .sh .toml .ts .txt .yaml .yml".split()
)
#: Run in a fresh interpreter, so the import below is a first import.
IMPORT_PROBE = """
import os, sys
config = os.path.normcase(os.path.abspath("config")) + os.sep

def watch(event, args):
    if event == "open" and isinstance(args[0], (str, bytes, os.PathLike)):
        path = os.path.normcase(os.path.abspath(os.fsdecode(args[0])))
        if path.startswith(config):
            print(path)

sys.addaudithook(watch)
import src.ai_assist.remote_preview
"""


def test_every_reader_takes_its_values_from_the_one_module():
    names = tuple(worker_pins.MODEL_LABELS)
    assert sorted(worker_pins.MODELS_BY_ROLE.values()) == sorted(names)
    assert remote_preview.RUNTIME_VERSION == worker_pins.RUNTIME_VERSION
    assert remote_preview.MODELS == names
    # Approvals are read in this order, and the "default" selection takes the first one.
    assert names[0] == remote_preview.DEFAULT_MODEL == worker_pins.MODELS_BY_ROLE["default"]
    assert remote_preview.UNCENSORED_MODEL == worker_pins.MODELS_BY_ROLE["uncensored"]
    assert remote_plan.MODEL_NAMES == (worker_pins.DEFAULT_MODEL, worker_pins.COMPARISON_MODEL)


def test_the_manifest_records_a_digest_for_every_role_in_the_same_order():
    models = json.loads(MANIFEST.read_text(encoding="utf-8"))["models"]
    assert [worker_pins.MODELS_BY_ROLE[model["role"]] for model in models] == list(
        remote_preview.MODELS
    )


def test_importing_remote_preview_opens_no_file_under_config():
    done = subprocess.run(
        [sys.executable, "-c", IMPORT_PROBE], cwd=ROOT, capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout == ""


def test_no_model_name_or_runtime_version_is_written_anywhere_else():
    values = [worker_pins.RUNTIME_VERSION, *worker_pins.MODEL_LABELS]
    # Not inside a longer number or name; case is ignored as the worker check ignores it.
    pattern = re.compile(
        r"(?<![\w.])(?:" + "|".join(map(re.escape, values)) + r")(?![\w]|\.\d)", re.IGNORECASE
    )
    found = []
    for top in SCANNED:
        for path in sorted((ROOT / top).rglob("*")):
            if (
                path == PINS_MODULE
                or path.suffix.lower() not in TEXT_SUFFIXES
                or not path.is_file()
            ):
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            found += [
                f"{path.relative_to(ROOT).as_posix()}:{text.count(chr(10), 0, hit.start()) + 1}: {hit[0]}"
                for hit in pattern.finditer(text)
            ]
    assert not found, "read these from src.ai_assist.worker_pins:\n" + "\n".join(found)
