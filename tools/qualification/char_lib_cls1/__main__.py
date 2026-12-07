"""CL-S1 identity-screen commands (design ``docs/work_packages/CHAR-LIB_character_library_design.md`` section 3.7).

    python -m tools.qualification.char_lib_cls1 --dry-run [--plan-digest D] [--arms A0,A1] [--workdir DIR] [--check-files]
    python -m tools.qualification.char_lib_cls1 --run --plan-digest D [--intent-digest I] [--arms A0,A1] [--workdir DIR]
    python -m tools.qualification.char_lib_cls1 --retry-missing --plan-digest D [--intent-digest I] [--arms A1,A2] --workdir DIR
    python -m tools.qualification.char_lib_cls1 --dry-run --retry-missing [--arms A1,A2] --workdir DIR
    python -m tools.qualification.char_lib_cls1 --build-sittings --workdir DIR [--per-sitting N] [--register]
    python -m tools.qualification.char_lib_cls1 --build-sittings --supplement --workdir DIR [--register]
    python -m tools.qualification.char_lib_cls1 --verdict --workdir DIR
    python -m tools.qualification.char_lib_cls1 --plan plan_idcheck.json --dry-run | --run | --report | --build-sittings | --verdict ...

``--dry-run`` prints the plan, its digest, the estimated GPU time, the three reference pictures (resolved by SHA-256) and the
four pose maps (with their CN-UX advisories), then compiles every job offline through the product path and prints what each arm
would queue and the digest of that compiled intent. No GPU, no Forge, no queue, no app. ``--check-files`` also verifies the
pinned identity files in place (reads and hashes them; contacts nothing). ``--run`` refuses unless ``--plan-digest`` is the digest
of this plan, refuses while StableNew (port 47631) or any listener on the managed Forge's endpoint is up, compiles all selected
arms before the first runtime starts, then runs the arms in order; consecutive arms with the same backend kind and model share
one managed-Forge start. It never closes, kills or restarts anything it did not start.
``--build-sittings`` and ``--verdict`` read the finished run.

``--retry-missing`` runs again only the pictures of a finished screen that did not complete (a failed or unrecorded one), with the
same plan digest, guards, backend check and compile as ``--run``. An arm's own folder is evidence and is never touched: each arm
with something missing runs those pictures in a new ``arms/<arm>/retry-<n>/`` folder (its own submitted marker; a number is never
reused), an arm with nothing missing is left alone, and ``screen.json`` records the retry and the new ``not_completed``.
``--dry-run --retry-missing`` prints the subset and the digest of its compiled intent without a GPU. ``--build-sittings`` and
``--verdict`` read the retried pictures too. ``--build-sittings --supplement`` builds a second sitting, ``cls1-screen-extra``, of
the completed pictures that are in no existing sitting's key (the main sitting is never rebuilt or relabelled); ``--verdict``
combines the answers of every sitting of the screen.

``--plan plan_idcheck.json`` selects the ID-COLOUR check (``docs/work_packages/ID-COLOUR_instantid_colour_check.md``): the screen's A3
(InstantID) again on four of its pictures in four variants (CFG, adapter weight, keypoints weight and guidance end), 16 pictures,
into ``--workdir`` (default ``~/qual/char_lib_cls1/idcheck``, created on the run, which refuses a folder that is not empty). The
screen's own A3 pictures are the baseline V0 and its A0 pictures the control; both are read from ``--screen-dir`` (default the
screen's run folder, read-only). ``--report`` measures the colour of every picture and its change against the control;
``--build-sittings`` builds the blind phone sitting (V0 and the variants shuffled under neutral names) and ``--verdict`` unblinds
its answers per variant. The screen's plan and run folder are never written.

Exit codes: 0 ok, 1 refused (digest, sources, an arm already submitted, a work folder from another plan, no screen to retry), 2 stopped (device
loss, an ambiguous dispatch, a runtime that did not start), 3 refused at the guards (the app or a Forge is up), 4 a job does not
compile to the plan, 5 the run finished with pictures not completed.
"""

from __future__ import annotations

import argparse
import functools
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_json
from tools.qualification.char_lib_cls1 import compile as compile_mod
from tools.qualification.char_lib_cls1 import idcheck, sittings, verdict
from tools.qualification.char_lib_cls1 import plan as plan_mod
from tools.qualification.char_lib_cls1 import poses as poses_mod
from tools.qualification.char_lib_cls1 import retry as retry_mod
from tools.qualification.char_lib_cls1 import run as run_mod

