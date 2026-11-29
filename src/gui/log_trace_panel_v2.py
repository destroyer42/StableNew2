"""Trace and operator log panel for GUI V2."""

from __future__ import annotations

import json
import threading
import time
import tkinter as tk
from collections.abc import Callable, Iterable
from datetime import datetime
from tkinter import ttk
from typing import Any

from src.gui.theme_v2 import (
    ASWF_ERROR_RED,
    BACKGROUND_ELEVATED,
    HIGHLIGHT_WARNING,
    TEXT_PRIMARY,
)
from src.gui.tooltip import attach_tooltip
from src.gui.view_contracts.workspace_density_contract import severity_counts, severity_summary
from src.utils import InMemoryLogHandler
from src.utils.logger import normalize_log_message


class LogTracePanelV2(ttk.Frame):
    """Collapsible panel that shows recent log entries."""

    SLOW_REFRESH_THRESHOLD_MS = 25.0

    def __init__(
        self,
        master: tk.Misc,
        log_handler: InMemoryLogHandler,
        *args: Any,
        on_generate_bundle: Callable[[], None] | None = None,
        audience: str = "trace",
        initially_expanded: bool | None = None,
        **kwargs: Any,
    ):
        """``initially_expanded`` defaults to compact for the Operator Log (PR-GUI-110: a one-row header with a
        warning/error summary; details, filters and Crash Bundle stay one click away) and expanded for the
        Trace Log."""

        super().__init__(master, *args, **kwargs)
        self._log_handler = log_handler
        self._audience = audience
        self._expanded = tk.BooleanVar(value=False)
        self._level_filter = tk.StringVar(value="INFO+" if audience == "operator" else "ALL")
        self._subsystem_filter = tk.StringVar(value="")
        self._job_filter = tk.StringVar(value="")
        self._event_filter = tk.StringVar(value="")
        self._stage_filter = tk.StringVar(value="")
        self._auto_scroll = tk.BooleanVar(value=True)
        self._refresh_job: str | None = None
        self._last_rendered_lines: tuple[tuple[str, str], ...] = ()
        self._last_log_version = -1
        self._last_filter_signature: tuple[str, str, str, str, str] | None = None
        self._render_entry_limit = 150 if audience == "operator" else 300
        self._deferred_refresh_id: str | None = None
        self._severity_version = -1
        self._severity_counts: tuple[int, int] = (0, 0)
        self._start_expanded = (
            bool(initially_expanded) if initially_expanded is not None else audience != "operator"
        )
        self._refresh_metrics: dict[str, int | float] = {
            "count": 0,
            "total_ms": 0.0,
            "max_ms": 0.0,
            "last_ms": 0.0,
            "slow_count": 0,
            "append_only_count": 0,
            "rollover_count": 0,
            "tail_update_count": 0,
            "full_rebuild_count": 0,
            "skipped_collapsed_count": 0,
            "skipped_unchanged_count": 0,
        }

        header = ttk.Frame(self)
        header.pack(side=tk.TOP, fill=tk.X)

        self._title_label = ttk.Label(
            header,
            text="Operator Log" if audience == "operator" else "Trace Log",
        )
        self._title_label.pack(side=tk.LEFT, padx=(0, 8))

        self._toggle_btn = ttk.Button(
            header,
            text="Details v",
            width=12,
            command=self._on_toggle,
        )
        self._toggle_btn.pack(side=tk.LEFT)

        # Filters and auto-scroll belong to the details view: they are mapped only while it is expanded.
        self._filter_bar = ttk.Frame(header)
        filters = self._filter_bar
        ttk.Label(filters, text="Level:").pack(side=tk.LEFT, padx=(8, 2))
        self._level_combo = ttk.Combobox(
            filters,
            textvariable=self._level_filter,
            values=["ALL", "INFO+", "WARN+", "ERROR"],
            state="readonly",
            width=8,
        )
        self._level_combo.pack(side=tk.LEFT)
        self._level_combo.bind("<<ComboboxSelected>>", lambda *_: self.refresh(force=True))

        if audience == "trace":
            ttk.Label(filters, text="Subsystem:").pack(side=tk.LEFT, padx=(8, 2))
            self._subsystem_entry = ttk.Entry(
                filters,
                textvariable=self._subsystem_filter,
                width=12,
            )
            self._subsystem_entry.pack(side=tk.LEFT)
            ttk.Label(filters, text="Stage:").pack(side=tk.LEFT, padx=(8, 2))
            self._stage_entry = ttk.Entry(
                filters,
                textvariable=self._stage_filter,
                width=10,
            )
            self._stage_entry.pack(side=tk.LEFT)
            ttk.Label(filters, text="Event:").pack(side=tk.LEFT, padx=(8, 2))
            self._event_entry = ttk.Entry(
                filters,
                textvariable=self._event_filter,
                width=16,
            )
            self._event_entry.pack(side=tk.LEFT)
            ttk.Label(filters, text="Job ID:").pack(side=tk.LEFT, padx=(8, 2))
            self._job_entry = ttk.Entry(
                filters,
                textvariable=self._job_filter,
                width=14,
            )
            self._job_entry.pack(side=tk.LEFT)
            self._subsystem_filter.trace_add("write", lambda *_: self.refresh(force=True))
            self._stage_filter.trace_add("write", lambda *_: self.refresh(force=True))
            self._event_filter.trace_add("write", lambda *_: self.refresh(force=True))
            self._job_filter.trace_add("write", lambda *_: self.refresh(force=True))

        self._scroll_check = ttk.Checkbutton(
            filters,
            text="Auto-scroll",
            variable=self._auto_scroll,
        )
        self._scroll_check.pack(side=tk.LEFT, padx=(8, 0))

        # Compact, truthful severity indicator from the same log handler; it never hides or dismisses entries.
        self._severity_label = ttk.Label(header, text="", cursor="hand2")
        self._severity_label.pack(side=tk.LEFT, padx=(10, 0))
        self._severity_label.bind("<Button-1>", lambda _event: self.show(), add="+")
        self._severity_tooltip = attach_tooltip(
            self._severity_label,
            "Warnings and errors currently held in the log buffer. Click to open the details.",
        )

        self._bundle_button: ttk.Button | None = None
        if on_generate_bundle:
            self._bundle_button = ttk.Button(
                header,
                text="Crash Bundle",
                width=12,
                command=on_generate_bundle,
            )
            self._bundle_button.pack(side=tk.RIGHT, padx=(0, 8))

        self._body = ttk.Frame(self)

        self._log_text = tk.Text(
            self._body,
            height=6,
            wrap=tk.WORD,
            state=tk.DISABLED,
            font=("TkDefaultFont", 9),
            bg=BACKGROUND_ELEVATED,
            fg=TEXT_PRIMARY,
            insertbackground=TEXT_PRIMARY,
            selectbackground="#3f6fd1",
            selectforeground=TEXT_PRIMARY,
            relief=tk.FLAT,
            borderwidth=0,
        )
        self._log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self._log_text.tag_configure("DEBUG", foreground="#6f7d8c")
        self._log_text.tag_configure("INFO", foreground="#e6e8eb")
        self._log_text.tag_configure("WARNING", foreground="#ffb84d")
        self._log_text.tag_configure("ERROR", foreground="#ff6b6b")
        self._log_text.tag_configure("CRITICAL", foreground="#ff6b6b")

        scrollbar = ttk.Scrollbar(self._body, orient=tk.VERTICAL, command=self._log_text.yview)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self._log_text.configure(yscrollcommand=scrollbar.set)

        self.refresh()
        self._refresh_severity()
        self._schedule_refresh()
        self._set_expanded(self._start_expanded, initial=True)

    def _set_expanded(self, expanded: bool, *, initial: bool = False) -> None:
        # PR-GUI-110: expanding or collapsing only maps/unmaps this panel's own body; it never resizes the
        # application window (the window stays bounded by the screen-aware geometry contract).
        if expanded == self._expanded.get():
            return
        if expanded:
            self._filter_bar.pack(side=tk.LEFT, before=self._severity_label)
            self._body.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
            self._toggle_btn.config(text="Details ^")
            if not initial:
                self.refresh(force=True)
        else:
            self._body.pack_forget()
            self._filter_bar.pack_forget()
            self._toggle_btn.config(text="Details v")
        self._expanded.set(expanded)

    def is_expanded(self) -> bool:
        return bool(self._expanded.get())

    def _refresh_severity(self) -> None:
        """Update the compact warning/error summary; one entry scan per log change, none when unchanged."""

        try:
            version = self._log_handler.get_version()
            if version != self._severity_version:
                self._severity_version = version
                self._severity_counts = severity_counts(self._log_handler.get_entries())
            warnings, errors = self._severity_counts
            self._severity_label.configure(
                text=severity_summary(warnings, errors),
                foreground=ASWF_ERROR_RED if errors else HIGHLIGHT_WARNING,
            )
        except tk.TclError:
            return

    def _on_toggle(self) -> None:
        self._set_expanded(not self._expanded.get())

    def _current_filter_signature(self) -> tuple[str, str, str, str, str]:
        return (
            self._level_filter.get(),
            self._subsystem_filter.get(),
            self._job_filter.get(),
            self._event_filter.get(),
            self._stage_filter.get(),
        )

    def refresh(self, *, force: bool = False) -> None:
        start = time.perf_counter()
        if not force and not self._expanded.get():
            self._record_refresh_metric(
                (time.perf_counter() - start) * 1000.0, skipped_collapsed=True
            )
            return
        filter_signature = self._current_filter_signature()
        log_version = self._log_handler.get_version()
        if (
            not force
            and log_version == self._last_log_version
            and filter_signature == self._last_filter_signature
        ):
            self._record_refresh_metric(
                (time.perf_counter() - start) * 1000.0, skipped_unchanged=True
            )
            return
        entries = list(self._log_handler.get_entries())
        filtered = self._apply_filter(entries)
        if self._render_entry_limit > 0 and len(filtered) > self._render_entry_limit:
            filtered = filtered[-self._render_entry_limit :]

        lines: list[tuple[str, str]] = []
        for entry in filtered:
            level = str(entry.get("level", "")).upper()
            payload = self._get_payload(entry)
            base_message = normalize_log_message(str(entry.get("message", "") or ""))
            line = self._format_line(
                level=level, message=base_message, payload=payload, entry=entry
            )
            lines.append((level, line))

        rendered_lines = tuple(lines)
        if rendered_lines == self._last_rendered_lines:
            self._last_log_version = log_version
            self._last_filter_signature = filter_signature
            self._record_refresh_metric(
                (time.perf_counter() - start) * 1000.0, skipped_unchanged=True
            )
            return
        previous_lines = self._last_rendered_lines
        append_only = (
            filter_signature == self._last_filter_signature
            and len(rendered_lines) >= len(previous_lines)
            and rendered_lines[: len(previous_lines)] == previous_lines
        )
        self._last_rendered_lines = rendered_lines
        self._last_log_version = log_version
        self._last_filter_signature = filter_signature

        current_yview = self._log_text.yview()
        self._log_text.config(state=tk.NORMAL)
        if append_only:
            self._insert_rendered_lines(rendered_lines[len(previous_lines) :])
            incremental_mode = "append"
        else:
            incremental_mode = self._apply_incremental_update(previous_lines, rendered_lines)
            if incremental_mode is None:
                self._log_text.delete(1.0, tk.END)
                self._insert_rendered_lines(lines)
                incremental_mode = "rebuild"
        self._log_text.config(state=tk.DISABLED)

        if self._auto_scroll.get():
            self._log_text.see(tk.END)
        else:
            self._log_text.yview_moveto(current_yview[0])
        self._record_refresh_metric(
            (time.perf_counter() - start) * 1000.0,
            append_only=append_only,
            incremental_mode=incremental_mode,
        )

    def _apply_incremental_update(
        self,
        previous_lines: tuple[tuple[str, str], ...],
        rendered_lines: tuple[tuple[str, str], ...],
    ) -> str | None:
        if not previous_lines or not rendered_lines:
            return None

        if (
            len(previous_lines) == len(rendered_lines)
            and previous_lines[:-1] == rendered_lines[:-1]
            and previous_lines[-1] != rendered_lines[-1]
        ):
            self._log_text.delete(f"{len(previous_lines)}.0", tk.END)
            level, line = rendered_lines[-1]
            tag = level if level in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL") else "INFO"
            self._log_text.insert(tk.END, f"{line}\n", tag)
            return "tail"

        overlap = self._find_overlap(previous_lines, rendered_lines)
        if overlap <= 0:
            return None
        drop_count = len(previous_lines) - overlap
        if drop_count > 0:
            self._log_text.delete("1.0", f"{drop_count + 1}.0")
        self._insert_rendered_lines(rendered_lines[overlap:])
        return "rollover"

    def _insert_rendered_lines(
        self,
        rendered_lines: Iterable[tuple[str, str]],
        *,
        index: str = tk.END,
    ) -> None:
        pending_tag: str | None = None
        pending_lines: list[str] = []
        current_index = index

        def _flush() -> None:
            nonlocal pending_tag, pending_lines, current_index
            if not pending_lines or pending_tag is None:
                return
            self._log_text.insert(current_index, "\n".join(pending_lines) + "\n", pending_tag)
            current_index = tk.END
            pending_tag = None
            pending_lines = []

        for level, line in rendered_lines:
            tag = level if level in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL") else "INFO"
            if pending_tag is None:
                pending_tag = tag
            if tag != pending_tag:
                _flush()
                pending_tag = tag
            pending_lines.append(line)
        _flush()

    @staticmethod
    def _find_overlap(
        previous_lines: tuple[tuple[str, str], ...],
        rendered_lines: tuple[tuple[str, str], ...],
    ) -> int:
        limit = min(len(previous_lines), len(rendered_lines))
        for overlap in range(limit, 0, -1):
            if previous_lines[-overlap:] == rendered_lines[:overlap]:
                return overlap
        return 0

    def _record_refresh_metric(
        self,
        elapsed_ms: float,
        *,
        append_only: bool = False,
        incremental_mode: str = "rebuild",
        skipped_collapsed: bool = False,
        skipped_unchanged: bool = False,
    ) -> None:
        self._refresh_metrics["count"] = int(self._refresh_metrics.get("count", 0) or 0) + 1
        self._refresh_metrics["total_ms"] = float(
            self._refresh_metrics.get("total_ms", 0.0) or 0.0
        ) + float(elapsed_ms)
        self._refresh_metrics["last_ms"] = float(elapsed_ms)
        self._refresh_metrics["max_ms"] = max(
            float(self._refresh_metrics.get("max_ms", 0.0) or 0.0),
            float(elapsed_ms),
        )
        if elapsed_ms >= float(self.SLOW_REFRESH_THRESHOLD_MS):
            self._refresh_metrics["slow_count"] = (
                int(self._refresh_metrics.get("slow_count", 0) or 0) + 1
            )
        if append_only:
            self._refresh_metrics["append_only_count"] = (
                int(self._refresh_metrics.get("append_only_count", 0) or 0) + 1
            )
        elif incremental_mode == "rollover":
            self._refresh_metrics["rollover_count"] = (
                int(self._refresh_metrics.get("rollover_count", 0) or 0) + 1
            )
        elif incremental_mode == "tail":
            self._refresh_metrics["tail_update_count"] = (
                int(self._refresh_metrics.get("tail_update_count", 0) or 0) + 1
            )
        elif not skipped_collapsed and not skipped_unchanged:
            self._refresh_metrics["full_rebuild_count"] = (
                int(self._refresh_metrics.get("full_rebuild_count", 0) or 0) + 1
            )
        if skipped_collapsed:
            self._refresh_metrics["skipped_collapsed_count"] = (
                int(self._refresh_metrics.get("skipped_collapsed_count", 0) or 0) + 1
            )
        if skipped_unchanged:
            self._refresh_metrics["skipped_unchanged_count"] = (
                int(self._refresh_metrics.get("skipped_unchanged_count", 0) or 0) + 1
            )

    def get_diagnostics_snapshot(self) -> dict[str, float | int | bool | str]:
        count = int(self._refresh_metrics.get("count", 0) or 0)
        total_ms = float(self._refresh_metrics.get("total_ms", 0.0) or 0.0)
        return {
            "audience": self._audience,
            "expanded": bool(self._expanded.get()),
            "line_count": len(self._last_rendered_lines),
            "warning_count": int(self._severity_counts[0]),
            "error_count": int(self._severity_counts[1]),
            "render_limit": int(self._render_entry_limit),
            "count": count,
            "avg_ms": round(total_ms / count, 3) if count else 0.0,
            "max_ms": round(float(self._refresh_metrics.get("max_ms", 0.0) or 0.0), 3),
            "last_ms": round(float(self._refresh_metrics.get("last_ms", 0.0) or 0.0), 3),
            "slow_count": int(self._refresh_metrics.get("slow_count", 0) or 0),
            "append_only_count": int(self._refresh_metrics.get("append_only_count", 0) or 0),
            "rollover_count": int(self._refresh_metrics.get("rollover_count", 0) or 0),
            "tail_update_count": int(self._refresh_metrics.get("tail_update_count", 0) or 0),
            "full_rebuild_count": int(self._refresh_metrics.get("full_rebuild_count", 0) or 0),
            "skipped_collapsed_count": int(
                self._refresh_metrics.get("skipped_collapsed_count", 0) or 0
            ),
            "skipped_unchanged_count": int(
                self._refresh_metrics.get("skipped_unchanged_count", 0) or 0
            ),
            "slow_threshold_ms": float(self.SLOW_REFRESH_THRESHOLD_MS),
        }

    def schedule_refresh_soon(self, delay_ms: int = 125) -> None:
        """Coalesce bursty refresh requests into a single near-term repaint."""
        if threading.current_thread() is not threading.main_thread():
            return  # Tk after() is main-thread only; the periodic refresh picks the lines up
        if self._deferred_refresh_id is not None:
            return

        def _run() -> None:
            self._deferred_refresh_id = None
            self.refresh()
            self._refresh_severity()

        self._deferred_refresh_id = self.after(max(0, int(delay_ms)), _run)

    def _get_payload(self, entry: dict[str, object]) -> dict[str, Any] | None:
        payload = entry.get("payload")
        if isinstance(payload, dict):
            return payload
        message = str(entry.get("message", "") or "")
        if "|" not in message:
            return None
        _, _, payload_text = message.partition("|")
        payload_text = payload_text.strip()
        if not payload_text:
            return None
        try:
            parsed = json.loads(payload_text)
        except json.JSONDecodeError:
            return None
        return parsed if isinstance(parsed, dict) else None

    def _format_line(
        self,
        *,
        level: str,
        message: str,
        payload: dict[str, Any] | None,
        entry: dict[str, object],
    ) -> str:
        badges = [level]
        if payload:
            subsystem = str(payload.get("subsystem") or "").strip()
            stage = str(payload.get("stage") or "").strip()
            event = str(payload.get("event") or "").strip()
            job_id = str(payload.get("job_id") or "").strip()
            if subsystem:
                badges.append(subsystem)
            if stage:
                badges.append(stage)
            if event and self._audience == "trace":
                badges.append(event)
            if job_id and self._audience == "trace":
                badges.append(f"job={job_id}")
        created = self._coerce_float(entry.get("created"), 0.0)
        timestamp = self._format_timestamp(created)
        line = f"{timestamp} [{' | '.join(badges)}] {message}"
        envelope_summary = self._format_payload_summary(payload) if payload else None
        if envelope_summary:
            line += f" {envelope_summary}"
        repeat_count = self._coerce_int(entry.get("repeat_count"), 1)
        if repeat_count > 1:
            first_created = self._coerce_float(
                entry.get("first_created", entry.get("created", 0.0)),
                0.0,
            )
            last_created = self._coerce_float(
                entry.get("last_created", entry.get("created", 0.0)),
                0.0,
            )
            line += (
                f" [repeated {repeat_count}x over {max(0.0, last_created - first_created):.1f}s]"
            )
        return line

    def _format_timestamp(self, created: float) -> str:
        if created <= 0:
            return "--:--:--.---"
        return datetime.fromtimestamp(created).strftime("%H:%M:%S.%f")[:-3]

    @staticmethod
    def _coerce_float(value: object, default: float) -> float:
        try:
            return float(value) if value is not None else default
        except Exception:
            return default

    @staticmethod
    def _coerce_int(value: object, default: int) -> int:
        try:
            return int(value) if value is not None else default
        except Exception:
            return default

    def _format_payload_summary(self, payload: dict[str, Any] | None) -> str | None:
        if not payload:
            return None
        envelope = payload.get("error_envelope") or payload.get("envelope")
        if not isinstance(envelope, dict):
            return None
        parts: list[str] = []
        error_type = envelope.get("error_type")
        if error_type:
            parts.append(str(error_type))
        subsystem = envelope.get("subsystem")
        if subsystem:
            parts.append(f"subsystem={subsystem}")
        stage = envelope.get("stage")
        if stage:
            parts.append(f"stage={str(stage).lower()}")
        job_id = payload.get("job_id")
        if job_id:
            parts.append(f"job={job_id}")
        severity = envelope.get("severity")
        if severity:
            parts.append(f"severity={severity}")
        if not parts:
            return None
        return f"[{', '.join(parts)}]"

    def _apply_filter(self, entries: Iterable[dict[str, object]]) -> list[dict[str, object]]:
        mode = self._level_filter.get()
        subsystem_target = self._subsystem_filter.get().strip().lower()
        job_target = self._job_filter.get().strip().lower()
        event_target = self._event_filter.get().strip().lower()
        stage_target = self._stage_filter.get().strip().lower()
        result: list[dict[str, object]] = []
        for entry in entries:
            level = str(entry.get("level", "")).upper()
            if mode == "ALL":
                pass
            elif mode == "INFO+" and level not in ("INFO", "WARNING", "ERROR", "CRITICAL"):
                continue
            elif mode == "WARN+" and level not in ("WARNING", "ERROR", "CRITICAL"):
                continue
            elif mode == "ERROR" and level not in ("ERROR", "CRITICAL"):
                continue
            payload = self._get_payload(entry) or {}
            if self._audience == "operator" and not self._is_operator_entry(level, payload, entry):
                continue
            subsystem = str(payload.get("subsystem", "") or "").lower()
            job_id = str(payload.get("job_id", "") or "").lower()
            event = str(payload.get("event", "") or "").lower()
            stage = str(payload.get("stage", "") or "").lower()
            if subsystem_target and subsystem_target not in subsystem:
                continue
            if job_target and job_target not in job_id:
                continue
            if event_target and event_target not in event:
                continue
            if stage_target and stage_target not in stage:
                continue
            result.append(entry)
        return result

    def _is_operator_entry(
        self,
        level: str,
        payload: dict[str, Any],
        entry: dict[str, object],
    ) -> bool:
        if level in ("ERROR", "CRITICAL", "WARNING"):
            return True
        if level != "INFO":
            return False
        event = str(payload.get("event", "") or "").lower()
        if event:
            return event not in {
                "config_snapshot",
                "payload_built",
                "payload_sent",
                "request_retry",
                "manifest_selection",
                "batch_detail",
                "memory_detail",
                "response_summary",
            }
        message = str(entry.get("message", "") or "").lower()
        noisy_tokens = (
            "payload",
            "config",
            "manifest will use",
            "querying webui",
            "received requested_model",
            "batch_size_debug",
            "canonical_result",
        )
        return not any(token in message for token in noisy_tokens)

    def _schedule_refresh(self) -> None:
        self._refresh_job = self.after(1000, self._do_refresh)

    def destroy(self) -> None:
        for attr in ("_refresh_job", "_deferred_refresh_id"):
            job = getattr(self, attr, None)
            if job is not None:
                try:
                    self.after_cancel(job)
                except tk.TclError:
                    pass
                setattr(self, attr, None)
        super().destroy()

    def _do_refresh(self) -> None:
        self._refresh_job = None
        self.refresh()
        self._refresh_severity()
        self._schedule_refresh()

    def show(self) -> None:
        self._set_expanded(True)
