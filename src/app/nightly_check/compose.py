"""Build the nightly check around the running application. Nothing here contacts a backend or downloads."""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from src.app.nightly_check.jobs import Installed, Missing, Step, six_jobs, wan_clip_record
from src.app.nightly_check.names import NameBook, read_names
from src.app.nightly_check.service import SETTING_KEY, NightlyCheck

logger = logging.getLogger(__name__)

#: The check's pictures and clips, beside the output root and not inside it: the Output index, and so Review, the
#: daily ten and To Rate, never reads them.
OUTPUT_FOLDER = "nightly_check"
_ATTRIBUTE = "nightly_check"


def default_folder() -> Path:
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    if not local.is_absolute():
        raise OSError("Windows local application data is unavailable")
    return local / "StableNew" / "nightly-check"


def check_of(app: Any) -> NightlyCheck | None:
    """The running app's nightly check, or ``None`` when it was not started."""

    found = getattr(app, _ATTRIBUTE, None)
    return found if isinstance(found, NightlyCheck) else None


def set_enabled(app: Any, on: bool) -> bool:
    """Turn the check on or off and remember it; ``False`` when it could not be saved."""

    manager = getattr(app, "_config_manager", None) or getattr(app, "config_manager", None)
    if manager is None:
        return False
    return bool(manager.update_settings({SETTING_KEY: bool(on)}))


def build_nightly_check(app: Any, *, folder: Path | None = None) -> NightlyCheck:
    from src.review.archive import configured_output_root

    manager = getattr(app, "_config_manager", None) or getattr(app, "config_manager", None)
    jobs = app.job_service
    home = folder or default_folder()
    output_root = Path(configured_output_root(manager)).resolve()
    out = output_root.parent / OUTPUT_FOLDER

    def enabled() -> bool:
        try:
            return manager is None or manager.get_setting(SETTING_KEY, None) is not False
        except (OSError, ValueError):
            return True

    def models() -> list[str] | None:
        from src.generation_profiles.startup import available_model_names

        offered = available_model_names(getattr(getattr(app, "app_state", None), "resources", None))
        return None if offered is None else sorted(offered)

    def loras() -> list[str]:
        from src.utils.lora_scanner import get_lora_scanner

        return list(get_lora_scanner().scan_loras(read_only=True))

    def view() -> str:
        state = getattr(app, "app_state", None)
        return str(getattr(state, "content_visibility_mode", None) or "nsfw")

    def loras_by_sight(shown: bool) -> list[str]:
        """The installed LoRAs the app's lists show now, or those SFW mode hides."""

        from src.gui_v2.lora_browser import visible_resource
        from src.utils.lora_scanner import get_lora_scanner

        mode = view()
        found = get_lora_scanner().scan_loras(read_only=True)
        return [name for name, item in found.items() if visible_resource(item, mode) is shown]

    def klein_choices() -> list[tuple[str, str]]:
        """Only the ComfyUI entry: the job names that engine, and Forge's Klein refuses it."""

        from src.image_backends.comfy_klein_profile import is_klein_comfy_model_name

        return [(name, name) for name in models() or () if is_klein_comfy_model_name(name)]

    def helpers() -> list[tuple[str, str]]:
        from src.video import wan_helper_loras

        return [(item.helper_id, item.label) for item in wan_helper_loras.all_helpers()]

    def embeddings() -> list[str]:
        from src.utils.embedding_scanner import get_embedding_scanner

        scanner = get_embedding_scanner()
        scanner.scan_embeddings()
        return list(scanner.get_embedding_names())

    def clip(job_id: str) -> Any:
        from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort
        from src.video.video_workflow_njr_builder import VideoWorkflowNjrBuilder

        builder = VideoWorkflowNjrBuilder(
            workflow_registry=DefaultWorkflowRegistryPort(),
            output_dir_provider=lambda: str(out),
        )
        return wan_clip_record(job_id, builder, out, read_names(home))

    installed = Installed(models, loras, embeddings)

    def steps() -> list[Step]:
        return six_jobs(read_names(home), installed, out, clip)

    def outputs_of(job_id: str) -> list[str]:
        from src.video.storyboard_cuts import read_job
        from src.video.storyboard_import import recorded_output_paths

        repository = jobs.history_store
        entry = repository.get_job(job_id)
        result = getattr(entry, "result", None) or getattr(
            read_job(repository, job_id), "result", None
        )
        return list(recorded_output_paths(result))

    commit: list[str] = []

    def version() -> str:
        if not commit:
            from src.app.batch_inbox.outcome import app_commit

            commit.append(app_commit(Path(__file__).resolve().parents[3]))
        return commit[0].removeprefix("unverified:")

    def named(listed: Callable[[], list[str] | None]) -> Callable[[], list[tuple[str, str]]]:
        return lambda: [(name, name) for name in listed() or ()]

    model_choices = named(models)
    book = NameBook(
        home,
        {
            "sdxl_forge_model": model_choices,
            "sdxl_comfy_model": model_choices,
            "klein_model": klein_choices,
            "zimage_model": model_choices,
            "lora": named(lambda: loras_by_sight(True)),
            "embedding": named(embeddings),
            "wan_helper": helpers,
        },
        hidden={"lora": lambda: loras_by_sight(False)},
        view=view,
    )

    return NightlyCheck(
        home,
        out,
        job_service=jobs,
        steps=steps,
        outputs_of=outputs_of,
        version=version,
        enabled=enabled,
        forge_off=forge_off,
        names=book,
    )


def forge_off(manager: Any | None = None) -> Callable[[], None]:
    """Stop the managed Forge if it runs, and return what starts it again.

    A planned stop through the process manager, the one the app makes itself for a ComfyUI job: the status reads
    "stopped", nothing restarts or holds, and the queue's runtime handoff starts Forge for a job that needs it. A
    Forge that handoff could not start again (not ours, or autostart off) is left running and the job is not run.
    """

    if manager is None:
        from src.api.webui_process_manager import get_global_webui_process_manager

        manager = get_global_webui_process_manager()
    if manager is None or not manager.is_running():
        return lambda: None
    if not manager.owns_process:
        raise Missing("Forge was not started by the app, so it was left on")
    if not getattr(manager, "autostart_enabled", False):
        raise Missing("Forge is set not to start by itself, so it was left on")
    facts = getattr(manager, "display_facts", None)
    if facts is not None:
        facts.note_planned_stop("nightly_check")
    manager.stop_webui()

    def restore() -> None:
        manager.start()

    return restore


def start_nightly_check(app: Any) -> NightlyCheck | None:
    """Start the check once at app startup. A failure is logged and leaves the app running without it."""

    if app is None or getattr(app, "job_service", None) is None:
        return None
    try:
        check = build_nightly_check(app)
        setattr(app, _ATTRIBUTE, check)
        check.start()
        return check
    except (AttributeError, ImportError, OSError, RuntimeError, TypeError, ValueError):
        logger.exception("The nightly check is unavailable")
        return None