HOME = Path.home()
DEFAULT_LABELS = HOME / "qual" / "source_labels" / "source_labels.json"
DEFAULT_WORKDIR = HOME / "qual" / "char_lib_cls1" / "run"
#: The ID-COLOUR check's own folder (a sibling of the screen's run folder; it must be empty when the check runs).
CHECK_WORKDIR = DEFAULT_WORKDIR.with_name("idcheck")
EXIT_OK, EXIT_REFUSED, EXIT_STOPPED, EXIT_GUARD, EXIT_COMPILE, EXIT_INCOMPLETE = 0, 1, 2, 3, 4, 5


def _load_plan(args: argparse.Namespace) -> dict[str, Any]:
    """The plan ``--plan`` names (a bare name is looked up beside this module), else the screen's own."""

    named = str(getattr(args, "plan", "") or "")
    if not named:
        return plan_mod.load_plan()
    path = Path(named)
    if not path.is_file() and not path.is_absolute():
        path = Path(__file__).with_name(named)
    return plan_mod.load_plan(path)


def _screen_dir(args: argparse.Namespace) -> Path:
    return Path(getattr(args, "screen_dir", "") or DEFAULT_WORKDIR)


def _default_work(plan: dict[str, Any]) -> Path:
    return CHECK_WORKDIR if plan_mod.is_check(plan) else DEFAULT_WORKDIR


def describe(plan: dict[str, Any]) -> list[str]:
    low, high = plan_mod.estimate_minutes(plan)
    if plan_mod.is_check(plan):
        return [
            f"ID-COLOUR check plan: {len(plan_mod.cells_of(plan))} pictures x {len(plan_mod.arms_of(plan))} variants = "
            f"{plan_mod.job_count(plan)} pictures, variants {', '.join(plan_mod.arms_of(plan))} "
            f"(V0 is the screen's own {plan['check']['baseline']['arm']} picture of each case, reused)",
            f"plan digest:          {plan_mod.plan_digest(plan)}",
            f"estimated GPU time:   {low} to {high} min (about {low / 60:.1f} to {high / 60:.1f} h; app closed; "
            f"one managed-Forge start per variant)",
        ]
    return [
        f"CL-S1 screen plan: {len(plan['characters'])} characters x {len(plan['cases'])} cases x "
        f"{len(plan_mod.arms_of(plan))} arms = {plan_mod.job_count(plan)} pictures, arms {', '.join(plan_mod.arms_of(plan))}",
        f"plan digest:          {plan_mod.plan_digest(plan)}",
        f"estimated GPU time:   {low} to {high} min (about {low / 60:.1f} to {high / 60:.1f} h; app closed; "
        f"one managed-Forge start per arm)",
    ]


def _arms(args: argparse.Namespace, plan: dict[str, Any]) -> list[str]:
    wanted = [a.strip().upper() for a in args.arms.split(",") if a.strip()] if args.arms else []
    unknown = [a for a in wanted if a not in plan["arms"]]
    if unknown:
        raise ValueError(
            f"unknown arm(s) {', '.join(unknown)}; the plan has {', '.join(plan_mod.arms_of(plan))}"
        )
    return [a for a in plan_mod.arms_of(plan) if not wanted or a in wanted]


def _workspace(
    args: argparse.Namespace, plan: dict[str, Any], folder: Path
) -> compile_mod.Workspace | None:
    try:
        return compile_mod.prepare_workspace(
            plan,
            folder,
            label_file=Path(args.label_file) if args.label_file else DEFAULT_LABELS,
            search_dirs=[Path(d) for d in args.source_dir],
        )
    except plan_mod.SourceRefused as exc:
        print("STOP: the reference pictures are not as the plan names them:")
        print("\n".join(f"  - {problem}" for problem in exc.problems))
    except (compile_mod.CompileRefused, poses_mod.PoseSpecError) as exc:
        print("STOP: the pose maps do not pass:")
        print("\n".join(f"  - {problem}" for problem in getattr(exc, "problems", [str(exc)])))
    return None


def _check_backend() -> str | None:
    """Why the configured image backend is not Forge (the compile stamps the configured one), or ``None``."""

    from src.image_backends.image_backend_types import configured_image_backend_id

    configured = configured_image_backend_id()
    if configured != "forge_webui":
        return f"the configured image backend is {configured!r}, not forge_webui; set it in Settings first"
    return None


