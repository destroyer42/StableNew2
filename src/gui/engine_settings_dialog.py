"""Modern engine settings dialog for GUI V2."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import filedialog, messagebox, ttk
from typing import Any

from src.analytics.catalogue_refresh import SOURCE_SETTING as CATALOGUE_SOURCE_SETTING
from src.api.webui_runtime_identity import (
    A1111_DEFAULT_BASE_URL,
    A1111_WEBUI_IDENTITY,
    FORGE_WEBUI_IDENTITY,
    default_webui_base_url,
    resolve_configured_webui_runtime_identity,
    resolve_effective_webui_base_url,
)
from src.config.prompting_defaults import DEFAULT_PROMPT_OPTIMIZER_SETTINGS
from src.gui.screen_fit import fit_window_to_screen
from src.gui.tooltip import attach_tooltip
from src.gui.widgets.scrollable_frame_v2 import ScrollableFrame
from src.gui_v2.prompt_optimizer_view import (
    LORA_POSITION_HELP,
    LORA_POSITION_LABEL,
    UNKNOWN_POSITION_HELP,
)
from src.image_backends.image_backend_types import (
    IMAGE_BACKEND_DEFAULT_AUTOMATIC,
    IMAGE_BACKEND_DEFAULT_CHOICES,
    IMAGE_BACKEND_DEFAULT_COMFYUI,
    IMAGE_BACKEND_DEFAULT_SETTING,
    IMAGE_BACKEND_DEFAULT_WEBUI,
    normalize_image_backend_default,
)
from src.state.content_visibility import normalize_content_visibility_mode
from src.utils.config import ConfigManager
from src.video.comfy_process_manager import read_comfy_launch_facts
from src.video.comfy_runtime_setup import (
    ComfyLaunchFacts,
    environment_override_notice,
    restart_pending_notice,
)
from src.video.managed_comfy_runtime import (
    PINNED_MEMORY_FLAG,
    ManagedComfyContract,
    ManagedComfyContractError,
    ManagedComfyDetection,
    UnsupportedConfiguredComfyFlag,
    assess_comfy_command,
    detect_managed_comfy,
    load_managed_comfy_contract,
    plan_comfy_launch,
    port_from_base_url,
    with_required_flags,
)

#: Runtime selector values. "default" is the product default (managed Forge); it persists a blank identity.
RUNTIME_DEFAULT = "default"
RUNTIME_A1111 = A1111_WEBUI_IDENTITY
_RUNTIME_IDENTITY = {RUNTIME_DEFAULT: FORGE_WEBUI_IDENTITY, RUNTIME_A1111: A1111_WEBUI_IDENTITY}
_RUNTIME_LABEL = {
    RUNTIME_DEFAULT: "Default \u2014 Managed Forge",
    RUNTIME_A1111: "A1111 Compatibility",
}
#: The still-image backend NEW work defaults to (PR-IMG-COMFY-381). Independent of the WebUI runtime above.
_IMAGE_BACKEND_LABEL = {
    IMAGE_BACKEND_DEFAULT_WEBUI: "Forge (WebUI)",
    IMAGE_BACKEND_DEFAULT_COMFYUI: "ComfyUI",
    IMAGE_BACKEND_DEFAULT_AUTOMATIC: "Automatic",
}
IMAGE_BACKEND_HELP = (
    "ComfyUI supports txt2img and img2img for SDXL, with the ADetailer face and hand pass; txt2img for "
    "Qwen-Image; txt2img and picture edits for FLUX.2 Klein 4B; and picture edits with Qwen Image Edit. It "
    "also makes and edits pictures with Ideogram 4.6. Hires fix, refiner, upscale and ControlNet need Forge. "
    "Automatic uses ComfyUI for a job only when everything in it is proven there (now: text to picture "
    "with SDXL, FLUX.2 Klein 4B and Z-Image Turbo; a LoRA only with SDXL), and Forge for the rest. "
    "Applies to new jobs at once; no restart is needed."
)


class EngineSettingsDialog(ttk.Frame):
    """Dialog content that edits persisted engine settings."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        config_manager: ConfigManager,
        on_save: Callable[[dict[str, Any]], None] | None = None,
        on_cancel: Callable[[], None] | None = None,
        status_text: str | None = None,
        content_visibility_mode: str = "nsfw",
        on_content_visibility_mode_change: Callable[[str], None] | None = None,
        running_runtime_identity: str | None = None,
        managed_comfy_contract: ManagedComfyContract | None = None,
        managed_comfy_detector: Callable[[ManagedComfyContract, int], ManagedComfyDetection]
        | None = None,
        comfy_launch_facts: Callable[[], ComfyLaunchFacts] | None = None,
        mac_pilot_desk: Any = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(master, **kwargs)
        self.config_manager = config_manager
        self._mac_pilot_desk = mac_pilot_desk
        self._comfy_launch_facts = comfy_launch_facts or (
            lambda: read_comfy_launch_facts(config_manager)
        )
        self._comfy_repair_reason = ""
        self._comfy_detection_note = ""
        self._save_error_var = tk.StringVar()
        self._comfy_contract_error = ""
        if managed_comfy_contract is None:
            try:
                managed_comfy_contract = load_managed_comfy_contract()
            except ManagedComfyContractError as exc:
                self._comfy_contract_error = str(exc)
        self._comfy_contract = managed_comfy_contract
        self._comfy_detector = managed_comfy_detector or (
            lambda contract, port: detect_managed_comfy(contract, port=port)
        )
        self._comfy_command: list[str] = []
        self._initial_comfy: tuple[tuple[str, ...], str, str] = ((), "", "")
        self._comfy_base_url_var = tk.StringVar()
        self._comfy_workdir = ""
        self._comfy_command_text_var = tk.StringVar()
        self._comfy_status_var = tk.StringVar()
        self._running_identity = running_runtime_identity
        self._initial_runtime = ""
        self._initial_identity_raw = ""
        self._invalid_identity: str | None = None
        self._runtime_var = tk.StringVar()
        self._image_backend_var = tk.StringVar()
        self._initial_image_backend = ""
        self._invalid_image_backend: str | None = None
        self._effective_endpoint_var = tk.StringVar()
        self._runtime_notice_var = tk.StringVar()
        self._on_save = on_save
        self._on_cancel = on_cancel
        self._on_content_visibility_mode_change = on_content_visibility_mode_change

        self._webui_base_url_var = tk.StringVar()
        self._webui_workdir_var = tk.StringVar()
        self._webui_autostart_var = tk.BooleanVar()
        self._webui_initial_timeout_var = tk.DoubleVar()
        self._webui_retry_count_var = tk.IntVar()
        self._webui_retry_interval_var = tk.DoubleVar()
        self._webui_total_timeout_var = tk.DoubleVar()
        self._output_dir_var = tk.StringVar()
        self._model_dir_var = tk.StringVar()
        self._off_pc_dir_var = tk.StringVar()
        self._kept_off_pc_var = tk.BooleanVar()
        self._catalogue_source_var = tk.StringVar()
        self._frame_cleanup_var = tk.BooleanVar()
        self._content_visibility_mode_var = tk.StringVar(
            value=normalize_content_visibility_mode(content_visibility_mode).value
        )
        self._prompt_optimizer_vars: dict[str, tk.Variable] = {
            "enabled": tk.BooleanVar(),
            "optimize_positive": tk.BooleanVar(),
            "optimize_negative": tk.BooleanVar(),
            "dedupe_enabled": tk.BooleanVar(),
            "preserve_lora_relative_order": tk.BooleanVar(),
            "preserve_unknown_order": tk.BooleanVar(),
            "enable_score_based_classification": tk.BooleanVar(),
            "allow_subject_anchor_boost": tk.BooleanVar(),
            "log_before_after": tk.BooleanVar(),
            "log_bucket_assignments": tk.BooleanVar(),
            "large_chunk_warning_threshold": tk.IntVar(),
            "subject_anchor_boost_min_chunk_count": tk.IntVar(),
        }

        self._field_vars: dict[str, tk.Variable] = {
            "webui_base_url": self._webui_base_url_var,
            "webui_workdir": self._webui_workdir_var,
            "webui_autostart_enabled": self._webui_autostart_var,
            "webui_health_initial_timeout_seconds": self._webui_initial_timeout_var,
            "webui_health_retry_count": self._webui_retry_count_var,
            "webui_health_retry_interval_seconds": self._webui_retry_interval_var,
            "webui_health_total_timeout_seconds": self._webui_total_timeout_var,
            "output_dir": self._output_dir_var,
            "model_dir": self._model_dir_var,
            "user_data_off_pc_dir": self._off_pc_dir_var,
            "kept_output_off_pc_enabled": self._kept_off_pc_var,
            CATALOGUE_SOURCE_SETTING: self._catalogue_source_var,
            "video_frame_cleanup_enabled": self._frame_cleanup_var,
        }

        # The sections scroll; the buttons below them stay in view at any window height.
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self._scroll = ScrollableFrame(self)
        self._scroll.grid(row=0, column=0, sticky="nsew")
        self._body = self._scroll.inner
        self._body.configure(style="TFrame")  # the dialog's own page surface
        self._body.columnconfigure(0, weight=1)
        if status_text:
            engine = "A1111" if running_runtime_identity == A1111_WEBUI_IDENTITY else "Forge"
            ttk.Label(
                self._body,
                text=f"{engine} status: {status_text}",
                style="Page.Muted.TLabel",
            ).grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 4))

        self._build_sections()
        self._apply_settings()
        self._build_actions()

    def _build_sections(self) -> None:
        image_backend_frame = ttk.LabelFrame(self._body, text="Image backend", padding=8)
        webui_frame = ttk.LabelFrame(self._body, text="WebUI", padding=8)
        paths_frame = ttk.LabelFrame(self._body, text="Paths", padding=8)
        visibility_frame = ttk.LabelFrame(self._body, text="Content Visibility", padding=8)
        health_frame = ttk.LabelFrame(self._body, text="Health Checks", padding=8)
        optimizer_frame = ttk.LabelFrame(self._body, text="Prompt Optimizer", padding=8)
        comfy_frame = ttk.LabelFrame(self._body, text="Video runtime (ComfyUI)", padding=8)

        image_backend_frame.grid(row=1, column=0, sticky="ew", padx=8, pady=4)
        webui_frame.grid(row=2, column=0, sticky="ew", padx=8, pady=4)
        paths_frame.grid(row=3, column=0, sticky="ew", padx=8, pady=4)
        visibility_frame.grid(row=4, column=0, sticky="ew", padx=8, pady=4)
        health_frame.grid(row=5, column=0, sticky="ew", padx=8, pady=4)
        optimizer_frame.grid(row=6, column=0, sticky="ew", padx=8, pady=4)
        comfy_frame.grid(row=7, column=0, sticky="ew", padx=8, pady=4)
        self._comfy_section = comfy_frame
        self._build_image_backend_section(image_backend_frame)
        comfy_frame.columnconfigure(1, weight=1)
        self._build_comfy_section(comfy_frame)

        webui_frame.columnconfigure(1, weight=1)
        paths_frame.columnconfigure(1, weight=1)
        visibility_frame.columnconfigure(0, weight=1)
        health_frame.columnconfigure(1, weight=1)
        optimizer_frame.columnconfigure(0, weight=1)
        optimizer_frame.columnconfigure(1, weight=1)

        ttk.Label(webui_frame, text="Runtime:").grid(row=0, column=0, sticky="nw", pady=2)
        runtime_frame = ttk.Frame(webui_frame)
        runtime_frame.grid(row=0, column=1, sticky="w")
        for index, choice in enumerate((RUNTIME_DEFAULT, RUNTIME_A1111)):
            ttk.Radiobutton(
                runtime_frame,
                text=_RUNTIME_LABEL[choice],
                value=choice,
                variable=self._runtime_var,
                style="Page.TRadiobutton",
            ).grid(row=index, column=0, sticky="w")
        ttk.Label(
            webui_frame, textvariable=self._runtime_notice_var, style="Muted.TLabel", wraplength=420
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 0))
        self._add_label_entry(webui_frame, "API URL:", self._webui_base_url_var, row=2)
        ttk.Label(
            webui_frame, textvariable=self._effective_endpoint_var, style="Muted.TLabel"
        ).grid(row=3, column=1, sticky="w", padx=(4, 0))
        self._add_label_entry(webui_frame, "WebUI workdir:", self._webui_workdir_var, row=4)
        ttk.Checkbutton(
            webui_frame,
            text="Autostart WebUI",
            variable=self._webui_autostart_var,
        ).grid(row=5, column=0, columnspan=2, sticky="w", pady=(4, 0))

        self._add_label_entry(paths_frame, "Default output folder:", self._output_dir_var, row=0)
        self._add_label_entry(paths_frame, "Model directory:", self._model_dir_var, row=1)
        ttk.Label(
            paths_frame,
            text=(
                "New jobs save images in the default output folder unless the PromptPack's saved settings name "
                "their own. Changing it does not move or alter queued or finished jobs."
            ),
            style="Muted.TLabel",
            wraplength=420,
            justify="left",
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(4, 0))

        ttk.Checkbutton(
            paths_frame,
            text="Move a video's PNG frames to the Recycle Bin 7 days after its clip is made (clips are kept)",
            variable=self._frame_cleanup_var,
        ).grid(row=3, column=0, columnspan=2, sticky="w", pady=(4, 0))

        self._add_label_entry(paths_frame, "Off-PC backup folder:", self._off_pc_dir_var, row=4)
        ttk.Label(
            paths_frame,
            text=(
                "A network share, external drive or synced folder that also gets the newest daily copy of your "
                "own data, the Motion Library (not the files of linked clips) and the newest two job database "
                "backups. Anyone who can open that folder can read them. Empty: no off-PC copy."
            ),
            style="Muted.TLabel",
            wraplength=420,
            justify="left",
        ).grid(row=5, column=0, columnspan=2, sticky="w", pady=(4, 0))
        kept_copy = ttk.Checkbutton(
            paths_frame,
            text="Also copy the pictures and clips marked Keep or Favorite to the off-PC backup folder",
            variable=self._kept_off_pc_var,
        )
        kept_copy.grid(row=6, column=0, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Label(
            paths_frame,
            text=(
                "Off until you switch it on. Copies while no job runs, up to 300 GB, and only when at least 10 GB "
                "stays free there for the other backups; otherwise it copies nothing and the app log says why. It "
                "warns before that folder is full. A copied file stays there when you delete it here or take its "
                "mark back."
            ),
            style="Muted.TLabel",
            wraplength=420,
            justify="left",
        ).grid(row=7, column=0, columnspan=2, sticky="w", pady=(4, 0))
        self._add_label_entry(
            paths_frame, "Model catalogue folder:", self._catalogue_source_var, row=8
        )
        ttk.Button(paths_frame, text="Browse…", command=self._choose_catalogue_source).grid(
            row=8, column=2, padx=(4, 0)
        )
        ttk.Label(
            paths_frame,
            text=(
                "The folder with your model research files. Analytics reads it again when a file in it is newer "
                "than the app's copy. Empty: off."
            ),
            style="Muted.TLabel",
            wraplength=420,
            justify="left",
        ).grid(row=9, column=0, columnspan=2, sticky="w", pady=(4, 0))

        ttk.Radiobutton(
            visibility_frame,
            text="NSFW: show all prompts and assets",
            value="nsfw",
            variable=self._content_visibility_mode_var,
        ).grid(row=0, column=0, sticky="w", pady=(0, 2))
        ttk.Radiobutton(
            visibility_frame,
            text="SFW: hide explicit prompts and assets",
            value="sfw",
            variable=self._content_visibility_mode_var,
        ).grid(row=1, column=0, sticky="w")

        self._add_label_entry(
            health_frame,
            "Initial timeout (s):",
            self._webui_initial_timeout_var,
            row=0,
            var_type="float",
        )
        self._add_label_entry(
            health_frame,
            "Retry count:",
            self._webui_retry_count_var,
            row=1,
            var_type="int",
        )
        self._add_label_entry(
            health_frame,
            "Retry interval (s):",
            self._webui_retry_interval_var,
            row=2,
            var_type="float",
        )
        self._add_label_entry(
            health_frame,
            "Total timeout (s):",
            self._webui_total_timeout_var,
            row=3,
            var_type="float",
        )
        optimizer_specs = [
            ("enabled", "Enable"),
            ("optimize_positive", "Optimize Positive"),
            ("optimize_negative", "Optimize Negative"),
            ("dedupe_enabled", "Enable Dedupe"),
            ("preserve_lora_relative_order", LORA_POSITION_LABEL),
            ("preserve_unknown_order", "Preserve Unknown"),
            ("enable_score_based_classification", "Score-Based"),
            ("log_before_after", "Log Before/After"),
            ("log_bucket_assignments", "Log Buckets"),
        ]
        for index, (key, label) in enumerate(optimizer_specs):
            control = ttk.Checkbutton(
                optimizer_frame,
                text=label,
                variable=self._prompt_optimizer_vars[key],
            )
            control.grid(row=index // 2, column=index % 2, sticky="w", pady=2)
            if key == "preserve_lora_relative_order":
                attach_tooltip(control, LORA_POSITION_HELP)
            elif key == "preserve_unknown_order":
                attach_tooltip(control, UNKNOWN_POSITION_HELP)
        self._add_label_entry(
            optimizer_frame,
            "Chunk warning threshold:",
            self._prompt_optimizer_vars["large_chunk_warning_threshold"],
            row=5,
            var_type="int",
        )

    # ---- video runtime (ComfyUI launch configuration; applied at restart) -------------------------------
    def _build_comfy_section(self, frame: ttk.LabelFrame) -> None:
        self._add_label_entry(frame, "ComfyUI URL:", self._comfy_base_url_var, row=0)
        ttk.Label(frame, text="Launch command:").grid(row=1, column=0, sticky="nw", pady=2)
        ttk.Label(
            frame, textvariable=self._comfy_command_text_var, style="Muted.TLabel", wraplength=420
        ).grid(row=1, column=1, sticky="w", padx=(4, 0), pady=2)
        ttk.Label(
            frame, textvariable=self._comfy_status_var, style="Muted.TLabel", wraplength=480
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(2, 4))
        buttons = ttk.Frame(frame)
        buttons.grid(row=3, column=0, columnspan=2, sticky="w")
        self.use_managed_comfy_button = ttk.Button(
            buttons, text="Use managed install", command=self.use_managed_comfy_install
        )
        self.use_managed_comfy_button.grid(row=0, column=0, padx=(0, 4))
        self.add_comfy_flags_button = ttk.Button(
            buttons, text="Add required flags", command=self.add_required_comfy_flags
        )
        self.add_comfy_flags_button.grid(row=0, column=1, padx=(0, 4))
        self.clear_comfy_command_button = ttk.Button(
            buttons, text="Clear launch command", command=self.clear_comfy_command
        )
        self.clear_comfy_command_button.grid(row=0, column=2)

    def _load_comfy_settings(self, settings: dict[str, Any]) -> None:
        self._comfy_command = [str(part) for part in settings.get("comfy_command") or []]
        self._comfy_workdir = str(settings.get("comfy_workdir") or "")
        self._comfy_base_url_var.set(str(settings.get("comfy_base_url") or ""))
        self._initial_comfy = self._comfy_state()
        self._comfy_base_url_var.trace_add("write", lambda *_a: self._refresh_comfy_labels())
        self._refresh_comfy_labels()

    def _comfy_state(self) -> tuple[tuple[str, ...], str, str]:
        return (
            tuple(self._comfy_command),
            self._comfy_workdir,
            self._comfy_base_url_var.get().strip(),
        )

    def comfy_settings_changed(self) -> bool:
        return self._comfy_state() != self._initial_comfy

    def comfy_command(self) -> list[str]:
        return list(self._comfy_command)

    def focus_video_runtime(self, reason: str = "") -> None:
        """Opened from Fix ComfyUI Setup: say why, and put focus on the first available repair action."""

        self._comfy_repair_reason = reason.strip()
        self._refresh_comfy_labels()
        self.after_idle(self._reveal_video_runtime)
        for button in (self.add_comfy_flags_button, self.use_managed_comfy_button):
            try:
                if button.instate(["!disabled"]):
                    button.focus_set()
                    return
            except tk.TclError:
                return

    def _reveal_video_runtime(self, attempts: int = 20) -> None:
        try:
            # A window still being opened has no size to scroll within yet.
            if attempts and self._scroll.winfo_height() <= 1:
                self.after(50, self._reveal_video_runtime, attempts - 1)
                return
            self._scroll.reveal(self._comfy_section)
        except tk.TclError:
            return

    def natural_size(self) -> tuple[int, int]:
        """Width and height that show every section and button without scrolling."""

        self.update_idletasks()
        scrollbar_width = self._scroll.scrollbar_width()
        width = max(self._body.winfo_reqwidth() + scrollbar_width, self._actions.winfo_reqwidth())
        padding = 16  # the action bar's pady
        return width, self._body.winfo_reqheight() + self._actions.winfo_reqheight() + padding

    def pack_fitted(self, parent: tk.Misc) -> None:
        """Fill the window holding this panel and size that window to the screen ``parent`` is on."""

        self.pack(fill=tk.BOTH, expand=True)
        width, height = self.natural_size()
        window = self.winfo_toplevel()
        fit_window_to_screen(window, content_width=width, content_height=height, parent=parent)

    def _safe_launch_facts(self) -> ComfyLaunchFacts:
        try:
            return self._comfy_launch_facts()
        except Exception:  # noqa: BLE001 - unreadable facts are simply not shown
            return ComfyLaunchFacts()

    def comfy_status_text(self, *, launch_issue: str | None = None) -> str:
        facts = self._safe_launch_facts()
        parts = []
        if self._comfy_repair_reason:
            parts.append(f"Why you are here: {self._comfy_repair_reason}")
        parts.append(self._comfy_assessment_text(launch_issue))
        if self._comfy_detection_note:
            parts.append(self._comfy_detection_note)
        parts.extend(
            text
            for text in (environment_override_notice(facts), restart_pending_notice(facts))
            if text
        )
        return "\n".join(parts)

    def _comfy_assessment_text(self, launch_issue: str | None) -> str:
        contract = self._comfy_contract
        if contract is None:
            return f"Managed ComfyUI contract unavailable: {self._comfy_contract_error}"
        assessment = assess_comfy_command(self._comfy_command, contract)
        if assessment.kind == "none":
            return (
                "No launch command: StableNew only uses a ComfyUI that is already running at the URL, "
                "and refuses workflows that need launch flags it cannot verify (Wan-Animate-2). "
                "Use managed install to let StableNew launch its own ComfyUI."
            )
        source = (
            f"Managed ComfyUI {contract.release}"
            if assessment.kind == "managed"
            else "Custom ComfyUI command"
        )
        if launch_issue is None:
            launch_issue = self._comfy_pin_issue()
        if launch_issue:
            if PINNED_MEMORY_FLAG in self._comfy_command:
                return (
                    f"{source}. {launch_issue} Use Remove unsupported flag, then save and restart."
                )
            return (
                f"{source}. This install cannot accept {PINNED_MEMORY_FLAG}. "
                "Choose a compatible install for workflows that require it."
            )
        if assessment.missing_flags:
            return (
                f"{source}. Missing required flags: {' '.join(assessment.missing_flags)}; workflows that "
                "need them (Wan-Animate-2) are refused. Add required flags to fix."
            )
        return f"{source}. All required launch flags are present."

    def _refresh_comfy_labels(self) -> None:
        self._comfy_command_text_var.set(
            " ".join(self._comfy_command) if self._comfy_command else "(none)"
        )
        launch_issue = self._comfy_pin_issue()
        self._comfy_status_var.set(self.comfy_status_text(launch_issue=launch_issue))
        can_remove = bool(launch_issue and PINNED_MEMORY_FLAG in self._comfy_command)
        contract = self._comfy_contract
        missing = bool(
            contract is not None
            and self._comfy_command
            and assess_comfy_command(self._comfy_command, contract).missing_flags
        )
        try:
            self.use_managed_comfy_button.state(
                ["!disabled"] if contract is not None else ["disabled"]
            )
            self.add_comfy_flags_button.configure(
                text="Remove unsupported flag" if can_remove else "Add required flags",
                command=self._remove_unsupported_comfy_flag
                if can_remove
                else self.add_required_comfy_flags,
            )
            can_edit_flags = can_remove or (missing and not launch_issue)
            self.add_comfy_flags_button.state(["!disabled"] if can_edit_flags else ["disabled"])
            self.clear_comfy_command_button.state(
                ["!disabled"] if self._comfy_command else ["disabled"]
            )
        except (AttributeError, tk.TclError):
            pass

    def use_managed_comfy_install(self) -> bool:
        """Select the managed installation the contract describes (explicit operator action)."""

        contract = self._comfy_contract
        if contract is None:
            return False
        detection = self._comfy_detector(
            contract, port_from_base_url(self._comfy_base_url_var.get())
        )
        if not detection.found:
            self._comfy_detection_note = (
                "Managed ComfyUI not found:\n- "
                + "\n- ".join(detection.problems)
                + "\nSee docs/runbooks/managed_comfy_runtime.md to build it; nothing was changed."
            )
            self._refresh_comfy_labels()
            messagebox.showwarning(
                "Managed ComfyUI not found",
                "\n".join(detection.problems)
                + "\n\nSee docs/runbooks/managed_comfy_runtime.md to build it.",
            )
            return False
        self._comfy_detection_note = ""
        updates = detection.settings_updates()
        self._comfy_command = list(updates["comfy_command"])
        self._comfy_workdir = str(updates["comfy_workdir"])
        self._comfy_base_url_var.set(str(updates["comfy_base_url"]))
        self._refresh_comfy_labels()
        return True

    def add_required_comfy_flags(self) -> None:
        contract = self._comfy_contract
        if contract is None or not self._comfy_command or self._comfy_pin_issue():
            return
        self._comfy_command = with_required_flags(self._comfy_command, contract.required_flags)
        self._refresh_comfy_labels()

    def _comfy_pin_issue(self) -> str:
        contract = self._comfy_contract
        if contract is None or assess_comfy_command(self._comfy_command, contract).kind != "custom":
            return ""
        candidate = with_required_flags(self._comfy_command, (PINNED_MEMORY_FLAG,))
        try:
            plan_comfy_launch(candidate, self._comfy_workdir, ())
        except UnsupportedConfiguredComfyFlag as exc:
            return str(exc)
        return ""

    def _remove_unsupported_comfy_flag(self) -> None:
        if not self._comfy_pin_issue():
            return
        self._comfy_command = [part for part in self._comfy_command if part != PINNED_MEMORY_FLAG]
        self._refresh_comfy_labels()

    def clear_comfy_command(self) -> None:
        self._comfy_command = []
        self._comfy_workdir = ""
        self._refresh_comfy_labels()

    def _collect_comfy_values(self, values: dict[str, Any]) -> None:
        # Only a changed configuration is written; an unchanged one never rewrites what is persisted.
        if not self.comfy_settings_changed():
            return
        values["comfy_command"] = list(self._comfy_command)
        values["comfy_workdir"] = self._comfy_workdir
        values["comfy_base_url"] = self._comfy_base_url_var.get().strip()

    def _build_actions(self) -> None:
        btn_frame = self._actions = ttk.Frame(self)
        btn_frame.grid(row=1, column=0, sticky="ew", padx=8, pady=(8, 8))
        btn_frame.columnconfigure((0, 1, 2), weight=1)

        restore_btn = ttk.Button(btn_frame, text="Restore Defaults", command=self.restore_defaults)
        restore_btn.grid(row=0, column=0, sticky="ew")
        cancel_btn = ttk.Button(btn_frame, text="Cancel", command=self._handle_cancel)
        cancel_btn.grid(row=0, column=1, sticky="ew", padx=4)
        save_btn = ttk.Button(btn_frame, text="Save & Close", command=self._handle_save)
        save_btn.grid(row=0, column=2, sticky="ew")
        # A failed save is shown here, inline and non-modal: the dialog stays open without a blocking pop-up.
        ttk.Label(
            btn_frame, textvariable=self._save_error_var, style="Page.Muted.TLabel", wraplength=480
        ).grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 0))
        # REVIEW-LANES 5.3: the review reasons, lanes and albums (saved on their own, not with these settings).
        extras = ttk.Frame(self._body)
        extras.grid(row=8, column=0, sticky="ew", padx=8, pady=4)
        self.review_lists_button = ttk.Button(
            extras, text="Review reasons and lanes…", command=self._open_review_lists
        )
        self.review_lists_button.grid(row=0, column=0, sticky="w")
        if self._mac_pilot_desk is not None:
            ttk.Button(extras, text="Mac pilot…", command=self._open_mac_pilot).grid(
                row=1, column=0, sticky="w", pady=(6, 0)
            )

    def _open_mac_pilot(self) -> None:
        from src.gui.mac_pilot_dialog import open_mac_pilot_window

        window = open_mac_pilot_window(self, self._mac_pilot_desk)
        window.grab_set()  # the settings window holds the grab; without this the new one is dead

    def _open_review_lists(self) -> None:
        from src.gui.views.review_lists_window_v2 import open_review_lists_window
        from src.learning.learning_paths import get_learning_records_path

        open_review_lists_window(
            self, records_path=lambda: get_learning_records_path(create_parent=False)
        )

    def _choose_catalogue_source(self) -> None:
        folder = filedialog.askdirectory(
            parent=self, initialdir=self._catalogue_source_var.get() or None, mustexist=True
        )
        if folder:
            self._catalogue_source_var.set(folder)

    def _add_label_entry(
        self,
        parent: ttk.Frame | ttk.Labelframe,
        label: str,
        var: tk.Variable,
        *,
        row: int,
        var_type: str | None = None,
    ) -> None:
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=2)
        if isinstance(var, tk.BooleanVar):
            chk = ttk.Checkbutton(parent, variable=var)
            chk.grid(row=row, column=1, sticky="w", pady=2)
            return

        entry = ttk.Entry(parent, textvariable=var)
        entry.grid(row=row, column=1, sticky="ew", pady=2, padx=(4, 0))
        if var_type == "int":
            entry.configure(
                validate="key", validatecommand=(entry.register(self._validate_int), "%P")
            )
        elif var_type == "float":
            entry.configure(
                validate="key", validatecommand=(entry.register(self._validate_float), "%P")
            )

    def _validate_int(self, value: str) -> bool:
        if value == "":
            return True
        try:
            int(value)
            return True
        except ValueError:
            return False

    def _validate_float(self, value: str) -> bool:
        if value == "":
            return True
        try:
            float(value)
            return True
        except ValueError:
            return False

    def _apply_settings(self) -> None:
        settings = self.config_manager.load_settings()
        defaults = self.config_manager.get_default_engine_settings()
        for key, var in self._field_vars.items():
            value = settings.get(key, defaults.get(key))
            if isinstance(var, tk.BooleanVar):
                var.set(bool(value))
            elif isinstance(var, tk.IntVar):
                var.set(int(value or 0))
            elif isinstance(var, tk.DoubleVar):
                var.set(float(value or 0.0))
            else:
                var.set(str(value or ""))
        prompt_defaults = dict(DEFAULT_PROMPT_OPTIMIZER_SETTINGS)
        prompt_defaults.update(defaults.get("prompt_optimizer") or {})
        prompt_defaults.update(settings.get("prompt_optimizer") or {})
        self._prompt_optimizer_settings = prompt_defaults
        for key, var in self._prompt_optimizer_vars.items():
            value = prompt_defaults.get(key)
            if isinstance(var, tk.BooleanVar):
                var.set(bool(value))
            else:
                var.set(int(value or 0))
        self._load_runtime_choice(settings)
        self._load_image_backend_choice(settings)
        self._load_comfy_settings(settings)
        self._runtime_var.trace_add("write", self._on_runtime_changed)
        self._webui_base_url_var.trace_add("write", lambda *_a: self._refresh_runtime_labels())
        self._refresh_runtime_labels()

    # ---- image backend default (application-level, applies to new jobs without a restart) ----------------
    def _build_image_backend_section(self, frame: ttk.LabelFrame) -> None:
        frame.columnconfigure(1, weight=1)
        ttk.Label(frame, text="New still images use:").grid(row=0, column=0, sticky="w", pady=2)
        choices = ttk.Frame(frame)
        choices.grid(row=0, column=1, sticky="w")
        for index, choice in enumerate(IMAGE_BACKEND_DEFAULT_CHOICES):
            ttk.Radiobutton(
                choices,
                text=_IMAGE_BACKEND_LABEL[choice],
                value=choice,
                variable=self._image_backend_var,
                style="Page.TRadiobutton",
            ).grid(row=0, column=index, sticky="w", padx=(0, 12))
        ttk.Label(
            frame, text=IMAGE_BACKEND_HELP, style="Muted.TLabel", wraplength=420, justify="left"
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 0))

    def _load_image_backend_choice(self, settings: dict[str, Any]) -> None:
        raw = settings.get(IMAGE_BACKEND_DEFAULT_SETTING)
        try:
            choice = normalize_image_backend_default(raw)
        except ValueError:
            # Fail closed: an unknown persisted value selects neither backend until the operator chooses.
            self._invalid_image_backend = str(raw)
            self._initial_image_backend = ""
            self._image_backend_var.set("")
            return
        self._invalid_image_backend = None
        self._initial_image_backend = choice
        self._image_backend_var.set(choice)

    def selected_image_backend(self) -> str:
        return str(self._image_backend_var.get() or "")

    def set_image_backend(self, choice: str) -> None:
        self._image_backend_var.set(choice)

    # ---- runtime selection (application-level, restart-required) -----------------------------------------
    def _load_runtime_choice(self, settings: dict[str, Any]) -> None:
        self._initial_identity_raw = str(settings.get("webui_runtime_identity") or "").strip()
        try:
            effective = resolve_configured_webui_runtime_identity(settings)
        except ValueError:
            # Fail closed: an invalid persisted identity selects neither runtime until the operator chooses.
            self._invalid_identity = self._initial_identity_raw or "(from the environment)"
            self._initial_runtime = ""
            self._runtime_var.set("")
            return
        choice = RUNTIME_A1111 if effective == A1111_WEBUI_IDENTITY else RUNTIME_DEFAULT
        self._initial_runtime = choice
        self._runtime_var.set(choice)
        if self._running_identity is None:
            self._running_identity = effective

    def selected_runtime(self) -> str:
        return str(self._runtime_var.get() or "")

    def set_runtime(self, choice: str) -> None:
        self._runtime_var.set(choice)

    def _selected_identity(self) -> str | None:
        return _RUNTIME_IDENTITY.get(self.selected_runtime())

    def restart_required(self) -> bool:
        identity = self._selected_identity()
        return bool(identity and self._running_identity and identity != self._running_identity)

    def effective_endpoint_text(self) -> str:
        identity = self._selected_identity()
        if identity is None:
            return "Effective endpoint: choose a runtime"
        url = resolve_effective_webui_base_url(
            {"webui_base_url": self._webui_base_url_var.get()}, identity=identity
        )
        return f"Effective endpoint: {url} ({_RUNTIME_LABEL[self.selected_runtime()]})"

    def runtime_notice_text(self) -> str:
        if self._selected_identity() is None:
            return (
                f"Invalid webui_runtime_identity '{self._invalid_identity}'. Choose a runtime to repair it; "
                "no fallback is applied."
            )
        if self.restart_required():
            return (
                "Restart StableNew to switch runtimes. The running runtime is not stopped or changed; until "
                "you restart, new image jobs are rejected because it no longer matches this selection."
            )
        return ""

    def _on_runtime_changed(self, *_args: Any) -> None:
        identity = self._selected_identity()
        if identity is not None:
            known = {
                default_webui_base_url(FORGE_WEBUI_IDENTITY).rstrip("/"),
                default_webui_base_url(A1111_WEBUI_IDENTITY).rstrip("/"),
                "",
            }
            if self._webui_base_url_var.get().strip().rstrip("/") in known:
                self._webui_base_url_var.set(default_webui_base_url(identity))
        self._refresh_runtime_labels()

    def _refresh_runtime_labels(self) -> None:
        self._effective_endpoint_var.set(self.effective_endpoint_text())
        self._runtime_notice_var.set(self.runtime_notice_text())

    def collect_values(self) -> dict[str, Any]:
        values: dict[str, Any] = {}
        for key, var in self._field_vars.items():
            if isinstance(var, tk.BooleanVar):
                values[key] = bool(var.get())
            elif isinstance(var, tk.IntVar):
                values[key] = int(var.get())
            elif isinstance(var, tk.DoubleVar):
                values[key] = float(var.get())
            else:
                values[key] = str(var.get()).strip()
        values["prompt_optimizer"] = {
            **self._prompt_optimizer_settings,
            **{
                key: (bool(var.get()) if isinstance(var, tk.BooleanVar) else int(var.get()))
                for key, var in self._prompt_optimizer_vars.items()
            },
        }
        self._collect_comfy_values(values)
        image_choice = self.selected_image_backend()
        if (
            image_choice != self._initial_image_backend
            and image_choice in IMAGE_BACKEND_DEFAULT_CHOICES
        ):
            # Only a changed selection is written, as for the runtime; an unchanged one never rewrites the file.
            values[IMAGE_BACKEND_DEFAULT_SETTING] = image_choice
        choice = self.selected_runtime()
        identity = self._selected_identity()
        if choice != self._initial_runtime:
            # Only a changed selection is written; an unchanged one never rewrites (or pins) what is persisted.
            values["webui_runtime_identity"] = (
                A1111_WEBUI_IDENTITY if choice == RUNTIME_A1111 else ""
            )
        if identity is not None:
            url = str(values.get("webui_base_url") or "").strip()
            if url.rstrip("/") == default_webui_base_url(identity).rstrip("/"):
                # An identity default is not operator intent: persist the neutral flat default so a later runtime
                # switch can never inherit the other runtime's endpoint.
                values["webui_base_url"] = A1111_DEFAULT_BASE_URL
        return values

    def _validate(self, values: dict[str, Any]) -> bool:
        if self._selected_identity() is None:
            messagebox.showwarning("Settings", "Choose a WebUI runtime before saving.")
            return False
        if self.selected_image_backend() not in IMAGE_BACKEND_DEFAULT_CHOICES:
            messagebox.showwarning(
                "Settings",
                f"Choose an image backend before saving (the saved value '{self._invalid_image_backend}' is not valid).",
            )
            return False
        if self.comfy_settings_changed() and not self._comfy_base_url_var.get().strip():
            messagebox.showwarning("Settings", "ComfyUI URL must be provided.")
            return False
        base_url = str(values.get("webui_base_url") or "").strip()
        if not base_url:
            messagebox.showwarning("Settings", "WebUI API URL must be provided.")
            return False
        return True

    def _handle_save(self) -> None:
        values = self.collect_values()
        if not self._validate(values):
            return
        self._save_error_var.set("")
        if callable(self._on_save):
            try:
                self._on_save(values)
            except Exception as exc:  # noqa: BLE001 - a failed save is reported; the dialog stays open
                self._save_error_var.set(
                    f"The settings were not saved: {exc} Nothing was applied. Fix the problem and "
                    "choose Save & Close again, or Cancel."
                )
                return
        if self.restart_required():
            messagebox.showinfo("Settings", self.runtime_notice_text())
        if self.comfy_settings_changed():
            override = environment_override_notice(self._safe_launch_facts())
            messagebox.showinfo(
                "Settings",
                "Restart StableNew to apply the video runtime (ComfyUI) change. A ComfyUI that is "
                "already running is not stopped or changed."
                + (f"\n\n{override}" if override else ""),
            )
        if callable(self._on_content_visibility_mode_change):
            try:
                self._on_content_visibility_mode_change(
                    normalize_content_visibility_mode(self._content_visibility_mode_var.get()).value
                )
            except Exception:
                pass
        self.master.destroy()

    def _handle_cancel(self) -> None:
        if callable(self._on_cancel):
            try:
                self._on_cancel()
            except Exception:
                pass
        self.master.destroy()

    def restore_defaults(self) -> None:
        defaults = self.config_manager.get_default_engine_settings()
        self._runtime_var.set(RUNTIME_DEFAULT)
        self._image_backend_var.set(IMAGE_BACKEND_DEFAULT_WEBUI)
        for key, var in self._field_vars.items():
            value = defaults.get(key)
            if isinstance(var, tk.BooleanVar):
                var.set(bool(value))
            elif isinstance(var, tk.IntVar):
                var.set(int(value or 0))
            elif isinstance(var, tk.DoubleVar):
                var.set(float(value or 0.0))
            else:
                var.set(str(value or ""))
        prompt_defaults = dict(DEFAULT_PROMPT_OPTIMIZER_SETTINGS)
        prompt_defaults.update(defaults.get("prompt_optimizer") or {})
        self._prompt_optimizer_settings = prompt_defaults
        for key, var in self._prompt_optimizer_vars.items():
            value = prompt_defaults.get(key)
            if isinstance(var, tk.BooleanVar):
                var.set(bool(value))
            else:
                var.set(int(value or 0))
