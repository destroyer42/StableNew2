"""The quick project-rule tests the local gate runs, so a broken rule shows on the PC and not only on the hosted run.

``ALWAYS`` runs every time. ``PHONE`` runs when the change touches the phone page, its tests or the ComfyUI nodes
(``PHONE_TREES``), or when the changed files cannot be read. Hosted CI runs all of these with its own selection.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import affected_tests  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
ALWAYS = (
    "tests/system/test_video_tab_private_reach_ceiling.py",
    "tests/tools/test_ci_affected_tests.py",  # the SOURCE_WIDE list: a new test that walks src must be on it
)
PHONE = (
    "tests/review_gateway_service/test_static_rules.py",
    "tests/review_gateway_service/test_triage_styles.py",
    "tests/review_gateway_service/test_vocabulary.py",
    "tests/review_gateway_service/test_wording_lookups.py",
    "tests/tools/test_ci_selector_rules.py",
)
PHONE_TREES = (
    affected_tests.GATEWAY_STATIC,
    "tests/phone_e2e/",
    "tests/review_gateway_service/",
    "comfy_nodes/",
)


def files_for(changed: Sequence[str] | None) -> list[str]:
    """``changed`` is None when it cannot be read: then every rule test runs."""

    if changed is None or any(path.startswith(PHONE_TREES) for path in changed):
        return [*ALWAYS, *PHONE]
    return list(ALWAYS)


def main(argv: Sequence[str] | None = None) -> int:
    base = argv[0] if argv else affected_tests.DEFAULT_BASE
    try:
        changed: list[str] | None = affected_tests.changed_files(base)
    except (OSError, subprocess.CalledProcessError):
        changed = None
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *files_for(changed)]
    environment = {**os.environ, affected_tests.CI_PARITY_ENV: "1"}
    return subprocess.run(command, cwd=ROOT, env=environment, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