def compile_selected(
    plan: dict[str, Any], workspace: compile_mod.Workspace, arms: list[str], **injected: Any
) -> dict[str, list[tuple[plan_mod.Job, Any]]]:
    return {arm: compile_mod.compile_arm(plan, workspace, arm, **injected) for arm in arms}


def intent_digest_of(
    plan: dict[str, Any],
    workspace: compile_mod.Workspace,
    compiled: dict[str, list[tuple[plan_mod.Job, Any]]],
) -> tuple[str, dict[str, str]]:
    per_arm, every = {}, []
    for arm, pairs in compiled.items():
        rows = [compile_mod.intent_row(plan, workspace, job, record) for job, record in pairs]
        per_arm[arm] = compile_mod.intent_digest(rows)
        every += rows
    return compile_mod.intent_digest(every), per_arm


def check_identity_files(
    compiled: dict[str, list[tuple[plan_mod.Job, Any]]],
    *,
    controlnet_root: Path | None = None,
    forge_data_dir: Path | None = None,
) -> list[str]:
    """Verify the pinned identity files each identity arm needs, in place (read-only). Returns one line per arm."""

    from src.conditioning.controlnet import FrozenControlNet
    from src.image_backends import forge_identity_files
    from src.image_backends.forge_controlnet import OpenPoseDispatchError

    if controlnet_root is None:
        from src.assets import AssetRegistry

        root = AssetRegistry().webui_root
        controlnet_root = None if root is None else Path(root) / "models" / "ControlNet"
    if forge_data_dir is None:
        from src.api.webui_process_manager import build_default_webui_process_config
        from src.image_backends.forge_klein_assets import data_dir_from_launch_command

        # The managed launch profile's ``--data-dir`` (read from the configuration; no runtime is started or asked).
        config = build_default_webui_process_config()
        forge_data_dir = data_dir_from_launch_command(list(config.command)) if config else None
    lines = []
    for arm, pairs in compiled.items():
        record = pairs[0][1]
        raw = record.config.get("controlnet_units")
        if not raw:
            continue
        frozen = FrozenControlNet.from_config(raw)
        if not forge_identity_files.required_files(frozen):
            continue
        try:
            found = forge_identity_files.verify_identity_files(
                frozen, controlnet_root=controlnet_root, forge_data_dir=forge_data_dir
            )
            lines.append(f"{arm}: {len(found.get('files_verified', []))} pinned file(s) verified")
        except OpenPoseDispatchError as exc:
            lines.append(f"{arm}: NOT READY: {exc}")
    return lines


def dry_run(args: argparse.Namespace, **injected: Any) -> int:
    retrying = bool(getattr(args, "retry_missing", False))
    plan = _load_plan(args)
    digest = plan_mod.plan_digest(plan)
    print("\n".join(describe(plan)))
    if args.plan_digest:
        print(
            f"--plan-digest {'matches' if args.plan_digest == digest else 'DOES NOT MATCH'} this plan"
        )
    try:
        arms = _arms(args, plan)
    except ValueError as exc:
        print(f"STOP: {exc}")
        return EXIT_REFUSED
    why = _check_backend()
    if why:
        print(f"STOP: {why}")
        return EXIT_REFUSED
    work = (
        Path(args.workdir)
        if args.workdir
        else DEFAULT_WORKDIR.with_name("idcheck_dry" if plan_mod.is_check(plan) else "dry")
    )
    if retrying:
        return _dry_run_retry(args, plan, arms, work, **injected)
    workspace = _workspace(args, plan, work)
    if workspace is None:
        return EXIT_REFUSED
    print(f"references: {len(plan['characters'])} resolved by SHA-256 ({workspace.identity_root})")
    print(
        f"pose maps:  {len(plan['poses'])} drawn, no CN-UX advisory at {plan['recipe']['width']}x{plan['recipe']['height']}"
    )
    if plan_mod.is_check(plan):
        gaps = idcheck.baseline_problems(plan, _screen_dir(args))
        print(
            f"baseline V0 and control: all {len(plan_mod.cells_of(plan))} cases found in {_screen_dir(args)}"
            if not gaps
            else "baseline V0 and control NOT READY (the run refuses until they are):\n"
            + "\n".join(f"  - {gap}" for gap in gaps)
        )
    try:
        compiled = compile_selected(plan, workspace, arms, **injected)
    except compile_mod.CompileRefused as exc:
        print("STOP: a job does not compile to the plan:")
        print("\n".join(f"  - {problem}" for problem in exc.problems))
        return EXIT_COMPILE
    whole, per_arm = intent_digest_of(plan, workspace, compiled)
    for arm in arms:
        rows = compile_mod.describe(plan, workspace, arm, compiled[arm])
        spec = plan["arms"][arm]
        print(
            f"\n== arm {arm}: {spec['label']} ({len(rows)} jobs, compiled intent {per_arm[arm][:12]})"
        )
        seeds = [row["seed"] for row in rows]
        print(
            f"  seeds: {', '.join(map(str, seeds)) if seeds[0] is not None else 'not carried (Klein edit config has none)'}"
        )
        print(f"  stages: {', '.join(sorted({'+'.join(row['stages']) for row in rows}))}")
        if "cfg_scale" in rows[0]:
            print(f"  cfg: {', '.join(sorted({str(row['cfg_scale']) for row in rows}))}")
        for units in sorted({tuple(row.get("units_summary", [])) for row in rows}):
            print(f"  units: {', '.join(units) or 'none'}")
        print(
            f"  expected warnings: {sorted({code for row in rows for code in row['expected_warnings']}) or 'none'}"
        )
        print(f"  first prompt: {rows[0]['positive_prompt']}")
    print(f"\ncompiled intent digest (these arms): {whole}")
    if args.check_files:
        print("\nidentity files in place:")
        print(
            "\n".join(f"  {line}" for line in check_identity_files(compiled)) or "  (none needed)"
        )
    return EXIT_OK


