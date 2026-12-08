"""GPU-BATCH-1208 A14B size tests: the video eval harness with a process-local candidate version of A14B.

The approved full-picture workflow offers no 832x832 or 720p target. This registers, in this process only, a copy of
its CK version whose declared targets are the tested size and whose history timeout is longer, then runs
``eval_suite_acceptance``. Nothing is published or saved: a stored job of the app never sees these versions.

    python -m tools.qualification.gpu_batch_1208.a14b_size_tests --suite <suite.json> [eval harness arguments]
"""

from __future__ import annotations

import sys
from copy import deepcopy
from dataclasses import replace
from typing import Any

#: ``candidate version -> (width, height) targets``; the source preparation picks the one that crops least.
CANDIDATES: dict[str, tuple[tuple[int, int], ...]] = {
    "1.9.832": ((832, 832),),
    "1.9.720": ((720, 1280), (1280, 720)),
}
HISTORY_TIMEOUT_SECONDS = 3600


def candidate_spec(base: Any, version: str) -> Any:
    sizes = CANDIDATES[version]
    defaults = deepcopy(base.backend_defaults)
    defaults["history_timeout_seconds"] = HISTORY_TIMEOUT_SECONDS
    preparation = defaults["source_preparation"]
    targets = [{"width": width, "height": height} for width, height in sizes]
    preparation["aspect_targets"] = targets
    preparation["portrait_target"] = dict(targets[0])
    preparation["landscape_target"] = dict(targets[-1])
    return replace(
        base,
        workflow_version=version,
        pinned_revision=f"batch:{base.workflow_id}@{version}",
        backend_defaults=defaults,
    )


def register_candidates() -> None:
    from src.video import workflow_registry
    from src.video.workflow_catalog_wan_a14b import build_wan_a14b_full_picture_ck_spec

    original = workflow_registry.build_builtin_workflow_specs

    def with_candidates() -> Any:
        base = build_wan_a14b_full_picture_ck_spec()
        return (*original(), *(candidate_spec(base, version) for version in CANDIDATES))

    workflow_registry.build_builtin_workflow_specs = with_candidates


def main(argv: list[str] | None = None) -> int:
    from tools.acceptance import eval_suite_acceptance

    register_candidates()
    return eval_suite_acceptance.main(sys.argv[1:] if argv is None else argv)


if __name__ == "__main__":
    sys.exit(main())