def _retry_plan(
    plan: dict[str, Any], work: Path, arms: list[str]
) -> tuple[dict[str, Any], dict[str, list[str]]] | str:
    """The screen record and each selected arm's missing job ids, or why a retry cannot start here (nothing is written)."""

    record_path = work / "screen.json"
    if not record_path.is_file():
        return f"{work} holds no screen.json; there is no finished screen to retry (use --run)."
    record = json.loads(record_path.read_text(encoding="utf-8"))
    if record.get("plan_digest") != plan_mod.plan_digest(plan):
        return (
            f"{work} holds a run of another plan; a run is never started over another's evidence."
        )
    missing: dict[str, list[str]] = {}
    for arm in arms:
        if not retry_mod.has_results(work, arm):
            print(
                f"arm {arm}: no results file in {work}; it was not run here (use --run --arms {arm})."
            )
            continue
        ids = retry_mod.missing_job_ids(plan, work, arm)
        if ids:
            missing[arm] = ids
        else:
            print(f"arm {arm}: every picture completed; left alone.")
    return record, missing


def _compile_retry(
    plan: dict[str, Any],
    workspace: compile_mod.Workspace,
    missing: dict[str, list[str]],
    **injected: Any,
) -> tuple[dict[str, list[tuple[plan_mod.Job, Any]]], dict[str, Path]]:
    """Compile each arm through the normal path (pictures pointed at its next retry folder), then keep only the missing pictures."""

    folders = {arm: retry_mod.next_retry_folder(workspace.arm_dir(arm)) for arm in missing}
    compiled: dict[str, list[tuple[plan_mod.Job, Any]]] = {}
    for arm, ids in missing.items():
        pairs = compile_mod.compile_arm(
            plan, workspace, arm, output_dir=folders[arm] / "output", **injected
        )
        compiled[arm] = [(job, record) for job, record in pairs if job.job_id in ids]
        if [job.job_id for job, _record in compiled[arm]] != ids:
            raise compile_mod.CompileRefused(
                [f"{arm}: the missing pictures {ids} are not in the plan's jobs"]
            )
    return compiled, folders


def _dry_run_retry(
    args: argparse.Namespace, plan: dict[str, Any], arms: list[str], work: Path, **injected: Any
) -> int:
    found = _retry_plan(plan, work, arms)
    if isinstance(found, str):
        print(f"STOP: {found}")
        return EXIT_REFUSED
    _record, missing = found
    if not missing:
        print("nothing to retry: every selected picture completed.")
        return EXIT_OK
    workspace = _workspace(args, plan, work)
    if workspace is None:
        return EXIT_REFUSED
    try:
        compiled, folders = _compile_retry(plan, workspace, missing, **injected)
    except compile_mod.CompileRefused as exc:
        print("STOP: a job does not compile to the plan:")
        print("\n".join(f"  - {problem}" for problem in exc.problems))
        return EXIT_COMPILE
    whole, per_arm = intent_digest_of(plan, workspace, compiled)
    for arm, pairs in compiled.items():
        print(
            f"\n== arm {arm}: {plan['arms'][arm]['label']}: retry {len(pairs)} of "
            f"{len(plan_mod.jobs_of(plan, arm))} pictures into {folders[arm]} (compiled intent {per_arm[arm][:12]})"
        )
        for job, _ in pairs:
            print(f"  {job.job_id}")
    print(f"\ncompiled intent digest (these retries): {whole}")
    if args.check_files:
        print("\nidentity files in place:")
        print(
            "\n".join(f"  {line}" for line in check_identity_files(compiled)) or "  (none needed)"
        )
    return EXIT_OK


def retry_missing_command(
    args: argparse.Namespace,
    *,
    executor: Callable[..., Any] | None = None,
    guards: run_mod.Guards | None = None,
    **injected: Any,
) -> int:
    """Run again only the pictures that did not complete, each arm's in its own new ``retry-<n>`` folder."""

    forge = run_mod.ForgeSession()  # starts nothing until an arm asks for it
    executor = executor or functools.partial(run_mod.execute_arm, forge=forge)
    plan = _load_plan(args)
    digest = plan_mod.plan_digest(plan)
    print("\n".join(describe(plan)))
    if args.plan_digest != digest:
        print(
            f"STOP: --plan-digest {args.plan_digest!r} is not the digest of this plan; nothing was run."
        )
        return EXIT_REFUSED
    try:
        arms = _arms(args, plan)
        (guards or run_mod.Guards()).check()
    except ValueError as exc:
        print(f"STOP: {exc}")
        return EXIT_REFUSED
    except run_mod.RunRefused as exc:
        print(f"STOP: {exc}")
        return EXIT_GUARD
    why = _check_backend()
    if why:
        print(f"STOP: {why}")
        return EXIT_REFUSED
    work = Path(args.workdir) if args.workdir else _default_work(plan)
    found = _retry_plan(plan, work, arms)
    if isinstance(found, str):
        print(f"STOP: {found}")
        return EXIT_REFUSED
    record, missing = found
    if not missing:
        print("nothing to retry: every selected picture completed; nothing was run.")
        return EXIT_OK
    workspace = _workspace(args, plan, work)
    if workspace is None:
        return EXIT_REFUSED
    try:
        compiled, folders = _compile_retry(plan, workspace, missing, **injected)
    except compile_mod.CompileRefused as exc:
        print("STOP: a job does not compile to the plan; nothing was run:")
        print("\n".join(f"  - {problem}" for problem in exc.problems))
        return EXIT_COMPILE
    whole, per_arm = intent_digest_of(plan, workspace, compiled)
    print(f"compiled intent digest (these retries): {whole}")
    if args.intent_digest and args.intent_digest != whole:
        print(
            f"STOP: --intent-digest {args.intent_digest!r} is not the compiled intent above; nothing was run."
        )
        return EXIT_REFUSED
    code = EXIT_OK
    try:
        for arm, pairs in compiled.items():
            folder = folders[arm]
            rows = compile_mod.describe(plan, workspace, arm, pairs)
            descriptions = {row["job_id"]: row for row in rows}
            ids = [job.job_id for job, _record in pairs]
            print(
                f"\n== arm {arm}: {plan['arms'][arm]['label']}: retrying {len(pairs)} picture(s) in {folder}"
            )
            entry = record["arms"].setdefault(arm, {})
            entry.setdefault("original_not_completed", entry.get("not_completed", len(ids)))
            note: dict[str, Any] = {
                "folder": f"arms/{arm}/{folder.name}",
                "jobs": ids,
                "intent_digest": per_arm[arm],
                "results": f"arms/{arm}/{folder.name}/results.json",
            }
            entry["retries"] = [*entry.get("retries", []), note]
            try:
                result = executor(
                    plan,
                    workspace,
                    arm,
                    pairs,
                    descriptions,
                    plan_sha=digest,
                    intent_sha=per_arm[arm],
                    folder=folder,
                )
            except Exception as exc:  # noqa: BLE001 - a runtime that will not start or an ambiguous dispatch stops the retry
                print(f"STOP: arm {arm}: {type(exc).__name__}: {exc}; later arms were not run.")
                note["error"] = f"{type(exc).__name__}: {exc}"
                code = EXIT_STOPPED
                break
            note["completed"] = sum(row["status"] == "completed" for row in result.rows)
            entry["not_completed"] = len(retry_mod.missing_job_ids(plan, work, arm))
            print(f"arm {arm}: {note['completed']} of {len(pairs)} retried pictures completed")
            if result.device_lost:
                print(f"STOP: arm {arm} lost the device; later arms were not run.")
                code = EXIT_STOPPED
                break
            if entry["not_completed"]:
                code = max(code, EXIT_INCOMPLETE)
            atomic_write_json(work / "screen.json", record, indent=1)
    finally:
        stop_failure = forge.shutdown()
    if stop_failure:
        print(f"STOP: the managed Forge did not stop cleanly: {stop_failure}")
        code = EXIT_STOPPED
    atomic_write_json(work / "screen.json", record, indent=1)
    follow = "--report" if plan_mod.is_check(plan) else "--build-sittings --supplement"
    print(f"\nscreen record: {work / 'screen.json'}\nnext: {follow} --workdir {work}")
    return code


def run_screen(
    args: argparse.Namespace,
    *,
    executor: Callable[..., Any] | None = None,
    guards: run_mod.Guards | None = None,
    **injected: Any,
) -> int:
    forge = run_mod.ForgeSession()  # starts nothing until an arm asks for it
    executor = executor or functools.partial(run_mod.execute_arm, forge=forge)
    plan = _load_plan(args)
    digest = plan_mod.plan_digest(plan)
    print("\n".join(describe(plan)))
    if args.plan_digest != digest:
        print(
            f"STOP: --plan-digest {args.plan_digest!r} is not the digest of this plan; nothing was run."
        )
        return EXIT_REFUSED
    try:
        arms = _arms(args, plan)
        (guards or run_mod.Guards()).check()
    except ValueError as exc:
        print(f"STOP: {exc}")
        return EXIT_REFUSED
    except run_mod.RunRefused as exc:
        print(f"STOP: {exc}")
        return EXIT_GUARD
    why = _check_backend()
    if why:
        print(f"STOP: {why}")
        return EXIT_REFUSED
    work = Path(args.workdir) if args.workdir else _default_work(plan)
    if plan_mod.is_check(plan):
        refusal = _check_start_refusal(plan, work, _screen_dir(args))
        if refusal:
            print(f"STOP: {refusal}")
            return EXIT_REFUSED
    record_path = work / "screen.json"
    record: dict[str, Any] = {"plan_digest": digest, "arms": {}}
    if record_path.is_file():
        record = json.loads(record_path.read_text(encoding="utf-8"))
        if record.get("plan_digest") != digest:
            print(
                f"STOP: {work} holds a run of another plan; a run is never started over another's evidence."
            )
            return EXIT_REFUSED
    done = [arm for arm in arms if (work / "arms" / arm / "submitted.json").exists()]
    if done:
        print(
            f"STOP: arm(s) {', '.join(done)} were already submitted in {work}; an arm is never run twice. Use --arms."
        )
        return EXIT_REFUSED
    workspace = _workspace(args, plan, work)
    if workspace is None:
        return EXIT_REFUSED
    try:
        compiled = compile_selected(plan, workspace, arms, **injected)
    except compile_mod.CompileRefused as exc:
        print("STOP: a job does not compile to the plan; nothing was run:")
        print("\n".join(f"  - {problem}" for problem in exc.problems))
        return EXIT_COMPILE
    whole, per_arm = intent_digest_of(plan, workspace, compiled)
    print(f"compiled intent digest (these arms): {whole}")
    if args.intent_digest and args.intent_digest != whole:
        print(
            f"STOP: --intent-digest {args.intent_digest!r} is not the compiled intent above; nothing was run."
        )
        return EXIT_REFUSED
    record["intent_digest"] = {**record.get("intent_digest", {}), **per_arm}
    code = EXIT_OK
    try:
        for arm in arms:
            pairs = compiled[arm]
            rows = compile_mod.describe(plan, workspace, arm, pairs)
            descriptions = {row["job_id"]: row for row in rows}
            print(f"\n== arm {arm}: {plan['arms'][arm]['label']} ({len(pairs)} jobs)")
            try:
                result = executor(
                    plan,
                    workspace,
                    arm,
                    pairs,
                    descriptions,
                    plan_sha=digest,
                    intent_sha=per_arm[arm],
                )
            except Exception as exc:  # noqa: BLE001 - a runtime that will not start or an ambiguous dispatch stops the screen
                print(f"STOP: arm {arm}: {type(exc).__name__}: {exc}; later arms were not run.")
                record["arms"][arm] = {"error": f"{type(exc).__name__}: {exc}"}
                code = EXIT_STOPPED
                break
            missing = len(pairs) - sum(row["status"] == "completed" for row in result.rows)
            record["arms"][arm] = {
                "jobs": len(pairs),
                "not_completed": missing,
                "results": f"arms/{arm}/results.json",
            }
            print(f"arm {arm}: {len(pairs) - missing} of {len(pairs)} pictures completed")
            if result.device_lost:
                print(f"STOP: arm {arm} lost the device; later arms were not run.")
                code = EXIT_STOPPED
                break
            if missing:
                code = max(code, EXIT_INCOMPLETE)
            work.mkdir(parents=True, exist_ok=True)
            atomic_write_json(record_path, record, indent=1)
    finally:
        stop_failure = forge.shutdown()
    if stop_failure:
        print(f"STOP: the managed Forge did not stop cleanly: {stop_failure}")
        code = EXIT_STOPPED
    work.mkdir(parents=True, exist_ok=True)
    atomic_write_json(record_path, record, indent=1)
    follow = "--report" if plan_mod.is_check(plan) else "--build-sittings"
    print(f"\nscreen record: {record_path}\nnext: {follow} --workdir {work}")
    return code


def _check_start_refusal(plan: dict[str, Any], work: Path, screen_dir: Path) -> str | None:
    """Why the check must not start: its folder holds something already, or the screen's baseline pictures are not all there."""

    if work.exists() and any(work.iterdir()):
        return f"{work} is not empty; the check runs in an empty folder and never over earlier pictures."
    gaps = idcheck.baseline_problems(plan, screen_dir)
    if gaps:
        return "the screen's baseline pictures are not all there; nothing was run:\n" + "\n".join(
            f"  - {gap}" for gap in gaps
        )
    return None


def build_sittings_command(args: argparse.Namespace) -> int:
    plan = _load_plan(args)
    work = Path(args.workdir)
    workspace = compile_mod.Workspace(work)
    references = {c["id"]: workspace.reference_path(c["id"]) for c in plan["characters"]}
    missing = [str(path) for path in references.values() if not path.is_file()]
    if missing:
        print(f"STOP: the run's reference pictures are missing: {', '.join(missing)}")
        return EXIT_REFUSED
    try:
        if plan_mod.is_check(plan):
            built = [
                idcheck.build_sitting(
                    plan, work, _screen_dir(args), work / "sittings", references=references
                )
            ]
        elif getattr(args, "supplement", False):
            built = sittings.build_supplement(plan, work, work / "sittings", references=references)
        else:
            built = sittings.build_sittings(
                plan, work, work / "sittings", references=references, per_sitting=args.per_sitting
            )
    except idcheck.CheckRefused as exc:
        print("STOP: the check is not ready for a sitting:")
        print("\n".join(f"  - {problem}" for problem in exc.problems))
        return EXIT_REFUSED
    except (sittings.SittingRefused, ValueError, OSError) as exc:
        print(f"STOP: {type(exc).__name__}: {exc}")
        return EXIT_REFUSED
    for item in built:
        print(f"built {item['task_id']}: {item['items']} items, {item['spec']}")
        if args.register:
            print("  registered:", sittings.register(Path(item["spec"]), _rating_folder(args)))
        else:
            print(f"  register with: python -m tools.review_gateway_rating register {item['spec']}")
    return EXIT_OK


def _rating_folder(args: argparse.Namespace) -> Path:
    if args.rating_folder:
        return Path(args.rating_folder)
    from src.app.review_gateway_ratings import default_rating_folder

    return Path(default_rating_folder())


def report_command(args: argparse.Namespace, **injected: Any) -> int:
    """The colour report of a finished check: measures and the change against the screen's control, printed and written."""

    plan = _load_plan(args)
    work = Path(args.workdir)
    try:
        report = idcheck.build_report(plan, work, _screen_dir(args), **injected)
    except idcheck.CheckRefused as exc:
        print("STOP: the report cannot be made:")
        print("\n".join(f"  - {problem}" for problem in exc.problems))
        return EXIT_REFUSED
    print(idcheck.render_report(report))
    markdown, data = idcheck.write_report(report, work)
    print(f"\nreport written: {markdown}\n                {data}")
    return EXIT_OK


def print_check_verdict(args: argparse.Namespace) -> int:
    """Unblind the check's phone answers per variant (the key stays on this PC)."""

    plan = _load_plan(args)
    try:
        rows = idcheck.answered(Path(args.workdir) / "sittings")
    except sittings.SittingRefused as exc:
        print(f"STOP: {exc}")
        return EXIT_REFUSED
    if not rows:
        print("waiting for answers: the sitting has no answer file yet")
        return EXIT_OK
    print("\n".join(idcheck.tally(rows, idcheck.variant_labels(plan))))
    return EXIT_OK


def print_verdict(args: argparse.Namespace) -> int:
    plan = _load_plan(args)
    if plan_mod.is_check(plan):
        return print_check_verdict(args)
    work = Path(args.workdir)
    rows, waiting = sittings.answered(work / "sittings")
    if waiting:
        print(f"waiting for answers: {', '.join(waiting)}")
    try:
        tallies = verdict.tally(rows)
    except ValueError as exc:
        print(f"STOP: an answer is unreadable: {exc}")
        return EXIT_REFUSED
    arms = plan_mod.arms_of(plan)
    result = verdict.screen_verdict(
        tallies, plan["pass_rule"], arms=arms, per_arm=len(plan["characters"]) * len(plan["cases"])
    )
    for arm in arms:
        t = tallies.get(arm, verdict.ArmTally())
        print(
            f"  {arm}: answered {t.answered}; same person Yes {t.y} (Partly {t.same_person['partly']}, No "
            f"{t.same_person['no']}); pose and setting Yes/Partly {t.pose_ok}; keep Yes {t.keep['yes']}"
        )
        for name, (holds, miss) in result.lines.get(arm, {}).items():
            print(f"      {name}: {'holds' if holds else f'misses by {miss}'}")
    print(f"candidates: {', '.join(result.candidates) or 'none'}")
    line = f"verdict: {result.outcome}" + (f", pick {result.pick}" if result.pick else "")
    print(line + "".join(f"; {reason}" for reason in result.reasons))
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    mode = parser.add_mutually_exclusive_group()
    for flag in ("dry-run", "run", "build-sittings", "verdict", "report"):
        mode.add_argument(f"--{flag}", action="store_true")
    parser.add_argument(
        "--retry-missing",
        action="store_true",
        help="run again only the pictures that did not complete (alone, or with --dry-run)",
    )
    parser.add_argument(
        "--supplement",
        action="store_true",
        help="with --build-sittings: build cls1-screen-extra from the pictures no sitting holds",
    )
    parser.add_argument(
        "--plan",
        default="",
        help="a plan file (default: the screen's plan.json; plan_idcheck.json is the ID-COLOUR check)",
    )
    parser.add_argument(
        "--screen-dir",
        default="",
        help="the screen's run folder, read-only: the check's V0 and control pictures (default: the screen's run folder)",
    )
    parser.add_argument("--plan-digest", default="")
    parser.add_argument("--intent-digest", default="")
    parser.add_argument("--arms", default="", help="comma list of arms (default: all)")
    parser.add_argument("--workdir", default="")
    parser.add_argument("--label-file", default="")
    parser.add_argument("--source-dir", action="append", default=[])
    parser.add_argument("--check-files", action="store_true")
    parser.add_argument("--per-sitting", type=int, default=60)
    parser.add_argument("--register", action="store_true")
    parser.add_argument("--rating-folder", default="")
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.retry_missing and (args.run or args.build_sittings or args.verdict):
        parser.error("--retry-missing goes alone or with --dry-run")
    if args.supplement and not args.build_sittings:
        parser.error("--supplement goes with --build-sittings")
    if not (
        args.dry_run
        or args.run
        or args.build_sittings
        or args.verdict
        or args.retry_missing
        or args.report
    ):
        parser.error(
            "one of --dry-run, --run, --retry-missing, --build-sittings, --verdict, --report is required"
        )
    if args.retry_missing and args.report:
        parser.error("--retry-missing goes alone or with --dry-run")
    try:
        plan = _load_plan(args)
    except (ValueError, OSError, KeyError) as exc:
        print(f"STOP: the plan cannot be read: {type(exc).__name__}: {exc}")
        return EXIT_REFUSED
    if args.report and not plan_mod.is_check(plan):
        print("STOP: --report is for the ID-COLOUR check (--plan plan_idcheck.json).")
        return EXIT_REFUSED
    if args.supplement and plan_mod.is_check(plan):
        print("STOP: the check has one sitting; --supplement is for the screen.")
        return EXIT_REFUSED
    if args.dry_run:
        return dry_run(args)
    if args.retry_missing:
        return retry_missing_command(args)
    if args.run:
        return run_screen(args)
    if not args.workdir:
        print("STOP: this command needs --workdir")
        return EXIT_REFUSED
    if args.report:
        return report_command(args)
    if args.build_sittings:
        return build_sittings_command(args)
    return print_verdict(args)


if __name__ == "__main__":
    sys.exit(main())
